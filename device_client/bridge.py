"""SmartAttend Device Client — main entry point.

Connects to the SmartAttend cloud API and an Arduino fingerprint sensor.
Handles pairing, authentication, heartbeat, enrollment, and attendance.
"""

import argparse
import json
import threading
import time
from datetime import datetime, timezone

from device_client.api_client import DjangoApiClient
from device_client.config import (
    HEARTBEAT_INTERVAL,
    ENROLLMENT_POLL_INTERVAL,
    get_api_key,
    get_api_url,
    get_device_id,
    get_serial_port,
    is_paired,
    load_device_config,
    save_device_config,
)
from device_client.offline_queue import OfflineQueue
from device_client.serial_reader import SerialReader


#: Answers that settle a scan. Sending it again would change nothing.
SETTLED = {'success', 'duplicate', 'cooldown', 'unknown', 'refused'}

#: The same for the result of an enrollment: done, not ours, unknown, or given up.
ENROLLMENT_SETTLED = {200, 201, 403, 404, 409}


class DeviceClient:
    """Main Device Client that bridges Arduino and SmartAttend Cloud."""

    def __init__(self, api_url=None, api_key=None, serial_port='', baudrate=9600):
        self.api_url = api_url or get_api_url()
        self.api_key = api_key or get_api_key()
        self.serial_port = serial_port or get_serial_port()
        self.baudrate = baudrate
        self.running = True
        self.active_enrollment = None
        self.api = DjangoApiClient(self.api_url, self.api_key)
        self.serial = SerialReader(self.serial_port, self.baudrate)
        self.offline_queue = OfflineQueue()
        self.firmware_version = ''
        self.template_count = 0

    # ─── Pairing ───────────────────────────────────────────────────────

    def pair(self, pairing_code: str) -> dict:
        """Complete device pairing using a pairing code.

        Args:
            pairing_code: The 16-character pairing code from the HR dashboard.

        Returns:
            Dict with pairing result.
        """
        temp_api = DjangoApiClient(self.api_url)
        status, body = temp_api.post('devices/api/v2/pair/', {
            'client_version': '1.0.0',
        }, timeout=15)

        if status == 0:
            return {'status': 'error', 'message': 'Cannot reach server. Check your internet connection.'}

        if status != 200:
            return {'status': 'error', 'message': body.get('error', 'Pairing failed')}

        # The pairing code is sent via Bearer token
        temp_api_with_code = DjangoApiClient(self.api_url)
        import requests
        url = f"{self.api_url.rstrip('/')}/devices/api/v2/pair/"
        try:
            resp = requests.post(
                url,
                json={'client_version': '1.0.0'},
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {pairing_code}',
                },
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                # Save the credentials
                self.api_key = data['api_key']
                self.api = DjangoApiClient(self.api_url, self.api_key)

                save_device_config({
                    'api_url': self.api_url,
                    'api_key': self.api_key,
                    'device_id': data.get('device_id', ''),
                    'serial_port': self.serial_port,
                })
                return {'status': 'paired', 'organization': data.get('organization', '')}
            else:
                data = resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {}
                return {'status': 'error', 'message': data.get('error', 'Pairing failed')}
        except requests.exceptions.ConnectionError:
            return {'status': 'error', 'message': 'Cannot reach server. Check your internet connection.'}
        except Exception as exc:
            return {'status': 'error', 'message': str(exc)}

    # ─── Heartbeat ─────────────────────────────────────────────────────

    def send_heartbeat(self):
        """Send heartbeat to the server with device status."""
        status, body = self.api.post('devices/api/v2/heartbeat/', {
            'client_version': '1.0.0',
            'firmware_version': self.firmware_version,
            'template_count': self.template_count,
        }, timeout=10)

        if status in (200, 201):
            # Server may send pending commands or enrollments in heartbeat response
            commands = body.get('commands', [])
            for cmd in commands:
                self._handle_command_from_server(cmd)

            enrollment = body.get('enrollment')
            if enrollment and not self.active_enrollment:
                self._handle_enrollment_from_server(enrollment)

            return True
        return False

    # ─── Enrollment ────────────────────────────────────────────────────

    def poll_enrollment_queue(self):
        """Poll for pending enrollment requests."""
        if self.active_enrollment is not None:
            return

        status, body = self.api.get('devices/api/v2/enrollment/next/')
        if status != 200 or body.get('status') != 'ok':
            return

        request_data = body.get('request', {})
        if not request_data:
            return

        self.active_enrollment = request_data
        fingerprint_id = request_data.get('fingerprint_id')
        self.serial.write(f"ENROLL:{fingerprint_id}")
        print(f"Dispatched enrollment #{request_data.get('id')} for {request_data.get('name')} (fp_id={fingerprint_id})")

    def complete_enrollment(self):
        if not self.active_enrollment:
            return
        request_id = self.active_enrollment.get('id')
        status, body = self.api.post(f'devices/api/v2/enrollment/{request_id}/complete/')
        if status not in ENROLLMENT_SETTLED:
            self.offline_queue.enqueue('enrollment_complete', {'enrollment_id': request_id})
        self.active_enrollment = None

    def fail_enrollment(self, message):
        if not self.active_enrollment:
            return
        request_id = self.active_enrollment.get('id')
        status, body = self.api.post(f'devices/api/v2/enrollment/{request_id}/fail/', {'message': message})
        if status not in ENROLLMENT_SETTLED:
            self.offline_queue.enqueue('enrollment_fail', {'enrollment_id': request_id, 'message': message})
        self.active_enrollment = None

    # ─── Attendance ────────────────────────────────────────────────────

    def send_attendance(self, fingerprint_id: int):
        """Send attendance event to the server with idempotency key."""
        import uuid
        event_id = str(uuid.uuid4())
        scanned_at = datetime.now(timezone.utc).isoformat()
        scan = {'fingerprint_id': fingerprint_id, 'event_id': event_id}

        status, body = self.api.post('devices/api/v2/attendance/', scan, timeout=10)

        if status in (200, 201):
            print(f"Attendance synced: fp_id={fingerprint_id}, event_id={event_id}: {body.get('message', '')}")
        elif body.get('status') in SETTLED:
            print(f"Scan not counted: {body.get('error') or body.get('message', '')}")
        else:
            # Unreachable, or the server failed: keep the scan until it answers.
            # The server uses its own clock for a scan that arrives at once. One that
            # arrives later must say when the finger was read.
            self.offline_queue.enqueue('attendance', {**scan, 'timestamp': scanned_at})
            print(f"No answer from the server ({status}). Event queued locally (event_id={event_id})")

    # ─── Offline Sync ──────────────────────────────────────────────────

    def sync_offline_queue(self):
        """Synchronize locally queued events with the server."""
        if self.offline_queue.count == 0:
            return

        pending = self.offline_queue.get_pending()
        synced = 0
        for entry in pending:
            event_type = entry['event_type']
            data = entry['data']
            event_id = entry['event_id']

            if event_type == 'attendance':
                status, body = self.api.post('devices/api/v2/attendance/', data, timeout=10)
                if status in (200, 201) or body.get('status') in SETTLED:
                    self.offline_queue.mark_sent(event_id)
                    synced += 1
                else:
                    self.offline_queue.mark_failed(event_id)

            elif event_type == 'enrollment_complete':
                status, body = self.api.post(
                    f"devices/api/v2/enrollment/{data['enrollment_id']}/complete/",
                )
                if status in ENROLLMENT_SETTLED:
                    self.offline_queue.mark_sent(event_id)
                    synced += 1
                else:
                    self.offline_queue.mark_failed(event_id)

            elif event_type == 'enrollment_fail':
                status, body = self.api.post(
                    f"devices/api/v2/enrollment/{data['enrollment_id']}/fail/",
                    {'message': data.get('message', 'Failed')},
                )
                if status in ENROLLMENT_SETTLED:
                    self.offline_queue.mark_sent(event_id)
                    synced += 1
                else:
                    self.offline_queue.mark_failed(event_id)

        if synced > 0:
            print(f"Synced {synced} offline event(s) to server")

    # ─── Message Processing ────────────────────────────────────────────

    def process_message(self, raw: str):
        """Process a raw message from the Arduino."""
        parts = raw.split(':')
        kind = parts[0]

        if kind == 'MATCH' or (kind == 'ATTENDANCE' and len(parts) > 1 and parts[1] == 'MATCH'):
            fp_id = int(parts[2] if kind == 'ATTENDANCE' else parts[1])
            self.send_attendance(fp_id)

        elif kind in ('REG_SUCCESS', 'SUCCESS_ENROLL'):  # the sketch sends the first one
            fp_id = int(parts[1]) if len(parts) > 1 else None
            wanted = self.active_enrollment and self.active_enrollment.get('fingerprint_id')
            if fp_id in (None, wanted):
                self.complete_enrollment()
            else:
                self.fail_enrollment(f'The reader stored slot {fp_id}, but {wanted} was asked for')

        elif kind in ('REG_FAILED', 'ENROLL_FAIL'):
            msg = parts[1] if len(parts) > 1 else 'Enrollment failed'
            self.fail_enrollment(msg)

        elif kind == 'ERROR':
            msg = parts[1] if len(parts) > 1 else raw
            print(f"Arduino error: {msg}")
            if self.active_enrollment:
                self.fail_enrollment(msg)

        elif kind == 'STATUS':
            if len(parts) >= 4:
                self.firmware_version = parts[3]
                self.template_count = int(parts[2]) if parts[2].isdigit() else 0

        elif kind == 'ENROLL_PROGRESS':
            msg = parts[2] if len(parts) > 2 else raw
            print(f"Enrollment progress: {msg}")
            self._relay_progress_to_server(msg)

    def _relay_progress_to_server(self, message: str):
        """Relay enrollment progress to the server for live dashboard updates."""
        if not self.active_enrollment:
            return
        enrollment_id = self.active_enrollment.get('id')
        if not enrollment_id:
            return
        self.api.post('devices/api/v2/message/', {
            'message': f'ENROLL_PROGRESS:{enrollment_id}:{message}',
        })

    # ─── Command Handling ──────────────────────────────────────────────

    def _handle_command_from_server(self, cmd_data: dict):
        """Handle a command received from the server (via heartbeat)."""
        command = cmd_data.get('command', '')
        cmd_id = cmd_data.get('id')

        raw_command = cmd_data.get('raw_command', '')
        if raw_command:
            self.serial.write(raw_command)
            if cmd_id:
                self.api.post(f'devices/api/v2/commands/{cmd_id}/ack/', {'status': 'sent'})
            print(f"Command sent to Arduino: {raw_command}")

    def _handle_enrollment_from_server(self, enrollment_data: dict):
        """Handle enrollment request received from the server."""
        self.active_enrollment = enrollment_data
        fingerprint_id = enrollment_data.get('fingerprint_id')
        self.serial.write(f"ENROLL:{fingerprint_id}")
        print(f"Enrollment dispatched: {enrollment_data.get('name')} (fp_id={fingerprint_id})")

    # ─── Main Loops ────────────────────────────────────────────────────

    def _heartbeat_loop(self):
        """Send periodic heartbeats."""
        while self.running:
            try:
                self.send_heartbeat()
                self.sync_offline_queue()
            except Exception as exc:
                print(f"Heartbeat error: {exc}")
            time.sleep(HEARTBEAT_INTERVAL)

    def _enrollment_poll_loop(self):
        """Poll for enrollment requests periodically."""
        while self.running:
            try:
                self.poll_enrollment_queue()
            except Exception as exc:
                print(f"Enrollment poll error: {exc}")
            time.sleep(ENROLLMENT_POLL_INTERVAL)

    def _serial_loop(self):
        """Read and process serial messages from Arduino."""
        while self.running:
            line = self.serial.read_line()
            if line:
                self.process_message(line)
            time.sleep(0.05)

    def run(self):
        """Main run loop."""
        print("=" * 60)
        print("SmartAttend Device Client v1.0.0")
        print("=" * 60)

        if not self.api_key:
            print("ERROR: No API key configured. Run with --pair <code> first.")
            return

        # Detect Arduino
        if not self.serial.port:
            print("Scanning for Arduino...")
            detected = SerialReader.detect_arduino_port()
            if detected:
                self.serial.port = detected
                print(f"Arduino detected on {detected}")
            else:
                print("No Arduino detected. Please connect an Arduino and try again.")
                return

        # Connect to Arduino
        print(f"Connecting to Arduino on {self.serial.port}...")
        if not self.serial.connect():
            print(f"Failed to connect to {self.serial.port}. Check USB connection.")
            return
        print("Arduino connected!")

        # Start threads
        heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        heartbeat_thread.start()

        enrollment_thread = threading.Thread(target=self._enrollment_poll_loop, daemon=True)
        enrollment_thread.start()

        print("Listening for fingerprint events...")
        print("Press Ctrl+C to stop.\n")

        try:
            self._serial_loop()
        except KeyboardInterrupt:
            print("\nShutting down...")
        finally:
            self.running = False
            self.serial.close()


def main():
    parser = argparse.ArgumentParser(
        description='SmartAttend Device Client',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Pair a new device:
  python -m device_client.bridge --pair PAIR-7K4X-92MP

  # Run the client (after pairing):
  python -m device_client.bridge

  # Run with specific port:
  python -m device_client.bridge --port /dev/ttyUSB0

  # Run with specific server:
  python -m device_client.bridge --server https://my-server.com/api
""",
    )
    parser.add_argument('--pair', metavar='CODE', help='Pairing code to register this device')
    parser.add_argument('--server', default=get_api_url(), help='SmartAttend server URL')
    parser.add_argument('--port', default=get_serial_port(), help='Serial port (auto-detect if empty)')
    parser.add_argument('--baudrate', type=int, default=9600, help='Serial baud rate')
    parser.add_argument('--list-ports', action='store_true', help='List available serial ports')
    args = parser.parse_args()

    if args.list_ports:
        print("Available serial ports:")
        for p in SerialReader.list_available_ports():
            marker = " [Arduino]" if p['is_arduino'] else ""
            print(f"  {p['device']:20s} {p['description']}{marker}")
        return

    if args.pair:
        print(f"Pairing device with code: {args.pair}")
        print(f"Server: {args.server}")
        client = DeviceClient(api_url=args.server)
        result = client.pair(args.pair)
        if result['status'] == 'paired':
            print(f"\n✓ Device paired successfully!")
            print(f"  Organization: {result.get('organization', 'Unknown')}")
            print(f"  Credentials saved to device_config.json")
            print(f"\nRun without --pair to start the client.")
        else:
            print(f"\n✗ Pairing failed: {result.get('message', 'Unknown error')}")
        return

    if not is_paired():
        print("Device is not paired. Run with --pair <code> first.")
        print("Get the pairing code from the SmartAttend admin dashboard.")
        return

    client = DeviceClient(
        api_url=args.server,
        serial_port=args.port,
        baudrate=args.baudrate,
    )
    client.run()


if __name__ == '__main__':
    main()
