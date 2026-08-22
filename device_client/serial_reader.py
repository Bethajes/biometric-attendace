"""Serial port reader with automatic Arduino detection.

Supports Windows (COM ports) and Linux (/dev/ttyUSB*, /dev/ttyACM*).
"""

import re
import threading
import time

import serial
import serial.tools.list_ports


class SerialReader:
    """Thread-safe serial connection to an Arduino device."""

    # Patterns that identify Arduino-compatible serial devices
    ARDUINO_PATTERNS = [
        re.compile(r'CH340', re.IGNORECASE),       # CH340 USB-serial
        re.compile(r'CP210', re.IGNORECASE),        # CP2102/CP2104
        re.compile(r'FTDI', re.IGNORECASE),         # FTDI
        re.compile(r'Arduino', re.IGNORECASE),      # Arduino IDE
        re.compile(r'1A86', re.IGNORECASE),         # CH340 VID
        re.compile(r'2341', re.IGNORECASE),         # Arduino VID
    ]

    def __init__(self, port: str = '', baudrate: int = 9600, timeout: float = 1.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.serial_conn = None
        self.lock = threading.Lock()

    @classmethod
    def detect_arduino_port(cls) -> str:
        """Scan available serial ports and return the first Arduino-compatible port.

        Returns empty string if no Arduino is found.
        """
        ports = serial.tools.list_ports.comports()
        for port_info in ports:
            description = port_info.description or ''
            manufacturer = getattr(port_info, 'manufacturer', '') or ''
            hwid = port_info.hwid or ''

            for pattern in cls.ARDUINO_PATTERNS:
                if (pattern.search(description) or
                    pattern.search(manufacturer) or
                    pattern.search(hwid)):
                    return port_info.device

        # Fallback: on Linux, try /dev/ttyUSB0 if it exists
        import os
        if os.path.exists('/dev/ttyUSB0'):
            return '/dev/ttyUSB0'
        if os.path.exists('/dev/ttyACM0'):
            return '/dev/ttyACM0'

        return ''

    @classmethod
    def list_available_ports(cls):
        """Return a list of available serial ports with descriptions."""
        ports = serial.tools.list_ports.comports()
        return [
            {
                'device': p.device,
                'description': p.description,
                'manufacturer': getattr(p, 'manufacturer', '') or '',
                'is_arduino': any(
                    pat.search(p.description or '') or
                    pat.search(getattr(p, 'manufacturer', '') or '')
                    for pat in cls.ARDUINO_PATTERNS
                ),
            }
            for p in sorted(ports, key=lambda x: x.device)
        ]

    def connect(self) -> bool:
        """Open the serial port connection."""
        if not self.port:
            self.port = self.detect_arduino_port()
            if not self.port:
                return False

        try:
            self.serial_conn = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
            time.sleep(2)  # Arduino reset debounce
            return True
        except Exception:
            return False

    def write(self, command: str) -> bool:
        if not self.serial_conn or not self.serial_conn.is_open:
            return False
        try:
            with self.lock:
                self.serial_conn.write((command + '\n').encode('utf-8'))
            return True
        except Exception:
            return False

    def read_line(self):
        if not self.serial_conn or not self.serial_conn.is_open:
            return None
        try:
            if self.serial_conn.in_waiting > 0:
                return self.serial_conn.readline().decode('utf-8', errors='replace').strip()
        except Exception:
            return None
        return None

    def close(self):
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.close()

    @property
    def is_connected(self) -> bool:
        return self.serial_conn is not None and self.serial_conn.is_open

    def reconnect(self) -> bool:
        """Attempt to reconnect to the serial port."""
        self.close()
        time.sleep(1)
        return self.connect()
