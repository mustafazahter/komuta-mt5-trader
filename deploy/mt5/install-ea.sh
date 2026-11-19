#!/bin/bash
# KomutaBridgeEA'yı /config hacmindeki MT5 kurulumuna kopyalar ve başsız (headless) derlemeyi dener.
# tradegram'ın çalışan deploy/mt5/init/install-ea.sh betiğinden uyarlandı (adlar ve yollar değişti).
#
# - MT5 ilk açılışta GUI oturumunda kurulur; kurulum bitene kadar bekler (en fazla KOMUTA_EA_WAIT_MIN dk).
# - Kaynak değişmediyse ve .ex5 güncelse hiçbir şey yapmaz (idempotent).
# - Hiçbir durumda sonsuza kadar beklemez; hata olursa loglar ve çıkar.
# - Elle çalıştırmak için: docker exec <konteyner> /komuta/install-ea.sh
#
# Root olarak çalışırsa Wine komutları "abc" kullanıcısıyla, normal kullanıcı olarak çalışırsa doğrudan çalışır.

set -u

SRC="/komuta/KomutaBridgeEA.mq5"
WINEPREFIX_DIR="${WINEPREFIX:-${HOME:-/config}/.wine}"
MT5_DIR="${WINEPREFIX_DIR}/drive_c/Program Files/MetaTrader 5"
TERMINAL="${MT5_DIR}/terminal64.exe"
EDITOR="${MT5_DIR}/MetaEditor64.exe"
STDLIB_MARKER="${MT5_DIR}/MQL5/Include/Trade/Trade.mqh"
REL_DIR="MQL5/Experts/Komuta"
STATE_DIR="${HOME:-/config}/mt5-trader"
STAMP="${STATE_DIR}/ea-compiled.sha256"
WAIT_MIN="${KOMUTA_EA_WAIT_MIN:-60}"
DO_COMPILE="${KOMUTA_EA_COMPILE:-1}"
RUN_USER="${KOMUTA_RUN_USER:-abc}"
X_SOCKET="${KOMUTA_X_SOCKET:-/tmp/.X11-unix/X1}"

log() { echo "[komuta-ea] $(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"; }

# --- aynı anda iki kopya çalışmasın
exec 9>/tmp/komuta-ea.lock
if command -v flock >/dev/null 2>&1; then
    if ! flock -n 9; then
        log "another install run is in progress, exiting"
        exit 0
    fi
fi

if [ ! -f "$SRC" ]; then
    log "source $SRC not found in the image, nothing to do"
    exit 1
fi

case "$WAIT_MIN" in
    ''|*[!0-9]*) WAIT_MIN=60 ;;
esac

# --- komutu abc kullanıcısı olarak çalıştır (s6-overlay aracı)
as_user() {
    if [ "$(id -u)" != "0" ]; then
        "$@"
        return
    fi
    if command -v s6-setuidgid >/dev/null 2>&1; then
        s6-setuidgid "$RUN_USER" "$@"
    elif [ -x /command/s6-setuidgid ]; then
        /command/s6-setuidgid "$RUN_USER" "$@"
    else
        log "s6-setuidgid not found, cannot run wine as $RUN_USER"
        return 1
    fi
}

installer_running() {
    pgrep -f "mt5setup.exe" >/dev/null 2>&1
}

mt5_ready() {
    [ -f "$TERMINAL" ] && [ -f "$EDITOR" ] && [ -f "$STDLIB_MARKER" ] && ! installer_running
}

# --- 1) MT5 kurulumunu bekle
deadline=$(( $(date +%s) + WAIT_MIN * 60 ))
if ! mt5_ready; then
    log "waiting for MetaTrader 5 to be installed (up to ${WAIT_MIN} min)..."
    while ! mt5_ready; do
        if [ "$(date +%s)" -ge "$deadline" ]; then
            log "MetaTrader 5 is not installed after ${WAIT_MIN} min; giving up."
            log "Restart the container or run /komuta/install-ea.sh manually once MT5 is installed."
            exit 1
        fi
        sleep 10
    done
    # kurulum yeni bittiyse dosyaların yerine oturması için kısa bekleme
    log "MetaTrader 5 found, waiting 30 s for the installation to settle"
    sleep 30
fi

# --- 2) hedef MQL5 klasörleri: kurulum klasörü + varsa AppData veri klasörleri
targets=("${MT5_DIR}/MQL5")
while IFS= read -r -d '' d; do
    targets+=("$d")
done < <(find "${WINEPREFIX_DIR}/drive_c/users" -maxdepth 7 -type d -path "*MetaQuotes/Terminal/*/MQL5" -print0 2>/dev/null)

src_hash="$(sha256sum "$SRC" | awk '{print $1}')"
changed=0
for t in "${targets[@]}"; do
    dest_dir="${t}/Experts/Komuta"
    dest="${dest_dir}/KomutaBridgeEA.mq5"
    mkdir -p "$dest_dir"
    if [ -f "$dest" ] && cmp -s "$SRC" "$dest"; then
        log "up to date: $dest"
    else
        cp -f "$SRC" "$dest"
        log "copied EA source to: $dest"
        changed=1
    fi
    chown -R "$RUN_USER:$RUN_USER" "$dest_dir" 2>/dev/null || true
done

if [ "$DO_COMPILE" != "1" ]; then
    log "KOMUTA_EA_COMPILE=$DO_COMPILE, skipping compile (compile in MetaEditor via VNC: F7)"
    exit 0
fi

primary_src="${MT5_DIR}/${REL_DIR}/KomutaBridgeEA.mq5"
primary_ex5="${MT5_DIR}/${REL_DIR}/KomutaBridgeEA.ex5"
primary_log="${MT5_DIR}/${REL_DIR}/KomutaBridgeEA.log"

if [ "$changed" = "0" ] && [ -f "$primary_ex5" ] && [ "$primary_ex5" -nt "$primary_src" ] \
   && [ -f "$STAMP" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$src_hash" ]; then
    log "compiled EA is up to date, nothing to do"
    exit 0
fi

# --- 3) X ekranını bekle (Wine için), en fazla 5 dk
for _ in $(seq 1 60); do
    [ -S "$X_SOCKET" ] && break
    sleep 5
done
[ -S "$X_SOCKET" ] || log "X display socket not found, trying to compile anyway"

# --- 4) başsız derleme
compile_once() {
    # $1: /compile argümanı, $2: /log argümanı
    # Eski .ex5 SİLİNMEZ: terminal açıkken dosya kaybolursa MT5 EA'yı grafikten kaldırır.
    # Başarı, MetaEditor günlüğündeki "0 errors" satırı ve .ex5'in kaynaktan yeni olmasıyla anlaşılır.
    rm -f "$primary_log"
    (
        cd "$MT5_DIR" || exit 1
        as_user env HOME="${HOME:-/config}" WINEPREFIX="$WINEPREFIX_DIR" WINEDEBUG=-all DISPLAY="${DISPLAY:-:1}" \
            bash -c 'with_t() { if command -v timeout >/dev/null 2>&1; then timeout 300 "$@"; else "$@"; fi; }; with_t wine "$0" "$1" "$2"' \
            "$EDITOR" "$1" "$2"
    ) >/dev/null 2>&1
    [ -f "$primary_ex5" ] && [ "$primary_ex5" -nt "$primary_src" ] && [ -f "$primary_log" ] \
        && tr -d '\000\r\377\376' < "$primary_log" | grep -q 'Result: 0 errors'
}

show_log() {
    if [ -f "$primary_log" ]; then
        # MetaEditor logu UTF-16LE yazar; okunabilir hale getir
        tr -d '\000\r\377\376' < "$primary_log" | grep -v '^[[:space:]]*$' | tail -n 25 | while IFS= read -r line; do
            log "  metaeditor: $line"
        done
    else
        log "  (no MetaEditor log produced)"
    fi
}

log "compiling KomutaBridgeEA headless with MetaEditor..."
# derleme başarısız olursa çalışan eski EA kaybolmasın: yedeği geri konur
backup="${STATE_DIR}/KomutaBridgeEA.ex5.bak"
mkdir -p "$STATE_DIR"
[ -f "$primary_ex5" ] && cp -f "$primary_ex5" "$backup"
ok=0
# önce boşluksuz göreli yol (çalışma klasörü: MT5 kurulum klasörü)
if compile_once '/compile:MQL5\Experts\Komuta\KomutaBridgeEA.mq5' '/log:MQL5\Experts\Komuta\KomutaBridgeEA.log' 2>/dev/null; then
    ok=1
else
    # yedek: tam Windows yolu
    win_dir='C:\Program Files\MetaTrader 5\MQL5\Experts\Komuta'
    if compile_once "/compile:${win_dir}\\KomutaBridgeEA.mq5" "/log:${win_dir}\\KomutaBridgeEA.log"; then
        ok=1
    fi
fi
show_log

if [ "$ok" = "1" ]; then
    log "compile OK: $primary_ex5"
    mkdir -p "$STATE_DIR"
    echo "$src_hash" > "$STAMP"
    # derlenmiş dosyayı diğer veri klasörlerine de koy
    for t in "${targets[@]}"; do
        dest_dir="${t}/Experts/Komuta"
        if [ "${dest_dir}/KomutaBridgeEA.ex5" != "$primary_ex5" ]; then
            cp -f "$primary_ex5" "${dest_dir}/KomutaBridgeEA.ex5" && log "copied compiled EA to: ${dest_dir}"
            chown "$RUN_USER:$RUN_USER" "${dest_dir}/KomutaBridgeEA.ex5" 2>/dev/null || true
        fi
    done
    exit 0
fi

if [ -f "$backup" ]; then
    cp -f "$backup" "$primary_ex5" && log "headless compile FAILED; the previous compiled EA was put back"
fi
log "headless compile FAILED. Fallback: open the VNC page, MetaEditor (F4) > Experts/Komuta/KomutaBridgeEA.mq5 > Compile (F7)."
exit 1
