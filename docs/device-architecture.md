# Device Architecture

## Overview

SmartAttend supports two device deployment modes:

1. **Local Serial Devices** — Arduino connected directly to the Django server via USB. Managed by the Hardware Service (`device_manager.services.hardware_service`).
2. **Cloud-Connected Devices** — Arduino connected to a remote computer running the Device Client. The Device Client communicates with Django over HTTPS.

## Flow Diagrams

### Local Serial Device
```
Fingerprint → Arduino → USB Serial → Django (Hardware Service) → Database
```

### Cloud-Connected Device
```
Fingerprint → Arduino → USB Serial → Device Client (Python) → HTTPS → Django (Device API) → Database
```

## Data Model

Cloud devices use the same `BiometricDevice` model with these additional fields:

| Field | Purpose |
|-------|---------|
| `organization` | FK to `Company` — isolates device to one org |
| `location` | Human-readable location string |
| `pairing_code` | Temporary code for initial device pairing |
| `pairing_code_expires_at` | 24-hour expiry for pairing codes |
| `pairing_code_used` | Prevents code reuse |
| `api_key` | Persistent Bearer token prefixed `sa_` |
| `client_version` | Device Client software version |

## Status Lifecycle

```
PENDING → (pairing) → OFFLINE → (heartbeat) → ONLINE
                                           ↘ BUSY (during enrollment)
                                           ↘ STALE (missed heartbeats)
                                           ↘ DISABLED (admin action)
```

## Authentication

- **Pairing**: Device Client sends `Authorization: Bearer <pairing_code>` to `/devices/api/v2/pair/`
- **Authenticated requests**: Device Client sends `Authorization: Bearer <api_key>` to all `/devices/api/v2/*` endpoints

## API Endpoints

| Endpoint | Method | Auth | Purpose |
|----------|--------|------|---------|
| `api/v2/pair/` | POST | Pairing code | Complete device pairing |
| `api/v2/heartbeat/` | POST | API key | Periodic status update |
| `api/v2/status/` | GET | API key | Device self-query |
| `api/v2/attendance/` | POST | API key | Submit fingerprint scan |
| `api/v2/commands/` | GET | API key | Poll for pending commands |
| `api/v2/commands/<id>/ack/` | POST | API key | Acknowledge command |
| `api/v2/enrollment/next/` | GET | API key | Poll for next enrollment |
| `api/v2/enrollment/<id>/complete/` | POST | API key | Report enrollment success |
| `api/v2/enrollment/<id>/fail/` | POST | API key | Report enrollment failure |
| `api/v2/message/` | POST | API key | Relay raw Arduino messages |

## Device Client

Located in `device_client/`. Run with:
```bash
python -m device_client --pair <PAIRING_CODE>   # First-time setup
python -m device_client                          # Normal operation
python -m device_client --list-ports             # Debug serial ports
```

The Device Client handles:
- Serial auto-detection (Windows/Linux)
- Pairing and credential persistence
- Heartbeat with offline event sync
- Enrollment polling and Arduino relay
- Attendance event submission with idempotency keys
- Offline queue for network interruptions
