FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e
LABEL io.modelcontextprotocol.server.name="io.github.bmericc/cockpit-mcp-gateway"
WORKDIR /app
COPY requirements.txt requirements.lock ./
# cffi has no armv7l wheel: it is compiled on arm/v7 and the toolchain is removed afterwards
RUN set -e; \
    build_deps="gcc libc6-dev libffi-dev"; \
    arch="$(dpkg --print-architecture)"; \
    if [ "$arch" = armhf ]; then \
        apt-get update; \
        apt-get install -y --no-install-recommends $build_deps; \
    fi; \
    pip install --no-cache-dir --require-hashes -r requirements.lock; \
    if [ "$arch" = armhf ]; then \
        apt-mark manual libffi8; \
        apt-get purge -y --auto-remove $build_deps; \
        rm -rf /var/lib/apt/lists/*; \
    fi; \
    python -c "import bcrypt, cryptography.fernet as f; f.Fernet(f.Fernet.generate_key())"
COPY . .
CMD ["python", "main.py"]
