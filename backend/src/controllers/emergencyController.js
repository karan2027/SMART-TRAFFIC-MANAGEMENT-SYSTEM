const AIService = require('../services/aiService');
const DBStore = require('../services/dbStore');
const { collectLiveOverview } = require('./streamController');

const emergencyLifecycleMap = new Map();
const LIFECYCLE_STATES = ['POSSIBLE', 'CONFIRMED', 'ACTIVE', 'RESOLVED'];

async function syncAndGetEmergencyState() {
  let overview = null;
  let capabilities = null;
  try {
    overview = await collectLiveOverview();
    capabilities = overview.modelCapabilities || null;
  } catch (e) {}

  if (!capabilities) {
    try {
      const capRes = await AIService.getModelCapabilities();
      capabilities = capRes?.data || capRes || null;
    } catch (e) {}
  }

  const supported = Boolean(capabilities?.emergencyClassesSupported);
  const streams = overview?.streams || [];
  const junctions = overview?.junctions || {};
  const nowIso = new Date().toISOString();

  // Track real emergency detections observed in live streams
  const activeKeys = new Set();
  for (const s of streams) {
    const m = s.metrics;
    if (m && m.hasEmergencyVehicle && m.emergencyType && m.emergencyType !== 'NONE') {
      const key = `${s.streamId}:${m.emergencyType}`;
      activeKeys.add(key);
      const jDec = s.junctionId ? junctions[s.junctionId.toUpperCase()] : null;
      const isPreemptActive = Boolean(jDec?.emergencyPriorityActive);
      const existing = emergencyLifecycleMap.get(key);
      if (!existing || existing.state === 'RESOLVED') {
        emergencyLifecycleMap.set(key, {
          eventId: `EMG_${s.streamId}_${Date.now()}`,
          streamId: s.streamId,
          cameraId: s.cameraId,
          roadName: s.roadName,
          junctionId: s.junctionId || null,
          approach: s.approach,
          vehicleType: m.emergencyType,
          state: isPreemptActive ? 'ACTIVE' : 'POSSIBLE',
          consecutiveDetections: 1,
          firstDetectedAt: nowIso,
          lastSeenAt: nowIso,
          resolvedAt: null,
          source: 'LIVE_MODEL_DETECTION'
        });
      } else {
        existing.consecutiveDetections += 1;
        existing.lastSeenAt = nowIso;
        existing.state = isPreemptActive ? 'ACTIVE' : (existing.consecutiveDetections >= 2 ? 'CONFIRMED' : 'POSSIBLE');
      }
    }
  }

  for (const [key, evt] of emergencyLifecycleMap.entries()) {
    if (!activeKeys.has(key) && evt.state !== 'RESOLVED') {
      evt.state = 'RESOLVED';
      evt.resolvedAt = nowIso;
    }
  }

  const events = Array.from(emergencyLifecycleMap.values()).sort(
    (a, b) => new Date(b.lastSeenAt).getTime() - new Date(a.lastSeenAt).getTime()
  );

  // Include persisted emergency alerts if any were explicitly created
  let persistedAlerts = [];
  try {
    const allAlerts = await DBStore.getAlerts({ limit: 50 });
    persistedAlerts = (allAlerts || []).filter(a => a.alertType === 'EMERGENCY_VEHICLE');
  } catch (e) {}

  return {
    emergencyDetectionSupported: supported,
    supportedClasses: capabilities?.emergencyClassesFound || [],
    limitationReason: supported
      ? null
      : (capabilities?.note || 'Current YOLOv8 COCO model (yolov8n.pt) does not include dedicated emergency classes (ambulance, fire_truck, police). Configure EMERGENCY_MODEL_PATH with a custom trained model to enable.'),
    lifecycleStates: LIFECYCLE_STATES,
    activeCount: events.filter(e => e.state !== 'RESOLVED').length,
    activeEmergencies: events.filter(e => e.state !== 'RESOLVED'),
    events,
    persistedAlertsCount: persistedAlerts.length,
    modelCapabilities: capabilities,
    timestamp: nowIso
  };
}

exports.getEmergencyStatus = async (req, res, next) => {
  try {
    const data = await syncAndGetEmergencyState();
    res.json({ success: true, data });
  } catch (err) {
    next(err);
  }
};

exports.getEmergencyEvents = async (req, res, next) => {
  try {
    const data = await syncAndGetEmergencyState();
    const { state } = req.query;
    let events = data.events;
    if (state && LIFECYCLE_STATES.includes(String(state).toUpperCase())) {
      const target = String(state).toUpperCase();
      events = events.filter(e => e.state === target);
    }
    res.json({
      success: true,
      count: events.length,
      emergencyDetectionSupported: data.emergencyDetectionSupported,
      limitationReason: data.limitationReason,
      data: events
    });
  } catch (err) {
    next(err);
  }
};
