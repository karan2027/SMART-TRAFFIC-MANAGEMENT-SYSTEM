const express = require('express');
const router = express.Router();
const cameraController = require('../controllers/cameraController');
const streamController = require('../controllers/streamController');
const { requireStreamAuth } = require('../middleware/streamSecurity');

const mapCameraId = (fn) => (req, res, next) => fn({ ...req, params: { ...req.params, id: req.params.cameraId } }, res, next);

router.get('/', cameraController.getCameras);
router.post('/', cameraController.createCamera);
router.get('/:cameraId', cameraController.getCameraById);
router.put('/:cameraId', cameraController.updateCamera);
router.delete('/:cameraId', cameraController.deleteCamera);
router.post('/:cameraId/test', cameraController.testConnection);
router.post('/:cameraId/reconnect', cameraController.reconnectCamera);
router.post('/:cameraId/connect', requireStreamAuth, mapCameraId(streamController.startStream));
router.post('/:cameraId/start', requireStreamAuth, mapCameraId(streamController.startStream));
router.post('/:cameraId/disconnect', requireStreamAuth, mapCameraId(streamController.stopStream));
router.post('/:cameraId/stop', requireStreamAuth, mapCameraId(streamController.stopStream));
router.get('/:cameraId/status', mapCameraId(streamController.getStreamStatus));

module.exports = router;
