const path = require('path');
const fs = require('fs');
const crypto = require('crypto');

const ID_REGEX = /^[a-zA-Z0-9_-]{1,64}$/;
const ALLOWED_PROTOCOLS = ['http:', 'https:', 'rtsp:', 'rtsps:', 'rtmp:'];

const writeRateStore = new Map();
const WRITE_LIMIT_MAX = 60;
const WRITE_WINDOW_MS = 60_000;
const TICKET_TTL_MS = 15 * 60 * 1000;

function isValidId(val) {
  return typeof val === 'string' && ID_REGEX.test(val);
}

function isSafeStreamUrl(targetUrl) {
  if (!targetUrl || typeof targetUrl !== 'string') return false;
  const trimmed = targetUrl.trim();
  if (!trimmed || trimmed.length > 1024) return false;

  // Permit local sample videos strictly confined to data/videos when used in automated tests / local replay
  if (!trimmed.includes('://')) {
    const videosBase = path.resolve(__dirname, '../../../data/videos');
    const resolved = path.isAbsolute(trimmed)
      ? path.resolve(trimmed)
      : path.resolve(path.resolve(__dirname, '../../..'), trimmed);
    if (resolved.startsWith(videosBase) && fs.existsSync(resolved)) {
      return true;
    }
    return false;
  }

  try {
    const parsed = new URL(trimmed);
    if (!ALLOWED_PROTOCOLS.includes(parsed.protocol)) {
      return false;
    }
    if (!parsed.hostname) return false;
    // Block cloud metadata & unspecified bind addresses
    if (parsed.hostname === '169.254.169.254' || parsed.hostname === 'metadata.google.internal' || parsed.hostname === '0.0.0.0') {
      return false;
    }
    return true;
  } catch (e) {
    return false;
  }
}

function issueStreamTicket(secret) {
  const exp = Date.now() + TICKET_TTL_MS;
  const nonce = crypto.randomBytes(8).toString('hex');
  const payload = `${exp}.${nonce}`;
  const sig = crypto.createHmac('sha256', secret).update(payload).digest('hex');
  return {
    ticket: `${payload}.${sig}`,
    expiresAt: new Date(exp).toISOString()
  };
}

function verifyStreamTicket(ticket, secret) {
  if (!ticket || typeof ticket !== 'string' || !secret) return false;
  const parts = ticket.split('.');
  if (parts.length !== 3) return false;
  const [expStr, nonce, sig] = parts;
  const exp = Number(expStr);
  if (!Number.isFinite(exp) || Date.now() > exp || !nonce) return false;
  const expectedSig = crypto.createHmac('sha256', secret).update(`${expStr}.${nonce}`).digest('hex');
  try {
    return crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expectedSig));
  } catch (e) {
    return false;
  }
}

function isTokenAuthorized(req) {
  const configuredToken = process.env.STREAM_API_TOKEN;
  if (!configuredToken || configuredToken.trim() === '') {
    return true;
  }
  const secret = configuredToken.trim();
  const authHeader = req.headers?.authorization || '';
  const bearerToken = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
  const headerToken = (req.headers?.['x-api-token'] || '').toString().trim();
  const supplied = bearerToken || headerToken;

  if (supplied && supplied === secret) {
    return true;
  }

  // Allow short-lived signed tickets ONLY on GET / WebSocket upgrade requests (for <img>, EventSource, WS)
  if ((req.method || 'GET').toUpperCase() === 'GET') {
    let ticket = req.query?.ticket;
    if (!ticket && req.url && req.url.includes('?')) {
      try {
        const parsed = new URL(req.url, 'http://localhost');
        ticket = parsed.searchParams.get('ticket');
      } catch (e) {}
    }
    if (verifyStreamTicket(ticket, secret)) {
      return true;
    }
  }

  return false;
}

function requireStreamAuth(req, res, next) {
  if (isTokenAuthorized(req)) {
    return next();
  }
  return res.status(401).json({
    success: false,
    message: 'Unauthorized: valid API token or stream ticket required',
    errorCode: 'UNAUTHORIZED_STREAM_OP'
  });
}

function rateLimitStreamWrites(req, res, next) {
  const ip = req.ip || req.socket?.remoteAddress || 'unknown';
  const now = Date.now();
  const entry = writeRateStore.get(ip);

  if (!entry || now >= entry.resetAt) {
    writeRateStore.set(ip, { count: 1, resetAt: now + WRITE_WINDOW_MS });
    return next();
  }

  if (entry.count >= WRITE_LIMIT_MAX) {
    return res.status(429).json({
      success: false,
      message: 'Too many stream write requests; please wait before retrying.',
      errorCode: 'RATE_LIMITED'
    });
  }

  entry.count += 1;
  return next();
}

module.exports = {
  isValidId,
  isSafeStreamUrl,
  issueStreamTicket,
  verifyStreamTicket,
  isTokenAuthorized,
  requireStreamAuth,
  rateLimitStreamWrites
};
