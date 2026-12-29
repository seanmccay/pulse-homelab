# syntax=docker/dockerfile:1
FROM ubuntu:24.04 AS build
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git clang lld llvm \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/lib/llvm-18/bin/wasm-ld /usr/local/bin/wasm-ld
RUN curl -fsSL https://raw.githubusercontent.com/anomalyco/blood/v0.0.25/tools/install/install.sh | sh -s -- --version 0.0.25
ENV PATH="/root/.blood/bin:${PATH}"
WORKDIR /src
COPY package.blood package.lock ./
COPY *.blood ./
COPY catalog ./catalog
COPY ui ./ui
COPY web ./web
RUN blood pkg lock && blood build pulse.main -o /out/pulse
RUN cd ui && blood pkg lock && blood build pulse.ui --emit cdylib --target wasm32-unknown-unknown -o /out/surface.wasm

FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl docker.io docker-compose-v2 tar tzdata tini \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /data/apps
WORKDIR /app
COPY --from=build /out/pulse /usr/local/bin/pulse
COPY --from=build /src/web /web
COPY --from=build /out/surface.wasm /web/surface.wasm
COPY catalog /catalog
ENV PULSE_PORT=8080 \
    PULSE_WEB_DIR=/web \
    PULSE_CATALOG_DIR=/catalog \
    PULSE_STACKS_DIR=/stacks \
    PULSE_APPS_DIR=/data/apps
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
  CMD curl -fsS http://127.0.0.1:8080/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["pulse"]
