"""deploy/mt5/chart-tidy.py: keeps the user's charts, removes only blank duplicates of the default chart."""

import importlib.util
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "mt5" / "chart-tidy.py"
spec = importlib.util.spec_from_file_location("chart_tidy", SCRIPT)
tidy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tidy)


def chr_text(symbol="XAUUSD", period=("1", "1"), ea=None, indicators=(), objects=0, windows=1):
    lines = ["<chart>", "id=1", f"symbol={symbol}", f"period_type={period[0]}", f"period_size={period[1]}", "digits=2"]
    for w in range(windows):
        lines += ["<window>", "height=100", "<indicator>", "name=Main", "path=", "</indicator>"]
        if w == 0:
            for i in indicators:
                lines += ["<indicator>", f"name={i}", "path=", "</indicator>"]
            for n in range(objects):
                lines += ["<object>", f"name=line{n}", "type=2", "</object>"]
        lines += ["</window>"]
    if ea:
        lines += ["<expert>", f"name=Komuta\\{ea}", f"path=Experts\\Komuta\\{ea}.ex5", "</expert>"]
    lines += ["</chart>"]
    return "\r\n".join(lines) + "\r\n"


def put(root, name, text, enc="utf-16"):
    d = root / "Profiles" / "Charts" / "Default"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(text.encode(enc))
    return d / name


def run(root, symbol="XAUUSD"):
    return tidy.main([symbol, "KomutaBridgeEA", str(root)])


def test_ea_present_deletes_nothing(tmp_path, capsys):
    blank = put(tmp_path, "chart01.chr", chr_text())
    withea = put(tmp_path, "chart02.chr", chr_text(ea="KomutaBridgeEA"))
    assert run(tmp_path) == 0
    assert blank.exists() and withea.exists()
    assert "grafik eklenmez" in capsys.readouterr().out


def test_blank_default_duplicates_removed_users_charts_kept(tmp_path, capsys):
    dup1 = put(tmp_path, "chart01.chr", chr_text())
    dup2 = put(tmp_path, "chart02.chr", chr_text())
    with_ind = put(tmp_path, "chart03.chr", chr_text(indicators=["Moving Average"]))
    with_obj = put(tmp_path, "chart04.chr", chr_text(objects=2))
    two_windows = put(tmp_path, "chart05.chr", chr_text(windows=2))
    other_symbol = put(tmp_path, "chart06.chr", chr_text(symbol="EURUSD"))
    other_period = put(tmp_path, "chart07.chr", chr_text(period=("0", "15")))
    other_ea = put(tmp_path, "chart08.chr", chr_text(ea="SomeOtherEA"))
    assert run(tmp_path) == 10                          # EA missing: one new chart will be opened
    assert not dup1.exists() and not dup2.exists()
    for kept in (with_ind, with_obj, two_windows, other_symbol, other_period, other_ea):
        assert kept.exists(), kept.name
    out = capsys.readouterr().out
    assert "2 boş kopya temizlendi" in out and "indicators" not in out


def test_half_written_default_chart_counts_as_blank(tmp_path):
    """MT5 rewrites the layout while it opens the start-up chart: that file can lack its window block (seen live, ~2 KB)."""
    half = put(tmp_path, "chart01.chr", chr_text(windows=0))
    assert "<window>" not in chr_text(windows=0)
    half_with_indicator = put(tmp_path, "chart02.chr", chr_text(windows=0) .replace(
        "</chart>", "<indicator>\r\nname=Moving Average\r\n</indicator>\r\n</chart>"))
    assert run(tmp_path) == 10
    assert not half.exists() and half_with_indicator.exists()


def test_unreadable_or_unknown_format_is_kept(tmp_path):
    odd = put(tmp_path, "chart01.chr", "not a chart file at all\nsymbol=XAUUSD\n")      # no <chart> wrapper
    broken = put(tmp_path, "chart02.chr", "", enc="utf-8")
    bad_bytes = tmp_path / "Profiles" / "Charts" / "Default" / "chart03.chr"
    bad_bytes.write_bytes(b"\xff\xfe\x00\xd8\x00")        # broken UTF-16
    assert run(tmp_path) == 10        # nothing deleted, but the EA chart is still added (the EA lock stops a 2nd copy)
    assert odd.exists() and broken.exists() and bad_bytes.exists()


def test_unreadable_file_blocks_deletion_of_blank_copies(tmp_path):
    import os
    blank = put(tmp_path, "chart01.chr", chr_text())
    locked = put(tmp_path, "chart02.chr", chr_text(ea="KomutaBridgeEA"))
    locked.chmod(0)                                       # cannot be read: it might hold the EA
    try:
        if os.access(locked, os.R_OK):
            import pytest
            pytest.skip("running as root: chmod 0 does not stop reading")
        assert run(tmp_path) == 10 and blank.exists() and locked.exists()   # delete nothing, still add the EA chart
    finally:
        locked.chmod(0o644)

def test_blank_copy_is_moved_to_a_backup_not_destroyed(tmp_path):
    blank = put(tmp_path, "chart01.chr", chr_text())
    original = blank.read_bytes()
    assert run(tmp_path) == 10 and not blank.exists()
    saved = list((tmp_path / "Profiles" / "_tidy-backup").rglob("*.chr"))
    assert len(saved) == 1 and saved[0].read_bytes() == original
    assert saved[0].name == "Default-chart01.chr"
    assert run(tmp_path) == 1                              # backup folder is outside Profiles/Charts: never scanned


def test_symbol_match_is_case_insensitive_and_exact(tmp_path):
    a = put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm"))
    b = put(tmp_path, "chart02.chr", chr_text(symbol="XAUUSDM"))
    assert run(tmp_path, symbol="xauusdm") == 10
    assert not a.exists() and not b.exists()
    c = put(tmp_path, "chart03.chr", chr_text(symbol="XAUUSD"))
    assert run(tmp_path, symbol="XAUUSDm") == 10 and c.exists()   # XAUUSD is not XAUUSDm


def test_plain_utf8_and_no_bom_utf16le_are_read(tmp_path):
    u8 = put(tmp_path, "chart01.chr", chr_text(), enc="utf-8")
    u16 = put(tmp_path, "chart02.chr", chr_text(), enc="utf-16-le")
    assert run(tmp_path) == 10
    assert not u8.exists() and not u16.exists()


def test_only_chart_folders_are_touched(tmp_path):
    other = tmp_path / "Config"
    other.mkdir()
    keep = other / "chart01.chr"
    keep.write_bytes(chr_text().encode("utf-16"))
    put(tmp_path, "chart02.chr", chr_text(ea="KomutaBridgeEA"))
    assert run(tmp_path) == 0 and keep.exists()
    no_charts = tmp_path / "empty"
    no_charts.mkdir()
    assert run(no_charts) == 1                            # nothing to look at: the start script falls back


def test_cli_exit_codes_and_crash_safety(tmp_path):
    put(tmp_path, "chart01.chr", chr_text())
    r = subprocess.run([sys.executable, str(SCRIPT), "XAUUSD", "KomutaBridgeEA", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 10 and "silindi" in r.stdout
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 1


def test_start_script_uses_the_helper_and_keeps_the_fallback():
    sh = (Path(__file__).resolve().parent.parent / "deploy" / "mt5" / "start-mt5.sh").read_text()
    assert "/komuta/chart-tidy.py" in sh and '"$chart_rc" = "0"' in sh and '"$chart_rc" != "10"' in sh
    assert "ea_charts" in sh                              # the old detection stays as the fallback
    for df in ("Dockerfile", "deploy/combined/Dockerfile"):
        assert "chart-tidy.py" in (Path(__file__).resolve().parent.parent / df).read_text()


def test_half_written_utf16_file_is_read_and_never_blocks_the_ea_chart(tmp_path):
    """Regression: MT5 killed by SIGTERM leaves a chart file with an odd byte count. It was read as 'unreadable', the
    helper answered 'EA may be there' (exit 0), no EA chart was opened and the EA never connected."""
    d = tmp_path / "Profiles" / "Charts" / "Default"
    d.mkdir(parents=True)
    f = d / "chart01.chr"
    f.write_bytes(chr_text().encode("utf-16")[:-1])
    assert tidy.read_chr(f) is not None
    assert run(tmp_path) == 10                            # blank default copy: the EA chart is opened


def test_exit_0_only_when_the_ea_is_really_in_a_saved_chart(tmp_path):
    put(tmp_path, "chart01.chr", chr_text())
    assert run(tmp_path) != 0
    put(tmp_path, "chart03.chr", chr_text(ea="KomutaBridgeEA"))
    assert run(tmp_path) == 0


def test_resolve_uses_the_broker_suffixed_name_this_mt5_has_seen(tmp_path):
    """Regression (live, Exness demo): gold is XAUUSDm there; the EA was put on XAUUSD, MT5 failed it with
    'symbol synchronization timeout' and the EA never connected."""
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm"))
    assert tidy.resolve_symbol("XAUUSD", [tmp_path]) == "XAUUSDm"
    r = subprocess.run([sys.executable, str(SCRIPT), "resolve", "XAUUSD", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip().splitlines()[-1] == "XAUUSDm"


def test_resolve_reads_history_folders_and_prefers_the_exact_name(tmp_path):
    hist = tmp_path / "Bases" / "Exness-MT5Trial16" / "history"
    (hist / "XAUUSDm").mkdir(parents=True)
    (hist / "EURUSDm").mkdir()
    assert tidy.resolve_symbol("XAUUSD", [tmp_path]) == "XAUUSDm"
    (hist / "XAUUSD").mkdir()
    assert tidy.resolve_symbol("XAUUSD", [tmp_path]) == "XAUUSD"           # the exact name wins when it exists


def test_resolve_ignores_other_symbols_and_keeps_the_name_when_nothing_is_known(tmp_path):
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUEUR"))
    put(tmp_path, "chart02.chr", chr_text(symbol="XAUUSD_LONGSUFFIX"))
    assert tidy.resolve_symbol("XAUUSD", [tmp_path]) == "XAUUSD"
    assert tidy.resolve_symbol("XAUUSD", [tmp_path / "missing"]) == "XAUUSD"


def test_start_script_resolves_the_chart_symbol_unless_it_is_set():
    sh = (SCRIPT.parent / "start-mt5.sh").read_text(encoding="utf-8")
    assert 'chart-tidy.py resolve "$CHART_SYMBOL"' in sh and '[ -z "${EA_CHART_SYMBOL:-}" ]' in sh


def test_a_symbol_the_journal_shows_mt5_could_not_open_is_never_chosen(tmp_path):
    """Live: MT5 keeps a history folder for XAUUSD after failing to open it, so 'exact name wins' kept choosing it."""
    (tmp_path / "Bases" / "Exness-MT5Trial16" / "history" / "XAUUSD").mkdir(parents=True)
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm"))
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "20261130.log").write_bytes(
        "NR\t2\t12:35:19.237\tExperts\tinitializing of KomutaBridgeEA (XAUUSD,H1) failed with code 0 "
        "(symbol synchronization timeout)\r\n".encode("utf-16"))
    notes = []
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "KomutaBridgeEA", notes) == "XAUUSDm"
    assert "acilamayan=['XAUUSD']" in notes[0]
    assert tidy.failed_symbols([tmp_path], "OtherEA") == set()


def test_a_saved_chart_beats_a_history_folder(tmp_path):
    hist = tmp_path / "Bases" / "Srv" / "history"
    (hist / "XAUUSD.r").mkdir(parents=True)
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm"))
    assert tidy.resolve_symbol("XAUUSD", [tmp_path]) == "XAUUSDm"


def test_resolve_cli_prints_notes_then_the_symbol_last(tmp_path):
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm"))
    r = subprocess.run([sys.executable, str(SCRIPT), "resolve", "XAUUSD", str(tmp_path)], capture_output=True, text=True)
    lines = r.stdout.strip().splitlines()
    assert lines[-1] == "XAUUSDm" and lines[0].startswith("aday:")


def _failed_log(root, symbol="XAUUSD"):
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "20261130.log").write_bytes(
        f"NR\t2\t12:35:19.237\tExperts\tinitializing of KomutaBridgeEA ({symbol},H1) failed with code 0 "
        "(symbol synchronization timeout)\r\n".encode("utf-16"))


def test_fresh_exness_account_tries_the_m_suffix_after_a_failed_open(tmp_path):
    """No saved chart yet (fresh install): after XAUUSD failed once, an Exness server gets XAUUSDm (tradegram default)."""
    _failed_log(tmp_path)
    notes = []
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "KomutaBridgeEA", notes, "Exness-MT5Trial16") == "XAUUSDm"
    assert any("Exness" in n for n in notes)
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "KomutaBridgeEA", [], "OtherBroker-Demo") == "XAUUSD"
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert tidy.resolve_symbol("XAUUSD", [fresh], "KomutaBridgeEA", [], "Exness-MT5Trial16") == "XAUUSDm"  # list: first try


def test_start_script_passes_only_the_server_line_as_a_hint():
    sh = (SCRIPT.parent / "start-mt5.sh").read_text(encoding="utf-8")
    assert "grep -a -m1 '^Server='" in sh and 'MT5_SERVER_HINT="$server_hint"' in sh
    assert "Password=" not in sh.split("server_hint=")[1].split("\n")[0]


def test_broker_list_is_wellformed_and_sourced():
    import json
    data = json.loads((SCRIPT.parent / "broker-symbols.json").read_text(encoding="utf-8"))
    brokers = tidy.load_brokers()
    assert len(brokers) == len(data["brokers"]) >= 10
    for b in brokers:
        assert b["name"] and b["server_prefixes"] and b["gold"] and b["sources"], b.get("name")
        assert all(src.startswith("https://") for src in b["sources"])
        assert "XAUUSD" in b["gold"] or "GOLD" in b["gold"]


def test_server_name_picks_the_broker_longest_prefix_first():
    brokers = tidy.load_brokers()
    assert tidy.match_broker("Exness-MT5Trial16", brokers)["name"] == "Exness"
    assert tidy.match_broker("ICMarketsSC-MT5-6", brokers)["name"] == "IC Markets"
    assert tidy.match_broker("XMGlobal-MT5 2", brokers)["name"].startswith("XM")
    assert tidy.match_broker("Axiory-Live", brokers) is None                  # never Axi
    assert tidy.match_broker("", brokers) is None and tidy.match_broker("SomeBroker-Demo", brokers) is None


def test_broker_list_drives_a_fresh_install_and_failed_names_are_skipped_in_order(tmp_path):
    srv = "Exness-MT5Trial16"
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "KomutaBridgeEA", [], srv) == "XAUUSDm"      # first start
    _failed_log(tmp_path, "XAUUSDm")
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "KomutaBridgeEA", [], srv) == "XAUUSD"       # next restart
    assert tidy.resolve_symbol("EURUSD", [tmp_path / "x"], "", [], srv) == "EURUSDm"              # forex suffix
    assert tidy.resolve_symbol("XAUUSD", [tmp_path / "x"], "", [], "XMGlobal-MT5 2") == "GOLD"


def test_a_saved_chart_beats_the_list_order(tmp_path):
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDc"))                  # a cent account the user really uses
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "", [], "Exness-MT5Real3") == "XAUUSDc"


def test_unknown_broker_falls_back_to_the_evidence_rules(tmp_path):
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSD.r"))
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "", [], "SomeBroker-Live") == "XAUUSD.r"
    assert tidy.resolve_symbol("XAUUSD", [tmp_path], "", [], "SomeBroker-Live", brokers=[]) == "XAUUSD.r"


def test_missing_or_broken_list_file_is_an_empty_list(tmp_path):
    assert tidy.load_brokers(tmp_path / "none.json") == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert tidy.load_brokers(bad) == []


def test_dockerfiles_ship_the_broker_list():
    for df in (SCRIPT.parent.parent.parent / "Dockerfile", SCRIPT.parent.parent / "combined" / "Dockerfile"):
        assert "deploy/mt5/broker-symbols.json" in df.read_text(encoding="utf-8"), df


def test_dead_blank_charts_are_moved_on_a_suffixed_account(tmp_path, monkeypatch):
    """Live: MT5 rewrites its default EURUSD/GBPUSD/USDCHF/USDJPY charts at every start; on an XAUUSDm account they stay
    blank, and the XAUUSD chart the EA could not open stayed too: 'a lot of screens again'."""
    monkeypatch.setenv("TIDY_BASE_SYMBOL", "XAUUSD")
    for i, sym in enumerate(("EURUSD", "GBPUSD", "USDCHF", "USDJPY"), 1):
        put(tmp_path, f"chart0{i}.chr", chr_text(symbol=sym))
    dead_gold = put(tmp_path, "chart05.chr", chr_text(symbol="XAUUSD"))
    styled = put(tmp_path, "chart06.chr", chr_text(symbol="EURUSD", indicators=("Moving Average",)))
    own = put(tmp_path, "chart07.chr", chr_text(symbol="EURUSDm"))
    other_period = put(tmp_path, "chart08.chr", chr_text(symbol="XAUUSDm", period=("1", "4")))
    rc = tidy.main(["XAUUSDm", "KomutaBridgeEA", str(tmp_path)])
    left = sorted(p.name for p in (tmp_path / "Profiles" / "Charts" / "Default").glob("*.chr"))
    assert rc == 10 and left == ["chart06.chr", "chart07.chr", "chart08.chr"]
    assert not dead_gold.exists() and styled.exists() and own.exists() and other_period.exists()
    assert len(list((tmp_path / "Profiles" / "_tidy-backup").rglob("*.chr"))) == 5


def test_symbols_the_journal_failed_are_moved_even_without_a_suffix(tmp_path, monkeypatch):
    monkeypatch.setenv("TIDY_BASE_SYMBOL", "XAUUSD")
    put(tmp_path, "chart01.chr", chr_text(symbol="GOLD", period=("1", "4")))
    keep = put(tmp_path, "chart02.chr", chr_text(symbol="EURUSD"))
    _failed_log(tmp_path, "GOLD")
    assert tidy.main(["XAUUSD", "KomutaBridgeEA", str(tmp_path)]) == 10      # plain account: no suffix rule
    assert keep.exists() and not (tmp_path / "Profiles" / "Charts" / "Default" / "chart01.chr").exists()


def test_no_dead_chart_rule_without_a_suffix_or_failure(tmp_path, monkeypatch):
    monkeypatch.delenv("TIDY_BASE_SYMBOL", raising=False)
    files = [put(tmp_path, f"chart0{i}.chr", chr_text(symbol=s)) for i, s in enumerate(("EURUSD", "GBPUSD"), 1)]
    tidy.main(["XAUUSD", "KomutaBridgeEA", str(tmp_path)])
    assert all(f.exists() for f in files)


def test_dead_charts_are_cleaned_even_when_the_ea_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("TIDY_BASE_SYMBOL", "XAUUSD")
    put(tmp_path, "chart01.chr", chr_text(symbol="XAUUSDm", ea="KomutaBridgeEA"))
    dead = put(tmp_path, "chart02.chr", chr_text(symbol="USDJPY"))
    assert tidy.main(["XAUUSDm", "KomutaBridgeEA", str(tmp_path)]) == 0 and not dead.exists()


# --- broker server list import (BROKER_SERVERS, start-mt5.sh broker_servers) ---

def test_every_broker_has_a_unique_key_and_only_cdn_installers():
    brokers = tidy.load_brokers()
    keys = [b["key"] for b in brokers]
    assert len(keys) == len(set(keys)) and all(k == k.lower() and k.isalnum() for k in keys)
    with_installer = [b["key"] for b in brokers if b["installer"]]
    assert "exness" in with_installer and len(with_installer) >= 5
    for b in brokers:
        assert b["installer"] == "" or tidy.INSTALLER_RE.fullmatch(b["installer"]), b["key"]


def test_broker_for_servers_picks_by_setting_or_login_server():
    brokers = tidy.load_brokers()
    pick = lambda setting, *servers: (lambda r: (r[0], r[1]["key"] if r[1] else None))(
        tidy.broker_for_servers(setting, list(servers), brokers))
    assert pick("0", "Exness-MT5Trial16") == ("off", None)
    assert pick("off") == ("off", None)
    assert pick("auto", "", "XMGlobal-MT5 2") == ("auto:XMGlobal-MT5 2", "xm")         # first known server
    assert pick("auto", "FBS-Real", "Exness-MT5Real8") == ("auto:none", None)           # never a broker further down
    assert pick("", "Exness-MT5Real8") == ("auto:Exness-MT5Real8", "exness")           # empty = auto
    assert pick("auto", "SomeBroker-Live") == ("auto:none", None)                      # unknown broker: nothing
    assert pick("auto", "", "") == ("auto:no-server", None)                            # no login yet: nothing
    assert pick("exness") == ("set", "exness")                                          # by key, no server needed
    assert pick("Pepperstone") == ("set", "pepperstone")                                # by name
    assert pick("ICMarketsSC-MT5-6") == ("set", "icmarkets")                            # by a server name
    assert pick("x") == ("unknown", None) and pick("nosuchbroker") == ("unknown", None)


def test_broker_cli_prints_one_tab_line(capsys):
    assert tidy.main(["broker", "auto", "Exness-MT5Trial16"]) == 0
    reason, key, name, url = capsys.readouterr().out.strip("\n").split("\x1f")
    assert (reason, key, name) == ("auto:Exness-MT5Trial16", "exness", "Exness")
    assert url.endswith("/exness5setup.exe")
    assert tidy.main(["broker", "auto", "Vantage-Live"]) == 0                           # listed, no installer known
    assert capsys.readouterr().out.strip("\n").split("\x1f") == ["auto:Vantage-Live", "vantage", "Vantage", ""]
    assert tidy.main(["broker", "0"]) == 0
    assert capsys.readouterr().out.strip("\n").split("\x1f") == ["off", "", "", ""]


def test_start_script_imports_any_listed_broker_and_keeps_the_old_exness_switch():
    sh = (SCRIPT.parent / "start-mt5.sh").read_text(encoding="utf-8")
    assert "exness_servers" not in sh and "exness5setup" not in sh                       # no hard-coded broker
    assert "broker_servers\n" in sh and 'chart-tidy.py broker "$setting"' in sh
    assert 'if [ -z "$setting" ] && [ -n "${EXNESS_SERVERS:-}" ]' in sh                   # old name still works
    assert '.exness-servers-v2' in sh                                                    # an earlier import counts
    assert '-newer "$stamp"' in sh and '[ -f "$stamp" ] || touch "$stamp"' in sh          # never another broker's list
    assert "IFS=$'\\x1f' read" in sh and "MT5_SERVER" not in sh.split("broker_servers() {")[1].split("\n}\n")[0]
    assert '.broker-servers-current' in sh and 'servers.dat.orig' in sh and "servers.dat.bak" not in sh


def test_a_vnc_login_in_the_journal_names_the_broker_for_the_next_start(tmp_path, monkeypatch, capsys):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "20261201.log").write_bytes((
        "NK\t0\tNetwork\t'51234567': authorization on Exness-MT5Trial16 failed (Invalid account)\r\n"
        "AB\t0\tNetwork\t'7001': authorized on XMGlobal-MT5 2 through Access Server #2 (ping: 40 ms)\r\n").encode("utf-16"))
    assert tidy.journal_servers([tmp_path]) == ["XMGlobal-MT5 2", "Exness-MT5Trial16"]   # latest line first
    assert tidy.journal_servers([tmp_path / "none"]) == []
    monkeypatch.setenv("BROKER_LOG_ROOT", str(tmp_path))
    assert tidy.main(["broker", "auto", ""]) == 0                                        # no startup.ini server
    assert capsys.readouterr().out.split("\x1f")[:2] == ["auto:XMGlobal-MT5 2", "xm"]   # latest journal login only
    assert tidy.main(["broker", "auto", "Exness-MT5Real8"]) == 0                         # the login line wins
    assert capsys.readouterr().out.split("\x1f")[1] == "exness"
    assert tidy.main(["broker", "auto", "FBS-Real"]) == 0                                # unlisted login: no journal
    assert capsys.readouterr().out.split("\x1f")[:2] == ["auto:none", ""]
