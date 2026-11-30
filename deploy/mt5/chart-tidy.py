"""MT5 grafik düzeni: EA kayıtlı mı bakar, yığılan boş varsayılan grafikleri temizler (terminal açılmadan önce).

start-mt5.sh çağırır: python3 chart-tidy.py <sembol> <ea-adı> <klasör>...
                      python3 chart-tidy.py resolve <sembol> <klasör>...   (EA grafiği için hesaptaki gerçek sembol adı)

Neden: EA kayıtlı düzende bulunmayınca betik her açılışta [StartUp] ile yeni bir <sembol> H1 grafiği açar ve EA'yı
ona bağlar. Düzen kapanışta EA'sız kaydedilirse her açılış bir boş grafik daha ekler. Bu yardımcı
- her grafik dosyasını (profiles/charts/**/*.chr) günlüğe yazar (ad, boyut, sembol, periyot, EA, süslü mü);
- EA bir grafikte kayıtlıysa HİÇBİR ŞEY silmez (çıkış 0);
- EA yoksa YALNIZ süslenmemiş <sembol> H1 grafiklerini siler (yedeği profiles/_tidy-backup/ altında kalır) (EA yok, gösterge yok, nesne yok, en çok tek pencere; MT5'in açılışta yarım yazdığı grafik dosyaları da bu sayılır),
  kullanıcının kendi grafiklerine (başka sembol/periyot, gösterge ya da çizim eklenmiş) dokunmaz (çıkış 10).
Bir dosya okunamaz ya da biçimi tanınmazsa dosya KORUNUR. Hiç dosya ya da bir hata olursa çıkış 1 (betik eski
yönteme düşer). Hiçbir değer ya da şifre yazılmaz."""

import json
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
    # MT5 SIGTERM ile öldürülünce dosyayı yarım (tek sayıda bayt) bırakabilir: son eksik bayt atılır, bozuk
    # karakterler yer tutucuya döner; dosya yine okunur (yarım dosya = süslenmemiş sayılabilir)
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw[: len(raw) // 2 * 2].decode("utf-16", errors="replace")
    # BOM'suz UTF-16LE: her ikinci bayt sıfır
    if len(raw) > 8 and raw[1:8:2] == b"\x00\x00\x00\x00":
        return raw[: len(raw) // 2 * 2].decode("utf-16-le", errors="replace")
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


def backup_root(chr_path: Path) -> Path:
    """``…/profiles/_tidy-backup`` next to the ``charts`` folder (MT5 never reads it)."""
    for parent in chr_path.parents:
        if parent.name.lower() == "charts" and parent.parent.name.lower() == "profiles":
            return parent.parent / "_tidy-backup"
    return chr_path.parent / "_tidy-backup"


SUFFIX_RE = re.compile(r"^[A-Za-z0-9._#+-]{1,5}$")


FAILED_RE = re.compile(r"initializing of \S+ \(([^,()]+),[^)]*\) failed[^\n]*symbol synchronization timeout", re.I)


def failed_symbols(roots: list[Path], ea_name: str = "") -> set[str]:
    """Symbols MT5 could not open for an EA ("initializing of <EA> (<symbol>,H1) failed ... symbol synchronization
    timeout") in the newest terminal journals (``<MT5>/logs/*.log``, UTF-16)."""
    out: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for logs in (root / "logs", root / "Logs"):
            if not logs.is_dir():
                continue
            files = sorted(logs.glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True)[:3]
            for f in files:
                text = read_chr(f) or ""
                for m in FAILED_RE.finditer(text):
                    if not ea_name or ea_name in m.group(0):
                        out.add(m.group(1).strip())
    return out


AUTH_RE = re.compile(r"authoriz(?:ed|ation) on (.+?)(?: through | failed|\s*\(|[ \t]*\r?$)", re.I | re.M)


def journal_servers(roots: list[Path]) -> list[str]:
    """Login servers the newest terminal journals name ("'123': authorization on Exness-MT5Trial16 failed ..." or
    "... authorized on XMGlobal-MT5 2 through ..."), newest file first. After a VNC login this is the only place the
    server name appears, so the next start can still find the broker (MT5 may not log a server it does not list)."""
    out: list[str] = []
    for root in roots:
        for logs in (root / "logs", root / "Logs"):
            if not logs.is_dir():
                continue
            for f in sorted(logs.glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True)[:3]:
                found = [m.group(1).strip() for m in AUTH_RE.finditer(read_chr(f) or "")]
                for srv in reversed(found):                       # the latest line of a file first
                    if srv and srv not in out:
                        out.append(srv)
    return out


def symbol_candidates(base: str, roots: list[Path]) -> dict[str, list[tuple[float, str]]]:
    """Every symbol this MT5 has seen whose name is ``base`` or ``base`` + a short broker suffix (``XAUUSDm``,
    ``XAUUSD.r``, ``XAUUSD#``), newest first, by source: ``charts`` (saved charts: the account really has it) and
    ``history`` (``Bases/<server>/history/<symbol>``; MT5 may create one even for a symbol it then cannot open)."""
    want = base.strip().upper()
    found: dict[str, dict[str, float]] = {"charts": {}, "history": {}}

    def consider(src: str, name: str, mtime: float) -> None:
        up = name.upper()
        if up == want or (up.startswith(want) and SUFFIX_RE.match(name[len(want):])):
            found[src][name] = max(found[src].get(name, 0.0), mtime)

    for f in find_chr(roots):
        text = read_chr(f)
        if text:
            sym = parse(text)["symbol"]
            if sym:
                try:
                    consider("charts", sym, f.stat().st_mtime)
                except OSError:
                    pass
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirs, _files in os.walk(root):
            low = dirpath.replace("\\", "/").lower()
            if low.endswith("/history") and "/bases/" in low + "/":
                for d in dirs:
                    try:
                        consider("history", d, (Path(dirpath) / d).stat().st_mtime)
                    except OSError:
                        pass
                dirs[:] = []
    return {k: sorted(((t, n) for n, t in v.items()), reverse=True) for k, v in found.items()}


GOLD_NAMES = {"XAUUSD", "GOLD"}
BROKERS_FILE = Path(__file__).with_name("broker-symbols.json")


def load_brokers(path: Path | None = None) -> list[dict]:
    """The broker list (``broker-symbols.json`` next to this file): server-name prefixes and the symbol names each
    broker uses. A missing or broken file = an empty list (the evidence rules below still work)."""
    try:
        data = json.loads((path or BROKERS_FILE).read_text(encoding="utf-8"))
        return [b for b in data.get("brokers", []) if isinstance(b, dict) and b.get("server_prefixes")]
    except (OSError, ValueError, AttributeError):
        return []


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def match_broker(server: str, brokers: list[dict]) -> dict | None:
    """The broker whose server-name prefix starts the login server (``Exness-MT5Trial16`` → Exness); longest prefix
    wins so ``ICMarketsSC`` and ``ICMarkets`` never clash."""
    srv = _norm(server)
    if not srv:
        return None
    best: tuple[int, dict] | None = None
    for b in brokers:
        for prefix in b.get("server_prefixes", []):
            p = _norm(str(prefix))
            if p and srv.startswith(p) and (best is None or len(p) > best[0]):
                best = (len(p), b)
    return best[1] if best else None


OFF_VALUES = {"0", "off", "no", "false", "none"}
INSTALLER_RE = re.compile(r"https://download\.mql5\.com/cdn/web/[a-z0-9.-]+/mt5/[a-z0-9_.-]+\.exe")


def broker_for_servers(setting: str, servers: list[str], brokers: list[dict]) -> tuple[str, dict | None]:
    """Which broker's server list to import (``BROKER_SERVERS``). ``0``/``off`` = never (``("off", None)``);
    ``auto`` or empty = the broker of the first known login server only (an unlisted first server means none: never
    a broker named further down, whose list would replace the one this login needs); anything else = a broker by its
    ``key`` (``exness``), its name or one of its server names. Returns (reason, broker)."""
    value = setting.strip()
    if value.lower() in OFF_VALUES:
        return "off", None
    if value.lower() in ("", "auto"):
        srv = next((s.strip() for s in servers if s.strip()), "")
        if not srv:
            return "auto:no-server", None
        b = match_broker(srv, brokers)
        return (f"auto:{srv}", b) if b else ("auto:none", None)
    want = _norm(value)
    for b in brokers:
        if want and (want == _norm(str(b.get("key", "")))
                     or (len(want) >= 3 and _norm(str(b.get("name", ""))).startswith(want))):
            return "set", b
    b = match_broker(value, brokers)
    return ("set", b) if b else ("unknown", None)


def broker_candidates(base: str, broker: dict) -> list[str]:
    """The names this broker may give ``base``, in the order to try: its gold list for XAUUSD/GOLD, else the base
    with each of its forex suffixes."""
    if base.strip().upper() in GOLD_NAMES and broker.get("gold"):
        names = [str(n) for n in broker["gold"]]
    else:
        names = [base + str(sfx) for sfx in (broker.get("fx_suffixes") or [""])]
    out: list[str] = []
    for n in names:
        if n and n not in out:
            out.append(n)
    return out


def resolve_symbol(base: str, roots: list[Path], ea_name: str = "", notes: list[str] | None = None,
                   server: str = "", brokers: list[dict] | None = None) -> str:
    """The symbol the EA chart should open. A broker that lists gold as ``XAUUSDm`` has no ``XAUUSD``: MT5 then drops
    the EA with "symbol synchronization timeout" and the EA never connects. A name the journal shows MT5 could not
    open is never chosen. Order: (1) a name from the broker list (matched on the login server) that this MT5 has
    already seen; (2) a name seen in a saved chart (exact first); (3) the broker list in its order (a failed name is
    skipped, so every restart tries the next one); (4) a history folder; (5) ``base`` unchanged."""
    notes = notes if notes is not None else []
    failed = failed_symbols(roots, ea_name)
    cands = symbol_candidates(base, roots)
    charts = [n for _, n in cands["charts"] if n not in failed]
    history = [n for _, n in cands["history"] if n not in failed]
    broker = match_broker(server, load_brokers() if brokers is None else brokers)
    listed = [n for n in broker_candidates(base, broker) if n not in failed] if broker else []
    seen_any = {n.upper(): n for n in charts + history}
    notes.append(f"aday: kurum={broker['name'] if broker else '-'} liste={listed or '-'} grafik={charts or '-'} "
                 f"gecmis={history or '-'} acilamayan={sorted(failed) or '-'}")
    for name in listed:                                   # (1) listed and already seen by this MT5
        if name in charts or name in history:
            return name
    for name in listed:
        if name.upper() in seen_any and name.upper() != base.strip().upper():
            return seen_any[name.upper()]
    if base in charts:                                    # (2) saved charts
        return base
    for name in charts:
        if name.upper() == base.strip().upper():
            return name
    if charts:
        return charts[0]
    if listed:                                            # (3) broker list, untried names first
        return listed[0]
    for pool in (history,):                               # (4) history folders
        if base in pool:
            return base
        if pool:
            return pool[0]
    return base


def move_to_backup(f: Path, what: str) -> bool:
    """Move a chart file to ``profiles/_tidy-backup/<time>/`` (MT5 only reads profiles/charts); never delete."""
    try:
        dest_dir = backup_root(f) / time.strftime("%Y%m%d-%H%M%S")
        dest_dir.mkdir(parents=True, exist_ok=True)
        f.replace(dest_dir / f"{f.parent.name}-{f.name}")
        print(f"{f.name}: {what} silindi (yedek: profiles/_tidy-backup/{dest_dir.name})")
        return True
    except OSError as exc:
        print(f"{f.name}: taşınamadı, korunur ({type(exc).__name__})")
        return False


def main(argv: list[str]) -> int:
    if argv[:1] == ["resolve"]:
        if len(argv) < 3:
            print("kullanım: chart-tidy.py resolve <sembol> <klasör>...", file=sys.stderr)
            return 1
        notes: list[str] = []
        ea = os.environ.get("EA_NAME", "")
        chosen = resolve_symbol(argv[1], [Path(a) for a in argv[2:]], ea, notes, os.environ.get("MT5_SERVER_HINT", ""))
        for n in notes:
            print(n)
        print(chosen)                      # the last line is the symbol (start-mt5.sh reads it)
        return 0
    if argv[:1] == ["broker"]:
        # chart-tidy.py broker <BROKER_SERVERS> [server...] -> one line "reason<US>key<US>name<US>installer" (US =
        # \x1f, not a tab: bash `read` merges runs of whitespace separators, so an empty field would shift the rest).
        # key/name/installer are empty when no broker; installer is empty when none is known or it is not a MetaQuotes
        # CDN https link. start-mt5.sh reads it to import that broker's server list.
        if len(argv) < 2:
            print("kullanım: chart-tidy.py broker <BROKER_SERVERS> [sunucu]...", file=sys.stderr)
            return 1
        # servers: the arguments (startup.ini Server=); only when none is given, the latest login in the journal of
        # BROKER_LOG_ROOT (the MT5 dir)
        servers = [s for s in argv[2:] if s.strip()]
        if not servers:
            roots = [Path(r) for r in os.environ.get("BROKER_LOG_ROOT", "").split(os.pathsep) if r]
            servers = journal_servers(roots)[:1]
        reason, b = broker_for_servers(argv[1], servers, load_brokers())
        installer = str((b or {}).get("installer") or "")
        if not INSTALLER_RE.fullmatch(installer):
            installer = ""
        key = str((b or {}).get("key") or "")
        name = str((b or {}).get("name") or "")
        print("\x1f".join(x.replace("\x1f", " ") for x in (reason, key, name, installer)))
        return 0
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
    # Ölü grafikler: hesabın açamadığı semboldeki süslenmemiş grafikler (MT5 her açılışta varsayılan EURUSD/GBPUSD/
    # USDCHF/USDJPY grafiklerini yeniden yazar; ekli ad kullanan hesapta, örn. XAUUSDm, bunlar hep boş kalır) ve
    # günlükte EA için açılamadığı görülen sembol. Gösterge, çizim ya da EA taşıyan hiçbir grafiğe dokunulmaz.
    base = os.environ.get("TIDY_BASE_SYMBOL", "").strip()
    suffix = argv[0].strip()[len(base):] if base and symbol.startswith(base.lower()) and len(symbol) > len(base) else ""
    failed = failed_symbols([Path(a) for a in argv[2:]], ea_name)
    dead = 0
    for f, p in list(info.items()):
        if p is None or p["has_expert_block"] or p["objects"] or p["indicators"] or p["windows"] > 1:
            continue
        sym = p["symbol"]
        why = ""
        if sym and sym in failed:
            why = "hesap bu sembolü açamadı (günlük)"
        elif suffix and re.fullmatch(r"[A-Za-z]{6}", sym or "") and not sym.lower().endswith(suffix.lower()):
            why = f"hesap sembolleri '{suffix}' ekiyle veriyor"
        if why and move_to_backup(f, f"süslenmemiş {sym} grafiği ({why})"):
            info.pop(f)
            dead += 1
    if dead:
        print(f"{dead} ölü grafik yedek klasörüne taşındı")
    if ea_found:
        print(f"{ea_name} kayıtlı düzende var: grafik eklenmez, süslü hiçbir grafik silinmez")
        return 0
    if any(p is None for p in info.values()):
        # okunamayan bir dosya EA'yı taşıyor olabilir: hiçbir şey silinmez. Yine de EA grafiği eklenir (çıkış 10):
        # EA yoksa bağlantı hiç kurulmaz; varsa ikinci kopya EA'nın tek-kopya kilidiyle kendini durdurur.
        print("okunamayan grafik dosyası var: hiçbir şey silinmez; EA grafiği yine eklenir (ikinci kopya kendini durdurur)")
        return 10
    removed = 0
    for f, p in info.items():
        if p is None:
            continue
        pristine = (not p["has_expert_block"] and p["objects"] == 0 and p["indicators"] == 0 and p["windows"] <= 1)
        if pristine and p["symbol"].lower() == symbol and p["period"] == H1:
            if move_to_backup(f, f"süslenmemiş {p['symbol']} H1 kopyası"):
                removed += 1
    print(f"{ea_name} kayıtlı düzende yok: {removed} boş kopya temizlendi, yeni grafik açılacak")
    return 10


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # never break MT5's start
        print(f"grafik yardımcısı çalışmadı ({type(exc).__name__}); eski yöntem")
        sys.exit(1)
