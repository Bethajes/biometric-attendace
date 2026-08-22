# SmartAttend Enterprise Workforce Management System

This repository contains the SmartAttend Django backend, a standalone device client for Arduino fingerprint integration, and firmware for biometric hardware.

- `backend/` — Django application and project code
- `frontend/` — React SPA (served by Django at `/app/`; build with `npm run build`)
- `device_client/` — standalone Python bridge for Arduino communication
- `firmware/` — Arduino sketch for biometric reader
- `docs/` — architecture, deployment, and database documentation

## Getting Started
1. Copy `.env.example` to `.env`
2. Install dependencies with `pip install -r requirements.txt`
3. Run the Django app from `backend/`

## Web App
- Legacy Django pages redirect to the React SPA at `/app/` (login: `/app/login/`).
- REST API lives under `/api/` (session + CSRF auth).
- Roles are resolved from groups: names starting with `HR`/`Human Resource` → HR, `Payroll`/`Finance` → payroll; staff/superusers are admins. Everyone else is a plain employee.
- Payroll periods flow OPEN → CALCULATING → PENDING_APPROVAL → APPROVED → LOCKED → PAID; mutations require HR/payroll/admin roles.
