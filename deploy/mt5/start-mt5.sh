#!/bin/bash
# MetaTrader 5'i Wine önekine kurar (ilk açılışta) ve terminali çalıştırır.
#
# tradegram'ın çalışan deploy/tradegram/start-mt5.sh betiğinden uyarlandı. Korunan çözümler:
#   - önek sahipliği (kalıcı diskin kökü başka uid'ye ait olabilir), Mono/Gecko sorusuz önek
#   - Windows 11 sürüm kaydı (MT5 kopya korumasının Wine'da yanlış "debugger" algısı; Wine >= 11.6)
#   - Wine sürümü değişince / MT5 yarım kalınca öneki bir kez baştan kurma
#   - aracı kurum sunucu listesi (servers.dat) kurumun kendi MT5 kurulumundan (BROKER_SERVERS), en fazla 3 deneme + saklanan kopya
#   - MT5 ayar klasörü adı "config" (büyük/küçük harf), common.ini'ye WebRequest izni (mt5-settings.py)
#   - başlangıç dosyası /tmp'de (şifre içerebilir), 60 sn sonra silinir
#   - EA grafikte yoksa bir kez bağlanır; ikinci kopya açılmaz; düzgün kapatma (grafik düzeni kaydedilir)
#   - hızlı kapanmada teşhis ve 30 sn bekleme
# tradegram'a özgü "bir kerelik" taşıma sıfırlamaları otomatik değil; MT5_REINSTALL=1 ve
# MT5_RESET_CONFIG=1 ile elle tetiklenir (docs/SETUP.md → Sorun giderme).
set -u
log() { echo "[mt5] $*"; }

PREFIX="${WINEPREFIX:-$HOME/.wine}"
MT5_EXE="$PREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe"
STATE="$HOME/mt5-trader"
EA_NAME="KomutaBridgeEA"
mkdir -p "$STATE"

# sanal ekranın açılmasını bekle
for _ in $(seq 1 30); do
    [ -S /tmp/.X11-unix/X1 ] && break
    sleep 1
done

# Wine öneki yolunun sahibi bu kullanıcı olmalı; kalıcı diskin kökü başka kullanıcıya ait olabilir
# ("'/config' is not owned by you"), bu yüzden önek klasörünü kendimiz oluştururuz.
mkdir -p "$PREFIX"

# Önek başka bir Wine sürümüyle oluşturulduysa baştan oluşturulur
# (yarım kalmış kurulum ve yeni Wine'ın izleri eski sürümde sorun çıkarmasın).
WINE_VER="$(wine --version 2>/dev/null)"
STAMP="$PREFIX/.komuta-wine-version"
# Ayrıca MT5 yarım kurulduysa (MQL5 kütüphanesi yok; ör. disk dolunca) önek baştan kurulur (bir kez).
MT5_STDLIB="$(dirname "$MT5_EXE")/MQL5/Include/Trade/Trade.mqh"
if [ -f "$PREFIX/system.reg" ] && { [ "$(cat "$STAMP" 2>/dev/null)" != "$WINE_VER" ] \
        || { [ -e "$MT5_EXE" ] && [ ! -f "$MT5_STDLIB" ] && [ ! -f "$STATE/.mt5-reinstalled" ]; }; }; then
    log "önek başka Wine sürümünden ya da MT5 yarım kurulu: önek ve MT5 baştan kurulacak"
    touch "$STATE/.mt5-reinstalled"
    wineserver -k >/dev/null 2>&1
    find "$PREFIX" -mindepth 1 -delete 2>/dev/null
fi

# Elle tetiklenen temiz kurulum. tradegram'da servis başka makineye taşınınca MT5'in makineye bağlı
# kimliği bozuldu (kayıtlı hesaplar silindi, MQL5.community girişi ve şirket araması çalışmadı;
# ayar klasörünü sıfırlamak yetmedi); temiz önek sorunu çözdü. Veritabanı önekin dışında kalır.
if [ "${MT5_REINSTALL:-0}" = "1" ] && [ -f "$PREFIX/system.reg" ] && [ ! -f "$STATE/.mt5-reinstall-done" ]; then
    touch "$STATE/.mt5-reinstall-done"
    log "MT5_REINSTALL=1: Wine öneki ve MT5 baştan kuruluyor (bir kez; tekrar için $STATE/.mt5-reinstall-done sil)"
    wineserver -k >/dev/null 2>&1
    find "$PREFIX" -mindepth 1 -delete 2>/dev/null
fi

if [ ! -f "$PREFIX/system.reg" ]; then
    log "Wine öneki oluşturuluyor: $PREFIX"
    # İlk kurulumda Wine, Mono/Gecko kurmak için ekranda soru penceresi açar ve beklerdi;
    # bu iki bileşeni kapatarak öneki sorusuz oluşturuyoruz (Mono aşağıda ayrıca kuruluyor).
    WINEDLLOVERRIDES="mscoree=d;mshtml=d" wineboot --init >/dev/null 2>&1
    WINEDLLOVERRIDES="mscoree=d;mshtml=d" wineserver -w
    echo "$WINE_VER" > "$STAMP"
fi

# MT5'in kopya koruması Windows 11'de sistem çağrı numaralarını gerçek ntdll'den okur;
# Windows 10'da kendi sabit numaralarını kullanır ve Wine'da yanlış "debugger" algılayabilir.
wine reg add "HKCU\\Software\\Wine" /v Version /d win11 /f >/dev/null 2>&1

if [ ! -e "$MT5_EXE" ]; then
    if [ ! -d "$PREFIX/drive_c/windows/mono" ]; then
        log "wine-mono kuruluyor"
        curl -fsSL -o /tmp/mono.msi https://dl.winehq.org/wine/wine-mono/8.0.0/wine-mono-8.0.0-x86.msi \
            && WINEDLLOVERRIDES=mscoree=d wine msiexec /i /tmp/mono.msi /qn \
            && wineserver -w
        rm -f /tmp/mono.msi
    fi
    log "MetaTrader 5 indiriliyor ve kuruluyor (birkaç dakika sürer)"
    curl -fsSL -o /tmp/mt5setup.exe https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe \
        && wine /tmp/mt5setup.exe /auto
    wineserver -w
    rm -f /tmp/mt5setup.exe
fi

# Aracı kurum sunucu listesi (BROKER_SERVERS). Temiz bir MT5 kurulumunda bazı kurumların (ör. Exness) sunucuları
# yoktur; sunucu adı tanınmaz ve giriş denenmez. Kurumun kendi MT5 kurulumu sunucularıyla gelir: bir kez kurulur,
# onun servers.dat dosyası bu terminalin ayar klasörüne kopyalanır ve kurum başına saklanır. Kurum ve kurulum adresi
# broker-symbols.json listesinden gelir (chart-tidy.py broker). Değerler:
#   auto (varsayılan) = imajın girdiği hesabın sunucusu (startup.ini Server=); o yoksa MT5 günlüğündeki son giriş.
#                       Yalnız bu İLK sunucu sayılır; kurumu listede yoksa hiçbir şey yapılmaz.
#   <anahtar> (exness, xm, hfm, ...) = o kurumun listesi;  0 = kapalı.
# Eski ad: BROKER_SERVERS boşsa EXNESS_SERVERS=1 -> exness, EXNESS_SERVERS=0 -> 0.
# Kurum başına en fazla 3 deneme (kurulum HTTPS ister). Liste kaybolursa ya da başka bir kurumun listesi yerindeyse
# saklanan kopya geri konur; ilk içe aktarmadan önceki liste bir kez servers.dat.orig olarak saklanır.
broker_servers() {
    local setting="${BROKER_SERVERS:-}" line reason key name url done tries keep current n pf stamp src exe
    if [ -z "$setting" ] && [ -n "${EXNESS_SERVERS:-}" ]; then
        if [ "$EXNESS_SERVERS" = "1" ]; then setting="exness"; else setting="0"; fi
    fi
    setting="${setting:-auto}"
    [ -f /komuta/chart-tidy.py ] || return 0
    line="$(BROKER_LOG_ROOT="$MT5_DIR" python3 /komuta/chart-tidy.py broker "$setting" \
        "$(grep -a -m1 '^Server=' "$INI_DIR/startup.ini" 2>/dev/null | cut -d= -f2- | tr -d '\r')" 2>/dev/null | tail -n 1)"
    IFS=$'\x1f' read -r reason key name url <<< "$line"
    case "$reason" in
        off) return 0 ;;
        auto:no-server) log "aracı kurum sunucu listesi: giriş sunucusu bilinmiyor, içe aktarma yok (yalnız VNC'den giriyorsan BROKER_SERVERS=<kurum>, ör. exness)"; return 0 ;;
        auto:none) log "aracı kurum sunucu listesi: sunucunun kurumu listede yok, içe aktarma yok (gerekirse MT5'te Dosya > Hesap Aç ile kurumu ara)"; return 0 ;;
        unknown) log "UYARI: BROKER_SERVERS=$setting tanınmadı; içe aktarma yok"; return 0 ;;
        auto:*|set) ;;
        *) return 0 ;;
    esac
    [ -n "$key" ] || return 0
    name="${name:-$key}"
    done="$STATE/.broker-servers-$key"
    keep="$STATE/broker-servers-$key.dat"
    tries="$STATE/.broker-servers-$key-tries"
    current="$STATE/.broker-servers-current"
    # eski Exness işaretleri (EXNESS_SERVERS dönemi) yeni adlara taşınır
    if [ "$key" = "exness" ]; then
        [ -f "$STATE/.exness-servers-v2" ] && [ ! -f "$done" ] && touch "$done"
        [ -f "$STATE/exness-servers.dat" ] && [ ! -f "$keep" ] && cp -f "$STATE/exness-servers.dat" "$keep"
        [ -f "$STATE/.exness-servers-v2" ] && [ ! -f "$current" ] && printf 'exness' > "$current"
    fi
    if [ -f "$done" ]; then
        if [ -f "$keep" ] && { [ ! -f "$CFG/servers.dat" ] || [ "$(cat "$current" 2>/dev/null)" != "$key" ]; }; then
            # liste kayboldu (ör. ayar klasörü sıfırlandı) ya da yerinde başka bir kurumun listesi var
            [ -f "$CFG/servers.dat" ] && [ ! -f "$CFG/servers.dat.orig" ] && cp -f "$CFG/servers.dat" "$CFG/servers.dat.orig"
            cp -f "$keep" "$CFG/servers.dat" && printf '%s' "$key" > "$current" \
                && log "$name sunucu listesi saklanan kopyadan geri kondu"
        elif [ ! -f "$keep" ] && [ -f "$CFG/servers.dat" ]; then
            cp -f "$CFG/servers.dat" "$keep"
        fi
        return 0
    fi
    if [ -z "$url" ]; then
        log "aracı kurum sunucu listesi: $name için doğrulanmış kurulum adresi yok; MT5'te Dosya > Hesap Aç ile kurumu ara"
        return 0
    fi
    pf="$PREFIX/drive_c/Program Files"
    # kurum başına bir kez oluşturulur: yarım kalan bir denemenin kurduğu terminalin listesi sonraki denemede de bulunur;
    # daha önce kurulmuş başka bir kurumun listesi ise hiç sayılmaz
    stamp="$STATE/.broker-servers-$key-stamp"
    [ -f "$stamp" ] || touch "$stamp"
    find_src() {
        find "$pf" -ipath '*/config/servers.dat' ! -path "$MT5_DIR/*" -newer "$stamp" -printf '%T@ %p\n' 2>/dev/null \
            | sort -rn | head -n 1 | cut -d' ' -f2-
    }
    src="$(find_src)"
    if [ -z "$src" ]; then
        n=$(cat "$tries" 2>/dev/null || echo 0)
        [ "$n" -ge 3 ] && return 0
        echo $((n + 1)) > "$tries"
        exe="/tmp/$(basename "$url")"
        log "$name MT5 kurulumu indiriliyor (yalnız sunucu listesi için; deneme $((n + 1))/3)"
        if ! curl -fsSL -o "$exe" "$url"; then
            log "UYARI: $name kurulumu indirilemedi"
            return 0
        fi
        WINEDEBUG=-all wine "$exe" /auto >/dev/null 2>&1 &
        # kurulum bitince kurumun terminali kendiliğinden açılır; sunucu listesi oluşunca kapatılır
        for _ in $(seq 1 60); do
            src="$(find_src)"
            [ -n "$src" ] && break
            sleep 10
        done
        sleep 20
        timeout 15 wine taskkill /f /im terminal64.exe >/dev/null 2>&1
        timeout 15 wine taskkill /f /im "$(basename "$exe")" >/dev/null 2>&1
        wineserver -k >/dev/null 2>&1
        rm -f "$exe"
        src="$(find_src)"
    fi
    if [ -n "$src" ] && [ -f "$src" ]; then
        # kullanıcının ilk listesi (aramayla eklenen sunucular dahil) bir kez saklanır, sonra hiç üzerine yazılmaz
        [ -f "$CFG/servers.dat" ] && [ ! -f "$CFG/servers.dat.orig" ] && cp -f "$CFG/servers.dat" "$CFG/servers.dat.orig"
        cp -f "$src" "$CFG/servers.dat"
        cp -f "$src" "$keep"
        printf '%s' "$key" > "$current"
        touch "$done"
        log "$name sunucu listesi kopyalandı: $src ($(stat -c %s "$src") bayt)"
    else
        log "UYARI: $name sunucu listesi oluşmadı; giriş için MT5 içinden kurum araması gerekebilir"
    fi
}

# EA token'ı: EA, EaToken girdisi boşsa MQL5\Files\komuta_ea_token.txt dosyasını okur.
# Kurulum klasörü, AppData veri klasörleri ve ortak (Common) klasör: hangisini kullanırsa kullansın bulsun.
write_ea_token() {
    local d
    [ -n "${EA_TOKEN:-}" ] || { log "UYARI: EA_TOKEN boş; EA çekirdeğe bağlanamaz"; return 0; }
    {
        printf '%s\n' "$MT5_DIR/MQL5/Files"
        find "$PREFIX/drive_c/users" -maxdepth 7 -type d -path "*MetaQuotes/Terminal/*/MQL5" 2>/dev/null \
            | sed 's|$|/Files|'
        find "$PREFIX/drive_c/users" -maxdepth 6 -type d -path "*MetaQuotes/Terminal/Common" 2>/dev/null \
            | sed 's|$|/Files|'
    } | while IFS= read -r d; do
        mkdir -p "$d" && (umask 077 && printf '%s' "$EA_TOKEN" > "$d/komuta_ea_token.txt")
    done
    log "EA token dosyası yazıldı (değer gösterilmez)"
}

if [ -e "$MT5_EXE" ]; then
    MT5_DIR="$(dirname "$MT5_EXE")"
    write_ea_token
    # Başlangıç dosyası kalıcı diske değil kapsayıcının geçici klasörüne yazılır (Wine'da Z:\tmp):
    # içinde hesap şifresi olabilir; terminal okuduktan sonra silinir.
    INI_DIR="/tmp/kb"
    mkdir -p "$INI_DIR" && chmod 700 "$INI_DIR"
    : > "$INI_DIR/startup.ini"
    chmod 600 "$INI_DIR/startup.ini"
    # Kayıtlı hesap şifresi makineye bağlıdır; servis başka sunucuda açılınca MT5 onu siler
    # ("Accounts deleted due security reason"). Hesap bilgileri verildiyse her açılışta girilir.
    # Öncelik: panel kurulum sihirbazında kaydedilen değer > ortam değişkeni. Yardımcı şifreyi yalnız bu dosyaya
    # yazar (ekrana/loga yazmaz); çalışmazsa aşağıdaki eski ortam değişkeni yolu kullanılır.
    # Hesap profilleri (MT5_DEMO_* / MT5_LIVE_*) varsa yardımcı her açılışta hesabı seçer: kayıtlı mod seçimi
    # (DATA_DIR/mode-state.json, HMAC denetimli; bekleyen hesap değişimi önce) > açılış MODE'u (live -> canlı, demo/dry
    # -> demo profili) > tek hesap. Çıkış 4: profil seçildi ama değeri güvensiz; çıkış 6: otomatik giriş kapalı (MT5_AUTO_LOGIN=false, hiçbir hesap yazılmaz); çıkış 5: bir profil var (panel ya da
    # ortam) ama hesap güvenle seçilemedi (yardımcı çökmesi dahil). 4/5: tek hesaba DÜŞÜLMEZ, giriş satırı yazılmaz;
    # MT5 kendi kayıtlı girişini kullanır ve çekirdeğin canlı hesap koruması (hesap parmak izi) karar verir.
    "${MT5_TRADER_PY:-/opt/mt5-trader/bin/python}" -m mt5_trader.runtime_config mt5-ini "$INI_DIR/startup.ini"
    ini_rc=$?
    if [ "$ini_rc" = "6" ]; then
        log "otomatik giriş kapalı (MT5_AUTO_LOGIN): giriş satırı yok, MT5 kayıtlı girişini kullanır (VNC ile giriş yap)"
    elif [ "$ini_rc" = "4" ] || [ "$ini_rc" = "5" ]; then
        log "UYARI: hesap profili güvenle seçilemedi (çıkış $ini_rc); giriş satırı yok, MT5 kayıtlı girişi kullanır; çekirdek canlı modu yalnız eşleşen hesapta açar"
    elif [ "$ini_rc" = "0" ] || [ "$ini_rc" = "3" ]; then
        :
    elif [ -n "${MT5_DEMO_LOGIN:-}${MT5_LIVE_LOGIN:-}" ]; then
        # profil tanımlıyken yanlış hesaba girmemek için eski tek hesap yoluna düşülmez
        log "UYARI: hesap profili yardımcısı çalışmadı; otomatik giriş atlandı (VNC ile kontrol et)"
    elif [ -n "${MT5_LOGIN:-}" ] && [ -n "${MT5_PASSWORD:-}" ] && [ -n "${MT5_SERVER:-}" ]; then
        printf '[Common]\r\nLogin=%s\r\nPassword=%s\r\nServer=%s\r\n' \
            "$MT5_LOGIN" "$MT5_PASSWORD" "$MT5_SERVER" >> "$INI_DIR/startup.ini"
        log "hesap bilgileri başlangıç dosyasında: $MT5_LOGIN @ $MT5_SERVER"
    else
        log "MT5_LOGIN / MT5_PASSWORD / MT5_SERVER yok: MT5 kayıtlı girişi kullanacak (VNC ile giriş yap)"
    fi
    # EA çekirdeğe WebRequest izni olmadan WinINet ile bağlanır; bunun için DLL kullanımına izin
    # gerekir. Bu belgelenmiş bir başlangıç ayarıdır ([Experts] AllowDllImport); algo trading de açık.
    printf '[Experts]\r\nAllowLiveTrading=1\r\nAllowDllImport=1\r\nEnabled=1\r\n' >> "$INI_DIR/startup.ini"
    # Grafik düzenleri MT5 klasöründeki profiles/charts altında (büyük/küçük harf fark etmez).
    ea_charts() {
        find "$MT5_DIR" "$PREFIX/drive_c/users" -ipath '*profiles/charts/*' -iname '*.chr' -print0 2>/dev/null \
            | while IFS= read -r -d '' chr; do
                if grep -aq "$EA_NAME" "$chr" || iconv -f UTF-16LE -t UTF-8 "$chr" 2>/dev/null | grep -q "$EA_NAME"; then
                    printf '%s\0' "$chr"
                fi
            done
    }
    CHART_SYMBOL="${EA_CHART_SYMBOL:-${DEFAULT_SYMBOL:-XAUUSD}}"
    BASE_SYMBOL="$CHART_SYMBOL"
    # Bazı hesaplar sembolü ekle verir (Exness: XAUUSDm). Hesapta olmayan sembolde MT5 EA'yı "symbol synchronization
    # timeout" ile düşürür ve EA hiç bağlanmaz. EA_CHART_SYMBOL açıkça verilmediyse MT5'in gördüğü gerçek ad kullanılır
    # (kayıtlı grafikler + Bases/<sunucu>/history/<sembol>).
    if [ -z "${EA_CHART_SYMBOL:-}" ] && [ -f /komuta/chart-tidy.py ]; then
        # giriş sunucusunun adı (yalnız Server= satırı; şifre okunmaz) aracı kuruma göre sembol eki için ipucudur
        server_hint="$(grep -a -m1 '^Server=' "$INI_DIR/startup.ini" 2>/dev/null | cut -d= -f2- | tr -d '\r')"
        resolve_out="$(EA_NAME="$EA_NAME" MT5_SERVER_HINT="$server_hint" python3 /komuta/chart-tidy.py resolve "$CHART_SYMBOL" "$MT5_DIR" "$PREFIX/drive_c/users" 2>/dev/null)"
        printf '%s\n' "$resolve_out" | sed '$d' | sed 's/^/[mt5] grafik sembolü: /'
        resolved="$(printf '%s\n' "$resolve_out" | tail -n 1)"
        if [ -n "$resolved" ] && [ "$resolved" != "$CHART_SYMBOL" ]; then
            log "EA grafiği sembolü: $CHART_SYMBOL yerine hesaptaki ad $resolved (EA_CHART_SYMBOL ile değiştirilebilir)"
            CHART_SYMBOL="$resolved"
        fi
    fi
    # chart-tidy.py: grafik dosyalarını günlüğe yazar; EA kayıtlıysa hiçbir şey silmez (çıkış 0), değilse yalnız
    # süslenmemiş $CHART_SYMBOL H1 kopyalarını siler ve yeni grafik açılmasını ister (çıkış 10); başka çıkışta eski yöntem.
    has_ea=0
    chart_rc=1
    if [ -f /komuta/chart-tidy.py ]; then
        TIDY_BASE_SYMBOL="$BASE_SYMBOL" python3 /komuta/chart-tidy.py "$CHART_SYMBOL" "$EA_NAME" "$MT5_DIR" "$PREFIX/drive_c/users" 2>&1 \
            | sed 's/^/[mt5] grafik: /'
        chart_rc=${PIPESTATUS[0]}
    fi
    if [ "$chart_rc" = "0" ]; then
        has_ea=1
    elif [ "$chart_rc" != "10" ]; then
        [ -n "$(ea_charts | head -c 1)" ] && has_ea=1
    fi
    if [ "$has_ea" = "0" ] && [ -f "$MT5_DIR/MQL5/Experts/Komuta/$EA_NAME.ex5" ]; then
        log "grafik düzeninde $EA_NAME yok: $CHART_SYMBOL grafiğine bağlanacak"
        printf '[StartUp]\r\nExpert=Komuta\\%s\r\nSymbol=%s\r\nPeriod=H1\r\n' "$EA_NAME" "$CHART_SYMBOL" \
            >> "$INI_DIR/startup.ini"
    fi

    # MT5 ayar klasörü "config" (MT5 günlüğü: C:\Program Files\MetaTrader 5\config\servers.dat).
    # Wine büyük/küçük harfe bakmadan eşler; ikisi birden olmasın diye var olan kullanılır.
    CFG="$MT5_DIR/config"
    [ ! -d "$CFG" ] && [ -d "$MT5_DIR/Config" ] && CFG="$MT5_DIR/Config"
    # Elle tetiklenen ayar klasörü sıfırlaması: klasörde makineye bağlı şifreli kimlik (common.ini
    # Environment=) ve kayıtlı hesaplar var; makine değişince servis girişleri bozulabiliyor.
    if [ "${MT5_RESET_CONFIG:-0}" = "1" ] && [ ! -f "$STATE/.mt5-configreset-done" ]; then
        rm -rf "$MT5_DIR/Config.old"
        [ -d "$CFG" ] && mv "$CFG" "$MT5_DIR/Config.old"
        CFG="$MT5_DIR/Config"
        rm -rf "$MT5_DIR/config" "$MT5_DIR/config.old"
        touch "$STATE/.mt5-configreset-done"
        log "MT5_RESET_CONFIG=1: MT5 Config klasörü yenilendi (eski: Config.old, bir kez)"
    fi
    mkdir -p "$CFG"
    broker_servers
    # WebRequest izni, algo trading, DLL izni, düşük bar sayısı: terminal açılmadan ayar dosyasına yazılır
    if python3 /komuta/mt5-settings.py "$CFG/common.ini"; then
        log "MT5 ayarları yazıldı (WebRequest izni 127.0.0.1:${EA_PORT:-8080}, algo trading açık, en fazla 5000 bar)"
    else
        log "UYARI: MT5 ayarları yazılamadı"
    fi

    log "MetaTrader 5 başlatılıyor"
    started=$(date +%s)
    # Kapatılırken terminale pencere kapatma mesajı gönderilir: grafik düzeni ve ayarlar kaydedilir
    # (sert öldürmede EA grafiği bir sonraki açılışta kaybolabiliyordu).
    graceful_stop() {
        log "MetaTrader 5 düzgün kapatılıyor"
        t0=$(date +%s)
        timeout 6 wine taskkill /im terminal64.exe >/dev/null 2>&1
        for _ in $(seq 1 10); do
            kill -0 "$wpid" 2>/dev/null || break
            sleep 1
        done
        if kill -0 "$wpid" 2>/dev/null; then
            log "MetaTrader 5 10 sn içinde kapanmadı ($(( $(date +%s) - t0 )) sn): zorla kapatılıyor, grafik düzeni kaydedilmemiş olabilir"
        else
            log "MetaTrader 5 kendi kapandı ($(( $(date +%s) - t0 )) sn): grafik düzeni kaydedilmiş olmalı"
        fi
        wineserver -k >/dev/null 2>&1
        exit 0
    }
    trap graceful_stop TERM INT
    # Wine'ın hata satırları loga düşsün (yalnız "err" sınıfı; fixme/trace kapalı)
    cfg=()
    [ -s "$INI_DIR/startup.ini" ] && cfg=('/config:Z:\tmp\kb\startup.ini')
    WINEDEBUG=err+all,fixme-all wine "$MT5_EXE" "${cfg[@]}" \
        > >(awk 'NR<=120 { print "[mt5] wine: " $0; fflush() }') 2>&1 &
    wpid=$!
    # terminal başlangıç dosyasını okuduktan sonra (şifre içerebilir) silinir
    ( sleep 60; rm -f "$INI_DIR/startup.ini" ) &
    wait "$wpid"
    rc=$?
    trap - TERM INT
    ran=$(( $(date +%s) - started ))
    log "MetaTrader 5 kapandı (çıkış kodu $rc, ${ran} sn çalıştı)"
    # MT5'in kendi günlüğünün son satırları (UTF-16) neden kapandığını gösterir
    journal="$(find "$MT5_DIR/logs" "$PREFIX/drive_c/users" -path '*logs/*.log' -newermt '1 day ago' \
        -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n 1 | cut -d' ' -f2-)"
    if [ "$ran" -lt 60 ]; then
        log "teşhis: MT5 klasörü"
        ls -la --time-style=+%m-%dT%H:%M "$MT5_DIR" 2>&1 | head -n 40 | sed 's/^/[mt5]   /'
        log "teşhis: çalışan Wine süreçleri"
        pgrep -a -f '\.exe|wineserver' 2>&1 | head -n 20 | sed 's/^/[mt5]   /'
        log "teşhis: disk"
        df -h "$PREFIX" 2>&1 | sed 's/^/[mt5]   /'
    fi
    if [ -n "$journal" ]; then
        iconv -f UTF-16LE -t UTF-8 "$journal" 2>/dev/null | tr -d '\r' | tail -n 15 | sed 's/^/[mt5] journal: /'
        log "(günlük: $journal)"
    fi
    # Hızlı kapanmada bekle: yeni sürüm açılırken eski kopya aynı diskte birkaç dakika çalışmaya devam
    # eder ve MT5 dosyalarını kilitli tutar; bekleyip tekrar denemek gerekir.
    [ "$ran" -lt 60 ] && sleep 30
    exit 1
fi
log "MetaTrader 5 kurulamadı; 60 sn sonra yeniden denenecek"
sleep 60
exit 1
