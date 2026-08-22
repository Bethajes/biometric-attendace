"""Run the SmartAttend Device Client as a module.

Usage:
    python -m device_client
    python -m device_client --pair PAIR-7K4X-92MP
    python -m device_client --list-ports
"""

from device_client.bridge import main

if __name__ == '__main__':
    main()
