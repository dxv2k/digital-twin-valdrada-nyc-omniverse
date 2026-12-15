# The core's image: Python 3.12 and the runtime packages the core imports. Nothing else is copied in:
# docker-compose.yml mounts the repository, read-only, at /workspace/valdrada and runs core/serve.py from it.
FROM python:3.12-slim
WORKDIR /workspace
COPY core/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
WORKDIR /workspace/valdrada
