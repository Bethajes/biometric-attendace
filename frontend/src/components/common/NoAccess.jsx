import { useAuth } from '../../context/AuthContext.jsx';
import { hasRole, PAYROLL_TEAM } from '../../access.js';
import { Card, EmptyState } from './ui.jsx';

/** Shown in place of a page that the signed-in person may not open. */
export default function NoAccess() {
  const { user } = useAuth();
  if (hasRole(user, PAYROLL_TEAM)) {
    return (
      <Card>
        <EmptyState title="You cannot open this page" message="It is for HR officers and administrators." />
      </Card>
    );
  }
  return (
    <Card>
      <EmptyState
        title="Your account has no role yet"
        message="Ask an administrator to add it to the HR or the Payroll group. Until then you can open the holiday calendar and your settings."
      />
    </Card>
  );
}
