const mongoose = require('mongoose');

const cameraSchema = new mongoose.Schema({
  cameraId: {
    type: String,
    required: true,
    unique: true,
    trim: true,
    index: true
  },
  name: {
    type: String,
    required: true,
    trim: true
  },
  roadId: {
    type: String,
    required: true,
    index: true
  },
  junctionId: {
    type: String,
    default: 'JUNC001',
    index: true
  },
  location: {
    latitude: { type: Number, default: null },
    longitude: { type: Number, default: null }
  },
  sourceType: {
    type: String,
    enum: ['recorded_video', 'rtsp_stream', 'mobile_stream', 'ip_webcam', 'mock_stream', 'phone'],
    default: 'recorded_video'
  },
  streamId: {
    type: String,
    default: '',
    trim: true
  },
  protocol: {
    type: String,
    enum: ['mjpeg', 'rtsp', 'rtsps', 'rtmp_mediamtx', 'http_snapshot', 'youtube_live', 'file'],
    default: 'mjpeg'
  },
  roadName: {
    type: String,
    default: ''
  },
  approach: {
    type: String,
    default: ''
  },
  laneCount: {
    type: Number,
    default: 2
  },
  countingLine: {
    type: mongoose.Schema.Types.Mixed,
    default: null
  },
  stopLine: {
    type: mongoose.Schema.Types.Mixed,
    default: null
  },
  roi: {
    type: mongoose.Schema.Types.Mixed,
    default: null
  },
  calibration: {
    type: mongoose.Schema.Types.Mixed,
    default: null
  },
  signalLightRoi: {
    type: mongoose.Schema.Types.Mixed,
    default: null
  },
  authUsername: {
    type: String,
    default: '',
    select: false
  },
  authPassword: {
    type: String,
    default: '',
    select: false
  },
  streamStatus: {
    type: String,
    enum: ['CONNECTING', 'LIVE', 'STALLED', 'OFFLINE', 'STOPPED'],
    default: 'STOPPED'
  },
  latencyMs: {
    type: Number,
    default: 0
  },
  lastFrameAt: {
    type: Date,
    default: null
  },
  sourcePath: {
    type: String,
    default: ''
  },
  streamUrl: {
    type: String,
    default: ''
  },
  ipAddress: {
    type: String,
    default: ''
  },
  port: {
    type: Number,
    default: 8080
  },
  isMobileCamera: {
    type: Boolean,
    default: false
  },
  resolution: {
    width: { type: Number, default: 1280 },
    height: { type: Number, default: 720 }
  },
  fps: {
    type: Number,
    default: 30
  },
  status: {
    type: String,
    enum: ['online', 'offline', 'analyzing', 'connecting', 'error'],
    default: 'online'
  },
  lastHeartbeat: {
    type: Date,
    default: Date.now
  },
  connectionError: {
    type: String,
    default: null
  }
}, { timestamps: true });

module.exports = mongoose.model('Camera', cameraSchema);
