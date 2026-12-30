const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const { execFileSync } = require('node:child_process');
const path = require('node:path');
const { io: ioClient } = require('socket.io-client');

const { createServerApp } = require('../index');
const {
  verifyAccessToken,
  signAccessToken,
  verifyPassword,
  hashPassword,
} = require('../auth');
const { JsonStore } = require('../store');
const {
  validateAudioFrame,
  encodeAudioFrame,
  HEADER_SIZE,
  MAX_PAYLOAD_BYTES,
} = require('../socket/protocol');

const TEST_SECRET = 'sec-test-secret-minimum-32-characters-0123456789';

function makeTestConfig(overrides = {}) {
  return {
    env: 'test',
    isProd: false,
    host: '127.0.0.1',
    port: 0,
    jwtSecret: TEST_SECRET,
    jwtAccessTtlSec: 3600,
    refreshTokenTtlSec: 86400,
    storePath: ':memory:',
    corsOrigin: '',
    maxSocketBufferedBytes: 65536,
    authRateLimitWindowMs: 60_000,
    authRateLimitMax: 100,
    apiRateLimitWindowMs: 60_000,
    apiRateLimitMax: 200,
    globalRateLimitWindowMs: 60_000,
    globalRateLimitMax: 500,
    maxRateLimitKeys: 5000,
    maxUsers: 100,
    maxDevicesPerUser: 20,
    maxRefreshTokensPerUser: 30,
    maxTotalRefreshTokens: 1000,
    maxTotalSockets: 100,
    maxSocketsPerUser: 10,
    maxWsHandshakesPerIpPerMin: 100,
    maxAudioFramesPerSec: 120,
    maxControlEventsPerSec: 20,
    maxHttpConnections: 200,
    ...overrides,
  };
}

async function startTestServer(overrides = {}) {
  const srv = createServerApp(makeTestConfig(overrides));
  await new Promise((resolve) => srv.httpServer.listen(0, '127.0.0.1', resolve));
  const { port } = srv.httpServer.address();
  return { srv, baseUrl: `http://127.0.0.1:${port}` };
}

async function rawFetch(baseUrl, reqPath, { method = 'GET', body, rawBody, token, headers = {} } = {}) {
  const finalHeaders = { ...headers };
  if (token) finalHeaders.Authorization = `Bearer ${token}`;
  let sendBody;
  if (rawBody !== undefined) {
    sendBody = rawBody;
    if (!finalHeaders['Content-Type']) finalHeaders['Content-Type'] = 'application/json';
  } else if (body !== undefined) {
    sendBody = JSON.stringify(body);
    finalHeaders['Content-Type'] = 'application/json';
  }
  const res = await fetch(`${baseUrl}${reqPath}`, { method, headers: finalHeaders, body: sendBody });
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { status: res.status, headers: res.headers, text, data: json };
}

function connectSocketExpectSuccess(baseUrl, auth) {
  return new Promise((resolve, reject) => {
    const sock = ioClient(baseUrl, {
      transports: ['websocket'],
      reconnection: false,
      auth,
    });
    const timer = setTimeout(() => {
      sock.close();
      reject(new Error('Timed out waiting for socket connect'));
    }, 3000);
    sock.once('connect', () => {
      clearTimeout(timer);
      resolve(sock);
    });
    sock.once('connect_error', (err) => {
      clearTimeout(timer);
      sock.close();
      reject(err);
    });
  });
}

function connectSocketExpectError(baseUrl, auth) {
  return new Promise((resolve, reject) => {
    const sock = ioClient(baseUrl, {
      transports: ['websocket'],
      reconnection: false,
      auth,
    });
    const timer = setTimeout(() => {
      sock.close();
      reject(new Error('Expected connect_error but timed out'));
    }, 3000);
    sock.once('connect', () => {
      clearTimeout(timer);
      sock.close();
      reject(new Error('Expected connect_error but socket connected'));
    });
    sock.once('connect_error', (err) => {
      clearTimeout(timer);
      sock.close();
      resolve(err);
    });
  });
}

test('T01 & T13: Unauthenticated protection, security headers, minimal /health, JSON 404, malformed JSON, prod CORS', async () => {
  const { srv, baseUrl } = await startTestServer({ isProd: true, corsOrigin: '*' });
  try {
    // T01: All protected routes reject missing Bearer token
    for (const [method, p] of [
      ['GET', '/api/me'],
      ['GET', '/api/devices'],
      ['POST', '/api/devices/block'],
      ['POST', '/api/devices/unblock'],
      ['POST', '/api/devices/remove'],
      ['POST', '/api/devices/mic-access'],
    ]) {
      const r = await rawFetch(baseUrl, p, { method, body: method === 'POST' ? { deviceId: 'x' } : undefined });
      assert.equal(r.status, 401, `${method} ${p} must return 401 without auth`);
    }

    // T13: Security headers & minimal /health (no tenant/socket leak)
    const health = await rawFetch(baseUrl, '/health', { headers: { Origin: 'https://evil.example' } });
    assert.equal(health.status, 200);
    assert.deepEqual(health.data, { ok: true });
    assert.equal(health.headers.get('x-powered-by'), null);
    assert.equal(health.headers.get('x-content-type-options'), 'nosniff');
    assert.equal(health.headers.get('x-frame-options'), 'DENY');
    assert.equal(health.headers.get('referrer-policy'), 'no-referrer');
    assert.equal(health.headers.get('content-security-policy'), "default-src 'none'; frame-ancestors 'none'");
    assert.ok(health.headers.get('strict-transport-security'));
    assert.equal(health.headers.get('access-control-allow-origin'), null, 'Prod must not emit wildcard CORS');

    // JSON 404 (no HTML Express fingerprint)
    const nf = await rawFetch(baseUrl, '/does-not-exist');
    assert.equal(nf.status, 404);
    assert.equal(nf.data.error, 'NOT_FOUND');

    // Malformed JSON -> 400
    const bad = await rawFetch(baseUrl, '/api/auth/login', { method: 'POST', rawBody: '{not json' });
    assert.equal(bad.status, 400);
    assert.equal(bad.data.error, 'INVALID_JSON');

    // Non-object JSON body -> 400 (strict JSON parser blocks primitives, requireJsonObject blocks arrays)
    const arrBody = await rawFetch(baseUrl, '/api/auth/login', { method: 'POST', rawBody: '[]' });
    assert.equal(arrBody.status, 400);
    assert.equal(arrBody.data.error, 'INVALID_BODY');
    for (const rawBody of ['"hello"', 'null', '123']) {
      const r = await rawFetch(baseUrl, '/api/auth/login', { method: 'POST', rawBody });
      assert.equal(r.status, 400, `body=${rawBody} must return 400`);
      assert.ok(['INVALID_JSON', 'INVALID_BODY'].includes(r.data.error));
    }

    // Oversized JSON body (> 64kb) -> 413
    const tooBig = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      rawBody: JSON.stringify({ pad: 'a'.repeat(70 * 1024) }),
    });
    assert.equal(tooBig.status, 413);
    assert.equal(tooBig.data.error, 'PAYLOAD_TOO_LARGE');
  } finally {
    await srv.close();
  }
});

test('T02 & T03: Strict JWT verification edge cases and scrypt parameter tampering bounds', () => {
  const mkToken = (hdr, body, sigSecret = TEST_SECRET) => {
    const h = Buffer.from(JSON.stringify(hdr)).toString('base64url');
    const b = Buffer.from(JSON.stringify(body)).toString('base64url');
    const sig = crypto.createHmac('sha256', sigSecret).update(`${h}.${b}`).digest('base64url');
    return `${h}.${b}.${sig}`;
  };

  const now = Math.floor(Date.now() / 1000);
  // Valid control
  const good = signAccessToken({ sub: 'u1', deviceId: 'd1' }, TEST_SECRET, 60);
  assert.equal(verifyAccessToken(good, TEST_SECRET).sub, 'u1');

  const cases = [
    null,
    '',
    'not-a-jwt',
    'a.b',
    'a.b.c.d',
    'a!b.c.d',
    'x'.repeat(2049),
    mkToken({ alg: 'none', typ: 'JWT' }, { sub: 'u1', exp: now + 60 }),
    mkToken({ alg: 'HS256', typ: 'OTHER' }, { sub: 'u1', exp: now + 60 }),
    mkToken({ alg: 'HS256', typ: 'JWT' }, { sub: '', exp: now + 60 }),
    mkToken({ alg: 'HS256', typ: 'JWT' }, { exp: now + 60 }),
    mkToken({ alg: 'HS256', typ: 'JWT' }, ['array'], TEST_SECRET),
    mkToken({ alg: 'HS256', typ: 'JWT' }, null, TEST_SECRET),
    mkToken({ alg: 'HS256', typ: 'JWT' }, { sub: 'u1', exp: now + 60 }, 'wrong-secret'),
  ];
  for (const tok of cases) {
    assert.throws(() => verifyAccessToken(tok, TEST_SECRET), (err) => err.code === 'UNAUTHORIZED');
  }

  // Expired token -> AUTH_EXPIRED
  const expTok = mkToken({ alg: 'HS256', typ: 'JWT' }, { sub: 'u1', exp: now - 5 });
  assert.throws(() => verifyAccessToken(expTok, TEST_SECRET), (err) => err.code === 'AUTH_EXPIRED');

  // T03: Scrypt hash validation & tampering
  const validHash = hashPassword('secret123');
  assert.equal(verifyPassword('secret123', validHash), true);
  assert.equal(verifyPassword('wrong', validHash), false);
  assert.equal(verifyPassword('x', 'scrypt$999999999$8$1$0123456789abcdef$' + '00'.repeat(64)), false);
  assert.equal(verifyPassword('x', 'scrypt$16385$8$1$0123456789abcdef$' + '00'.repeat(64)), false); // non-power-of-2 N
  assert.equal(verifyPassword('x', 'scrypt$16384$99$1$0123456789abcdef$' + '00'.repeat(64)), false); // r > max
  assert.equal(verifyPassword('x', 'plaintext'), false);
  assert.equal(verifyPassword('x', null), false);
});

test('T04, T05, T06, T07, T08, T15: Blocked-token revocation, identity pinning, tenant isolation, and input validation', async () => {
  const { srv, baseUrl } = await startTestServer();
  const sockets = [];
  try {
    const regA = await rawFetch(baseUrl, '/api/auth/register', {
      method: 'POST',
      body: { email: 'alice@test.com', password: 'password123', displayName: 'Alice', deviceId: 'pc-a1', deviceName: 'PC 1', platform: 'linux' },
    });
    const phoneA = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      body: { email: 'alice@test.com', password: 'password123', deviceId: 'phone-a1', deviceName: 'Phone\r\nFake', platform: 'android' },
    });
    const regB = await rawFetch(baseUrl, '/api/auth/register', {
      method: 'POST',
      body: { email: 'bob@test.com', password: 'password123', displayName: 'Bob', deviceId: 'pc-b1', deviceName: 'Bob PC', platform: 'windows' },
    });
    assert.equal(regA.status, 201);
    assert.equal(phoneA.status, 200);
    assert.equal(regB.status, 201);

    // T08: Control characters stripped from deviceName; invalid deviceId & non-boolean allowed rejected
    const listA = await rawFetch(baseUrl, '/api/devices', { token: regA.data.accessToken });
    const phoneMeta = listA.data.allDevices.find((d) => d.deviceId === 'phone-a1');
    assert.equal(phoneMeta.deviceName.includes('\n'), false);
    assert.equal(phoneMeta.deviceName.includes('\r'), false);

    const nullByteLogin = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      body: { email: 'alice@test.com', password: 'password123', deviceId: 'bad\0id' },
    });
    assert.equal(nullByteLogin.status, 400);
    assert.equal(nullByteLogin.data.error, 'INVALID_DEVICE');

    const badAllowed = await rawFetch(baseUrl, '/api/devices/mic-access', {
      method: 'POST',
      token: regA.data.accessToken,
      body: { deviceId: 'pc-a1', allowed: 'false' },
    });
    assert.equal(badAllowed.status, 400);
    assert.equal(badAllowed.data.error, 'INVALID_INPUT');

    const hugeRefresh = await rawFetch(baseUrl, '/api/auth/refresh', {
      method: 'POST',
      body: { refreshToken: 'a'.repeat(300) },
    });
    assert.equal(hugeRefresh.status, 400);

    // T07: Cross-tenant isolation (Bob cannot touch Alice's device)
    for (const [p, body] of [
      ['/api/devices/block', { deviceId: 'phone-a1' }],
      ['/api/devices/unblock', { deviceId: 'phone-a1' }],
      ['/api/devices/remove', { deviceId: 'phone-a1' }],
      ['/api/devices/mic-access', { deviceId: 'phone-a1', allowed: false }],
    ]) {
      const r = await rawFetch(baseUrl, p, { method: 'POST', token: regB.data.accessToken, body });
      assert.equal(r.status, 404, `Cross-tenant ${p} must return 404`);
    }

    // Alice blocks phone-a1
    const block = await rawFetch(baseUrl, '/api/devices/block', {
      method: 'POST',
      token: regA.data.accessToken,
      body: { deviceId: 'phone-a1' },
    });
    assert.equal(block.status, 200);

    // T04: Blocked phone's OLD accessToken MUST be rejected on ALL REST endpoints (cannot self-unblock or block PC!)
    for (const [method, p, body] of [
      ['GET', '/api/me'],
      ['GET', '/api/devices'],
      ['POST', '/api/devices/unblock', { deviceId: 'phone-a1' }],
      ['POST', '/api/devices/block', { deviceId: 'pc-a1' }],
      ['POST', '/api/devices/remove', { deviceId: 'pc-a1' }],
      ['POST', '/api/devices/mic-access', { deviceId: 'pc-a1', allowed: false }],
    ]) {
      const r = await rawFetch(baseUrl, p, { method, token: phoneA.data.accessToken, body });
      assert.equal(r.status, 403, `Blocked accessToken on ${p} must return 403`);
      assert.equal(r.data.error, 'DEVICE_BLOCKED');
    }

    // T05: Blocked phone cannot pivot identity via refresh body deviceId spoofing
    const spoofRefresh = await rawFetch(baseUrl, '/api/auth/refresh', {
      method: 'POST',
      body: { refreshToken: phoneA.data.refreshToken, deviceId: 'pc-a1', platform: 'windows' },
    });
    assert.equal(spoofRefresh.status, 401); // Revoked on block!

    // T06: Blocked phone cannot bypass WS gate by spoofing auth.deviceId
    const wsErr = await connectSocketExpectError(baseUrl, {
      token: phoneA.data.accessToken,
      role: 'mobile',
      deviceId: 'phone-unblocked-spoof',
      deviceName: 'Spoof',
      platform: 'android',
    });
    assert.equal(wsErr.message, 'DEVICE_MISMATCH');

    const wsBlocked = await connectSocketExpectError(baseUrl, {
      token: phoneA.data.accessToken,
      role: 'mobile',
      deviceId: 'phone-a1',
      deviceName: 'Blocked',
      platform: 'android',
    });
    assert.equal(wsBlocked.message, 'DEVICE_BLOCKED');

    // T15: Logout revokes refresh token & reuse is rejected
    const freshRefresh = await rawFetch(baseUrl, '/api/auth/refresh', {
      method: 'POST',
      body: { refreshToken: regA.data.refreshToken, deviceId: 'spoof-attempt' },
    });
    assert.equal(freshRefresh.status, 200);
    // Verify refreshed JWT stayed pinned to pc-a1 (NOT spoof-attempt!)
    const pinnedPayload = verifyAccessToken(freshRefresh.data.accessToken, TEST_SECRET);
    assert.equal(pinnedPayload.deviceId, 'pc-a1');
    const reuse = await rawFetch(baseUrl, '/api/auth/refresh', {
      method: 'POST',
      body: { refreshToken: regA.data.refreshToken },
    });
    assert.equal(reuse.status, 401);
    const logout = await rawFetch(baseUrl, '/api/auth/logout', {
      method: 'POST',
      body: { refreshToken: freshRefresh.data.refreshToken },
    });
    assert.equal(logout.status, 200);
    const afterLogout = await rawFetch(baseUrl, '/api/auth/refresh', {
      method: 'POST',
      body: { refreshToken: freshRefresh.data.refreshToken },
    });
    assert.equal(afterLogout.status, 401);
  } finally {
    for (const s of sockets) s.close();
    await srv.close();
  }
});

test('T09, T10, T11: Rate limiting, bounded maps, scrypt burst protection, and store entity caps', async () => {
  const { srv, baseUrl } = await startTestServer({
    authRateLimitMax: 3,
    maxUsers: 2,
    maxDevicesPerUser: 2,
    maxRefreshTokensPerUser: 2,
    maxTotalRefreshTokens: 5,
    maxRateLimitKeys: 3,
  });
  try {
    // T09: Auth rate limiter triggers 429 after 3 hits
    for (let i = 0; i < 3; i += 1) {
      const r = await rawFetch(baseUrl, '/api/auth/login', {
        method: 'POST',
        body: { email: 'nobody@test.com', password: 'wrongpassword' },
      });
      assert.equal(r.status, 401);
    }
    const limited = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      body: { email: 'nobody@test.com', password: 'wrongpassword' },
    });
    assert.equal(limited.status, 429);
    assert.equal(limited.data.error, 'RATE_LIMITED');

    // T11: Store hard caps (maxUsers, maxDevicesPerUser, maxRefreshTokensPerUser)
    const store = new JsonStore(':memory:', {
      maxUsers: 2,
      maxDevicesPerUser: 2,
      maxRefreshTokensPerUser: 2,
      maxTotalRefreshTokens: 3,
    });
    const u1 = store.createUser({ email: 'u1@t.com', displayName: 'U1', passwordHash: 'h' });
    store.createUser({ email: 'u2@t.com', displayName: 'U2', passwordHash: 'h' });
    assert.throws(() => store.createUser({ email: 'u3@t.com', displayName: 'U3', passwordHash: 'h' }), (e) => e.code === 'USER_LIMIT_REACHED');

    store.upsertDevice({ userId: u1.id, deviceId: 'd1', deviceName: 'D1', platform: 'linux', role: 'desktop' });
    store.upsertDevice({ userId: u1.id, deviceId: 'd2', deviceName: 'D2', platform: 'android', role: 'mobile' });
    assert.throws(
      () => store.upsertDevice({ userId: u1.id, deviceId: 'd3', deviceName: 'D3', platform: 'android', role: 'mobile' }),
      (e) => e.code === 'DEVICE_LIMIT_REACHED',
    );
    // Reject null byte deviceId directly at store layer
    assert.throws(
      () => store.upsertDevice({ userId: u1.id, deviceId: 'bad\0id', deviceName: 'X', platform: 'linux', role: 'desktop' }),
      (e) => e.code === 'INVALID_DEVICE',
    );

    const exp = Date.now() + 60_000;
    store.storeRefreshToken({ tokenHash: 'h1', userId: u1.id, deviceId: 'd1', deviceName: 'D1', platform: 'linux', expiresAt: exp });
    store.storeRefreshToken({ tokenHash: 'h2', userId: u1.id, deviceId: 'd1', deviceName: 'D1', platform: 'linux', expiresAt: exp });
    store.storeRefreshToken({ tokenHash: 'h3', userId: u1.id, deviceId: 'd1', deviceName: 'D1', platform: 'linux', expiresAt: exp });
    assert.equal(store.data.refreshTokens.length, 2, 'Oldest refresh token must be evicted at per-user cap');
  } finally {
    await srv.close();
  }
});

test('T12 & T14: Socket.IO hardening (caps, role, frame flood, oversized frame) and binary protocol fuzzing', async () => {
  // T14: Protocol fuzz edge cases
  assert.equal(validateAudioFrame('not-binary').ok, false);
  assert.equal(validateAudioFrame(Buffer.alloc(HEADER_SIZE - 1)).ok, false);
  assert.equal(validateAudioFrame(Buffer.alloc(HEADER_SIZE + MAX_PAYLOAD_BYTES + 2)).ok, false);
  const badVer = encodeAudioFrame({ payload: Buffer.alloc(64) });
  badVer[0] = 0x99;
  assert.equal(validateAudioFrame(badVer).reason, 'bad_version');
  const badCodec = encodeAudioFrame({ payload: Buffer.alloc(64) });
  badCodec[1] = 0x77;
  assert.equal(validateAudioFrame(badCodec).reason, 'bad_codec');
  const badRate = encodeAudioFrame({ payload: Buffer.alloc(64) });
  badRate[2] = 0x77;
  assert.equal(validateAudioFrame(badRate).reason, 'bad_sample_rate');
  assert.equal(validateAudioFrame(encodeAudioFrame({ payload: Buffer.alloc(63) })).reason, 'unaligned_pcm');

  // T12: Socket.IO caps & flood throttling
  const { srv, baseUrl } = await startTestServer({
    maxSocketsPerUser: 2,
    maxAudioFramesPerSec: 10,
  });
  const sockets = [];
  try {
    const pc1 = await rawFetch(baseUrl, '/api/auth/register', {
      method: 'POST',
      body: { email: 'ws@test.com', password: 'password123', deviceId: 'pc1', platform: 'linux' },
    });
    const m1 = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      body: { email: 'ws@test.com', password: 'password123', deviceId: 'm1', platform: 'android' },
    });
    const m2 = await rawFetch(baseUrl, '/api/auth/login', {
      method: 'POST',
      body: { email: 'ws@test.com', password: 'password123', deviceId: 'm2', platform: 'android' },
    });

    // Unauthenticated & invalid role rejected
    await connectSocketExpectError(baseUrl, { token: 'invalid', role: 'mobile' });
    await connectSocketExpectError(baseUrl, { token: pc1.data.accessToken, role: 'admin' });

    const sPc = await connectSocketExpectSuccess(baseUrl, { token: pc1.data.accessToken, role: 'desktop', deviceId: 'pc1', platform: 'linux' });
    const sM1 = await connectSocketExpectSuccess(baseUrl, { token: m1.data.accessToken, role: 'mobile', deviceId: 'm1', platform: 'android' });
    sockets.push(sPc, sM1);

    // 3rd distinct device socket exceeds maxSocketsPerUser=2
    const limitErr = await connectSocketExpectError(baseUrl, { token: m2.data.accessToken, role: 'mobile', deviceId: 'm2', platform: 'android' });
    assert.equal(limitErr.message, 'SOCKET_LIMIT_REACHED');

    // Desktop trying to publish audio:frame must be ignored
    const received = [];
    sPc.on('audio:frame', (b) => received.push(b));
    sPc.emit('audio:frame', encodeAudioFrame({ seq: 1, payload: Buffer.alloc(64) }));
    await new Promise((r) => setTimeout(r, 80));
    assert.equal(received.length, 0);

    // Mobile sends oversized frame (>16KB+16B) -> dropped silently
    sM1.emit('stream:start', { codec: 1, sampleRate: 16000, channels: 1 });
    await new Promise((r) => setTimeout(r, 50));
    const beforeOversize = received.length;
    sM1.emit('audio:frame', encodeAudioFrame({ seq: 999, payload: Buffer.alloc(MAX_PAYLOAD_BYTES + 20) }));
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(received.length, beforeOversize);

    // Mobile floods 30 frames -> server enforces maxAudioFramesPerSec=10
    await new Promise((r) => setTimeout(r, 1050)); // Wait for fresh 1s window
    const beforeFlood = received.length;
    for (let i = 0; i < 30; i += 1) {
      sM1.emit('audio:frame', encodeAudioFrame({ seq: i, payload: Buffer.alloc(64) }));
    }
    await new Promise((r) => setTimeout(r, 150));
    const flooded = received.length - beforeFlood;
    assert.ok(flooded <= 10, `Expected <=10 forwarded frames, got ${flooded}`);
    assert.ok(flooded > 0);
  } finally {
    for (const s of sockets) s.close();
    await srv.close();
  }
});

test('T16: Production config rejects weak JWT_SECRET (< 32 chars)', () => {
  const cfgPath = path.resolve(__dirname, '../config.js');
  assert.throws(() => {
    execFileSync(process.execPath, ['-e', `require(${JSON.stringify(cfgPath)})`], {
      env: { ...process.env, NODE_ENV: 'production', JWT_SECRET: 'too-short-secret' },
      stdio: 'pipe',
    });
  });
});

test('T10: Async scrypt concurrency semaphore rejects extreme burst with 503 without blocking', async () => {
  const { srv, baseUrl } = await startTestServer({ authRateLimitMax: 100 });
  try {
    const reqs = Array.from({ length: 18 }, () =>
      rawFetch(baseUrl, '/api/auth/login', {
        method: 'POST',
        body: { email: 'nonexistent@test.com', password: 'password123' },
      }),
    );
    const results = await Promise.all(reqs);
    const statuses = results.map((r) => r.status);
    assert.ok(statuses.every((s) => s === 401 || s === 503), `Unexpected statuses: ${statuses}`);
    assert.ok(statuses.includes(503), `Expected at least one 503 SERVER_BUSY under 18 parallel scrypt logins, got ${statuses}`);
    // Server stays alive and healthy immediately after burst
    const health = await rawFetch(baseUrl, '/health');
    assert.equal(health.status, 200);
  } finally {
    await srv.close();
  }
});
