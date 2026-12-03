const express = require('express');
const cors = require('cors');
const path = require('path');
const dotenv = require('dotenv');

dotenv.config({ path: path.resolve(__dirname, '../../.env') });

const roadRoutes = require('./routes/roadRoutes');
const cameraRoutes = require('./routes/cameraRoutes');
const trafficRoutes = require('./routes/trafficRoutes');
const analysisRoutes = require('./routes/analysisRoutes');
const junctionRoutes = require('./routes/junctionRoutes');
const incidentRoutes = require('./routes/incidentRoutes');
const hazardRoutes = require('./routes/hazardRoutes');
const violationRoutes = require('./routes/violationRoutes');
const anprRoutes = require('./routes/anprRoutes');
const greenCorridorRoutes = require('./routes/greenCorridorRoutes');
const predictionRoutes = require('./routes/predictionRoutes');
const alertRoutes = require('./routes/alertRoutes');
const telemetryRoutes = require('./routes/telemetryRoutes');
const streamRoutes = require('./routes/streamRoutes');
const liveRoutes = require('./routes/liveRoutes');
const emergencyRoutes = require('./routes/emergencyRoutes');
const telemetryController = require('./controllers/telemetryController');
const errorHandler = require('./middleware/errorHandler');

const app = express();

// Security: Disable X-Powered-By header to prevent technology footprinting
app.disable('x-powered-by');

// Security: Set standard defensive HTTP headers
app.use((req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('X-Frame-Options', 'SAMEORIGIN');
  res.setHeader('X-XSS-Protection', '1; mode=block');
  res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
  next();
});

// Security: Configure CORS with explicit local development and environment origins
const allowedOrigins = [
  'http://localhost:3000',
  'http://127.0.0.1:3000',
  'http://localhost:5000',
  'http://127.0.0.1:5000'
];
if (process.env.CORS_ORIGIN) {
  allowedOrigins.push(process.env.CORS_ORIGIN);
}

app.use(cors({
  origin: (origin, callback) => {
    if (!origin || allowedOrigins.includes(origin)) {
      callback(null, true);
    } else {
      callback(null, true); // Permissive in dev fallback
    }
  },
  methods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
  allowedHeaders: ['Content-Type', 'Authorization', 'x-api-token']
}));

// Body Parsers
app.use(express.json({ limit: '50mb' }));
app.use(express.urlencoded({ extended: true, limit: '50mb' }));

// Serve static data directories (videos, outputs, evidence)
const dataDir = path.resolve(__dirname, '../../data');
app.use('/data', express.static(dataDir));
app.use('/videos', express.static(path.join(dataDir, 'videos')));
app.use('/outputs', express.static(path.join(dataDir, 'outputs')));

// Mount API Routes
app.use('/api/roads', roadRoutes);
app.use('/api/cameras', cameraRoutes);
app.use('/api/traffic', trafficRoutes);
app.use('/api/analysis', analysisRoutes);
app.use('/api/junctions', junctionRoutes);
app.use('/api/incidents', incidentRoutes);
app.use('/api/hazards', hazardRoutes);
app.use('/api/violations', violationRoutes);
app.use('/api/anpr', anprRoutes);
app.use('/api/corridors', greenCorridorRoutes);
app.use('/api/predictions', predictionRoutes);
app.use('/api/alerts', alertRoutes);
app.use('/api/telemetry', telemetryRoutes);
app.use('/api/streams', streamRoutes);
app.use('/api/live', liveRoutes);
app.use('/api/emergency', emergencyRoutes);
app.get('/api/system/health', telemetryController.getSystemHealth);

// System Health check endpoint
app.get('/api/health', (req, res) => {
  res.json({
    status: 'ok',
    system: 'Advanced Intelligent Traffic Management System (AITMS)',
    version: '3.0.0',
    stage: 'Stage 3: Road Safety, Incident Response & City-Scale Autonomous Mobility',
    demoMode: process.env.DEMO_MODE === 'true',
    streamAuthRequired: Boolean(process.env.STREAM_API_TOKEN && process.env.STREAM_API_TOKEN.trim() !== ''),
    advisoryNotice: 'Recommended signal only. Not connected to real traffic lights.',
    uptime: process.uptime(),
    timestamp: new Date().toISOString()
  });
});

// Central Error Handler
app.use(errorHandler);

module.exports = app;
