const test = require('node:test');
const assert = require('node:assert/strict');
const { io: ioClient } = require('socket.io-client');
const { createServerApp } = require('../index');
const { encodeAudioFrame, validateAudioFrame, CODEC_PCM_S16LE_MONO } = require('../socket/protocol');

function waitForEvent(socket, eventName, timeoutMs = 4000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Timeout waiting for ${eventName}`)), timeoutMs);
    socket.once(eventName, (data) => {
      clearTimeout(timer);
      resolve(data);
    });
  });
}

async function apiJson(baseUrl, path, body, token) {
  const res = await fetch(`${baseUrl}${path}`, {
    method: body ? 'POST' : 'GET',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: res.status, data: await res.json() };
}

function connectSocket(baseUrl, { token, role, deviceId, deviceName, platform }) {
  return new Promise((resolve, reject) => {
    const sock = ioClient(baseUrl, {
      transports: ['websocket'],
      reconnection: false,
      auth: { token, role, deviceId, deviceName, platform },
    });
    const timer = setTimeout(() => {
      sock.close();
      reject(new Error(`Socket connect timeout for ${deviceName}`));
    }, 4000);
    sock.once('connect', () => {
      clearTimeout(timer);
      resolve(sock);
    });
    sock.once('connect_error', (err) => {
      clearTimeout(timer);
      reject(err);
    });
  });
}

test('Auth, multi-PC fan-out, account isolation, and publisher takeover', async () => {
  const server = createServerApp({
    env: 'test',
    isProd: false,
    host: '127.0.0.1',
    port: 0,
    jwtSecret: 'test-secret-key-at-least-32-characters-long',
    jwtAccessTtlSec: 3600,
    refreshTokenTtlSec: 86400,
    storePath: ':memory:',
    corsOrigin: '*',
    maxSocketBufferedBytes: 65536,
    authRateLimitWindowMs: 60000,
    authRateLimitMax: 100,
  });

  await new Promise((resolve) => server.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = server.httpServer.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  const sockets = [];

  try {
    // 1. Register user A and user B
    const regA = await apiJson(baseUrl, '/api/auth/register', {
      email: 'alice@example.com',
      password: 'password123',
      displayName: 'Alice',
      deviceId: 'phone-a1',
      deviceName: 'Alice Phone',
      platform: 'android',
    });
    assert.equal(regA.status, 201);
    assert.ok(regA.data.accessToken);
    assert.ok(regA.data.refreshToken);

    // Reject duplicate email
    const dupA = await apiJson(baseUrl, '/api/auth/register', {
      email: 'alice@example.com',
      password: 'password123',
    });
    assert.equal(dupA.status, 409);

    // Reject wrong password
    const badLogin = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'wrong-password',
    });
    assert.equal(badLogin.status, 401);

    // Login same account from PC-1 and PC-2
    const pc1Login = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'pc-a1',
      deviceName: 'Ubuntu Laptop',
      platform: 'linux',
    });
    assert.equal(pc1Login.status, 200);

    const pc2Login = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'pc-a2',
      deviceName: 'Windows Desktop',
      platform: 'windows',
    });
    assert.equal(pc2Login.status, 200);

    // Refresh token rotation check
    const refreshed = await apiJson(baseUrl, '/api/auth/refresh', {
      refreshToken: pc2Login.data.refreshToken,
    });
    assert.equal(refreshed.status, 200);
    const oldReuse = await apiJson(baseUrl, '/api/auth/refresh', {
      refreshToken: pc2Login.data.refreshToken,
    });
    assert.equal(oldReuse.status, 401);

    // Register separate user B (for isolation test)
    const regB = await apiJson(baseUrl, '/api/auth/register', {
      email: 'bob@example.com',
      password: 'password456',
      displayName: 'Bob',
      deviceId: 'pc-b1',
      deviceName: 'Bob PC',
      platform: 'linux',
    });
    assert.equal(regB.status, 201);

    // 2. Connect sockets
    const pc1 = await connectSocket(baseUrl, {
      token: pc1Login.data.accessToken,
      role: 'desktop',
      deviceId: 'pc-a1',
      deviceName: 'Ubuntu Laptop',
      platform: 'linux',
    });
    const pc2 = await connectSocket(baseUrl, {
      token: refreshed.data.accessToken,
      role: 'desktop',
      deviceId: 'pc-a2',
      deviceName: 'Windows Desktop',
      platform: 'windows',
    });
    const bobPc = await connectSocket(baseUrl, {
      token: regB.data.accessToken,
      role: 'desktop',
      deviceId: 'pc-b1',
      deviceName: 'Bob PC',
      platform: 'linux',
    });
    const phone1 = await connectSocket(baseUrl, {
      token: regA.data.accessToken,
      role: 'mobile',
      deviceId: 'phone-a1',
      deviceName: 'Alice Phone 1',
      platform: 'android',
    });
    sockets.push(pc1, pc2, bobPc, phone1);

    // Collect frames
    const pc1Frames = [];
    const pc2Frames = [];
    const bobFrames = [];
    pc1.on('audio:frame', (buf) => pc1Frames.push(validateAudioFrame(buf)));
    pc2.on('audio:frame', (buf) => pc2Frames.push(validateAudioFrame(buf)));
    bobPc.on('audio:frame', (buf) => bobFrames.push(validateAudioFrame(buf)));

    const pc1StartP = waitForEvent(pc1, 'stream:start');
    const pc2StartP = waitForEvent(pc2, 'stream:start');

    // Check stream:state includes BOTH active desktops and active mobiles + exact publisher
    const stateCheckP = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Timeout waiting for stream:state with mobiles & desktops')), 4000);
      const handler = (st) => {
        if (st.streaming && st.publisher && st.desktopCount === 2 && st.mobileCount === 1) {
          clearTimeout(timer);
          phone1.off('stream:state', handler);
          resolve(st);
        }
      };
      phone1.on('stream:state', handler);
    });

    phone1.emit('stream:start', {
      codec: CODEC_PCM_S16LE_MONO,
      sampleRate: 16000,
      channels: 1,
      voiceProcessed: true,
    });

    const [s1, s2, pubState] = await Promise.all([pc1StartP, pc2StartP, stateCheckP]);
    assert.equal(s1.deviceName, 'Alice Phone 1');
    assert.equal(s2.deviceName, 'Alice Phone 1');
    assert.equal(pubState.publisher.deviceName, 'Alice Phone 1');
    assert.equal(pubState.mobiles[0].deviceName, 'Alice Phone 1');
    assert.equal(pubState.mobiles[0].streaming, true);
    assert.equal(pubState.desktopCount, 2);

    // 3. Stream 50 sequential 20ms PCM frames (640 bytes each)
    const FRAME_COUNT = 50;
    for (let i = 0; i < FRAME_COUNT; i += 1) {
      const pcm = Buffer.alloc(640, i % 255);
      const frame = encodeAudioFrame({
        codec: CODEC_PCM_S16LE_MONO,
        sampleRate: 16000,
        flags: 0x02,
        seq: i,
        timestampMs: 1700000000000 + i * 20,
        payload: pcm,
      });
      phone1.emit('audio:frame', frame);
    }

    await new Promise((r) => setTimeout(r, 250));

    assert.equal(pc1Frames.length, FRAME_COUNT);
    assert.equal(pc2Frames.length, FRAME_COUNT);
    assert.equal(bobFrames.length, 0, 'Other user account must never receive audio');

    for (let i = 0; i < FRAME_COUNT; i += 1) {
      assert.equal(pc1Frames[i].ok, true);
      assert.equal(pc1Frames[i].seq, i);
      assert.equal(pc1Frames[i].sampleRate, 16000);
      assert.equal(pc1Frames[i].payloadLength, 640);
      assert.equal(pc2Frames[i].seq, i);
      assert.deepEqual(pc1Frames[i].buffer, pc2Frames[i].buffer);
    }

    // 4. Multi-phone takeover: second phone on Alice's account starts streaming
    const phone2Login = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'phone-a2',
      deviceName: 'Alice Phone 2',
      platform: 'android',
    });
    const phone2 = await connectSocket(baseUrl, {
      token: phone2Login.data.accessToken,
      role: 'mobile',
      deviceId: 'phone-a2',
      deviceName: 'Alice Phone 2',
      platform: 'android',
    });
    sockets.push(phone2);

    const takeoverP = waitForEvent(phone1, 'publisher:takeover');
    phone2.emit('stream:start', { codec: 1, sampleRate: 16000, channels: 1 });
    const takeover = await takeoverP;
    assert.equal(takeover.newDeviceName, 'Alice Phone 2');

    // Old phone frames must now be ignored
    const prevCount = pc1Frames.length;
    phone1.emit('audio:frame', encodeAudioFrame({ seq: 999, payload: Buffer.alloc(640) }));
    phone2.emit('audio:frame', encodeAudioFrame({ seq: 1000, payload: Buffer.alloc(640) }));
    await new Promise((r) => setTimeout(r, 150));
    assert.equal(pc1Frames.length, prevCount + 1);
    assert.equal(pc1Frames[pc1Frames.length - 1].seq, 1000);

    // 5. Stop stream
    const pc1StopP = waitForEvent(pc1, 'stream:stop');
    phone2.emit('stream:stop', { reason: 'user' });
    const stopEv = await pc1StopP;
    assert.equal(stopEv.reason, 'user');

    // 5b. Per-PC mic listening permission toggle (PC stays logged in/connected, receives 0 audio when OFF)
    const micOffEvP = waitForEvent(pc2, 'mic:access');
    const denyMic = await apiJson(
      baseUrl,
      '/api/devices/mic-access',
      { deviceId: 'pc-a2', allowed: false },
      regA.data.accessToken,
    );
    assert.equal(denyMic.status, 200);
    assert.equal(denyMic.data.device.micAllowed, false);
    const micOffEv = await micOffEvP;
    assert.equal(micOffEv.allowed, false);
    assert.equal(pc2.connected, true, 'Disabling mic access must NOT disconnect or log out the PC');

    const beforeDenyPc1 = pc1Frames.length;
    const beforeDenyPc2 = pc2Frames.length;
    phone1.emit('stream:start', { codec: 1, sampleRate: 16000, channels: 1 });
    for (let i = 0; i < 10; i += 1) {
      phone1.emit('audio:frame', encodeAudioFrame({ seq: 2000 + i, payload: Buffer.alloc(640) }));
    }
    await new Promise((r) => setTimeout(r, 180));
    assert.equal(pc1Frames.length, beforeDenyPc1 + 10);
    assert.equal(pc2Frames.length, beforeDenyPc2, 'Disallowed PC must receive zero audio frames');

    const micOnEvP = waitForEvent(pc2, 'mic:access');
    const allowMic = await apiJson(
      baseUrl,
      '/api/devices/mic-access',
      { deviceId: 'pc-a2', allowed: true },
      regA.data.accessToken,
    );
    assert.equal(allowMic.status, 200);
    assert.equal(allowMic.data.device.micAllowed, true);
    assert.equal((await micOnEvP).allowed, true);

    for (let i = 0; i < 5; i += 1) {
      phone1.emit('audio:frame', encodeAudioFrame({ seq: 2100 + i, payload: Buffer.alloc(640) }));
    }
    await new Promise((r) => setTimeout(r, 180));
    assert.equal(pc2Frames.length, beforeDenyPc2 + 5, 'Re-allowed PC must immediately receive audio again');
    phone1.emit('stream:stop', { reason: 'user' });
    await new Promise((r) => setTimeout(r, 80));

    // 6. Block & unblock device test (cannot block self, blocking kicks live socket & blocks login/ws, unblock restores access)
    const selfBlock = await apiJson(baseUrl, '/api/devices/block', { deviceId: 'pc-a1' }, pc1Login.data.accessToken);
    assert.equal(selfBlock.status, 400);

    const blockedEvP = waitForEvent(phone2, 'device:blocked');
    const blockRes = await apiJson(baseUrl, '/api/devices/block', { deviceId: 'phone-a2' }, pc1Login.data.accessToken);
    assert.equal(blockRes.status, 200);
    assert.equal(blockRes.data.device.blocked, true);
    const blockedEv = await blockedEvP;
    assert.equal(blockedEv.deviceId, 'phone-a2');

    // Blocked device cannot log in or connect socket
    const blockedLogin = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'phone-a2',
      deviceName: 'Alice Phone 2',
      platform: 'android',
    });
    assert.equal(blockedLogin.status, 403);
    assert.equal(blockedLogin.data.error, 'DEVICE_BLOCKED');

    // Unblock restores login cleanly
    const unblockRes = await apiJson(baseUrl, '/api/devices/unblock', { deviceId: 'phone-a2' }, pc1Login.data.accessToken);
    assert.equal(unblockRes.status, 200);
    assert.equal(unblockRes.data.device.blocked, false);

    const unblockedLogin = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'phone-a2',
      deviceName: 'Alice Phone 2',
      platform: 'android',
    });
    assert.equal(unblockedLogin.status, 200);

    // 6b. Seamless network-switch replacement: connecting a new socket with the same deviceId evicts stale socket
    const pc1Replacement = await connectSocket(baseUrl, {
      token: pc1Login.data.accessToken,
      role: 'desktop',
      deviceId: 'pc-a1',
      deviceName: 'Ubuntu Laptop',
      platform: 'linux',
    });
    sockets.push(pc1Replacement);
    await new Promise((r) => setTimeout(r, 80));
    const listAfterReplace = await apiJson(baseUrl, '/api/devices', null, pc1Login.data.accessToken);
    assert.equal(listAfterReplace.data.desktopCount, 2, 'Duplicate stale socket for same deviceId must be evicted');
    assert.equal(pc1.connected, false, 'Old socket must be disconnected when replaced');

    // 7. Soft remove from device list (hides while offline, reappears automatically when back online)
    const selfRemove = await apiJson(baseUrl, '/api/devices/remove', { deviceId: 'pc-a1' }, pc1Login.data.accessToken);
    assert.equal(selfRemove.status, 400);
    assert.equal(selfRemove.data.error, 'CANNOT_REMOVE_SELF');

    const onlineRemove = await apiJson(baseUrl, '/api/devices/remove', { deviceId: 'phone-a1' }, pc1Login.data.accessToken);
    assert.equal(onlineRemove.status, 409);
    assert.equal(onlineRemove.data.error, 'DEVICE_ONLINE');

    // phone-a2 is offline right now; remove it from list
    const removeRes = await apiJson(baseUrl, '/api/devices/remove', { deviceId: 'phone-a2' }, pc1Login.data.accessToken);
    assert.equal(removeRes.status, 200);
    assert.equal(removeRes.data.device.hidden, true);
    assert.equal(removeRes.data.allDevices.some((d) => d.deviceId === 'phone-a2'), false);
    assert.equal(removeRes.data.devices.some((d) => d.deviceId === 'phone-a2'), false);

    // Verify /api/devices also omits hidden offline device
    const listAfterRemove = await apiJson(baseUrl, '/api/devices', null, pc1Login.data.accessToken);
    assert.equal(listAfterRemove.status, 200);
    assert.equal(listAfterRemove.data.allDevices.some((d) => d.deviceId === 'phone-a2'), false);

    // Reconnect phone-a2 using its existing valid token (proves tokens were NOT revoked or blocked)
    const phone2Back = await connectSocket(baseUrl, {
      token: unblockedLogin.data.accessToken,
      role: 'mobile',
      deviceId: 'phone-a2',
      deviceName: 'Alice Phone 2',
      platform: 'android',
    });
    sockets.push(phone2Back);

    const listAfterOnline = await apiJson(baseUrl, '/api/devices', null, pc1Login.data.accessToken);
    const reappeared = listAfterOnline.data.allDevices.find((d) => d.deviceId === 'phone-a2');
    assert.ok(reappeared, 'Removed device must reappear automatically when it comes online again');
    assert.equal(reappeared.online, true);

    // Removing a blocked offline device hides it while preserving blocked=true
    const reblock = await apiJson(baseUrl, '/api/devices/block', { deviceId: 'phone-a2' }, pc1Login.data.accessToken);
    assert.equal(reblock.status, 200);
    const removeBlocked = await apiJson(baseUrl, '/api/devices/remove', { deviceId: 'phone-a2' }, pc1Login.data.accessToken);
    assert.equal(removeBlocked.status, 200);
    assert.equal(removeBlocked.data.device.blocked, true);
    assert.equal(removeBlocked.data.device.hidden, true);
    assert.equal(removeBlocked.data.allDevices.some((d) => d.deviceId === 'phone-a2'), false);
    const blockedStill = await apiJson(baseUrl, '/api/auth/login', {
      email: 'alice@example.com',
      password: 'password123',
      deviceId: 'phone-a2',
    });
    assert.equal(blockedStill.status, 403);
    assert.equal(blockedStill.data.error, 'DEVICE_BLOCKED');
  } finally {
    for (const s of sockets) s.close();
    await server.close();
  }
});
