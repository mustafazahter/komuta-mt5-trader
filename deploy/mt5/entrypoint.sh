#!/bin/bash
# Konteyner girişi (uid 1000). Ortamı hazırlar ve supervisord'u başlatır.
# tradegram'ın çalışan deploy/tradegram/entrypoint.sh betiğinden uyarlandı.
set -u

log() { echo "[entrypoint] $*"; }

# Kalıcı disk yazılabilir değilse geçici klasöre düş (veriler yeniden başlatmada kaybolur).
if ! mkdir -p "$HOME/mt5-trader" 2>/dev/null || [ ! -w "$HOME" ]; then
    log "UYARI: $HOME yazılabilir değil (uid $(id -u)); geçici /tmp/home kullanılıyor, veriler kalıcı DEĞİL."
    export HOME=/tmp/home WINEPREFIX=/tmp/home/.wine
    mkdir -p "$HOME/mt5-trader"
fi
export DATA_DIR="${DATA_DIR:-$HOME/mt5-trader}"

# EA <-> çekirdek anahtarı. Komuta'da ea-token secret'ından gelir; yoksa bu açılış için üretilir
# (start-mt5.sh aynı değeri EA'nın token dosyasına yazar, çekirdek aynı ortamı devralır).
if [ -z "${EA_TOKEN:-}" ]; then
    EA_TOKEN="$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | head -c 32)"
    export EA_TOKEN
    log "EA_TOKEN verilmedi; bu açılış için rastgele üretildi (değer gösterilmez)."
fi

# Uzak ekran şifresi zorunlu
mkdir -p "$HOME/.vnc"
if [ -z "${PASSWORD:-}" ]; then
    log "HATA: PASSWORD boş; uzak ekran şifresiz açılmaz. Rastgele şifre atandı, uzak ekran fiilen kapalı."
    PASSWORD="$(head -c 24 /dev/urandom | base64)"
fi
x11vnc -storepasswd "$PASSWORD" "$HOME/.vnc/passwd" >/dev/null 2>&1
unset PASSWORD

mkdir -p /tmp/supervisor
log "HOME=$HOME DATA_DIR=$DATA_DIR MODE=${MODE:-demo}"
exec supervisord -n -c /komuta/supervisord.conf
