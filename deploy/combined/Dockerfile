# mt5-trader + ai-bot BİRLEŞİK tek servis imajı (bkz. docs/COMBINED.md).
#
# Kök Dockerfile'ın birebir aynısı + ai-bot paketi. ai-bot, mt5-trader'ın stack'ine
# plugins/ai_bot_local.py üzerinden ai_bot.setup(stack, bot) ile bağlanır (AI_BOT_ENABLED=true).
# Kök Dockerfile değişirse bunu da güncelle (tests/test_repo.py iki dosyanın ortak kısmını denetler).
#
# ai-bot kaynağı (ARG AI_BOT_SRC):
#   - derleme bağlamındaki bir klasör (varsayılan: vendor/ai-bot), ya da
#   - bir git adresi (https://.../km-ai.git), AI_BOT_REF dalı/etiketi ile.
#   docker build -f deploy/combined/Dockerfile -t mt5-ai .
#   docker build -f deploy/combined/Dockerfile --build-arg AI_BOT_SRC=https://github.com/<kullanici>/km-ai.git -t mt5-ai .
# DURUM: bu imaj henüz build EDİLMEDİ (ai-bot reposu yayında değil).

FROM debian:trixie-slim AS aibot
ARG AI_BOT_SRC=vendor/ai-bot
ARG AI_BOT_REF=main
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY vendor /vendor
RUN set -eu; \
    case "$AI_BOT_SRC" in \
      http://*|https://*|git@*) git clone --depth 1 --branch "$AI_BOT_REF" "$AI_BOT_SRC" /src/ai-bot ;; \
      *) test -d "/$AI_BOT_SRC" || { echo "ai-bot kaynağı yok: $AI_BOT_SRC (vendor/ai-bot'a koy ya da git adresi ver)" >&2; exit 1; }; \
         cp -a "/$AI_BOT_SRC" /src/ai-bot ;; \
    esac; \
    test -f /src/ai-bot/pyproject.toml || { echo "ai-bot kaynağında pyproject.toml yok" >&2; exit 1; }

FROM debian:trixie-slim

ARG WINE_VERSION=11.21
ARG WINE_SHA256=33f3c5b56b1deb8f6725539ea006f27b5d781b3b4ae6a8a1f492d8af4fb9dc83

ENV LANG=C.UTF-8 \
    DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/wine/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# Uzak ekran + süreç yöneticisi + Python + Wine'ın çalışma zamanı kütüphaneleri (yalnız 64 bit)
RUN apt-get update \
    && apt-get -y upgrade \
    && apt-get install -y --no-install-recommends \
         xvfb x11vnc openbox novnc websockify supervisor fonts-dejavu-core \
         python3 python3-venv bash curl ca-certificates xz-utils procps util-linux \
         libfreetype6 libfontconfig1 libx11-6 libxext6 libxrender1 libxrandr2 libxi6 \
         libxcursor1 libxcomposite1 libxinerama1 libxfixes3 libxxf86vm1 libxkbcommon0 \
         libgnutls30t64 libgl1 libegl1 libgl1-mesa-dri libglx-mesa0 libvulkan1 libdbus-1-3 libasound2t64 libunwind8 \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL -o /tmp/wine.tar.xz \
         "https://github.com/Kron4ek/Wine-Builds/releases/download/${WINE_VERSION}/wine-${WINE_VERSION}-amd64-wow64.tar.xz" \
    && echo "${WINE_SHA256}  /tmp/wine.tar.xz" | sha256sum -c - \
    && mkdir -p /opt/wine \
    && tar -xJf /tmp/wine.tar.xz -C /opt/wine --strip-components=1 \
    && rm -f /tmp/wine.tar.xz \
    && wine --version

# --- mt5-trader çekirdeği (vendor edilmiş stack_kit ile)
COPY pyproject.toml README.md /tmp/app/
COPY src /tmp/app/src
COPY stack_kit /tmp/app/stack_kit
COPY stack_ui /tmp/app/stack_ui
RUN python3 -m venv /opt/mt5-trader \
    && /opt/mt5-trader/bin/python -m pip install /tmp/app \
    && rm -rf /tmp/app

# --- ai-bot paketi (ai_bot.setup(stack, bot) sözleşmesi). Kendi stack_kit kopyasını getirirse
# mt5-trader'ınki yeniden kurulur ki iki stack aynı kit'i kullansın.
COPY --from=aibot /src/ai-bot /tmp/ai-bot
RUN /opt/mt5-trader/bin/python -m pip install /tmp/ai-bot \
    && rm -rf /tmp/ai-bot
COPY stack_kit /tmp/kit/stack_kit
RUN cp -a /tmp/kit/stack_kit/. "$(/opt/mt5-trader/bin/python -c 'import stack_kit,os;print(os.path.dirname(stack_kit.__file__))')/" \
    && rm -rf /tmp/kit

# --- plugin'ler, EA ve betikler
COPY plugins /app/plugins
COPY experts /app/experts
COPY strategies /app/strategies
COPY mt5/KomutaBridgeEA.mq5 /komuta/KomutaBridgeEA.mq5
COPY deploy/mt5/entrypoint.sh deploy/mt5/start-mt5.sh deploy/mt5/ea-once.sh deploy/mt5/install-ea.sh deploy/mt5/install-bots.sh /komuta/
COPY deploy/mt5/supervisord.conf deploy/mt5/mt5-settings.py deploy/mt5/chart-tidy.py deploy/mt5/broker-symbols.json /komuta/
RUN chmod 755 /komuta/*.sh \
    && chmod 644 /komuta/KomutaBridgeEA.mq5 /komuta/supervisord.conf /komuta/mt5-settings.py /komuta/chart-tidy.py /komuta/broker-symbols.json \
    && rm -f /usr/share/novnc/index.html \
    && printf '<!doctype html><meta http-equiv="refresh" content="0; url=vnc.html?autoconnect=1&resize=scale&reconnect=1">\n' \
       > /usr/share/novnc/index.html \
    && useradd -u 1000 -m -d /home/trader -s /bin/bash trader \
    && mkdir -p /config /tmp/.X11-unix && chown 1000:1000 /config && chmod 1777 /tmp/.X11-unix \
    && chown -R 1000:1000 /app

ENV HOME=/config \
    WINEPREFIX=/config/.wine \
    WINEDEBUG=-all \
    DISPLAY=:1 \
    STACK_NAME=mt5-trader \
    PLUGINS_DIR=/app/plugins \
    EXPERTS_DIRS=/app/experts:/config/mt5-trader/experts \
    STRATEGIES_DIR=/app/strategies \
    HTTP_HOST=127.0.0.1 \
    HTTP_PORT=8081 \
    EA_HOST=127.0.0.1 \
    EA_PORT=8080 \
    KOMUTA_EA_WAIT_MIN=90 \
    KOMUTA_EA_COMPILE=1 \
    AI_BOT_ENABLED=true \
    BRIDGE_MT5_URL=local

USER 1000
EXPOSE 3000 8081
VOLUME /config
ENTRYPOINT ["/komuta/entrypoint.sh"]
