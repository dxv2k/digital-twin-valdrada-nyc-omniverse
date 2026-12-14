# The core's image: Node 22 and the three npm packages the core imports (three, earcut, pngjs). Nothing else is copied in:
# docker-compose.yml mounts the repository, read-only, at /workspace/valdrada and runs tools/core/serve.mjs from it.
#
# The packages go to /workspace/node_modules, one folder above the mounted repository. Node finds a package by walking up
# from the importing file, so the core resolves them there on a fresh clone (no npm on the host), while a node_modules
# folder inside the repository, if you have one, is found first.
FROM node:22-slim
WORKDIR /workspace
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
WORKDIR /workspace/valdrada
