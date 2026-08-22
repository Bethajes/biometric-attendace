import { useCallback, useEffect, useRef, useState } from 'react';
import { listEmployees } from '../api/employees.js';
import { listDevices } from '../api/devices.js';
import { startEnrollment, activeEnrollments } from '../api/dashboard.js';
import { useWebSerial } from '../context/WebSerialContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { Card, EmptyState, Spinner } from '../components/common/ui.jsx';

const STEPS = [
  { key: 'select', label: 'Select employee & device' },
  { key: 'dispatch', label: 'Reserve fingerprint slot (Django)' },
  { key: 'press1', label: 'Press finger on sensor (1st read)' },
  { key: 'press2', label: 'Press finger again (2nd read)' },
  { key: 'done', label: 'Template stored & verified' },
];

export default function EnrollmentPage() {
  const [employees, setEmployees] = useState(null);
  const [devices, setDevices] = useState([]);
  const [employeeId, setEmployeeId] = useState('');
  const [deviceId, setDeviceId] = useState('');
  const [phase, setPhase] = useState('idle'); // idle | dispatching | waiting | press1 | press2 | success | failed
  const [enrollment, setEnrollment] = useState(null);
  const [recent, setRecent] = useState([]);
  const busyRef = useRef(false);
  const {
    isConnected,
    subscribe,
    sendCommand,
  } = useWebSerial();
  const toast = useToast();

  useEffect(() => {
    listEmployees({ page: 1 })
      .then((data) => setEmployees(data.results))
      .catch((err) => toast.error(err.message || 'Failed to load employees'));
    listDevices()
      .then(setDevices)
      .catch(() => {});
    activeEnrollments()
      .then((data) => setRecent(data.recent || []))
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const beginEnrollment = useCallback(async () => {
    if (busyRef.current) return;
    if (!employeeId || !deviceId) {
      toast.warning('Select both an employee and a device');
      return;
    }
    if (!isConnected) {
      toast.error('Scanner not connected — connect it on the Devices page first');
      return;
    }
    busyRef.current = true;
    setPhase('dispatching');
    try {
      const result = await startEnrollment(employeeId, deviceId);
      if (result.status === 'exists') {
        toast.warning('An enrollment is already in progress for this employee');
        setEnrollment(result.enrollment);
        setPhase('waiting');
        return;
      }
      setEnrollment(result.enrollment);
      await sendCommand(result.command); // ENROLL:<fingerprint_id>
      setPhase('waiting');
      toast.info(`Sensor armed — fingerprint slot #${result.enrollment.fingerprint_id}`);
    } catch (err) {
      setPhase('failed');
      toast.error(err.message || 'Could not start enrollment');
    } finally {
      busyRef.current = false;
    }
  }, [employeeId, deviceId, isConnected, sendCommand, toast]);

  useEffect(() => {
    const unsubs = [
      subscribe('enroll_press_1', () => setPhase('press1')),
      subscribe('enroll_press_2', () => setPhase('press2')),
      subscribe('enroll_success', (event) => {
        setPhase('success');
        toast.success(`Fingerprint #${event.fingerprintId} enrolled`);
        activeEnrollments()
          .then((data) => setRecent(data.recent || []))
          .catch(() => {});
      }),
      subscribe('enroll_fail', (event) => {
        setPhase('failed');
        toast.error(event.message || 'Enrollment failed on the sensor');
      }),
    ];
    return () => unsubs.forEach((unsubscribe) => unsubscribe());
  }, [subscribe, toast]);

  const stepState = (key) => {
    const order = ['select', 'dispatch', 'press1', 'press2', 'done'];
    const currentIndex = order.indexOf(
      phase === 'waiting' ? 'press1'
        : phase === 'press1' ? 'press1'
          : phase === 'press2' ? 'press2'
            : phase === 'success' ? 'done'
              : phase === 'failed' ? 'press2'
                : 'select',
    );
    const stepIndex = order.indexOf(key);
    if (phase === 'success' && key === 'done') return 'done';
    if (stepIndex < currentIndex) return 'done';
    if (stepIndex === currentIndex) return 'active';
    return '';
  };

  return (
    <>
      <div className="grid-2">
        <Card title="New Enrollment" subtitle="Django assigns the slot; the sensor stores the template; Django records the outcome.">
          <div className="field" style={{ marginBottom: 12 }}>
            <label>Employee</label>
            {!employees ? (
              <Spinner />
            ) : (
              <select value={employeeId} onChange={(event) => setEmployeeId(event.target.value)}>
                <option value="">— Select employee —</option>
                {employees.map((employee) => (
                  <option key={employee.id} value={employee.id}>
                    {employee.full_name} ({employee.organization_id})
                    {employee.fingerprint_enrolled ? ` · already #${employee.fingerprint_id}` : ''}
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="field" style={{ marginBottom: 6 }}>
            <label>Device</label>
            <select value={deviceId} onChange={(event) => setDeviceId(event.target.value)}>
              <option value="">— Select device —</option>
              {devices.map((device) => (
                <option key={device.id} value={device.id}>{device.name}</option>
              ))}
            </select>
          </div>
          {!isConnected && (
            <p className="form-error">Scanner offline — connect it under Devices first.</p>
          )}
          <div className="form-actions">
            <button
              type="button"
              className="btn btn-accent"
              disabled={!isConnected || !employeeId || !deviceId || ['dispatching', 'waiting', 'press1', 'press2'].includes(phase)}
              onClick={beginEnrollment}
            >
              {phase === 'dispatching' ? 'Dispatching…' : 'Start Enrollment'}
            </button>
            {['success', 'failed'].includes(phase) && (
              <button type="button" className="btn btn-ghost" onClick={() => { setPhase('idle'); setEnrollment(null); }}>
                Reset
              </button>
            )}
          </div>

          {enrollment && (
            <p className="kbd-hint section-gap">
              Enrollment request #{enrollment.id} · slot <strong>#{enrollment.fingerprint_id}</strong> · status {enrollment.status}
            </p>
          )}
        </Card>

        <Card title="Progress">
          <div className="enroll-steps">
            {STEPS.map((step) => (
              <div key={step.key} className={`enroll-step ${stepState(step.key)}`}>
                <span className="nav-icon">{stepState(step.key) === 'done' ? '✓' : STEPS.indexOf(step) + 1}</span>
                <div>
                  <strong style={{ fontSize: '0.9rem' }}>{step.label}</strong>
                  {phase === 'failed' && step.key === 'done' && (
                    <div className="muted" style={{ fontSize: '0.8rem' }}>Failed — remove and re-place the finger, then retry.</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card title="Recent Enrollments" className="section-gap">
        {recent.length === 0 ? (
          <EmptyState title="Nothing yet" message="Completed enrollment requests will be listed here." />
        ) : (
          <div className="live-feed">
            {recent.map((item) => (
              <div key={item.id} className="feed-item">
                <div>
                  <strong>{item.employee_name}</strong>
                  <span className="muted"> · slot #{item.fingerprint_id}</span>
                  <div className="muted mono" style={{ fontSize: '0.75rem' }}>
                    {item.completed_at ? new Date(item.completed_at).toLocaleString() : ''}
                  </div>
                </div>
                <span className={`badge ${item.status === 'COMPLETED' ? 'success' : 'danger'}`}>{item.status}</span>
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  );
}
