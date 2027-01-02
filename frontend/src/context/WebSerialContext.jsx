/**
 * WebSerialProvider — application-level Web Serial service.
 *
 * Mounted ABOVE the router so navigating between pages never unmounts it
 * and never destroys the serial connection.
 *
 * Responsibilities:
 *   - Port selection / open / close (9600 baud, matching firmware)
 *   - Persistent read loop tolerant of partial chunks & multi-line chunks
 *   - Parsing of the existing SmartAttend Arduino protocol (line-delimited):
 *       MATCH:<id>:<score> | NO_MATCH | ENROLL_PRESS_1 | ENROLL_PRESS_2 |
 *       REG_SUCCESS:<id> | REG_FAILED:<reason> | DELETED:<id> |
 *       DELETE_FAIL:<msg> | STATUS:<mode>:<count>:<fw> | ACK:<cmd> |
 *       ERROR:<msg> | INFO:<msg>
 *   - Serialised write queue (single writer lock)
 *   - USB disconnect detection + automatic reconnection with backoff
 *   - Relaying parsed events to Django session-authenticated endpoints
 *   - Typed event subscriptions so pages can react to scans without
 *     re-rendering the entire app on every byte
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { hasRole, HR_TEAM } from '../access';
import { useAuth } from './AuthContext';
import {
  pairWebSerial,
  sendWebSerialError,
  sendWebSerialHeartbeat,
  sendWebSerialRaw,
  completeWebSerialEnrollment,
  failWebSerialEnrollment,
} from '../api/devices';

const STORAGE_KEY = 'smartattend_serial_config';
const RECONNECT_DELAY_MS = 2000;
const MAX_RECONNECT_ATTEMPTS = 5;
const HEARTBEAT_INTERVAL_MS = 30000;
const BAUD_RATE = 9600;

/**
 * Translate a failed port.open() into operator-readable guidance.
 * The infamous "Failed to execute 'open' on 'SerialPort': Failed to open
 * serial port." surfaces as a DOMException whose name tells us which layer
 * refused: browser permission (NotAllowedError), page context
 * (SecurityError), or the Linux kernel/driver layer (NetworkError).
 */
function describeOpenFailure(err) {
  switch (err?.name) {
    case 'InvalidStateError':
      // Port already open or mid-transition — treated as success upstream.
      return 'Port already open.';
    case 'NotFoundError':
      return 'No device selected.';
    case 'NotAllowedError':
      return (
        'Browser permission denied for this port. ' +
        'Click Connect again and choose the device in the Chrome prompt.'
      );
    case 'SecurityError':
      return (
        'Web Serial blocked by the browser. The page must be served from ' +
        'localhost or HTTPS, and chrome://flags/#enable-webserial should be default.'
      );
    case 'NetworkError':
      return [
        'Linux refused to open the port. Check, in order:',
        '1. Group perms: sudo usermod -aG dialout $USER, then log out & back in.',
        '2. udev rule (unplug/replug after adding):',
        '   SUBSYSTEM=="tty", ATTRS{idVendor}=="2341", MODE="0660", TAG+="uaccess"',
        '3. Something else holds the device — close the Arduino IDE Serial',
        '   Monitor and run: sudo fuser -v /dev/ttyUSB0   (brltty often grabs',
        '   CH340 clones: sudo apt remove brltty).',
      ].join('\n');
    default:
      return err?.message || 'Failed to open the serial port.';
  }
}

/**
 * Open a port exactly once.
 *
 * Guards against every known re-open hazard:
 *  - port.readable non-null  → handle already live, reuse it
 *  - InvalidStateError       → open() racing an in-flight open/close;
 *                              the spec says the handle ends up usable,
 *                              so treat it as success
 *  - anything else           → annotate with operator guidance, rethrow
 */
const safeOpenPort = async (selectedPort, baudRate = BAUD_RATE) => {
  if (!selectedPort) throw new Error('No serial port handle available.');
  if (selectedPort.readable) {
    console.log('[WebSerial] Port is already open and readable.');
    return true;
  }
  try {
    await selectedPort.open({ baudRate });
    return true;
  } catch (err) {
    if (err.name === 'InvalidStateError') {
      console.warn('[WebSerial] Port already open or transitioning:', err);
      return true;
    }
    console.error('[WebSerial] Failed to open port:', err);
    err.friendlyMessage = describeOpenFailure(err);
    throw err;
  }
};

const WebSerialContext = createContext(null);

/**
 * Tell the server that the reader has stored a finger. Until it knows, the
 * finger names nobody, so a failed attempt is repeated. Doing it twice is safe.
 */
async function confirmEnrollment(deviceId, fingerprintId) {
  for (const wait of [1000, 3000, 9000, 0]) {
    try {
      await completeWebSerialEnrollment(deviceId, fingerprintId);
      return;
    } catch (error) {
      // An answer from 400 to 499 is final.
      if ((error.status >= 400 && error.status < 500) || !wait) return;
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
  }
}

function parseLine(line) {
  const parts = line.split(':');
  const type = parts[0];
  switch (type) {
    case 'MATCH':
      return {
        type: 'ATTENDANCE_SCAN',
        fingerprintId: parseInt(parts[1], 10),
        score: parseInt(parts[2], 10) || 0,
        raw: line,
      };
    case 'ENROLL_PRESS_1':
      return { type: 'ENROLL_PRESS_1', raw: line };
    case 'ENROLL_PRESS_2':
      return { type: 'ENROLL_PRESS_2', raw: line };
    case 'REG_SUCCESS':
    case 'ENROLL_SUCCESS':
      return {
        type: 'ENROLL_SUCCESS',
        fingerprintId: parseInt(parts[1], 10),
        raw: line,
      };
    case 'REG_FAILED':
    case 'ENROLL_FAIL':
      return {
        type: 'ENROLL_FAIL',
        message: parts.slice(1).join(':') || 'Registration failed',
        raw: line,
      };
    case 'DELETED':
      return {
        type: 'DELETE_SUCCESS',
        fingerprintId: parseInt(parts[1], 10),
        raw: line,
      };
    case 'DELETE_FAIL':
      return {
        type: 'DELETE_FAIL',
        message: parts.slice(1).join(':') || 'Delete failed',
        raw: line,
      };
    case 'STATUS':
      return {
        type: 'DEVICE_STATUS',
        mode: parts[1] || 'UNKNOWN',
        templateCount: parseInt(parts[2], 10) || 0,
        firmware: parts.slice(3).join(':'),
        raw: line,
      };
    case 'ACK':
      return { type: 'ACK', command: parts[1] || '', raw: line };
    case 'INFO':
      return { type: 'INFO', message: parts.slice(1).join(':'), raw: line };
    case 'ERROR':
      return { type: 'ERROR', message: parts.slice(1).join(':'), raw: line };
    default:
      return { type: 'UNKNOWN', raw: line };
  }
}

export function WebSerialProvider({ children }) {
  const { user } = useAuth();
  // The server takes scans from a browser only for HR and administrators.
  const mayUseReader = hasRole(user, HR_TEAM);

  const [isSupported] = useState(
    () => typeof navigator !== 'undefined' && 'serial' in navigator,
  );
  const [isConnected, setIsConnected] = useState(false);
  const [isConnecting, setIsConnecting] = useState(false);
  const [isReconnecting, setIsReconnecting] = useState(false);
  const [deviceInfo, setDeviceInfo] = useState(null);
  const [linkedDeviceId, setLinkedDeviceId] = useState(null); // BiometricDevice pk
  const [deviceStatus, setDeviceStatus] = useState(null); // { mode, templateCount, firmware }
  const [lastMessage, setLastMessage] = useState(null);
  const [error, setError] = useState(null);

  // Mutable refs — long-lived connection machinery that must never trigger renders.
  const portRef = useRef(null);
  const readerRef = useRef(null);
  const readableClosedRef = useRef(null);
  const keepReadingRef = useRef(false);
  const connectedRef = useRef(false);
  const intentionalDisconnectRef = useRef(false);
  const reconnectAttemptsRef = useRef(0);
  const reconnectTimerRef = useRef(null);
  const writeQueueRef = useRef([]);
  const writingRef = useRef(false);
  const listenersRef = useRef(new Map());
  const deviceIdRef = useRef(null);
  const bufferRef = useRef('');
  const heartbeatTimerRef = useRef(null);
  const connectInFlightRef = useRef(null);

  /** Keep the ref (for async machinery) and state (for UI) in sync. */
  const setConnected = useCallback((value) => {
    connectedRef.current = value;
    setIsConnected(value);
  }, []);

  // ── Typed event bus ────────────────────────────────────────────────
  const subscribe = useCallback((eventName, callback) => {
    if (!listenersRef.current.has(eventName)) {
      listenersRef.current.set(eventName, new Set());
    }
    const set = listenersRef.current.get(eventName);
    set.add(callback);
    return () => set.delete(callback);
  }, []);

  const emit = useCallback((eventName, payload) => {
    const set = listenersRef.current.get(eventName);
    if (!set) return;
    for (const callback of set) {
      try {
        callback(payload);
      } catch (err) {
        console.error('[WebSerial] listener error:', err);
      }
    }
  }, []);

  // ── Port config persistence (auto-reconnect across reloads) ────────
  const savePortConfig = useCallback((port, deviceId) => {
    try {
      const info = port.getInfo();
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          usbVendorId: info.usbVendorId ?? null,
          usbProductId: info.usbProductId ?? null,
          deviceId: deviceId ?? null,
          timestamp: Date.now(),
        }),
      );
    } catch { /* storage unavailable */ }
  }, []);

  const loadPortConfig = useCallback(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }, []);

  const clearPortConfig = useCallback(() => {
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch { /* ignore */ }
  }, []);

  const setLinkedDevice = useCallback(
    (deviceId) => {
      deviceIdRef.current = deviceId;
      setLinkedDeviceId(deviceId);
      if (portRef.current) savePortConfig(portRef.current, deviceId);
    },
    [savePortConfig],
  );

  // ── Relay parsed events to Django ──────────────────────────────────
  const relayEvent = useCallback(
    (event) => {
      if (!deviceIdRef.current) return;
      const id = deviceIdRef.current;

      switch (event.type) {
        case 'ATTENDANCE_SCAN': {
          // The actual scan submission is handled by subscribers (dashboard /
          // attendance page) so the UI can show the result immediately; but if
          // nobody subscribed (e.g. user is on Payroll page), fall back to
          // relaying directly so no scan is ever lost.
          const handled = listenersRef.current.get('attendance_scan');
          if (!handled || handled.size === 0) {
            import('../api/attendance').then(({ submitScan }) =>
              submitScan({
                fingerprintId: event.fingerprintId,
                deviceId: id,
                eventId: `ws-${Date.now()}-${event.fingerprintId}-${Math.random()
                  .toString(36)
                  .slice(2, 8)}`,
              }).catch(() => {}),
            );
          }
          break;
        }
        case 'ENROLL_SUCCESS':
          confirmEnrollment(id, event.fingerprintId);
          break;
        case 'ENROLL_FAIL':
          failWebSerialEnrollment(id, event.message).catch(() => {});
          break;
        case 'DEVICE_STATUS':
          sendWebSerialHeartbeat(id, {
            firmware_version: event.firmware,
            template_count: event.templateCount,
            mode: event.mode,
          }).catch(() => {});
          break;
        case 'ERROR':
          sendWebSerialError(id, event.message).catch(() => {});
          break;
        case 'INFO':
        case 'UNKNOWN':
          sendWebSerialRaw(id, event.raw).catch(() => {});
          break;
        default:
          break;
      }
    },
    [],
  );

  // ── Line handling ──────────────────────────────────────────────────
  const handleLine = useCallback(
    (line) => {
      setLastMessage({ line, at: Date.now() });
      emit('line', line);
      const event = parseLine(line);
      emit('event', event);
      emit(event.type.toLowerCase(), event);

      if (event.type === 'DEVICE_STATUS') {
        setDeviceStatus({
          mode: event.mode,
          templateCount: event.templateCount,
          firmware: event.firmware,
        });
      }

      relayEvent(event);
    },
    [emit, relayEvent],
  );

  // ── Read loop ──────────────────────────────────────────────────────
  const handleReaderDone = useCallback(() => {
    keepReadingRef.current = false;
    setConnected(false);
    if (!intentionalDisconnectRef.current) {
      setError('Attendance device disconnected.');
      attemptReconnect();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /**
   * Tear down any live reader/pipe so port.close() or a re-open() never
   * hits "TypeError: Cannot release a readable stream lock in a closed
   * state" or leaves an orphaned TextDecoderStream holding the device.
   */
  const releaseStreamLocks = useCallback(async () => {
    keepReadingRef.current = false;
    const reader = readerRef.current;
    readerRef.current = null;
    if (reader) {
      try {
        await reader.cancel();
      } catch { /* stream already errored/closed */ }
      try {
        reader.releaseLock();
      } catch { /* lock already released */ }
    }
    if (readableClosedRef.current) {
      try {
        await readableClosedRef.current.catch(() => {});
      } catch { /* pipeTo rejection is expected after cancel */ }
      readableClosedRef.current = null;
    }
  }, []);

  const startReading = useCallback(() => {
    const port = portRef.current;
    if (!port || !port.readable) return;

    const decoder = new TextDecoderStream();
    readableClosedRef.current = port.readable.pipeTo(decoder.writable);
    const reader = decoder.readable.getReader();
    readerRef.current = reader;
    bufferRef.current = '';

    const readLoop = async () => {
      while (keepReadingRef.current) {
        try {
          const { done, value } = await reader.read();
          if (done) {
            handleReaderDone();
            return;
          }
          if (!value) continue;
          // Chunk may contain partial lines or several complete lines.
          bufferRef.current += value;
          const lines = bufferRef.current.split('\n');
          bufferRef.current = lines.pop(); // hold incomplete tail
          for (const raw of lines) {
            const line = raw.trim();
            if (line) handleLine(line);
          }
        } catch (err) {
          console.warn('[WebSerial] read error:', err?.name, err?.message);
          handleReaderDone();
          return;
        }
      }
    };

    readLoop();
  }, [handleLine, handleReaderDone]);

  // ── Reconnection ───────────────────────────────────────────────────
  const attemptReconnect = useCallback(() => {
    if (intentionalDisconnectRef.current) return;
    if (reconnectAttemptsRef.current >= MAX_RECONNECT_ATTEMPTS) {
      setIsReconnecting(false);
      setError('Could not reconnect to the attendance device.');
      emit('connection', { state: 'disconnected', reason: 'max-reconnect-attempts' });
      return;
    }

    reconnectAttemptsRef.current += 1;
    setIsReconnecting(true);
    emit('connection', {
      state: 'reconnecting',
      attempt: reconnectAttemptsRef.current,
    });

    reconnectTimerRef.current = setTimeout(async () => {
      const port = portRef.current;
      if (!port || intentionalDisconnectRef.current) {
        setIsReconnecting(false);
        return;
      }
      try {
        await safeOpenPort(port, BAUD_RATE);
        intentionalDisconnectRef.current = false;
        reconnectAttemptsRef.current = 0;
        setIsReconnecting(false);
        setConnected(true);
        keepReadingRef.current = true;
        startReading();
        requestDeviceStatusInternal();
        emit('connection', { state: 'connected', reconnected: true });
      } catch (err) {
        if (err?.name === 'NetworkError' || err?.name === 'NotAllowedError') {
          // Persistent OS/browser refusal — stop hammering a device that
          // needs human intervention (udev rule, dialout group, unplugged).
          setIsReconnecting(false);
          setError(err.friendlyMessage || describeOpenFailure(err));
          emit('connection', { state: 'disconnected', reason: 'open-refused', errorName: err.name });
          return;
        }
        attemptReconnect();
      }
    }, RECONNECT_DELAY_MS);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [emit, startReading]);

  // ── USB disconnect listener ────────────────────────────────────────
  const attachDisconnectListener = useCallback(() => {
    const port = portRef.current;
    if (!port) return;
    try {
      port.addEventListener('disconnect', () => {
        if (intentionalDisconnectRef.current) return;
        setConnected(false);
        keepReadingRef.current = false;
        setError('Attendance device disconnected.');
        emit('connection', { state: 'disconnected', reason: 'usb-unplugged' });
        attemptReconnect();
      });
    } catch { /* older browsers */ }
  }, [attemptReconnect, emit]);

  // ── Write queue (serialised writer lock) ───────────────────────────
  const processWriteQueue = useCallback(async () => {
    if (writingRef.current) return;
    const item = writeQueueRef.current.shift();
    if (!item) return;
    writingRef.current = true;

    const port = portRef.current;
    if (!connectedRef.current || !port || !port.writable) {
      writingRef.current = false;
      item.reject(new Error('Device not connected'));
      processWriteQueue();
      return;
    }

    let writer;
    try {
      writer = port.writable.getWriter();
    } catch (err) {
      writingRef.current = false;
      item.reject(err);
      processWriteQueue();
      return;
    }

    try {
      await writer.write(new TextEncoder().encode(`${item.command}\n`));
      item.resolve();
    } catch (err) {
      item.reject(err);
    } finally {
      try {
        writer.releaseLock();
      } catch { /* ignore */ }
      writingRef.current = false;
      processWriteQueue();
    }
  }, []);

  const sendCommand = useCallback(
    (commandString) =>
      new Promise((resolve, reject) => {
        writeQueueRef.current.push({ command: commandString, resolve, reject });
        processWriteQueue();
      }),
    [processWriteQueue],
  );

  // Convenience commands matching the firmware protocol.
  const startEnrollmentCommand = useCallback(
    (fingerprintId) => sendCommand(`ENROLL:${fingerprintId}`),
    [sendCommand],
  );
  const deleteFingerprint = useCallback(
    (fingerprintId) => sendCommand(`DELETE:${fingerprintId}`),
    [sendCommand],
  );

  function requestDeviceStatusInternal() {
    sendCommand('DEVICE_STATUS').catch(() => {});
  }

  const requestDeviceStatus = useCallback(() => {
    requestDeviceStatusInternal();
  }, []);

  const returnToAttendance = useCallback(() => sendCommand('ATTENDANCE'), [sendCommand]);
  const restartDevice = useCallback(() => sendCommand('RESTART'), [sendCommand]);

  // ── Connect / disconnect ───────────────────────────────────────────
  const connect = useCallback(
    (deviceId, { requestedPort = null } = {}) => {
      if (!isSupported) {
        return Promise.reject(
          new Error('Your browser does not support Web Serial. Use Chrome, Edge or Opera.'),
        );
      }
      // Async state race: a second click (or a re-render triggered connect)
      // must never run port.open() concurrently with the first attempt.
      if (connectInFlightRef.current) {
        console.warn('[WebSerial] Connect already in progress — joining existing attempt.');
        return connectInFlightRef.current;
      }

      const attempt = (async () => {
        setIsConnecting(true);
        setError(null);
        try {
          let port = requestedPort || portRef.current;
          if (!port) {
            port = await navigator.serial.requestPort();
          }
          portRef.current = port;

          if (deviceId) {
            deviceIdRef.current = deviceId;
            setLinkedDeviceId(deviceId);
          }

          // Drop any stale reader/pipe from a previous session before
          // re-opening the same handle.
          await releaseStreamLocks();
          await safeOpenPort(port, BAUD_RATE);

          intentionalDisconnectRef.current = false;
          reconnectAttemptsRef.current = 0;
          keepReadingRef.current = true;
          setConnected(true);
          setIsConnecting(false);

          const info = port.getInfo();
          const label =
            info.usbVendorId != null
              ? `USB ${info.usbVendorId.toString(16).toUpperCase()}:${(
                  info.usbProductId || 0
                ).toString(16).toUpperCase()}`
              : 'Serial Port';
          setDeviceInfo(label);
          savePortConfig(port, deviceIdRef.current);
          attachDisconnectListener();
          startReading();
          requestDeviceStatusInternal();

          // Bind the browser bridge to the Django device record (marks it ONLINE).
          if (deviceIdRef.current) {
            pairWebSerial(deviceIdRef.current, label).catch(() => {});
          }

          emit('connection', { state: 'connected', portInfo: label });
          return true;
        } catch (err) {
          setIsConnecting(false);
          const friendly =
            err?.friendlyMessage ||
            (err?.name === 'NotFoundError'
              ? 'No device selected.'
              : describeOpenFailure(err));
          setError(friendly);
          emit('connection', { state: 'error', errorName: err?.name, message: friendly });
          throw err;
        } finally {
          connectInFlightRef.current = null;
        }
      })();

      connectInFlightRef.current = attempt;
      return attempt;
    },
    [attachDisconnectListener, emit, isSupported, releaseStreamLocks, savePortConfig, startReading],
  );

  const disconnect = useCallback(async () => {
    intentionalDisconnectRef.current = true;
    clearTimeout(reconnectTimerRef.current);
    setIsReconnecting(false);
    await releaseStreamLocks();

    try {
      await portRef.current?.close();
    } catch { /* port already closed or never opened */ }

    setConnected(false);
    clearPortConfig();
    emit('connection', { state: 'disconnected', reason: 'user-disconnect' });
  }, [clearPortConfig, emit, releaseStreamLocks]);

  const clearError = useCallback(() => setError(null), []);

  // ── Auto-reconnect previously authorized port on mount ─────────────
  useEffect(() => {
    if (!isSupported || !mayUseReader) return undefined;

    let cancelled = false;
    async function autoReconnect() {
      try {
        const ports = await navigator.serial.getPorts();
        if (cancelled || ports.length === 0) return;
        const saved = loadPortConfig();
        let target = ports[0];
        if (saved?.usbVendorId != null) {
          const match = ports.find((p) => {
            const info = p.getInfo();
            return (
              info.usbVendorId === saved.usbVendorId &&
              info.usbProductId === saved.usbProductId
            );
          });
          if (match) target = match;
        }
        if (saved?.deviceId && !deviceIdRef.current) {
          deviceIdRef.current = saved.deviceId;
          setLinkedDeviceId(saved.deviceId);
        }
        portRef.current = target;
        setIsReconnecting(true);
        await safeOpenPort(target, BAUD_RATE);
        if (cancelled) return;
        intentionalDisconnectRef.current = false;
        keepReadingRef.current = true;
        setIsReconnecting(false);
        setConnected(true);
        const info = target.getInfo();
        setDeviceInfo(
          info.usbVendorId != null
            ? `USB ${info.usbVendorId.toString(16).toUpperCase()}:${(
                info.usbProductId || 0
              ).toString(16).toUpperCase()}`
            : 'Serial Port',
        );
        attachDisconnectListener();
        startReading();
        requestDeviceStatusInternal();
        if (deviceIdRef.current) {
          pairWebSerial(deviceIdRef.current, 'auto-reconnect').catch(() => {});
        }
        emit('connection', { state: 'connected', auto: true });
      } catch (err) {
        if (!cancelled) {
          setIsReconnecting(false);
          portRef.current = null;
          // Auto-reconnect is best-effort: log OS-level refusals clearly
          // but never block the UI — the user can connect manually.
          if (err?.name === 'NetworkError' || err?.name === 'NotAllowedError') {
            console.warn('[WebSerial] auto-reconnect refused:', err.friendlyMessage || err.message);
          }
        }
      }
    }
    autoReconnect();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isSupported, mayUseReader]);

  // ── Periodic DEVICE_STATUS heartbeat keeps Django last_seen fresh ──
  useEffect(() => {
    if (!isConnected) return undefined;
    const timer = setInterval(() => {
      requestDeviceStatusInternal();
    }, HEARTBEAT_INTERVAL_MS);
    heartbeatTimerRef.current = timer;
    return () => clearInterval(timer);
  }, [isConnected]);

  // Cleanup on final unmount (app teardown only).
  useEffect(
    () => () => {
      keepReadingRef.current = false;
      clearTimeout(reconnectTimerRef.current);
      clearInterval(heartbeatTimerRef.current);
    },
    [],
  );

  const value = useMemo(
    () => ({
      // state
      isSupported,
      isConnected,
      isConnecting,
      isReconnecting,
      deviceInfo,
      linkedDeviceId,
      deviceStatus,
      lastMessage,
      error,
      // actions
      connect,
      disconnect,
      sendCommand,
      startEnrollment: startEnrollmentCommand,
      deleteFingerprint,
      requestDeviceStatus,
      returnToAttendance,
      restartDevice,
      setLinkedDevice,
      clearError,
      // events
      subscribe,
    }),
    [
      isSupported,
      isConnected,
      isConnecting,
      isReconnecting,
      deviceInfo,
      linkedDeviceId,
      deviceStatus,
      lastMessage,
      error,
      connect,
      disconnect,
      sendCommand,
      startEnrollmentCommand,
      deleteFingerprint,
      requestDeviceStatus,
      returnToAttendance,
      restartDevice,
      setLinkedDevice,
      clearError,
      subscribe,
    ],
  );

  return <WebSerialContext.Provider value={value}>{children}</WebSerialContext.Provider>;
}

export function useWebSerial() {
  const context = useContext(WebSerialContext);
  if (!context) throw new Error('useWebSerial must be used within WebSerialProvider');
  return context;
}
