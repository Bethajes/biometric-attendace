import { useCallback, useState } from 'react';
import { resetSimulationDay, simulateScan } from '../../api/attendance.js';
import { Card } from '../common/ui.jsx';
import StatusBadge from '../common/StatusBadge.jsx';
import { useToast } from '../../context/ToastContext.jsx';

const SCENARIOS = [
  {
    key: 'on_time',
    label: 'A · On-time full day',
    scans: [['08:55', 'IN'], ['17:05', 'OUT']],
  },
  {
    key: 'late',
    label: 'B · Late arrival',
    scans: [['09:24', 'IN'], ['17:05', 'OUT']],
  },
  {
    key: 'early_leave',
    label: 'C · Early leave',
    scans: [['08:57', 'IN'], ['15:30', 'OUT']],
  },
  {
    key: 'overtime',
    label: 'D · Overtime day',
    scans: [['08:00', 'IN'], ['19:10', 'OUT']],
  },
];

export default function SimulationPanel({ employee, date, onDayChanged }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [lastResult, setLastResult] = useState(null);

  const run = useCallback(
    async (fn) => {
      setBusy(true);
      setLastResult(null);
      try {
        const result = await fn();
        setLastResult(result);
        onDayChanged?.();
      } catch (err) {
        if (err.status === 403) toast.error('Only administrators can run simulations.');
        else toast.error(err.message || err.data?.error || 'Simulation failed');
      } finally {
        setBusy(false);
      }
    },
    [onDayChanged, toast],
  );

  const runScenario = (scenario) =>
    run(async () => {
      let last = null;
      for (const [scanTime, scanType] of scenario.scans) {
        // Sequential by design — each scan recalculates the day server-side.
        last = await simulateScan({
          employee_id: employee.id,
          date,
          scan_time: scanTime,
          scan_type: scanType,
        });
      }
      return last;
    });

  const resetDay = () =>
    run(() =>
      resetSimulationDay({ employee_id: employee.id, date }).then((result) => ({
        ...result,
        attendance: result.day_state,
        reset: true,
      })),
    );

  return (
    <Card
      title="Simulation Tester"
      subtitle="Admin only. Injects scans at explicit times through the production pipeline; every artefact is tagged simulated."
    >
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        {SCENARIOS.map((scenario) => (
          <button
            key={scenario.key}
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={busy}
            onClick={() => runScenario(scenario)}
          >
            {scenario.label}
          </button>
        ))}
        <button type="button" className="btn btn-danger btn-sm" disabled={busy} onClick={resetDay}>
          E · Reset day
        </button>
      </div>

      {busy && <p className="stat-hint" style={{ marginTop: 10 }}>Running through Django pipeline…</p>}

      {lastResult && (
        <div className="sim-result">
          <p style={{ fontWeight: 700, margin: 0 }}>
            {lastResult.reset ? `Day reset (${date})` : `${lastResult.scan_type === 'IN' ? 'Check-in' : 'Check-out'} @ ${date}`}
          </p>
          <ul className="kv-list" style={{ margin: '8px 0 0' }}>
            <li>
              <span>Scan received</span>
              <strong>{lastResult.verification?.scan_received ? '✓ persisted' : '✗'}</strong>
            </li>
            <li>
              <span>Attendance saved</span>
              <strong>{lastResult.verification?.attendance_saved ? '✓ recalculated' : '✗'}</strong>
            </li>
            <li>
              <span>Status / worked</span>
              <strong>
                <StatusBadge value={lastResult.attendance?.status} />{' '}
                {Number(lastResult.attendance?.worked_minutes ?? 0) / 60}h of{' '}
                {(lastResult.attendance?.expected_minutes ?? 0) / 60}h expected
              </strong>
            </li>
            {lastResult.attendance?.check_in && (
              <li>
                <span>In → Out</span>
                <strong>
                  {lastResult.attendance.check_in} → {lastResult.attendance.check_out ?? '—'}
                </strong>
              </li>
            )}
          </ul>
        </div>
      )}
    </Card>
  );
}
