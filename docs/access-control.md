# Who may open what

The server checks every request. The web app only hides what a person cannot open.

## Roles

| Role | Who has it | What they can do |
|---|---|---|
| Administrator | "Staff status" or "Superuser" in Django admin | Everything, the scan simulator and Django admin |
| HR | In a group whose name starts with `HR` or `Human resource` | Employees, schedules, leave, overtime, readers, enrollment, scans, salaries and payroll |
| Payroll | In a group whose name starts with `Payroll` or `Finance` | Salaries and payroll. Employees, attendance, schedules, leave and overtime can be read, not changed |
| No role yet | Every other account | The holiday calendar and their own settings |

To give a role, open `/admin/`, then **Users**, choose the person and add the group. Make the groups `HR` and `Payroll` once under **Groups**. They need no permissions of their own: only the name counts.

A user account is not connected to an employee record yet. So the server cannot know which records are a person's own, and an account without a role sees no records at all.

## Sign-in

- After 5 wrong passwords for one username from one place, sign-in pauses for 15 minutes. After 20 in a day, it pauses for up to 24 hours. Other people, and the same person from another place, can still sign in.
- To let somebody in at once, open `/admin/`, then **Failed sign-ins**, and delete the rows of that person.
- New passwords need at least 10 characters, and cannot be a common password, only digits, or close to the name of the person. Old passwords keep working.
- **Sign Out** ends the session on the server.

If every row in **Failed sign-ins** shows the same address, a proxy stands in front of the site. Set `TRUSTED_PROXY_COUNT` to the number of proxies that are yours, usually `1`. Leave it at `0` otherwise: with a wrong number, a visitor can pretend to come from another address.

## Fingerprint readers

- A reader that is connected to the browser works while an HR officer or administrator is signed in.
- A reader on a PC (`device_client/`) needs a key, and so does a script of your own that calls `/api/attendance/` or `/api/enrollment/...`.

To make a key, open `/admin/`, then **Biometric Devices**:

1. Add a reader for that PC or script, choose its organization, and save. Do not share one with the browser: connecting a reader there gives it another key.
2. In the list, tick the reader, choose the action **Make a new key**, and press **Run**.
3. Open the reader, and copy the key under **Authentication**.

The PC program reads the key from the environment variable `SMARTATTEND_API_KEY`, and the address of the site from `SMARTATTEND_API_URL`. Its pairing with a code does not work yet. A script sends the key as `Authorization: Bearer <key>`. Making a new key ends the old one at once.

## Records that cannot be deleted

- An employee with attendance, leave, overtime, pay or other records cannot be deleted. Set the status to **Resigned** or **Terminated** instead. An entry made by mistake, without records, can still be deleted.
- "Reset day" in the simulator removes simulated scans only.

## For developers

- A REST view names its roles with `allow(read=..., write=...)`. A page uses `RoleRequiredMixin` or `page_for`, and other JSON uses `json_for`. All are in `backend/api/permissions.py`. A REST view that names nobody is closed to everybody.
- `backend/api/test_access.py` lists every address with its roles, and tries each one as visitor, employee, payroll, HR and administrator. A new address fails the tests until it is in that list.
