#!/usr/bin/env bash
# mt5-trader kurulum sihirbazı: soruları sorar, .env dosyasını oluşturur.
# Sırlar (BRIDGE_TOKEN, EA_TOKEN, HOOK_SECRET, istenirse VNC şifresi) BU MAKİNEDE üretilir.
# Hiçbir yere bir şey göndermez; ağ kullanmaz.
#
#   scripts/setup.sh            etkileşimli
#   scripts/setup.sh --yes      soru sormadan varsayılanlarla (Telegram boş kalır)
#   scripts/setup.sh --force    var olan .env'in üzerine yaz (önce .env.bak yedeği alınır)
set -euo pipefail
cd "$(dirname "$0")/.."

YES=0
FORCE=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "bilinmeyen seçenek: $arg" >&2; exit 2 ;;
  esac
done

if [[ -f .env && $FORCE -ne 1 ]]; then
  echo ".env zaten var; dokunmuyorum (üzerine yazmak için --force)."
  exit 0
fi
gen() { python3 -c "import secrets; print(secrets.token_urlsafe($1))"; }

ask() {  # ask <değişken> <soru> <varsayılan>
  local __var="$1" __q="$2" __def="$3" __ans=""
  if [[ $YES -eq 1 ]]; then printf -v "$__var" '%s' "$__def"; return; fi
  read -r -p "$__q [$__def]: " __ans || true
  printf -v "$__var" '%s' "${__ans:-$__def}"
}

ask_secret() {  # ask_secret <değişken> <soru>   (ekrana yazılmaz)
  local __var="$1" __q="$2" __ans=""
  if [[ $YES -eq 1 ]]; then printf -v "$__var" '%s' ""; return; fi
  read -r -s -p "$__q (boş geçilebilir): " __ans || true
  echo
  printf -v "$__var" '%s' "$__ans"
}

echo "== mt5-trader kurulum sihirbazı =="
echo "Mod: demo = yalnız DEMO hesapta işlem (önerilen), dry = emir MT5'e gitmez, kayıt olur."
ask MODE "Mod (demo/dry)" "demo"
case "$MODE" in demo|dry) ;; *) echo "yalnız demo veya dry seçilebilir; canlı mod .env'de elle ve LIVE_ACK ile açılır" >&2; exit 2 ;; esac
ask DEFAULT_SYMBOL "Varsayılan sembol (Exness'te genelde XAUUSDm)" "XAUUSD"
ask DEFAULT_LOT "Varsayılan lot" "0.01"
ask_secret TELEGRAM_BOT_TOKEN "Telegram bot token'ı (BotFather)"
ask ALLOWED_CHAT_IDS "İzinli chat id'ler, virgülle (bilmiyorsan boş bırak, botta /id yaz)" ""
ask_secret PASSWORD "Uzak ekran (VNC) şifresi; boşsa rastgele üretilir"
VNC_GENERATED=0
if [[ -z "$PASSWORD" ]]; then PASSWORD="$(gen 12)"; VNC_GENERATED=1; fi

BRIDGE_TOKEN="$(gen 36)"
EA_TOKEN="$(gen 30)"
HOOK_SECRET="$(gen 36)"

if [[ -f .env ]]; then cp .env .env.bak && echo "eski .env -> .env.bak"; fi
umask 077
{
  echo "# scripts/setup.sh tarafından $(date -u +%Y-%m-%dT%H:%M:%SZ) oluşturuldu. GİZLİ: paylaşma, commit'leme."
  echo "MODE=$MODE"
  echo "LIVE_ACK="
  echo "CONFIRM_TRADES=true"
  echo "DEFAULT_SYMBOL=$DEFAULT_SYMBOL"
  echo "SYMBOL_ALIASES=altin=$DEFAULT_SYMBOL,gold=$DEFAULT_SYMBOL"
  echo "DEFAULT_LOT=$DEFAULT_LOT"
  echo "MAX_LOT=1"
  echo "MAX_RISK_PERCENT=2"
  echo "HTTP_HOST=127.0.0.1"
  echo "HTTP_PORT=8081"
  echo "EA_PORT=8080"
  echo "PLUGINS_DIR=plugins"
  echo "DATA_DIR=data"
  echo "LOG_LEVEL=INFO"
  echo "TZ=Europe/Istanbul"
  echo "BRIDGE_TOKEN=$BRIDGE_TOKEN"
  echo "EA_TOKEN=$EA_TOKEN"
  echo "HOOK_SECRET=$HOOK_SECRET"
  echo "TELEGRAM_BOT_TOKEN=$TELEGRAM_BOT_TOKEN"
  echo "ALLOWED_CHAT_IDS=$ALLOWED_CHAT_IDS"
  echo "PASSWORD=$PASSWORD"
  echo "BROKER_SERVERS=auto"
} > .env

echo
echo ".env oluşturuldu (izin 600, git dışında). Üretilen sırlar ekrana yazılmadı."
[[ $VNC_GENERATED -eq 1 ]] && echo "VNC şifresi rastgele üretildi: .env içindeki PASSWORD satırına bak."
[[ -z "$TELEGRAM_BOT_TOKEN" ]] && echo "Telegram token boş: bot kapalı kalır (köprü/MCP çalışır)."
echo
echo "Sonraki adımlar:"
echo "  docker compose up --build          # tam imaj (MT5 + Wine), uzak ekran http://127.0.0.1:3000"
echo "  .venv/bin/python -m mt5_trader.main  # yalnız çekirdek (MT5 yok; EA simülatörüyle denenir)"
