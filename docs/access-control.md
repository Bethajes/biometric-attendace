# Who may open what

The server checks every request. The web app only hides what a person cannot open.

## Roles and organizations

Each account has one **membership**: a role, and the organization it holds for.

| Role | What they can do |
|---|---|
| Platform administrator | Everything, in every organization |
| Organization administrator | Everything in their organization, and the scan simulator |
| HR | Employees, schedules, leave, overtime, readers, enrollment, scans, salaries and payroll |
| Payroll | Salaries and payroll. Employees, attendance, schedules, leave and overtime can be read, not changed |
| Department manager, Employee | The holiday calendar and their own settings. Their own pages come later. |

To give a role, open `/admin/`, then **Memberships**, and add one for the account. An empty organization means every organization, so leave it empty only for the people who run the platform. A superuser can always do everything.

**Linking an account to an employee.** In the list of memberships, tick the accounts and run **Link to the employee with the same email address**. It links an account only if exactly one employee has that address, and never by itself.

**Accounts without a membership** keep the role they had: "Staff status" is an administrator, a group whose name starts with `HR` or `Human resource` is HR, and `Payroll` or `Finance` is payroll. The update to this version gave a membership to every account that had such a role.

**Switching an account off.** Without "Is active" on the membership, the account can sign in and sees nothing.

### With more than one organization

While there is one organization, nothing differs from before. From the second one on:

- Everybody sees and changes only the records of their own organization. A record of another one answers "not found".
- An account without a membership sees no records.
- A record without an organization is seen only by accounts that cover every organization. List these records with `python manage.py assign_organizations`.
- An account that covers several organizations has to say where a new record goes. The API field is `company`.
- Django admin is not divided by organization. So staff who are limited to one organization can no longer open it.

**Before you add the second organization,** give every account a membership with its organization, and run `assign_organizations`.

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
3. Copy the key from the message at the top. It is shown this once, because the database keeps only its hash.

The PC program reads the key from the environment variable `SMARTATTEND_API_KEY`, and the address of the site from `SMARTATTEND_API_URL`. Its pairing with a code does not work yet. A script sends the key as `Authorization: Bearer <key>`. Making a new key ends the old one at once.

Keys from before this version keep working. Their readable copy stays in the database, so that the previous version can be put back. Once the new version has proved itself, remove the copies with `python manage.py forget_plain_device_keys`.

## Records that cannot be deleted

- An employee with attendance, leave, overtime, pay or other records cannot be deleted. Set the status to **Resigned** or **Terminated** instead. An entry made by mistake, without records, can still be deleted.
- "Reset day" in the simulator removes simulated scans only.

## Audit log

Changes to people, schedules, leave, overtime, readers, keys and fingers are in `/admin/` under **Audit logs**: who, when, the values before and after, and the address. Bank accounts, mobile money numbers and keys appear only as "hidden". Nobody can change or delete a line there. Payroll runs have their own log.

## For developers

- **Every query for a person goes through `visible(request, Model)`** in `backend/organizations/access.py`, and every query for a reader through `limit()`. A new table needs a line in `ORGANIZATION_PATHS` there. `backend/api/test_organizations.py` proves that the addresses hide the other organization.

- A REST view names its roles with `allow(read=..., write=...)`. A page uses `RoleRequiredMixin` or `page_for`, and other JSON uses `json_for`. All are in `backend/api/permissions.py`. A REST view that names nobody is closed to everybody.
- `backend/api/test_access.py` lists every address with its roles, and tries each one as visitor, employee, payroll, HR and administrator. A new address fails the tests until it is in that list.
