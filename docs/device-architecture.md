# Devices and fingerprint reader

How the reader and the server work together since the urgent fixes (pull request 2), checked on 1 January 2027.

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
| Enroll a finger | Works | The finger is stored, but the request stays "dispatched" | The finger is stored, but the server never learns it. It keeps asking the reader to enroll, so nobody can clock in. |
| Scan while online | Works | Works | Works, without recording which device it was |
| Scan during an outage | Lost | Kept, then saved with the time of the upload | Not applicable |

Known faults in this area:

- **Different message names.** The sketch reports enrollment with `REG_SUCCESS` and `REG_FAILED`. The Device Client and the listener wait for `SUCCESS_ENROLL` and `ENROLL_FAIL`, so they never see the result. The browser understands the names the sketch uses.
- **Enrolling also clocks the person in.** The finger is still on the sensor when the reader returns to attendance mode.
- **Repeated matches.** The reader sends a match about once a second while the finger stays on the glass. The server ignores repeats for 60 seconds.
- **Scans refused by the server** (an error or a busy answer) are not kept by the Device Client. It stores a scan only when there is no connection at all.
- **Slot 128.** The server can hand out slot 128, which the reader refuses, even when lower slots are free.
- **The same finger** can be enrolled for two people, because the sketch does not search for an existing match first.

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
| `attendance/` | POST | Send a scan: `fingerprint_id` and `event_id` |
| `commands/`, `commands/<id>/ack/` | GET, POST | Fetch and confirm commands |
| `enrollment/next/`, `enrollment/<id>/complete/`, `enrollment/<id>/fail/` | GET, POST | Enrollment |
| `message/` | POST | Forward a raw line from the reader |

The web app has no page that registers a device or shows a pairing code. Django admin registers a device and makes its key.

## Device Client commands

```bash
python -m device_client --pair <CODE>     # first setup
python -m device_client                   # normal use
python -m device_client --list-ports      # show serial ports
```

Scans waiting to be sent are in `device_client/offline_queue.json`. The file is rewritten on every change, so a power cut during a write can lose the scans in it.
