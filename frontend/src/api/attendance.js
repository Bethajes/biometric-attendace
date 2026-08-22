import { http, qs } from './client';

/** Submit one fingerprint scan. Django decides everything else. */
export function submitScan({ fingerprintId, deviceId, eventId }) {
  return http.post('/api/attendance/scan/', {
    fingerprint_id: fingerprintId,
    device_id: deviceId ?? undefined,
    event_id: eventId,
  });
}

export async function listAttendanceRecords(params = {}) {
  return http.get(`/api/attendance/records/${qs(params)}`);
}

export async function liveActivity(limit = 15) {
  const data = await http.get(`/api/activity/live/${qs({ limit })}`);
  return data.logs;
}
