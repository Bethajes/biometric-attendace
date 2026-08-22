import { http, qs } from './client';

export async function listDevices(params = {}) {
  const data = await http.get(`/api/devices/${qs(params)}`);
  return data.results;
}

export async function getDevice(id) {
  return http.get(`/api/devices/${id}/`);
}

export function renameDevice(id, name) {
  return http.patch(`/api/devices/${id}/`, { name });
}

export function setDeviceActive(id, isActive) {
  return http.patch(`/api/devices/${id}/`, { is_active: isActive });
}

// ── Web Serial relay endpoints (session-authenticated, existing backend) ──

export function pairWebSerial(deviceId, portInfo) {
  return http.post('/devices/api/webserial/pair/', {
    device_id: deviceId,
    port_info: portInfo,
  });
}

export function sendWebSerialHeartbeat(deviceId, payload = {}) {
  return http.post('/devices/api/webserial/heartbeat/', {
    device_id: deviceId,
    ...payload,
  });
}

export function sendWebSerialRaw(deviceId, message) {
  return http.post('/devices/api/webserial/raw/', {
    device_id: deviceId,
    message,
  });
}

export function sendWebSerialError(deviceId, message) {
  return http.post('/devices/api/webserial/error/', {
    device_id: deviceId,
    message,
  });
}

export function completeWebSerialEnrollment(deviceId, fingerprintId, employeeId) {
  return http.post('/devices/api/webserial/enrollment/complete/', {
    device_id: deviceId,
    fingerprint_id: fingerprintId,
    employee_id: employeeId ?? undefined,
  });
}

export function failWebSerialEnrollment(deviceId, message) {
  return http.post('/devices/api/webserial/enrollment/fail/', {
    device_id: deviceId,
    message,
  });
}
