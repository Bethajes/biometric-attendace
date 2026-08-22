import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { listDevices, renameDevice, setDeviceActive } from '../api/devices.js';
import { useWebSerial } from '../context/WebSerialContext.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { Card, DataTable, EmptyState, Spinner } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';

export default function DevicesPage() {
  const [devices, setDevices] = useState(null);
  const {
    isSupported,
    isConnected,
    isConnecting,
    deviceInfo,
    linkedDeviceId,
    deviceStatus,
    lastMessage,
    error: serialError,
    connect,
    disconnect,
    setLinkedDevice,
  } = useWebSerial();
  const toast = useToast();
  const { user } = useAuth();
  const canManage = user?.role === 'admin' || user?.role === 'hr';

  async function handleRename(device) {
    const name = window.prompt('Device name', device.name);
    if (!name || name === device.name) return;
    try {
      await renameDevice(device.id, name);
      toast.success('Device renamed');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to rename device');
    }
  }

  async function handleToggle(device) {
    const enabling = !device.is_active;
    if (!window.confirm(`${enabling ? 'Enable' : 'Disable'} device "${device.name}"?`)) return;
    try {
      await setDeviceActive(device.id, enabling);
      toast.success(enabling ? 'Device enabled' : 'Device disabled');
      await load();
    } catch (err) {
      toast.error(err.message || 'Failed to update device');
    }
  }

  const load = useCallback(() => {
    return listDevices()
      .then(setDevices)
      .catch((err) => toast.error(err.message || 'Failed to load devices'));
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleConnect(device) {
    try {
      await connect(device.id);
      toast.success(`Connected to ${device.name}`);
      await load();
    } catch (err) {
      if (err?.name === 'NotFoundError') {
        toast.warning('No port selected');
      } else {
        toast.error(err.message || 'Connection failed');
      }
    }
  }

  async function handleDisconnect() {
    await disconnect();
    toast.info('Scanner disconnected');
    await load();
  }

  const linkedDevice = devices?.find((device) => device.id === linkedDeviceId);

  return (
    <>
      <Card
        title="Browser Serial Connection"
        subtitle="The fingerprint reader talks directly to this browser tab over Web Serial. The connection persists while you navigate the app."
        actions={
          isConnected ? (
            <button type="button" className="btn btn-danger" onClick={handleDisconnect}>Disconnect</button>
          ) : (
            <Link to="/app/enrollment" className="btn btn-ghost">Enrollment workflow →</Link>
          )
        }
      >
        {!isSupported ? (
          <EmptyState
            title="Web Serial not supported"
            message="Use Chrome or Edge on desktop. Firefox and Safari cannot talk to USB serial devices."
          />
        ) : (
          <div className="grid-2">
            <div>
              <div className="row" style={{ marginBottom: 12 }}>
                <span className={`badge ${isConnected ? 'success' : 'muted'}`}>
                  {isConnecting ? 'CONNECTING…' : isConnected ? 'CONNECTED' : 'OFFLINE'}
                </span>
                {linkedDevice && <span className="badge">Linked: {linkedDevice.name}</span>}
              </div>
              {isConnected && (
                <div style={{ fontSize: '0.88rem' }}>
                  <p><strong>Port:</strong> {deviceInfo || 'USB serial device'}</p>
                  {deviceStatus && (
                    <p>
                      <strong>Mode:</strong> {deviceStatus.mode} · <strong>Templates:</strong> {deviceStatus.templateCount} ·{' '}
                      <strong>Firmware:</strong> {deviceStatus.firmware}
                    </p>
                  )}
                  {lastMessage && (
                    <p className="mono muted">Last line: {lastMessage.line}</p>
                  )}
                </div>
              )}
              {!isConnected && !isConnecting && (
                <p className="muted" style={{ fontSize: '0.88rem' }}>
                  Pick a registered device below and press Connect. Authorize the Arduino in the browser prompt.
                </p>
              )}
              {serialError && (
                <p className="form-error" style={{ whiteSpace: 'pre-line' }}>{serialError}</p>
              )}
            </div>

            <div>
              <p className="stat-label">Registered devices</p>
              {!devices ? (
                <Spinner />
              ) : devices.length === 0 ? (
                <EmptyState
                  title="No devices registered"
                  message="Register devices from the cloud-device panel or Django admin."
                />
              ) : (
                <DataTable
                  keyField="id"
                  rows={devices}
                  columns={[
                    { key: 'name', header: 'Device', render: (row) => (
                      <span>
                        <strong>{row.name}</strong>
                        <div className="muted mono" style={{ fontSize: '0.75rem' }}>{row.device_id}</div>
                      </span>
                    ) },
                    { key: 'location', header: 'Location', render: (row) => row.location || '—' },
                    { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
                    { key: 'connection_state', header: 'Link', render: (row) => <StatusBadge value={row.connection_state} /> },
                    { key: 'actions', header: '', render: (row) => (
                      <span className="row">
                        {row.id === linkedDeviceId && isConnected ? (
                          <span className="badge success">In use</span>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            disabled={isConnecting || row.status === 'DISABLED'}
                            onClick={() => handleConnect(row)}
                          >
                            Connect
                          </button>
                        )}
                        {canManage && (
                          <>
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => handleRename(row)}>
                              Rename
                            </button>
                            <button
                              type="button"
                              className={`btn btn-sm ${row.is_active ? 'btn-danger' : ''}`}
                              onClick={() => handleToggle(row)}
                            >
                              {row.is_active ? 'Disable' : 'Enable'}
                            </button>
                          </>
                        )}
                      </span>
                    ) },
                  ]}
                />
              )}
            </div>
          </div>
        )}
      </Card>

      <Card title="How it works" className="section-gap">
        <ol style={{ margin: 0, paddingLeft: 20, fontSize: '0.9rem', lineHeight: 1.9 }}>
          <li><strong>Connect</strong> — the browser claims the Arduino&apos;s serial port (one-time permission).</li>
          <li><strong>Pair</strong> — the SPA tells Django which BiometricDevice row this port belongs to.</li>
          <li><strong>Scan</strong> — <span className="mono">MATCH:&lt;id&gt;:&lt;score&gt;</span> lines are forwarded to <span className="mono">/api/attendance/scan/</span>; Django resolves the employee and applies all business rules.</li>
          <li><strong>Persist</strong> — the connection lives in a React context above the router, so switching pages never drops the port. Auto-reconnect handles USB hiccups.</li>
        </ol>
      </Card>
    </>
  );
}
