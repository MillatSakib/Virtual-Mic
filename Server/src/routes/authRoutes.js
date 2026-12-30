const express = require('express');
const {
  hashPasswordAsync,
  verifyPasswordAsync,
  verifyDummyPasswordAsync,
  signAccessToken,
  verifyAccessToken,
  generateRefreshToken,
  hashToken,
} = require('../auth');

const DEVICE_ID_RE = /^[a-zA-Z0-9._:-]{1,128}$/;
const ALLOWED_PLATFORMS = new Set(['android', 'ios', 'linux', 'windows', 'macos', 'unknown']);
const MAX_REFRESH_TOKEN_LEN = 256;

function stripControlChars(str) {
  return str.replace(/[\x00-\x1F\x7F]/g, '').trim();
}

function sanitizeString(value, maxLen = 100) {
  if (typeof value !== 'string') return '';
  return stripControlChars(value).slice(0, maxLen);
}

function sanitizeDeviceId(value) {
  if (typeof value !== 'string') return '';
  const trimmed = value.trim();
  if (!DEVICE_ID_RE.test(trimmed)) return '';
  return trimmed;
}

function sanitizePlatform(value) {
  if (typeof value !== 'string') return 'unknown';
  const low = stripControlChars(value).toLowerCase().slice(0, 32);
  return ALLOWED_PLATFORMS.has(low) ? low : 'unknown';
}

function isValidEmail(email) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) && email.length <= 254;
}

function isPlainObject(val) {
  return Boolean(val) && typeof val === 'object' && !Array.isArray(val);
}

function createRateLimiter(windowMs, maxRequests, maxKeys = 5000, keyFn = null) {
  const buckets = new Map();
  const cleanup = setInterval(() => {
    const now = Date.now();
    for (const [k, entry] of buckets) {
      if (entry.resetAt <= now) buckets.delete(k);
    }
  }, Math.max(windowMs, 30_000));
  cleanup.unref();

  return (req, res, next) => {
    const rawKey = keyFn ? keyFn(req) : (req.ip || req.socket.remoteAddress || 'unknown');
    const key = String(rawKey).slice(0, 128);
    const now = Date.now();
    let entry = buckets.get(key);
    if (!entry || entry.resetAt <= now) {
      if (!entry && buckets.size >= maxKeys) {
        // Evict oldest insertion entry so Map memory stays strictly bounded
        const oldestKey = buckets.keys().next().value;
        if (oldestKey !== undefined) buckets.delete(oldestKey);
      }
      entry = { count: 0, resetAt: now + windowMs };
      buckets.set(key, entry);
    }
    entry.count += 1;
    if (entry.count > maxRequests) {
      return res.status(429).json({
        error: 'RATE_LIMITED',
        message: 'Too many requests. Please wait a moment and try again.',
      });
    }
    return next();
  };
}

function createAuthRouter({ db, config, getOnlineDevicesForUser, kickBlockedDevice, setDesktopMicAccess, broadcastUserState }) {
  const router = express.Router();
  const maxKeys = config.maxRateLimitKeys || 5000;
  const authRateLimit = createRateLimiter(config.authRateLimitWindowMs, config.authRateLimitMax, maxKeys);
  const apiRateLimit = createRateLimiter(
    config.apiRateLimitWindowMs || 60_000,
    config.apiRateLimitMax || 180,
    maxKeys,
    (req) => (req.user ? `u:${req.user.id}` : `ip:${req.ip || req.socket.remoteAddress || 'unknown'}`),
  );

  function requireJsonObject(req, res, next) {
    if (!isPlainObject(req.body)) {
      return res.status(400).json({ error: 'INVALID_BODY', message: 'Request body must be a JSON object.' });
    }
    return next();
  }

  function issueTokens({ user, deviceId, deviceName, platform }) {
    const safeDeviceId = sanitizeDeviceId(deviceId) || 'unknown-device';
    const safeDeviceName = sanitizeString(deviceName, 80) || 'Unnamed Device';
    const safePlatform = sanitizePlatform(platform);
    const role = (safePlatform === 'android' || safePlatform === 'ios') ? 'mobile' : 'desktop';

    db.upsertDevice({
      userId: user.id,
      deviceId: safeDeviceId,
      deviceName: safeDeviceName,
      platform: safePlatform,
      role,
    });

    const accessToken = signAccessToken(
      {
        sub: user.id,
        email: user.email,
        displayName: user.displayName,
        deviceId: safeDeviceId,
      },
      config.jwtSecret,
      config.jwtAccessTtlSec,
    );

    const refreshToken = generateRefreshToken();
    db.storeRefreshToken({
      tokenHash: hashToken(refreshToken),
      userId: user.id,
      deviceId: safeDeviceId,
      deviceName: safeDeviceName,
      platform: safePlatform,
      expiresAt: Date.now() + config.refreshTokenTtlSec * 1000,
    });

    return {
      accessToken,
      refreshToken,
      expiresInSec: config.jwtAccessTtlSec,
      user: {
        id: user.id,
        email: user.email,
        displayName: user.displayName,
      },
    };
  }

  function requireAuth(req, res, next) {
    const authHeader = req.headers.authorization || '';
    const match = typeof authHeader === 'string' ? authHeader.match(/^Bearer\s+(\S+)$/i) : null;
    if (!match) {
      return res.status(401).json({ error: 'UNAUTHORIZED', message: 'Missing Bearer token' });
    }
    try {
      const payload = verifyAccessToken(match[1], config.jwtSecret);
      const user = db.findUserById(payload.sub);
      if (!user) {
        return res.status(401).json({ error: 'UNAUTHORIZED', message: 'User no longer exists' });
      }
      // Enforce immediate revocation on blocked devices even before accessToken expires!
      if (payload.deviceId && db.isDeviceBlocked(user.id, payload.deviceId)) {
        return res.status(403).json({
          error: 'DEVICE_BLOCKED',
          message: 'This device has been blocked from this account.',
        });
      }
      req.user = user;
      req.tokenPayload = payload;
      return next();
    } catch (err) {
      return res.status(401).json({
        error: err.code || 'UNAUTHORIZED',
        message: err.message || 'Invalid token',
      });
    }
  }

  function handleStoreError(res, err) {
    if (err.code === 'USER_LIMIT_REACHED' || err.code === 'DEVICE_LIMIT_REACHED') {
      return res.status(429).json({ error: err.code, message: err.message });
    }
    if (err.code === 'INVALID_DEVICE') {
      return res.status(400).json({ error: err.code, message: err.message });
    }
    if (err.code === 'EMAIL_EXISTS') {
      return res.status(409).json({ error: err.code, message: err.message });
    }
    if (err.code === 'SERVER_BUSY') {
      return res.status(503).json({ error: err.code, message: err.message });
    }
    throw err;
  }

  router.post('/auth/register', authRateLimit, requireJsonObject, async (req, res, next) => {
    try {
      const email = sanitizeString(req.body.email, 254).toLowerCase();
      const password = typeof req.body.password === 'string' ? req.body.password : '';
      const displayName = sanitizeString(req.body.displayName, 80) || email.split('@')[0] || 'User';

      if (typeof req.body.deviceId === 'string' && req.body.deviceId.trim() && !sanitizeDeviceId(req.body.deviceId)) {
        return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Invalid deviceId format.' });
      }
      if (!isValidEmail(email)) {
        return res.status(400).json({ error: 'INVALID_EMAIL', message: 'Please provide a valid email address.' });
      }
      if (password.length < 6 || password.length > 128) {
        return res.status(400).json({
          error: 'INVALID_PASSWORD',
          message: 'Password must be between 6 and 128 characters.',
        });
      }

      const existing = db.findUserByEmail(email);
      if (existing) {
        return res.status(409).json({ error: 'EMAIL_EXISTS', message: 'An account with this email already exists.' });
      }

      const passwordHash = await hashPasswordAsync(password);
      const user = db.createUser({ email, displayName, passwordHash });
      const session = issueTokens({
        user,
        deviceId: req.body.deviceId,
        deviceName: req.body.deviceName,
        platform: req.body.platform,
      });
      return res.status(201).json(session);
    } catch (err) {
      if (err && err.code) return handleStoreError(res, err);
      return next(err);
    }
  });

  router.post('/auth/login', authRateLimit, requireJsonObject, async (req, res, next) => {
    try {
      const email = sanitizeString(req.body.email, 254).toLowerCase();
      const password = typeof req.body.password === 'string' ? req.body.password : '';

      if (typeof req.body.deviceId === 'string' && req.body.deviceId.trim() && !sanitizeDeviceId(req.body.deviceId)) {
        return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Invalid deviceId format.' });
      }
      if (!isValidEmail(email) || !password || password.length > 128) {
        return res.status(400).json({ error: 'INVALID_CREDENTIALS', message: 'Email and password are required.' });
      }

      const user = db.findUserByEmail(email);
      if (!user) {
        // Constant-time dummy verification closes email-enumeration timing side-channel
        await verifyDummyPasswordAsync(password);
        return res.status(401).json({ error: 'INVALID_CREDENTIALS', message: 'Invalid email or password.' });
      }
      const passwordOk = await verifyPasswordAsync(password, user.passwordHash);
      if (!passwordOk) {
        return res.status(401).json({ error: 'INVALID_CREDENTIALS', message: 'Invalid email or password.' });
      }

      const reqDeviceId = sanitizeDeviceId(req.body.deviceId);
      if (reqDeviceId && db.isDeviceBlocked(user.id, reqDeviceId)) {
        return res.status(403).json({
          error: 'DEVICE_BLOCKED',
          message: 'This device has been blocked from this account. Unblock it from another device.',
        });
      }

      const session = issueTokens({
        user,
        deviceId: reqDeviceId || 'unknown-device',
        deviceName: req.body.deviceName,
        platform: req.body.platform,
      });
      return res.json(session);
    } catch (err) {
      if (err && err.code) return handleStoreError(res, err);
      return next(err);
    }
  });

  router.post('/auth/refresh', authRateLimit, requireJsonObject, (req, res, next) => {
    try {
      const refreshToken = typeof req.body.refreshToken === 'string' ? req.body.refreshToken.trim() : '';
      if (!refreshToken || refreshToken.length > MAX_REFRESH_TOKEN_LEN) {
        return res.status(400).json({ error: 'MISSING_REFRESH_TOKEN', message: 'Valid refreshToken is required.' });
      }

      const tokenHash = hashToken(refreshToken);
      const stored = db.findRefreshToken(tokenHash);
      if (!stored || stored.revoked || stored.expiresAt <= Date.now()) {
        return res.status(401).json({ error: 'REFRESH_INVALID', message: 'Session expired. Please sign in again.' });
      }

      const user = db.findUserById(stored.userId);
      if (!user) {
        db.revokeRefreshToken(tokenHash);
        return res.status(401).json({ error: 'REFRESH_INVALID', message: 'User not found.' });
      }

      // Strictly pin identity to stored.deviceId (never trust client-supplied deviceId during refresh!)
      if (db.isDeviceBlocked(user.id, stored.deviceId)) {
        db.revokeRefreshToken(tokenHash);
        return res.status(403).json({
          error: 'DEVICE_BLOCKED',
          message: 'This device has been blocked from this account.',
        });
      }

      db.revokeRefreshToken(tokenHash);
      const session = issueTokens({
        user,
        deviceId: stored.deviceId,
        deviceName: sanitizeString(req.body.deviceName, 80) || stored.deviceName,
        platform: stored.platform,
      });
      return res.json(session);
    } catch (err) {
      if (err && err.code) return handleStoreError(res, err);
      return next(err);
    }
  });

  router.post('/auth/logout', authRateLimit, requireJsonObject, (req, res) => {
    const refreshToken = typeof req.body.refreshToken === 'string' ? req.body.refreshToken.trim() : '';
    if (refreshToken && refreshToken.length <= MAX_REFRESH_TOKEN_LEN) {
      db.revokeRefreshToken(hashToken(refreshToken));
    }
    return res.json({ ok: true });
  });

  function buildPresenceSummary(userId) {
    const online = getOnlineDevicesForUser ? getOnlineDevicesForUser(userId) : [];
    const registered = db.listDevices(userId);
    const onlineById = new Map();
    for (const d of online) {
      onlineById.set(d.deviceId, d);
    }

    const desktops = online.filter((d) => d.role === 'desktop');
    const mobiles = online.filter((d) => d.role === 'mobile');
    const publisher = mobiles.find((d) => d.streaming) || null;
    const visibleRegistered = registered.filter((d) => !d.hidden || onlineById.has(d.deviceId));
    const allDevices = visibleRegistered.map((d) => {
      const live = onlineById.get(d.deviceId);
      return {
        deviceId: d.deviceId,
        deviceName: live ? live.deviceName : d.deviceName,
        platform: live ? live.platform : d.platform,
        role: live ? live.role : d.role,
        blocked: Boolean(d.blocked),
        micAllowed: d.micAllowed !== false,
        online: Boolean(live),
        streaming: Boolean(live && live.streaming),
        lastSeenAt: d.lastSeenAt,
      };
    });

    return {
      devices: visibleRegistered,
      onlineDevices: online,
      allDevices,
      desktops,
      desktopCount: desktops.length,
      mobiles,
      mobileCount: mobiles.length,
      streaming: Boolean(publisher),
      publisher,
    };
  }

  router.get('/me', requireAuth, apiRateLimit, (req, res) => {
    return res.json({ user: req.user, ...buildPresenceSummary(req.user.id) });
  });

  router.get('/devices', requireAuth, apiRateLimit, (req, res) => {
    return res.json(buildPresenceSummary(req.user.id));
  });

  router.post('/devices/block', requireAuth, apiRateLimit, requireJsonObject, (req, res) => {
    const targetDeviceId = sanitizeDeviceId(req.body.deviceId);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Valid deviceId is required.' });
    }
    if (req.tokenPayload?.deviceId && targetDeviceId === req.tokenPayload.deviceId) {
      return res.status(400).json({
        error: 'CANNOT_BLOCK_SELF',
        message: 'You cannot block the device you are currently using.',
      });
    }
    const updated = db.setDeviceBlocked(req.user.id, targetDeviceId, true);
    if (!updated) {
      return res.status(404).json({ error: 'DEVICE_NOT_FOUND', message: 'Device not found.' });
    }
    if (kickBlockedDevice) {
      kickBlockedDevice(req.user.id, targetDeviceId);
    }
    if (broadcastUserState) {
      broadcastUserState(req.user.id);
    }
    return res.json({ ok: true, device: updated, ...buildPresenceSummary(req.user.id) });
  });

  router.post('/devices/unblock', requireAuth, apiRateLimit, requireJsonObject, (req, res) => {
    const targetDeviceId = sanitizeDeviceId(req.body.deviceId);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Valid deviceId is required.' });
    }
    const updated = db.setDeviceBlocked(req.user.id, targetDeviceId, false);
    if (!updated) {
      return res.status(404).json({ error: 'DEVICE_NOT_FOUND', message: 'Device not found.' });
    }
    if (broadcastUserState) {
      broadcastUserState(req.user.id);
    }
    return res.json({ ok: true, device: updated, ...buildPresenceSummary(req.user.id) });
  });

  router.post('/devices/mic-access', requireAuth, apiRateLimit, requireJsonObject, (req, res) => {
    const targetDeviceId = sanitizeDeviceId(req.body.deviceId);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Valid deviceId is required.' });
    }
    if (typeof req.body.allowed !== 'boolean') {
      return res.status(400).json({ error: 'INVALID_INPUT', message: 'allowed must be a boolean.' });
    }
    const allowed = req.body.allowed;
    const updated = db.setDeviceMicAllowed(req.user.id, targetDeviceId, allowed);
    if (!updated) {
      return res.status(404).json({ error: 'DEVICE_NOT_FOUND', message: 'Device not found.' });
    }
    if (setDesktopMicAccess) {
      setDesktopMicAccess(req.user.id, targetDeviceId, allowed);
    }
    if (broadcastUserState) {
      broadcastUserState(req.user.id);
    }
    return res.json({ ok: true, device: updated, ...buildPresenceSummary(req.user.id) });
  });

  router.post('/devices/remove', requireAuth, apiRateLimit, requireJsonObject, (req, res) => {
    const targetDeviceId = sanitizeDeviceId(req.body.deviceId);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'Valid deviceId is required.' });
    }
    if (req.tokenPayload?.deviceId && targetDeviceId === req.tokenPayload.deviceId) {
      return res.status(400).json({
        error: 'CANNOT_REMOVE_SELF',
        message: 'You cannot remove the device you are currently using.',
      });
    }
    const online = getOnlineDevicesForUser ? getOnlineDevicesForUser(req.user.id) : [];
    if (online.some((d) => d.deviceId === targetDeviceId)) {
      return res.status(409).json({
        error: 'DEVICE_ONLINE',
        message: 'This device is currently online. Only offline devices can be removed from the list.',
      });
    }
    const updated = db.setDeviceHidden(req.user.id, targetDeviceId, true);
    if (!updated) {
      return res.status(404).json({ error: 'DEVICE_NOT_FOUND', message: 'Device not found.' });
    }
    if (broadcastUserState) {
      broadcastUserState(req.user.id);
    }
    return res.json({ ok: true, device: updated, ...buildPresenceSummary(req.user.id) });
  });

  return { router, createRateLimiter };
}

module.exports = { createAuthRouter, createRateLimiter };
