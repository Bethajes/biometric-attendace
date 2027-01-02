/**
 * Who may open and change what.
 *
 * The server decides, and checks every request again: see
 * backend/api/permissions.py. This copy only hides the pages and buttons that
 * it would refuse.
 */
export const HR_TEAM = ['admin', 'hr'];
export const PAYROLL_TEAM = ['admin', 'hr', 'payroll'];

export function hasRole(user, roles) {
  return roles.includes(user?.role);
}
