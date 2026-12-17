# Standalone Next.js frontend. The server proxies /api/* and /ws to BACKEND_URL at build time
# (rewrites are baked into the build), so pass the publicly reachable backend URL for your deployment,
# e.g. --build-arg BACKEND_URL=http://backend:8000 when both run in one compose network,
# or an external https URL when they are deployed separately.
FROM node:20-slim
WORKDIR /fe
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG BACKEND_URL=http://backend:8000
ENV BACKEND_URL=${BACKEND_URL} NEXT_TELEMETRY_DISABLED=1
RUN npm run build
EXPOSE 3000
CMD ["npm", "run", "start"]
