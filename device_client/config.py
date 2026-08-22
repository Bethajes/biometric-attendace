"""Device Client configuration.

Configuration is loaded from environment variables and/or a local
config file created after successful pairing.
"""

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / 'device_config.json'

# ─── Server Connection ────────────────────────────────────────────────
API_URL = os.getenv('SMARTATTEND_API_URL', os.getenv('DEVICE_API_URL', 'http://127.0.0.1:8000/'))

# ─── Device Credentials (set after pairing) ──────────────────────────
DEVICE_ID = os.getenv('SMARTATTEND_DEVICE_ID', os.getenv('DEVICE_ID', ''))
API_KEY = os.getenv('SMARTATTEND_API_KEY', '')

# ─── Serial Port ──────────────────────────────────────────────────────
SERIAL_PORT = os.getenv('SMARTATTEND_SERIAL_PORT', os.getenv('DEVICE_SERIAL_PORT', ''))
BAUDRATE = int(os.getenv('SMARTATTEND_BAUDRATE', os.getenv('DEVICE_BAUDRATE', '9600')))

# ─── Feature Flags ────────────────────────────────────────────────────
FACE_RECOGNITION_ENABLED = os.getenv('FACE_RECOGNITION_ENABLED', 'False').lower() in ('1', 'true', 'yes')
FINGERPRINT_ENABLED = os.getenv('FINGERPRINT_ENABLED', 'True').lower() in ('1', 'true', 'yes')

# ─── Timing ───────────────────────────────────────────────────────────
HEARTBEAT_INTERVAL = int(os.getenv('SMARTATTEND_HEARTBEAT_INTERVAL', '30'))
ENROLLMENT_POLL_INTERVAL = int(os.getenv('SMARTATTEND_ENROLLMENT_POLL_INTERVAL', '3'))


def load_device_config():
    """Load saved device configuration from disk."""
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, 'r') as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_device_config(config):
    """Persist device configuration to disk."""
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=2)


def get_api_key():
    """Get the device API key, checking env var first, then config file."""
    if API_KEY:
        return API_KEY
    cfg = load_device_config()
    return cfg.get('api_key', '')


def get_device_id():
    """Get the device identifier, checking env var first, then config file."""
    if DEVICE_ID:
        return DEVICE_ID
    cfg = load_device_config()
    return cfg.get('device_id', '')


def get_api_url():
    """Get the API base URL."""
    return API_URL


def get_serial_port():
    """Get the serial port, checking env var first, then config file."""
    if SERIAL_PORT:
        return SERIAL_PORT
    cfg = load_device_config()
    return cfg.get('serial_port', '')


def is_paired():
    """Check if the device has been paired (has API key)."""
    return bool(get_api_key())
