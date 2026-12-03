const express = require('express');
const router = express.Router();
const emergencyController = require('../controllers/emergencyController');

router.get('/status', emergencyController.getEmergencyStatus);
router.get('/events', emergencyController.getEmergencyEvents);

module.exports = router;
