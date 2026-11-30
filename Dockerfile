# mt5-trader tek servis imajı (ek Linux yetkisi ve root gerektirmez).
#
# İçerik: Wine + MetaTrader 5, sanal ekran (Xvfb + openbox), tarayıcıdan uzak ekran
# (x11vnc + noVNC, port 3000), KomutaBridgeEA kurulumu/derlemesi ve mt5-trader çekirdeği (Python).
# Hepsi tek bir normal kullanıcıyla (uid 1000) supervisord altında çalışır.
#
# Taban: tradegram'ın ÇALIŞAN imajı (deploy/tradegram/Dockerfile). Tasarım belgesi
# gmag11/metatrader5_vnc:1.1 diyordu; tradegram o tabanı denedi ve bıraktı: o imajın Wine'ı
# yeni MT5'in kopya korumasında "A debugger has been found" hatası verir (Wine < 11.6, WineHQ 58043)
# ve root + s6 ister. Burada Debian 13 (trixie) + Kron4ek Wine 11.21 WoW64 kullanılır.
#
# Kalıcı veri HOME=/config altında: Wine öneki + MT5 + EA + mt5-trader veritabanı.
# Derleme bağlamı REPO KÖKÜDÜR:   docker build -t mt5-trader .
# Görüntü yalnız x86_64 (amd64) içindir.
#
# Portlar: 3000 noVNC (uzak ekran, PASSWORD ile). 8081 köprü/MCP (HTTP_HOST=127.0.0.1 varsayılanıyla
# dışarı kapalı). 8080 EA dinleyicisi YALNIZ 127.0.0.1 (çekirdek başka adrese bağlanmayı reddeder).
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
    KOMUTA_EA_COMPILE=1

USER 1000
EXPOSE 3000 8081
VOLUME /config
ENTRYPOINT ["/komuta/entrypoint.sh"]
