"""Tests for device_manager - cloud device pairing, authentication, API, and enrollment."""

import json
import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from attendance.models import (
    BiometricDevice,
    DeviceCommand,
    DeviceEvent,
    Employee,
    EnrollmentRequest,
)
from organizations.models import Company


class BiometricDeviceModelTests(TestCase):
    def setUp(self):
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.device = BiometricDevice.objects.create(
            device_id='SA-TEST0001',
            name='Test Scanner',
            location='Lobby',
            device_type=BiometricDevice.DeviceType.ARDUINO_FINGERPRINT,
            organization=self.org,
            status=BiometricDevice.Status.PENDING,
        )

    def test_generate_pairing_code_format(self):
        code = BiometricDevice.generate_pairing_code()
        self.assertTrue(code.startswith('PAIR-'))
        self.assertEqual(len(code), 19)
        parts = code.split('-')
        self.assertEqual(len(parts), 4)
        for part in parts[1:]:
            self.assertEqual(len(part), 4)

    def test_generate_pairing_code_unique(self):
        codes = {BiometricDevice.generate_pairing_code() for _ in range(100)}
        self.assertEqual(len(codes), 100)

    def test_generate_api_key_format(self):
        key = BiometricDevice.generate_api_key()
        self.assertTrue(key.startswith('sa_'))
        # sa_ + secrets.token_hex(32) = 3 + 64 = 67 chars
        self.assertEqual(len(key), 67)

    def test_cloud_device_status_pending(self):
        self.assertEqual(self.device.cloud_device_status, 'PENDING')

    def test_cloud_device_status_online(self):
        self.device.status = BiometricDevice.Status.ONLINE
        self.device.last_seen_at = timezone.now()
        self.device.save(update_fields=['status', 'last_seen_at'])
        self.assertEqual(self.device.cloud_device_status, 'ONLINE')

    def test_cloud_device_status_offline(self):
        self.device.status = BiometricDevice.Status.OFFLINE
        self.device.last_seen_at = timezone.now() - timedelta(minutes=10)
        self.device.save(update_fields=['status', 'last_seen_at'])
        self.assertEqual(self.device.cloud_device_status, 'OFFLINE')

    def test_cloud_device_status_stale(self):
        self.device.status = BiometricDevice.Status.ONLINE
        self.device.last_seen_at = timezone.now() - timedelta(minutes=10)
        self.device.save(update_fields=['status', 'last_seen_at'])
        # Offline when last_seen > 3x health_check_interval
        self.assertEqual(self.device.cloud_device_status, 'OFFLINE')

    def test_cloud_device_status_disabled(self):
        self.device.status = BiometricDevice.Status.DISABLED
        self.device.save(update_fields=['status'])
        self.assertEqual(self.device.cloud_device_status, 'DISABLED')


class PairingAPITests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.device = BiometricDevice.objects.create(
            device_id='SA-PAIR0001',
            name='Pairing Test Device',
            device_type=BiometricDevice.DeviceType.ARDUINO_FINGERPRINT,
            organization=self.org,
            status=BiometricDevice.Status.PENDING,
            pairing_code='PAIR-TEST-CODE-1234',
            pairing_code_expires_at=timezone.now() + timedelta(hours=1),
        )

    def test_pair_success(self):
        resp = self.client.post(
            '/devices/api/v2/pair/',
            data=json.dumps({'client_version': '1.0.0'}),
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer PAIR-TEST-CODE-1234',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'paired')
        self.assertIn('api_key', data)
        self.assertTrue(data['api_key'].startswith('sa_'))
        self.device.refresh_from_db()
        self.assertTrue(self.device.pairing_code_used)
        self.assertEqual(self.device.client_version, '1.0.0')

    def test_pair_expired_code(self):
        self.device.pairing_code_expires_at = timezone.now() - timedelta(hours=1)
        self.device.save(update_fields=['pairing_code_expires_at'])
        resp = self.client.post(
            '/devices/api/v2/pair/',
            data=json.dumps({}),
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer PAIR-TEST-CODE-1234',
        )
        self.assertEqual(resp.status_code, 401)

    def test_pair_invalid_code(self):
        resp = self.client.post(
            '/devices/api/v2/pair/',
            data=json.dumps({}),
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer PAIR-INVALID-CODE-1234',
        )
        self.assertEqual(resp.status_code, 401)

    def test_pair_no_auth(self):
        resp = self.client.post(
            '/devices/api/v2/pair/',
            data=json.dumps({}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 401)


class DeviceKeyInAdminTests(TestCase):
    """A PC or a script needs a key, and Django admin is the page that makes it."""

    def setUp(self):
        Employee.objects.create(organization_id='E-1', first_name='Abel', last_name='Tesfaye', fingerprint_id=7)
        self.reader = BiometricDevice.objects.create(
            device_id='PC-1', name='Reception', organization=Company.objects.create(name='Acme Corp', slug='acme-corp'),
        )
        self.client.force_login(User.objects.create_superuser('boss'))

    def make_key(self):
        response = self.client.post(reverse('admin:attendance_biometricdevice_changelist'), {
            'action': 'make_new_key', '_selected_action': [self.reader.pk],
        }, follow=True)
        return re.search(r'<code>(.+?)</code>', response.content.decode()).group(1)

    def scan(self, key):
        return Client(enforce_csrf_checks=True).post(
            '/api/attendance/', {'fingerprint_id': 7}, content_type='application/json',
            headers={'Authorization': f'Bearer {key}'},
        ).status_code

    def test_a_key_made_in_the_admin_works(self):
        key = self.make_key()
        self.assertEqual(self.scan(key), 201)

    def test_a_key_is_shown_once_and_never_stored(self):
        key = self.make_key()
        page = reverse('admin:attendance_biometricdevice_change', args=[self.reader.pk])
        self.assertNotContains(self.client.get(page), key)
        self.reader.refresh_from_db()
        self.assertIsNone(self.reader.api_key)
        self.assertNotIn(key, str(self.reader.credentials.values()))

    def test_a_new_key_ends_the_old_one(self):
        old, new = self.make_key(), self.make_key()
        self.assertNotEqual(new, old)
        self.assertEqual(self.scan(old), 401)
        self.assertEqual(self.scan(new), 201)


class DeviceAuthTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.api_key = BiometricDevice.generate_api_key()
        self.device = BiometricDevice.objects.create(
            device_id='SA-AUTH0001',
            name='Auth Test Device',
            device_type=BiometricDevice.DeviceType.ARDUINO_FINGERPRINT,
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=self.api_key,
        )

    def _auth_headers(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.api_key}'}

    def test_heartbeat_success(self):
        resp = self.client.post(
            '/devices/api/v2/heartbeat/',
            data=json.dumps({
                'client_version': '1.0.0',
                'firmware_version': '2.0.0',
                'template_count': 42,
            }),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.device.refresh_from_db()
        self.assertEqual(self.device.firmware_version, '2.0.0')
        self.assertEqual(self.device.template_count, 42)

    def test_heartbeat_pending_to_online(self):
        self.device.status = BiometricDevice.Status.PENDING
        self.device.save(update_fields=['status'])
        resp = self.client.post(
            '/devices/api/v2/heartbeat/',
            data=json.dumps({}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual(self.device.status, BiometricDevice.Status.ONLINE)

    def test_heartbeat_disabled_device(self):
        self.device.status = BiometricDevice.Status.DISABLED
        self.device.save(update_fields=['status'])
        resp = self.client.post(
            '/devices/api/v2/heartbeat/',
            data=json.dumps({}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 403)

    def test_heartbeat_invalid_key(self):
        resp = self.client.post(
            '/devices/api/v2/heartbeat/',
            data=json.dumps({}),
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer sa_invalidkey00000000000000000000',
        )
        self.assertEqual(resp.status_code, 401)

    def test_device_status(self):
        resp = self.client.get('/devices/api/v2/status/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['device_id'], 'SA-AUTH0001')
        self.assertEqual(data['organization'], 'Acme Corp')

    def test_command_poll_empty(self):
        resp = self.client.get('/devices/api/v2/commands/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['commands'], [])


class AttendanceAPITests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.api_key = BiometricDevice.generate_api_key()
        self.device = BiometricDevice.objects.create(
            device_id='SA-ATT0001',
            name='Attendance Device',
            device_type=BiometricDevice.DeviceType.ARDUINO_FINGERPRINT,
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=self.api_key,
        )
        self.employee = Employee.objects.create(
            organization_id='EMP-TEST001',
            first_name='John',
            last_name='Doe',
            fingerprint_id=42,
        )

    def _auth_headers(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.api_key}'}

    def test_attendance_in_success(self):
        resp = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 42, 'event_id': 'test-001'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['scan_type'], 'IN')
        self.assertEqual(data['employee']['name'], 'John Doe')

    def test_attendance_duplicate_event(self):
        resp1 = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 42, 'event_id': 'dup-001'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp1.status_code, 201)

        resp2 = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 42, 'event_id': 'dup-001'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.json()['status'], 'duplicate')

    def test_attendance_unknown_fingerprint(self):
        resp = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 9999}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 404)

    def test_attendance_no_fingerprint_id(self):
        resp = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 400)

    def test_attendance_in_out_cycle(self):
        from attendance.models import AttendancePolicy
        policy = AttendancePolicy.objects.create(
            name='No Cooldown',
            duplicate_scan_prevention=False,
        )
        self.employee.attendance_policy = policy
        self.employee.save(update_fields=['attendance_policy'])

        resp1 = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 42, 'event_id': 'cycle-001'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp1.json()['scan_type'], 'IN')

        resp2 = self.client.post(
            '/devices/api/v2/attendance/',
            data=json.dumps({'fingerprint_id': 42, 'event_id': 'cycle-002'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        data2 = resp2.json()
        self.assertEqual(resp2.status_code, 201, f"Unexpected: {data2}")
        self.assertEqual(data2['scan_type'], 'OUT')


class EnrollmentAPITests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.api_key = BiometricDevice.generate_api_key()
        self.device = BiometricDevice.objects.create(
            device_id='SA-ENR0001',
            name='Enrollment Device',
            device_type=BiometricDevice.DeviceType.ARDUINO_FINGERPRINT,
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=self.api_key,
        )
        self.employee = Employee.objects.create(
            organization_id='EMP-ENR001',
            first_name='Jane',
            last_name='Smith',
        )

    def _auth_headers(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.api_key}'}

    def test_enrollment_next_empty(self):
        resp = self.client.get('/devices/api/v2/enrollment/next/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'idle')

    def test_enrollment_next_picks_up_pending(self):
        enrollment = EnrollmentRequest.objects.create(
            employee=self.employee,
            fingerprint_id=50,
        )
        resp = self.client.get('/devices/api/v2/enrollment/next/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['request']['fingerprint_id'], 50)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, EnrollmentRequest.Status.DISPATCHED)
        self.assertEqual(enrollment.device, self.device)

    def test_enrollment_next_picks_up_device_assigned(self):
        enrollment = EnrollmentRequest.objects.create(
            employee=self.employee,
            fingerprint_id=55,
            device=self.device,
        )
        resp = self.client.get('/devices/api/v2/enrollment/next/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'ok')

    def test_enrollment_complete(self):
        enrollment = EnrollmentRequest.objects.create(
            employee=self.employee,
            fingerprint_id=50,
            device=self.device,
            status=EnrollmentRequest.Status.DISPATCHED,
        )
        resp = self.client.post(
            f'/devices/api/v2/enrollment/{enrollment.pk}/complete/',
            data=json.dumps({}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, EnrollmentRequest.Status.COMPLETED)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.fingerprint_id, 50)

    def test_enrollment_fail(self):
        enrollment = EnrollmentRequest.objects.create(
            employee=self.employee,
            fingerprint_id=50,
            device=self.device,
            status=EnrollmentRequest.Status.DISPATCHED,
        )
        resp = self.client.post(
            f'/devices/api/v2/enrollment/{enrollment.pk}/fail/',
            data=json.dumps({'message': 'Sensor error'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.status, EnrollmentRequest.Status.FAILED)
        self.assertEqual(enrollment.error_message, 'Sensor error')

    def test_enrollment_wrong_device(self):
        other_api_key = BiometricDevice.generate_api_key()
        other_device = BiometricDevice.objects.create(
            device_id='SA-OTHER01',
            name='Other Device',
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=other_api_key,
        )
        enrollment = EnrollmentRequest.objects.create(
            employee=self.employee,
            fingerprint_id=50,
            device=other_device,
            status=EnrollmentRequest.Status.DISPATCHED,
        )
        resp = self.client.post(
            f'/devices/api/v2/enrollment/{enrollment.pk}/complete/',
            data=json.dumps({}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 403)


class CommandAPITests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.api_key = BiometricDevice.generate_api_key()
        self.device = BiometricDevice.objects.create(
            device_id='SA-CMD0001',
            name='Command Device',
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=self.api_key,
        )

    def _auth_headers(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.api_key}'}

    def test_command_ack(self):
        cmd = DeviceCommand.objects.create(
            device=self.device,
            command=DeviceCommand.Command.DEVICE_STATUS,
            raw_command='DEVICE_STATUS',
            status=DeviceCommand.Status.QUEUED,
        )
        resp = self.client.post(
            f'/devices/api/v2/commands/{cmd.pk}/ack/',
            data=json.dumps({'status': 'completed'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        cmd.refresh_from_db()
        self.assertEqual(cmd.status, DeviceCommand.Status.COMPLETED)

    def test_command_poll_returns_pending(self):
        DeviceCommand.objects.create(
            device=self.device,
            command=DeviceCommand.Command.ENROLL,
            raw_command='ENROLL:42',
            status=DeviceCommand.Status.QUEUED,
        )
        resp = self.client.get('/devices/api/v2/commands/', **self._auth_headers())
        self.assertEqual(resp.status_code, 200)
        commands = resp.json()['commands']
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]['command'], 'ENROLL')


class MessageAPITests(TestCase):
    def setUp(self):
        self.client = Client()
        self.org = Company.objects.create(name='Acme Corp', slug='acme-corp')
        self.api_key = BiometricDevice.generate_api_key()
        self.device = BiometricDevice.objects.create(
            device_id='SA-MSG0001',
            name='Message Device',
            organization=self.org,
            status=BiometricDevice.Status.ONLINE,
            api_key=self.api_key,
        )
        self.employee = Employee.objects.create(
            organization_id='EMP-MSG001',
            first_name='Test',
            last_name='User',
            fingerprint_id=10,
        )

    def _auth_headers(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.api_key}'}

    def test_message_status(self):
        resp = self.client.post(
            '/devices/api/v2/message/',
            data=json.dumps({'message': 'STATUS:ATTENDANCE:5:1.0.0'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'processed')

    def test_message_match(self):
        resp = self.client.post(
            '/devices/api/v2/message/',
            data=json.dumps({'message': 'MATCH:10:120'}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 200)

    def test_message_empty(self):
        resp = self.client.post(
            '/devices/api/v2/message/',
            data=json.dumps({'message': ''}),
            content_type='application/json',
            **self._auth_headers(),
        )
        self.assertEqual(resp.status_code, 400)
