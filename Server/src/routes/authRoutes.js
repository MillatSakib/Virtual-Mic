const express = require('express');
const {
  hashPassword,
  verifyPassword,
  signAccessToken,
  verifyAccessToken,
  generateRefreshToken,
  hashToken,
} = require('../auth');

function sanitizeString(value, maxLen = 100) {
  if (typeof value !== 'string') return '';
  return value.trim().slice(0, maxLen);
}

function isValidEmail(email) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) && email.length <= 254;
}

function createRateLimiter(windowMs, maxRequests) {
  const buckets = new Map();
  const cleanup = setInterval(() => {
    const now = Date.now();
    for (const [ip, entry] of buckets) {
      if (entry.resetAt <= now) buckets.delete(ip);
    }
  }, Math.max(windowMs, 30_000));
  cleanup.unref();

  return (req, res, next) => {
    const ip = req.ip || req.socket.remoteAddress || 'unknown';
    const now = Date.now();
    let entry = buckets.get(ip);
    if (!entry || entry.resetAt <= now) {
      entry = { count: 0, resetAt: now + windowMs };
      buckets.set(ip, entry);
    }
    entry.count += 1;
    if (entry.count > maxRequests) {
      return res.status(429).json({
        error: 'RATE_LIMITED',
        message: 'Too many auth requests. Please wait a moment and try again.',
      });
    }
    return next();
  };
}

function createAuthRouter({ db, config, getOnlineDevicesForUser, kickBlockedDevice, setDesktopMicAccess, broadcastUserState }) {
  const router = express.Router();
  const rateLimit = createRateLimiter(config.authRateLimitWindowMs, config.authRateLimitMax);

  function issueTokens({ user, deviceId, deviceName, platform }) {
    const safeDeviceId = sanitizeString(deviceId, 128) || 'unknown-device';
    const safeDeviceName = sanitizeString(deviceName, 80) || 'Unnamed Device';
    const safePlatform = sanitizeString(platform, 32).toLowerCase() || 'unknown';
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
    const match = authHeader.match(/^Bearer\s+(.+)$/i);
    if (!match) {
      return res.status(401).json({ error: 'UNAUTHORIZED', message: 'Missing Bearer token' });
    }
    try {
      const payload = verifyAccessToken(match[1].trim(), config.jwtSecret);
      const user = db.findUserById(payload.sub);
      if (!user) {
        return res.status(401).json({ error: 'UNAUTHORIZED', message: 'User no longer exists' });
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

  router.post('/auth/register', rateLimit, (req, res) => {
    const email = sanitizeString(req.body?.email, 254).toLowerCase();
    const password = typeof req.body?.password === 'string' ? req.body.password : '';
    const displayName = sanitizeString(req.body?.displayName, 80) || email.split('@')[0] || 'User';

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

    const passwordHash = hashPassword(password);
    const user = db.createUser({ email, displayName, passwordHash });
    const session = issueTokens({
      user,
      deviceId: req.body?.deviceId,
      deviceName: req.body?.deviceName,
      platform: req.body?.platform,
    });
    return res.status(201).json(session);
  });

  router.post('/auth/login', rateLimit, (req, res) => {
    const email = sanitizeString(req.body?.email, 254).toLowerCase();
    const password = typeof req.body?.password === 'string' ? req.body.password : '';

    if (!isValidEmail(email) || !password) {
      return res.status(400).json({ error: 'INVALID_CREDENTIALS', message: 'Email and password are required.' });
    }

    const user = db.findUserByEmail(email);
    if (!user || !verifyPassword(password, user.passwordHash)) {
      return res.status(401).json({ error: 'INVALID_CREDENTIALS', message: 'Invalid email or password.' });
    }

    const reqDeviceId = sanitizeString(req.body?.deviceId, 128);
    if (reqDeviceId && db.isDeviceBlocked(user.id, reqDeviceId)) {
      return res.status(403).json({
        error: 'DEVICE_BLOCKED',
        message: 'This device has been blocked from this account. Unblock it from another device.',
      });
    }

    const session = issueTokens({
      user,
      deviceId: req.body?.deviceId,
      deviceName: req.body?.deviceName,
      platform: req.body?.platform,
    });
    return res.json(session);
  });

  router.post('/auth/refresh', rateLimit, (req, res) => {
    const refreshToken = typeof req.body?.refreshToken === 'string' ? req.body.refreshToken.trim() : '';
    if (!refreshToken) {
      return res.status(400).json({ error: 'MISSING_REFRESH_TOKEN', message: 'refreshToken is required.' });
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

    if (db.isDeviceBlocked(user.id, stored.deviceId)) {
      db.revokeRefreshToken(tokenHash);
      return res.status(403).json({
        error: 'DEVICE_BLOCKED',
        message: 'This device has been blocked from this account.',
      });
    }

    // Rotate refresh token so stolen tokens cannot be reused
    db.revokeRefreshToken(tokenHash);
    const session = issueTokens({
      user,
      deviceId: sanitizeString(req.body?.deviceId, 128) || stored.deviceId,
      deviceName: sanitizeString(req.body?.deviceName, 80) || stored.deviceName,
      platform: sanitizeString(req.body?.platform, 32) || stored.platform,
    });
    return res.json(session);
  });

  router.post('/auth/logout', (req, res) => {
    const refreshToken = typeof req.body?.refreshToken === 'string' ? req.body.refreshToken.trim() : '';
    if (refreshToken) {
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

  router.get('/me', requireAuth, (req, res) => {
    return res.json({ user: req.user, ...buildPresenceSummary(req.user.id) });
  });

  router.get('/devices', requireAuth, (req, res) => {
    return res.json(buildPresenceSummary(req.user.id));
  });

  router.post('/devices/block', requireAuth, (req, res) => {
    const targetDeviceId = sanitizeString(req.body?.deviceId, 128);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'deviceId is required.' });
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

  router.post('/devices/unblock', requireAuth, (req, res) => {
    const targetDeviceId = sanitizeString(req.body?.deviceId, 128);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'deviceId is required.' });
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

  router.post('/devices/mic-access', requireAuth, (req, res) => {
    const targetDeviceId = sanitizeString(req.body?.deviceId, 128);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'deviceId is required.' });
    }
    const allowed = Boolean(req.body?.allowed);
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

  router.post('/devices/remove', requireAuth, (req, res) => {
    const targetDeviceId = sanitizeString(req.body?.deviceId, 128);
    if (!targetDeviceId) {
      return res.status(400).json({ error: 'INVALID_DEVICE', message: 'deviceId is required.' });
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

  return router;
}

module.exports = { createAuthRouter };
