const { verifyAccessToken } = require('../auth');
const { validateAudioFrame, CODEC_PCM_S16LE_MONO } = require('./protocol');

const ALLOWED_ROLES = new Set(['mobile', 'desktop']);
const ALLOWED_SAMPLE_RATES = new Set([16000, 24000, 48000]);
const ALLOWED_PLATFORMS = new Set(['android', 'ios', 'linux', 'windows', 'macos', 'unknown']);
const DEVICE_ID_RE = /^[a-zA-Z0-9._:-]{1,128}$/;

function sanitizeMeta(value, fallback, maxLen = 80) {
  if (typeof value !== 'string') return fallback;
  const cleaned = value.replace(/[\x00-\x1F\x7F]/g, '').trim().slice(0, maxLen);
  return cleaned || fallback;
}

function sanitizePlatform(value, fallback) {
  const low = sanitizeMeta(value, fallback, 32).toLowerCase();
  return ALLOWED_PLATFORMS.has(low) ? low : fallback;
}

function getClientIp(socket) {
  const fwd = socket.handshake.headers['x-forwarded-for'];
  if (typeof fwd === 'string' && fwd.trim()) {
    const hops = fwd.split(',').map((s) => s.trim()).filter(Boolean);
    if (hops.length > 0) return hops[hops.length - 1];
  }
  return socket.handshake.address || 'unknown';
}

function getSocketBufferedAmount(socket) {
  try {
    const transportSocket = socket.conn?.transport?.socket;
    if (transportSocket && typeof transportSocket.bufferedAmount === 'number') {
      return transportSocket.bufferedAmount;
    }
  } catch {
    // Ignore transport inspection errors
  }
  return 0;
}

function makeFixedWindowCounter(windowMs, maxCount) {
  let windowStart = Date.now();
  let count = 0;
  return () => {
    const now = Date.now();
    if (now - windowStart >= windowMs) {
      windowStart = now;
      count = 0;
    }
    count += 1;
    return count <= maxCount;
  };
}

function attachSocketGateway({ io, db, config }) {
  const maxTotalSockets = config.maxTotalSockets || 100;
  const maxSocketsPerUser = config.maxSocketsPerUser || 10;
  const maxHandshakesPerIp = config.maxWsHandshakesPerIpPerMin || 30;
  const maxAudioFramesPerSec = config.maxAudioFramesPerSec || 120;
  const maxControlEventsPerSec = config.maxControlEventsPerSec || 20;
  const maxRateKeys = config.maxRateLimitKeys || 5000;

  // userId -> { activePublisherSocketId, streamConfig, devices: Map<socketId, Meta>, desktopSocketIds: Set<socketId> }
  const userRooms = new Map();
  let totalConnectedSockets = 0;

  // Bounded per-IP handshake rate limiter (stops unauthenticated WS flood DoS)
  const handshakeBuckets = new Map();
  const cleanupTimer = setInterval(() => {
    const now = Date.now();
    for (const [ip, entry] of handshakeBuckets) {
      if (entry.resetAt <= now) handshakeBuckets.delete(ip);
    }
  }, 60_000);
  cleanupTimer.unref();

  function allowHandshakeIp(ip) {
    const key = String(ip).slice(0, 128);
    const now = Date.now();
    let entry = handshakeBuckets.get(key);
    if (!entry || entry.resetAt <= now) {
      if (!entry && handshakeBuckets.size >= maxRateKeys) {
        const oldestKey = handshakeBuckets.keys().next().value;
        if (oldestKey !== undefined) handshakeBuckets.delete(oldestKey);
      }
      entry = { count: 0, resetAt: now + 60_000 };
      handshakeBuckets.set(key, entry);
    }
    entry.count += 1;
    return entry.count <= maxHandshakesPerIp;
  }

  function getOrCreateRoomState(userId) {
    let state = userRooms.get(userId);
    if (!state) {
      state = {
        activePublisherSocketId: null,
        streamConfig: null,
        devices: new Map(),
        desktopSocketIds: new Set(),
      };
      userRooms.set(userId, state);
    }
    return state;
  }

  function roomNameForUser(userId) {
    return `user:${userId}`;
  }

  function buildStatePayload(userId, state) {
    const desktops = [];
    const mobiles = [];
    const onlineByDeviceId = new Map();
    let publisher = null;

    if (state) {
      for (const [socketId, meta] of state.devices) {
        const isPub = socketId === state.activePublisherSocketId;
        onlineByDeviceId.set(meta.deviceId, { ...meta, streaming: isPub });
        if (meta.role === 'desktop') {
          desktops.push({
            socketId,
            deviceId: meta.deviceId,
            deviceName: meta.deviceName,
            platform: meta.platform,
          });
        } else if (meta.role === 'mobile') {
          mobiles.push({
            socketId,
            deviceId: meta.deviceId,
            deviceName: meta.deviceName,
            platform: meta.platform,
            streaming: isPub,
          });
        }
        if (isPub) {
          publisher = {
            socketId,
            deviceId: meta.deviceId,
            deviceName: meta.deviceName,
            platform: meta.platform,
            codec: state.streamConfig?.codec ?? CODEC_PCM_S16LE_MONO,
            sampleRate: state.streamConfig?.sampleRate ?? 16000,
            channels: state.streamConfig?.channels ?? 1,
            voiceProcessed: Boolean(state.streamConfig?.voiceProcessed),
          };
        }
      }
    }

    const registered = db.listDevices(userId);
    const allDevices = registered
      .filter((d) => !d.hidden || onlineByDeviceId.has(d.deviceId))
      .map((d) => {
        const live = onlineByDeviceId.get(d.deviceId);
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
      streaming: Boolean(publisher),
      publisher,
      desktops,
      desktopCount: desktops.length,
      mobiles,
      mobileCount: mobiles.length,
      allDevices,
    };
  }

  function broadcastState(userId) {
    const state = userRooms.get(userId);
    if (!state || state.devices.size === 0) return;
    io.to(roomNameForUser(userId)).emit('stream:state', buildStatePayload(userId, state));
  }

  // Hot-path optimization: iterate ONLY desktopSocketIds Set instead of scanning all devices
  function emitToDesktops(userId, event, payload, { checkBackpressure = false, requireMicAllowed = false } = {}) {
    const state = userRooms.get(userId);
    if (!state || state.desktopSocketIds.size === 0) return;

    for (const socketId of state.desktopSocketIds) {
      const meta = state.devices.get(socketId);
      if (requireMicAllowed && meta && meta.micAllowed === false) continue;

      const targetSocket = io.sockets.sockets.get(socketId);
      if (!targetSocket || !targetSocket.connected) continue;

      if (checkBackpressure) {
        const buffered = getSocketBufferedAmount(targetSocket);
        if (buffered > config.maxSocketBufferedBytes) {
          if (meta) meta.droppedFrames += 1;
          continue;
        }
      }
      targetSocket.emit(event, payload);
    }
  }

  function setDesktopMicAccess(userId, targetDeviceId, allowed) {
    const state = userRooms.get(userId);
    if (!state) return;
    const isAllowed = Boolean(allowed);
    for (const [socketId, meta] of state.devices) {
      if (meta.deviceId === targetDeviceId) {
        meta.micAllowed = isAllowed;
        const sock = io.sockets.sockets.get(socketId);
        if (sock && sock.connected) {
          sock.emit('mic:access', { deviceId: targetDeviceId, allowed: isAllowed });
        }
      }
    }
  }

  function kickBlockedDevice(userId, targetDeviceId) {
    const state = userRooms.get(userId);
    if (!state) return;

    const toDisconnect = [];
    for (const [socketId, meta] of state.devices) {
      if (meta.deviceId === targetDeviceId) {
        toDisconnect.push(socketId);
      }
    }

    for (const socketId of toDisconnect) {
      const sock = io.sockets.sockets.get(socketId);
      if (state.devices.delete(socketId)) {
        totalConnectedSockets = Math.max(0, totalConnectedSockets - 1);
      }
      state.desktopSocketIds.delete(socketId);
      if (state.activePublisherSocketId === socketId) {
        state.activePublisherSocketId = null;
        state.streamConfig = null;
        emitToDesktops(userId, 'stream:stop', {
          publisherSocketId: socketId,
          reason: 'blocked',
        });
      }
      if (sock) {
        sock.emit('device:blocked', {
          deviceId: targetDeviceId,
          message: 'This device has been blocked from your account.',
        });
        sock.disconnect(true);
      }
    }

    if (state.devices.size === 0) {
      userRooms.delete(userId);
    }
  }

  function getOnlineDevicesForUser(userId) {
    const state = userRooms.get(userId);
    if (!state) return [];
    const list = [];
    for (const [socketId, meta] of state.devices) {
      list.push({
        socketId,
        deviceId: meta.deviceId,
        deviceName: meta.deviceName,
        platform: meta.platform,
        role: meta.role,
        streaming: socketId === state.activePublisherSocketId,
        droppedFrames: meta.droppedFrames,
      });
    }
    return list;
  }

  function getStats() {
    let totalSockets = 0;
    let activeStreams = 0;
    for (const state of userRooms.values()) {
      totalSockets += state.devices.size;
      if (state.activePublisherSocketId) activeStreams += 1;
    }
    return {
      activeUsers: userRooms.size,
      connectedSockets: totalSockets,
      activeStreams,
    };
  }

  // Strict handshake gate: IP rate limit, global cap, JWT verification, pinned deviceId, block check
  io.use((socket, next) => {
    const ip = getClientIp(socket);
    if (!allowHandshakeIp(ip)) {
      const err = new Error('RATE_LIMITED');
      err.data = { code: 'RATE_LIMITED', message: 'Too many connection attempts. Please wait.' };
      return next(err);
    }
    if (totalConnectedSockets >= maxTotalSockets) {
      const err = new Error('SERVER_BUSY');
      err.data = { code: 'SERVER_BUSY', message: 'Server connection limit reached.' };
      return next(err);
    }

    const auth = socket.handshake.auth && typeof socket.handshake.auth === 'object' ? socket.handshake.auth : {};
    const hdrAuth = typeof socket.handshake.headers.authorization === 'string' ? socket.handshake.headers.authorization : '';
    const token = typeof auth.token === 'string' && auth.token
      ? auth.token
      : hdrAuth.replace(/^Bearer\s+/i, '').trim();
    const role = sanitizeMeta(auth.role, '', 16).toLowerCase();

    if (!ALLOWED_ROLES.has(role)) {
      const err = new Error('INVALID_ROLE');
      err.data = { code: 'INVALID_ROLE', message: 'role must be mobile or desktop' };
      return next(err);
    }

    try {
      const payload = verifyAccessToken(token, config.jwtSecret);
      const user = db.findUserById(payload.sub);
      if (!user) {
        const err = new Error('UNAUTHORIZED');
        err.data = { code: 'UNAUTHORIZED', message: 'User not found' };
        return next(err);
      }

      // Strictly pin deviceId to the signed JWT claim so a blocked device cannot spoof auth.deviceId!
      const claimedDeviceId = typeof payload.deviceId === 'string' ? payload.deviceId.trim() : '';
      const clientDeviceId = typeof auth.deviceId === 'string' ? auth.deviceId.trim() : '';
      if (claimedDeviceId && !DEVICE_ID_RE.test(claimedDeviceId)) {
        const err = new Error('UNAUTHORIZED');
        err.data = { code: 'UNAUTHORIZED', message: 'Invalid token device claim.' };
        return next(err);
      }
      if (claimedDeviceId && clientDeviceId && clientDeviceId !== claimedDeviceId) {
        const err = new Error('DEVICE_MISMATCH');
        err.data = { code: 'DEVICE_MISMATCH', message: 'Device identity mismatch with token.' };
        return next(err);
      }

      const deviceId = claimedDeviceId || (DEVICE_ID_RE.test(clientDeviceId) ? clientDeviceId : socket.id);
      if (db.isDeviceBlocked(user.id, deviceId)) {
        const err = new Error('DEVICE_BLOCKED');
        err.data = { code: 'DEVICE_BLOCKED', message: 'This device has been blocked from your account.' };
        return next(err);
      }

      // Enforce per-user concurrent socket limit (excluding same-deviceId replacement)
      const existingRoom = userRooms.get(user.id);
      if (existingRoom) {
        let otherDeviceSockets = 0;
        for (const meta of existingRoom.devices.values()) {
          if (meta.deviceId !== deviceId) otherDeviceSockets += 1;
        }
        if (otherDeviceSockets >= maxSocketsPerUser) {
          const err = new Error('SOCKET_LIMIT_REACHED');
          err.data = { code: 'SOCKET_LIMIT_REACHED', message: 'Too many active connections for this account.' };
          return next(err);
        }
      }

      socket.data.user = user;
      socket.data.role = role;
      socket.data.deviceId = deviceId;
      socket.data.deviceName = sanitizeMeta(
        auth.deviceName,
        role === 'mobile' ? 'Mobile Device' : 'Desktop PC',
        80,
      );
      socket.data.platform = sanitizePlatform(auth.platform, role === 'mobile' ? 'android' : 'linux');
      return next();
    } catch (err) {
      const authErr = new Error(err.code || 'UNAUTHORIZED');
      authErr.data = { code: err.code || 'UNAUTHORIZED', message: err.message };
      return next(authErr);
    }
  });

  io.on('connection', (socket) => {
    const { user, role, deviceId, deviceName, platform } = socket.data;
    const room = roomNameForUser(user.id);
    const state = getOrCreateRoomState(user.id);

    try {
      const rawTcp = socket.conn?.transport?.socket?._socket || socket.request?.socket;
      if (rawTcp && typeof rawTcp.setNoDelay === 'function') {
        rawTcp.setNoDelay(true);
      }
    } catch {
      // Ignore
    }

    socket.join(room);

    // Replace any stale/half-open socket from the exact same deviceId immediately
    const staleSocketIds = [];
    for (const [existingSocketId, meta] of state.devices) {
      if (existingSocketId !== socket.id && meta.deviceId === deviceId) {
        staleSocketIds.push(existingSocketId);
      }
    }
    for (const staleId of staleSocketIds) {
      if (state.devices.delete(staleId)) {
        totalConnectedSockets = Math.max(0, totalConnectedSockets - 1);
      }
      state.desktopSocketIds.delete(staleId);
      if (state.activePublisherSocketId === staleId) {
        state.activePublisherSocketId = null;
        state.streamConfig = null;
      }
      const staleSock = io.sockets.sockets.get(staleId);
      if (staleSock) {
        staleSock.disconnect(true);
      }
    }

    const micAllowed = role === 'desktop' ? db.isDeviceMicAllowed(user.id, deviceId) : true;
    state.devices.set(socket.id, {
      deviceId,
      deviceName,
      platform,
      role,
      micAllowed,
      connectedAt: Date.now(),
      droppedFrames: 0,
    });
    totalConnectedSockets += 1;
    if (role === 'desktop') {
      state.desktopSocketIds.add(socket.id);
    }

    try {
      db.upsertDevice({ userId: user.id, deviceId, deviceName, platform, role });
    } catch (err) {
      state.devices.delete(socket.id);
      state.desktopSocketIds.delete(socket.id);
      totalConnectedSockets = Math.max(0, totalConnectedSockets - 1);
      socket.emit('stream:error', { code: err.code || 'DEVICE_ERROR', message: err.message });
      socket.disconnect(true);
      return;
    }

    if (role === 'desktop') {
      socket.emit('mic:access', { deviceId, allowed: micAllowed });
    }

    console.log(`[ws] + ${role} connected | user=${user.email} device="${deviceName}" (${platform}) socket=${socket.id}`);
    broadcastState(user.id);

    const allowControl = makeFixedWindowCounter(1000, maxControlEventsPerSec);
    const allowAudio = makeFixedWindowCounter(1000, maxAudioFramesPerSec);

    socket.on('ping:rtt', (payload) => {
      if (!allowControl()) return;
      const clientTimeMs = payload && typeof payload.clientTimeMs === 'number' ? payload.clientTimeMs : Date.now();
      socket.emit('pong:rtt', {
        clientTimeMs,
        serverTimeMs: Date.now(),
      });
    });

    socket.on('stream:start', (payload = {}) => {
      if (!allowControl()) return;
      if (role !== 'mobile') {
        socket.emit('stream:error', { code: 'FORBIDDEN', message: 'Only mobile devices can publish audio.' });
        return;
      }

      const safePayload = payload && typeof payload === 'object' ? payload : {};
      const sampleRate = ALLOWED_SAMPLE_RATES.has(safePayload.sampleRate) ? safePayload.sampleRate : 16000;
      const codec = safePayload.codec === 2 ? 2 : CODEC_PCM_S16LE_MONO;
      const channels = 1;
      const voiceProcessed = Boolean(safePayload.voiceProcessed);

      const prevId = state.activePublisherSocketId;
      if (prevId && prevId !== socket.id) {
        const prevSocket = io.sockets.sockets.get(prevId);
        if (prevSocket && prevSocket.connected) {
          prevSocket.emit('publisher:takeover', {
            newDeviceName: deviceName,
            newDeviceId: deviceId,
          });
        }
      }

      state.activePublisherSocketId = socket.id;
      state.streamConfig = { codec, sampleRate, channels, voiceProcessed };

      console.log(`[ws] stream:start | user=${user.email} publisher="${deviceName}" ${sampleRate}Hz mono`);
      emitToDesktops(user.id, 'stream:start', {
        publisherSocketId: socket.id,
        deviceId,
        deviceName,
        platform,
        codec,
        sampleRate,
        channels,
        voiceProcessed,
      });
      broadcastState(user.id);
    });

    socket.on('stream:stop', (payload = {}) => {
      if (!allowControl()) return;
      if (role !== 'mobile') return;
      if (state.activePublisherSocketId !== socket.id) return;

      const safePayload = payload && typeof payload === 'object' ? payload : {};
      const reason = sanitizeMeta(safePayload.reason, 'user', 32);
      state.activePublisherSocketId = null;
      state.streamConfig = null;

      console.log(`[ws] stream:stop | user=${user.email} publisher="${deviceName}" reason=${reason}`);
      emitToDesktops(user.id, 'stream:stop', {
        publisherSocketId: socket.id,
        reason,
      });
      broadcastState(user.id);
    });

    socket.on('audio:frame', (raw) => {
      if (role !== 'mobile') return;
      if (state.activePublisherSocketId !== socket.id) return;
      if (!allowAudio()) return;

      const parsed = validateAudioFrame(raw);
      if (!parsed.ok) return;

      emitToDesktops(user.id, 'audio:frame', parsed.buffer, { checkBackpressure: true, requireMicAllowed: true });
    });

    socket.on('disconnect', (reason) => {
      const roomState = userRooms.get(user.id);
      if (!roomState) return;
      if (!roomState.devices.delete(socket.id)) return;
      totalConnectedSockets = Math.max(0, totalConnectedSockets - 1);

      console.log(`[ws] - ${role} disconnected | user=${user.email} device="${deviceName}" reason=${reason}`);
      roomState.desktopSocketIds.delete(socket.id);
      if (roomState.activePublisherSocketId === socket.id) {
        roomState.activePublisherSocketId = null;
        roomState.streamConfig = null;
        emitToDesktops(user.id, 'stream:stop', {
          publisherSocketId: socket.id,
          reason: 'disconnect',
        });
      }

      if (roomState.devices.size === 0) {
        userRooms.delete(user.id);
      } else {
        broadcastState(user.id);
      }
    });
  });

  return {
    getOnlineDevicesForUser,
    kickBlockedDevice,
    setDesktopMicAccess,
    broadcastState,
    getStats,
  };
}

module.exports = { attachSocketGateway };
