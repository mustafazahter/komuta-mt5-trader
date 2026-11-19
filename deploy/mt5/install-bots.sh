#!/bin/bash
# Barındırılan EA botlarını MT5'e kurar (algo katmanı, docs/EA-EKLEME.md).
#   Kaynaklar: /app/experts/<ad>/ (imaj) ve $HOME/mt5-trader/experts/<ad>/ (kalıcı disk; elle yükleme)
#   Hedef:     MQL5/Experts/KomutaBots/<ad>/   (.set ön ayarları MQL5/Presets/)
#   .mq5 dosyaları MetaEditor ile başsız derlenir; sonuç logda "[komuta-bots]" satırları.
# Elle: docker exec <konteyner> /komuta/install-bots.sh
set -u
log() { echo "[komuta-bots] $(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"; }

PREFIX="${WINEPREFIX:-$HOME/.wine}"
MT5_DIR="$PREFIX/drive_c/Program Files/MetaTrader 5"
EDITOR="$MT5_DIR/MetaEditor64.exe"
[ -f "$EDITOR" ] || { log "MetaTrader 5 kurulu değil; botlar kurulmadı"; exit 0; }

found=0
for src in /app/experts "$HOME/mt5-trader/experts"; do
    [ -d "$src" ] || continue
    for dir in "$src"/*/; do
        [ -f "$dir/bot.yaml" ] || continue
        name="$(basename "$dir")"
        case "$name" in *[!A-Za-z0-9_-]*) log "atlandı (geçersiz klasör adı): $name"; continue ;; esac
        dest="$MT5_DIR/MQL5/Experts/KomutaBots/$name"
        mkdir -p "$dest" "$MT5_DIR/MQL5/Presets"
        shopt -s nullglob
        for f in "$dir"/*.ex5 "$dir"/*.mq5 "$dir"/*.mqh; do cp -f "$f" "$dest/"; found=1; done
        for f in "$dir"/*.set; do cp -f "$f" "$MT5_DIR/MQL5/Presets/"; done
        for mq5 in "$dest"/*.mq5; do
            stem="$(basename "$mq5" .mq5)"
            rel="MQL5\\Experts\\KomutaBots\\$name\\$stem"
            rm -f "$dest/$stem.log"
            ( cd "$MT5_DIR" && WINEDEBUG=-all timeout 300 wine "$EDITOR" "/compile:$rel.mq5" "/log:$rel.log" ) >/dev/null 2>&1
            if [ -f "$dest/$stem.log" ] && tr -d '\000\r\377\376' < "$dest/$stem.log" | grep -q 'Result: 0 errors'; then
                log "$name/$stem.mq5 derlendi"
            else
                log "$name/$stem.mq5 DERLENEMEDİ; MetaEditor günlüğü:"
                [ -f "$dest/$stem.log" ] && tr -d '\000\r\377\376' < "$dest/$stem.log" | grep -v '^[[:space:]]*$' \
                    | tail -n 15 | sed 's/^/[komuta-bots]   /'
            fi
        done
        shopt -u nullglob
        log "bot kuruldu: $name -> MQL5/Experts/KomutaBots/$name"
    done
done
[ "$found" = "1" ] || log "kurulacak EA dosyası yok (experts/<ad>/ içine .ex5 veya .mq5 koy)"
exit 0
