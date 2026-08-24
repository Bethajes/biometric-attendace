# cPanel Deployment — biometric.agrigebeta.com

Single Passenger (WSGI) process serves everything same-origin:

| Path      | Served by                                  |
|-----------|--------------------------------------------|
| `/app/*`  | React build (`frontend/dist`) via `api/spa.py` |
| `/api/*`  | Django REST endpoints                      |
| `/admin/` | Django admin                               |
| `/static/`| Whitenoise from `backend/staticfiles/`     |
| `/media/` | Uploaded photos / fingerprints             |

## 1. One-time cPanel setup

1. **Setup Python App** → Register application
   - Python version: **3.12**
   - Application root: `<repo>/backend`
   - Application URL: `biometric.agrigebeta.com`
   - Startup file: `passenger_wsgi.py`

2. **Environment variables** on that app (or put them in `$HOME/.smartattend_env`,
   auto-loaded by the deploy script):
   ```
   SECRET_KEY=<50+ random chars>
   DEBUG=False
   DATABASE_URL=postgres://<cpanel_pg_user>:<pass>@127.0.0.1:5432/<cpanel_pg_db>
   SECURE_SSL_REDIRECT=True
   ```
   Notes:
   - No `DJANGO_SETTINGS_MODULE` needed — `passenger_wsgi.py` pins it to
     `config.settings.production`.
   - SQLite fallback (`sqlite:///db.sqlite3`) works but lives inside the repo;
     prefer cPanel **PostgreSQL** for durability. MySQL is not supported by
     `parse_database_url`.
   - Redis is not required: production defaults to the in-memory channel
     layer unless `USE_REDIS_CHANNEL_LAYER=True`.

3. **Git Version Control** → track this GitHub repo and the branch to deploy.

## 2. Automated deploys

Every push triggers `.cpanel.yml` → `scripts/cpanel-deploy.sh`, which:

1. Locates the app virtualenv (`~/virtualenv/*/`)
2. Installs `requirements.txt` when missing
3. Builds the SPA with Node (`npm ci && npm run build`) — skipped gracefully if Node is absent
4. Runs `migrate --no-input`
5. Runs `collectstatic --no-input --clear`
6. Touches `backend/tmp/restart.txt` → Passenger reloads new code

Deploy log: `$HOME/smartattend-deploy.log`. Re-running is safe.

## 3. Manual first boot

```bash
cd ~/repositories/biometric-attendace-system/backend
source ~/virtualenv/3.12/bin/activate
export DJANGO_SETTINGS_MODULE=config.settings.production
python manage.py migrate --no-input
python manage.py collectstatic --no-input
python manage.py createsuperuser
mkdir -p tmp && touch tmp/restart.txt
```

## 4. Troubleshooting

| Symptom | Fix |
|---|---|
| 500 on all pages | Check `$HOME/smartattend-deploy.log` and cPanel → Errors; usually missing `SECRET_KEY` env var |
| `SPA build missing` at `/app/` | Node was unavailable during deploy — run `npm run build` in `frontend/` manually, redeploy |
| Static files 404 | `collectstatic` didn't run or `SECURE_SSL_REDIRECT` loop — verify `SECURE_PROXY_SSL_HEADER` is honored by Passenger |
| CSRF verification failed on login | Domain must match `ALLOWED_HOSTS` in `config/settings/production.py` (already includes both apex + www) |
| Device clients can't reach `/device/…` | TCP device listener runs separately from WSGI — see docs/device-architecture.md |
