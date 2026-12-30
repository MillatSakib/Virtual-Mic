const http = require('node:http');
const express = require('express');
const cors = require('cors');
const { Server } = require('socket.io');

const config = require('./config');
const { JsonStore } = require('./store');
const { createAuthRouter } = require('./routes/authRoutes');
const { attachSocketGateway } = require('./socket/gateway');

function createServerApp(customConfig = config) {
  const db = new JsonStore(customConfig.storePath);
  const app = express();

  const corsOptions = {
    origin: customConfig.corsOrigin === '*'
      ? true
      : customConfig.corsOrigin.split(',').map((s) => s.trim()),
    credentials: false,
  };

  app.disable('x-powered-by');
  app.set('trust proxy', 1);
  app.use(cors(corsOptions));
  app.use(express.json({ limit: '64kb' }));

  const httpServer = http.createServer(app);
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
    maxHttpBufferSize: 64 * 1024,
    pingInterval: 5_000,
    pingTimeout: 7_000,
  });

  const gateway = attachSocketGateway({ io, db, config: customConfig });

  app.get('/health', (_req, res) => {
    res.json({
      ok: true,
      uptimeSec: Math.round(process.uptime()),
      ...gateway.getStats(),
    });
  });

  app.use('/api', createAuthRouter({
    db,
    config: customConfig,
    getOnlineDevicesForUser: gateway.getOnlineDevicesForUser,
    kickBlockedDevice: gateway.kickBlockedDevice,
    setDesktopMicAccess: gateway.setDesktopMicAccess,
    broadcastUserState: gateway.broadcastState,
  }));

  app.use((err, _req, res, _next) => {
    if (err && err.type === 'entity.parse.failed') {
      return res.status(400).json({ error: 'INVALID_JSON', message: 'Malformed JSON body.' });
    }
    console.error('[server] unhandled error:', err);
    return res.status(500).json({ error: 'INTERNAL_ERROR', message: 'Internal server error' });
  });

  const pruneTimer = setInterval(() => {
    try {
      db.pruneExpiredTokens();
    } catch (err) {
      console.error('[db] prune error:', err);
    }
  }, 6 * 3600 * 1000);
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
