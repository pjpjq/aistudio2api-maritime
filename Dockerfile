FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates fonts-liberation libasound2 libatk-bridge2.0-0 libatk1.0-0 \
    libcairo2 libdbus-1-3 libdbus-glib-1-2 libdrm2 libgbm1 libgtk-3-0 \
    libnspr4 libnss3 libpango-1.0-0 libx11-6 libx11-xcb1 libxcb1 \
    libxcomposite1 libxdamage1 libxfixes3 libxkbcommon0 libxrandr2 libxss1 \
    libxt6 libxtst6 libegl1 libegl-mesa0 libgl1-mesa-dri xvfb python3 curl libarchive-tools && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ARG AISTUDIO_VERSION=v0.3.18
ARG AISTUDIO_SHA256=ecf8568f290262e1bcc33140599ddfd302f67e616c2f23680eb2059b4a2e6e24
ARG CAMOUFOX_URL=https://github.com/Mag1cFall/camoufox/releases/download/v159.0-beta.43-stealth.1/camoufox-159.0-beta.43-stealth.1-lin.x86_64.tar.zst
ARG CAMOUFOX_SHA256=9cf2b9b0b5d13eac4b1e923506145cb94a258f8e1c79ad3e6d4d7ddc0cb1d3a6
ARG CAMOUFOX_WIN_FONTS_URL=https://github.com/Mag1cFall/camoufox/releases/download/fonts-win-v1/camoufox-win-fonts-v1.tar.zst
ARG CAMOUFOX_WIN_FONTS_SHA256=b567a72274a91c42ca3f4ea9385797a83a41b529cc56913d2f01a12edcd2a43f
RUN curl -L --fail --retry 3 --retry-delay 2 \
      -o /tmp/aistudio2api.tar.gz \
      "https://github.com/Mag1cFall/AIStudio2API/releases/download/$AISTUDIO_VERSION/aistudio2api-$AISTUDIO_VERSION-linux-amd64.tar.gz" \
    && echo "$AISTUDIO_SHA256  /tmp/aistudio2api.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/aistudio2api.tar.gz -C /app --strip-components=1 "aistudio2api-$AISTUDIO_VERSION-linux-amd64/aistudio2api" \
    && rm -f /tmp/aistudio2api.tar.gz
COPY entrypoint.sh /app/entrypoint.sh
COPY maritime_proxy.py /app/maritime_proxy.py
COPY scripts/prepare_camoufox.py /app/prepare_camoufox.py
RUN set -eux; \
    mkdir -p /app/runtime /data/auth; \
    ln -s /data/aistudio2api/runtime/camoufox /app/runtime/camoufox; \
    chmod 755 /app/entrypoint.sh /app/aistudio2api
ENV AISTUDIO_AUTH_STATES=/data/auth
ENV CAMOUFOX_URL=$CAMOUFOX_URL CAMOUFOX_SHA256=$CAMOUFOX_SHA256 \
    CAMOUFOX_WIN_FONTS_URL=$CAMOUFOX_WIN_FONTS_URL \
    CAMOUFOX_WIN_FONTS_SHA256=$CAMOUFOX_WIN_FONTS_SHA256
ENTRYPOINT ["/app/entrypoint.sh"]
