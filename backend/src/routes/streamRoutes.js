const express = require('express');
const router = express.Router();
const streamController = require('../controllers/streamController');
const { requireStreamAuth, rateLimitStreamWrites } = require('../middleware/streamSecurity');

// Session ticket exchange (long-lived token -> short-lived HMAC ticket for <img>/SSE/WS)
router.post('/session-ticket', requireStreamAuth, streamController.issueSessionTicket);

// Tailscale & IP Webcam runtime discovery (authenticated)
router.get('/discover-tailscale', requireStreamAuth, streamController.discoverTailscale);
router.post('/discover-ipwebcam', requireStreamAuth, rateLimitStreamWrites, streamController.discoverIpWebcam);

// Authenticated read & live video proxy routes
router.get('/', requireStreamAuth, streamController.getStreams);
router.get('/:id/status', requireStreamAuth, streamController.getStreamStatus);
router.get('/:id/snapshot.jpg', requireStreamAuth, streamController.getStreamSnapshot);
router.get('/:id/annotated.mjpeg', requireStreamAuth, streamController.proxyAnnotatedMjpeg);

// Probe endpoints (authenticated + rate-limited)
router.post('/probe', requireStreamAuth, rateLimitStreamWrites, streamController.probeStream);
router.post('/probe-snapshot.jpg', requireStreamAuth, rateLimitStreamWrites, streamController.probeSnapshot);

// Authenticated + rate-limited write operations
router.post('/', requireStreamAuth, rateLimitStreamWrites, streamController.createStream);
router.put('/:id', requireStreamAuth, rateLimitStreamWrites, streamController.updateStream);
router.delete('/:id', requireStreamAuth, rateLimitStreamWrites, streamController.deleteStream);
router.post('/:id/start', requireStreamAuth, rateLimitStreamWrites, streamController.startStream);
router.post('/:id/stop', requireStreamAuth, rateLimitStreamWrites, streamController.stopStream);

module.exports = router;
