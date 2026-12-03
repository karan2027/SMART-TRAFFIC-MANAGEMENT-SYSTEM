const express = require('express');
const router = express.Router();
const streamController = require('../controllers/streamController');
const { requireStreamAuth } = require('../middleware/streamSecurity');

router.get('/overview', requireStreamAuth, streamController.getLiveOverview);
router.get('/events', requireStreamAuth, streamController.streamLiveEvents);
router.get('/decisions', requireStreamAuth, streamController.getSignalDecisions);

module.exports = router;
