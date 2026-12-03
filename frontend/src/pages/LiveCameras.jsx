import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import {
  Video,
  RefreshCw,
  Smartphone,
  Radio,
  Play,
  Square,
  AlertTriangle,
  Settings,
  ShieldAlert
} from 'lucide-react';
import {
  getLiveOverview,
  startStream,
  stopStream,
  fetchStreamTicket,
  withTicket,
  buildLiveWebSocketUrl,
  API_BASE
} from '../services/api';

const LiveCameras = () => {
  const [overview, setOverview] = useState(null);
  const [selectedStreamId, setSelectedStreamId] = useState(null);
  const [streamTicket, setStreamTicket] = useState(null);
  const [transport, setTransport] = useState('CONNECTING');
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');

  const loadSnapshot = async () => {
    try {
      const ovRes = await getLiveOverview();
      if (ovRes?.success && ovRes.data) {
        setOverview(ovRes.data);
        setErrorMsg('');
        if (!selectedStreamId && ovRes.data.streams?.length > 0) {
          setSelectedStreamId(ovRes.data.streams[0].streamId);
        }
      }
    } catch (err) {
      if (err?.response?.status === 401) {
        setErrorMsg('Authentication required: enter your Stream API Token in Phone Streams.');
      } else {
        setErrorMsg(err.response?.data?.message || err.message);
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let isMounted = true;
    let ws = null;
    let es = null;

    const init = async () => {
      let ticket = null;
      try {
        ticket = await fetchStreamTicket();
        if (isMounted) setStreamTicket(ticket);
      } catch (e) {}

      await loadSnapshot();

      const startSseFallback = () => {
        if (!isMounted) return;
        es = new EventSource(withTicket(`${API_BASE}/live/events`, ticket));
        es.onopen = () => {
          if (isMounted) setTransport('SSE LIVE');
        };
        es.onmessage = (evt) => {
          try {
            const msg = JSON.parse(evt.data);
            if (isMounted && msg?.data) {
              setOverview(msg.data);
              setLoading(false);
            }
          } catch (e) {}
        };
        es.onerror = () => {
          if (isMounted) setTransport('RECONNECTING');
        };
      };

      try {
        ws = new WebSocket(buildLiveWebSocketUrl(ticket));
        let opened = false;
        ws.onopen = () => {
          opened = true;
          if (isMounted) setTransport('WS LIVE');
        };
        ws.onmessage = (evt) => {
          try {
            const msg = JSON.parse(evt.data);
            if (isMounted && msg?.data) {
              setOverview(msg.data);
              setLoading(false);
            }
          } catch (e) {}
        };
        ws.onerror = () => {
          if (!opened) {
            try { ws.close(); } catch (e) {}
            startSseFallback();
          }
        };
        ws.onclose = () => {
          if (isMounted && opened) setTransport('RECONNECTING');
        };
      } catch (e) {
        startSseFallback();
      }
    };

    init();

    return () => {
      isMounted = false;
      if (ws) ws.close();
      if (es) es.close();
    };
  }, []);

  const streams = overview?.streams || [];
  const selectedStream = streams.find((s) => s.streamId === selectedStreamId) || streams[0] || null;
  const metrics = selectedStream?.metrics || null;
  const modelCaps = overview?.modelCapabilities || null;
  const detections = metrics?.detections || [];

  const handleStart = async (id) => {
    setErrorMsg('');
    try {
      await startStream(id);
      await loadSnapshot();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  const handleStop = async (id) => {
    setErrorMsg('');
    try {
      await stopStream(id);
      await loadSnapshot();
    } catch (err) {
      setErrorMsg(err.response?.data?.message || err.message);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Video size={22} /> Live Camera Monitoring &amp; Real AI Detections
          </h2>
          <p className="page-subtitle">
            Real-time Android IP Webcam (Tailscale / LAN) &amp; RTSP camera ingestion with live YOLOv8 + ByteTrack inference. Zero hardcoded or synthetic statistics.
          </p>
        </div>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center' }}>
          <span className={`health-pill ${transport.includes('LIVE') ? 'live' : 'stalled'}`}>{transport}</span>
          <span className={`health-pill ${overview?.aiEngineOnline ? 'live' : 'offline'}`}>
            {overview?.aiEngineOnline ? 'AI ENGINE ONLINE' : 'AI ENGINE OFFLINE'}
          </span>
          <button type="button" className="btn-secondary" onClick={loadSnapshot}>
            <RefreshCw size={15} /> Refresh
          </button>
          <Link to="/phone-streams" className="btn-primary" style={{ textDecoration: 'none' }}>
            <Settings size={15} /> Manage Cameras
          </Link>
        </div>
      </div>

      {errorMsg && (
        <div className="panel" style={{ borderColor: '#f87171', marginBottom: '1rem', color: '#b91c1c' }}>
          <AlertTriangle size={15} style={{ verticalAlign: 'middle', marginRight: '0.4rem' }} />
          {errorMsg}
        </div>
      )}

      {/* Honest Emergency Capability Banner */}
      {modelCaps && !modelCaps.emergencyClassesSupported && (
        <div className="safety-banner" style={{ marginBottom: '1rem' }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <ShieldAlert size={16} />
            <strong>Emergency Vehicle Detection: Unavailable</strong> — {modelCaps.emergencyLimitation}
          </span>
        </div>
      )}

      {/* Main Live Video + Real Telemetry Panel */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: '1.25rem', marginBottom: '1.5rem' }}>
        <div className="panel" style={{ gridColumn: 'span 2' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.75rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
              <Smartphone size={17} />
              <strong>{selectedStream ? selectedStream.name : 'No Live Camera Selected'}</strong>
              {selectedStream && (
                <span className={`health-pill ${(selectedStream.status || 'stopped').toLowerCase()}`}>
                  {selectedStream.status || 'STOPPED'}
                </span>
              )}
            </div>
            {selectedStream && (
              <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {selectedStream.fps ? `${selectedStream.fps} FPS` : '0 FPS'}
                  {selectedStream.latencyMs ? ` • ${selectedStream.latencyMs} ms` : ''}
                </span>
                {selectedStream.status === 'LIVE' || selectedStream.status === 'CONNECTING' ? (
                  <button type="button" className="btn-secondary" onClick={() => handleStop(selectedStream.streamId)}>
                    <Square size={13} /> Stop
                  </button>
                ) : (
                  <button type="button" className="btn-primary" onClick={() => handleStart(selectedStream.streamId)}>
                    <Play size={13} /> Start
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="stream-preview-box" style={{ borderRadius: '6px', minHeight: '320px' }}>
            {selectedStream && selectedStream.status === 'LIVE' && overview?.aiEngineOnline ? (
              <img
                src={withTicket(selectedStream.annotatedStreamUrl, streamTicket)}
                alt={`Live AI annotated feed for ${selectedStream.name}`}
              />
            ) : selectedStream ? (
              <div style={{ textAlign: 'center', color: '#cbd5e1', padding: '1.5rem' }}>
                <Radio size={36} style={{ marginBottom: '0.5rem', opacity: 0.7 }} />
                <div style={{ fontWeight: 700 }}>
                  Camera {selectedStream.streamId} is {selectedStream.status || 'STOPPED'}
                </div>
                <div style={{ fontSize: '0.78rem', marginTop: '0.25rem', opacity: 0.85 }}>
                  {selectedStream.status === 'OFFLINE' || selectedStream.status === 'STALLED'
                    ? 'Camera unreachable. Attempting automatic reconnection...'
                    : 'Click Start to begin live OpenCV + YOLO stream processing.'}
                </div>
              </div>
            ) : (
              <div style={{ textAlign: 'center', color: '#cbd5e1', padding: '1.5rem' }}>
                <Video size={36} style={{ marginBottom: '0.5rem', opacity: 0.6 }} />
                <div>No live phone/IP cameras registered yet.</div>
                <Link to="/phone-streams" className="btn-primary" style={{ marginTop: '0.75rem', textDecoration: 'none' }}>
                  Configure Phone / YouTube Camera
                </Link>
              </div>
            )}
          </div>
        </div>

        {/* Real-Time Camera Telemetry */}
        <div className="panel">
          <h3 style={{ fontSize: '1rem', fontWeight: 700, marginBottom: '0.85rem' }}>Real Camera Telemetry</h3>
          {selectedStream ? (
            <>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.45rem', fontSize: '0.82rem', marginBottom: '1rem' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Camera ID</span>
                  <strong style={{ fontFamily: 'var(--font-mono)' }}>{selectedStream.streamId}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Road / Approach</span>
                  <strong>{selectedStream.roadName} ({selectedStream.approach})</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Last Frame Received</span>
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.74rem' }}>
                    {selectedStream.lastFrameAt ? new Date(selectedStream.lastFrameAt).toLocaleTimeString() : 'Never'}
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Density / Congestion</span>
                  <span className={`status-badge ${(metrics?.congestionLevel || 'low').toLowerCase()}`}>
                    {metrics?.densityLevel || 'LOW'} / {metrics?.congestionLevel || 'LOW'}
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Speed</span>
                  <strong>
                    {metrics?.averageSpeedKmh === null || metrics?.averageSpeedKmh === undefined
                      ? 'Unavailable (uncalibrated)'
                      : `${metrics.averageSpeedKmh} km/h`}
                  </strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: 'var(--text-muted)' }}>Flow (Last 60s / Rate)</span>
                  <strong style={{ fontFamily: 'var(--font-mono)' }}>
                    {metrics?.intervalCount ?? 0} veh/min ({metrics?.flowRateVph ?? 0} veh/hr)
                  </strong>
                </div>
              </div>

              <h4 style={{ fontSize: '0.74rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)', marginBottom: '0.5rem' }}>
                Real Vehicle Class Counts (Current Frame / Line Total: {metrics?.lineCrossedTotal ?? 0})
              </h4>
              <div className="mini-metrics-grid" style={{ padding: 0, borderTop: 'none', marginBottom: '1rem' }}>
                <div className="mini-metric-cell">
                  <div className="mini-metric-label">Cars</div>
                  <div className="mini-metric-val">{metrics?.classCounts?.cars ?? 0}</div>
                </div>
                <div className="mini-metric-cell">
                  <div className="mini-metric-label">Bikes</div>
                  <div className="mini-metric-val">{metrics?.classCounts?.motorcycles ?? 0}</div>
                </div>
                <div className="mini-metric-cell">
                  <div className="mini-metric-label">Buses</div>
                  <div className="mini-metric-val">{metrics?.classCounts?.buses ?? 0}</div>
                </div>
                <div className="mini-metric-cell">
                  <div className="mini-metric-label">Trucks</div>
                  <div className="mini-metric-val">{metrics?.classCounts?.trucks ?? 0}</div>
                </div>
              </div>

              <h4 style={{ fontSize: '0.74rem', fontWeight: 700, textTransform: 'uppercase', color: 'var(--text-muted)', marginBottom: '0.4rem' }}>
                Live Tracked Objects ({detections.length})
              </h4>
              {detections.length === 0 ? (
                <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                  {selectedStream.status === 'LIVE' ? 'No vehicles currently detected in frame.' : 'Stream inactive.'}
                </div>
              ) : (
                <div style={{ maxHeight: '180px', overflowY: 'auto' }}>
                  <table className="custom-table">
                    <thead>
                      <tr>
                        <th>Track</th>
                        <th>Class</th>
                        <th>Conf</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detections.map((d, idx) => (
                        <tr key={`${d.trackId}_${idx}`}>
                          <td style={{ fontFamily: 'var(--font-mono)' }}>#{d.trackId}</td>
                          <td style={{ textTransform: 'capitalize' }}>{d.className}</td>
                          <td style={{ fontFamily: 'var(--font-mono)' }}>{Math.round((d.confidence || 0) * 100)}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : (
            <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>Select or add a live camera to inspect real telemetry.</div>
          )}
        </div>
      </div>

      {/* Multi-Camera Grid */}
      <h3 style={{ fontSize: '1rem', fontWeight: 700, marginBottom: '0.75rem' }}>
        Registered Live Cameras ({streams.length})
      </h3>
      {loading ? (
        <div className="loading-box"><div className="spinner" /><span>Loading camera feeds...</span></div>
      ) : streams.length === 0 ? (
        <div className="panel empty-box">No live cameras registered.</div>
      ) : (
        <div className="control-room-grid">
          {streams.map((s) => (
            <div
              key={s.streamId}
              className="stream-tile"
              style={{
                cursor: 'pointer',
                border: selectedStream?.streamId === s.streamId ? '2px solid var(--brand-primary)' : undefined
              }}
              onClick={() => setSelectedStreamId(s.streamId)}
            >
              <div className="stream-tile-header">
                <div>
                  <strong>{s.name}</strong>
                  <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>{s.roadName} • {s.approach}</div>
                </div>
                <span className={`health-pill ${(s.status || 'stopped').toLowerCase()}`}>{s.status || 'STOPPED'}</span>
              </div>
              <div className="stream-preview-box">
                {s.status === 'LIVE' && overview?.aiEngineOnline ? (
                  <img src={withTicket(s.annotatedStreamUrl, streamTicket)} alt={s.name} />
                ) : (
                  <span style={{ color: '#cbd5e1', fontSize: '0.78rem' }}>{s.status || 'STOPPED'}</span>
                )}
              </div>
              <div style={{ padding: '0.6rem 0.9rem', fontSize: '0.76rem', display: 'flex', justifyContent: 'space-between' }}>
                <span>In ROI: <strong>{s.metrics?.activeVehicles ?? 0}</strong></span>
                <span>Line Crossed: <strong>{s.metrics?.lineCrossedTotal ?? 0}</strong></span>
                <span>{s.metrics?.congestionLevel || 'LOW'}</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export default LiveCameras;
