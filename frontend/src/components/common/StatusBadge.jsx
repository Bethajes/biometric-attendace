const KIND_MAP = {
  present: 'success',
  checked_in: 'success',
  checked_out: 'info',
  late: 'warning',
  early_departure: 'warning',
  unexpected: 'danger',
  absent: 'danger',
  on_leave: 'muted',
  leave: 'muted',
  holiday: 'muted',
  weekend: 'muted',
  cooldown: 'muted',
  duplicate: 'muted',
  active: 'success',
  inactive: 'muted',
  online: 'success',
  offline: 'danger',
  enabled: 'success',
  disabled: 'muted',
};

export default function StatusBadge({ value, label }) {
  const key = String(value ?? '').toLowerCase();
  const kind = KIND_MAP[key] || 'muted';
  return <span className={`badge ${kind}`}>{label || value || '—'}</span>;
}
