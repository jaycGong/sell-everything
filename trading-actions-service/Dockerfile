# ---- Build Stage ----
FROM node:20-slim AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install

COPY tsconfig.json ./
COPY src ./src

RUN npm run build

# ---- Runtime Stage ----
FROM node:20-slim AS runtime

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install --omit=dev

COPY --from=builder /app/dist ./dist
COPY --from=builder /app/src/migrations ./migrations

ENV NODE_ENV=production
ENV PORT=3100

EXPOSE 3100

# 启动前自动执行数据库迁移
CMD ["sh", "-c", "node dist/migrate.js && node dist/index.js"]
