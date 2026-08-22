/**
 * SmartAttend Web Serial Bridge v3
 *
 * Singleton manager for a single persistent WebSerial connection.
 * Survives page navigations via auto-reconnect and shared event bus.
 *
 * Usage:
 *   var serial = SmartAttendSerial.getInstance({ csrfToken: '...', baseUrl: '/devices/api' });
 *   serial.autoReconnect();
 *   serial.on('connected', function(data) { ... });
 *   serial.on('scan', function(event) { ... });
 *   await serial.connect(deviceId);
 *   await serial.sendCommand('ENROLL:123');
 *
 * Arduino -> Browser protocol (line-delimited, \n terminated):
 *   MATCH:<id>:<score>              Fingerprint matched
 *   NO_MATCH                        No match found
 *   ENROLL_PRESS_1                  Prompt: place finger
 *   ENROLL_PRESS_2                  Prompt: place same finger again
 *   REG_SUCCESS:<id>                Enrollment completed successfully
 *   REG_FAILED:<reason>             Enrollment failed
 *   STATUS:<mode>:<count>:<fw>      Device status report
 *   ACK:<command>                   Command acknowledged
 *   ERROR:<msg>                     Error
 *   INFO:<msg>                      Informational
 *
 * Browser -> Arduino protocol:
 *   ENROLL:<id>\n                   Start enrollment at slot <id>
 *   DELETE:<id>\n                   Delete template at slot <id>
 *   ATTENDANCE\n                    Switch to attendance mode
 *   DEVICE_STATUS\n                 Request status report
 *   RESTART\n                       Software restart
 */

(function() {
  'use strict';

  var RECONNECT_STORAGE_KEY = 'smartattend_serial_config';
  var RECONNECT_DELAY_MS = 2000;
  var MAX_RECONNECT_ATTEMPTS = 5;

  var _instance = null;

  // ── Constructor ──────────────────────────────────────────────────────

  function SmartAttendSerial(options) {
    options = options || {};
    this.baudRate = options.baudRate || 9600;
    this.csrfToken = options.csrfToken || '';
    this.deviceId = options.deviceId || null;
    this.baseUrl = options.baseUrl || '/devices/api';

    this.port = null;
    this._reader = null;
    this._readableStreamClosed = null;

    this.connected = false;
    this.reconnecting = false;
    this._keepReading = false;
    this._reconnectAttempts = 0;
    this._intentionalDisconnect = false;

    // Event bus: { eventName: [callback, ...] }
    this._listeners = {};

    // Legacy single-callback support (backward compat)
    this._onLine = null;
    this._onEvent = null;
    this._onConnectionChange = null;

    // Write queue: serialises all writes so the writer lock is never contested
    this._writeQueue = [];
    this._writing = false;
  }

  // ── Singleton ────────────────────────────────────────────────────────

  SmartAttendSerial.getInstance = function(options) {
    if (!_instance) {
      _instance = new SmartAttendSerial(options);
    } else if (options) {
      if (options.csrfToken) _instance.csrfToken = options.csrfToken;
      if (options.baseUrl) _instance.baseUrl = options.baseUrl;
      if (options.baudRate) _instance.baudRate = options.baudRate;
    }
    return _instance;
  };

  SmartAttendSerial.resetInstance = function() {
    _instance = null;
  };

  // ── Event bus ────────────────────────────────────────────────────────

  SmartAttendSerial.prototype.on = function(eventName, cb) {
    if (!this._listeners[eventName]) {
      this._listeners[eventName] = [];
    }
    this._listeners[eventName].push(cb);
    var self = this;
    return function unsubscribe() {
      var list = self._listeners[eventName];
      if (!list) return;
      var idx = list.indexOf(cb);
      if (idx !== -1) list.splice(idx, 1);
    };
  };

  SmartAttendSerial.prototype._emitEvent = function(eventName, data) {
    var list = this._listeners[eventName];
    if (list) {
      for (var i = 0; i < list.length; i++) {
        try { list[i](data); } catch(e) { console.error('[SmartAttend] Event handler error:', e); }
      }
    }
  };

  // ── Legacy callback setters (backward compat) ────────────────────────

  SmartAttendSerial.prototype.onLine = function(cb) { this._onLine = cb; return this; };
  SmartAttendSerial.prototype.onEvent = function(cb) { this._onEvent = cb; return this; };
  SmartAttendSerial.prototype.onConnectionChange = function(cb) {
    this._onConnectionChange = cb;
    return this;
  };

  // ── Public API ───────────────────────────────────────────────────────

  SmartAttendSerial.prototype.supported = function() {
    return 'serial' in navigator;
  };

  SmartAttendSerial.prototype.requestPort = function() {
    var self = this;
    if (!this.supported()) {
      return Promise.reject(new Error(
        'Web Serial API not supported. Use Chrome 89+, Edge 89+, or Opera 75+.'
      ));
    }
    return navigator.serial.requestPort().then(function(port) {
      self.port = port;
      self._attachDisconnectListener();
      self._savePortConfig(port);
      return port;
    });
  };

  SmartAttendSerial.prototype.connect = function(deviceId) {
    var self = this;
    if (deviceId) this.deviceId = deviceId;

    console.log('%c[SERIAL] connect() called, deviceId=' + deviceId + ', existing port=' + !!this.port, 'color: #00ccff; font-weight: bold;');

    var promise;
    if (this.port) {
      promise = Promise.resolve(this.port);
    } else {
      promise = this.requestPort();
    }

    return promise.then(function() {
      console.log('%c[SERIAL] Opening port at ' + self.baudRate + ' baud...', 'color: #00ccff;');
      return self.port.open({ baudRate: self.baudRate });
    }).then(function() {
      self.connected = true;
      self._keepReading = true;
      self._reconnectAttempts = 0;
      self._intentionalDisconnect = false;
      self._attachDisconnectListener();
      self._attachUnloadHandler();

      var info = self._getPortLabel();
      var payload = { portInfo: info, deviceId: self.deviceId };
      console.log('%c[SERIAL] CONNECTED:', 'color: #00ff00; font-weight: bold;', info, 'deviceId=' + self.deviceId);
      self._emit('connected', payload);
      self._emitLegacy('connected', payload);
      self._startReading();
      return true;
    }).catch(function(err) {
      console.error('%c[SERIAL] connect() FAILED:', 'color: #ff3333; font-weight: bold;', err.name, err.message);
      throw err;
    });
  };

  SmartAttendSerial.prototype.autoReconnect = function() {
    var self = this;
    if (!this.supported()) return Promise.resolve(false);

    console.log('%c[SERIAL] autoReconnect() checking for previously authorized ports...', 'color: #00ccff;');

    return navigator.serial.getPorts().then(function(ports) {
      console.log('%c[SERIAL] getPorts() returned ' + ports.length + ' authorized port(s)', 'color: #00ccff;');
      if (ports.length === 0) return false;

      var saved = self._loadPortConfig();
      var target = ports[0];

      if (saved && saved.usbVendorId != null) {
        for (var i = 0; i < ports.length; i++) {
          var info = ports[i].getInfo();
          if (info.usbVendorId === saved.usbVendorId &&
              info.usbProductId === saved.usbProductId) {
            target = ports[i];
            break;
          }
        }
      }

      if (saved && saved.deviceId && !self.deviceId) {
        self.deviceId = saved.deviceId;
      }

      self.port = target;
      self._emit('reconnecting', {});
      self._emitLegacy('reconnecting', {});

      return self._tryOpenPort(target, 0);
    });
  };

  SmartAttendSerial.prototype._tryOpenPort = function(target, attempt) {
    var self = this;
    var MAX_ATTEMPTS = 3;
    var DELAY_MS = 800;

    var openChain = Promise.resolve();
    if (target.readable !== null || target.writable !== null) {
      console.log('%c[SERIAL] Port in stale state, closing first...', 'color: #ff9900;');
      openChain = target.close().catch(function() {});
    }

    return openChain.then(function() {
      console.log('%c[SERIAL] autoReconnect: opening port (attempt ' + (attempt + 1) + '/' + MAX_ATTEMPTS + ') at ' + self.baudRate + ' baud...', 'color: #00ccff;');
      return self.port.open({ baudRate: self.baudRate });
    }).then(function() {
      self.connected = true;
      self._keepReading = true;
      self._reconnectAttempts = 0;
      self._intentionalDisconnect = false;
      self._attachDisconnectListener();
      self._attachUnloadHandler();

      var info = self._getPortLabel();
      var payload = { portInfo: info, deviceId: self.deviceId, auto: true };
      console.log('%c[SERIAL] AUTO-RECONNECTED:', 'color: #00ff00; font-weight: bold;', info);
      self._emit('connected', payload);
      self._emitLegacy('connected', payload);
      self._startReading();
      return true;
    }).catch(function(err) {
      console.warn('%c[SERIAL] autoReconnect attempt ' + (attempt + 1) + ' failed:', 'color: #ff9900;', err.name, err.message);
      if (attempt + 1 < MAX_ATTEMPTS) {
        return new Promise(function(resolve) {
          setTimeout(function() {
            self._tryOpenPort(target, attempt + 1).then(resolve);
          }, DELAY_MS);
        });
      }
      console.error('%c[SERIAL] autoReconnect: all ' + MAX_ATTEMPTS + ' attempts failed', 'color: #ff3333; font-weight: bold;');
      self._emit('disconnected', { reason: 'auto-reconnect-failed', error: err.message });
      self._emitLegacy('disconnected', { reason: 'auto-reconnect-failed', error: err.message });
      return false;
    });
  };

  // ── Write queue (serialised, lock-safe) ──────────────────────────────

  SmartAttendSerial.prototype.sendCommand = function(commandString) {
    return this.writeToSerial(commandString);
  };

  SmartAttendSerial.prototype.writeToSerial = function(commandString) {
    var self = this;

    return new Promise(function(resolve, reject) {
      self._writeQueue.push({ command: commandString, resolve: resolve, reject: reject });
      self._processWriteQueue();
    });
  };

  SmartAttendSerial.prototype._processWriteQueue = function() {
    if (this._writing) return;
    if (this._writeQueue.length === 0) return;

    var self = this;
    var item = this._writeQueue.shift();
    this._writing = true;

    console.log('%c[SERIAL TX]:', 'color: #ff6600; font-weight: bold;', item.command, '| queue depth:', this._writeQueue.length);

    if (!this.connected || !this.port || !this.port.writable) {
      console.error('%c[SERIAL TX] ABORT - not connected. connected=' + this.connected + ' port=' + !!this.port + ' writable=' + !!(this.port && this.port.writable), 'color: #ff3333;');
      this._writing = false;
      item.reject(new Error('Device not connected'));
      this._processWriteQueue();
      return;
    }

    var encoder = new TextEncoder();
    var data = encoder.encode(item.command + '\n');
    var writer;

    try {
      writer = this.port.writable.getWriter();
    } catch (err) {
      console.error('%c[SERIAL TX] getWriter() FAILED:', 'color: #ff3333; font-weight: bold;', err.name, err.message);
      this._writing = false;
      item.reject(err);
      this._processWriteQueue();
      return;
    }

    writer.write(data).then(function() {
      console.log('%c[SERIAL TX] OK:', 'color: #00ff00;', item.command);
      item.resolve();
    }).catch(function(err) {
      console.error('%c[SERIAL TX] WRITE FAILED:', 'color: #ff3333;', item.command, err.name, err.message);
      item.reject(err);
    }).then(function() {
      try { writer.releaseLock(); } catch(_) {}
      self._writing = false;
      self._processWriteQueue();
    });
  };

  // ── Convenience write methods ────────────────────────────────────────

  SmartAttendSerial.prototype.startEnrollment = function(fingerprintId) {
    return this.writeToSerial('ENROLL:' + fingerprintId);
  };

  SmartAttendSerial.prototype.deleteFingerprint = function(fingerprintId) {
    return this.writeToSerial('DELETE:' + fingerprintId);
  };

  SmartAttendSerial.prototype.requestDeviceStatus = function() {
    return this.writeToSerial('DEVICE_STATUS');
  };

  SmartAttendSerial.prototype.returnToAttendance = function() {
    return this.writeToSerial('ATTENDANCE');
  };

  SmartAttendSerial.prototype.restartDevice = function() {
    return this.writeToSerial('RESTART');
  };

  SmartAttendSerial.prototype.setDeviceId = function(id) {
    this.deviceId = id;
    try {
      var raw = localStorage.getItem(RECONNECT_STORAGE_KEY);
      var config = raw ? JSON.parse(raw) : {};
      config.deviceId = id;
      localStorage.setItem(RECONNECT_STORAGE_KEY, JSON.stringify(config));
    } catch(_) {}
  };

  // ── Disconnect ───────────────────────────────────────────────────────

  SmartAttendSerial.prototype.disconnect = function() {
    var self = this;
    console.log('%c[SERIAL] disconnect() called (intentional)', 'color: #ff9900; font-weight: bold;');
    this._intentionalDisconnect = true;

    return this._cleanupReader().then(function() {
      if (self.port) {
        return self.port.close().catch(function() {});
      }
    }).then(function() {
      self.connected = false;
      self._clearPortConfig();
      self._emit('disconnected', { reason: 'user-disconnect' });
      self._emitLegacy('disconnected', { reason: 'user-disconnect' });
    });
  };

  // ── Private: Reading ─────────────────────────────────────────────────

  SmartAttendSerial.prototype._startReading = function() {
    var self = this;
    var decoder = new TextDecoderStream();

    console.log('%c[SERIAL] _startReading() — pipeTo active, beginning read loop', 'color: #00ccff;');
    this._readableStreamClosed = this.port.readable.pipeTo(decoder.writable);
    var reader = decoder.readable.getReader();
    this._reader = reader;

    var buffer = '';

    function readLoop() {
      if (!self._keepReading) return;
      reader.read().then(function(result) {
        if (result.done) {
          console.warn('%c[SERIAL] Reader stream done (done=true)', 'color: #ff9900; font-weight: bold;');
          self._onReaderDone();
          return;
        }
        var value = result.value;
        if (!value) { readLoop(); return; }

        console.log('%c[RAW SERIAL IN]:', 'color: #00ff00; font-weight: bold;', value);

        buffer += value;
        var lines = buffer.split('\n');
        buffer = lines.pop();

        for (var i = 0; i < lines.length; i++) {
          var trimmed = lines[i].trim();
          if (trimmed) {
            console.log('%c[PARSED LINE]:', 'color: #00ccff;', trimmed);
            self._handleLine(trimmed);
          }
        }

        readLoop();
      }).catch(function(err) {
        console.error('%c[SERIAL] Read error:', 'color: #ff3333; font-weight: bold;', err.name, err.message, err);
        self._onReaderDone();
      });
    }

    readLoop();
  };

  SmartAttendSerial.prototype._cleanupReader = function() {
    var self = this;
    this._keepReading = false;

    var chain = Promise.resolve();

    if (this._reader) {
      chain = chain.then(function() {
        return self._reader.cancel().catch(function() {});
      }).then(function() {
        try { self._reader.releaseLock(); } catch(_) {}
        self._reader = null;
      });
    }

    if (this._readableStreamClosed) {
      chain = chain.then(function() {
        return self._readableStreamClosed.catch(function() {});
      });
      this._readableStreamClosed = null;
    }

    return chain;
  };

  SmartAttendSerial.prototype._onReaderDone = function() {
    this.connected = false;
    if (!this._intentionalDisconnect) {
      console.warn('%c[SERIAL] Reader stream ended unexpectedly. Initiating reconnect...', 'color: #ff9900; font-weight: bold;');
      this._emit('disconnected', { reason: 'stream-ended' });
      this._emitLegacy('disconnected', { reason: 'stream-ended' });
      this._attemptReconnect();
    } else {
      console.log('%c[SERIAL] Reader stream ended (intentional disconnect)', 'color: #999;');
    }
  };

  SmartAttendSerial.prototype._attemptReconnect = function() {
    var self = this;
    if (this._reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
      console.error('%c[SERIAL] Max reconnect attempts (' + MAX_RECONNECT_ATTEMPTS + ') reached', 'color: #ff3333; font-weight: bold;');
      this._emit('disconnected', { reason: 'max-reconnect-attempts' });
      this._emitLegacy('disconnected', { reason: 'max-reconnect-attempts' });
      return;
    }

    this._reconnectAttempts++;
    this.reconnecting = true;
    console.log('%c[SERIAL] Reconnect attempt ' + this._reconnectAttempts + '/' + MAX_RECONNECT_ATTEMPTS + ' in ' + RECONNECT_DELAY_MS + 'ms...', 'color: #ff9900;');
    this._emit('reconnecting', { attempt: this._reconnectAttempts });
    this._emitLegacy('reconnecting', { attempt: this._reconnectAttempts });

    setTimeout(function() {
      if (!self.port) {
        self.reconnecting = false;
        return;
      }
      self.port.open({ baudRate: self.baudRate }).then(function() {
        self.connected = true;
        self.reconnecting = false;
        self._keepReading = true;
        self._reconnectAttempts = 0;
        self._attachDisconnectListener();

        var info = self._getPortLabel();
        var payload = { portInfo: info, deviceId: self.deviceId, reconnected: true };
        console.log('%c[SERIAL] RECONNECTED:', 'color: #00ff00; font-weight: bold;', info);
        self._emit('connected', payload);
        self._emitLegacy('connected', payload);
        self._startReading();
      }).catch(function(err) {
        console.warn('%c[SERIAL] Reconnect attempt failed:', 'color: #ff9900;', err.name, err.message);
        self.reconnecting = false;
        self._attemptReconnect();
      });
    }, RECONNECT_DELAY_MS);
  };

  // ── Private: Disconnect listener ─────────────────────────────────────

  SmartAttendSerial.prototype._attachDisconnectListener = function() {
    var self = this;
    if (!this.port) return;

    try {
      this.port.addEventListener('disconnect', function() {
        if (self._intentionalDisconnect) return;
        console.warn('%c[SERIAL] USB DISCONNECT EVENT received from browser', 'color: #ff3333; font-weight: bold;');
        self.connected = false;
        self._keepReading = false;
        self._emit('disconnected', { reason: 'usb-unplugged' });
        self._emitLegacy('disconnected', { reason: 'usb-unplugged' });
        self._attemptReconnect();
      });
    } catch(_) {}
  };

  // ── Private: Unload cleanup ─────────────────────────────────────────

  SmartAttendSerial.prototype._attachUnloadHandler = function() {
    var self = this;
    if (this._unloadAttached) return;
    this._unloadAttached = true;

    var handler = function() {
      if (self._reader) {
        try { self._reader.cancel(); } catch(_) {}
        try { self._reader.releaseLock(); } catch(_) {}
      }
      if (self.port) {
        try { self.port.close(); } catch(_) {}
      }
    };

    window.addEventListener('beforeunload', handler);
    window.addEventListener('pagehide', handler);
  };

  // ── Private: Line parsing ────────────────────────────────────────────

  SmartAttendSerial.prototype._handleLine = function(line) {
    this._emit('line', line);
    if (this._onLine) this._onLine(line);

    var event = this._parseLine(line);
    if (event) {
      console.log('%c[SERIAL EVENT]:', 'color: #cc66ff; font-weight: bold;', event.type, event);
      this._emit(event.type.toLowerCase(), event);
      if (this._onEvent) this._onEvent(event);
      this._relayEvent(event);
    }
  };

  SmartAttendSerial.prototype._parseLine = function(line) {
    var parts = line.split(':');
    var type = parts[0];

    switch (type) {
      case 'MATCH':
        return {
          type: 'ATTENDANCE_SCAN',
          fingerprintId: parseInt(parts[1], 10),
          score: parseInt(parts[2], 10) || 0,
          raw: line
        };

      case 'ENROLL_PRESS_1':
        return { type: 'ENROLL_PRESS_1', raw: line };

      case 'ENROLL_PRESS_2':
        return { type: 'ENROLL_PRESS_2', raw: line };

      case 'REG_SUCCESS':
        return {
          type: 'REG_SUCCESS',
          fingerprintId: parseInt(parts[1], 10),
          raw: line
        };

      case 'REG_FAILED':
        return {
          type: 'REG_FAILED',
          message: parts.slice(1).join(':') || 'Registration failed',
          raw: line
        };

      case 'ENROLL_PROGRESS':
        return {
          type: 'ENROLL_PROGRESS',
          step: parseInt(parts[1], 10) || 0,
          message: parts.slice(2).join(':'),
          raw: line
        };

      case 'ENROLL_SUCCESS':
        return {
          type: 'ENROLL_SUCCESS',
          fingerprintId: parseInt(parts[1], 10),
          raw: line
        };

      case 'ENROLL_FAIL':
      case 'ENROLL_FAIL:':
        return {
          type: 'ENROLL_FAIL',
          message: parts.slice(1).join(':') || 'Enrollment failed',
          raw: line
        };

      case 'NO_MATCH':
        return { type: 'NO_MATCH', raw: line };

      case 'DELETED':
        return {
          type: 'DELETE_SUCCESS',
          fingerprintId: parseInt(parts[1], 10),
          raw: line
        };

      case 'DELETE_FAIL':
      case 'DELETE_FAIL:':
        return {
          type: 'DELETE_FAIL',
          message: parts.slice(1).join(':') || 'Delete failed',
          raw: line
        };

      case 'STATUS':
        return {
          type: 'DEVICE_STATUS',
          mode: parts[1] || 'UNKNOWN',
          templateCount: parseInt(parts[2], 10) || 0,
          firmware: parts.slice(3).join(':'),
          raw: line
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
  };

  // ── Private: Event relay to Django backend ───────────────────────────

  SmartAttendSerial.prototype._relayEvent = function(event) {
    if (!this.deviceId) return;

    var csrfToken = this.csrfToken || this._getCSRFToken();
    if (!csrfToken) return;

    var self = this;

    switch (event.type) {
      case 'ATTENDANCE_SCAN':
        this._post('/webserial/attendance/', {
          device_id: this.deviceId,
          fingerprint_id: event.fingerprintId,
          event_id: 'ws-' + Date.now() + '-' + event.fingerprintId,
        }, csrfToken).catch(function(e) {
          console.warn('[SmartAttend] Attendance relay failed:', e.message);
        });
        break;

      case 'REG_SUCCESS':
        this._post('/webserial/enrollment/complete/', {
          device_id: this.deviceId,
          fingerprint_id: event.fingerprintId,
        }, csrfToken).catch(function(e) {
          console.warn('[SmartAttend] Enrollment relay failed:', e.message);
        });
        break;

      case 'ENROLL_SUCCESS':
        this._post('/webserial/enrollment/complete/', {
          device_id: this.deviceId,
          fingerprint_id: event.fingerprintId,
        }, csrfToken).catch(function(e) {
          console.warn('[SmartAttend] Enrollment relay failed:', e.message);
        });
        break;

      case 'REG_FAILED':
      case 'ENROLL_FAIL':
        this._post('/webserial/enrollment/fail/', {
          device_id: this.deviceId,
          message: event.message,
        }, csrfToken).catch(function(e) {
          console.warn('[SmartAttend] Enrollment fail relay failed:', e.message);
        });
        break;

      case 'DEVICE_STATUS':
        this._post('/webserial/heartbeat/', {
          device_id: this.deviceId,
          firmware_version: event.firmware,
          template_count: event.templateCount,
          mode: event.mode,
        }, csrfToken).catch(function(e) {
          console.warn('[SmartAttend] Heartbeat relay failed:', e.message);
        });
        break;

      case 'ERROR':
        this._post('/webserial/error/', {
          device_id: this.deviceId,
          message: event.message,
        }, csrfToken).catch(function(e) {});
        break;

      case 'UNKNOWN':
      case 'INFO':
        this._post('/webserial/raw/', {
          device_id: this.deviceId,
          message: event.raw,
        }, csrfToken).catch(function(e) {});
        break;
    }
  };

  // ── Private: HTTP helper ─────────────────────────────────────────────

  SmartAttendSerial.prototype._post = function(path, body, csrfToken) {
    return fetch(this.baseUrl + path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken,
      },
      body: JSON.stringify(body),
    }).then(function(resp) {
      if (!resp.ok) {
        return resp.json().then(function(data) {
          throw new Error(data.error || 'HTTP ' + resp.status);
        });
      }
      return resp.json();
    });
  };

  // ── Private: Port config persistence (for auto-reconnect) ───────────

  SmartAttendSerial.prototype._savePortConfig = function(port) {
    try {
      var info = port.getInfo();
      var config = {
        usbVendorId: info.usbVendorId || null,
        usbProductId: info.usbProductId || null,
        deviceId: this.deviceId,
        timestamp: Date.now(),
      };
      localStorage.setItem(RECONNECT_STORAGE_KEY, JSON.stringify(config));
    } catch(_) {}
  };

  SmartAttendSerial.prototype._loadPortConfig = function() {
    try {
      var raw = localStorage.getItem(RECONNECT_STORAGE_KEY);
      if (!raw) return null;
      return JSON.parse(raw);
    } catch(_) {
      return null;
    }
  };

  SmartAttendSerial.prototype._clearPortConfig = function() {
    try {
      localStorage.removeItem(RECONNECT_STORAGE_KEY);
    } catch(_) {}
  };

  // ── Private: Legacy emit (single-callback backward compat) ──────────

  SmartAttendSerial.prototype._emitLegacy = function(state, detail) {
    if (this._onConnectionChange) {
      var payload = { state: state };
      if (detail) {
        var keys = Object.keys(detail);
        for (var i = 0; i < keys.length; i++) {
          payload[keys[i]] = detail[keys[i]];
        }
      }
      this._onConnectionChange(payload);
    }
  };

  // Keep _emit for event bus; rename legacy
  SmartAttendSerial.prototype._emit = function(eventName, data) {
    this._emitEvent(eventName, data);
  };

  // ── Private: Port label ─────────────────────────────────────────────

  SmartAttendSerial.prototype._getPortLabel = function() {
    if (!this.port) return 'Serial Port';
    var info = this.port.getInfo();
    if (info.usbProductInfo) {
      var name = (info.usbProductInfo.manufacturerName || '') + ' ' +
                 (info.usbProductInfo.productName || '');
      return name.trim() || 'Serial Port';
    }
    if (info.usbVendorId) {
      return 'VID:' + info.usbVendorId.toString(16).toUpperCase() +
             ' PID:' + (info.usbProductId || 0).toString(16).toUpperCase();
    }
    return 'Serial Port';
  };

  SmartAttendSerial.prototype._getCSRFToken = function() {
    var cookies = document.cookie.split(';');
    for (var i = 0; i < cookies.length; i++) {
      var parts = cookies[i].trim().split('=');
      if (parts[0] === 'csrftoken') return decodeURIComponent(parts[1]);
    }
    return '';
  };

  // ── Export ────────────────────────────────────────────────────────────

  window.SmartAttendSerial = SmartAttendSerial;

})();
