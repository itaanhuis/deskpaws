import asyncio
import email
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from companion.config import Settings
from companion.safety import ConfirmSpec, Risk
from companion.tools import ToolContext, ToolError, ToolRegistry, coerce_args, params
from companion.tools.apps import AppIndex, parse_desktop_file
from companion.tools.browser import normalize_url, search_url
from companion.tools.calendar_tool import LocalCalendar, build_event, parse_when
from companion.tools.email_tool import message_body_text, validate_addresses
from companion.tools.system_updates import _count_apt, _count_dnf, _count_snap, _count_winget
from companion.tools.web import assert_public_url, html_to_text, parse_ddg_html


# --------------------------------------------------------------------------- #
# Registry guardrails
# --------------------------------------------------------------------------- #
class FakeBroker:
    def __init__(self, answer: bool):
        self.answer = answer
        self.asked: list[ConfirmSpec] = []

    async def confirm(self, spec, source):
        self.asked.append(spec)
        return self.answer


def _ctx(settings=None):
    return ToolContext(settings=settings or Settings(), services=None)


def test_coerce_args():
    schema = params({"n": {"type": "integer", "minimum": 1, "maximum": 10}, "flag": {"type": "boolean"},
                     "kind": {"type": "string", "enum": ["a", "b"]}, "tags": {"type": "array"}}, ["n"])
    assert coerce_args(schema, {"n": "3.0", "flag": "yes", "tags": "x, y", "bogus": 1}) == {"n": 3, "flag": True, "tags": ["x", "y"]}
    assert coerce_args(schema, {"n": 99})["n"] == 10
    with pytest.raises(ToolError):
        coerce_args(schema, {"n": 1, "kind": "c"})
    with pytest.raises(ToolError):
        coerce_args(schema, {})


@pytest.mark.asyncio
async def test_registry_confirmation_and_gating():
    reg = ToolRegistry()
    calls = []
    reg.tool("danger", "x", params({"v": {"type": "string"}}, ["v"]), risk=Risk.DANGEROUS,
             confirm=lambda a, c: ConfirmSpec(title=f"run {a['v']}?"))(lambda ctx, v: calls.append(v) or "ran")
    reg.tool("online_only", "x", requires_online=True)(lambda ctx: "web")
    reg.tool("boom", "x")(lambda ctx: 1 / 0)

    reg.broker = FakeBroker(False)
    r = await reg.execute("danger", {"v": "a"}, _ctx())
    assert not r.ok and "declined" in r.content and calls == []
    assert reg.broker.asked[0].risk == Risk.DANGEROUS

    reg.broker = FakeBroker(True)
    r = await reg.execute("danger", {"v": "b"}, _ctx())
    assert r.ok and r.content == "ran" and calls == ["b"]

    r = await reg.execute("online_only", {}, _ctx())
    assert not r.ok and "offline" in r.content.lower()
    online = Settings()
    online.agent.online_enabled = True
    assert (await reg.execute("online_only", {}, _ctx(online))).content == "web"
    assert "online_only" not in reg.names(Settings()) and "online_only" in reg.names(online)

    r = await reg.execute("boom", {}, _ctx())
    assert not r.ok and "ZeroDivisionError" in r.content
    r = await reg.execute("nope", {}, _ctx())
    assert not r.ok


def test_builtin_tools_have_valid_schemas():
    from companion.tools import load_builtin_tools

    reg = load_builtin_tools()
    for t in reg.all():
        sch = t.schema()["function"]
        assert sch["parameters"]["type"] == "object"
        assert set(sch["parameters"]["required"]) <= set(sch["parameters"]["properties"])
        if t.risk > Risk.SAFE:
            assert t.confirm is not None, f"{t.name} needs a confirm builder"
    names = {t.name for t in reg.all()}
    assert {"open_app", "close_app", "open_url", "browser_search", "web_search", "fetch_webpage",
            "calendar_list_events", "calendar_create_event", "email_list", "email_read", "email_draft",
            "email_send", "check_updates", "run_updates", "system_info", "run_command",
            "analyze_screen", "analyze_webcam"} <= names
    default = reg.names(Settings())
    assert "run_command" not in default and "web_search" not in default and "email_send" not in default


# --------------------------------------------------------------------------- #
# Calendar
# --------------------------------------------------------------------------- #
def test_parse_when():
    now = datetime(2026, 12, 4, 10, 0).astimezone()
    assert parse_when("2026-12-05T14:30", now).hour == 14
    assert parse_when("2026-12-05 09:15", now).minute == 15
    assert parse_when("2026-12-25", now) == date(2026, 12, 25)
    assert parse_when("tomorrow at 15:00", now).date() == date(2026, 12, 5)
    assert parse_when("morgen 08:00", now).hour == 8
    with pytest.raises(ToolError):
        parse_when("next blursday", now)


def test_local_calendar_roundtrip(tmp_path: Path):
    cal = LocalCalendar(tmp_path / "cal.ics")
    start = datetime.now().astimezone().replace(microsecond=0) + timedelta(days=1)
    cal.add(build_event("Dentist", start, start + timedelta(hours=1), "Main St", ""))
    cal.add(build_event("Holiday", start.date() + timedelta(days=2), start.date() + timedelta(days=3), "", ""))
    events = cal.list(start - timedelta(days=1), start + timedelta(days=7))
    assert [e.summary for e in events] == ["Dentist", "Holiday"]
    assert "Dentist @ Main St" in events[0].format()
    assert "(all day)" in events[1].format()


# --------------------------------------------------------------------------- #
# Browser / web
# --------------------------------------------------------------------------- #
def test_normalize_url():
    assert normalize_url("example.com") == "https://example.com"
    for bad in ("javascript:alert(1)", "file:///etc/passwd", ""):
        with pytest.raises(ToolError):
            normalize_url(bad)
    assert search_url(Settings(), "rtl sdr").endswith("q=rtl+sdr")


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://localhost:11434/api/tags", "http://127.0.0.1/", "http://10.0.0.1/",
                                 "http://192.168.1.1/admin", "http://169.254.169.254/latest/meta-data", "http://router.lan/"])
async def test_ssrf_guard_blocks_local(url):
    with pytest.raises(ToolError):
        await assert_public_url(url)


def test_parse_ddg_html():
    html = """
    <div class="result results_links result--ad"><div class="x"><a class="result__a" href="https://ads.example/">AD</a></div></div>
    <div class="result"><h2><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.rtl-sdr.com%2F&amp;rut=abc">RTL-SDR <b>Blog</b></a></h2>
    <a class="result__snippet" href="x">Cheap <b>software defined</b> radio</a></div>
    """
    res = parse_ddg_html(html)
    assert res == [{"title": "RTL-SDR Blog", "url": "https://www.rtl-sdr.com/", "snippet": "Cheap software defined radio"}]


def test_html_to_text():
    title, text = html_to_text("<html><head><title>T</title><script>evil()</script></head><body><p>Hello</p><p>World &amp; co</p></body></html>")
    assert title == "T" and text.split() == ["Hello", "World", "&", "co"]
    assert "evil" not in text


# --------------------------------------------------------------------------- #
# Apps
# --------------------------------------------------------------------------- #
def test_parse_desktop_file(tmp_path: Path):
    f = tmp_path / "org.example.Gqrx.desktop"
    f.write_text("[Desktop Entry]\nType=Application\nName=Gqrx\nName[nl]=Gqrx SDR\nGenericName=Software Defined Radio\n"
                 "Exec=gqrx %F\nTerminal=false\n", encoding="utf-8")
    e = parse_desktop_file(f, "nl")
    assert e.name == "Gqrx" and "Software Defined Radio" in e.aliases and "Gqrx SDR" in e.aliases
    hidden = tmp_path / "h.desktop"
    hidden.write_text("[Desktop Entry]\nType=Application\nName=H\nExec=h\nNoDisplay=true\n")
    assert parse_desktop_file(hidden) is None


def test_app_index_fuzzy(monkeypatch, tmp_path):
    from companion.tools.apps import AppEntry

    idx = AppIndex()
    monkeypatch.setattr(idx, "_scan", lambda lang: [AppEntry("Firefox", "firefox", "desktop", ["Web Browser"]),
                                                    AppEntry("Wireshark", "wireshark", "desktop"),
                                                    AppEntry("GNU Radio Companion", "grc", "desktop")])
    assert idx.find("firefox")[0].name == "Firefox"
    assert idx.find("wireshak")[0].name == "Wireshark"  # typo tolerance
    assert idx.find("gnu radio")[0].name == "GNU Radio Companion"
    assert idx.find("the firefox app")[0].name == "Firefox"


# --------------------------------------------------------------------------- #
# E-mail
# --------------------------------------------------------------------------- #
def test_validate_addresses():
    assert validate_addresses("a@b.nl, Bob <bob@example.com>") == ["a@b.nl", "bob@example.com"]
    with pytest.raises(ToolError):
        validate_addresses("not-an-address")


def test_message_body_html_fallback():
    raw = (b"From: x@y.z\r\nSubject: hi\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
           b"<p>Hello <b>there</b></p><script>bad()</script>")
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    assert message_body_text(msg) == "Hello there"


# --------------------------------------------------------------------------- #
# Update output parsers
# --------------------------------------------------------------------------- #
def test_update_parsers():
    apt = "Listing...\nfirefox/jammy-updates 120.0 amd64 [upgradable from: 119.0]\nvim/jammy 9.0 amd64 [upgradable from: 8.2]\n"
    assert len(_count_apt(apt)) == 2
    dnf = "\nkernel.x86_64   6.6.1-200.fc39   updates\ncurl.x86_64  8.2.1-4.fc39  updates\nObsoleting Packages\nfoo.x86_64 1 2\n"
    assert len(_count_dnf(dnf)) == 2
    assert _count_snap("All snaps up to date.") == []
    winget = ("Name      Id            Version  Available Source\n-----------------------------------------------\n"
              "Git       Git.Git       2.40     2.44      winget\n7-Zip     7zip.7zip     22.01    23.01     winget\n"
              "2 upgrades available.\n")
    assert len(_count_winget(winget)) == 2
