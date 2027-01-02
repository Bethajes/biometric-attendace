# SmartAttend Enterprise Workforce Management System

This repository contains the SmartAttend Django backend, a standalone device client for Arduino fingerprint integration, and firmware for biometric hardware.

- `backend/` — Django application and project code
- `frontend/` — React SPA (served by Django at `/app/`; build with `npm run build`)
- `device_client/` — standalone Python bridge for Arduino communication
- `firmware/` — Arduino sketch for biometric reader
- `docs/` — architecture, deployment, and database documentation

## Getting started

Setup steps and the test command are in [docs/deployment.md](docs/deployment.md#run-it-on-your-own-computer).

## Documentation

| Document | What it covers |
| --- | --- |
| [Implementation plan](docs/implementation-plan.md) | What will be built, in which order, and how existing records stay safe |
| [Architecture](docs/architecture.md) | How the application works today |
| [Database](docs/database.md) | Tables, migrations and what to know before changing them |
| [Devices](docs/device-architecture.md) | The fingerprint reader, its messages and what works |
| [Device protocol](docs/device-protocol.md) | How the coming network terminal will talk to the server |
| [Terminal hardware](docs/hardware-selection.md) | The chosen parts for the new terminal, what to order and what to measure |
| [Fingerprint sensor security](docs/fingerprint-sensor-security.md) | What the chosen sensor does not protect, and what the terminal must do about it |
| [Deployment](docs/deployment.md) | Local setup, Docker and environment variables |
| [cPanel deployment](docs/cpanel-deployment.md) | The live site: setup, updates, backups and what to do when something is wrong |
| [Who may open what](docs/access-control.md) | Roles, sign-in, readers, and the records that cannot be deleted |
| [Work and pay](docs/work-pay-architecture.md) | Salary and schedule setup for an employee |

## Web App
- Legacy Django pages redirect to the React SPA at `/app/` (login: `/app/login/`).
- REST API lives under `/api/` (session + CSRF auth).
- Roles are resolved from groups: names starting with `HR`/`Human Resource` → HR, `Payroll`/`Finance` → payroll; staff/superusers are admins. Everyone else is a plain employee, and sees no records until accounts are linked to employees.
- Payroll periods flow OPEN → CALCULATING → PENDING_APPROVAL → APPROVED → LOCKED → PAID; mutations require HR/payroll/admin roles.
