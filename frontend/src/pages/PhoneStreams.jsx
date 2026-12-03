import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Smartphone,
  Video,
  Plus,
  Trash2,
  Play,
  Square,
  Wifi,
  CheckCircle,
  AlertTriangle,
  Crosshair,
  Save,
  Edit3,
  Key,
  ClipboardCheck
} from 'lucide-react';
import {
  getStreams,
  createStream,
  updateStream,
  deleteStream,
  startStream,
  stopStream,
  probeStream,
  probeStreamSnapshotUrl,
  getBackendHealth,
  discoverTailscale,
  discoverIpWebcam,
  fetchStreamTicket,
  withTicket
} from '../services/api';

const DEFAULT_COUNTING_LINE = { start: [0.1, 0.6], end: [0.9, 0.6] };
const DEFAULT_ROI = [
  [0.05, 0.2],
  [0.95, 0.2],
  [0.98, 0.98],
  [0.02, 0.98]
];

const EMPTY_FORM = {
  streamId: '',
  name: '',
  protocol: 'mjpeg',
  url: 'http://192.168.1.105:8080/video',
  roadName: '',
  junctionId: 'JUNC001',
  approach: 'NORTH',
  laneCount: 2,
  username: '',
  password: '',
  autoStart: true
};

const PhoneStreams = () => {
  const navigate = useNavigate();
  const [streams, setStreams] = useState([]);
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState(EMPTY_FORM);
  const [editingId, setEditingId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [statusMsg, setStatusMsg] = useState('');

  // Optional Stream API token
  const [authRequired, setAuthRequired] = useState(false);
  const [apiToken, setApiToken] = useState(
    () => (typeof window !== 'undefined' && window.localStorage.getItem('stms_stream_api_token')) || ''
  );

  // Real connection test & snapshot state
  const [probing, setProbing] = useState(false);
  const [probeResult, setProbeResult] = useState(null);
  const [snapshotUrl, setSnapshotUrl] = useState(null);
  const [streamTicket, setStreamTicket] = useState(null);

  // Tailscale & IP Webcam endpoint discovery state
  const [discoverHost, setDiscoverHost] = useState('');
  const [discoverPort, setDiscoverPort] = useState(8080);
  const [discovering, setDiscovering] = useState(false);
  const [tailscaleInfo, setTailscaleInfo] = useState(null);
  const [ipWebcamInfo, setIpWebcamInfo] = useState(null);

  // Interactive calibration state (normalized 0..1)
  const [calibTool, setCalibTool] = useState('countingLine'); // countingLine | stopLine | roi | speed | signalLightRoi
  const [pendingPoints, setPendingPoints] = useState([]);
  const [countingLine, setCountingLine] = useState(DEFAULT_COUNTING_LINE);
  const [stopLine, setStopLine] = useState(null);
  const [roi, setRoi] = useState(DEFAULT_ROI);
  const [speedPoints, setSpeedPoints] = useState([[0.5, 0.4], [0.5, 0.7]]);
  const [speedDistMeters, setSpeedDistMeters] = useState(20);
  const [speedCalibrated, setSpeedCalibrated] = useState(false);
  const [signalLightRoi, setSignalLightRoi] = useState(null);

  const canvasRef = useRef(null);
  const imgRef = useRef(null);

  useEffect(() => {
    loadInitial();
  }, []);

  const loadInitial = async () => {
    try {
      setLoading(true);
      const hRes = await getBackendHealth().catch(() => ({}));
      const needAuth = Boolean(hRes?.streamAuthRequired);
      setAuthRequired(needAuth);
      if (needAuth) {
        const tk = await fetchStreamTicket().catch(() => null);
        setStreamTicket(tk);
      }
      const sRes = await getStreams().catch((err) => {
        if (err?.response?.status === 401) {
          setErrorMsg('Enter your Stream API Token in the top-right box to manage protected camera streams.');
        }
        return { success: false, data: [] };
      });
      if (sRes.success) setStreams(sRes.data || []);
    } finally {
      setLoading(false);
    }
  };

  const handleDiscoverTailscale = async () => {
    setErrorMsg('');
    setTailscaleInfo(null);
    try {
      const res = await discoverTailscale();
      setTailscaleInfo(res.data);
      const onlinePeer = (res.data?.peers || []).find((p) => p.online && p.tailscaleIp);
      if (onlinePeer && !discoverHost) {
        setDiscoverHost(onlinePeer.tailscaleIp);
      }
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  const handleDiscoverIpWebcam = async () => {
    if (!discoverHost.trim()) {
      setErrorMsg('Enter your phone Tailscale IP or Wi-Fi IP first.');
      return;
    }
    setDiscovering(true);
    setErrorMsg('');
    setIpWebcamInfo(null);
    try {
      const res = await discoverIpWebcam({
        host: discoverHost.trim(),
        port: Number(discoverPort) || 8080,
        username: form.username || null,
        password: form.password || null
      });
      setIpWebcamInfo(res.data);
      if (res.data?.recommendedUrl) {
        const recUrl = res.data.recommendedUrl;
        const recProto = res.data.recommendedProtocol || 'mjpeg';
        const isYt = recProto === 'youtube_live';
        const hostLabel = isYt ? 'YouTube Live Cam' : `Camera (${discoverHost.trim()})`;
        setForm((prev) => ({
          ...prev,
          url: recUrl,
          protocol: recProto,
          name: prev.name.trim() ? prev.name : hostLabel,
          roadName: prev.roadName.trim() ? prev.roadName : `${prev.approach || 'North'} Road`
        }));
        setStatusMsg(`Verified live stream: ${recUrl}`);
        // Automatically grab a snapshot into the Calibration Helper so user sees live video right away
        try {
          const snap = await probeStreamSnapshotUrl({
            url: recUrl,
            username: form.username || null,
            password: form.password || null
          });
          if (snapshotUrl && snapshotUrl.startsWith('blob:')) {
            URL.revokeObjectURL(snapshotUrl);
          }
          setSnapshotUrl(snap);
          setProbeResult({
            is_reachable: true,
            latency_ms: res.data.endpoints?.find((e) => e.url === recUrl)?.latencyMs,
            resolution: res.data.endpoints?.find((e) => e.url === recUrl)?.resolution
          });
        } catch (snapErr) {
          // Non-fatal: endpoint was already verified
        }
      } else {
        setErrorMsg(`No reachable video stream found for "${discoverHost.trim()}". Check the URL or verify the server is running.`);
      }
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    } finally {
      setDiscovering(false);
    }
  };

  const handleTokenChange = (val) => {
    setApiToken(val);
    if (typeof window !== 'undefined') {
      window.localStorage.setItem('stms_stream_api_token', val);
    }
    loadInitial();
  };

  const handleProbe = async () => {
    setProbing(true);
    setProbeResult(null);
    setErrorMsg('');
    if (snapshotUrl && snapshotUrl.startsWith('blob:')) {
      URL.revokeObjectURL(snapshotUrl);
    }
    setSnapshotUrl(null);
    try {
      const res = await probeStream({
        url: form.url,
        username: form.username || null,
        password: form.password || null
      });
      setProbeResult(res.data || { is_reachable: res.success });
      if (res.success) {
        const snap = await probeStreamSnapshotUrl({
          url: form.url,
          username: form.username || null,
          password: form.password || null
        });
        setSnapshotUrl(snap);
      }
    } catch (err) {
      setProbeResult({
        is_reachable: false,
        error: err.response?.data?.message || err.message
      });
    } finally {
      setProbing(false);
    }
  };

  const handleLoadStreamSnapshot = (stream) => {
    setSnapshotUrl(withTicket(`${stream.snapshotUrl}?t=${Date.now()}`, streamTicket));
    setEditingId(stream.streamId);
    setForm({
      streamId: stream.streamId,
      name: stream.name,
      protocol: stream.protocol || 'mjpeg',
      url: stream.url,
      roadName: stream.roadName || stream.name,
      junctionId: stream.junctionId || '',
      approach: stream.approach || 'NORTH',
      laneCount: stream.laneCount || 2,
      username: '',
      password: '',
      autoStart: true
    });
    setCountingLine(stream.countingLine || DEFAULT_COUNTING_LINE);
    setStopLine(stream.stopLine || null);
    setRoi(stream.roi || DEFAULT_ROI);
    setSpeedPoints(stream.calibration?.points || [[0.5, 0.4], [0.5, 0.7]]);
    setSpeedDistMeters(stream.calibration?.distanceMeters || 20);
    setSpeedCalibrated(Boolean(stream.calibration?.isCalibrated));
    setSignalLightRoi(stream.signalLightRoi || null);
    setPendingPoints([]);
    setStatusMsg(`Loaded ${stream.streamId} for editing & calibration.`);
  };

  const resetForm = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setCountingLine(DEFAULT_COUNTING_LINE);
    setStopLine(null);
    setRoi(DEFAULT_ROI);
    setSpeedPoints([[0.5, 0.4], [0.5, 0.7]]);
    setSpeedDistMeters(20);
    setSpeedCalibrated(false);
    setSignalLightRoi(null);
    setPendingPoints([]);
    setProbeResult(null);
  };

  const handleSaveStream = async (e) => {
    e.preventDefault();
    setSaving(true);
    setErrorMsg('');
    setStatusMsg('');

    const payload = {
      name: form.name,
      protocol: form.protocol,
      url: form.url,
      roadName: form.roadName || form.name,
      junctionId: form.junctionId.trim() || null,
      approach: form.approach.trim() || undefined,
      laneCount: Number(form.laneCount) || 2,
      countingLine,
      stopLine,
      roi,
      calibration: {
        points: speedPoints,
        distanceMeters: Number(speedDistMeters) || 20,
        isCalibrated: speedCalibrated
      },
      signalLightRoi,
      autoStart: form.autoStart
    };
    if (form.username) payload.username = form.username;
    if (form.password) payload.password = form.password;
    if (!editingId && form.streamId.trim()) payload.streamId = form.streamId.trim();

    try {
      if (editingId) {
        await updateStream(editingId, payload);
        setStatusMsg(`Updated stream ${editingId} and synced calibration.`);
      } else {
        const res = await createStream(payload);
        setStatusMsg(`Registered stream ${res.data?.streamId}.`);
      }
      resetForm();
      await loadInitial();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleQuickRegisterAndWatch = async () => {
    if (!form.url?.trim()) return;
    setSaving(true);
    setErrorMsg('');
    try {
      const payload = {
        name: (form.name || 'Live Camera').trim(),
        protocol: form.protocol || 'mjpeg',
        url: form.url.trim(),
        roadName: (form.roadName || form.name || 'NORTH Road').trim(),
        junctionId: form.junctionId.trim() || null,
        approach: form.approach.trim() || undefined,
        laneCount: Number(form.laneCount) || 2,
        countingLine,
        stopLine,
        roi,
        calibration: {
          points: speedPoints,
          distanceMeters: Number(speedDistMeters) || 20,
          isCalibrated: speedCalibrated
        },
        signalLightRoi,
        autoStart: true
      };
      if (form.username) payload.username = form.username;
      if (form.password) payload.password = form.password;
      await createStream(payload);
      navigate('/live');
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    } finally {
      setSaving(false);
    }
  };

  const handleStart = async (id) => {
    setErrorMsg('');
    try {
      await startStream(id);
      await loadInitial();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  const handleStop = async (id) => {
    setErrorMsg('');
    try {
      await stopStream(id);
      await loadInitial();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  const handleDelete = async (id) => {
    if (!window.confirm(`Remove phone stream ${id}?`)) return;
    setErrorMsg('');
    try {
      await deleteStream(id);
      if (editingId === id) resetForm();
      await loadInitial();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  // Draw calibration overlay on canvas whenever snapshot or geometry changes
  const drawOverlay = () => {
    const canvas = canvasRef.current;
    const img = imgRef.current;
    if (!canvas || !img) return;
    const w = img.clientWidth || 640;
    const h = img.clientHeight || 360;
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, w, h);

    // ROI polygon
    if (roi && roi.length >= 3) {
      ctx.strokeStyle = '#38bdf8';
      ctx.lineWidth = 2;
      ctx.beginPath();
      roi.forEach(([x, y], i) => {
        if (i === 0) ctx.moveTo(x * w, y * h);
        else ctx.lineTo(x * w, y * h);
      });
      ctx.closePath();
      ctx.stroke();
    }

    // Counting line
    if (countingLine?.start && countingLine?.end) {
      ctx.strokeStyle = '#facc15';
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(countingLine.start[0] * w, countingLine.start[1] * h);
      ctx.lineTo(countingLine.end[0] * w, countingLine.end[1] * h);
      ctx.stroke();
    }

    // Stop line
    if (stopLine?.start && stopLine?.end) {
      ctx.strokeStyle = '#ef4444';
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(stopLine.start[0] * w, stopLine.start[1] * h);
      ctx.lineTo(stopLine.end[0] * w, stopLine.end[1] * h);
      ctx.stroke();
    }

    // Speed calibration line
    if (speedPoints && speedPoints.length === 2) {
      ctx.strokeStyle = '#22c55e';
      ctx.lineWidth = 2;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(speedPoints[0][0] * w, speedPoints[0][1] * h);
      ctx.lineTo(speedPoints[1][0] * w, speedPoints[1][1] * h);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Signal Light ROI box
    if (signalLightRoi) {
      ctx.strokeStyle = '#e879f9';
      ctx.lineWidth = 2;
      ctx.strokeRect(
        signalLightRoi.x1 * w,
        signalLightRoi.y1 * h,
        (signalLightRoi.x2 - signalLightRoi.x1) * w,
        (signalLightRoi.y2 - signalLightRoi.y1) * h
      );
    }

    // Pending click dots
    pendingPoints.forEach(([x, y]) => {
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.arc(x * w, y * h, 5, 0, Math.PI * 2);
      ctx.fill();
    });
  };

  useEffect(() => {
    drawOverlay();
  }, [roi, countingLine, stopLine, speedPoints, signalLightRoi, pendingPoints, snapshotUrl]);

  const handleCanvasClick = (e) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const nx = Number(Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)).toFixed(3));
    const ny = Number(Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height)).toFixed(3));
    const next = [...pendingPoints, [nx, ny]];

    if (calibTool === 'countingLine' && next.length === 2) {
      setCountingLine({ start: next[0], end: next[1] });
      setPendingPoints([]);
    } else if (calibTool === 'stopLine' && next.length === 2) {
      setStopLine({ start: next[0], end: next[1] });
      setPendingPoints([]);
    } else if (calibTool === 'speed' && next.length === 2) {
      setSpeedPoints(next);
      setSpeedCalibrated(true);
      setPendingPoints([]);
    } else if (calibTool === 'signalLightRoi' && next.length === 2) {
      setSignalLightRoi({
        x1: Math.min(next[0][0], next[1][0]),
        y1: Math.min(next[0][1], next[1][1]),
        x2: Math.max(next[0][0], next[1][0]),
        y2: Math.max(next[0][1], next[1][1])
      });
      setPendingPoints([]);
    } else if (calibTool === 'roi' && next.length === 4) {
      setRoi(next);
      setPendingPoints([]);
    } else {
      setPendingPoints(next);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Smartphone size={22} /> Phone Streams Setup & Calibration
          </h2>
          <p className="page-subtitle">
            Register any number of Android phone cameras (IP Webcam, DroidCam, or Larix + MediaMTX), test real connectivity, and calibrate counting lines, ROIs, and speed reference points.
          </p>
        </div>
        {authRequired && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Key size={15} />
            <input
              type="password"
              className="field-control"
              style={{ width: '210px' }}
              placeholder="Stream Write API Token"
              value={apiToken}
              onChange={(e) => handleTokenChange(e.target.value)}
            />
          </div>
        )}
      </div>

      <div className="safety-banner">
        <span>Advisory Research System: Signal recommendations are virtual only and never drive physical traffic-light hardware.</span>
      </div>

      {errorMsg && (
        <div
          className="panel"
          style={{
            borderColor: '#ef4444',
            background: 'rgba(239, 68, 68, 0.14)',
            marginBottom: '1rem',
            color: 'var(--text-primary)'
          }}
        >
          <AlertTriangle size={16} style={{ verticalAlign: 'middle', marginRight: '0.4rem', color: '#ef4444' }} />
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div
          className="panel"
          style={{
            borderColor: '#10b981',
            background: 'rgba(16, 185, 129, 0.14)',
            marginBottom: '1rem',
            color: 'var(--text-primary)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '0.6rem'
          }}
        >
          <span>
            <CheckCircle size={16} style={{ verticalAlign: 'middle', marginRight: '0.4rem', color: '#10b981' }} />
            {statusMsg}
          </span>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
            {probeResult?.is_reachable && form.url && !editingId && (
              <button
                type="button"
                className="btn-primary"
                onClick={handleQuickRegisterAndWatch}
                disabled={saving}
                style={{ padding: '0.35rem 0.75rem', fontSize: '0.78rem' }}
              >
                <Play size={14} /> {saving ? 'Starting...' : 'Register & Watch Live'}
              </button>
            )}
            {streams.length > 0 && (
              <>
                <Link to="/live" className="btn-primary" style={{ textDecoration: 'none', padding: '0.35rem 0.75rem', fontSize: '0.78rem' }}>
                  <Video size={14} /> Open Live Monitoring
                </Link>
                <Link to="/control-room" className="btn-secondary" style={{ textDecoration: 'none', padding: '0.35rem 0.75rem', fontSize: '0.78rem' }}>
                  Live Control Room
                </Link>
              </>
            )}
          </div>
        </div>
      )}

      {/* Tailscale & IP Webcam Runtime Discovery Panel */}
      <div className="panel" style={{ marginBottom: '1.25rem' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.75rem', marginBottom: '0.75rem' }}>
          <div>
            <h3 style={{ fontSize: '0.98rem', fontWeight: 700 }}>Runtime Tailscale &amp; IP Webcam Endpoint Discovery</h3>
            <p style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
              Discover current Tailscale peers or probe your phone&apos;s IP Webcam endpoints (/video, /videofeed, /mjpegfeed, /shot.jpg, RTSP) before registering.
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={handleDiscoverTailscale}>
            <Wifi size={14} /> Check Tailscale Peers
          </button>
        </div>

        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center' }}>
          <input
            type="text"
            className="field-control"
            style={{ width: '220px', fontFamily: 'var(--font-mono)' }}
            placeholder="Phone Tailscale or LAN IP"
            value={discoverHost}
            onChange={(e) => setDiscoverHost(e.target.value)}
          />
          <input
            type="number"
            className="field-control"
            style={{ width: '95px', fontFamily: 'var(--font-mono)' }}
            value={discoverPort}
            onChange={(e) => setDiscoverPort(e.target.value)}
          />
          <button type="button" className="btn-primary" onClick={handleDiscoverIpWebcam} disabled={discovering}>
            {discovering ? 'Probing endpoints...' : 'Verify IP Webcam Endpoints'}
          </button>
        </div>

        {tailscaleInfo && (
          <div style={{ marginTop: '0.65rem', fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
            {tailscaleInfo.available ? (
              <div>
                <strong>Tailscale Self IP:</strong> <code>{tailscaleInfo.selfIp}</code> &bull; Peers:{' '}
                {(tailscaleInfo.peers || []).length === 0
                  ? 'None'
                  : tailscaleInfo.peers.map((p) => (
                      <button
                        key={p.tailscaleIp || p.hostName}
                        type="button"
                        className="btn-secondary"
                        style={{ marginLeft: '0.4rem', padding: '0.15rem 0.45rem', fontSize: '0.72rem' }}
                        onClick={() => setDiscoverHost(p.tailscaleIp || '')}
                      >
                        {p.hostName} ({p.tailscaleIp}) {p.online ? 'ONLINE' : 'OFFLINE'}
                      </button>
                    ))}
              </div>
            ) : (
              <span>{tailscaleInfo.note}</span>
            )}
          </div>
        )}

        {ipWebcamInfo && (
          <div style={{ marginTop: '0.7rem', fontSize: '0.76rem', display: 'flex', flexWrap: 'wrap', gap: '0.45rem' }}>
            {(ipWebcamInfo.endpoints || []).map((ep) => (
              <span
                key={ep.url}
                className={`health-pill ${ep.reachable ? 'live' : 'offline'}`}
                style={{ cursor: ep.reachable ? 'pointer' : 'default' }}
                onClick={() => {
                  if (ep.reachable) {
                    setForm((prev) => ({ ...prev, url: ep.url, protocol: ep.protocol }));
                  }
                }}
              >
                {ep.url} {ep.reachable ? `OK (${ep.resolution}, ${ep.latencyMs}ms)` : 'UNREACHABLE'}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Registration + Calibration Grid */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: '1.25rem', marginBottom: '1.5rem' }}>
        {/* Form Panel */}
        <form className="panel" onSubmit={handleSaveStream}>
          <h3 style={{ fontSize: '1rem', fontWeight: 700, marginBottom: '0.9rem', display: 'flex', justifyContent: 'space-between' }}>
            <span>{editingId ? `Edit Stream: ${editingId}` : 'Register New Phone / Camera Stream'}</span>
            {editingId && (
              <button type="button" className="btn-secondary" onClick={resetForm}>
                Cancel Edit
              </button>
            )}
          </h3>

          <div className="form-grid-2" style={{ marginBottom: '0.85rem' }}>
            {!editingId && (
              <div>
                <label className="field-label">Stream ID (optional)</label>
                <input
                  type="text"
                  className="field-control"
                  placeholder="e.g. PHONE_NORTH (auto if blank)"
                  value={form.streamId}
                  onChange={(e) => setForm({ ...form, streamId: e.target.value })}
                />
              </div>
            )}
            <div>
              <label className="field-label">Display Name *</label>
              <input
                type="text"
                required
                className="field-control"
                placeholder="e.g. North Gate Phone 1"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div>
              <label className="field-label">Protocol *</label>
              <select
                className="field-control"
                value={form.protocol}
                onChange={(e) => setForm({ ...form, protocol: e.target.value })}
              >
                <option value="mjpeg">HTTP/HTTPS MJPEG (IP Webcam / DroidCam / Android IP Cam)</option>
                <option value="rtsps">RTSPS (Android IP Camera TLS :8554/live)</option>
                <option value="rtsp">Direct RTSP Stream</option>
                <option value="rtmp_mediamtx">RTMP via MediaMTX (Online Mobile Data)</option>
                <option value="youtube_live">YouTube Live / Traffic Cam URL (yt-dlp)</option>
              </select>
            </div>
            <div>
              <label className="field-label">Road Name *</label>
              <input
                type="text"
                className="field-control"
                placeholder="e.g. Station Road Northbound"
                value={form.roadName}
                onChange={(e) => setForm({ ...form, roadName: e.target.value })}
              />
            </div>
            <div>
              <label className="field-label">Junction ID (blank = Standalone Road)</label>
              <input
                type="text"
                className="field-control"
                placeholder="e.g. JUNC001 or leave empty"
                value={form.junctionId}
                onChange={(e) => setForm({ ...form, junctionId: e.target.value })}
              />
            </div>
            <div>
              <label className="field-label">Approach Label</label>
              <input
                type="text"
                className="field-control"
                placeholder="NORTH, SOUTH, EAST, WEST, or custom"
                value={form.approach}
                onChange={(e) => setForm({ ...form, approach: e.target.value })}
              />
            </div>
            <div>
              <label className="field-label">Lanes</label>
              <input
                type="number"
                min={1}
                max={8}
                className="field-control"
                value={form.laneCount}
                onChange={(e) => setForm({ ...form, laneCount: e.target.value })}
              />
            </div>
          </div>

          <div style={{ marginBottom: '0.85rem' }}>
            <label className="field-label">Stream URL *</label>
            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
              <input
                type="text"
                required
                className="field-control"
                style={{ flex: 1, minWidth: '220px', fontFamily: 'var(--font-mono)' }}
                placeholder="http://192.168.1.105:8080/video, rtsps://ip:8554/live, or https://youtube.com/watch?v=..."
                value={form.url}
                onChange={(e) => {
                  const val = e.target.value;
                  const nextProto = /(youtube\.com|youtu\.be)/i.test(val)
                    ? 'youtube_live'
                    : (val.trim().toLowerCase().startsWith('rtsps://')
                      ? 'rtsps'
                      : (val.trim().toLowerCase().startsWith('rtsp://') ? 'rtsp' : form.protocol));
                  setForm({ ...form, url: val, protocol: nextProto });
                }}
              />
              <button type="button" className="btn-secondary" onClick={handleProbe} disabled={probing}>
                <Wifi size={15} /> {probing ? 'Testing...' : 'Test Connection'}
              </button>
            </div>
          </div>

          <div className="form-grid-2" style={{ marginBottom: '0.85rem' }}>
            <div>
              <label className="field-label">Username (optional)</label>
              <input
                type="text"
                className="field-control"
                value={form.username}
                onChange={(e) => setForm({ ...form, username: e.target.value })}
              />
            </div>
            <div>
              <label className="field-label">Password / Stream Key (never logged)</label>
              <input
                type="password"
                className="field-control"
                placeholder={editingId ? '(unchanged if blank)' : ''}
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
              />
            </div>
          </div>

          {probeResult && (
            <div
              style={{
                padding: '0.65rem 0.85rem',
                borderRadius: '6px',
                marginBottom: '0.85rem',
                fontSize: '0.8rem',
                backgroundColor: probeResult.is_reachable ? 'var(--status-low-bg)' : 'var(--status-severe-bg)',
                color: probeResult.is_reachable ? 'var(--status-low-text)' : 'var(--status-severe-text)'
              }}
            >
              {probeResult.is_reachable
                ? `Connected! Resolution: ${probeResult.resolution}, Latency: ${probeResult.latency_ms} ms`
                : `Connection failed: ${probeResult.error || 'Unreachable'}`}
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.75rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.82rem' }}>
              <input
                type="checkbox"
                checked={form.autoStart}
                onChange={(e) => setForm({ ...form, autoStart: e.target.checked })}
              />
              Start live AI worker immediately
            </label>
            <button type="submit" className="btn-primary" disabled={saving}>
              {editingId ? <Save size={15} /> : <Plus size={15} />}
              {saving ? 'Saving...' : editingId ? 'Save Changes & Calibration' : 'Register Phone Stream'}
            </button>
          </div>
        </form>

        {/* Calibration Helper Panel */}
        <div className="panel">
          <h3 style={{ fontSize: '1rem', fontWeight: 700, marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <Crosshair size={17} /> Snapshot Calibration Helper (Static Frame)
          </h3>
          <p style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginBottom: '0.75rem' }}>
            Captures one frozen frame so you can accurately click calibration points. After registering your stream, switch to{' '}
            <Link to="/live" style={{ color: '#34d399', fontWeight: 600 }}>Live Monitoring</Link> or{' '}
            <Link to="/control-room" style={{ color: '#34d399', fontWeight: 600 }}>Live Control Room</Link> to view continuous live AI video.
          </p>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', marginBottom: '0.75rem' }}>
            {[
              { id: 'countingLine', label: 'Counting Line (2 clicks)', color: '#eab308' },
              { id: 'stopLine', label: 'Stop Line (2 clicks)', color: '#ef4444' },
              { id: 'roi', label: 'Queue ROI (4 clicks)', color: '#0ea5e9' },
              { id: 'speed', label: 'Speed Distance (2 clicks)', color: '#16a34a' },
              { id: 'signalLightRoi', label: 'Signal Light Box (2 clicks, Exp.)', color: '#d946ef' }
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                className={calibTool === t.id ? 'btn-primary' : 'btn-secondary'}
                style={{ fontSize: '0.72rem', padding: '0.35rem 0.6rem' }}
                onClick={() => {
                  setCalibTool(t.id);
                  setPendingPoints([]);
                }}
              >
                {t.label}
              </button>
            ))}
          </div>

          {calibTool === 'speed' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBottom: '0.65rem', fontSize: '0.8rem' }}>
              <span>Real-world distance between the 2 clicked points (meters):</span>
              <input
                type="number"
                min={1}
                max={200}
                className="field-control"
                style={{ width: '90px' }}
                value={speedDistMeters}
                onChange={(e) => {
                  setSpeedDistMeters(e.target.value);
                  setSpeedCalibrated(true);
                }}
              />
            </div>
          )}

          <div className="stream-preview-box" style={{ borderRadius: '6px', cursor: snapshotUrl ? 'crosshair' : 'default' }}>
            {snapshotUrl ? (
              <>
                <img
                  ref={imgRef}
                  src={snapshotUrl}
                  alt="Live calibration snapshot"
                  onLoad={drawOverlay}
                  style={{ width: '100%', height: '100%', objectFit: 'contain' }}
                />
                <canvas
                  ref={canvasRef}
                  onClick={handleCanvasClick}
                  style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}
                />
              </>
            ) : (
              <span style={{ color: '#cbd5e1', fontSize: '0.82rem', padding: '1rem', textAlign: 'center' }}>
                Click &ldquo;Test Connection&rdquo; to grab a real frame from your phone camera.
              </span>
            )}
          </div>
          <div style={{ fontSize: '0.73rem', color: 'var(--text-muted)', marginTop: '0.5rem' }}>
            Pending clicks: {pendingPoints.length} | Speed status: {speedCalibrated ? `Calibrated (${speedDistMeters} m)` : 'Estimated (default)'}
          </div>
        </div>
      </div>

      {/* Registered Phone Streams Table */}
      <div className="panel" style={{ marginBottom: '1.5rem' }}>
        <h3 style={{ fontSize: '1rem', fontWeight: 700, marginBottom: '0.85rem' }}>
          Registered Phone & Live Streams ({streams.length})
        </h3>
        {loading ? (
          <div className="loading-box"><div className="spinner" /><span>Loading streams...</span></div>
        ) : streams.length === 0 ? (
          <div className="empty-box">No phone streams registered yet. Add 2 or more phones above to build a live junction.</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="custom-table">
              <thead>
                <tr>
                  <th>Stream / Road</th>
                  <th>Junction / Approach</th>
                  <th>Protocol & URL</th>
                  <th>Health</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {streams.map((s) => (
                  <tr key={s.streamId}>
                    <td>
                      <strong>{s.roadName || s.name}</strong>
                      <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>{s.streamId}</div>
                    </td>
                    <td>
                      {s.junctionId ? (
                        <span><strong>{s.junctionId}</strong> &bull; {s.approach}</span>
                      ) : (
                        <span className="status-badge moderate">Standalone (Advisory)</span>
                      )}
                    </td>
                    <td style={{ fontFamily: 'var(--font-mono)', fontSize: '0.76rem' }}>
                      <span style={{ textTransform: 'uppercase', fontWeight: 700 }}>{s.protocol}</span><br />
                      {s.url}
                    </td>
                    <td>
                      <span className={`health-pill ${(s.status || 'stopped').toLowerCase()}`}>
                        {s.status || 'STOPPED'}
                      </span>
                      <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', marginTop: '0.2rem' }}>
                        {s.fps ? `${s.fps} FPS` : ''} {s.latencyMs ? `• ${s.latencyMs} ms` : ''}
                      </div>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap' }}>
                        {s.status === 'LIVE' || s.status === 'CONNECTING' ? (
                          <button type="button" className="btn-secondary" onClick={() => handleStop(s.streamId)}>
                            <Square size={13} /> Stop
                          </button>
                        ) : (
                          <button type="button" className="btn-primary" onClick={() => handleStart(s.streamId)}>
                            <Play size={13} /> Start
                          </button>
                        )}
                        <Link to="/live" className="btn-primary" style={{ textDecoration: 'none' }}>
                          <Video size={13} /> Watch Live
                        </Link>
                        <button type="button" className="btn-secondary" onClick={() => handleLoadStreamSnapshot(s)}>
                          <Edit3 size={13} /> Calibrate
                        </button>
                        <button type="button" className="btn-secondary" style={{ color: '#dc2626' }} onClick={() => handleDelete(s.streamId)}>
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Built-in Setup Guide & Placement Checklist */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: '1rem' }}>
        <div className="panel">
          <h4 style={{ fontWeight: 700, marginBottom: '0.5rem' }}>Mode A (Same Wi-Fi): IP Webcam</h4>
          <ol style={{ paddingLeft: '1.1rem', fontSize: '0.82rem', lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            <li>Install <strong>IP Webcam</strong> on Android and connect phone &amp; laptop to the same Wi-Fi/hotspot.</li>
            <li>Set Video Resolution to <strong>1280x720</strong>, FPS limit to <strong>15</strong>, and tap <em>Start server</em>.</li>
            <li>Copy the IPv4 URL shown on screen and add <code>/video</code> (e.g. <code>http://192.168.1.105:8080/video</code>).</li>
          </ol>
        </div>

        <div className="panel">
          <h4 style={{ fontWeight: 700, marginBottom: '0.5rem' }}>Mode A (Same Wi-Fi): DroidCam</h4>
          <ol style={{ paddingLeft: '1.1rem', fontSize: '0.82rem', lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            <li>Install <strong>DroidCam</strong> on Android and connect to the same Wi-Fi/hotspot.</li>
            <li>Open DroidCam and note the Wi-Fi IP and Port (default <code>4747</code>).</li>
            <li>Register protocol <strong>HTTP MJPEG</strong> with URL <code>http://&lt;phone-ip&gt;:4747/video</code>.</li>
          </ol>
        </div>

        <div className="panel">
          <h4 style={{ fontWeight: 700, marginBottom: '0.5rem' }}>Mode B (Online / Mobile Data): Larix + MediaMTX</h4>
          <ol style={{ paddingLeft: '1.1rem', fontSize: '0.82rem', lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            <li>Run MediaMTX using <code>deploy/mediamtx/mediamtx.yml</code> on a VPS or via Tailscale/Cloudflare Tunnel.</li>
            <li>In <strong>Larix Broadcaster</strong>, push RTMP to <code>rtmp://&lt;server-ip&gt;:1935/road1</code> with stream credentials.</li>
            <li>Register protocol <strong>RTMP via MediaMTX</strong> with pull URL <code>rtsp://&lt;server-ip&gt;:8554/road1</code>.</li>
          </ol>
        </div>

        <div className="panel">
          <h4 style={{ fontWeight: 700, marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
            <ClipboardCheck size={16} /> Phone Placement Checklist
          </h4>
          <ul style={{ paddingLeft: '1.1rem', fontSize: '0.82rem', lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            <li>Mount phone high and fixed on a tripod/stand (no hand-holding).</li>
            <li>Lock orientation to <strong>Landscape</strong>, 720p @ 15 fps.</li>
            <li>Keep phone plugged into a power bank; disable auto screen lock.</li>
            <li>Ensure both the stop line and approaching road are clearly visible.</li>
          </ul>
        </div>
      </div>
    </div>
  );
};

export default PhoneStreams;
