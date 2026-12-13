import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const API = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '') + '/api/v1';
const roles = ['astronaut', 'operator', 'medical_officer', 'admin'];
const LIVE_DEVICE_ID = 'HW2-8C94DF4CD9C8';
const isBluetoothDevice = device => Boolean(
  device &&
  typeof device.addEventListener === 'function' &&
  typeof device.gatt?.connect === 'function'
);
const BLE_SERVICE_UUID = '6e400001-b5a3-f393-e0a9-e50e24dcca9e';
const BLE_RX_CHARACTERISTIC_UUID = '6e400002-b5a3-f393-e0a9-e50e24dcca9e';
const BLE_TX_CHARACTERISTIC_UUID = '6e400003-b5a3-f393-e0a9-e50e24dcca9e';
const terminalReminderStatuses = new Set(['completed', 'cancelled', 'dismissed']);
const fmt = (v, options = {}) => {
  if (!v) return '—';
  const date = new Date(v);
  if (!Number.isFinite(date.getTime())) return '—';
  const { dateStyle = 'medium', timeStyle = 'short', ...parts } = options;
  const formatOptions = { ...parts };
  if (dateStyle && dateStyle !== 'none') formatOptions.dateStyle = dateStyle;
  if (timeStyle && timeStyle !== 'none') formatOptions.timeStyle = timeStyle;
  try { return new Intl.DateTimeFormat(undefined, formatOptions).format(date); }
  catch { return '—'; }
};
const printable = value => {
  if (value == null) return '—';
  if (typeof value === 'object') {
    if ('v' in value) return printable(value.v);
    return JSON.stringify(value);
  }
  return String(value);
};
function batteryLabel(device, percentage) {
  if (device?.battery_valid === false) return 'Battery % unavailable';
  if (percentage == null) return 'No battery reading';
  return `${percentage}%${device?.battery_charging === true ? ' · charging' : ''}`;
}
const freshDevice = device => device?.online === true &&
  Number.isFinite(new Date(device.last_seen_at).getTime()) && Date.now() - new Date(device.last_seen_at).getTime() <= 90000;
const freshReading = reading => reading?.source === 'device' &&
  reading.simulated !== true && Number.isFinite(Number(reading.age_s)) && Number(reading.age_s) <= 90;
const contactQualities = new Set(['GOOD', 'WARMUP', 'IRREGULAR', 'LOW_PERFUSION', 'MOTION', 'SATURATED']);
const hasSensorContact = quality => contactQualities.has(String(quality || '').trim().toUpperCase());
function normalizeBleVitals(envelope, receivedAt) {
  if (envelope?.type !== 'vitals.live' || envelope.device_id?.toUpperCase() !== LIVE_DEVICE_ID || !envelope.payload) return null;
  const payload = envelope.payload;
  const envelopeTime = new Date(envelope.ts_utc);
  const tsUtc = Number.isFinite(envelopeTime.getTime()) && envelopeTime.getTime() > 946684800000
    ? envelopeTime.toISOString() : new Date(receivedAt).toISOString();
  return {
    device_id: envelope.device_id,
    astronaut_id: envelope.astronaut_id || null,
    source: 'bluetooth',
    simulated: false,
    received_at: receivedAt,
    age_s: 0,
    ts_utc: tsUtc,
    overall: payload.overall || 'UNRELIABLE',
    hr: payload.hr || { v: null, q: 'NO DATA' },
    spo2: { ...(payload.spo2 || { q: 'NO DATA' }), v: hasSensorContact(payload.spo2?.q) ? payload.spo2?.v ?? null : null, trend_v: payload.spo2?.v ?? null, z: hasSensorContact(payload.spo2?.q) ? payload.spo2?.z ?? null : null },
    temp: { ...(payload.temp || { q: 'NO DATA' }), v: hasSensorContact(payload.temp?.q) ? payload.temp?.v ?? null : null, sensor_v: payload.temp?.v ?? null, z: hasSensorContact(payload.temp?.q) ? payload.temp?.z ?? null : null },
    signal: {
      pi_pct: payload.ppg?.pi ?? null,
      ir_dc: payload.ppg?.ir_dc ?? null,
      red_dc: payload.ppg?.red_dc ?? null,
    },
    motion: payload.motion || {},
    battery_pct: payload.battery?.valid === false ? null : payload.battery?.pct ?? null,
    battery_mv: payload.battery?.valid === false ? null : payload.battery?.mv ?? null,
    battery_charging: payload.battery?.valid === false ? null : payload.battery?.charging ?? null,
    battery_valid: payload.battery?.valid ?? null,
    rssi: payload.rssi ?? null,
  };
}
async function writeBleControlFrame(control, suffix, payload) {
  const bytes = new TextEncoder().encode(`${suffix} ${JSON.stringify(payload)}\n`);
  const chunkSize = 180;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    await control.writeValue(bytes.slice(offset, Math.min(bytes.length, offset + chunkSize)));
  }
}
function liveOverview(raw, devices, alerts, sos, ble) {
  if (!raw) return raw;
  const bleAge = ble?.latest ? Math.max(0, (Date.now() - ble.latest.received_at) / 1000) : Infinity;
  const hasFreshBle = Boolean(ble?.connected && ble?.deviceId && ble.latest?.device_id === ble.deviceId && bleAge <= 90);
  const assignedBleDevice = devices.find(device => device.device_id === ble?.deviceId);
  const bleAstronautId = ble?.latest?.astronaut_id || assignedBleDevice?.astronaut_id || null;
  const bleDevice = ble?.connected && ble?.deviceId ? {
    ...(assignedBleDevice || {}),
    device_id: ble.deviceId,
    astronaut_id: bleAstronautId,
    online: true,
    transport: 'BLE',
    battery_pct: ble.latest?.battery_valid === false ? null : ble.latest?.battery_pct ?? assignedBleDevice?.battery_pct ?? null,
    battery_mv: ble.latest?.battery_mv ?? assignedBleDevice?.battery_mv ?? null,
    battery_charging: ble.latest?.battery_charging ?? assignedBleDevice?.battery_charging ?? null,
    battery_valid: ble.latest?.battery_valid ?? assignedBleDevice?.battery_valid ?? null,
    rssi: ble.latest?.rssi ?? assignedBleDevice?.rssi ?? null,
    last_seen_at: ble.latest?.ts_utc || new Date().toISOString(),
  } : null;
  const reporting = devices.filter(freshDevice);
  if (bleDevice && !reporting.some(device => device.device_id === bleDevice.device_id)) reporting.push(bleDevice);
  const astronauts = (raw.astronauts || []).flatMap(item => {
      const astronautId = item.astronaut?.astronaut_id;
      const device = (bleDevice?.astronaut_id === astronautId ? bleDevice : null) ||
        reporting.find(candidate => candidate.astronaut_id === astronautId);
      if (!device) return [];
      const localVitals = hasFreshBle && bleAstronautId === astronautId ? {
        ...ble.latest,
        age_s: bleAge,
      } : null;
      const databaseBleReading = localVitals && item.latest_vitals?.device_id === ble.deviceId &&
        freshReading(item.latest_vitals) && Number(item.latest_vitals.age_s) <= 10
        ? item.latest_vitals : null;
      const displayVitals = databaseBleReading || localVitals;
      const hasFreshVitals = Boolean(displayVitals) || freshReading(item.latest_vitals);
      return {
        ...item,
        device: bleDevice?.device_id === device.device_id ? bleDevice : device,
        device_online: true,
        last_seen_at: displayVitals?.ts_utc || device.last_seen_at || item.last_seen_at,
        battery_pct: displayVitals?.battery_valid === false || device.battery_valid === false
          ? null : displayVitals?.battery_pct ?? device.battery_pct ?? item.battery_pct,
        latest_vitals: displayVitals || (hasFreshVitals ? item.latest_vitals : null),
        overall_level: displayVitals
          ? displayVitals.overall
          : hasFreshVitals ? item.overall_level
          : (item.active_sos_count ? 'RED' : (item.open_alerts_count ? 'AMBER' : 'UNRELIABLE')),
      };
    });
  return {
    ...raw,
    astronauts,
    active_astronauts_count: astronauts.length,
    online_devices_count: reporting.length,
    open_alerts_count: alerts.filter(item => item.status === 'open').length,
    active_sos_count: sos.filter(item => item.status !== 'resolved').length,
  };
}
const id = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;

class PageErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { failed: false }; }
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidUpdate(previous) {
    if (previous.resetKey !== this.props.resetKey && this.state.failed) this.setState({ failed: false });
  }
  render() {
    if (this.state.failed) return <div className="empty wide" role="alert"><b>This page hit a display error.</b><small>Refresh this page section to try again.</small><button className="secondary" onClick={() => this.setState({ failed: false })}>Retry</button></div>;
    return this.props.children;
  }
}

function App() {
  const [auth, setAuth] = useState(() => JSON.parse(sessionStorage.getItem('hw2-auth') || 'null'));
  const [page, setPage] = useState('overview');
  const [overview, setOverview] = useState(null);
  const [sourceOverview, setSourceOverview] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [sos, setSos] = useState([]);
  const [devices, setDevices] = useState([]);
  const [health, setHealth] = useState(null);
  const [selected, setSelected] = useState('');
  const [detail, setDetail] = useState(null);
  const [range, setRange] = useState('24h');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(false);
  const [bleConnected, setBleConnected] = useState(false);
  const [bleConnecting, setBleConnecting] = useState(false);
  const [bleDeviceId, setBleDeviceId] = useState('');
  const [bleLatest, setBleLatest] = useState(null);
  const [bleMessage, setBleMessage] = useState('');
  const [bleStorage, setBleStorage] = useState({ status: 'idle', saved: 0, pending: 0, lastSavedAt: null, error: '' });
  const [refreshKey, setRefreshKey] = useState(0);
  const refreshInFlight = useRef(null);
  const livePollInFlight = useRef(false);
  const bleDeviceRef = useRef(null);
  const bleCharacteristicRef = useRef(null);
  const bleControlCharacteristicRef = useRef(null);
  const bleAutoReconnectRef = useRef(false);
  const bleReconnectTimerRef = useRef(null);
  const bleDisconnectHandlersRef = useRef(new WeakMap());
  const bleConnectingRef = useRef(false);
  const bleBufferRef = useRef('');
  const bleDecoderRef = useRef(new TextDecoder());
  const bleBridgeRef = useRef(null);
  const bleBridgeQueueRef = useRef([]);
  const bleBridgeBusyRef = useRef(false);
  const bleBridgePausedRef = useRef(false);
  const [authVersion, setAuthVersion] = useState(0);

  const handleBleDisconnect = useCallback(() => {
    bleDeviceRef.current = null;
    bleCharacteristicRef.current = null;
    bleControlCharacteristicRef.current = null;
    bleConnectingRef.current = false;
    bleBufferRef.current = '';
    bleDecoderRef.current = new TextDecoder();
    setBleConnected(false);
    setBleConnecting(false);
    setBleDeviceId('');
    setBleLatest(null);
  }, []);

  const handleBleNotification = useCallback(event => {
    const view = event.target?.value;
    if (!view) return;
    const bytes = new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
    bleBufferRef.current += bleDecoderRef.current.decode(bytes, { stream: true });
    if (bleBufferRef.current.length > 8192) bleBufferRef.current = bleBufferRef.current.slice(-4096);
    let newline;
    while ((newline = bleBufferRef.current.indexOf('\n')) >= 0) {
      const line = bleBufferRef.current.slice(0, newline).trim();
      bleBufferRef.current = bleBufferRef.current.slice(newline + 1);
      if (!line) continue;
      try {
        const receivedAt = Date.now();
        const envelope = JSON.parse(line);
        if (envelope?.type === 'crew.message.ack') {
          bleBridgeRef.current?.(envelope);
          continue;
        }
        const reading = normalizeBleVitals(envelope, receivedAt);
        if (!reading) continue;
        setBleDeviceId(reading.device_id);
        setBleLatest(reading);
        setBleMessage('');
        bleBridgeRef.current?.(envelope);
      } catch { /* Ignore partial or unrelated Bluetooth frames. */ }
    }
  }, []);

  async function connectBluetooth(preferredDevice = null) {
    if (!navigator.bluetooth) {
      setBleMessage('Bluetooth is available in Chrome or Edge on localhost or HTTPS.');
      return;
    }
    if (bleConnectingRef.current) return;
    bleConnectingRef.current = true;
    setBleConnecting(true);
    setBleMessage('');
    let device = isBluetoothDevice(preferredDevice) ? preferredDevice : null;
    try {
      if (!device) {
        device = await navigator.bluetooth.requestDevice({
          filters: [{ name: LIVE_DEVICE_ID, services: [BLE_SERVICE_UUID] }],
          optionalServices: [BLE_SERVICE_UUID],
        });
      }
      if (!isBluetoothDevice(device)) {
        throw new Error('The browser returned an invalid Bluetooth device. Pair the watch again in Chrome or Edge.');
      }
      bleAutoReconnectRef.current = true;
      if (bleReconnectTimerRef.current) clearTimeout(bleReconnectTimerRef.current);
      if (bleDeviceRef.current && bleDeviceRef.current !== device) bleDeviceRef.current.gatt?.disconnect();
      bleDeviceRef.current = device;
      if (!bleDisconnectHandlersRef.current.has(device)) {
        const onDisconnected = () => {
          if (bleDeviceRef.current !== device) return;
          handleBleDisconnect();
          if (bleAutoReconnectRef.current) {
            bleReconnectTimerRef.current = setTimeout(() => connectBluetooth(device), 2000);
          }
        };
        bleDisconnectHandlersRef.current.set(device, onDisconnected);
        device.addEventListener('gattserverdisconnected', onDisconnected);
      }
      const match = device.name?.match(/^HW2-[0-9A-F]{12}$/i);
      if (match) setBleDeviceId(match[0].toUpperCase());
      const server = await device.gatt.connect();
      const service = await server.getPrimaryService(BLE_SERVICE_UUID);
      const characteristic = await service.getCharacteristic(BLE_TX_CHARACTERISTIC_UUID);
      characteristic.addEventListener('characteristicvaluechanged', handleBleNotification);
      bleCharacteristicRef.current = characteristic;
      await characteristic.startNotifications();
      const control = await service.getCharacteristic(BLE_RX_CHARACTERISTIC_UUID);
      bleControlCharacteristicRef.current = control;
      await control.writeValue(new TextEncoder().encode('down/start {}\n'));
      setBleConnected(true);
      setBleMessage('Bluetooth backup connected. ESP32 monitoring started.');
      bleConnectingRef.current = false;
      setBleConnecting(false);
    } catch (error) {
      if (bleDeviceRef.current?.gatt?.connected) bleDeviceRef.current.gatt.disconnect();
      else handleBleDisconnect();
      bleConnectingRef.current = false;
      setBleConnecting(false);
      setBleConnected(false);
      if (error?.name !== 'NotFoundError') {
        setBleMessage(error?.message || 'Could not connect to the ESP32.');
        if (device && bleAutoReconnectRef.current) {
          bleReconnectTimerRef.current = setTimeout(() => connectBluetooth(device), 5000);
        }
      }
    }
  }

  const disconnectBluetooth = useCallback(() => {
    bleAutoReconnectRef.current = false;
    if (bleReconnectTimerRef.current) clearTimeout(bleReconnectTimerRef.current);
    bleReconnectTimerRef.current = null;
    const device = bleDeviceRef.current;
    if (device?.gatt?.connected) device.gatt.disconnect();
    else handleBleDisconnect();
  }, [handleBleDisconnect]);

  useEffect(() => {
    if (!auth || typeof navigator === 'undefined' || !navigator.bluetooth?.getDevices) return undefined;
    let cancelled = false;
    navigator.bluetooth.getDevices().then(knownDevices => {
      if (cancelled) return;
      const device = knownDevices.find(item =>
        isBluetoothDevice(item) && item.name?.toUpperCase() === LIVE_DEVICE_ID
      );
      if (device) connectBluetooth(device);
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [auth]);

  useEffect(() => () => {
    bleAutoReconnectRef.current = false;
    if (bleReconnectTimerRef.current) clearTimeout(bleReconnectTimerRef.current);
    if (bleDeviceRef.current?.gatt?.connected) bleDeviceRef.current.gatt.disconnect();
  }, []);

  useEffect(() => {
    if (!auth && bleDeviceRef.current) disconnectBluetooth();
  }, [auth, disconnectBluetooth]);

  useEffect(() => {
    bleBridgeQueueRef.current = [];
    bleBridgePausedRef.current = false;
    setBleStorage({ status: 'idle', saved: 0, pending: 0, lastSavedAt: null, error: '' });
  }, [auth?.id]);

  const clearSession = useCallback(() => {
    ['hw2-auth', 'hw2-access', 'hw2-refresh'].forEach(key => sessionStorage.removeItem(key));
    disconnectBluetooth();
    setAuth(null);
    setOverview(null);
    setSourceOverview(null);
    setAlerts([]);
    setSos([]);
    setDevices([]);
    setDetail(null);
    setSelected('');
    setHealth(null);
    setLive(false);
    bleBridgeQueueRef.current = [];
    bleBridgePausedRef.current = false;
    setBleStorage({ status: 'idle', saved: 0, pending: 0, lastSavedAt: null, error: '' });
  }, [disconnectBluetooth]);

  const refreshAccessToken = useCallback(async () => {
    if (!sessionStorage.getItem('hw2-refresh')) return { ok: false, definitive: true };
    if (!refreshInFlight.current) {
      const refreshToken = sessionStorage.getItem('hw2-refresh');
      refreshInFlight.current = (async () => {
        const rr = await fetch(`${API}/auth/refresh`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: refreshToken }) });
        if (!rr.ok) return { ok: false, definitive: true };
        const tokens = await rr.json();
        sessionStorage.setItem('hw2-access', tokens.access_token);
        sessionStorage.setItem('hw2-refresh', tokens.refresh_token);
        setAuthVersion(version => version + 1);
        return { ok: true };
      })().catch(error => ({ ok: false, error })).finally(() => { refreshInFlight.current = null; });
    }
    return refreshInFlight.current;
  }, []);

  const request = useCallback(async (path, options = {}, retry = true) => {
    let token = sessionStorage.getItem('hw2-access');
    if (token && retry && sessionStorage.getItem('hw2-refresh')) {
      try {
        const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
        if (payload?.exp && payload.exp * 1000 - Date.now() < 45000) {
          const pre = await refreshAccessToken();
          if (pre.ok) token = sessionStorage.getItem('hw2-access');
        }
      } catch { /* fallback to 401 refresh */ }
    }
    const headers = new Headers(options.headers || {});
    if (token) headers.set('Authorization', `Bearer ${token}`);
    if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
    const res = await fetch(`${API}${path}`, { ...options, headers });
    if (res.status === 401 && retry) {
      if (sessionStorage.getItem('hw2-refresh')) {
        const refreshed = await refreshAccessToken();
        if (refreshed.ok) return request(path, options, false);
        if (refreshed.definitive) {
          sessionStorage.removeItem('hw2-auth'); sessionStorage.removeItem('hw2-access'); sessionStorage.removeItem('hw2-refresh'); setAuth(null);
        }
      } else {
        sessionStorage.removeItem('hw2-auth'); sessionStorage.removeItem('hw2-access'); sessionStorage.removeItem('hw2-refresh'); setAuth(null);
      }
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `${res.status} ${res.statusText}`);
    }
    if (res.status === 204) return null;
    return res;
  }, [refreshAccessToken]);
  const json = useCallback(async (path, options) => (await request(path, options)).json(), [request]);
  const bridgeBleTelemetry = useCallback(async envelope => {
    if (!auth || bleBridgePausedRef.current) return;
    const deviceId = String(envelope?.device_id || '').toUpperCase();
    if (!deviceId) return;
    const isSensorSample = envelope.type === 'vitals.live';
    bleBridgeQueueRef.current.push({
      envelope: { ...envelope, device_id: deviceId, source: 'device' },
      device_id: deviceId,
      isSensorSample,
    });
    if (isSensorSample) setBleStorage(current => ({ ...current, status: 'saving', pending: bleBridgeQueueRef.current.filter(item => item.isSensorSample).length, error: '' }));
    if (bleBridgeBusyRef.current) return;

    bleBridgeBusyRef.current = true;
    try {
      while (bleBridgeQueueRef.current.length) {
        const next = bleBridgeQueueRef.current[0];
        const result = await json(`/devices/${encodeURIComponent(next.device_id)}/ble-telemetry`, {
          method: 'POST', body: JSON.stringify(next.envelope),
        });
        bleBridgeQueueRef.current.shift();
        if (next.envelope.type === 'crew.message.ack' && result?.msg_ids?.length) {
          const control = bleControlCharacteristicRef.current;
          if (control && bleDeviceRef.current?.gatt?.connected) {
            await writeBleControlFrame(control, 'down/ack', result);
          }
        }
        if (next.isSensorSample) setBleStorage(current => ({
          ...current,
          status: bleBridgeQueueRef.current.some(item => item.isSensorSample) ? 'saving' : 'saved',
          saved: current.saved + 1,
          pending: bleBridgeQueueRef.current.filter(item => item.isSensorSample).length,
          lastSavedAt: Date.now(),
          error: '',
        }));
      }
    } catch (error) {
      const message = error?.message || 'Could not save Bluetooth readings.';
      const permanent = /assign this wearable|cannot bridge|only bridge|device not found|does not match/i.test(message);
      if (permanent) {
        bleBridgePausedRef.current = true;
        bleBridgeQueueRef.current = [];
      }
      setBleStorage(current => ({
        ...current,
        status: permanent ? 'blocked' : 'offline',
        pending: bleBridgeQueueRef.current.filter(item => item.isSensorSample).length,
        error: message,
      }));
    } finally {
      bleBridgeBusyRef.current = false;
    }
  }, [auth, json]);

  const sendBleMessageToWatch = useCallback(async (astronautId, message) => {
    const control = bleControlCharacteristicRef.current;
    if (!bleConnected || !control || !bleDeviceRef.current?.gatt?.connected) return false;
    const deviceId = String(message?.device_id || bleDeviceId).toUpperCase();
    if (deviceId !== bleDeviceId) return false;
    const assignedAstro = bleLatest?.astronaut_id || devices.find(device => device.device_id === deviceId)?.astronaut_id;
    if (!assignedAstro || assignedAstro !== astronautId) return false;
    const payload = {
      message_id: message.message_id,
      from: message.from || 'Mission Control',
      text: message.text,
      at: message.at || new Date().toISOString(),
      priority: message.priority || 'normal',
    };
    await writeBleControlFrame(control, 'down/message', { payload });
    return true;
  }, [bleConnected, bleDeviceId, bleLatest, devices]);
  useEffect(() => { bleBridgeRef.current = bridgeBleTelemetry; }, [bridgeBleTelemetry]);
  const retryBleStorage = useCallback(() => {
    bleBridgePausedRef.current = false;
    setBleStorage(current => ({ ...current, status: 'saving', error: '' }));
  }, []);
  const refresh = useCallback(async () => {
    if (!auth) return;
    setBusy(true);
    try {
      const [o, a, s, d] = await Promise.all([
        json('/dashboard/overview'), json('/alerts?limit=100'), json('/sos'), json('/devices')
      ]);
      const targetIds = new Set([LIVE_DEVICE_ID, bleDeviceId].filter(Boolean));
      const boardDevices = d.filter(device => targetIds.has(device.device_id));
      const boardAlerts = a.filter(item => targetIds.has(item.device_id) && item.source !== 'simulator');
      const boardSos = s.filter(item => targetIds.has(item.device_id) && item.source !== 'simulator');
      setSourceOverview(o); setAlerts(boardAlerts); setSos(boardSos); setDevices(boardDevices); setNotice('');
      // Health checks also probe AI/vector services and may be slow. Keep them
      // out of the critical path so crew telemetry appears as soon as it arrives.
      json('/health').then(setHealth).catch(() => setHealth(null));
    } catch (e) {
      setOverview(null); setSourceOverview(null); setAlerts([]); setSos([]); setDevices([]); setDetail(null); setHealth(null);
      setNotice(e.message);
    }
    finally { setBusy(false); }
  }, [auth, json, bleDeviceId]);

  const refreshLive = useCallback(async () => {
    if (!auth || document.visibilityState === 'hidden' || livePollInFlight.current) return;
    livePollInFlight.current = true;
    try {
      const raw = await json('/dashboard/overview');
      setSourceOverview(raw);
    } catch { /* full refresh reports service errors */ }
    finally { livePollInFlight.current = false; }
  }, [auth, json]);

  useEffect(() => {
    if (!sourceOverview) return;
    const next = liveOverview(sourceOverview, devices, alerts, sos, {
      deviceId: bleDeviceId || bleLatest?.device_id,
      connected: bleConnected,
      latest: bleLatest,
    });
    setOverview(next);
    const availableIds = new Set((sourceOverview.astronauts || [])
      .map(item => item.astronaut?.astronaut_id)
      .filter(Boolean));
    setSelected(current => availableIds.has(current)
      ? current
      : next.astronauts[0]?.astronaut?.astronaut_id || sourceOverview.astronauts?.[0]?.astronaut?.astronaut_id || '');
  }, [sourceOverview, devices, alerts, sos, bleDeviceId, bleConnected, bleLatest]);

  useEffect(() => { if (auth) refresh(); }, [auth, refresh, refreshKey]);
  useEffect(() => {
    if (!auth) return;
    const timer = setInterval(refresh, 30000);
    return () => clearInterval(timer);
  }, [auth, refresh]);
  useEffect(() => {
    if (!auth) return;
    const timer = setInterval(refreshLive, 1000);
    return () => clearInterval(timer);
  }, [auth, refreshLive]);

  useEffect(() => {
    if (!auth) return;
    const access = sessionStorage.getItem('hw2-access');
    const socketUrl = new URL(`${API}/ws`, location.origin);
    socketUrl.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    socketUrl.searchParams.set('token', access || '');
    const socket = new WebSocket(socketUrl);
    socket.onopen = () => setLive(true);
    socket.onmessage = event => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'vitals.live') refreshLive();
        else if (msg.type === 'alert' || msg.type === 'sos' || msg.type === 'device.status' || msg.type === 'baseline' || msg.type === 'message') setRefreshKey(key => key + 1);
      } catch { /* ignore malformed broadcast */ }
    };
    socket.onclose = () => setLive(false);
    return () => socket.close();
  }, [auth]);

  useEffect(() => {
    if (!auth || !selected) { setDetail(null); return; }
    let alive = true;
    const hours = range === '7d' ? 168 : range === '6h' ? 6 : 24;
    const from = new Date(Date.now() - hours * 3600000).toISOString();
    Promise.all([
      json(`/astronauts/${encodeURIComponent(selected)}`),
      json(`/astronauts/${encodeURIComponent(selected)}/vitals?from=${encodeURIComponent(from)}&bucket=auto&include_simulated=false`),
      json(`/astronauts/${encodeURIComponent(selected)}/vitals?from=${encodeURIComponent(from)}&bucket=raw&limit=100`),
      json(`/astronauts/${encodeURIComponent(selected)}/baseline`),
      json(`/astronauts/${encodeURIComponent(selected)}/baseline/versions`),
      json(`/astronauts/${encodeURIComponent(selected)}/sessions?limit=20`),
      json(`/reminders?astronaut_id=${encodeURIComponent(selected)}`),
      json(`/astronauts/${encodeURIComponent(selected)}/messages?limit=30`),
      json(`/exercises?astronaut_id=${encodeURIComponent(selected)}`)
    ]).then(parts => alive && setDetail({ profile: parts[0], vitals: parts[1], recent: parts[2], baseline: parts[3], versions: parts[4], sessions: parts[5], reminders: parts[6], messages: parts[7], exercises: parts[8] })).catch(e => alive && setNotice(e.message));
    return () => { alive = false; };
  }, [auth, selected, range, json, refreshKey]);

  const act = useCallback(async (fn, success) => {
    setNotice('');
    try { const result = await fn(); setNotice(success || 'Saved'); setRefreshKey(k => k + 1); return result; }
    catch (e) { setNotice(e.message); return null; }
  }, []);

  async function login(username, password) {
    setNotice('');
    const response = await fetch(`${API}/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || 'Sign in failed');
    sessionStorage.setItem('hw2-access', data.access_token); sessionStorage.setItem('hw2-refresh', data.refresh_token); sessionStorage.setItem('hw2-auth', JSON.stringify(data.user)); setAuth(data.user);
  }
  async function logout() {
    const refreshToken = sessionStorage.getItem('hw2-refresh');
    try { if (refreshToken) await request('/auth/logout', { method: 'POST', body: JSON.stringify({ refresh_token: refreshToken }) }); } catch { /* local sign-out still applies */ }
    disconnectBluetooth();
    ['hw2-auth', 'hw2-access', 'hw2-refresh'].forEach(k => sessionStorage.removeItem(k)); setAuth(null); setOverview(null);
  }

  if (!auth) return <Login onLogin={login} />;
  const current = overview?.astronauts?.find(x => x.astronaut?.astronaut_id === selected);
  const crewProfiles = sourceOverview?.astronauts || overview?.astronauts || [];
  const bluetoothSupported = typeof navigator !== 'undefined' && 'bluetooth' in navigator;
  const activeSos = sos.filter(x => x.status !== 'resolved');
  const nav = [ ['overview','Fleet overview'], ['alerts','Alerts & SOS'], ['baseline','Baseline review'], ['operations','Crew operations'], ['devices','Devices & access'] ];

  return <div className="shell">
    <aside className="rail">
      <div className="brand"><span className="brand-mark">H2</span><span>MISSION<br/><b>CONTROL</b></span></div>
      <div className="rail-label">WORKSPACE</div>
      <nav>{nav.map(([key,label]) => <button key={key} className={page===key?'nav-item active':'nav-item'} onClick={()=>setPage(key)}><i className={`nav-icon ${key}`}></i>{label}{key==='alerts'&&activeSos.length>0&&<em>{activeSos.length}</em>}</button>)}</nav>
      <div className="rail-bottom"><span className={`pulse ${live?'online':''}`}></span><span>{live?'Live stream connected':'Polling every 30 sec'}</span><div className="profile"><div className="avatar">{auth.full_name?.slice(0,1)||'U'}</div><div><b>{auth.full_name}</b><small>{auth.role?.replace('_',' ')}</small></div><button title="Sign out" onClick={logout}>↗</button></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div><div className="eyebrow">FLIGHT HEALTH SYSTEM <span>/</span> {nav.find(x=>x[0]===page)?.[1]?.toUpperCase()}</div><h1>{page==='overview'?'Crew Health Center':nav.find(x=>x[0]===page)?.[1]}</h1></div><div className="top-actions"><div className="clock"><span className={`pulse ${live?'online':''}`}></span>{live?'LIVE':'SYNC'} <small>{overview?.generated_at?fmt(overview.generated_at,{dateStyle:'none'}):'Connecting'}</small></div><button className={`secondary ble-connect ${bleConnected?'connected':''}`} onClick={bleConnected?disconnectBluetooth:connectBluetooth} disabled={bleConnecting||(!bluetoothSupported&&!bleConnected)} title={bluetoothSupported?'Pair once to keep Bluetooth connected as the Wi-Fi backup.':'Bluetooth requires Chrome or Edge on localhost or HTTPS'}>{bleConnecting?'Connecting…':bleConnected?`ESP32 · BLE backup active`:bluetoothSupported?'Enable BLE backup':'Bluetooth unavailable'}</button><button className="icon-button" onClick={refresh} disabled={busy} title="Refresh">⟳</button><div className="badge subtle">{auth.role?.replace('_',' ')}</div></div></header>
      {notice&&<div className="notice" role="status"><span>{notice}</span><button onClick={()=>setNotice('')}>×</button></div>}
      {bleMessage&&<div className="notice ble-note" role="status"><span>{bleMessage}</span><button onClick={()=>setBleMessage('')}>×</button></div>}
      {page==='overview'&&<Overview overview={overview} current={current} selected={selected} setSelected={setSelected} detail={detail} range={range} setRange={setRange} onNavigate={setPage} bleConnected={bleConnected} bleLatest={bleLatest} bleStorage={bleStorage} onRetryBleStorage={retryBleStorage} />}
      {page==='alerts'&&<PageErrorBoundary resetKey={page}><Alerts alerts={alerts} sos={sos} astronauts={crewProfiles} role={auth.role} act={act} request={request} /></PageErrorBoundary>}
      {page==='baseline'&&<PageErrorBoundary resetKey={page}>{selected?<Baseline astronauts={crewProfiles} selected={selected} setSelected={setSelected} detail={detail} role={auth.role} act={act} request={request} />:<div className="empty wide"><b>No crew profile available</b><small>Baseline details will appear when a crew profile is assigned.</small></div>}</PageErrorBoundary>}
      {page==='operations'&&<PageErrorBoundary resetKey={page}>{selected?<Operations astronauts={crewProfiles} selected={selected} setSelected={setSelected} detail={detail} role={auth.role} act={act} request={request} sendBleMessage={sendBleMessageToWatch} />:<div className="empty wide"><b>No crew profile available</b><small>Crew operations will appear when a crew profile is assigned.</small></div>}</PageErrorBoundary>}
      {page==='devices'&&<PageErrorBoundary resetKey={page}><Devices devices={devices} astronauts={crewProfiles} role={auth.role} health={health} act={act} request={request} /></PageErrorBoundary>}
      <footer>HW-2 · LOCAL-FIRST CREW HEALTH <span>RESEARCH PROTOTYPE — NOT A CERTIFIED MEDICAL DEVICE</span></footer>
    </main>
  </div>;
}

function Login({ onLogin }) {
  const [username,setUsername]=useState(''); const [password,setPassword]=useState(''); const [error,setError]=useState(''); const [busy,setBusy]=useState(false);
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{await onLogin(username,password)}catch(x){setError(x.message)}finally{setBusy(false)}}
  return <div className="login-screen"><div className="login-side"><div className="brand"><span className="brand-mark">H2</span><span>MISSION<br/><b>CONTROL</b></span></div><div className="login-copy"><span className="eyebrow">HABITAT HEALTH SYSTEM · HW-2</span><h1>Every signal.<br/>In context.</h1><p>Local-first crew health monitoring for long duration missions.</p><div className="orbit"><div className="orbit-core">H2</div><i></i><span>CREW</span></div></div><small className="login-foot">FLIGHT SYSTEMS · SECURE CONSOLE</small></div><form className="login-card" onSubmit={submit}><span className="eyebrow">OPERATOR ACCESS</span><h2>Welcome back</h2><p>Sign in with your HW-2 account to continue.</p>{error&&<div className="error-box">{error}</div>}<label>Username<input autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)} required autoFocus/></label><label>Password<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} required/></label><button className="primary full" disabled={busy}>{busy?'Signing in…':'Sign in'} <span>→</span></button><div className="login-secure">◉ <span>Session protected · access refreshes automatically</span></div><a className="app-download" href="/HW2-Crew-Companion-debug.apk" download>Download native Android app <span>↓</span></a></form></div>
}

function Metric({ label, value, unit, quality, state, detail, z, showQuality = true }) { const unreliable=showQuality&&quality!=='GOOD'; const zText=z!=null&&Number.isFinite(Number(z))?`z-score ${Number(z).toFixed(2)}`:null; return <div className={`metric ${unreliable?'unreliable':''}`}><span>{label}</span><b>{value ?? '—'}<small>{value!=null?unit:''}</small></b>{showQuality&&<div className="metric-foot"><i className={`quality ${quality==='GOOD'?'good':'warn'}`}></i>{quality||'NO DATA'} {state&&state!=='NORMAL'&&<em>{state}</em>}</div>}{zText&&<small className="metric-z">{zText}</small>}{detail&&<small className="metric-detail">{detail}</small>}</div>; }
function motionQuality(m,age){return m?.activity&&m.activity!=='UNKNOWN'&&age!=null&&age<90?'GOOD':'STALE'}
function tiltDirection(m){if(m?.pitch==null||m?.roll==null)return m?.activity&&m.activity!=='UNKNOWN'?'LEVEL':'NO IMU DATA';const p=Number(m.pitch),r=Number(m.roll),parts=[];if(r<=-5)parts.push('FORWARD');else if(r>=5)parts.push('BACKWARD');if(p>=5)parts.push('RIGHT');else if(p<=-5)parts.push('LEFT');return parts.join(' + ')||'LEVEL'}function Overview({ overview, current, selected, setSelected, detail, range, setRange, onNavigate, bleConnected, bleLatest, bleStorage, onRetryBleStorage }) {
  const ast = current?.astronaut || {}; const v=current?.latest_vitals;
  const directBleForCurrent = Boolean(bleConnected && bleLatest?.device_id === current?.device?.device_id);
  const storageLabel = bleStorage?.status === 'saved' ? `Saved ${bleStorage.saved} sample${bleStorage.saved===1?'':'s'} to base station`
    : bleStorage?.status === 'saving' ? `Saving to base station${bleStorage.pending ? ` · ${bleStorage.pending} queued` : ''}`
    : bleStorage?.status === 'offline' ? 'Waiting to save · backend unavailable'
    : bleStorage?.status === 'blocked' ? 'Not saved · assign this device or check account access'
    : 'Waiting for first reading';
  const showUnassignedBle = bleConnected && bleLatest && Date.now() - bleLatest.received_at <= 90000 && !overview?.astronauts?.some(item => item.device?.device_id === bleLatest.device_id);
  const healthLevel = String(current?.overall_level || 'UNRELIABLE').toLowerCase();
  const alertCount = current?.open_alerts_count || 0;
  const healthHeadline = alertCount ? (healthLevel === 'red' ? 'Mission alert needs review' : 'Open alert to review')
    : healthLevel === 'green' ? 'Signals nominal' : healthLevel === 'amber' ? 'Check in with crew' : 'Awaiting reliable data';
  const healthDescription = alertCount ? `${alertCount} open alert${alertCount === 1 ? '' : 's'} reported for this crew member.`
    : healthLevel === 'green' ? 'No open alerts for this crew member.'
    : healthLevel === 'amber' || healthLevel === 'red' ? `Latest telemetry is marked ${current?.overall_level}. Review the crew status and follow mission procedures.`
    : 'Recent sensor readings are incomplete or stale. Check the watch fit and connection.';
  const signalChecks = [
    ['HEART RATE', v?.hr?.q || 'NO DATA'],
    ['SpO₂', v?.spo2?.q || 'NO DATA'],
    ['SKIN TEMP', v?.temp?.q || 'NO DATA'],
    ['MOTION', motionQuality(v?.motion, v?.age_s)],
  ];
  return <>
    <section className={`mission-hero ${healthLevel}`}>
      <div className="mission-hero-copy">
        <span className="eyebrow">CREW HEALTH · LIVE TELEMETRY</span>
        <div className="mission-identity">
          <div className="mission-mark" aria-hidden="true"><span>{ast.call_sign?.slice(0, 2) || ast.full_name?.slice(0, 1) || 'H2'}</span><i></i></div>
          <div className="mission-name"><small>ASTRONAUT · {ast.call_sign || ast.astronaut_id || 'CREW LINK'}</small><h2>{ast.full_name || 'Waiting for crew signal'}</h2><p>{ast.mission || 'Mission assignment pending'} · HW-2 health monitoring</p></div>
          <span className={`station-pill ${current?.device_online ? 'online' : ''}`}><i></i>{current?.device_online ? 'ON STATION' : 'AWAITING SIGNAL'}</span>
        </div>
        <div className="mission-meta">
          <span><small>LAST TRANSMISSION</small><b>{fmt(current?.last_seen_at || v?.ts_utc)}</b></span>
          <span><small>WATCH DEVICE</small><b>{current?.device?.device_id || (bleConnected ? bleDeviceId : 'Not connected')}</b></span>
          <span><small>MONITORING</small><b>{current?.device_online ? 'LIVE LINK' : 'STANDBY'}</b></span>
        </div>
      </div>
      <div className="orbit-art" aria-hidden="true">
        <svg viewBox="0 0 220 170" role="presentation">
          <defs><radialGradient id="missionPlanet" cx="35%" cy="30%"><stop offset="0" stopColor="#8af6e0"/><stop offset=".42" stopColor="#36a8d4"/><stop offset="1" stopColor="#123b71"/></radialGradient></defs>
          <circle cx="126" cy="84" r="48" fill="none" stroke="#5fd8e8" strokeOpacity=".3"/>
          <ellipse cx="126" cy="84" rx="91" ry="29" fill="none" stroke="#7b90ff" strokeOpacity=".65" transform="rotate(-20 126 84)"/>
          <ellipse cx="126" cy="84" rx="73" ry="24" fill="none" stroke="#61e5d2" strokeOpacity=".32" transform="rotate(24 126 84)"/>
          <circle cx="126" cy="84" r="33" fill="url(#missionPlanet)"/>
          <circle cx="126" cy="84" r="26" fill="none" stroke="#c3fff4" strokeOpacity=".22"/>
          <circle cx="47" cy="42" r="2.2" fill="#c7eaff"/><circle cx="186" cy="39" r="1.5" fill="#a3f8e4"/><circle cx="174" cy="133" r="2" fill="#b5c8ff"/>
          <path d="M12 145h48m-36 7h25" stroke="#78d9e9" strokeOpacity=".35"/>
        </svg>
        <div><small>ORBITAL TELEMETRY LINK</small><b>{current?.device_online ? 'CONNECTED' : 'SEARCHING FOR WATCH'}</b></div>
      </div>
    </section>
    <div className="summary-grid">
      <Summary label="CREW ON MISSION" value={overview?.active_astronauts_count??'—'} sub="Assigned crew profiles" icon="◎" />
      <Summary label="WEARABLES ONLINE" value={overview?.online_devices_count??'—'} sub="Devices reporting to base" icon="⌁" />
      <Summary label="OPEN ALERTS" value={overview?.open_alerts_count??'—'} sub="Across all crew members" icon="△" tone={(overview?.open_alerts_count||0)?'amber':''} onClick={()=>onNavigate('alerts')} />
      <Summary label="ACTIVE SOS" value={overview?.active_sos_count??'—'} sub="Awaiting Mission Control" icon="!" tone={(overview?.active_sos_count||0)?'red':''} onClick={()=>onNavigate('alerts')} />
    </div>
    <section className="panel live-dashboard-panel">
      <div className="panel-head"><div><span className="eyebrow">CONTINUOUS TELEMETRY</span><h2>Live sensor graphs</h2></div><span className="muted">{current?.device?.device_id || bleLatest?.device_id || 'Waiting for wearable'}</span></div>
      <VitalsAnalysisPanel analysis={detail?.vitals?.analysis}/>
      <ContinuousVitalsCharts key={`${selected}:${range}`} history={detail?.recent?.points||[]} latest={v || (bleConnected ? bleLatest : null)} />
    </section>    {showUnassignedBle&&<section className="panel ble-vitals-panel"><div className="panel-head"><div><span className="eyebrow">DIRECT BLUETOOTH READING · UNASSIGNED PROFILE</span><h2>ESP32 live values</h2></div><span className="level unreliable">LOCAL</span></div><div className="metrics"><Metric label="HEART RATE" value={bleLatest.hr?.v} unit=" bpm" quality={bleLatest.hr?.q} state={bleLatest.hr?.state} z={bleLatest.hr?.z} detail={bleLatest.signal?.ir_dc!=null?`IR DC ${bleLatest.signal.ir_dc} · PI ${bleLatest.signal.pi_pct??'—'}%`:undefined}/><Metric label="OXYGEN SATURATION" value={bleLatest.spo2?.v} unit=" %" quality={bleLatest.spo2?.q} state={bleLatest.spo2?.state} z={bleLatest.spo2?.z}/><Metric label="SKIN TEMPERATURE" value={bleLatest.temp?.v} unit=" °C" z={bleLatest.temp?.z} showQuality={false}/><Metric label="ACTIVITY" value={bleLatest.motion?.activity||'—'} unit="" quality={motionQuality(bleLatest.motion,bleLatest.age_s)}/><Metric label="WRIST TILT" value={tiltDirection(bleLatest.motion)} unit="" quality={motionQuality(bleLatest.motion,bleLatest.age_s)} detail={`Pitch ${bleLatest.motion?.pitch??'—'}° · Roll ${bleLatest.motion?.roll??'—'}°`}/><Metric label="ROTATION RATE" value={bleLatest.motion?.gyro_dps} unit=" deg/s" quality={motionQuality(bleLatest.motion,bleLatest.age_s)} detail="Measured angular-rate magnitude"/></div><div className="reading-meta"><span>Last sample <b>{fmt(bleLatest.ts_utc)}</b></span><span>Source <b>Bluetooth · ESP32</b></span><span>Device <b>{bleLatest.device_id}</b></span><span>Storage <b>{storageLabel}</b></span></div>{bleStorage?.error&&<div className="bridge-error"><span>{bleStorage.error}</span>{bleStorage.status==='blocked'&&<button className="secondary" onClick={()=>onNavigate('devices')}>Open device assignment</button>}<button className="text-button" onClick={onRetryBleStorage}>Retry saving</button></div>}</section>}
    <div className="section-head"><div><span className="eyebrow">LIVE CREW MATRIX</span><h2>Astronaut status</h2></div><span className="muted">{overview?.astronauts?.length||0} crew profiles</span></div>
    <div className="crew-grid">{overview?.astronauts?.map(item=>{const a=item.astronaut||{},vv=item.latest_vitals;return <button key={a.astronaut_id} className={`crew-card ${selected===a.astronaut_id?'selected':''} ${String(item.overall_level).toLowerCase()}`} onClick={()=>setSelected(a.astronaut_id)}><div className="crew-title"><div className="crew-avatar">{a.call_sign?.slice(0,2)||a.full_name?.slice(0,1)||'A'}</div><div><b>{a.full_name||a.astronaut_id}</b><small>{a.call_sign||a.astronaut_id} · {a.mission||'Unassigned mission'}</small></div><span className={`status-dot ${item.device_online?'online':''}`}></span></div><div className="crew-status"><span className={`level ${String(item.overall_level).toLowerCase()}`}>{item.overall_level||'UNRELIABLE'}</span><span>{item.device_online?'DEVICE ONLINE':'DEVICE OFFLINE'}</span></div><div className="crew-values"><span><b>{printable(vv?.hr)}</b><small>BPM</small></span><span><b>{printable(vv?.spo2)}<small>%</small></b><small>SpO₂</small></span><span><b>{printable(vv?.temp)}<small>°C</small></b><small>Skin temp</small></span><span><b>{batteryLabel(item.device,item.battery_pct)}</b><small>Watch battery</small></span></div><div className="crew-bottom"><span>{item.open_alerts_count||0} alerts · {item.pending_reminders_count||0} reminders</span><span>{fmt(item.last_seen_at)}</span></div></button>})}{!overview?.astronauts?.length&&<div className="empty wide"><b>{showUnassignedBle?'No crew profile is assigned to this ESP32 yet':'Waiting for a live ESP32 reading'}</b><small>{showUnassignedBle?'Live Bluetooth readings are shown above. Assign this device to a crew profile to add it to the crew matrix.':'Sample and stale records are hidden. The dashboard will populate when the connected watch reports.'}</small></div>}</div>
    {current&&<div className="detail-layout"><section className="panel vitals-panel"><div className="panel-head"><div><span className="eyebrow">{ast.call_sign||ast.astronaut_id} · CURRENT READING</span><h2>{ast.full_name}</h2></div><div className="head-right"><span className={`level ${String(current.overall_level).toLowerCase()}`}>{current.overall_level}</span><select value={range} onChange={e=>setRange(e.target.value)}><option value="6h">Last 6 hours</option><option value="24h">Last 24 hours</option><option value="7d">Last 7 days</option></select></div></div><div className="metrics"><Metric label="HEART RATE" value={v?.hr?.v} unit=" bpm" quality={v?.hr?.q} state={v?.hr?.state} z={v?.hr?.z} detail={v?.signal?.ir_dc!=null?`IR DC ${v.signal.ir_dc} · PI ${v.signal.pi_pct??'—'}%`:undefined}/><Metric label="OXYGEN SATURATION" value={v?.spo2?.v} unit=" %" quality={v?.spo2?.q} state={v?.spo2?.state} z={v?.spo2?.z} detail={v?.signal?.red_dc!=null?`RED DC ${v.signal.red_dc}`:undefined}/><Metric label="SKIN TEMPERATURE" value={v?.temp?.v} unit=" °C" z={v?.temp?.z} showQuality={false}/><Metric label="ACTIVITY" value={v?.motion?.activity||'—'} unit="" quality={motionQuality(v?.motion,v?.age_s)}/><Metric label="WRIST TILT" value={tiltDirection(v?.motion)} unit="" quality={motionQuality(v?.motion,v?.age_s)} detail={`Pitch ${v?.motion?.pitch??'—'}° · Roll ${v?.motion?.roll??'—'}°`}/><Metric label="ROTATION RATE" value={v?.motion?.gyro_dps} unit=" deg/s" quality={motionQuality(v?.motion,v?.age_s)} detail="Measured angular-rate magnitude"/></div><div className="reading-meta"><span>Last sample <b>{fmt(v?.ts_utc)}</b></span><span>Source <b>{v?.simulated?'SIMULATED':v?.source||'—'}</b></span><span>Device <b>{current.device?.device_id||'Not assigned'}</b></span><span>Database <b>{directBleForCurrent?storageLabel:(v?.source==='device'?'Saved to base station':'No live sample saved')}</b></span></div>{bleStorage?.error&&bleLatest?.device_id===current.device?.device_id&&<div className="bridge-error"><span>{bleStorage.error}</span>{bleStorage.status==='blocked'&&<button className="secondary" onClick={()=>onNavigate('devices')}>Open device assignment</button>}<button className="text-button" onClick={onRetryBleStorage}>Retry saving</button></div>}</section><section className="panel quick-panel"><div className="panel-head"><div><span className="eyebrow">CREW PROFILE</span><h2>At a glance</h2></div><span className="avatar">{ast.full_name?.slice(0,1)||'A'}</span></div><div className="profile-line"><span>Mission</span><b>{ast.mission||'Not assigned'}</b></div><div className="profile-line"><span>Call sign</span><b>{ast.call_sign||'—'}</b></div><div className="profile-line"><span>Device</span><b>{current.device?.online?'Online':'Offline'}</b></div><div className="profile-line"><span>Watch battery</span><b>{batteryLabel(current.device,current.battery_pct)}</b></div><div className="profile-line"><span>Baseline</span><b>{current.baseline_status||'learning'}</b></div><div className="profile-line"><span>Training data</span><b>{current.baseline?.valid_observations??0} GOOD samples</b></div><div className="quick-actions"><button className="secondary" onClick={()=>onNavigate('baseline')}>Review baseline <span>→</span></button><button className="secondary" onClick={()=>onNavigate('operations')}>Crew operations <span>→</span></button></div></section></div>}
    {current&&<BaselineLearningPanel baseline={detail?.baseline} showParameters />}
    {current&&<StoredReadings readings={detail?.recent?.points||[]} count={detail?.recent?.count||0} />}
    {current&&<>
      <div className="monitoring-grid">
        <section className={`panel mission-alert-card ${healthLevel}`}>
          <div className="panel-head"><div><span className="eyebrow">MISSION ALERT</span><h2>{healthHeadline}</h2></div><span className={`level ${healthLevel}`}>{current.overall_level||'UNRELIABLE'}</span></div>
          <p>{healthDescription}</p>
          <div className="alert-action"><span>{alertCount ? `${alertCount} open alert${alertCount === 1 ? '' : 's'}` : 'Live watch telemetry'}</span><button className="text-button" onClick={()=>onNavigate('alerts')}>Review alerts <b>→</b></button></div>
        </section>
        <section className="panel signal-integrity-card">
          <div className="panel-head"><div><span className="eyebrow">SIGNAL INTEGRITY</span><h2>Sensor quality</h2></div><span className={`integrity-summary ${signalChecks.every(([,quality])=>quality==='GOOD')?'good':''}`}>{signalChecks.filter(([,quality])=>quality==='GOOD').length}/{signalChecks.length} GOOD</span></div>
          <div className="integrity-grid">{signalChecks.map(([label,quality])=><div className="integrity-item" key={label}><i className={quality==='GOOD'?'good':''}></i><span>{label}</span><b>{quality}</b></div>)}</div>
        </section>
      </div>
      <section className="panel mission-updates">
        <div className="panel-head"><div><span className="eyebrow">MISSION CONTROL</span><h2>Recent crew messages</h2></div><button className="text-button" onClick={()=>onNavigate('operations')}>Open operations <b>→</b></button></div>
        <div className="mission-message-grid">{detail?.messages?.slice(0,3).map(message=><article className={`mission-message ${message.priority==='urgent'?'urgent':''}`} key={message.message_id}><span className="message-orbit-icon">{message.priority==='urgent'?'!':'↗'}</span><div><div className="mission-message-meta"><b>{message.from||'Mission Control'}</b><small>{fmt(message.at)}</small></div><p>{message.text}</p></div></article>)}{!detail?.messages?.length&&<div className="empty compact">No mission messages yet.</div>}</div>
      </section>
    </>}
  </>;
}
function StoredReadings({readings,count}){
  const visible=[...readings].reverse();
  const score=value=>value==null?'—':Number.isFinite(Number(value))?Number(value).toFixed(2):'—';
  return <section className="panel table-panel stored-readings"><div className="panel-head"><div><span className="eyebrow">DATABASE · PERSISTED TELEMETRY</span><h2>Stored sensor readings</h2></div><span className="muted">{count} saved · latest {visible.length}</span></div><div className="table-scroll"><table><thead><tr><th>Recorded</th><th>Source</th><th>Heart rate</th><th>HR z-score</th><th>SpO₂</th><th>SpO₂ z-score</th><th>Skin temp</th><th>Temp z-score</th><th>Activity</th></tr></thead><tbody>{visible.map((row,index)=><tr key={`${row.t}-${index}`}><td>{fmt(row.t)}</td><td>{row.source==='simulator'?'SIMULATED':'HARDWARE'}</td><td>{row.hr_raw??'—'} <small>{row.hr_q}</small></td><td>{score(row.hr_z)}</td><td>{row.spo2_raw??'—'} <small>{row.spo2_q}</small></td><td>{score(row.spo2_z)}</td><td>{row.temp_raw??'—'} <small>{row.temp_q}</small></td><td>{score(row.temp_z)}</td><td>{row.activity||'—'}</td></tr>)}</tbody></table></div>{!visible.length&&<div className="empty compact">No sensor samples have been saved in this time range.</div>}</section>;
}
function Summary({label,value,sub,icon,tone='',onClick}){return <div className={`summary-card ${tone} ${onClick?'clickable':''}`} onClick={onClick}><div className="summary-icon">{icon}</div><span>{label}</span><b>{value}</b><small>{sub}</small></div>}
function VitalsAnalysisPanel({analysis}){
  const metrics=analysis?.metrics;
  if(!metrics)return null;
  const rows=[['hr','Heart rate','bpm','bpm/h'],['spo2','SpO₂','%','%/h'],['temp','Skin temperature','°C','°C/h']];
  return <section className="vitals-analysis"><div className="analysis-heading"><b>Python-derived reading analysis</b><span>{analysis.hardware_samples_inspected||0} hardware samples · simulator excluded</span></div><div className="analysis-grid">{rows.map(([key,label,unit,rateUnit])=>{
    const item=metrics[key]||{};
    const z=Number(item.latest_z);
    const hasZ=item.latest_z!=null&&Number.isFinite(z);
    const outside=hasZ&&Math.abs(z)>=3;
    const trend=item.trend_per_hour==null?'—':`${Number(item.trend_per_hour)>0?'+':''}${Number(item.trend_per_hour).toFixed(key==='temp'?2:1)} ${rateUnit}`;
    const medianValue=item.median==null?'—':`${Number(item.median).toFixed(key==='temp'?2:1)} ${unit}`;
    const range=item.minimum==null?'—':`${Number(item.minimum).toFixed(key==='temp'?2:1)}–${Number(item.maximum).toFixed(key==='temp'?2:1)} ${unit}`;
    return <article className="analysis-card" key={key}><div className="analysis-card-head"><b>{label}</b><span>{item.n_good||0} GOOD</span></div><div className="analysis-stats"><span>Median<strong>{medianValue}</strong></span><span>Trend<strong>{trend}</strong></span><span>Range<strong>{range}</strong></span></div><div className={`analysis-deviation ${outside?'outside':''}`}>{hasZ?`Latest z-score ${z.toFixed(2)} · ${outside?'outside':'within'} learned baseline`:'Waiting for approved baseline score'}<small>{item.outside_baseline_count||0} samples at or beyond |z| 3 in this window</small></div></article>;
  })}</div><small className="analysis-method">Quality-gated medians and time slopes are calculated from saved GOOD hardware readings. Z-scores use the learned personal baseline; they are signal flags, not diagnoses.</small></section>;
}
function ContinuousVitalsCharts({history,latest}){
  const weakQualities=new Set(['WARMUP','IRREGULAR','LOW_PERFUSION','MOTION','SATURATED']);
  const metrics=[
    {key:'hr',label:'Heart rate',unit:'bpm',color:'#55dfc0',precision:0},
    {key:'spo2',label:'SpO₂',unit:'%',color:'#67b8ff',precision:1},
    {key:'temp',label:'Temperature',unit:'°C',color:'#f0b86e',precision:2},
    {key:'enmo_mg',label:'Motion intensity (ENMO)',unit:'mg',color:'#b69cff',precision:1},
  ];
  const finiteValue=value=>value!=null&&Number.isFinite(Number(value))?Number(value):null;
  const channelSample=(reading,key,qualityKey,rawKey,signalKey)=>{
    const channel=reading[key];
    if(channel&&typeof channel==='object')return {value:finiteValue(channel[signalKey]??channel.v),quality:String(channel.q||'NO DATA').toUpperCase()};
    return {value:finiteValue(reading[rawKey]??channel),quality:String(reading[qualityKey]||'NO DATA').toUpperCase()};
  };
  const toPoint=reading=>{
    const hr=channelSample(reading,'hr','hr_q','hr_raw','trend_v');
    const spo2=channelSample(reading,'spo2','spo2_q','spo2_trend_v','trend_v');
    const temp=channelSample(reading,'temp','temp_q','temp_sensor_v','sensor_v');
    return {
      t:reading.t||reading.ts_utc,
      hr:hr.value,hr_q:hr.quality,
      spo2:spo2.value,spo2_q:spo2.quality,
      temp:temp.value,temp_q:temp.quality,
      enmo_mg:finiteValue(reading.motion?.enmo_mg??reading.enmo_mg),
      source:reading.source,
    };
  };
  const [points,setPoints]=useState(()=>history.filter(point=>point.source!=='simulator').slice(-120).map(toPoint));
  useEffect(()=>{
    if(!latest||latest.simulated||!latest.ts_utc||!['device','bluetooth'].includes(latest.source))return;
    const point=toPoint(latest);
    setPoints(previous=>{
      if(previous.at(-1)?.t===point.t){
        const next=previous.slice();next[next.length-1]={...next.at(-1),...point};return next;
      }
      return [...previous,point].slice(-120);
    });
  },[latest?.ts_utc]);
  const timeValues=points.map(point=>{
    const value=Date.parse(point.t||'');
    return Number.isFinite(value)?value:null;
  });
  const usableTimes=timeValues.filter(value=>value!=null);
  const timedAxis=usableTimes.length===points.length&&usableTimes.length>1&&usableTimes.at(-1)>usableTimes[0];
  const firstTime=timedAxis?usableTimes[0]:0;
  const elapsed=timedAxis?usableTimes.at(-1)-firstTime:0;
  const intervals=timeValues.slice(1).map((value,index)=>value==null||timeValues[index]==null?0:value-timeValues[index]).filter(value=>value>0).sort((a,b)=>a-b);
  const typicalInterval=intervals.length?intervals[Math.floor(intervals.length/2)]:0;
  const gapThreshold=typicalInterval?Math.max(typicalInterval*3,15000):Infinity;
  const x=index=>timedAxis?(timeValues[index]-firstTime)/elapsed*100:index/(Math.max(1,points.length-1))*100;
  return <div className="live-trend-grid"><div className="trend-note">Live hardware samples · solid = GOOD · dashed = weak signal · gray = NO CONTACT. Temperature sensor readings during NO CONTACT are not skin temperatures; missing SpO₂ estimates stay blank.</div>{metrics.map(metric=>{
    const samples=points.map((point,index)=>{
      const value=finiteValue(point[metric.key]);
      const quality=metric.key==='enmo_mg'?(value==null?'NO DATA':'GOOD'):String(point[`${metric.key}_q`]||'NO DATA').toUpperCase();
      const kind=quality==='GOOD'&&value!=null?'good':weakQualities.has(quality)&&value!=null?'weak':quality==='NO_CONTACT'?'no-contact':'gap';
      const elapsedSincePrevious=index>0&&timeValues[index]!=null&&timeValues[index-1]!=null?timeValues[index]-timeValues[index-1]:0;
      return {value,quality,kind,index,gapBefore:index>0&&elapsedSincePrevious>gapThreshold};
    });
    const plotted=samples.filter(sample=>sample.value!=null).map(sample=>sample.value);
    const goodCount=samples.filter(sample=>sample.kind==='good').length;
    const weakCount=samples.filter(sample=>sample.kind==='weak').length;
    const noContactCount=samples.filter(sample=>sample.kind==='no-contact').length;
    const hasValues=plotted.length>0;
    const rawMin=hasValues?Math.min(...plotted):0,rawMax=hasValues?Math.max(...plotted):1;
    const padding=Math.max((rawMax-rawMin)*.16,metric.key==='spo2'?.25:metric.key==='temp'?.08:.5);
    const min=rawMin-padding,max=rawMax+padding,span=Math.max(.01,max-min);
    const y=value=>62-((value-min)/span)*52;
    const segments=[];let segment=[];let segmentKind=null;
    samples.forEach(sample=>{
      if(sample.gapBefore){
        if(segment.length)segments.push({kind:segmentKind,points:segment});
        segment=[];segmentKind=null;
      }
      if(sample.kind!=='good'&&sample.kind!=='weak'){
        if(segment.length)segments.push({kind:segmentKind,points:segment});
        segment=[];segmentKind=null;return;
      }
      if(segmentKind&&sample.kind!==segmentKind){
        if(segment.length)segments.push({kind:segmentKind,points:segment});
        segment=[];
      }
      segmentKind=sample.kind;
      segment.push(`${x(sample.index)},${y(sample.value)}`);
    });
    if(segment.length)segments.push({kind:segmentKind,points:segment});
    const latestSample=[...samples].reverse().find(sample=>sample.kind!=='gap');
    const latestValue=latestSample?.value;
    return <article className="trend-card live-trend-card" key={metric.key}>
      <div className="trend-card-head"><b>{metric.label}</b><span>{goodCount} GOOD · {weakCount} weak · {noContactCount} NO CONTACT</span></div>
      <>
        <div className="trend-plot"><div className="trend-ylabels"><span>{hasValues?max.toFixed(metric.precision):'—'}</span><span>{hasValues?((max+min)/2).toFixed(metric.precision):'—'}</span><span>{hasValues?min.toFixed(metric.precision):'—'}</span></div>
          <svg viewBox="0 0 100 70" preserveAspectRatio="none" role="img" aria-label={`${metric.label} continuous graph`}>
            {[10,36,62].map(line=><line key={line} x1="0" y1={line} x2="100" y2={line} stroke="#2a3942" strokeWidth=".8" vectorEffect="non-scaling-stroke"/>)}
            {segments.map((segment,index)=>segment.points.length>1&&<polyline key={`${segment.kind}-${index}`} points={segment.points.join(' ')} fill="none" stroke={metric.color} strokeOpacity={segment.kind==='good'?'1':'.68'} strokeDasharray={segment.kind==='weak'?'2.2 1.6':undefined} strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round"/>)}
            {samples.filter(sample=>sample.kind==='weak').map(sample=><circle key={`weak-${sample.index}`} cx={x(sample.index)} cy={y(sample.value)} r="1.15" fill="#101a22" stroke={metric.color} strokeWidth=".9" vectorEffect="non-scaling-stroke"><title>{`${sample.quality}: ${sample.value.toFixed(metric.precision)} ${metric.unit}`}</title></circle>)}
            {samples.filter(sample=>sample.kind==='no-contact').map(sample=>{
              const cy=sample.value==null?66:y(sample.value),cx=x(sample.index);
              return <g key={`no-contact-${sample.index}`} stroke="#94a2ad" strokeWidth="1.1" vectorEffect="non-scaling-stroke"><path d={`M ${cx-1.1} ${cy-1.1} L ${cx+1.1} ${cy+1.1} M ${cx+1.1} ${cy-1.1} L ${cx-1.1} ${cy+1.1}`}><title>{sample.value==null?'NO CONTACT · no numeric estimate':`NO CONTACT · ${sample.value.toFixed(metric.precision)} ${metric.unit} sensor value`}</title></path></g>;
            })}
          </svg>
          {!samples.length&&<span className="live-chart-waiting">Waiting for hardware samples</span>}
        </div>
        <div className="trend-footer"><span>{fmt(points[0]?.t,{dateStyle:'none'})}</span><b>{latestSample?.quality==='NO_CONTACT'?latestValue==null?'NO CONTACT':`NO CONTACT · ${latestValue.toFixed(metric.precision)} ${metric.unit} sensor`:latestValue==null?`— ${metric.unit}`:`${latestValue.toFixed(metric.precision)} ${metric.unit} · ${latestSample?.quality||'GOOD'}`}</b><span>{fmt(points.at(-1)?.t,{dateStyle:'none'})}</span></div>
      </>
    </article>;
  })}</div>;
}

function BaselineLearningPanel({baseline,showParameters=false}){
  if(!baseline)return null;
  const version=baseline.candidate||baseline.current;
  const params=baseline.learning_parameters||{};
  const status=baseline.status||version?.status||'learning';
  const provisionalTarget=Number(params.provisional_rest_epochs_min)||30;
  const establishedTarget=Number(params.established_rest_epochs_min)||120;
  const target=status==='learning'?provisionalTarget:establishedTarget;
  const metrics=version?.metrics||version?.baseline_json||{};
  const metricRows=[['hr','Heart rate','bpm'],['spo2','SpO₂','%'],['temp','Skin temperature','°C']];
  const epochs=Math.max(0,...metricRows.map(([key])=>Number(metrics[key]?.rest?.n_qualified_epochs??0)));
  const validSamples=Number(baseline.valid_observations??version?.valid_observations??0);
  const progress=Math.min(100,Math.round(epochs/Math.max(1,target)*100));
  const confidence=Number(baseline.confidence??version?.confidence??0);
  return <section className="panel baseline-learning-panel">
    <div className="panel-head"><div><span className="eyebrow">BASELINE LEARNING</span><h2>Parameters from stored readings</h2></div><span className={`badge ${status==='established'?'success':'warning'}`}>{status}</span></div>
    <div className="learning-layout">
      <div className="learning-progress-card"><div className="learning-progress-heading"><b>{epochs}/{target} qualified rest epochs</b><span>{progress}%</span></div><div className="progress-track" role="progressbar" aria-valuenow={progress} aria-valuemin="0" aria-valuemax="100"><i style={{width:`${progress}%`}}/></div><p>{status==='learning'?'Progress toward a provisional baseline.':'Progress toward established baseline parameters.'} Unreliable and no-contact samples are excluded.</p><div className="learning-stat-grid"><span>Training time<b>{fmtTrainingDuration(baseline.training_duration_s)}</b></span><span>Valid samples<b>{validSamples}</b></span><span>Confidence<b>{fmtConfidencePct(confidence)}</b></span><span>Next stage<b>{establishedTarget} epochs · {params.established_sessions_min||3} sessions · {params.established_days_min||2} days</b></span></div>{baseline.simulated||version?.simulated?<div className="learning-source simulated">This baseline includes simulated training data.</div>:<div className="learning-source">Hardware readings only · updated {fmt(baseline.last_updated)}</div>}</div>
      {showParameters&&<div className="learned-parameter-grid">{metricRows.map(([key,label,unit])=>{
        const groups=metrics[key]||{};
        return <article className="learned-parameter-card" key={key}><b>{label}</b>{['rest','light','active'].map(group=>{
          const value=groups[group];
          return <div className="learned-parameter-row" key={group}><span>{group}</span>{value?.center!=null?<strong>{Number(value.center).toFixed(key==='temp'?2:1)} ± {Number(value.scale??0).toFixed(2)} {unit}<small>{value.n_epochs??value.n??0} epochs</small></strong>:<strong className="parameter-empty">Learning</strong>}</div>;
        })}</article>;
      })}</div>}
    </div>
  </section>;
}

function Alerts({alerts,sos,astronauts,role,act,request}){
  const [tab,setTab]=useState('sos'); const [filter,setFilter]=useState('open'); const [selected,setSelected]=useState(null); const names=Object.fromEntries(astronauts.map(x=>[x.astronaut?.astronaut_id,x.astronaut?.full_name]));
  const filteredAlerts=alerts.filter(a=>filter==='all'||(filter==='open'?a.status!=='resolved':a.status===filter));
  const activeSos=sos.filter(s=>filter==='all'||(filter==='open'?s.status!=='resolved':filter==='resolved'?s.status==='resolved':s.status===filter));
  return <><div className="section-head"><div><span className="eyebrow">RESPONSE QUEUE</span><h2>Events requiring attention</h2></div><div className="filters"><button onClick={()=>setTab('sos')} className={tab==='sos'?'chip active':''}>SOS <em>{sos.filter(s=>s.status!=='resolved').length}</em></button><button onClick={()=>setTab('alerts')} className={tab==='alerts'?'chip active':''}>Physiology alerts <em>{alerts.filter(a=>a.status!=='resolved').length}</em></button><select value={filter} onChange={e=>setFilter(e.target.value)}><option value="open">Open</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option><option value="all">All events</option></select></div></div>
    {tab==='sos'?<div className="event-list">{activeSos.map(s=><article className={`event-card ${s.status==='resolved'?'resolved':''}`} key={s.event_id}><div className="event-strip"></div><div className="event-main"><div className="event-title"><span className="event-symbol">!</span><div><b>{names[s.astronaut_id]||s.astronaut_id||'Crew member'} <small>{s.astronaut_id}</small></b><span>Emergency signal · {s.trigger||'wearable'} trigger · {fmt(s.triggered_at)}</span></div><span className={`level ${s.status==='resolved'?'green':'red'}`}>{s.status?.replace('_',' ')}</span></div><div className="event-info"><span>Device <b>{s.device_id||'mobile app'}</b></span><span>Received <b>{fmt(s.received_at)}</b></span><span>Cancel requested <b>{s.cancel_requested?'Yes — operator resolution still required':'No'}</b></span><span>Source <b>{s.source||'—'}</b></span></div>{s.latest_vitals&&<div className="event-info"><span>HR <b>{printable(s.latest_vitals.hr)} bpm</b></span><span>SpO₂ <b>{printable(s.latest_vitals.spo2)}%</b></span><span>Battery <b>{printable(s.battery?.pct??s.battery?.battery_pct)}%</b></span></div>}<div className="event-bottom"><button className="text-button" onClick={()=>setSelected(selected===s.event_id?null:s.event_id)}>{selected===s.event_id?'Hide history':'View event history'}</button>{s.status!=='resolved'&&roles.includes(role)&&role!=='astronaut'&&<div className="action-row"><button className="secondary" onClick={()=>act(()=>request(`/sos/${encodeURIComponent(s.event_id)}/acknowledge`,{method:'POST',body:JSON.stringify({note:'Acknowledged in Mission Control'})}),'SOS acknowledged')}>Acknowledge</button><button className="danger" onClick={()=>{const note=window.prompt('Resolution note (required):');if(note?.trim())act(()=>request(`/sos/${encodeURIComponent(s.event_id)}/resolve`,{method:'POST',body:JSON.stringify({note})}),'SOS resolved');}}>{s.cancel_requested?'Resolve cancellation request':'Resolve SOS'}</button></div>}</div>{selected===s.event_id&&<div className="history">{(s.status_history||[]).map((h,i)=><div key={i}><i></i><span><b>{printable(h.status).replace('_',' ')}</b> · {fmt(h.at)}<small>{printable(h.by)} — {printable(h.note)}</small></span></div>)}</div>}</div></article>)}{!activeSos.length&&<div className="empty"><span>✓</span><b>No SOS events in this view</b><small>New emergency signals appear here in real time.</small></div>}</div>:<div className="event-list">{filteredAlerts.map(a=><article className="event-card alert-card" key={a.alert_id}><div className={`event-strip ${a.level==='RED'?'red-strip':'amber-strip'}`}></div><div className="event-main"><div className="event-title"><span className={`level ${a.level?.toLowerCase()}`}>{printable(a.level)}</span><div><b>{printable(a.metric).toUpperCase()} excursion <small>{a.astronaut_id} · {names[a.astronaut_id]||a.astronaut_id}</small></b><span>{printable(a.reason||a.rule||'Physiological threshold alert')} · {fmt(a.started_at)}</span></div><span className={`badge ${a.status==='open'?'warning':''}`}>{printable(a.status)}</span></div><div className="event-info"><span>Observed <b>{printable(a.value)}</b></span><span>Quality <b>{printable(a.quality||a.value?.q)}</b></span><span>Activity <b>{printable(a.activity)}</b></span><span>Source <b>{printable(a.source)}</b></span></div>{a.review_classification&&<p className="review-note">Reviewed as {printable(a.review_classification)} · {printable(a.review_note)}</p>}<div className="event-bottom"><span className="muted">{a.acknowledged_by?`Acknowledged by ${printable(a.acknowledged_by)}`:'Awaiting acknowledgement'}</span><div className="action-row">{a.status==='open'&&roles.includes(role)&&role!=='astronaut'&&<button className="secondary" onClick={()=>act(()=>request(`/alerts/${encodeURIComponent(a.alert_id)}/acknowledge`,{method:'POST',body:JSON.stringify({note:'Acknowledged in Mission Control'})}),'Alert acknowledged')}>Acknowledge</button>}{['medical_officer','admin'].includes(role)&&<select defaultValue="" onChange={e=>{if(e.target.value){const classification=e.target.value;const note=window.prompt('Review note (optional):','Reviewed in Mission Control')||'';act(()=>request(`/alerts/${encodeURIComponent(a.alert_id)}/review`,{method:'POST',body:JSON.stringify({classification,note})}),'Alert review saved');e.target.value='';}}}><option value="" disabled>Classify alert…</option><option value="true_positive">True positive</option><option value="false_positive">False positive</option><option value="artefact">Sensor artefact</option><option value="undetermined">Undetermined</option></select>}</div></div></div></article>)}{!filteredAlerts.length&&<div className="empty"><span>✓</span><b>No alerts in this view</b></div>}</div>}</>;
}

function fmtTrainingDuration(sec) {
  const s = Number(sec || 0);
  if (s <= 0) return '0 sec';
  if (s < 60) return `${Math.round(s)} sec`;
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min`;
  return `${(s / 3600).toFixed(1)} hours`;
}
function fmtConfidencePct(c) {
  const pct = Number(c || 0) * 100;
  if (pct <= 0) return '0%';
  return pct < 10 ? `${pct.toFixed(1)}%` : `${Math.round(pct)}%`;
}
function fmtBaselineMetricSummary(val) {
  if (val == null) return 'No touched samples yet';
  if (typeof val !== 'object') return String(val);
  const parts = ['rest', 'light', 'active']
    .filter(g => val[g] && val[g].center != null)
    .map(g => {
      const t = val[g].tiers;
      const tierInfo = t ? ` [G:${t.high||0} M:${t.mid||0} L:${t.low||0}]` : '';
      return `${g.toUpperCase()} ${Number(val[g].center).toFixed(1)} ± ${Number(val[g].scale ?? 0).toFixed(2)} (${val[g].n_epochs ?? 1} ep${tierInfo})`;
    });
  return parts.length ? parts.join(' · ') : 'Touch sensor to begin learning (NO_CONTACT neglected)';
}
function BaselineBuildProgress({baseline}){
  const params=baseline.learning_parameters||{};
  const version=baseline.candidate||baseline.current;
  const metrics=version?.metrics||version?.baseline_json||{};
  const epochs=Math.max(0,...['hr','spo2','temp'].map(key=>Number(metrics[key]?.rest?.n_qualified_epochs??0)));
  const initial=!baseline.current;
  const target=initial?(Number(params.provisional_rest_epochs_min)||30):(Number(params.established_rest_epochs_min)||120);
  const progress=Math.min(100,Math.round(epochs/Math.max(1,target)*100));
  const remaining=Math.max(0,target-epochs);
  return <div className="baseline-build-progress"><div className="baseline-build-heading"><b>{initial?'First baseline':'Continued baseline learning'}</b><span>{epochs}/{target} qualified rest epochs</span></div><div className="progress-track" role="progressbar" aria-valuenow={progress} aria-valuemin="0" aria-valuemax="100"><i style={{width:`${progress}%`}}/></div><small>{initial?`${remaining} more qualified rest epochs before the first provisional baseline can be auto-approved.`:`Learning continues after approval; ${params.established_sessions_min||3} sessions across ${params.established_days_min||2} days are required for an established baseline.`} New readings update the candidate automatically; larger changes remain pending medical review.</small></div>;
}
function Baseline({astronauts,selected,setSelected,detail,role,act,request}){const med=role==='medical_officer',admin=role==='admin';return <><div className="section-head"><div><span className="eyebrow">PERSONAL PHYSIOLOGY</span><h2>Baseline governance</h2></div><label className="inline-select">Crew member<select value={selected} onChange={e=>setSelected(e.target.value)}>{astronauts.map(x=><option key={x.astronaut.astronaut_id} value={x.astronaut.astronaut_id}>{x.astronaut.full_name} · {x.astronaut.astronaut_id}</option>)}</select></label></div>{detail&&<><div className="baseline-summary panel"><div><span className="eyebrow">CURRENT BASELINE</span><b className="big-status">{detail.baseline.status||'learning'}</b><p>Training {fmtTrainingDuration(detail.baseline.training_duration_s)} · {detail.baseline.valid_observations||0} GOOD samples · confidence {fmtConfidencePct(detail.baseline.confidence)}</p><BaselineBuildProgress baseline={detail.baseline}/></div><div className="baseline-actions">{(med||admin)&&<button className="secondary" onClick={()=>act(()=>request(`/astronauts/${encodeURIComponent(selected)}/baseline/recompute`,{method:'POST'}),'Baseline recomputation completed')}>Recompute baseline</button>}{admin&&<small>Admin can recompute; approval requires medical officer role (first provisional baseline auto-approves at 30 qualified rest epochs).</small>}</div></div><div className="candidate-grid">{[['APPROVED BASELINE',detail.baseline.current],['PENDING REVIEW',detail.baseline.candidate]].map(([title,item])=><div className="panel baseline-card" key={title}><span className="eyebrow">{title}</span>{item?<><div className="version-heading"><b>Version {item.version}</b><span className={`badge ${item.review_status==='approved'?'success':'warning'}`}>{item.review_status||item.status}</span></div><p>{item.status} · {Math.round((item.training_duration_s||0)/60)} rest epochs ({item.valid_observations||0} GOOD samples) · {fmtConfidencePct(item.confidence)} confidence</p><div className="diff-grid">{Object.entries(item.baseline_json||item.metrics||{}).slice(0,8).map(([key,val])=><span key={key}>{key.replaceAll('_',' ').toUpperCase()}<b>{fmtBaselineMetricSummary(val)}</b></span>)}</div>{title==='PENDING REVIEW'&&med&&<div className="action-row"><button className="primary" onClick={()=>{const note=window.prompt('Approval note (optional):','Reviewed by medical officer')||'';act(()=>request(`/baseline-versions/${item.id}/review`,{method:'POST',body:JSON.stringify({decision:'approve',note})}),'Baseline approved and published to the wearable');}}>Approve</button><button className="danger" onClick={()=>{const note=window.prompt('Reason for rejection (optional):','')||'';act(()=>request(`/baseline-versions/${item.id}/review`,{method:'POST',body:JSON.stringify({decision:'reject',note})}),'Baseline rejected');}}>Reject</button></div>}</>:<div className="empty compact">No baseline version yet.</div>}</div>)}</div><div className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">AUDITABLE HISTORY</span><h2>Baseline versions</h2></div><span className="muted">{detail.versions?.length||0} versions</span></div><div className="table-scroll"><table><thead><tr><th>Version</th><th>Status</th><th>Review</th><th>Valid samples</th><th>Confidence</th><th>Created</th><th>Reviewed by</th></tr></thead><tbody>{detail.versions?.map(x=><tr key={x.id}><td>v{x.version}</td><td>{x.status}</td><td>{x.review_status||'—'}</td><td>{Math.round((x.training_duration_s||0)/60)} ep ({x.valid_observations??'—'})</td><td>{fmtConfidencePct(x.confidence)}</td><td>{fmt(x.created_at)}</td><td>{x.reviewed_by||'—'}</td></tr>)}</tbody></table></div></div></>}</>}

function Operations({astronauts,selected,setSelected,detail,role,act,request,sendBleMessage}){const [tab,setTab]=useState('reminders');const [question,setQuestion]=useState('');const [answer,setAnswer]=useState(null);const [sending,setSending]=useState(false);const [form,setForm]=useState({title:'',category:'hydration',due_at:'',repeat:'none',repeat_interval_min:60,notes:''});const [exerciseForm,setExerciseForm]=useState({title:'',instructions:''});const [exerciseFile,setExerciseFile]=useState(null);const [exerciseBusy,setExerciseBusy]=useState(false);
  async function ask(e){e.preventDefault();setSending(true);try{const result=await (await request('/assistant/ask',{method:'POST',body:JSON.stringify({question,astronaut_id:selected||undefined,channel:'dashboard'})})).json();setAnswer(result)}catch(e){setAnswer({answer:e.message})}finally{setSending(false)}}
  async function createReminder(e){e.preventDefault();const due=new Date(form.due_at).toISOString();await act(()=>request('/reminders',{method:'POST',body:JSON.stringify({reminder_id:id(),astronaut_id:selected,title:form.title,category:form.category,due_at:due,repeat:form.repeat,repeat_interval_min:form.repeat==='interval'?Number(form.repeat_interval_min):0,notes:form.notes})}),'Reminder scheduled');setForm({title:'',category:'hydration',due_at:'',repeat:'none',repeat_interval_min:60,notes:''});}
  async function changeReminder(reminder,action){const at=new Date();const event={event_id:id(),action,at:at.toISOString()};if(action==='snoozed')event.snooze_until=new Date(at.getTime()+15*60000).toISOString();const label=action==='completed'?'Reminder completed':action==='snoozed'?'Reminder snoozed for 15 minutes':'Reminder cancelled';await act(()=>request(`/reminders/${encodeURIComponent(reminder.reminder_id)}/events`,{method:'POST',body:JSON.stringify(event)}),label)}
  async function uploadExercise(e){e.preventDefault();if(!selected||!exerciseFile)return;setExerciseBusy(true);const body=new FormData();body.append('astronaut_id',selected);body.append('title',exerciseForm.title);body.append('instructions',exerciseForm.instructions);body.append('image',exerciseFile);const result=await act(()=>request('/exercises',{method:'POST',body}),'Exercise plan assigned');if(result){setExerciseForm({title:'',instructions:''});setExerciseFile(null);e.target.reset()}setExerciseBusy(false)}
  async function removeExercise(item){if(!window.confirm(`Remove “${item.title}” from this astronaut’s exercise plan?`))return;await act(()=>request(`/exercises/${encodeURIComponent(item.exercise_id)}`,{method:'DELETE'}),'Exercise plan removed')}
  async function report(type){try{const path=`/reports/astronauts/${encodeURIComponent(selected)}/${type}${type==='vitals.csv'?'?from='+encodeURIComponent(new Date(Date.now()-86400000).toISOString()):'?from='+encodeURIComponent(new Date(Date.now()-86400000).toISOString())}`;const res=await request(path);const blob=await res.blob();const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=`${selected}-${type}`;a.click();URL.revokeObjectURL(url)}catch(e){alert(e.message)}}
  const visibleReminders=(detail?.reminders||[]).filter(r=>!terminalReminderStatuses.has(r.status));
  const tabs=[['reminders','Reminders'],['exercises','Exercise plans'],['messages','Crew messages'],['assistant','Research assistant'],['reports','Reports']];
  return <>
    <div className="section-head"><div><span className="eyebrow">MISSION SUPPORT</span><h2>Communication & care</h2></div><label className="inline-select">Crew member<select value={selected} onChange={e=>setSelected(e.target.value)}>{astronauts.map(x=><option key={x.astronaut.astronaut_id} value={x.astronaut.astronaut_id}>{x.astronaut.full_name} · {x.astronaut.astronaut_id}</option>)}</select></label></div>
    <div className="tabs">{tabs.map(([k,l])=><button className={tab===k?'tab active':'tab'} key={k} onClick={()=>setTab(k)}>{l}</button>)}</div>
    {tab==='reminders'&&<div className="ops-grid"><section className="panel"><div className="panel-head"><div><span className="eyebrow">UPCOMING CARE</span><h2>Reminder schedule</h2></div></div><div className="reminder-list">{visibleReminders.map(r=><div className="reminder-row" key={r.reminder_id}><span className="reminder-icon">◷</span><div><b>{r.title}</b><small>{r.category} · {fmt(r.due_at)}{r.repeat!=='none'&&r.repeat?` · repeats ${r.repeat==='daily'?'daily':`every ${r.repeat_interval_min} min`}`:''}</small></div><span className={'badge '+(r.status==='due'?'warning':'')}>{r.status}</span><div className="reminder-actions"><button className="text-button" title="Snooze for 15 minutes" onClick={()=>changeReminder(r,'snoozed')}>+15m</button><button className="text-button" title="Mark complete" onClick={()=>changeReminder(r,'completed')}>Complete</button><button className="text-button" title="Cancel reminder" onClick={()=>act(()=>request('/reminders/'+encodeURIComponent(r.reminder_id),{method:'PATCH',body:JSON.stringify({status:'cancelled'})}),'Reminder cancelled')}>Delete</button></div></div>)}{!visibleReminders.length&&<div className="empty compact">No active reminders scheduled.</div>}</div></section><form className="panel form-panel" onSubmit={createReminder}><span className="eyebrow">ADD A REMINDER</span><h2>Schedule care</h2><label>What needs a reminder?<input value={form.title} onChange={e=>setForm({...form,title:e.target.value})} required maxLength="200" placeholder="e.g. Hydration check"/></label><div className="form-row"><label>Category<select value={form.category} onChange={e=>setForm({...form,category:e.target.value})}>{['medication','hydration','exercise','health_check','sleep','mission_task','custom'].map(x=><option key={x}>{x}</option>)}</select></label><label>Due time<input type="datetime-local" value={form.due_at} onChange={e=>setForm({...form,due_at:e.target.value})} required/></label></div><div className="form-row"><label>Repeat<select value={form.repeat} onChange={e=>setForm({...form,repeat:e.target.value})}><option value="none">Does not repeat</option><option value="daily">Daily</option><option value="interval">Every interval</option></select></label>{form.repeat==='interval'&&<label>Interval (minutes)<input type="number" min="1" max="4294967295" value={form.repeat_interval_min} onChange={e=>setForm({...form,repeat_interval_min:e.target.value})} required/></label>}</div><label>Notes <textarea rows="2" value={form.notes} onChange={e=>setForm({...form,notes:e.target.value})}/></label><button className="primary" disabled={!selected}>Schedule reminder <span>→</span></button></form></div>}
    {tab==='exercises'&&<div className="exercise-admin"><section className="panel"><div className="panel-head"><div><span className="eyebrow">ASSIGNED TO CREW</span><h2>Exercise plan</h2></div><span className="badge">{detail?.exercises?.length||0} assigned</span></div><div className="exercise-admin-list">{detail?.exercises?.map(item=><article className="exercise-admin-card" key={item.exercise_id}><ExerciseImage exercise={item} request={request}/><div className="exercise-admin-copy"><b>{item.title}</b><p>{item.instructions||'No instructions added.'}</p><small>Assigned {fmt(item.created_at)}</small>{role!=='astronaut'&&<button className="text-button" onClick={()=>removeExercise(item)}>Remove plan</button>}</div></article>)}{!detail?.exercises?.length&&<div className="empty compact">No exercise images assigned to this crew member.</div>}</div></section>{role!=='astronaut'&&<form className="panel form-panel" onSubmit={uploadExercise}><span className="eyebrow">UPLOAD AN EXERCISE</span><h2>Assign an exercise image</h2><label>Exercise name<input value={exerciseForm.title} onChange={e=>setExerciseForm({...exerciseForm,title:e.target.value})} required maxLength="120" placeholder="e.g. Resistance band row"/></label><label>Instructions<textarea rows="4" maxLength="2000" value={exerciseForm.instructions} onChange={e=>setExerciseForm({...exerciseForm,instructions:e.target.value})} placeholder="Sets, repetitions, and crew guidance"/></label><label>Image<input type="file" accept="image/png,image/jpeg,image/webp" required onChange={e=>setExerciseFile(e.target.files?.[0]||null)}/><small>PNG, JPEG, or WebP · up to 8 MB</small></label><button className="primary" disabled={!selected||!exerciseFile||exerciseBusy}>{exerciseBusy?'Uploading…':'Upload and assign'} <span>↑</span></button></form>}</div>}
    {tab==='messages'&&<div className="ops-grid"><section className="panel"><div className="panel-head"><div><span className="eyebrow">MISSION CONTROL</span><h2>Recent messages</h2></div><span className="badge">{detail?.messages?.length||0} sent</span></div><div className="message-list">{detail?.messages?.map(m=><div className={'message '+(m.priority==='urgent'?'urgent':'')} key={m.message_id}><span>{m.priority==='urgent'?'!':'↗'}</span><div><b>{m.from||'Mission Control'}</b><p>{m.text}</p><small>{fmt(m.at)} · {m.delivery_status==='received'?'✓ Received by watch LCD':m.delivery_status==='legacy_unconfirmed'?'Sent earlier · LCD receipt was not recorded':'Queued · waiting for watch receipt'}</small></div></div>)}{!detail?.messages?.length&&<div className="empty compact">No messages yet.</div>}</div></section>{role!=='astronaut'&&<MessageForm selected={selected} act={act} request={request} sendBleMessage={sendBleMessage}/>}</div>}
    {tab==='assistant'&&<div className="assistant-layout"><section className="panel assistant-intro"><span className="assistant-orbit">✳</span><span className="eyebrow">LOCAL RESEARCH & HEALTH ASSISTANT</span><h2>Ask with context</h2><p>Answers can use the crew member’s recent sensor data and verified knowledge base sources. This assistant is advisory and does not replace clinical judgment.</p><div className="suggestions">{['Summarize recent readings','What does low SpO₂ signal quality mean?','How does microgravity affect heart rate?'].map(q=><button key={q} onClick={()=>setQuestion(q)}>{q} →</button>)}</div></section><section className="panel assistant-chat"><form onSubmit={ask}><label>Question<textarea value={question} onChange={e=>setQuestion(e.target.value)} required rows="3" placeholder="Ask about readings, protocols, or research…"/></label><button className="primary" disabled={sending}>{sending?'Thinking…':'Ask assistant'} <span>→</span></button></form>{answer&&<div className="answer"><span className="eyebrow">RESPONSE · {answer.used_llm?'LOCAL MODEL':'RULE-BASED'}</span><p>{answer.answer}</p>{answer.data_facts?.length>0&&<div className="fact-list">{answer.data_facts.map((f,i)=><span key={i}>{f.label}: <b>{f.value} {f.unit}</b> · {f.quality}</span>)}</div>}{answer.sources?.map((s,i)=><a className="source" key={i} href={s.url||'#'} target="_blank" rel="noreferrer">[{s.n||i+1}] {s.title} · {s.year||''}{Number(s.relevance_score)>0&&<small className="source-score" title="Hybrid relevance score from vector similarity and keyword overlap">Relevance {Number(s.relevance_score).toFixed(2)}</small>}</a>)}<small>{answer.disclaimer||'Research prototype. Not a substitute for medical advice.'}</small></div>}</section></div>}
    {tab==='reports'&&<div className="report-grid"><div className="panel report-card"><span className="report-icon">▤</span><span className="eyebrow">DATA EXPORT</span><h2>Vitals data</h2><p>Download raw telemetry with sensor quality fields for the last 24 hours.</p><button className="secondary" onClick={()=>report('vitals.csv')}>Download CSV ↓</button></div><div className="panel report-card"><span className="report-icon">▧</span><span className="eyebrow">FLIGHT SUMMARY</span><h2>Health summary</h2><p>Export a printable PDF with vital statistics, alerts, SOS events, and baseline status.</p><button className="secondary" onClick={()=>report('summary.pdf')}>Download PDF ↓</button></div><div className="panel report-card"><span className="report-icon">◷</span><span className="eyebrow">MONITORING HISTORY</span><h2>Sessions</h2><p>{detail?.sessions?.length||0} recent monitoring sessions recorded for this crew member.</p><div className="session-list">{detail?.sessions?.slice(0,5).map(s=><span key={s.session_id}>{fmt(s.started_at)} <b>{s.status}</b></span>)}</div></div></div>}
  </>;
}
function ExerciseImage({exercise,request}){const[url,setUrl]=useState(''),[failed,setFailed]=useState(false);useEffect(()=>{let active=true,current='';(async()=>{try{const response=await request(exercise.image_url);const blob=await response.blob();current=URL.createObjectURL(blob);if(active)setUrl(current)}catch{if(active)setFailed(true)}})();return()=>{active=false;if(current)URL.revokeObjectURL(current)}},[exercise.exercise_id,exercise.image_url,request]);return url?<img className="exercise-thumb" src={url} alt={exercise.title}/>:<div className="exercise-thumb exercise-loading">{failed?'Image unavailable':'Loading image…'}</div>}
function MessageForm({selected,act,request,sendBleMessage}){
  async function tryDirectBleSend(response){
    if(!response||!sendBleMessage)return;
    try{const savedMessage=await response.json();await sendBleMessage(selected,savedMessage)}catch{/* Server already saved the message and queued delivery. */}
  }
  const [text,setText]=useState('');
  const [priority,setPriority]=useState('normal');
  const [file,setFile]=useState(null);
  const [sending,setSending]=useState(false);
  async function submit(e){
    e.preventDefault();
    if(!selected||(!text.trim()&&!file))return;
    setSending(true);
    try{
      if(file){
        const body=new FormData();
        body.append('file',file);
        body.append('priority',priority);
        if(text.trim())body.append('note',text.trim());
        const ok=await act(()=>request(`/astronauts/${encodeURIComponent(selected)}/messages/upload`,{method:'POST',body}),'Message saved · waiting for watch receipt');
        if(ok){await tryDirectBleSend(ok);setText('');setFile(null);e.target.reset();}
      }else{
        const ok=await act(()=>request(`/astronauts/${encodeURIComponent(selected)}/messages`,{method:'POST',body:JSON.stringify({text:text.trim(),priority})}),'Message saved · waiting for watch receipt');
        if(ok){await tryDirectBleSend(ok);setText('');}
      }
    }finally{setSending(false);}
  }
  return <form className="panel form-panel" onSubmit={submit}><span className="eyebrow">UPLOAD OR TYPE TO WEARABLE</span><h2>Send message to watch</h2><label>Message text {file?'(optional header/note)':''}<textarea rows="4" maxLength="1800" value={text} onChange={e=>setText(e.target.value)} required={!file} placeholder="Type a message to display on the astronaut's watch…"/></label><label>Or upload message file (.txt, .md, .csv, .json)<input type="file" accept=".txt,.md,.csv,.json,.log,text/plain" onChange={e=>setFile(e.target.files?.[0]||null)}/><small>{file?`Selected: ${file.name}`:'Optional — uploads text directly to the wearable screen'}</small></label><label>Priority<select value={priority} onChange={e=>setPriority(e.target.value)}><option value="normal">Normal</option><option value="urgent">Urgent (alerts watch in red)</option></select></label><button className="primary" disabled={!selected||sending||(!text.trim()&&!file)}>{sending?'Sending to watch…':file?'Upload & display on watch':'Send & display on watch'} <span>→</span></button></form>;
}

function Devices({devices,astronauts,role,health,act,request}){
  const [newId,setNewId]=useState(''),[label,setLabel]=useState(''),[token,setToken]=useState(''),[assign,setAssign]=useState({});
  const [users,setUsers]=useState([]),[audit,setAudit]=useState([]),[astroForm,setAstroForm]=useState({full_name:'',astronaut_id:'',call_sign:'',mission:''}),[userForm,setUserForm]=useState({username:'',full_name:'',role:'operator',password:'',astronaut_id:''});
  const admin=role==='admin';
  const loadAdmin=useCallback(async()=>{if(!admin)return;try{const [ur,ar]=await Promise.all([request('/users'),request('/audit-logs?limit=30')]);setUsers(await ur.json());setAudit(await ar.json())}catch(e){alert(e.message)}},[admin,request]);
  useEffect(()=>{loadAdmin()},[loadAdmin]);
  async function createAstro(e){e.preventDefault();try{await request('/astronauts',{method:'POST',body:JSON.stringify({...astroForm,astronaut_id:astroForm.astronaut_id||undefined})});setAstroForm({full_name:'',astronaut_id:'',call_sign:'',mission:''});await loadAdmin()}catch(e){alert(e.message)}}
  async function createAccount(e){e.preventDefault();try{await request('/users',{method:'POST',body:JSON.stringify({...userForm,astronaut_id:userForm.astronaut_id||undefined})});setUserForm({username:'',full_name:'',role:'operator',password:'',astronaut_id:''});await loadAdmin()}catch(e){alert(e.message)}}
  async function updateUser(user,patch){try{await request(`/users/${user.id}`,{method:'PATCH',body:JSON.stringify(patch)});await loadAdmin()}catch(e){alert(e.message)}}
  return <><div className="section-head"><div><span className="eyebrow">HARDWARE REGISTRY</span><h2>Wearable devices</h2></div><span className="muted">{devices.length} registered</span></div><div className="panel battery-note">The displayed percentage is the watch’s own LiPo reading. This hardware does not receive the power bank’s remaining charge; a bank fuel-gauge signal is needed to show that percentage.</div>
    {admin&&<>
      <div className="admin-grid">
        <form className="panel form-panel" onSubmit={createAstro}><span className="eyebrow">CREW DIRECTORY</span><h2>Add astronaut</h2><label>Full name<input required value={astroForm.full_name} onChange={e=>setAstroForm({...astroForm,full_name:e.target.value})}/></label><div className="form-row"><label>Astronaut ID<input placeholder="Auto assigned" value={astroForm.astronaut_id} onChange={e=>setAstroForm({...astroForm,astronaut_id:e.target.value.toUpperCase()})}/></label><label>Call sign<input value={astroForm.call_sign} onChange={e=>setAstroForm({...astroForm,call_sign:e.target.value})}/></label></div><label>Mission<input value={astroForm.mission} onChange={e=>setAstroForm({...astroForm,mission:e.target.value})}/></label><button className="primary">Create crew profile</button></form>
        <form className="panel form-panel" onSubmit={createAccount}><span className="eyebrow">ACCOUNT ACCESS</span><h2>Create user account</h2><div className="form-row"><label>Username<input required minLength="2" value={userForm.username} onChange={e=>setUserForm({...userForm,username:e.target.value})}/></label><label>Role<select value={userForm.role} onChange={e=>setUserForm({...userForm,role:e.target.value})}>{roles.map(r=><option key={r}>{r}</option>)}</select></label></div><label>Full name<input required value={userForm.full_name} onChange={e=>setUserForm({...userForm,full_name:e.target.value})}/></label>{userForm.role==='astronaut'&&<label>Linked astronaut<select required value={userForm.astronaut_id} onChange={e=>setUserForm({...userForm,astronaut_id:e.target.value})}><option value="">Choose crew profile</option>{astronauts.map(x=><option key={x.astronaut.astronaut_id} value={x.astronaut.astronaut_id}>{x.astronaut.full_name} · {x.astronaut.astronaut_id}</option>)}</select></label>}<label>Temporary password<input type="password" required minLength="8" value={userForm.password} onChange={e=>setUserForm({...userForm,password:e.target.value})}/></label><button className="primary">Create account</button></form>
      </div>
      <section className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">ACCESS DIRECTORY</span><h2>User accounts</h2></div><span className="muted">{users.length} accounts</span></div><div className="table-scroll"><table><thead><tr><th>Name</th><th>Username</th><th>Role</th><th>Astronaut</th><th>Status</th><th>Account</th></tr></thead><tbody>{users.map(u=><tr key={u.id}><td>{u.full_name}</td><td>{u.username}</td><td>{u.role}</td><td>{u.astronaut_id||'—'}</td><td><span className={`badge ${u.is_active?'success':'muted-badge'}`}>{u.is_active?'active':'disabled'}</span></td><td><button className="text-button" onClick={()=>updateUser(u,{is_active:!u.is_active})}>{u.is_active?'Disable':'Enable'}</button></td></tr>)}</tbody></table></div></section>
    </>}
    {admin&&<form className="panel provision" onSubmit={async e=>{e.preventDefault();try{const d=await (await request('/devices',{method:'POST',body:JSON.stringify({device_id:newId.toUpperCase(),label})})).json();setToken(d.device_token);setNewId('');setLabel('')}catch(err){alert(err.message)}}}><div><span className="eyebrow">REGISTER A DEVICE</span><h2>Provision wearable</h2></div><label>Device ID<input value={newId} onChange={e=>setNewId(e.target.value.toUpperCase())} placeholder="HW2-24A16012AB3C" pattern="HW2-[0-9A-F]{12}" required/></label><label>Label<input value={label} onChange={e=>setLabel(e.target.value)} placeholder="Habitat unit 01"/></label><button className="primary">Register device</button></form>}
    {token&&<div className="token-reveal"><b>Copy this device token now. It is shown only once.</b><code>{token}</code><button className="secondary" onClick={()=>navigator.clipboard?.writeText(token)}>Copy token</button><button className="text-button" onClick={()=>setToken('')}>Dismiss</button></div>}
    <div className="device-grid">{devices.map(d=><article className="panel device-card" key={d.device_id}><div className="device-top"><span className={`device-glyph ${d.online?'online':''}`}>⌁</span><span className={`badge ${d.online?'success':'muted-badge'}`}>{d.online?'online':'offline'}</span></div><h2>{d.label||d.device_id}</h2><code>{d.device_id}</code><div className="device-stats"><span>Watch battery <b>{batteryLabel(d,d.battery_pct)}</b></span><span>Signal <b>{d.rssi??'—'} dBm</b></span><span>Firmware <b>{d.fw_version||'—'}</b></span><span>Transport <b>{d.transport||'—'}</b></span><span>Last seen <b>{fmt(d.last_seen_at)}</b></span><span>Outbox <b>{d.outbox_depth??0}</b></span></div>{admin&&<div className="assign-row"><select value={assign[d.device_id]??d.astronaut_id??''} onChange={e=>setAssign({...assign,[d.device_id]:e.target.value})}><option value="">Unassigned</option>{astronauts.map(x=><option key={x.astronaut.astronaut_id} value={x.astronaut.astronaut_id}>{x.astronaut.full_name}</option>)}</select><button className="secondary" onClick={()=>act(()=>request(`/devices/${encodeURIComponent(d.device_id)}/assign`,{method:'POST',body:JSON.stringify({astronaut_id:(assign[d.device_id]??d.astronaut_id)||null})}),'Device assignment updated')}>Assign</button><button className="text-button" onClick={()=>act(async()=>{const r=await request(`/devices/${encodeURIComponent(d.device_id)}/rotate-token`,{method:'POST'});const x=await r.json();setToken(x.device_token)},'Token rotated — copy it now')}>Rotate token</button></div>}</article>)}{!devices.length&&<div className="empty wide">No wearable devices registered.</div>}</div>
    <section className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">SERVICE STATUS</span><h2>Base station health</h2></div></div><div className="health-grid">{Object.entries(health||{}).filter(([k])=>['status','db','mqtt','ollama','vector_db'].includes(k)).map(([k,v])=><div key={k}><span className={`health-dot ${v==='ok'?'online':''}`}></span><span>{k.replace('_',' ')}</span><b>{v}</b></div>)}</div></section>
    {admin&&<section className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">ADMIN REVIEW</span><h2>Recent audit activity</h2></div><button className="text-button" onClick={loadAdmin}>Refresh</button></div><div className="table-scroll"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Role</th></tr></thead><tbody>{audit.map(row=><tr key={row.id}><td>{fmt(row.created_at)}</td><td>{row.actor}</td><td>{row.action}</td><td>{row.target_type} · {row.target_id}</td><td>{row.actor_role}</td></tr>)}</tbody></table></div>{!audit.length&&<div className="empty compact">No audit events yet.</div>}</section>}
  </>;
}

createRoot(document.getElementById('root')).render(<App/>);
