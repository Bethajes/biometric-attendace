"""The one way in for scans: what counts, what does not, and why."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from attendance.models import (
    AttendanceLog,
    AttendanceRecord,
    BiometricDevice,
    BiometricScanEvent,
    DeviceEvent,
    Employee,
)
from attendance.services.ingestion import ACCEPTED, REASONS, REFUSED, REPEATED, TOO_SOON, UNKNOWN, ingest_scan
from device_manager.models import BiometricEnrollment
from device_manager.services.credentials import issue_key
from device_manager.services.enrollment import record_enrollment
from device_manager.services.hardware_service import HardwareService
from organizations.models import Company


class ScanTestCase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Acme', slug='acme')
        self.employee = self.person('Abel', 7)
        self.reader = self.new_reader('GATE')

    def person(self, name, slot=None, **values):
        return Employee.objects.create(
            organization_id=f'E-{name}', first_name=name, last_name='T', fingerprint_id=slot,
            company=values.pop('company', self.company), **values,
        )

    def new_reader(self, name, **values):
        return BiometricDevice.objects.create(
            device_id=name, name=name, organization=values.pop('organization', self.company),
            status=BiometricDevice.Status.ONLINE, **values,
        )

    def scan(self, slot=7, minutes_ago=0, reader=None, **kwargs):
        return ingest_scan(
            slot, device=reader or self.reader, scanned_at=timezone.now() - timedelta(minutes=minutes_ago),
            **kwargs,
        )


class DecisionTests(ScanTestCase):
    def test_in_and_then_out(self):
        first, second = self.scan(minutes_ago=3), self.scan()
        self.assertEqual((first.outcome, first.scan_type), (ACCEPTED, 'IN'))
        if timezone.localdate(first.event.timestamp) == timezone.localdate():
            self.assertEqual(second.scan_type, 'OUT')
        self.assertEqual(first.log.event_type, 'CHECK_IN')
        self.assertEqual(first.event.attendance_log, first.log)
        self.assertTrue(AttendanceRecord.objects.filter(employee=self.employee).exists())

    def test_both_times_are_kept(self):
        late = self.scan(minutes_ago=90)
        late.event.refresh_from_db()
        self.assertGreater(late.event.received_at - late.event.timestamp, timedelta(minutes=89))
        self.assertEqual(late.log.timestamp, late.event.timestamp)

    def test_the_same_scan_twice_counts_once(self):
        first, again = self.scan(event_id='a'), self.scan(event_id='a')
        self.assertEqual((first.outcome, again.outcome), (ACCEPTED, REPEATED))
        self.assertEqual(again.log, first.log)
        self.assertEqual(BiometricScanEvent.objects.count(), 1)
        self.assertEqual(AttendanceLog.objects.count(), 1)

    def test_a_refusal_is_repeated_too(self):
        self.scan(99, event_id='a')
        self.person('Late', 99)
        self.assertEqual(self.scan(99, event_id='a').outcome, REPEATED)
        self.assertFalse(AttendanceLog.objects.exists())

    def test_two_readers_may_use_the_same_event_id(self):
        self.scan(event_id='a', minutes_ago=30)
        self.assertEqual(self.scan(event_id='a', reader=self.new_reader('BACK')).outcome, ACCEPTED)

    def test_a_scan_that_the_server_failed_on_can_be_sent_again(self):
        with mock.patch(
            'attendance.services.ingestion.AttendanceEngine.calculate_employee_day', side_effect=RuntimeError,
        ), self.assertRaises(RuntimeError):
            self.scan(event_id='a')
        event = BiometricScanEvent.objects.get()
        self.assertEqual(event.reason, 'server_error')
        self.assertFalse(AttendanceLog.objects.exists())
        self.assertEqual(self.scan(event_id='a').outcome, ACCEPTED)
        self.assertEqual(BiometricScanEvent.objects.count(), 1)

    def test_the_same_finger_again_at_once(self):
        self.scan()
        result = self.scan()
        self.assertEqual((result.outcome, result.event.reason), (TOO_SOON, 'too_soon'))
        self.assertIn('cooldown', result.message)
        self.assertEqual(AttendanceLog.objects.count(), 1)

    def test_a_scan_that_arrives_late_is_compared_with_the_scans_around_it(self):
        self.scan()
        self.assertEqual(self.scan(minutes_ago=30, event_id='late').outcome, ACCEPTED)

    def test_an_unknown_finger_is_kept_but_not_once_a_second(self):
        for _ in range(3):
            self.assertEqual(self.scan(55).outcome, UNKNOWN)
        event = BiometricScanEvent.objects.get()
        self.assertEqual((event.reason, event.processed, event.employee), ('unknown_finger', False, None))

    def refused_because(self, reason, **kwargs):
        result = self.scan(**kwargs)
        self.assertEqual((result.outcome, result.event.reason), (REFUSED, reason))
        self.assertEqual(result.message, REASONS[reason])
        self.assertEqual(BiometricScanEvent.objects.get(pk=result.event.pk).error_message, REASONS[reason])
        self.assertFalse(AttendanceLog.objects.exists())

    def test_somebody_who_left(self):
        Employee.objects.update(employment_status=Employee.EmploymentStatus.TERMINATED)
        self.refused_because('not_employed')

    def test_a_reader_that_was_switched_off(self):
        self.reader.status = BiometricDevice.Status.DISABLED
        self.reader.save()
        self.refused_because('device_disabled')

    def test_a_clock_that_runs_ahead(self):
        self.refused_because('time_in_future', minutes_ago=-10)

    def test_the_finger_that_was_just_enrolled(self):
        record_enrollment(self.employee, self.reader, 7)
        self.refused_because('just_enrolled')

    def test_an_employee_id_is_never_believed(self):
        other = self.person('Other')
        self.refused_because('employee_mismatch', employee_id=other.pk)

    def test_two_people_with_one_slot(self):
        self.person('Twin', 7)
        self.refused_because('ambiguous_slot')

    def test_a_person_of_another_organization(self):
        second = Company.objects.create(name='Second', slug='second')
        reader = self.new_reader('SECOND', organization=second)
        BiometricEnrollment.objects.create(
            employee=self.employee, device=reader, slot=3, status='ACTIVE', enrolled_at=timezone.now() - timedelta(1),
        )
        self.refused_because('other_organization', slot=3, reader=reader, organizations={second.pk})

    def test_the_slot_of_this_reader_goes_before_a_slot_of_another(self):
        """Slot 7 is somebody else on the second reader."""
        other, back = self.person('Other'), self.new_reader('BACK')
        for person, reader in ((self.employee, self.reader), (other, back)):
            BiometricEnrollment.objects.create(
                employee=person, device=reader, slot=7, status='ACTIVE', enrolled_at=timezone.now() - timedelta(1),
            )
        self.assertEqual(self.scan(reader=back).employee, other)
        self.assertEqual(self.scan(reader=self.reader).employee, self.employee)


class EveryPathTests(ScanTestCase):
    """Each way in gives the answer that its callers know, and stores the same."""

    def setUp(self):
        super().setUp()
        self.key = issue_key(self.reader)
        self.hr = Client()
        self.hr.force_login(User.objects.create_superuser('boss'))

    def paths(self):
        bearer = {'Authorization': f'Bearer {self.key}'}
        number = self.reader.pk

        def post(client, url, body, headers=None):
            response = client.post(url, json.dumps(body), content_type='application/json', headers=headers or {})
            return response.status_code, response.json()

        return {
            'web app': lambda slot: post(
                self.hr, '/api/attendance/scan/', {'fingerprint_id': slot, 'device_id': number}),
            'browser': lambda slot: post(
                self.hr, '/devices/api/webserial/attendance/', {'fingerprint_id': slot, 'device_id': number}),
            'PC program': lambda slot: post(
                Client(), '/devices/api/v2/attendance/', {'fingerprint_id': slot}, bearer),
            'script': lambda slot: post(Client(), '/api/attendance/', {'fingerprint_id': slot}, bearer),
        }

    def test_four_addresses(self):
        for name, send in self.paths().items():
            with self.subTest(path=name):
                AttendanceLog.objects.all().delete()
                BiometricScanEvent.objects.all().delete()
                code, body = send(7)
                self.assertEqual((code, body['status'], body['scan_type']), (201, 'success', 'IN'))
                self.assertEqual(body['message'], 'Welcome, Abel!')
                self.assertEqual(send(7)[0], 429)
                self.assertEqual(send(55)[0], 404)
                Employee.objects.update(employment_status='TERMINATED')
                code, body = send(7)
                self.assertEqual((code, body['status'], body['reason']), (403, 'refused', 'not_employed'))
                Employee.objects.update(employment_status='ACTIVE')
                self.assertEqual(
                    set(BiometricScanEvent.objects.values_list('reason', flat=True)),
                    {'accepted', 'too_soon', 'unknown_finger', 'not_employed'},
                )
                self.assertEqual(AttendanceLog.objects.count(), 1)
                for bad in (None, 'seven', -1, 10 ** 20):
                    self.assertEqual(send(bad)[0], 400)

    def test_lines_from_a_serial_port(self):
        service = HardwareService()
        for line in ('MATCH:7:90', 'MATCH:7:90', 'MATCH:55:90'):
            service.process_message(self.reader, line)
        self.assertEqual(
            sorted(BiometricScanEvent.objects.values_list('reason', flat=True)),
            ['accepted', 'too_soon', 'unknown_finger'],
        )
        self.assertEqual(AttendanceLog.objects.count(), 1)

    def test_the_simulator_marks_what_it_makes(self):
        day = timezone.localdate() - timedelta(days=1)
        response = self.hr.post('/api/testing/simulate-scan/', {
            'employee_id': self.employee.pk, 'date': day.isoformat(), 'scan_time': '08:00', 'scan_type': 'IN',
        }, content_type='application/json')
        self.assertEqual(response.status_code, 201)
        log = AttendanceLog.objects.get()
        self.assertEqual((log.verification_status, log.source), ('BYPASSED', 'MANUAL'))
        self.assertEqual(timezone.localtime(log.timestamp).strftime('%H:%M'), '08:00')

    def test_a_pc_program_can_say_when_the_finger_was_read(self):
        when = timezone.now() - timedelta(hours=3)
        response = Client().post('/devices/api/v2/attendance/', {
            'fingerprint_id': 7, 'event_id': 'x', 'timestamp': when.isoformat(), 'sequence_number': 41,
            'clock_reliable': True,
        }, content_type='application/json', headers={'Authorization': f'Bearer {self.key}'})
        self.assertEqual(response.status_code, 201, response.content)
        event = BiometricScanEvent.objects.get()
        self.assertEqual((event.timestamp, event.sequence_number, event.clock_reliable), (when, 41, True))
        self.assertEqual(AttendanceLog.objects.get().timestamp, when)

    def test_the_diary_of_the_reader(self):
        self.scan(event_id='x')
        line = DeviceEvent.objects.get()
        self.assertEqual((line.employee, line.payload['event_id']), (self.employee, 'x'))


class PcProgramTests(TestCase):
    """device_client/: a scan leaves the computer only after a definite answer."""

    def client_with(self, *answers):
        import sys
        from pathlib import Path

        from django.conf import settings
        sys.path.insert(0, str(Path(settings.BASE_DIR).parent))
        self.addCleanup(sys.path.pop, 0)
        from device_client.bridge import DeviceClient

        client = DeviceClient.__new__(DeviceClient)
        client.sent, client.queue = [], []
        answers = iter(answers)

        def post(url, body=None, timeout=0):
            client.sent.append(body)
            return next(answers)

        def enqueue(kind, data):
            client.queue.append({'event_type': kind, 'data': data, 'event_id': str(len(client.queue))})

        def mark_sent(event_id):
            client.queue = [entry for entry in client.queue if entry['event_id'] != event_id]

        client.api = SimpleNamespace(post=post)
        client.offline_queue = SimpleNamespace(
            enqueue=enqueue, mark_sent=mark_sent, mark_failed=lambda event_id: None,
            get_pending=lambda: list(client.queue), count=1,
        )
        return client

    def test_kept_until_the_server_answers(self):
        for no_answer in ((0, {}), (500, {}), (502, {})):
            with self.subTest(answer=no_answer):
                client = self.client_with(no_answer, no_answer, (200, {'status': 'duplicate'}))
                client.send_attendance(7)
                self.assertEqual(len(client.queue), 1)
                client.sync_offline_queue()
                self.assertEqual(len(client.queue), 1)
                client.sync_offline_queue()
                self.assertEqual(client.queue, [])
                self.assertEqual(len({scan['event_id'] for scan in client.sent}), 1)
                self.assertIn('timestamp', client.sent[-1])

    def test_the_result_of_an_enrollment_is_kept_too(self):
        client = self.client_with((0, {}), (200, {}))
        client.active_enrollment = {'id': 5, 'fingerprint_id': 3}
        client.process_message('REG_SUCCESS:3')
        self.assertEqual([entry['event_type'] for entry in client.queue], ['enrollment_complete'])
        client.sync_offline_queue()
        self.assertEqual(client.queue, [])

    def test_a_refusal_is_an_answer(self):
        for answer in ((403, {'status': 'refused'}), (404, {'status': 'unknown'}), (429, {'status': 'cooldown'})):
            client = self.client_with(answer)
            client.send_attendance(7)
            self.assertEqual(client.queue, [])
