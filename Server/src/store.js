const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const DEFAULT_LIMITS = {
  maxUsers: 100,
  maxDevicesPerUser: 20,
  maxRefreshTokensPerUser: 30,
  maxTotalRefreshTokens: 1000,
};

/**
 * Minimal zero-database JSON file store with O(1) in-memory Map indexes,
 * strict resource caps (prevents memory/disk DoS), and atomic 0600 persistence.
 */
class JsonStore {
  constructor(filePath, limits = {}) {
    this.filePath = filePath;
    this.inMemory = filePath === ':memory:';
    this.limits = { ...DEFAULT_LIMITS, ...limits };
    this.data = {
      users: [],
      devices: [],
      refreshTokens: [],
    };
    this._usersById = new Map();
    this._usersByEmail = new Map();
    this._devicesByKey = new Map();
    this._devicesByUser = new Map();
    this._tokensByHash = new Map();
    this._lastSeenFlushAt = new Map();

    if (!this.inMemory) {
      fs.mkdirSync(path.dirname(filePath), { recursive: true });
      this._load();
    }
  }

  _deviceKey(userId, deviceId) {
    return `${userId}\0${deviceId}`;
  }

  _rebuildIndexes() {
    this._usersById.clear();
    this._usersByEmail.clear();
    this._devicesByKey.clear();
    this._devicesByUser.clear();
    this._tokensByHash.clear();

    for (const u of this.data.users) {
      this._usersById.set(u.id, u);
      this._usersByEmail.set(u.email, u);
    }
    for (const d of this.data.devices) {
      if (typeof d.blocked !== 'boolean') d.blocked = false;
      if (typeof d.hidden !== 'boolean') d.hidden = false;
      if (typeof d.hiddenAt === 'undefined') d.hiddenAt = null;
      if (typeof d.micAllowed !== 'boolean') d.micAllowed = true;
      this._devicesByKey.set(this._deviceKey(d.userId, d.deviceId), d);
      let list = this._devicesByUser.get(d.userId);
      if (!list) {
        list = [];
        this._devicesByUser.set(d.userId, list);
      }
      list.push(d);
    }
    for (const rt of this.data.refreshTokens) {
      this._tokensByHash.set(rt.tokenHash, rt);
    }
  }

  _load() {
    if (!fs.existsSync(this.filePath)) return;
    try {
      const raw = JSON.parse(fs.readFileSync(this.filePath, 'utf8'));
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
        this.data.users = Array.isArray(raw.users) ? raw.users : [];
        this.data.devices = Array.isArray(raw.devices) ? raw.devices : [];
        this.data.refreshTokens = Array.isArray(raw.refreshTokens) ? raw.refreshTokens : [];
        this._rebuildIndexes();
      }
    } catch (err) {
      console.error('[store] failed to read store.json, starting fresh:', err.message);
    }
  }

  _save() {
    if (this.inMemory) return;
    const tmpPath = `${this.filePath}.${process.pid}.tmp`;
    fs.writeFileSync(tmpPath, JSON.stringify(this.data, null, 2), { mode: 0o600 });
    fs.renameSync(tmpPath, this.filePath);
    try {
      fs.chmodSync(this.filePath, 0o600);
    } catch {
      // Ignore chmod failure on unsupported filesystems
    }
  }

  createUser({ email, displayName, passwordHash }) {
    const normalizedEmail = email.trim().toLowerCase();
    if (this._usersByEmail.has(normalizedEmail)) {
      const err = new Error('An account with this email already exists.');
      err.code = 'EMAIL_EXISTS';
      throw err;
    }
    if (this.data.users.length >= this.limits.maxUsers) {
      const err = new Error('Server user capacity reached.');
      err.code = 'USER_LIMIT_REACHED';
      throw err;
    }
    const user = {
      id: crypto.randomUUID(),
      email: normalizedEmail,
      displayName: displayName.trim(),
      passwordHash,
      createdAt: Date.now(),
    };
    this.data.users.push(user);
    this._usersById.set(user.id, user);
    this._usersByEmail.set(user.email, user);
    this._save();
    return {
      id: user.id,
      email: user.email,
      displayName: user.displayName,
      createdAt: user.createdAt,
    };
  }

  findUserByEmail(email) {
    if (typeof email !== 'string') return null;
    const u = this._usersByEmail.get(email.trim().toLowerCase());
    return u ? { ...u } : null;
  }

  findUserById(userId) {
    if (typeof userId !== 'string') return null;
    const u = this._usersById.get(userId);
    if (!u) return null;
    return {
      id: u.id,
      email: u.email,
      displayName: u.displayName,
      createdAt: u.createdAt,
    };
  }

  upsertDevice({ userId, deviceId, deviceName, platform, role }) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) {
      const err = new Error('Invalid deviceId');
      err.code = 'INVALID_DEVICE';
      throw err;
    }
    const now = Date.now();
    const key = this._deviceKey(userId, deviceId);
    const existing = this._devicesByKey.get(key);
    let dirty = false;

    if (existing) {
      if (existing.deviceName !== deviceName) {
        existing.deviceName = deviceName;
        dirty = true;
      }
      if (existing.platform !== platform) {
        existing.platform = platform;
        dirty = true;
      }
      if (role && existing.role !== role) {
        existing.role = role;
        dirty = true;
      }
      if (existing.hidden) {
        existing.hidden = false;
        existing.hiddenAt = null;
        dirty = true;
      }
      existing.lastSeenAt = now;
      const lastFlush = this._lastSeenFlushAt.get(key) || 0;
      if (dirty || now - lastFlush >= 60_000) {
        this._lastSeenFlushAt.set(key, now);
        this._save();
      }
      return;
    }

    let list = this._devicesByUser.get(userId);
    if (!list) {
      list = [];
      this._devicesByUser.set(userId, list);
    }
    if (list.length >= this.limits.maxDevicesPerUser) {
      // Only evict oldest offline non-blocked hidden device; otherwise reject to prevent bypass/churn
      const evictIdx = list.findIndex((d) => d.hidden && !d.blocked);
      if (evictIdx >= 0) {
        const evicted = list.splice(evictIdx, 1)[0];
        this._devicesByKey.delete(this._deviceKey(userId, evicted.deviceId));
        this.data.devices = this.data.devices.filter((d) => !(d.userId === userId && d.deviceId === evicted.deviceId));
      } else {
        const err = new Error('Maximum device limit reached for this account.');
        err.code = 'DEVICE_LIMIT_REACHED';
        throw err;
      }
    }

    const dev = {
      userId,
      deviceId,
      deviceName,
      platform,
      role: role || (platform === 'android' || platform === 'ios' ? 'mobile' : 'desktop'),
      blocked: false,
      blockedAt: null,
      hidden: false,
      hiddenAt: null,
      micAllowed: true,
      lastSeenAt: now,
    };
    this.data.devices.push(dev);
    this._devicesByKey.set(key, dev);
    list.push(dev);
    this._lastSeenFlushAt.set(key, now);
    this._save();
  }

  _formatDevice(dev) {
    return {
      deviceId: dev.deviceId,
      deviceName: dev.deviceName,
      platform: dev.platform,
      role: dev.role || (dev.platform === 'android' || dev.platform === 'ios' ? 'mobile' : 'desktop'),
      blocked: Boolean(dev.blocked),
      blockedAt: dev.blockedAt || null,
      hidden: Boolean(dev.hidden),
      hiddenAt: dev.hiddenAt || null,
      micAllowed: dev.micAllowed !== false,
      lastSeenAt: dev.lastSeenAt,
    };
  }

  isDeviceBlocked(userId, deviceId) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) return false;
    const dev = this._devicesByKey.get(this._deviceKey(userId, deviceId));
    return Boolean(dev && dev.blocked);
  }

  setDeviceBlocked(userId, deviceId, blocked) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) return null;
    const dev = this._devicesByKey.get(this._deviceKey(userId, deviceId));
    if (!dev) return null;
    dev.blocked = Boolean(blocked);
    dev.blockedAt = dev.blocked ? Date.now() : null;
    if (dev.blocked) {
      for (const rt of this.data.refreshTokens) {
        if (rt.userId === userId && rt.deviceId === deviceId && !rt.revoked) {
          rt.revoked = true;
        }
      }
    }
    this._save();
    return this._formatDevice(dev);
  }

  isDeviceMicAllowed(userId, deviceId) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) return true;
    const dev = this._devicesByKey.get(this._deviceKey(userId, deviceId));
    return !dev || dev.micAllowed !== false;
  }

  setDeviceMicAllowed(userId, deviceId, allowed) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) return null;
    const dev = this._devicesByKey.get(this._deviceKey(userId, deviceId));
    if (!dev) return null;
    dev.micAllowed = Boolean(allowed);
    this._save();
    return this._formatDevice(dev);
  }

  setDeviceHidden(userId, deviceId, hidden) {
    if (typeof deviceId !== 'string' || !deviceId || deviceId.includes('\0')) return null;
    const dev = this._devicesByKey.get(this._deviceKey(userId, deviceId));
    if (!dev) return null;
    dev.hidden = Boolean(hidden);
    dev.hiddenAt = dev.hidden ? Date.now() : null;
    this._save();
    return this._formatDevice(dev);
  }

  listDevices(userId) {
    const list = this._devicesByUser.get(userId);
    if (!list || list.length === 0) return [];
    return [...list]
      .sort((a, b) => b.lastSeenAt - a.lastSeenAt)
      .map((d) => this._formatDevice(d));
  }

  storeRefreshToken({ tokenHash, userId, deviceId, deviceName, platform, expiresAt }) {
    const now = Date.now();
    // Eagerly prune revoked/expired entries when growing large
    if (this.data.refreshTokens.length >= Math.floor(this.limits.maxTotalRefreshTokens * 0.8)) {
      this._pruneExpiredInMemory(now);
    }

    // Enforce per-user cap (evict oldest active token for that user)
    let userActiveCount = 0;
    let oldestIdx = -1;
    let oldestCreated = Infinity;
    for (let i = 0; i < this.data.refreshTokens.length; i += 1) {
      const rt = this.data.refreshTokens[i];
      if (rt.userId === userId && !rt.revoked && rt.expiresAt >= now) {
        userActiveCount += 1;
        if (rt.createdAt < oldestCreated) {
          oldestCreated = rt.createdAt;
          oldestIdx = i;
        }
      }
    }
    if (userActiveCount >= this.limits.maxRefreshTokensPerUser && oldestIdx >= 0) {
      const removed = this.data.refreshTokens.splice(oldestIdx, 1)[0];
      this._tokensByHash.delete(removed.tokenHash);
    }

    // Global cap safety net
    while (this.data.refreshTokens.length >= this.limits.maxTotalRefreshTokens) {
      const dropped = this.data.refreshTokens.shift();
      if (dropped) this._tokensByHash.delete(dropped.tokenHash);
    }

    const entry = {
      tokenHash,
      userId,
      deviceId,
      deviceName,
      platform,
      expiresAt,
      createdAt: now,
      revoked: false,
    };
    this.data.refreshTokens.push(entry);
    this._tokensByHash.set(tokenHash, entry);
    this._save();
  }

  findRefreshToken(tokenHash) {
    const rt = this._tokensByHash.get(tokenHash);
    return rt ? { ...rt } : null;
  }

  revokeRefreshToken(tokenHash) {
    const rt = this._tokensByHash.get(tokenHash);
    if (rt && !rt.revoked) {
      rt.revoked = true;
      this._save();
    }
  }

  _pruneExpiredInMemory(now) {
    const before = this.data.refreshTokens.length;
    this.data.refreshTokens = this.data.refreshTokens.filter(
      (t) => !t.revoked && t.expiresAt >= now,
    );
    if (this.data.refreshTokens.length !== before) {
      this._tokensByHash.clear();
      for (const rt of this.data.refreshTokens) {
        this._tokensByHash.set(rt.tokenHash, rt);
      }
      return true;
    }
    return false;
  }

  pruneExpiredTokens() {
    if (this._pruneExpiredInMemory(Date.now())) {
      this._save();
    }
  }

  close() {
    // Nothing to close for pure JSON file store
  }
}

module.exports = { JsonStore };
