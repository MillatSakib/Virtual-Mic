const crypto = require('node:crypto');
const path = require('node:path');
require('dotenv').config();

const isProd = process.env.NODE_ENV === 'production';
let jwtSecret = process.env.JWT_SECRET;

if (!jwtSecret || jwtSecret.length < 16) {
  if (isProd) {
    throw new Error('JWT_SECRET must be set (minimum 16 chars) when NODE_ENV=production');
  }
  // Ephemeral deterministic-free secret for local dev only
  jwtSecret = crypto.randomBytes(48).toString('hex');
  console.warn('[config] JWT_SECRET not set — generated ephemeral dev secret (sessions reset on restart). Copy .env.example to .env to persist sessions.');
}

function parseIntEnv(key, fallback) {
  const raw = process.env[key];
  if (raw === undefined || raw === '') return fallback;
  const n = Number.parseInt(raw, 10);
  return Number.isFinite(n) ? n : fallback;
}

const config = {
  env: process.env.NODE_ENV || 'development',
  isProd,
  host: process.env.HOST || '0.0.0.0',
  port: parseIntEnv('PORT', 3000),
  jwtSecret,
  jwtAccessTtlSec: parseIntEnv('JWT_ACCESS_TTL_SEC', 86400),
  refreshTokenTtlSec: parseIntEnv('REFRESH_TOKEN_TTL_SEC', 90 * 24 * 3600),
  storePath: process.env.STORE_PATH === ':memory:'
    ? ':memory:'
    : (process.env.STORE_PATH
      ? path.resolve(process.cwd(), process.env.STORE_PATH)
      : path.resolve(__dirname, '../data/store.json')),
  corsOrigin: process.env.CORS_ORIGIN || '*',
  maxSocketBufferedBytes: parseIntEnv('MAX_SOCKET_BUFFERED_BYTES', 65536),
  authRateLimitWindowMs: parseIntEnv('AUTH_RATE_LIMIT_WINDOW_MS', 60_000),
  authRateLimitMax: parseIntEnv('AUTH_RATE_LIMIT_MAX', 30),
};

module.exports = config;
