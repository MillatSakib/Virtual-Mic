const http = require('node:http');
const express = require('express');
const cors = require('cors');
const { Server } = require('socket.io');

const config = require('./config');
const { JsonStore } = require('./store');
const { createAuthRouter, createRateLimiter } = require('./routes/authRoutes');
const { attachSocketGateway } = require('./socket/gateway');

function buildCorsOptions(customConfig) {
  const raw = typeof customConfig.corsOrigin === 'string' ? customConfig.corsOrigin.trim() : '';
  if (!raw || raw === '*') {
    // In production, disable cross-origin browser access unless explicit origins are configured.
    // Native Android/Desktop clients send no Origin header and continue working normally.
    return {
      origin: customConfig.isProd ? false : true,
      credentials: false,
    };
  }
  const allowList = raw.split(',').map((s) => s.trim()).filter(Boolean);
  return {
    origin: allowList,
    credentials: false,
  };
}

function createServerApp(customConfig = config) {
  const db = new JsonStore(customConfig.storePath, {
    maxUsers: customConfig.maxUsers,
    maxDevicesPerUser: customConfig.maxDevicesPerUser,
    maxRefreshTokensPerUser: customConfig.maxRefreshTokensPerUser,
    maxTotalRefreshTokens: customConfig.maxTotalRefreshTokens,
  });
  const app = express();
  const corsOptions = buildCorsOptions(customConfig);

  app.disable('x-powered-by');
  app.set('trust proxy', 1);

  // Strict defensive HTTP security headers on every response
  app.use((_req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'");
    res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
    if (customConfig.isProd) {
      res.setHeader('Strict-Transport-Security', 'max-age=31536000; includeSubDomains');
    }
    return next();
  });

  // Global per-IP rate limiter (protects /health, 404 probes, and /api/* from floods)
  const globalRateLimit = createRateLimiter(
    customConfig.globalRateLimitWindowMs || 60_000,
    customConfig.globalRateLimitMax || 300,
    customConfig.maxRateLimitKeys || 5000,
  );
  app.use(globalRateLimit);

  app.use(cors(corsOptions));
  app.use(express.json({ limit: '64kb', strict: true }));

  const httpServer = http.createServer(app);
  // Slowloris & connection exhaustion hardening
  httpServer.headersTimeout = 10_000;
  httpServer.requestTimeout = 15_000;
  httpServer.keepAliveTimeout = 15_000;
  httpServer.maxConnections = customConfig.maxHttpConnections || 200;

  // Disable Nagle's algorithm on all incoming TCP connections for low-latency audio delivery
  httpServer.on('connection', (sock) => {
    sock.setNoDelay(true);
  });
  httpServer.on('upgrade', (_req, sock) => {
    sock.setNoDelay(true);
  });

  const io = new Server(httpServer, {
    cors: corsOptions,
    transports: ['websocket', 'polling'],
    perMessageDeflate: false,
    httpCompression: false,
    maxHttpBufferSize: 20 * 1024, // Max valid audio frame is 16B + 16KB
    pingInterval: 5_000,
    pingTimeout: 7_000,
    connectTimeout: 8_000,
  });

  const gateway = attachSocketGateway({ io, db, config: customConfig });

  // Minimal public health endpoint (avoids leaking tenant/connection counts to scanners)
  app.get('/health', (_req, res) => {
    res.json({ ok: true });
  });

  const { router: authRouter } = createAuthRouter({
    db,
    config: customConfig,
    getOnlineDevicesForUser: gateway.getOnlineDevicesForUser,
    kickBlockedDevice: gateway.kickBlockedDevice,
    setDesktopMicAccess: gateway.setDesktopMicAccess,
    broadcastUserState: gateway.broadcastState,
  });
  app.use('/api', authRouter);

  // Clean JSON 404 (no default Express HTML fingerprint)
  app.use((_req, res) => {
    res.status(404).json({ error: 'NOT_FOUND', message: 'Not found' });
  });

  app.use((err, _req, res, _next) => {
    if (err && (err.type === 'entity.parse.failed' || err instanceof SyntaxError)) {
      return res.status(400).json({ error: 'INVALID_JSON', message: 'Malformed JSON body.' });
    }
    if (err && err.type === 'entity.too.large') {
      return res.status(413).json({ error: 'PAYLOAD_TOO_LARGE', message: 'Request body too large.' });
    }
    console.error('[server] unhandled error:', err);
    return res.status(500).json({ error: 'INTERNAL_ERROR', message: 'Internal server error' });
  });

  // Prune expired/revoked tokens every 15 minutes to keep RAM/disk footprint minimal
  const pruneTimer = setInterval(() => {
    try {
      db.pruneExpiredTokens();
    } catch (err) {
      console.error('[db] prune error:', err);
    }
  }, 15 * 60 * 1000);
  pruneTimer.unref();

  async function close() {
    clearInterval(pruneTimer);
    await new Promise((resolve) => io.close(resolve));
    await new Promise((resolve) => httpServer.close(resolve));
    db.close();
  }

  return { app, httpServer, io, db, gateway, close };
}

if (require.main === module) {
  const server = createServerApp(config);
  server.httpServer.listen(config.port, config.host, () => {
    console.log(`[server] Virtual Mic Server listening on http://${config.host}:${config.port}`);
    console.log(`[server] Environment: ${config.env} | Store: ${config.storePath}`);
  });

  const shutdown = async (signal) => {
    console.log(`[server] ${signal} received, shutting down gracefully...`);
    try {
      await server.close();
    } finally {
      process.exit(0);
    }
  };
  process.on('SIGINT', () => shutdown('SIGINT'));
  process.on('SIGTERM', () => shutdown('SIGTERM'));
}

module.exports = { createServerApp };
