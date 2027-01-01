# Deployment

The live setup is described in [cpanel-deployment.md](cpanel-deployment.md). The production setup planned for terminals is phase 13 in [implementation-plan.md](implementation-plan.md).

## Run it on your own computer

You need Python 3.12 or newer and Node.js. These steps were checked with Python 3.12 and Node.js 22.

```bash
# 1. Backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # the file in the repository root
cp .env.example .env                       # then edit it, see below
cd backend
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver

# 2. Web app, in a second terminal
cd frontend
npm ci
npm run dev
```

In `.env`, put your own long random value in `SECRET_KEY`, and change the database line to `DATABASE_URL=sqlite:///local.sqlite3`. The example path points to a folder that does not exist, so `migrate` stops with "unable to open database file". Do not use the name `db.sqlite3`: git tracks that file, so your local data could end up in a commit.

Open <http://localhost:5173/app/>. The fingerprint reader needs Chrome or Edge.

Redis is optional here. Without it, each scan logs an error about live events, and is still saved.

Run the tests from `backend/` with `python manage.py test`. They use SQLite unless `TEST_DATABASE_URL` is set.

## Docker and Render

These files are not ready for production, and none of them was used in the January 2027 checks:

- `Dockerfile` runs `collectstatic` while building. That step stops without a `SECRET_KEY`. The image also leaves out the web app.
- `docker-compose.yml` starts the Django development server and has no PostgreSQL service.
- `render.yaml` contains placeholder values for the database and the secret key.

## Environment variables

| Name | Needed | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | Always | Django refuses to start without it. Use a different long random value on every server. |
| `DATABASE_URL` | In production | Without it the app uses a SQLite file inside the repository folder. |
| `USE_REDIS_CHANNEL_LAYER`, `REDIS_URL` | Only with several server processes | Shared channel for live events. |
| `SECURE_SSL_REDIRECT` | Optional | Redirect to HTTPS. On by default in production. |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL` | Optional | Outgoing mail. |

`config.settings` loads the development settings. Production must set `DJANGO_SETTINGS_MODULE=config.settings.production`; `passenger_wsgi.py` does this on cPanel.
