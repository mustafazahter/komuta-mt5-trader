"""MT5'in Config/common.ini dosyasına mt5-trader için gereken ayarları yazar (terminal kapalıyken).

tradegram'ın çalışan deploy/tradegram/mt5-settings.py dosyasından alındı. Tek fark: AllowDllImport=1.
EA, WebRequest izni yoksa çekirdeğe WinINet (wininet.dll) ile bağlanır; bunun için DLL izni gerekir.
tradegram'da bu izin yalnız başlangıç dosyasında ([Experts] AllowDllImport=1) veriliyordu, common.ini
ise 0 yazıyordu; iki yer çelişmesin diye burada da 1 yazılır. Konteynerde yalnız bu EA çalışır.

- [Experts] algoritmik işlem açık, hesap/profil değişince kapanmaz, çekirdeğe WebRequest izni
  (http://127.0.0.1:<EA_PORT>, varsayılan 8080). Bu izin başlangıç ayar dosyasıyla verilemiyor; terminal
  düzgün kapatılmadığında elle verilen izin de kaybolabiliyor.
- [Charts] MaxBars düşük (bellek), [Common] haberler kapalı.
Dosya UTF-16LE (BOM'lu), satır sonu CRLF. Diğer bütün satırlar olduğu gibi kalır.
"""

import os
import sys
from pathlib import Path

URL = "http://127.0.0.1:" + os.environ.get("EA_PORT", "8080")
WANT = {
    "Experts": {"Enabled": "1", "Account": "0", "Profile": "0", "AllowDllImport": "1", "WebRequest": "1"},
    "Charts": {"MaxBars": "5000"},
    "Common": {"NewsEnable": "0"},
}


def main(path: Path) -> None:
    lines: list[str] = []
    if path.exists():
        raw = path.read_bytes()
        text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", "replace")
        lines = text.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
    out: list[str] = []
    section = None
    done: dict[str, set[str]] = {k: set() for k in WANT}

    def flush_missing(sec: str | None) -> None:
        if sec in WANT:
            for key, val in WANT[sec].items():
                if key not in done[sec]:
                    out.append(f"{key}={val}")
                    done[sec].add(key)
            if sec == "Experts" and "WebRequestUrl" not in done[sec]:
                out.append(f"WebRequestUrl={URL}")
                done[sec].add("WebRequestUrl")

    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            flush_missing(section)
            section = s[1:-1]
            out.append(line)
            continue
        if section in WANT and "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            if key in WANT[section]:
                out.append(f"{key}={WANT[section][key]}")
                done[section].add(key)
                continue
            if section == "Experts" and key == "WebRequestUrl":
                urls = [u for u in val.split(";") if u.strip()]
                if URL not in urls:
                    urls.append(URL)
                out.append("WebRequestUrl=" + ";".join(urls))
                done[section].add(key)
                continue
        out.append(line)
    flush_missing(section)
    for sec in WANT:
        if not done[sec]:
            out.append(f"[{sec}]")
            flush_missing(sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe" + ("\r\n".join(out) + "\r\n").encode("utf-16-le"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
