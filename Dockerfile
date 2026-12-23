FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# The git commit the image was built from (docker build --build-arg COMMIT=$(git rev-parse HEAD)).
ARG COMMIT=unknown
ENV NEURON_DOCTOR_COMMIT=$COMMIT
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install ".[all]" && useradd --create-home --uid 10001 doctor && mkdir /data && chown doctor /data
USER doctor
VOLUME ["/data"]

# Healthy while the collector has written a heartbeat in the last hour.
HEALTHCHECK --interval=5m --timeout=10s --start-period=10m \
  CMD python -c "import json,time,sys; h=json.load(open('/data/heartbeat.json')); sys.exit(0 if time.time()-h['at']<3600 else 1)"

ENTRYPOINT ["neuron-doctor"]
CMD ["collect", "--config", "/config/config.yaml"]
