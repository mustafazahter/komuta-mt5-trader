#!/usr/bin/env bash
# stack_kit (ve ortak Claude becerilerini) kit reposundan, stack_ui panelini stack-ui reposundan bu repoya kopyalar.
#   scripts/sync-kit.sh                 # kit: ../stack-kit
#   scripts/sync-kit.sh /yol/stack-kit  # başka bir kit klonu
# stack_kit/ klasöründe değişiklik YAPMA; kit'i değiştir ve bunu yeniden çalıştır.
set -euo pipefail
cd "$(dirname "$0")/.."
KIT="${1:-../stack-kit}"
if [[ ! -x "$KIT/scripts/sync-kit.sh" ]]; then
  echo "kit bulunamadı: $KIT (komuta-stack-kit reposunu klonla ve yolunu ver)" >&2
  exit 2
fi
"$KIT/scripts/sync-kit.sh" "$(pwd)" --skills
# Yönetim paneli ayrı pakettir (komuta-stack-ui): stack_ui/ + add-ui-page, configure-access becerileri.
UI="${UI_REPO:-$(dirname "$KIT")/stack-ui}"
if [[ -x "$UI/scripts/sync-ui.sh" ]]; then
  "$UI/scripts/sync-ui.sh" "$(pwd)" --skills
else
  echo "uyarı: stack-ui bulunamadı ($UI); stack_ui/ güncellenmedi (UI_REPO=<yol> ile ver)" >&2
fi
