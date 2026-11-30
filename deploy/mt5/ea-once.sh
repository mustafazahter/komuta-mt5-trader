#!/bin/bash
# EA'yı bir kez kur/derle, sonra MT5'in kendi günlüklerini (Experts ve Journal) servis loguna aktar.
# tradegram'ın çalışan deploy/tradegram/ea-once.sh betiğinden uyarlandı (EA bekçisi dahil).
# Uzak ekrana bakmadan EA'nın neden bağlanmadığı (WebRequest izni, init hatası vb.) görülebilsin.
/komuta/install-ea.sh
echo "[komuta-ea] kurulum betiği bitti (çıkış $?); MT5 günlükleri izleniyor"
/komuta/install-bots.sh

MT5_DIR="${WINEPREFIX:-$HOME/.wine}/drive_c/Program Files/MetaTrader 5"
declare -A seen

forward() {
    # $1: günlük klasörü (büyük/küçük harf fark etmez), $2: önek. En yeni .log dosyasının yeni satırları
    # yazılır (UTF-16LE).
    local f n total
    f="$(find "$(dirname "$1")" -maxdepth 2 -ipath "$1/*.log" -printf '%T@ %p\n' 2>/dev/null \
        | sort -rn | head -n 1 | cut -d' ' -f2-)"
    [ -n "$f" ] && [ -f "$f" ] || return 0
    total=$(iconv -f UTF-16LE -t UTF-8 "$f" 2>/dev/null | tr -d '\r' | wc -l)
    n=${seen[$f]:-0}
    if [ "$total" -gt "$n" ]; then
        iconv -f UTF-16LE -t UTF-8 "$f" 2>/dev/null | tr -d '\r' | tail -n +"$((n + 1))" | tail -n 60 \
            | sed "s/^/[$2] /"
        seen[$f]=$total
    fi
}

# Dışarıya erişim testi: MT5'in MetaQuotes servislerine (kurum kurulumları dahil) ulaşıp ulaşamadığı
python3 - <<'PY' | sed 's/^/[net-check] /'
import socket, time
for host in ("download.mql5.com", "www.mql5.com", "www.metaquotes.net", "api.telegram.org"):
    t = time.time()
    try:
        ip = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)[0][4][0]
    except Exception as exc:
        print(f"{host}: DNS hatası {exc}")
        continue
    try:
        socket.create_connection((ip, 443), timeout=8).close()
        print(f"{host} ({ip}): 443 açık, {int((time.time() - t) * 1000)} ms")
    except Exception as exc:
        print(f"{host} ({ip}): bağlanamadı {exc}")
# Sertifika iptal denetimi (OCSP/CRL) düz HTTP, port 80 kullanır
import urllib.request
for url in ("http://example.com/", "http://status.rapidssl.com/", "http://crl3.digicert.com/RapidSSLTLSECCCAG1.crl"):
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            print(f"{url}: HTTP {r.status}")
    except Exception as exc:
        print(f"{url}: {exc!r}")
PY

# EA'nın çalıştığına dair dosya izleri ve MT5'in kullandığı uzman danışman ayarları (WebRequest izni)
sleep 120
find "$MT5_DIR/MQL5" -maxdepth 1 \( -iname logs -o -iname files \) -type d 2>/dev/null | while read -r d; do
    ls -la --time-style=+%m-%dT%H:%M "$d" 2>&1 | tail -n 8 | sed "s|^|[mt5-files] $(basename "$d"): |"
done
cini="$(find "$MT5_DIR" -maxdepth 2 -ipath '*/config/common.ini' 2>/dev/null | head -n 1)"
[ -n "$cini" ] && iconv -f UTF-16LE -t UTF-8 "$cini" 2>/dev/null | tr -d '\r' \
    | awk '/^\[/{s=$0} s=="[Experts]"' | sed "s|^|[mt5-settings] |"

# Kapsayıcının dışarıya açık TCP bağlantıları (Telegram 149.154.x de görünür). MT5'in işlem sunucusu adresi MT5_SERVER için gerekebilir:
# başlangıç ayarı sunucu adı değil adres:port ister). Değişince yazılır.
remote_peers() {
    python3 - <<'PY'
import socket, struct
peers = set()
for path in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        rows = open(path).read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        f = row.split()
        if f[3] not in ("01", "02"):  # ESTABLISHED, SYN_SENT (cevapsız bağlantı denemesi)
            continue
        ip_hex, port_hex = f[2].split(":")
        if len(ip_hex) == 8:
            ip = socket.inet_ntoa(struct.pack("<I", int(ip_hex, 16)))
        else:
            raw = bytes.fromhex(ip_hex)
            raw = b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4))
            ip = socket.inet_ntop(socket.AF_INET6, raw).replace("::ffff:", "")
        port = int(port_hex, 16)
        if ip.startswith("127.") or ip == "::1":
            continue
        peers.add(f"{ip}:{port}" + ("(cevapsız)" if f[3] == "02" else ""))
print(" ".join(sorted(peers)))
PY
}

# EA bekçisi: EA'nın grafiği kapanır ya da EA durursa çekirdeğe senkron gelmez. MT5 en az 5 dakikadır
# açıkken EA 3 dakikadır senkron yapmadıysa MT5 yeniden başlatılır; açılışta EA grafiğe yeniden
# bağlanır. En fazla 15 dakikada bir.
EA_SILENT_S=180
last_restart=0
ea_watch() {
    local pid up age now
    pid="$(pgrep -f 'terminal64.exe' | head -n 1)"
    [ -n "$pid" ] || return 0
    up=$(ps -o etimes= -p "$pid" 2>/dev/null | tr -d ' ')
    [ -n "$up" ] && [ "$up" -ge 300 ] || return 0
    age="$(curl -fsS --max-time 5 "http://127.0.0.1:${EA_PORT:-8080}/ea/status" 2>/dev/null \
        | python3 -c 'import json,sys; a=json.load(sys.stdin)["last_sync_age_s"]; print(-1 if a is None else int(a))' 2>/dev/null)"
    [ -n "$age" ] || return 0
    if [ "$age" -ge 0 ] && [ "$age" -lt "$EA_SILENT_S" ]; then
        return 0
    fi
    now=$(date +%s)
    [ $((now - last_restart)) -ge 900 ] || return 0
    last_restart=$now
    echo "[ea-watch] EA ${age} sn'dir senkron yapmadı (MT5 ${up} sn açık): MT5 yeniden başlatılıyor"
    supervisorctl -c /komuta/supervisord.conf restart mt5 2>&1 | sed 's/^/[ea-watch] /'
}

last_peers=""
n=0
while true; do
    forward "$MT5_DIR/MQL5/Logs" "mt5-experts"
    forward "$MT5_DIR/logs" "mt5-journal"
    [ $((n % 3)) -eq 1 ] && ea_watch
    if [ $((n % 3)) -eq 0 ]; then
        peers="$(remote_peers 2>/dev/null)"
        if [ -n "$peers" ] && [ "$peers" != "$last_peers" ]; then
            echo "[mt5-net] dış bağlantılar: $peers"
            last_peers="$peers"
        fi
    fi
    n=$((n + 1))
    sleep 20
done
