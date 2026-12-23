FROM node:22-alpine
WORKDIR /app
COPY server ./server
ENV NODE_ENV=production PORT=8787
USER node
EXPOSE 8787
HEALTHCHECK --interval=15s --timeout=5s CMD wget -qO- http://127.0.0.1:8787/api/live/health >/dev/null || exit 1
CMD ["node", "server/index.mjs"]
