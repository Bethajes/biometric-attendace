# Device protocol, version 1

How a network terminal talks to the server. Firmware (phase 7) and server (phase 9) are both built from this page.

> [!IMPORTANT]
> The six addresses below do not exist on the server yet. What exists is the part behind them: one service that stores every scan, decides, and gives the reason codes on this page (`backend/attendance/services/ingestion.py`). No terminal has been built or tested. Today's readers use the older addresses in [device-architecture.md](device-architecture.md).

The exact shape of every message is in [device-protocol.schema.json](device-protocol.schema.json). An automatic check compares every example on this page with it, and a test compares the reason codes with the server.

## Rules

1. **HTTPS only.** The terminal checks the certificate and the host name of the server, and sends nothing if the check fails.
2. **The terminal never names a person.** It sends the slot that its sensor matched. The server finds the person.
3. **No fingerprint leaves the terminal:** no image, no template.
4. **Store first, send second.** An event gets its UUID and running number, and is in permanent storage with both, before the first attempt to send it. It keeps them for every later attempt.
5. **Delete only after an answer.** An event may be deleted only when the server answered `accepted`, `duplicate` or `refused` for its `event_id`. Anything else means: keep it and send it again.
6. **The server decides between in and out.** Without a connection, the terminal may show its own guess as "not confirmed yet", and sends it as `offline_guess`. The server does not use it to decide.
7. **Times carry their offset,** such as `2027-01-04T08:01:12+03:00`, and say when the finger was read, not when it was sent.
8. **The terminal says whether its clock could be trusted** at that moment. It could not after the clock lost its power, until the time was set again.
9. **Unknown fields are ignored** on both sides, so that either side can be updated first.

## Addresses

All are `POST` under `/api/v1/devices/`, with JSON in both directions.

| Address | Purpose | Signs in with |
| --- | --- | --- |
| `register/` | Turn a one-time code into a key. Once in the life of a terminal. | The code |
| `authenticate/` | Turn the key into a token that works for one hour | The key |
| `events/` | Send one event at once | The token |
| `sync/` | Send up to 50 stored events, oldest first | The token |
| `configuration/` | Get the settings | The token |
| `heartbeat/` | Report health, get the time and the commands that wait. Every 60 seconds. | The token |

A key and a token go into the header `Authorization: Bearer <value>`, never into the address.

### register

An administrator adds the terminal and gets a code. It works once, for 15 minutes, and is typed on the terminal. The code belongs to one organization, so the terminal never says where it belongs.

```json register.request
{"protocol": 1, "code": "K7QF-2M9X", "hardware_id": "A0B1C2D3E4F5", "model": "terminal-s3", "firmware_version": "1.0.0", "template_capacity": 1500}
```

```json register.response
{"device_id": "7f0c2a52-5a0e-4a53-9f0a-0d3c1d4a6b11", "key": "example-only-not-a-real-key", "server_time": "2027-01-04T05:00:00+00:00"}
```

The key is shown in this answer only, because the server keeps nothing but its hash. The terminal keeps it in encrypted storage. Each terminal has its own.

### authenticate

```json authenticate.request
{"protocol": 1, "device_id": "7f0c2a52-5a0e-4a53-9f0a-0d3c1d4a6b11", "new_key_wanted": false}
```

```json authenticate.response
{"token": "example-only-not-a-real-token", "expires_in": 3600, "new_key": null, "server_time": "2027-01-04T05:00:01+00:00"}
```

**Changing the key.** When the settings say `"change_key": true`, the terminal sends `"new_key_wanted": true`, stores the `new_key` of the answer, and signs in with it. The old key works until the new one has been used once, so a power cut in between locks nobody out. A terminal never has more than two keys.

### events

```json events.request
{"protocol": 1, "event": {"type": "scan", "event_id": "0b0f7c1e-3c55-4a86-9a5e-0d8e9f5b7a10", "sequence_number": 1842, "scanned_at": "2027-01-04T08:01:12+03:00", "clock_reliable": true, "slot": 17, "score": 143, "offline_guess": null}}
```

```json events.response
{"result": {"event_id": "0b0f7c1e-3c55-4a86-9a5e-0d8e9f5b7a10", "outcome": "accepted", "reason": "accepted", "scan_type": "IN", "display_name": "Abebe", "message": "Welcome, Abebe!"}, "server_time": "2027-01-04T05:01:13+00:00"}
```

An event has one of two types:

- `scan`: a finger that the sensor matched, or `"slot": null` for a finger that it did not know.
- `command_result`: what became of a command, such as an enrollment. It travels the same way, so an outage cannot lose it.

### sync

The same events in a list. Each gets its own answer, in the same order. One bad event never holds up the others.

```json sync.request
{"protocol": 1, "events": [
  {"type": "scan", "event_id": "5f4c0f0e-9f0b-4f0c-8a0b-6f1f0f7d2c01", "sequence_number": 1843, "scanned_at": "2027-01-04T12:30:05+03:00", "clock_reliable": true, "slot": 17, "score": 120, "offline_guess": "OUT"},
  {"type": "scan", "event_id": "c2b0a8de-6a52-4f5e-8a68-0b7c9c1f4e02", "sequence_number": 1844, "scanned_at": "2027-01-04T12:30:09+03:00", "clock_reliable": true, "slot": 17, "score": 118, "offline_guess": null},
  {"type": "command_result", "event_id": "e9a1b6f4-1d7d-4d0e-b7c5-2f6a3c8d9e03", "sequence_number": 1845, "scanned_at": "2027-01-04T12:41:40+03:00", "clock_reliable": true, "command_id": "b7f9c3d2-0e5a-4c1b-9d8f-1a2b3c4d5e6f", "succeeded": true, "detail": ""}
]}
```

```json sync.response
{"results": [
  {"event_id": "5f4c0f0e-9f0b-4f0c-8a0b-6f1f0f7d2c01", "outcome": "duplicate", "reason": "accepted", "scan_type": "OUT", "display_name": "Abebe", "message": "Already received."},
  {"event_id": "c2b0a8de-6a52-4f5e-8a68-0b7c9c1f4e02", "outcome": "refused", "reason": "too_soon", "scan_type": null, "display_name": null, "message": "The same finger was read a moment ago."},
  {"event_id": "e9a1b6f4-1d7d-4d0e-b7c5-2f6a3c8d9e03", "outcome": "accepted", "reason": "accepted", "scan_type": null, "display_name": null, "message": ""}
], "server_time": "2027-01-04T09:45:00+00:00"}
```

The terminal sends the next 50 only after this answer. When a fresh scan happens while old ones wait, it joins the end of the list, so that the server sees them in the order in which they happened.

### configuration

```json configuration.request
{"protocol": 1, "version": 3}
```

```json configuration.response
{"version": 4, "name": "Main entrance", "timezone": "Africa/Addis_Ababa", "language": "am", "repeat_seconds": 60, "heartbeat_seconds": 60, "change_key": false}
```

`repeat_seconds` is how long the terminal ignores a finger that stays on the glass. The server checks this again by itself.

### heartbeat

```json heartbeat.request
{"protocol": 1, "device_time": "2027-01-04T08:02:00+03:00", "clock_reliable": true, "firmware_version": "1.0.0", "configuration_version": 4, "pending_events": 0, "last_sequence_number": 1845, "storage_free_percent": 97, "templates_used": 64, "battery_percent": 88, "on_mains": true, "case_open": false, "last_error": null}
```

```json heartbeat.response
{"server_time": "2027-01-04T05:02:00+00:00", "configuration_version": 4, "commands": [{"command_id": "b7f9c3d2-0e5a-4c1b-9d8f-1a2b3c4d5e6f", "type": "enroll", "slot": 65, "display_name": "Sara", "expires_at": "2027-01-04T05:07:00+00:00"}]}
```

The terminal sets its clock from `server_time` when the two differ by more than 2 seconds.

There are four commands, and there will be none that runs free text: `enroll` and `delete` (both with a `slot`), `restart`, and `update_configuration`. The server gives a command again until its result arrives, so the terminal remembers the last commands that it finished and does not repeat one. An enrollment counts as done only when its `command_result` has arrived.

Slots are numbered from 1 to `template_capacity`. If the sensor counts from 0, the firmware converts.

## Answers for an event

| `outcome` | Meaning | The terminal |
| --- | --- | --- |
| `accepted` | Stored and counted | Deletes the event |
| `duplicate` | This `event_id` was decided before. `reason` says how. | Deletes the event |
| `refused` | Stored on the server, not counted. `reason` says why. | Deletes the event |
| `retry` | The server could not decide | Keeps it and sends it again |

| `reason` | When |
| --- | --- |
| `accepted` | The event counts |
| `unknown_finger` | Nobody has this slot, or the sensor did not know the finger |
| `too_soon` | The same person within the waiting time, normally 60 seconds |
| `not_employed` | The person has left or is suspended |
| `other_organization` | The person belongs to another organization than the terminal |
| `ambiguous_slot` | More than one person could have this slot. Enroll the finger again. |
| `just_enrolled` | The finger was still on the glass after enrolling |
| `device_disabled` | The terminal is switched off on the server |
| `time_in_future` | The scan is more than 5 minutes ahead of the server. The clock is wrong. |
| `employee_mismatch` | Only for the older addresses, which may name a person |
| `server_error` | Only with `retry` |

A refused scan is not lost. The server keeps every one as a raw scan with its reason.

## When the whole request fails

```json error.response
{"error": {"code": "token_expired", "message": "Sign in again."}}
```

| Status | The terminal |
| --- | --- |
| 400 | Keeps the events. A batch is sent again one by one, so that one bad event does not stop the rest. |
| 401 | Signs in again. If the key is refused too, it keeps all events, shows "Not connected to the server" and tries once an hour. |
| 413 | Sends half as many events |
| 429 | Waits as long as `Retry-After` says |
| 5xx, no answer, or an answer that is not this JSON | Keeps the events and tries again after 5, 10, 20, ... seconds, at most 5 minutes, with up to a quarter added at random |

The last row matters: a Wi-Fi sign-in page can answer 200 with a web page. Only an `outcome` for the right `event_id` allows a deletion.

When the storage is full, the terminal stops accepting scans and says so. It never overwrites an event that has no answer.

## Limits that are known

- **Scans that arrive late.** The server chooses in or out from the scans it has at that moment. If a late scan belongs between two others, the later ones are not decided again yet. That belongs to phase 5.
- **An unreliable clock.** The server stores `clock_reliable`, and does not treat such scans differently yet. Also phase 5.
- **Two terminals.** Fingers are stored per sensor, so a person who uses two terminals enrolls on both.
- **A stolen key** works until an administrator revokes it. The server keeps only a hash, so it cannot check a signature made with the key. A certificate for each terminal is a possible later step.
