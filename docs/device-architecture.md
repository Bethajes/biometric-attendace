# Devices and fingerprint reader

How today's USB reader and the server work together since phase 2, checked on 2 January 2027. The protocol for the coming network terminal is in [device-protocol.md](device-protocol.md).

> [!IMPORTANT]
> No physical reader was available. The results below come from the real firmware source, compiled for a PC and run against a simulated sensor. They show how the software behaves. They do not show sensor quality, wiring or timing on real hardware.

## Hardware named in the code

| Item | What the code says |
| --- | --- |
| Board | Arduino Uno, Mega or Nano |
| Sensor | AS608 optical fingerprint sensor, through the Adafruit Fingerprint library |
| Link to the computer | USB serial, 9600 baud |
| Link to the sensor | Serial, 57600 baud, on pins 2 and 3 (`SoftwareSerial(2, 3)`, receive then transmit) |
| Firmware version | 2.0.0 |
| Fingerprint slots | 1 to 127 |

The wiring comment in the sketch describes the two sensor wires the other way round from what the code sets up. Check this on the first real board.

The reader has no network, clock, screen, buzzer or storage for scans. It works only while it is plugged into a computer that is running one of the three programs below. `ESP32_FINGERPRINT` exists as a device type in the database, but there is no firmware for it.

Matching happens inside the sensor. Only the slot number and a score cross the USB cable.

## Three ways to connect it

| | Browser (Web Serial) | Device Client on a PC | Listener on the server |
| --- | --- | --- | --- |
| Start it | "Connect" in the web app, in Chrome or Edge, while an HR officer or administrator is signed in | `python -m device_client` | `python manage.py listen_devices` |
| Connect | Works | Pairing with a code fails. Works with a [key made in Django admin](access-control.md#fingerprint-readers) | Works |
| Enroll a finger | Works | Works | Works |
| Scan while online | Works | Works | Works |
| Scan during an outage | Lost | Kept, then saved with the time of the scan | Not applicable |

Known faults in this area:

- **Repeated matches.** The reader sends a match about once a second while the finger stays on the glass. The server ignores repeats for 60 seconds.
- **Scans that arrive late** are stored with the right time, but the scans after them are not decided again. So check-in and check-out can be the wrong way round after an outage.
- **The same finger** can be enrolled for two people, because the sketch does not search for an existing match first.

**Update the Device Client together with the server.** A finger now counts as enrolled only when the reader confirms it, and an older Device Client never passes that on.

## Who a slot belongs to

A slot names a person only together with the reader it is in (`BiometricEnrollment`), so two readers can both use slot 5. A new finger names nobody until the reader has confirmed it. A scan within 10 seconds of enrolling does not count, because the finger is still on the glass.

## Serial messages

Lines end with a newline.

| To the reader | Meaning |
| --- | --- |
| `ENROLL:<slot>` | Enroll a finger in this slot |
| `DELETE:<slot>` | Delete one template |
| `DELETE_ALL` | Delete every template |
| `VERIFY:<slot>` | Check a finger against one slot |
| `ATTENDANCE` | Return to attendance mode |
| `DEVICE_STATUS`, `GET_COUNT` | Report mode, template count and version |
| `RESTART` | Restart |

| From the reader | Meaning |
| --- | --- |
| `MATCH:<slot>:<score>` | A known finger |
| `NO_MATCH` | An unknown finger; repeats while it stays on the glass |
| `ENROLL_PRESS_1`, `ENROLL_PRESS_2` | Place the finger; lift it and place it again |
| `REG_SUCCESS:<slot>`, `REG_FAILED:<reason>` | Enrollment result |
| `DELETED:<slot>`, `DELETE_FAIL:<reason>` | Delete result |
| `STATUS:<mode>:<count>:<version>` | Status |
| `ACK:<command>`, `INFO:<text>`, `ERROR:<text>` | Other messages |

The header of the sketch says that older enrollment messages are sent as well. They are not.

## Device Client endpoints

All are under `/devices/api/v2/` and expect `Authorization: Bearer <key>`.

| Address | Method | Purpose |
| --- | --- | --- |
| `pair/` | POST | Exchange a pairing code for a key |
| `heartbeat/` | POST | Report status, receive commands and enrollments |
| `status/` | GET | Read the device's own record |
| `attendance/` | POST | Send a scan: `fingerprint_id`, `event_id`, and if known `timestamp`, `sequence_number` and `clock_reliable` |
| `commands/`, `commands/<id>/ack/` | GET, POST | Fetch and confirm commands |
| `enrollment/next/`, `enrollment/<id>/complete/`, `enrollment/<id>/fail/` | GET, POST | Enrollment |
| `message/` | POST | Forward a raw line from the reader |

The answer for a scan has a `status`: `success`, `duplicate`, `cooldown`, `unknown` or `refused` (with a `reason`). The Device Client keeps a scan until it gets one of these.

The web app has no page that registers a device or shows a pairing code. Django admin registers a device and makes its key.

## Device Client commands

```bash
python -m device_client --pair <CODE>     # first setup
python -m device_client                   # normal use
python -m device_client --list-ports      # show serial ports
```

Scans waiting to be sent are in `device_client/offline_queue.json`. The file is rewritten on every change, so a power cut during a write can lose the scans in it.
