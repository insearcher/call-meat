# The ChatGPT app is downloaded from OpenAI while you build. Do not publish the finished image: the app is not ours.
FROM debian:trixie-slim AS system
RUN apt-get update && apt-get install -y --no-install-recommends \
        at-spi2-core ca-certificates chromium curl dbus fonts-dejavu-core fonts-noto-color-emoji libglib2.0-bin novnc \
        openbox pulseaudio pulseaudio-utils python3 websockify x11vnc xauth xclip xdg-utils xvfb \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/
RUN useradd --create-home --uid 1000 meat && install -d -o meat -m 700 /data /app
ENV UV_LINK_MODE=copy UV_PYTHON=/usr/bin/python3 PATH=/app/.venv/bin:$PATH \
    CALL_MEAT_CONFIG=/data/config CALL_MEAT_DATA=/data/state CALL_MEAT_SCREEN_HOST=0.0.0.0
WORKDIR /app

# All tests with a local page instead of the ChatGPT app. The commands are in README.
FROM system AS test
USER meat
COPY --chown=meat . .
RUN uv sync --frozen --no-cache
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# The version that call-meat was tested with: another one may name its buttons differently. Newer versions and their
# checksums: https://persistent.oaistatic.com/codex-app-prod/linux/deb/dists/stable/main/binary-amd64/Packages (or arm64)
FROM system AS app
ARG CHATGPT=26.1218.51550
ARG SHA256_AMD64=cb236399f84e7c71f5507bf3c5f1bebed5e1d23e69c941ffd336899a00444201
ARG SHA256_ARM64=b5eeb77a556ae83bc573e1a1c756df1e4a126e8d1e34ab9777688a5e2eebec26
RUN arch=$(dpkg --print-architecture) \
    && curl -fsSL -o /tmp/chatgpt.deb \
        "https://persistent.oaistatic.com/codex-app-prod/linux/deb/pool/main/c/chatgpt/chatgpt_${CHATGPT}_$arch.deb" \
    && if [ "$arch" = amd64 ]; then sum=$SHA256_AMD64; else sum=$SHA256_ARM64; fi \
    && echo "$sum  /tmp/chatgpt.deb" | sha256sum -c - \
    && apt-get update && apt-get install -y --no-install-recommends /tmp/chatgpt.deb \
    && rm -rf /tmp/chatgpt.deb /var/lib/apt/lists/*

FROM app
USER meat
COPY --chown=meat pyproject.toml uv.lock README.md LICENSE ./
COPY --chown=meat src src
RUN uv sync --frozen --no-cache --no-dev
VOLUME /data
ENTRYPOINT ["call-meat"]
CMD ["serve"]
