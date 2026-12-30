# syntax=docker/dockerfile:1.7

# Stage 1: Install & prune production-only dependencies
FROM node:22-alpine AS deps
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund \
    && npm cache clean --force \
    && find node_modules -type f \( \
         -name "*.md" -o -name "*.markdown" -o -name "*.ts" -o -name "*.map" \
         -o -name "LICENSE*" -o -name "LICENCE*" -o -name "CHANGELOG*" \
         -o -name "HISTORY*" -o -name ".npmignore" -o -name ".eslintrc*" \
       \) -delete \
    && find node_modules -type d \( -name "test" -o -name "tests" -o -name "__tests__" -o -name "docs" \) -exec rm -rf {} + 2>/dev/null || true

# Stage 2: Ultra-minimal Alpine runtime (no DB, no npm/npx/yarn/corepack, non-root, capped heap)
FROM alpine:3.21 AS runner
RUN apk add --no-cache libstdc++ libgcc \
    && addgroup -g 1000 node \
    && adduser -u 1000 -G node -s /bin/sh -D node \
    && mkdir -p /app/data \
    && chown -R node:node /app

COPY --from=deps /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --chown=node:node package.json ./package.json
COPY --chown=node:node src/index.js src/config.js src/store.js src/auth.js ./src/
COPY --chown=node:node src/routes ./src/routes
COPY --chown=node:node src/socket ./src/socket

USER node

ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=3000 \
    STORE_PATH=/app/data/store.json \
    NODE_OPTIONS="--max-old-space-size=64"

EXPOSE 3000

HEALTHCHECK --interval=60s --timeout=4s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||3000)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "src/index.js"]
