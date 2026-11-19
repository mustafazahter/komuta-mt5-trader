#!/usr/bin/env bash
# stack_kit'i (ve ortak Claude becerilerini) kit reposundan bu repoya kopyalar.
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
