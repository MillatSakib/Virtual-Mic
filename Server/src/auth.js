const crypto = require('node:crypto');

const SCRYPT_KEYLEN = 64;
const SCRYPT_PARAMS = { N: 16384, r: 8, p: 1 };
const MAX_SCRYPT_N = 32768;
const MAX_SCRYPT_R = 16;
const MAX_SCRYPT_P = 4;
const MAX_TOKEN_LENGTH = 2048;
const B64URL_RE = /^[A-Za-z0-9_-]+$/;

// Bound concurrent scrypt work so unauthenticated bursts cannot exhaust the 96 MiB container
// or starve live audio streaming on the Node.js event loop.
const MAX_CONCURRENT_SCRYPT = 2;
const MAX_SCRYPT_QUEUE = 6;
let activeScrypt = 0;
const scryptWaiters = [];

// Precomputed valid dummy hash for constant-time login failure on unknown emails
const DUMMY_HASH = (() => {
  const salt = crypto.randomBytes(16).toString('hex');
  const derived = crypto.scryptSync('__dummy_timing_pad__', salt, SCRYPT_KEYLEN, SCRYPT_PARAMS).toString('hex');
  return `scrypt$${SCRYPT_PARAMS.N}$${SCRYPT_PARAMS.r}$${SCRYPT_PARAMS.p}$${salt}$${derived}`;
})();

function runScryptBounded(password, salt, keylen, params) {
  return new Promise((resolve, reject) => {
    const startJob = () => {
      activeScrypt += 1;
      crypto.scrypt(password, salt, keylen, params, (err, derived) => {
        activeScrypt -= 1;
        const next = scryptWaiters.shift();
        if (next) next();
        if (err) reject(err);
        else resolve(derived);
      });
    };

    if (activeScrypt < MAX_CONCURRENT_SCRYPT) {
      startJob();
    } else if (scryptWaiters.length < MAX_SCRYPT_QUEUE) {
      scryptWaiters.push(startJob);
    } else {
      const err = new Error('Authentication service busy. Please try again shortly.');
      err.code = 'SERVER_BUSY';
      err.status = 503;
      reject(err);
    }
  });
}

function hashPassword(password) {
  const salt = crypto.randomBytes(16).toString('hex');
  const derived = crypto.scryptSync(password, salt, SCRYPT_KEYLEN, SCRYPT_PARAMS).toString('hex');
  return `scrypt$${SCRYPT_PARAMS.N}$${SCRYPT_PARAMS.r}$${SCRYPT_PARAMS.p}$${salt}$${derived}`;
}

async function hashPasswordAsync(password) {
  const salt = crypto.randomBytes(16).toString('hex');
  const derived = await runScryptBounded(password, salt, SCRYPT_KEYLEN, SCRYPT_PARAMS);
  return `scrypt$${SCRYPT_PARAMS.N}$${SCRYPT_PARAMS.r}$${SCRYPT_PARAMS.p}$${salt}$${derived.toString('hex')}`;
}

function parseScryptHash(storedHash) {
  if (typeof storedHash !== 'string' || storedHash.length > 512) return null;
  const parts = storedHash.split('$');
  if (parts.length !== 6 || parts[0] !== 'scrypt') return null;
  const N = Number.parseInt(parts[1], 10);
  const r = Number.parseInt(parts[2], 10);
  const p = Number.parseInt(parts[3], 10);
  const salt = parts[4];
  const expectedHex = parts[5];
  if (
    !Number.isInteger(N) || N < 1024 || N > MAX_SCRYPT_N || (N & (N - 1)) !== 0 ||
    !Number.isInteger(r) || r < 1 || r > MAX_SCRYPT_R ||
    !Number.isInteger(p) || p < 1 || p > MAX_SCRYPT_P ||
    !salt || !/^[0-9a-f]{16,128}$/i.test(salt) ||
    !expectedHex || !/^[0-9a-f]{32,256}$/i.test(expectedHex)
  ) {
    return null;
  }
  return { N, r, p, salt, expectedHex };
}

function verifyPassword(password, storedHash) {
  if (typeof password !== 'string') return false;
  const parsed = parseScryptHash(storedHash);
  if (!parsed) return false;
  try {
    const derived = crypto.scryptSync(password, parsed.salt, SCRYPT_KEYLEN, {
      N: parsed.N,
      r: parsed.r,
      p: parsed.p,
    });
    const expected = Buffer.from(parsed.expectedHex, 'hex');
    if (derived.length !== expected.length) return false;
    return crypto.timingSafeEqual(derived, expected);
  } catch {
    return false;
  }
}

async function verifyPasswordAsync(password, storedHash) {
  if (typeof password !== 'string') return false;
  const parsed = parseScryptHash(storedHash);
  if (!parsed) return false;
  const derived = await runScryptBounded(password, parsed.salt, SCRYPT_KEYLEN, {
    N: parsed.N,
    r: parsed.r,
    p: parsed.p,
  });
  const expected = Buffer.from(parsed.expectedHex, 'hex');
  if (derived.length !== expected.length) return false;
  return crypto.timingSafeEqual(derived, expected);
}

async function verifyDummyPasswordAsync(password) {
  await verifyPasswordAsync(typeof password === 'string' ? password : '', DUMMY_HASH);
  return false;
}

function base64UrlEncode(input) {
  const buf = Buffer.isBuffer(input) ? input : Buffer.from(input, 'utf8');
  return buf.toString('base64url');
}

function base64UrlDecode(str) {
  return Buffer.from(str, 'base64url').toString('utf8');
}

function signAccessToken(payload, secret, ttlSec) {
  const nowSec = Math.floor(Date.now() / 1000);
  const header = base64UrlEncode(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const body = base64UrlEncode(
    JSON.stringify({
      ...payload,
      iat: nowSec,
      exp: nowSec + ttlSec,
    }),
  );
  const signingInput = `${header}.${body}`;
  const signature = crypto
    .createHmac('sha256', secret)
    .update(signingInput)
    .digest('base64url');
  return `${signingInput}.${signature}`;
}

function verifyAccessToken(token, secret) {
  if (typeof token !== 'string' || token.length === 0 || token.length > MAX_TOKEN_LENGTH) {
    const err = new Error('Missing or invalid token');
    err.code = 'UNAUTHORIZED';
    throw err;
  }
  const parts = token.split('.');
  if (parts.length !== 3 || !parts.every((seg) => seg.length > 0 && B64URL_RE.test(seg))) {
    const err = new Error('Malformed token');
    err.code = 'UNAUTHORIZED';
    throw err;
  }
  const [headerB64, bodyB64, sigB64] = parts;
  const signingInput = `${headerB64}.${bodyB64}`;
  const expectedSig = crypto
    .createHmac('sha256', secret)
    .update(signingInput)
    .digest();
  const actualSig = Buffer.from(sigB64, 'base64url');

  if (expectedSig.length !== actualSig.length || !crypto.timingSafeEqual(expectedSig, actualSig)) {
    const err = new Error('Invalid token signature');
    err.code = 'UNAUTHORIZED';
    throw err;
  }

  let header;
  let payload;
  try {
    header = JSON.parse(base64UrlDecode(headerB64));
    payload = JSON.parse(base64UrlDecode(bodyB64));
  } catch {
    const err = new Error('Invalid token payload');
    err.code = 'UNAUTHORIZED';
    throw err;
  }

  if (!header || typeof header !== 'object' || Array.isArray(header) || header.alg !== 'HS256' || header.typ !== 'JWT') {
    const err = new Error('Unsupported token header');
    err.code = 'UNAUTHORIZED';
    throw err;
  }

  if (!payload || typeof payload !== 'object' || Array.isArray(payload) || typeof payload.sub !== 'string' || !payload.sub) {
    const err = new Error('Invalid token claims');
    err.code = 'UNAUTHORIZED';
    throw err;
  }

  const nowSec = Math.floor(Date.now() / 1000);
  if (typeof payload.exp !== 'number' || !Number.isFinite(payload.exp) || payload.exp <= nowSec) {
    const err = new Error('Access token expired');
    err.code = 'AUTH_EXPIRED';
    throw err;
  }

  return payload;
}

function generateRefreshToken() {
  return crypto.randomBytes(48).toString('base64url');
}

function hashToken(token) {
  return crypto.createHash('sha256').update(token).digest('hex');
}

module.exports = {
  hashPassword,
  hashPasswordAsync,
  verifyPassword,
  verifyPasswordAsync,
  verifyDummyPasswordAsync,
  signAccessToken,
  verifyAccessToken,
  generateRefreshToken,
  hashToken,
  MAX_TOKEN_LENGTH,
};
