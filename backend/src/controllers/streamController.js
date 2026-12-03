const http = require('http');
const https = require('https');
const DBStore = require('../services/dbStore');
const AIService = require('../services/aiService');
const { isValidId, isSafeStreamUrl, issueStreamTicket } = require('../middleware/streamSecurity');

const VALID_PROTOCOLS = ['mjpeg', 'rtsp', 'rtsps', 'rtmp_mediamtx', 'http_snapshot', 'youtube_live', 'file'];
const ADVISORY_NOTICE = 'Recommended signal only. Not connected to real traffic lights.';

// Track last persistence timestamps to avoid flooding DB every 1s
let lastReadingSavedAt = 0;
const lastPersistedStreamTs = new Map();
const lastDecisionPhaseByJunction = new Map();

function maskUrl(raw) {
  try {
    const u = new URL(raw);
    if (u.username || u.password) {
      u.username = '***';
      u.password = '***';
      return u.toString();
    }
  } catch (e) {}
  return raw;
}

function toPublicStream(cam, liveEntry = null) {
  if (!cam) return null;
  const obj = cam.toObject ? cam.toObject() : { ...cam };
  delete obj.authPassword;
  delete obj.authUsername;
  const streamId = obj.streamId || obj.cameraId;
  return {
    streamId,
    cameraId: obj.cameraId,
    name: obj.name,
    url: maskUrl(obj.streamUrl || obj.sourcePath || ''),
    protocol: obj.protocol || 'mjpeg',
    roadId: obj.roadId,
    roadName: obj.roadName || obj.name,
    junctionId: obj.junctionId || null,
    approach: (obj.approach || streamId).toUpperCase(),
    laneCount: obj.laneCount || 2,
    countingLine: obj.countingLine || null,
    stopLine: obj.stopLine || null,
    roi: obj.roi || null,
    calibration: obj.calibration || null,
    signalLightRoi: obj.signalLightRoi || null,
    hasAuth: Boolean(obj.hasAuth),
    status: liveEntry?.health?.status || obj.streamStatus || 'STOPPED',
    fps: liveEntry?.health?.fps ?? obj.fps ?? 0,
    latencyMs: liveEntry?.health?.latency_ms ?? obj.latencyMs ?? 0,
    lastFrameAt: liveEntry?.health?.last_frame_at || obj.lastFrameAt || null,
    metrics: liveEntry?.metrics || null,
    snapshotUrl: `/api/streams/${encodeURIComponent(streamId)}/snapshot.jpg`,
    annotatedStreamUrl: `/api/streams/${encodeURIComponent(streamId)}/annotated.mjpeg`
  };
}

async function ensureRoadAndJunction(streamDoc) {
  const { roadId, roadName, junctionId, approach, cameraId, streamUrl, protocol } = streamDoc;
  if (roadId) {
    const existingRoad = await DBStore.getRoadById(roadId);
    if (!existingRoad) {
      await DBStore.createRoad({
        roadId,
        name: roadName || roadId,
        lanes: streamDoc.laneCount || 2,
        direction: 'One-Way Inbound'
      });
    }
  }
  if (junctionId) {
    const jid = junctionId.toUpperCase();
    const existingJunc = await DBStore.getJunctionById(jid);
    const appDir = (approach || streamDoc.streamId || cameraId).toUpperCase();
    const appEntry = {
      direction: appDir,
      approachId: `APP_${appDir}`,
      roadId,
      cameraId,
      streamSource: {
        type: protocol === 'rtsp' || protocol === 'rtsps' || protocol === 'rtmp_mediamtx'
          ? 'RTSP'
          : (protocol === 'youtube_live' ? 'YOUTUBE_LIVE' : 'MOBILE_STREAM'),
        url: maskUrl(streamUrl || '')
      },
      signalState: 'RED',
      allocatedGreenSeconds: 20,
      remainingSeconds: 0,
      queueCount: 0,
      averageSpeedKmh: 0,
      densityLevel: 'LOW'
    };

    if (!existingJunc) {
      await DBStore.createJunction({
        junctionId: jid,
        name: `Junction ${jid}`,
        description: 'Dynamic multi-phone junction',
        approaches: [appEntry]
      });
    } else {
      const apps = [...(existingJunc.approaches || [])];
      const idx = apps.findIndex(a => a.direction === appDir);
      if (idx >= 0) {
        apps[idx] = { ...apps[idx], ...appEntry };
      } else {
        apps.push(appEntry);
      }
      await DBStore.updateJunction(jid, { approaches: apps });
    }
  }
}

async function buildAiRegisterPayload(cam, overrides = {}) {
  const creds = await DBStore.getCameraCredentials(cam.cameraId);
  return {
    streamId: cam.streamId || cam.cameraId,
    name: cam.name,
    url: cam.streamUrl || cam.sourcePath,
    protocol: cam.protocol || 'mjpeg',
    roadName: cam.roadName || cam.name,
    roadId: cam.roadId,
    junctionId: cam.junctionId || null,
    approach: (cam.approach || cam.streamId || cam.cameraId).toUpperCase(),
    laneCount: cam.laneCount || 2,
    countingLine: cam.countingLine || null,
    stopLine: cam.stopLine || null,
    roi: cam.roi || null,
    calibration: cam.calibration || null,
    signalLightRoi: cam.signalLightRoi || null,
    username: overrides.username !== undefined ? overrides.username : creds.username,
    password: overrides.password !== undefined ? overrides.password : creds.password,
    autoStart: Boolean(overrides.autoStart)
  };
}

exports.getStreams = async (req, res, next) => {
  try {
    const cams = await DBStore.getCameras();
    const phoneStreams = cams.filter(c => c.sourceType === 'phone' || c.streamId);
    const seenIds = new Set(phoneStreams.map(c => c.streamId || c.cameraId));
    let liveMap = {};
    let aiStreams = [];
    try {
      const ov = await AIService.getLiveOverview();
      aiStreams = ov?.data?.streams || [];
      for (const s of aiStreams) {
        liveMap[s.streamId] = s;
      }
    } catch (e) {}

    const result = phoneStreams.map(c => toPublicStream(c, liveMap[c.streamId || c.cameraId]));
    for (const aiS of aiStreams) {
      if (!seenIds.has(aiS.streamId)) {
        result.push({
          streamId: aiS.streamId,
          cameraId: aiS.streamId,
          name: aiS.name,
          url: maskUrl(aiS.url || ''),
          protocol: aiS.protocol || 'mjpeg',
          roadId: aiS.roadId || aiS.streamId,
          roadName: aiS.roadName || aiS.name,
          junctionId: aiS.junctionId || null,
          approach: aiS.approach || aiS.streamId,
          laneCount: aiS.laneCount || 2,
          hasAuth: false,
          status: aiS.health?.status || 'STOPPED',
          fps: aiS.health?.fps ?? 0,
          latencyMs: aiS.health?.latency_ms ?? 0,
          lastFrameAt: aiS.health?.last_frame_at || null,
          metrics: aiS.metrics || null,
          snapshotUrl: `/api/streams/${encodeURIComponent(aiS.streamId)}/snapshot.jpg`,
          annotatedStreamUrl: `/api/streams/${encodeURIComponent(aiS.streamId)}/annotated.mjpeg`,
          fromEnv: true
        });
      }
    }
    res.json({ success: true, count: result.length, data: result });
  } catch (err) {
    next(err);
  }
};

exports.createStream = async (req, res, next) => {
  try {
    const {
      streamId,
      name,
      protocol = 'mjpeg',
      url,
      roadId,
      roadName,
      junctionId,
      approach,
      laneCount = 2,
      countingLine = null,
      stopLine = null,
      roi = null,
      calibration = null,
      signalLightRoi = null,
      username = '',
      password = '',
      autoStart = false
    } = req.body;

    if (!name || typeof name !== 'string' || !name.trim()) {
      return res.status(400).json({ success: false, message: 'Stream name is required', errorCode: 'MISSING_NAME' });
    }
    if (!url || !isSafeStreamUrl(url)) {
      return res.status(400).json({
        success: false,
        message: 'Valid http/https/rtsp/rtmp stream URL is required',
        errorCode: 'INVALID_STREAM_URL'
      });
    }
    if (!VALID_PROTOCOLS.includes(protocol)) {
      return res.status(400).json({
        success: false,
        message: `Invalid protocol. Allowed: ${VALID_PROTOCOLS.join(', ')}`,
        errorCode: 'INVALID_PROTOCOL'
      });
    }

    const sid = streamId ? streamId.trim() : `STR_${Date.now()}`;
    if (!isValidId(sid)) {
      return res.status(400).json({ success: false, message: 'Invalid streamId format', errorCode: 'INVALID_ID' });
    }

    const rId = roadId && isValidId(roadId) ? roadId : `ROAD_${sid}`;
    const jId = junctionId && junctionId.trim() ? junctionId.trim().toUpperCase() : null;
    if (jId && !isValidId(jId)) {
      return res.status(400).json({ success: false, message: 'Invalid junctionId format', errorCode: 'INVALID_ID' });
    }

    const existing = await DBStore.getCameraById(sid);
    if (existing) {
      return res.status(400).json({ success: false, message: `Stream ${sid} already exists`, errorCode: 'DUPLICATE_STREAM' });
    }

    const appLabel = (approach && isValidId(approach.trim())) ? approach.trim().toUpperCase() : sid.toUpperCase();

    const cam = await DBStore.createCamera({
      cameraId: sid,
      streamId: sid,
      name: name.trim(),
      roadId: rId,
      roadName: (roadName || name).trim(),
      junctionId: jId,
      approach: appLabel,
      laneCount: Math.max(1, parseInt(laneCount, 10) || 2),
      sourceType: 'phone',
      protocol,
      streamUrl: url.trim(),
      isMobileCamera: true,
      countingLine,
      stopLine,
      roi,
      calibration,
      signalLightRoi,
      authUsername: username || '',
      authPassword: password || '',
      streamStatus: autoStart ? 'CONNECTING' : 'STOPPED',
      status: 'online'
    });

    await ensureRoadAndJunction({
      ...cam,
      streamUrl: url.trim()
    });

    let aiSync = { synced: false };
    try {
      const aiPayload = await buildAiRegisterPayload({ ...cam, streamUrl: url.trim() }, { username, password, autoStart });
      const aiRes = await AIService.registerStream(aiPayload);
      aiSync = { synced: true, live: aiRes?.data };
    } catch (aiErr) {
      aiSync = { synced: false, warning: 'AI engine offline; stream saved and will start when AI engine runs.' };
    }

    res.status(201).json({
      success: true,
      data: toPublicStream(cam, aiSync.live),
      aiSync
    });
  } catch (err) {
    next(err);
  }
};

exports.updateStream = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id', errorCode: 'INVALID_ID' });
    }

    const existing = await DBStore.getCameraById(id);
    if (!existing) {
      return res.status(404).json({ success: false, message: `Stream ${id} not found`, errorCode: 'STREAM_NOT_FOUND' });
    }

    const updates = {};
    const body = req.body || {};
    if (body.name !== undefined) updates.name = String(body.name).trim();
    if (body.roadName !== undefined) updates.roadName = String(body.roadName).trim();
    if (body.protocol !== undefined) {
      if (!VALID_PROTOCOLS.includes(body.protocol)) {
        return res.status(400).json({ success: false, message: 'Invalid protocol', errorCode: 'INVALID_PROTOCOL' });
      }
      updates.protocol = body.protocol;
    }
    if (body.url !== undefined) {
      if (!isSafeStreamUrl(body.url)) {
        return res.status(400).json({ success: false, message: 'Invalid stream URL', errorCode: 'INVALID_STREAM_URL' });
      }
      updates.streamUrl = body.url.trim();
    }
    if (body.junctionId !== undefined) {
      const j = body.junctionId ? String(body.junctionId).trim().toUpperCase() : null;
      if (j && !isValidId(j)) {
        return res.status(400).json({ success: false, message: 'Invalid junctionId', errorCode: 'INVALID_ID' });
      }
      updates.junctionId = j;
    }
    if (body.approach !== undefined && isValidId(String(body.approach).trim())) {
      updates.approach = String(body.approach).trim().toUpperCase();
    }
    if (body.laneCount !== undefined) updates.laneCount = Math.max(1, parseInt(body.laneCount, 10) || 2);
    if (body.countingLine !== undefined) updates.countingLine = body.countingLine;
    if (body.stopLine !== undefined) updates.stopLine = body.stopLine;
    if (body.roi !== undefined) updates.roi = body.roi;
    if (body.calibration !== undefined) updates.calibration = body.calibration;
    if (body.signalLightRoi !== undefined) updates.signalLightRoi = body.signalLightRoi;
    if (body.username !== undefined) updates.authUsername = String(body.username);
    if (body.password !== undefined && body.password !== '') updates.authPassword = String(body.password);

    const updated = await DBStore.updateCamera(id, updates);
    await ensureRoadAndJunction(updated);

    try {
      const aiPayload = await buildAiRegisterPayload(updated, { autoStart: updated.streamStatus === 'LIVE' || updated.streamStatus === 'CONNECTING' });
      await AIService.registerStream(aiPayload);
    } catch (e) {}

    res.json({ success: true, data: toPublicStream(updated) });
  } catch (err) {
    next(err);
  }
};

exports.deleteStream = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id', errorCode: 'INVALID_ID' });
    }
    const deleted = await DBStore.deleteCamera(id);
    if (!deleted) {
      return res.status(404).json({ success: false, message: `Stream ${id} not found`, errorCode: 'STREAM_NOT_FOUND' });
    }
    try {
      await AIService.removeStream(id);
    } catch (e) {}
    res.json({ success: true, message: `Stream ${id} deleted` });
  } catch (err) {
    next(err);
  }
};

exports.startStream = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id', errorCode: 'INVALID_ID' });
    }
    const cam = await DBStore.getCameraById(id);
    if (!cam) {
      return res.status(404).json({ success: false, message: `Stream ${id} not found`, errorCode: 'STREAM_NOT_FOUND' });
    }

    try {
      const payload = await buildAiRegisterPayload(cam, { autoStart: true });
      const aiRes = await AIService.registerStream(payload);
      await DBStore.updateCamera(id, { streamStatus: 'CONNECTING', lastHeartbeat: new Date() });
      return res.json({ success: true, data: toPublicStream(cam, aiRes?.data) });
    } catch (aiErr) {
      return res.status(503).json({
        success: false,
        message: `AI Engine unavailable to start stream: ${aiErr.message}`,
        errorCode: 'AI_ENGINE_UNAVAILABLE'
      });
    }
  } catch (err) {
    next(err);
  }
};

exports.stopStream = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id', errorCode: 'INVALID_ID' });
    }
    const cam = await DBStore.getCameraById(id);
    if (!cam) {
      return res.status(404).json({ success: false, message: `Stream ${id} not found`, errorCode: 'STREAM_NOT_FOUND' });
    }
    try {
      await AIService.stopStream(id);
    } catch (e) {}
    const updated = await DBStore.updateCamera(id, { streamStatus: 'STOPPED' });
    res.json({ success: true, data: toPublicStream(updated) });
  } catch (err) {
    next(err);
  }
};

exports.getStreamStatus = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id', errorCode: 'INVALID_ID' });
    }
    const cam = await DBStore.getCameraById(id);
    if (!cam) {
      return res.status(404).json({ success: false, message: `Stream ${id} not found`, errorCode: 'STREAM_NOT_FOUND' });
    }
    try {
      const aiRes = await AIService.getStreamStatus(id);
      return res.json({ success: true, data: toPublicStream(cam, aiRes?.data) });
    } catch (e) {
      return res.json({ success: true, data: toPublicStream(cam) });
    }
  } catch (err) {
    next(err);
  }
};

exports.probeStream = async (req, res, next) => {
  try {
    const { url, username = null, password = null } = req.body || {};
    if (!url || !isSafeStreamUrl(url)) {
      return res.status(400).json({
        success: false,
        message: 'Valid http/https/rtsp/rtsps/rtmp URL is required',
        errorCode: 'INVALID_STREAM_URL'
      });
    }
    const isYt = /(youtube\.com|youtu\.be)/i.test(url);
    try {
      const aiRes = await AIService.probeStream({ url, username, password, timeoutSeconds: isYt ? 12.0 : 4.0 });
      return res.json({ success: Boolean(aiRes?.data?.is_reachable), data: aiRes?.data });
    } catch (aiErr) {
      return res.status(503).json({
        success: false,
        message: `AI Engine probe failed: ${aiErr.message}`,
        errorCode: 'AI_ENGINE_UNAVAILABLE'
      });
    }
  } catch (err) {
    next(err);
  }
};

exports.probeSnapshot = async (req, res, next) => {
  try {
    const { url, username = null, password = null } = req.body || {};
    if (!url || !isSafeStreamUrl(url)) {
      return res.status(400).json({ success: false, message: 'Invalid stream URL', errorCode: 'INVALID_STREAM_URL' });
    }
    const isYt = /(youtube\.com|youtu\.be)/i.test(url);
    try {
      const jpegBuf = await AIService.probeSnapshot({ url, username, password, timeoutSeconds: isYt ? 14.0 : 5.0 });
      res.set('Content-Type', 'image/jpeg');
      return res.send(Buffer.from(jpegBuf));
    } catch (err) {
      return res.status(502).json({
        success: false,
        message: err.response?.data?.detail || 'Failed to capture snapshot from stream'
      });
    }
  } catch (err) {
    next(err);
  }
};

exports.getStreamSnapshot = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id' });
    }
    try {
      const jpegBuf = await AIService.getStreamSnapshot(id);
      res.set('Content-Type', 'image/jpeg');
      return res.send(Buffer.from(jpegBuf));
    } catch (err) {
      return res.status(503).json({ success: false, message: 'Snapshot unavailable (stream offline or AI engine down)' });
    }
  } catch (err) {
    next(err);
  }
};

exports.proxyAnnotatedMjpeg = async (req, res, next) => {
  try {
    const { id } = req.params;
    if (!isValidId(id)) {
      return res.status(400).json({ success: false, message: 'Invalid stream id' });
    }
    const targetUrl = new URL(`${AIService.getBaseUrl()}/streams/${encodeURIComponent(id)}/annotated.mjpeg`);
    const client = targetUrl.protocol === 'https:' ? https : http;

    const proxyReq = client.get(targetUrl.toString(), (proxyRes) => {
      if (proxyRes.statusCode !== 200) {
        res.status(proxyRes.statusCode || 502).json({ success: false, message: 'Annotated stream unavailable' });
        return;
      }
      res.writeHead(200, {
        'Content-Type': proxyRes.headers['content-type'] || 'multipart/x-mixed-replace; boundary=frame',
        'Cache-Control': 'no-cache, no-store, must-revalidate',
        'Connection': 'keep-alive'
      });
      proxyRes.pipe(res);
    });

    proxyReq.on('error', () => {
      if (!res.headersSent) {
        res.status(503).json({ success: false, message: 'AI Engine annotated stream unavailable' });
      }
    });

    req.on('close', () => {
      proxyReq.destroy();
    });
  } catch (err) {
    next(err);
  }
};

async function collectLiveOverview() {
  const cams = await DBStore.getCameras();
  const phoneStreams = cams.filter(c => c.sourceType === 'phone' || c.streamId);

  let aiOverview = null;
  let aiOnline = false;
  try {
    const ov = await AIService.getLiveOverview();
    if (ov?.success && ov?.data) {
      aiOverview = ov.data;
      aiOnline = true;
    }
  } catch (e) {}

  const liveMap = {};
  for (const s of aiOverview?.streams || []) {
    liveMap[s.streamId] = s;
  }

  const roads = phoneStreams.map(c => toPublicStream(c, liveMap[c.streamId || c.cameraId]));
  const seenIds = new Set(roads.map(r => r.streamId));
  for (const aiS of aiOverview?.streams || []) {
    if (!seenIds.has(aiS.streamId)) {
      roads.push({
        streamId: aiS.streamId,
        cameraId: aiS.streamId,
        name: aiS.name,
        url: maskUrl(aiS.url || ''),
        protocol: aiS.protocol || 'mjpeg',
        roadId: aiS.roadId || aiS.streamId,
        roadName: aiS.roadName || aiS.name,
        junctionId: aiS.junctionId || null,
        approach: aiS.approach || aiS.streamId,
        laneCount: aiS.laneCount || 2,
        hasAuth: false,
        status: aiS.health?.status || 'STOPPED',
        fps: aiS.health?.fps ?? 0,
        latencyMs: aiS.health?.latency_ms ?? 0,
        lastFrameAt: aiS.health?.last_frame_at || null,
        metrics: aiS.metrics || null,
        snapshotUrl: `/api/streams/${encodeURIComponent(aiS.streamId)}/snapshot.jpg`,
        annotatedStreamUrl: `/api/streams/${encodeURIComponent(aiS.streamId)}/annotated.mjpeg`,
        fromEnv: true
      });
    }
  }
  const decisions = aiOverview?.junctions || {};

  // Persist readings & signal decision audit records periodically when AI is live
  const now = Date.now();
  if (aiOnline && roads.length > 0 && now - lastReadingSavedAt >= 5000) {
    lastReadingSavedAt = now;
    const readingDocs = [];
    for (const r of roads) {
      const mTs = r.metrics?.updatedAt || 0;
      const prevSavedTs = lastPersistedStreamTs.get(r.streamId) || 0;
      if (r.metrics && r.status === 'LIVE' && mTs > prevSavedTs) {
        lastPersistedStreamTs.set(r.streamId, mTs);
        readingDocs.push({
          cameraId: r.cameraId,
          roadId: r.roadId,
          junctionId: r.junctionId || undefined,
          timestamp: new Date(),
          vehicleCounts: {
            total: r.metrics.lineCrossedTotal || r.metrics.activeVehicles || 0,
            cars: r.metrics.classCounts?.cars || 0,
            motorcycles: r.metrics.classCounts?.motorcycles || 0,
            buses: r.metrics.classCounts?.buses || 0,
            trucks: r.metrics.classCounts?.trucks || 0
          },
          activeInRoi: r.metrics.activeVehicles || 0,
          intervalCount: r.metrics.intervalCount || 0,
          vehiclesPerMinute: r.metrics.vehiclesPerMinute || 0,
          averageSpeedKmh: r.metrics.speedStatus === 'CALIBRATED' ? (r.metrics.averageSpeedKmh ?? 0) : null,
          speedStatus: r.metrics.speedStatus || 'UNAVAILABLE_UNCALIBRATED',
          speedEstimated: Boolean(r.metrics.speedEstimated),
          trafficFlowVehiclesPerHour: r.metrics.flowRateVph || 0,
          densityLevel: r.metrics.densityLevel || 'LOW',
          congestionLevel: r.metrics.congestionLevel || 'LOW',
          queueCount: r.metrics.queueCount || 0
        });
      }
    }
    if (readingDocs.length > 0) {
      DBStore.insertReadings(readingDocs).catch(() => {});
    }
  }

  // Persist decision logs on state change or every 15s
  for (const [jid, dec] of Object.entries(decisions)) {
    const prev = lastDecisionPhaseByJunction.get(jid);
    const sigKey = `${dec.phaseState}:${(dec.activeApproaches || []).join(',')}:${dec.failSafeMode}`;
    if (!prev || prev.key !== sigKey || (now - prev.ts >= 15000)) {
      lastDecisionPhaseByJunction.set(jid, { key: sigKey, ts: now });
      DBStore.recordSignalDecision({
        junctionId: jid,
        phaseState: dec.phaseState,
        activeApproaches: dec.activeApproaches || [],
        signalStates: dec.signalStates || {},
        approachesDecision: dec.approachesDecision || {},
        failSafeMode: Boolean(dec.failSafeMode),
        advisoryOnly: Boolean(dec.advisoryOnly),
        warnings: dec.warnings || []
      }).catch(() => {});
    }
  }

  return {
    advisoryNotice: ADVISORY_NOTICE,
    aiEngineOnline: aiOnline,
    modelCapabilities: aiOverview?.modelCapabilities || null,
    demoMode: process.env.DEMO_MODE === 'true',
    streamAuthRequired: Boolean(process.env.STREAM_API_TOKEN && process.env.STREAM_API_TOKEN.trim() !== ''),
    streamsCount: roads.length,
    streams: roads,
    junctions: decisions,
    recentErrors: aiOverview?.recentErrors || [],
    timestamp: new Date().toISOString()
  };
}

exports.collectLiveOverview = collectLiveOverview;

exports.startLiveTelemetrySync = (intervalMs = 10000) => {
  const timer = setInterval(async () => {
    try {
      await collectLiveOverview();
    } catch (e) {}
  }, intervalMs);
  if (typeof timer.unref === 'function') timer.unref();
  return timer;
};

exports.issueSessionTicket = (req, res) => {
  const secret = (process.env.STREAM_API_TOKEN || '').trim();
  if (!secret) {
    return res.json({ success: true, data: { ticket: null, authRequired: false } });
  }
  const { ticket, expiresAt } = issueStreamTicket(secret);
  res.json({ success: true, data: { ticket, expiresAt, authRequired: true } });
};

exports.discoverTailscale = async (req, res, next) => {
  try {
    const result = await AIService.discoverTailscale();
    res.json({ success: true, data: result.data });
  } catch (err) {
    res.status(503).json({ success: false, message: `AI Engine unavailable: ${err.message}` });
  }
};

exports.discoverIpWebcam = async (req, res, next) => {
  try {
    const { host, port = 8080, username = null, password = null } = req.body || {};
    if (!host || typeof host !== 'string' || !host.trim()) {
      return res.status(400).json({ success: false, message: 'Camera host or Tailscale IP is required' });
    }
    const result = await AIService.discoverIpWebcam({ host: host.trim(), port: Number(port) || 8080, username, password });
    res.json({ success: Boolean(result?.success), data: result?.data });
  } catch (err) {
    res.status(503).json({ success: false, message: `IP Webcam discovery failed: ${err.message}` });
  }
};

exports.getLiveOverview = async (req, res, next) => {
  try {
    const data = await collectLiveOverview();
    res.json({ success: true, data });
  } catch (err) {
    next(err);
  }
};

exports.streamLiveEvents = async (req, res, next) => {
  try {
    res.writeHead(200, {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      'Connection': 'keep-alive',
      'Access-Control-Allow-Origin': '*'
    });

    const initial = await collectLiveOverview();
    res.write(`data: ${JSON.stringify({ type: 'SNAPSHOT', data: initial })}\n\n`);

    const intervalId = setInterval(async () => {
      try {
        const snapshot = await collectLiveOverview();
        res.write(`data: ${JSON.stringify({ type: 'TICK', data: snapshot })}\n\n`);
      } catch (e) {}
    }, 1000);

    req.on('close', () => {
      clearInterval(intervalId);
      res.end();
    });
  } catch (err) {
    next(err);
  }
};

exports.getSignalDecisions = async (req, res, next) => {
  try {
    const { junctionId, limit } = req.query;
    const decisions = await DBStore.getSignalDecisions({ junctionId, limit });
    res.json({ success: true, count: decisions.length, data: decisions });
  } catch (err) {
    next(err);
  }
};
