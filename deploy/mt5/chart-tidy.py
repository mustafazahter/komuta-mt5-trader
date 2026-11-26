"""MT5 grafik düzeni: EA kayıtlı mı bakar, yığılan boş varsayılan grafikleri temizler (terminal açılmadan önce).

start-mt5.sh çağırır: python3 chart-tidy.py <sembol> <ea-adı> <klasör>...

Neden: EA kayıtlı düzende bulunmayınca betik her açılışta [StartUp] ile yeni bir <sembol> H1 grafiği açar ve EA'yı
ona bağlar. Düzen kapanışta EA'sız kaydedilirse her açılış bir boş grafik daha ekler. Bu yardımcı
- her grafik dosyasını (profiles/charts/**/*.chr) günlüğe yazar (ad, boyut, sembol, periyot, EA, süslü mü);
- EA bir grafikte kayıtlıysa HİÇBİR ŞEY silmez (çıkış 0);
- EA yoksa YALNIZ süslenmemiş <sembol> H1 grafiklerini siler (EA yok, gösterge yok, nesne yok, en çok tek pencere; MT5'in açılışta yarım yazdığı grafik dosyaları da bu sayılır),
  kullanıcının kendi grafiklerine (başka sembol/periyot, gösterge ya da çizim eklenmiş) dokunmaz (çıkış 10).
Bir dosya okunamaz ya da biçimi tanınmazsa dosya KORUNUR. Hiç dosya ya da bir hata olursa çıkış 1 (betik eski
yönteme düşer). Hiçbir değer ya da şifre yazılmaz."""

import os
import re
import sys
import time
from pathlib import Path

H1 = ("1", "1")  # period_type=1 (saat), period_size=1


def read_chr(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            return None
    # BOM'suz UTF-16LE: her ikinci bayt sıfır
    if len(raw) > 8 and raw[1:8:2] == b"\x00\x00\x00\x00":
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError:
            return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse(text: str) -> dict:
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n")]
    top: dict[str, str] = {}
    depth = 0
    for ln in lines:
        if ln.startswith("</"):
            depth -= 1
        elif ln.startswith("<"):
            depth += 1
        elif depth == 1 and "=" in ln:
            k, _, v = ln.partition("=")
            top.setdefault(k.strip().lower(), v.strip())
    indicators = 0
    block = ""
    names: list[str] = []
    for ln in lines:
        low = ln.lower()
        if low == "<indicator>":
            block = "indicator"
        elif low == "<expert>":
            block = "expert"
        elif low.startswith("</"):
            block = ""
        elif block and low.startswith("name="):
            names.append((block, ln.partition("=")[2].strip()))
    for kind, name in names:
        if kind == "indicator" and name.lower() != "main":
            indicators += 1
    return {
        "symbol": top.get("symbol", ""),
        "period": (top.get("period_type", ""), top.get("period_size", "")),
        "windows": sum(1 for ln in lines if ln.lower() == "<window>"),
        "objects": sum(1 for ln in lines if ln.lower() == "<object>"),
        "indicators": indicators,
        "experts": [n for k, n in names if k == "expert"],
        "has_expert_block": any(ln.lower() == "<expert>" for ln in lines),
    }


def find_chr(roots: list[Path]) -> list[Path]:
    out: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(root):
            if "profiles/charts" not in dirpath.replace("\\", "/").lower() + "/":
                continue
            out.extend(Path(dirpath) / f for f in files if f.lower().endswith(".chr"))
    return sorted(set(out))


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("kullanım: chart-tidy.py <sembol> <ea-adı> <klasör>...", file=sys.stderr)
        return 1
    symbol, ea_name = argv[0].strip().lower(), argv[1]
    files = find_chr([Path(a) for a in argv[2:]])
    if not files:
        print("grafik dosyası yok (ilk açılış?)")
        return 1
    info: dict[Path, dict | None] = {}
    ea_found = False
    for f in files:
        text = read_chr(f)
        if text is None:
            info[f] = None
            print(f"{f.name}: okunamadı (korunur)")
            continue
        p = parse(text)
        info[f] = p
        has_ea = ea_name in text
        ea_found = ea_found or has_ea
        pristine = (not has_ea and not p["has_expert_block"] and p["objects"] == 0 and p["indicators"] == 0
                    and p["windows"] <= 1)
        when = time.strftime("%m-%dT%H:%M", time.localtime(f.stat().st_mtime))
        print(f"{f.name}: {f.stat().st_size}B {when} sembol={p['symbol'] or '?'} periyot={'/'.join(p['period'])} "
              f"EA={'evet' if has_ea else 'hayır'} süslü={'hayır' if pristine else 'evet'}")
    if ea_found:
        print(f"{ea_name} kayıtlı düzende var: grafik eklenmez, hiçbir şey silinmez")
        return 0
    removed = 0
    for f, p in info.items():
        if p is None:
            continue
        pristine = (not p["has_expert_block"] and p["objects"] == 0 and p["indicators"] == 0 and p["windows"] <= 1)
        if pristine and p["symbol"].lower() == symbol and p["period"] == H1:
            try:
                f.unlink()
                removed += 1
                print(f"{f.name}: süslenmemiş {symbol.upper()} H1 kopyası silindi")
            except OSError as exc:
                print(f"{f.name}: silinemedi ({type(exc).__name__})")
    print(f"{ea_name} kayıtlı düzende yok: {removed} boş kopya temizlendi, yeni grafik açılacak")
    return 10


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # never break MT5's start
        print(f"grafik yardımcısı çalışmadı ({type(exc).__name__}); eski yöntem")
        sys.exit(1)
