"""Slots and keys of readers."""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from attendance.models import BiometricDevice, Employee, EnrollmentRequest
from device_manager.models import BiometricEnrollment, DeviceCredential
from device_manager.services import enrollment as service
from device_manager.services.credentials import device_for_key, has_key, issue_key, revoke_keys
from device_manager.services.hardware_service import HardwareService
from organizations.models import Company


class ReaderTestCase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Acme', slug='acme')
        self.reader = self.new_reader('GATE')
        self.abel, self.sara = self.person('Abel'), self.person('Sara')

    def new_reader(self, name, **values):
        return BiometricDevice.objects.create(
            device_id=name, name=name, organization=values.pop('organization', self.company), **values,
        )

    def person(self, name, **values):
        return Employee.objects.create(
            organization_id=f'E-{name}', first_name=name, last_name='T',
            company=values.pop('company', self.company), **values,
        )

    def enroll(self, person, reader=None):
        request, _created = service.start_enrollment(person, reader or self.reader)
        service.complete_enrollment(request)
        person.refresh_from_db()
        return request.fingerprint_id


class EnrollmentTests(ReaderTestCase):
    def test_a_slot_names_nobody_before_the_finger_is_stored(self):
        request, created = service.start_enrollment(self.abel, self.reader)
        self.assertTrue(created)
        self.assertEqual(service.who_has(request.fingerprint_id, self.reader), [])
        service.complete_enrollment(request)
        self.assertEqual(service.who_has(request.fingerprint_id, self.reader), [self.abel])

    def test_two_people_never_get_one_slot(self):
        first, _ = service.start_enrollment(self.abel, self.reader)
        second, _ = service.start_enrollment(self.sara, self.reader)
        self.assertNotEqual(first.fingerprint_id, second.fingerprint_id)

    def test_the_database_refuses_it_too(self):
        slot = self.enroll(self.abel)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BiometricEnrollment.objects.create(employee=self.sara, device=self.reader, slot=slot, status='ACTIVE')

    def test_a_failed_attempt_gives_the_slot_back(self):
        request, _ = service.start_enrollment(self.abel, self.reader)
        service.fail_enrollment(request, 'No finger')
        self.assertEqual(self.enroll(self.sara), request.fingerprint_id)
        self.abel.refresh_from_db()
        self.assertIsNone(self.abel.fingerprint_id)

    def test_a_failed_second_attempt_keeps_the_working_finger(self):
        slot = self.enroll(self.abel)
        request, _ = service.start_enrollment(self.abel, self.reader)
        service.fail_enrollment(request, 'No finger')
        self.assertEqual(service.who_has(slot, self.reader), [self.abel])

    def test_a_full_reader_says_so(self):
        self.reader.template_capacity = 1
        self.reader.save()
        self.enroll(self.abel)
        with self.assertRaisesMessage(service.EnrollmentRefused, 'is full'):
            service.start_enrollment(self.sara, self.reader)

    def test_a_removed_slot_is_used_again_and_the_history_stays(self):
        slot = self.enroll(self.abel)
        self.assertEqual(service.revoke(self.reader, slot), self.abel)
        self.abel.refresh_from_db()
        self.assertIsNone(self.abel.fingerprint_id)
        self.assertEqual(self.enroll(self.sara), slot)
        self.assertEqual(
            list(BiometricEnrollment.objects.filter(slot=slot).order_by('pk').values_list('status', flat=True)),
            ['REVOKED', 'ACTIVE'],
        )

    def test_one_person_on_two_readers(self):
        back = self.new_reader('BACK')
        self.enroll(self.abel), self.enroll(self.abel, back)
        self.assertEqual(self.abel.biometric_enrollments.filter(status='ACTIVE').count(), 2)

    def test_somebody_who_left_is_not_enrolled(self):
        self.abel.employment_status = 'RESIGNED'
        self.abel.save()
        with self.assertRaises(service.EnrollmentRefused):
            service.start_enrollment(self.abel, self.reader)

    def test_a_reader_gets_only_requests_of_its_organization(self):
        second = Company.objects.create(name='Second', slug='second')
        theirs = self.person('Theirs', company=second)
        EnrollmentRequest.objects.create(employee=theirs, fingerprint_id=1)
        self.assertIsNone(service.take_next_request(self.reader))
        request = service.take_next_request(self.new_reader('SECOND', organization=second))
        self.assertEqual(request.employee, theirs)

    def test_a_late_success_of_a_request_that_was_given_up(self):
        request, _ = service.start_enrollment(self.abel, self.reader)
        service.fail_enrollment(request, 'Too slow')
        with self.assertRaises(service.EnrollmentRefused):
            service.complete_enrollment(request)


class SketchTests(ReaderTestCase):
    """The words that firmware/biometric_reader really sends."""

    def setUp(self):
        super().setUp()
        self.hardware = HardwareService()
        self.request, _created = service.start_enrollment(self.abel, self.reader)
        self.request.status = EnrollmentRequest.Status.DISPATCHED
        self.request.save()

    def hear(self, *lines):
        for line in lines:
            self.hardware.process_message(self.reader, line)
        self.request.refresh_from_db()
        return self.request.status

    def test_success(self):
        self.assertEqual(self.hear('ENROLL_PRESS_1'), 'IN_PROGRESS')
        slot = self.request.fingerprint_id
        self.assertEqual(self.hear('ENROLL_PRESS_2', 'ENROLL_PRESS_1', f'REG_SUCCESS:{slot}'), 'COMPLETED')
        self.assertEqual(service.who_has(slot, self.reader), [self.abel])

    def test_failure(self):
        self.assertEqual(self.hear('REG_FAILED:Enrollment timed out'), 'FAILED')
        self.assertEqual(self.request.error_message, 'Enrollment timed out')

    def test_another_slot_than_asked_for_names_nobody(self):
        slot = self.request.fingerprint_id
        self.assertEqual(self.hear(f'REG_SUCCESS:{slot + 1}'), 'FAILED')
        self.assertEqual(service.who_has(slot + 1, self.reader), [])


class KeyTests(ReaderTestCase):
    def test_only_a_hash_is_kept(self):
        key = issue_key(self.reader)
        self.assertEqual(device_for_key(key), self.reader)
        self.assertNotIn(key, str(DeviceCredential.objects.values()) + str(BiometricDevice.objects.values()))
        self.assertIsNone(device_for_key(DeviceCredential.objects.get().key_hash))

    def test_a_new_key_ends_the_old_one(self):
        old, new = issue_key(self.reader), issue_key(self.reader)
        self.assertIsNone(device_for_key(old))
        self.assertEqual(device_for_key(new), self.reader)

    def test_a_change_of_keys_with_a_pause_between(self):
        old = issue_key(self.reader)
        new = issue_key(self.reader, keep_old_for=timedelta(hours=1))
        self.assertEqual((device_for_key(old), device_for_key(new)), (self.reader, self.reader))
        DeviceCredential.objects.exclude(expires_at=None).update(expires_at=timezone.now())
        self.assertIsNone(device_for_key(old))

    def test_revoked(self):
        key = issue_key(self.reader)
        revoke_keys(self.reader)
        self.assertIsNone(device_for_key(key))
        self.assertFalse(has_key(self.reader))

    def test_a_key_from_before_the_update(self):
        reader = self.new_reader('OLD', api_key='sa_old')
        self.assertTrue(has_key(reader))
        self.assertEqual(device_for_key('sa_old'), reader)
        call_command('forget_plain_device_keys', stdout=StringIO())
        reader.refresh_from_db()
        self.assertIsNone(reader.api_key)
        self.assertEqual(device_for_key('sa_old'), reader)
        revoke_keys(reader)
        self.assertIsNone(device_for_key('sa_old'))

    def test_a_revoked_key_does_not_come_back_through_the_old_column(self):
        reader = self.new_reader('OLD', api_key='sa_old')
        revoke_keys(reader)
        BiometricDevice.objects.filter(pk=reader.pk).update(api_key='sa_old')
        self.assertIsNone(device_for_key('sa_old'))
