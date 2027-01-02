"""What every serializer does about organizations and the audit log."""

from django.db import models, transaction
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from attendance.services.audit import CREATE, UPDATE, record_audit, snapshot
from organizations.access import ORGANIZATION_PATHS, OrganizationMismatch, organization_for, visible
from organizations.models import Company


class OrganizationModelSerializer(serializers.ModelSerializer):
    """A model serializer that keeps organizations apart.

    - a link can only point to a row that the signed-in person may see
    - all rows that one record points to are of the same organization
    - a new row gets its organization, and a saved one never changes it
    - the fields in ``unique_in_organization`` are unique inside it
    - every save leaves a line in the audit log

    It needs ``context={'request': request}`` to save anything.
    """

    unique_in_organization = ()

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        for name, field in fields.items():
            if isinstance(field, serializers.PrimaryKeyRelatedField) and not field.read_only:
                field.queryset = visible(request, field.queryset) if request else field.queryset.none()
            if name in self.unique_in_organization:
                field.validators = [v for v in field.validators if not isinstance(v, UniqueValidator)]
        return fields

    def run_validation(self, data=serializers.empty):
        attrs = super().run_validation(data)
        organization_id = self._organization(attrs)
        if 'company' not in self.fields and hasattr(self.Meta.model, 'company_id'):
            self._check_unique(attrs, organization_id)
            if organization_id:
                attrs['company_id'] = organization_id
        return attrs

    def _organization(self, attrs):
        linked = [value for value in attrs.values() if isinstance(value, models.Model)]
        chosen = None
        if 'company' not in self.fields and isinstance(self.initial_data, dict) and self.initial_data.get('company'):
            try:
                chosen = visible(self.context['request'], Company).get(pk=self.initial_data['company']).pk
            except (Company.DoesNotExist, TypeError, ValueError):
                raise serializers.ValidationError({'company': ['Organization not found.']}) from None
        try:
            return organization_for(self.context['request'].user, self.instance, linked, chosen)
        except OrganizationMismatch as error:
            raise serializers.ValidationError({'non_field_errors': [str(error)]}) from None

    def _check_unique(self, attrs, organization_id):
        for name in self.unique_in_organization:
            if name not in attrs:
                continue
            same = self.Meta.model.objects.filter(**{name: attrs[name], 'company': organization_id})
            if self.instance:
                same = same.exclude(pk=self.instance.pk)
            if same.exists():
                label = self.Meta.model._meta.verbose_name.lower()
                raise serializers.ValidationError({name: [f'{label} with this {self.fields[name].label} already exists.']})

    @transaction.atomic
    def save(self, **kwargs):
        before = snapshot(self.instance) if self.instance else None
        saved = super().save(**kwargs)
        if saved._meta.label_lower in ORGANIZATION_PATHS:
            record_audit(self.context['request'], UPDATE if before else CREATE, saved, before=before)
        return saved
