# Running SmartAttend on cPanel

For biometric.agrigebeta.com. One Python process (Passenger, WSGI) serves everything:

| Path | What it is |
|---|---|
| `/app/` | The web app: `frontend/dist-live`, built by the deploy script, or else `frontend/dist` from the repository |
| `/api/`, `/devices/` | The server side |
| `/admin/` | Django admin |
| `/static/` | Styles and scripts of Django, from `backend/staticfiles/` |

Live updates over WebSocket do not work this way.

The server needs Python 3.12 or newer, and an operating system from 2018 or later (glibc 2.28: CloudLinux 8, AlmaLinux 8). Node.js 18 or newer is useful but not required.

## 1. Set up once

1. **Git Version Control**: clone the GitHub repository, for example into `~/repositories/biometric-attendace`. A private one needs [a key](#when-the-repository-is-private) first.
2. **Setup Python App**: create an application.
   - Python version: **3.12**
   - Application root: `repositories/biometric-attendace/backend`
   - Application URL: `biometric.agrigebeta.com`
   - Startup file: `passenger_wsgi.py`
3. Write the settings in the file `~/.smartattend_env`, and protect it with `chmod 600 ~/.smartattend_env`. The application and the deploy script both read this file, so they always use the same database.

   ```
   SECRET_KEY=<a long random text>
   DATABASE_URL=postgres://<user>:<password>@127.0.0.1:5432/<database>?sslmode=prefer
   ```

   Make the key with `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`. Never use the key that once stood in `.env.example`: it was public. The deploy script refuses it.
4. Update the site as described below. The first update also creates the tables.
5. Make the first administrator in **Terminal**:

   ```bash
   source ~/virtualenv/repositories/biometric-attendace/backend/3.12/bin/activate
   cd ~/repositories/biometric-attendace/backend
   DJANGO_SETTINGS_MODULE=config.settings.production python manage.py createsuperuser
   ```

### Which database does the site use today?

Find this out before the first update with this script. Until January 2027 only the deploy script read `~/.smartattend_env`, and the application did not. So a `DATABASE_URL` that stands only in that file was never used by the site.

Open **Setup Python App**, then the application, then **Environment variables**.

**`DATABASE_URL` is there.** Copy the same value to `~/.smartattend_env`.

**It is not there.** Then the records are in the file `backend/db.sqlite3`, inside the code folder, unless a file `.env` in the code folder or in `backend/` names another database. Move them out first: a Git command can overwrite them there, and cPanel does not deploy while that file has changed.

1. In **Setup Python App**, press **Stop App**. No scan can be recorded until step 4.
2. In **Terminal**, copy the records: `cp ~/repositories/biometric-attendace/backend/db.sqlite3 ~/smartattend.sqlite3`
3. Add the variable `DATABASE_URL` in **Setup Python App**, with the value `sqlite:////home/<account>/smartattend.sqlite3` (four slashes), and save. Write the same value in `~/.smartattend_env`.
4. Press **Start App**, sign in, and check that the newest scans are there.
5. In **Terminal**, put the file of the repository back: `git -C ~/repositories/biometric-attendace stash push backend/db.sqlite3`. Git keeps a copy of yours.

PostgreSQL is the better place when several people work at the same time. Its database must have the encoding `UTF8`: `SHOW server_encoding;` tells.

### Try the first update on a copy

Do this after the steps above. It leaves the site alone, and no record leaves the server. In **Terminal**:

```bash
cd ~/repositories/biometric-attendace && git fetch origin && git worktree add --detach ~/rehearsal origin/main
~/virtualenv/repositories/biometric-attendace/backend/3.12/bin/python -m venv ~/rehearsal/venv
source ~/rehearsal/venv/bin/activate && cd ~/rehearsal/backend && pip install -r requirements.txt
export DJANGO_SETTINGS_MODULE=config.settings.production
python manage.py backup_database
```

The last line names the backup. Put it in a second database whose name ends with `rehearsal`:

- SQLite: `cp <backup>.sqlite3 ~/rehearsal.sqlite3 && export DATABASE_URL=sqlite:///$HOME/rehearsal.sqlite3`
- PostgreSQL: make the empty database `<account>_rehearsal` in cPanel, then
  `export DATABASE_URL="postgres://<user>:<password>@127.0.0.1:5432/<account>_rehearsal?sslmode=prefer"`
  `pg_restore --no-owner --exit-on-error --dbname "$DATABASE_URL" <backup>.dump`

Change the tables of that copy. The first command does nothing when it sees another database:

```bash
python manage.py database_in_use | grep -E 'rehearsal(\.sqlite3)?$' && python manage.py migrate
python manage.py shell -c "print(Employee.objects.count(), 'employees,', AttendanceLog.objects.count(), 'scans, the newest at', AttendanceLog.objects.order_by('timestamp').values_list('timestamp', flat=True).last())"
```

It went well when each change ends with `OK`, and the numbers are right. The update may list records that have no organization yet. [What to do with them](database.md#rows-without-an-organization) is not urgent: they work as before while there is one organization. Remove the copy, and close the Terminal:

```bash
cd && rm -f ~/rehearsal.sqlite3 && git -C ~/repositories/biometric-attendace worktree remove --force ~/rehearsal
```

### When the repository is private

GitHub then asks the server for a key. Make one that can only read this repository. In **Terminal**:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/smartattend
printf 'Host github.com\n    IdentityFile ~/.ssh/smartattend\n' >> ~/.ssh/config && chmod 600 ~/.ssh/config
cat ~/.ssh/smartattend.pub
```

On GitHub, open the repository, then **Settings**, **Deploy keys**, **Add deploy key**. Paste the line that the last command shows, and leave **Allow write access** off. Then connect once, and compare the fingerprint with [the list of GitHub](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) before you answer `yes`:

```bash
ssh -T git@github.com
git -C ~/repositories/biometric-attendace remote set-url origin git@github.com:Bethajes/biometric-attendace.git
git -C ~/repositories/biometric-attendace fetch origin && echo "The server can read the repository"
```

To clone it for the first time, use the address `git@github.com:Bethajes/biometric-attendace.git`. [How cPanel describes it](https://docs.cpanel.net/knowledge-base/web-services/guide-to-git-set-up-access-to-private-repositories/)

### Settings

A variable in **Setup Python App** wins over the same one in `~/.smartattend_env`.

| Setting | Meaning |
|---|---|
| `SECRET_KEY` | Required |
| `DATABASE_URL` | `postgres://user:password@host:5432/name`, or `sqlite:////full/path.sqlite3`. Special characters in the password must be written as `%40` and so on. MySQL is not supported |
| `DATABASE_SSLMODE` | Encryption of the PostgreSQL connection, if `DATABASE_URL` has no `?sslmode=`. Default `require`: no connection without encryption. Use `prefer` for a database on the same server that does not offer it |
| `SECURE_SSL_REDIRECT` | Default `True`: http becomes https |
| `TRUSTED_PROXY_COUNT` | How many proxies of your own stand in front of the site. Default `0`. See [access-control.md](access-control.md) |
| `USE_REDIS_CHANNEL_LAYER` | Leave it out: shared servers have no Redis |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | For sending mail |

Only the deploy script reads these, and it seldom needs them:

| Setting | Meaning |
|---|---|
| `VENV_DIR` | Python environment of the application, if the script does not find it. Default: the newest in `~/virtualenv/<application root>/` |
| `NODE_BIN` | Full path of `node` |
| `SKIP_WEB_BUILD=yes` | Use the web app from the repository. For a server where the build runs out of memory |
| `SITE_URL` | Address that the script opens after the update. Default `https://biometric.agrigebeta.com` |
| `PG_DUMP` | Full path of `pg_dump`, which makes the backup of a PostgreSQL database |

## 2. Update the site

1. Merge the change into `main` on GitHub. This alone does not change the live site.
2. In cPanel, open **Git Version Control**, then **Manage**, then **Pull or Deploy**.
3. Press **Update from Remote**, and right after it **Deploy HEAD Commit**. Between the two, the new code is already there without its packages and tables.

If a PC runs the Device Client, update its `device_client` folder right after the site. An older one cannot finish an enrollment any more.

A push straight to the repository in cPanel, instead of GitHub, does step 3 by itself. [How cPanel deploys](https://docs.cpanel.net/knowledge-base/web-services/guide-to-git-deployment/)

cPanel then runs `scripts/cpanel-deploy.sh`. It takes a few minutes:

1. It checks that it sees the settings.
2. It installs the exact packages of `requirements.txt`.
3. It checks that the application uses the same database as the script.
4. It builds the web app from `package-lock.json`, and collects the static files.
5. It backs the database up and checks the copy.
6. It changes the tables (`migrate`).
7. It restarts the application and opens the site.

**When a step fails, the previous version comes back:** code, packages and web app. The branch in cPanel then points to the previous version again. Correct the problem, and repeat the steps above.

The script never restores the database by itself, because that would lose every scan since the backup. So each change of the tables must also work with the previous version: add a column as optional first, and remove one only in a later update.

The log is `~/smartattend-deploy.log`. To run the script by hand: `bash scripts/cpanel-deploy.sh`. Ctrl-C stops it, and puts the previous version back.

## 3. Backups

Every update makes one in `~/.smartattend/backups/`. Only your own account can read them, and the newest 10 stay. To make one at any time, in **Terminal**:

```bash
source ~/virtualenv/repositories/biometric-attendace/backend/3.12/bin/activate
cd ~/repositories/biometric-attendace/backend
DJANGO_SETTINGS_MODULE=config.settings.production python manage.py backup_database
```

A backup on the same server does not help when that server is lost. Copy the files to another place regularly, and keep them private: they hold personal data.

### Restore a backup

Restore into a new database next to the old one. Then nothing is lost if you chose the wrong backup.

1. PostgreSQL: make a new, empty database in cPanel, then run
   `pg_restore --no-owner --exit-on-error --dbname "postgres://<user>:<password>@127.0.0.1:5432/<new database>" <backup>.dump`

   SQLite: copy the backup to a new file, for example `cp <backup>.sqlite3 ~/smartattend.sqlite3`
2. Put the new database in `DATABASE_URL`.
3. Press **Restart** in **Setup Python App**, and open the site once.
4. Run `bash scripts/cpanel-deploy.sh`, which brings the tables of an older backup up to date.

Scans made after the backup are only in the old database. Keep it.

## 4. When something is wrong

| What you see | What to do |
|---|---|
| The script says that it does not see `SECRET_KEY` or `DATABASE_URL` | Write them in `~/.smartattend_env`. Not every server shows the variables of Setup Python App to a script |
| `server does not support SSL, but SSL was required` | The database does not offer encryption. On the same server, add `?sslmode=prefer` to `DATABASE_URL`. Over a network, switch encryption on in the database instead |
| `unsupported Unicode escape sequence`, for example when a payroll period is closed | The PostgreSQL database does not have the encoding `UTF8`. Ask the provider for an empty one that does, and restore a backup into it |
| `No backup was made. pg_dump was not found`, or `server version mismatch` | Set `PG_DUMP` to a `pg_dump` at least as new as the database. Or make a backup with the tools of your provider, and run `BACKUP_DONE=yes bash scripts/cpanel-deploy.sh` once |
| `duplicate column name: department_id` | The database was made before 30 July 2026, when the first migration was rewritten. `migrate` cannot upgrade it. Do not try to force it: the records must be copied to a new database |
| `Could not find a version that satisfies the requirement Pillow` | The operating system of the server is too old, see the top of this page |
| **Update from Remote** says `could not read Username` or `Repository not found` | The repository is private, and the server has no key. See [When the repository is private](#when-the-repository-is-private) |
| **Update from Remote** says that local changes would be overwritten | An older deploy script built the web app inside the repository. In **Terminal**, in the folder of the repository: `git checkout -- frontend/dist` |
| cPanel does not offer **Deploy HEAD Commit** | Git sees changed files in the folder. `git status` shows them. Never throw away a changed `backend/db.sqlite3`: it can hold the records of the site. See [Which database does the site use today?](#which-database-does-the-site-use-today) |
| `backend/db.sqlite3 was changed on this server` | The same: first find out which database the site uses |
| The site answers 500 | Read `backend/stderr.log`, or **Errors** in cPanel |
| `CSRF verification failed` at sign-in | The address of the site must be in `ALLOWED_HOSTS` in `backend/config/settings/production.py` |
| Everybody is told to wait before signing in | See `TRUSTED_PROXY_COUNT` in [access-control.md](access-control.md) |
