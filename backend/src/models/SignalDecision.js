const mongoose = require('mongoose');

const signalDecisionSchema = new mongoose.Schema({
  decisionId: {
    type: String,
    required: true,
    unique: true
  },
  junctionId: {
    type: String,
    required: true,
    index: true
  },
  phaseState: {
    type: String,
    required: true
  },
  activeApproaches: {
    type: [String],
    default: []
  },
  signalStates: {
    type: mongoose.Schema.Types.Mixed,
    default: {}
  },
  approachesDecision: {
    type: mongoose.Schema.Types.Mixed,
    default: {}
  },
  failSafeMode: {
    type: Boolean,
    default: false
  },
  advisoryOnly: {
    type: Boolean,
    default: false
  },
  warnings: {
    type: [String],
    default: []
  },
  timestamp: {
    type: Date,
    default: Date.now,
    index: true
  }
}, { timestamps: true });

module.exports = mongoose.model('SignalDecision', signalDecisionSchema);
