const { verifyAccessToken } = require('../auth');
const { validateAudioFrame, CODEC_PCM_S16LE_MONO } = require('./protocol');

const ALLOWED_ROLES = new Set(['mobile', 'desktop']);
const ALLOWED_SAMPLE_RATES = new Set([16000, 24000, 48000]);

function sanitizeMeta(value, fallback, maxLen = 80) {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim().slice(0, maxLen);
  return trimmed || fallback;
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

function attachSocketGateway({ io, db, config }) {
  // userId -> { activePublisherSocketId, streamConfig, devices: Map<socketId, Meta>, desktopSocketIds: Set<socketId> }
  const userRooms = new Map();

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
      state.devices.delete(socketId);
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

  // Authenticate every socket strictly from the verified JWT handshake + block check
  io.use((socket, next) => {
    const auth = socket.handshake.auth || {};
    const token = auth.token || (socket.handshake.headers.authorization || '').replace(/^Bearer\s+/i, '');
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

      const deviceId = sanitizeMeta(auth.deviceId, socket.id, 128);
      if (db.isDeviceBlocked(user.id, deviceId)) {
        const err = new Error('DEVICE_BLOCKED');
        err.data = { code: 'DEVICE_BLOCKED', message: 'This device has been blocked from your account.' };
        return next(err);
      }

      socket.data.user = user;
      socket.data.role = role;
      socket.data.deviceId = deviceId;
      socket.data.deviceName = sanitizeMeta(
        auth.deviceName,
        role === 'mobile' ? 'Mobile Device' : 'Desktop PC',
        80,
      );
      socket.data.platform = sanitizeMeta(auth.platform, role === 'mobile' ? 'android' : 'linux', 32).toLowerCase();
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
    // (prevents ghost duplicates during Wi-Fi <-> Mobile Data or VPN switches).
    const staleSocketIds = [];
    for (const [existingSocketId, meta] of state.devices) {
      if (existingSocketId !== socket.id && meta.deviceId === deviceId) {
        staleSocketIds.push(existingSocketId);
      }
    }
    for (const staleId of staleSocketIds) {
      state.devices.delete(staleId);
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
    if (role === 'desktop') {
      state.desktopSocketIds.add(socket.id);
    }

    db.upsertDevice({ userId: user.id, deviceId, deviceName, platform, role });
    if (role === 'desktop') {
      socket.emit('mic:access', { deviceId, allowed: micAllowed });
    }

    console.log(`[ws] + ${role} connected | user=${user.email} device="${deviceName}" (${platform}) socket=${socket.id}`);
    broadcastState(user.id);

    socket.on('ping:rtt', (payload) => {
      socket.emit('pong:rtt', {
        clientTimeMs: payload?.clientTimeMs ?? Date.now(),
        serverTimeMs: Date.now(),
      });
    });

    socket.on('stream:start', (payload = {}) => {
      if (role !== 'mobile') {
        socket.emit('stream:error', { code: 'FORBIDDEN', message: 'Only mobile devices can publish audio.' });
        return;
      }

      const sampleRate = ALLOWED_SAMPLE_RATES.has(payload.sampleRate) ? payload.sampleRate : 16000;
      const codec = payload.codec === 2 ? 2 : CODEC_PCM_S16LE_MONO;
      const channels = 1;
      const voiceProcessed = Boolean(payload.voiceProcessed);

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
      if (role !== 'mobile') return;
      if (state.activePublisherSocketId !== socket.id) return;

      const reason = sanitizeMeta(payload.reason, 'user', 32);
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

      const parsed = validateAudioFrame(raw);
      if (!parsed.ok) return;

      emitToDesktops(user.id, 'audio:frame', parsed.buffer, { checkBackpressure: true, requireMicAllowed: true });
    });

    socket.on('disconnect', (reason) => {
      const roomState = userRooms.get(user.id);
      if (!roomState) return;
      // Ignore already-evicted sockets (replaced on network switch or kicked when blocked)
      if (!roomState.devices.delete(socket.id)) return;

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
