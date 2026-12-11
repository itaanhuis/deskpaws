"""Calendar tools: local .ics calendar (offline default) or CalDAV (Nextcloud,
iCloud, Fastmail, Radicale, Google via CalDAV…). New events can additionally be
handed to the OS calendar app (Outlook / Calendar.app / Thunderbird) as an .ics.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional, Union

from icalendar import Calendar, Event

from ..platform_utils import open_with_default_app
from ..safety import ConfirmSpec, Risk
from . import ToolContext, ToolError, params, tool

log = logging.getLogger(__name__)
_FILE_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# Date parsing
# --------------------------------------------------------------------------- #
def local_tz():
    return datetime.now().astimezone().tzinfo


_RELATIVE = {"today": 0, "vandaag": 0, "tomorrow": 1, "morgen": 1, "overmorgen": 2, "day after tomorrow": 2}


def parse_when(value: str, now: Optional[datetime] = None) -> Union[datetime, date]:
    """Parse ISO-ish date/time strings. Returns a ``date`` for all-day values."""
    now = now or datetime.now().astimezone()
    s = value.strip().lower().replace("/", "-")
    for word, offset in sorted(_RELATIVE.items(), key=lambda kv: -len(kv[0])):
        if s.startswith(word):
            day = (now + timedelta(days=offset)).date().isoformat()
            s = (day + " " + s[len(word):].strip(" ,at")).strip()
            break
    if re.fullmatch(r"\d{1,2}:\d{2}", s):
        s = f"{now.date().isoformat()} {s}"
    s = s.replace(" ", "T", 1) if re.match(r"\d{4}-\d{2}-\d{2} \d", s) else s
    s = s.rstrip("z")  # treat trailing Z loosely as local – small models add it carelessly
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ToolError(f"Could not understand the date/time '{value}'. Use YYYY-MM-DDTHH:MM.") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=local_tz())


def _as_dt(v: Union[date, datetime]) -> datetime:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=local_tz())
    return datetime.combine(v, time.min, tzinfo=local_tz())


@dataclass
class EventView:
    summary: str
    start: Union[date, datetime]
    end: Optional[Union[date, datetime]]
    location: str = ""

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def format(self) -> str:
        if self.all_day:
            when = f"{self.start:%a %d %b} (all day)"
        else:
            s = _as_dt(self.start).astimezone(local_tz())
            when = f"{s:%a %d %b %H:%M}"
            if self.end is not None and isinstance(self.end, datetime):
                when += f"–{_as_dt(self.end).astimezone(local_tz()):%H:%M}"
        loc = f" @ {self.location}" if self.location else ""
        return f"{when}  {self.summary}{loc}"


def _event_view(comp) -> EventView:
    start = comp.get("dtstart").dt
    end = comp.get("dtend").dt if comp.get("dtend") is not None else None
    return EventView(str(comp.get("summary", "(no title)")), start, end, str(comp.get("location", "") or ""))


def build_event(title: str, start: Union[date, datetime], end: Union[date, datetime], location: str, description: str) -> Event:
    ev = Event()
    ev.add("uid", f"{uuid.uuid4()}@deskpaws")
    ev.add("dtstamp", datetime.now().astimezone())
    ev.add("summary", title)
    ev.add("dtstart", start)
    ev.add("dtend", end)
    if location:
        ev.add("location", location)
    if description:
        ev.add("description", description)
    return ev


def wrap_calendar(*events: Event) -> Calendar:
    cal = Calendar()
    cal.add("prodid", "-//DeskPaws//Desktop Companion//EN")
    cal.add("version", "2.0")
    for ev in events:
        cal.add_component(ev)
    return cal


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #
class LocalCalendar:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> Calendar:
        if self.path.exists():
            try:
                return Calendar.from_ical(self.path.read_bytes())
            except ValueError as exc:
                raise ToolError(f"Local calendar file is corrupt: {exc}") from exc
        return wrap_calendar()

    def list(self, start: datetime, end: datetime) -> list[EventView]:
        import recurring_ical_events

        with _FILE_LOCK:
            cal = self._load()
        comps = recurring_ical_events.of(cal).between(start, end)
        return sorted((_event_view(c) for c in comps), key=lambda e: _as_dt(e.start))

    def add(self, ev: Event) -> None:
        with _FILE_LOCK:
            cal = self._load()
            cal.add_component(ev)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(cal.to_ical())
            tmp.replace(self.path)


class CalDavCalendar:
    def __init__(self, url: str, username: str, password: str, calendar_name: str) -> None:
        if not url:
            raise ToolError("CalDAV URL is not configured (Settings → Calendar).")
        self.url, self.username, self.password, self.calendar_name = url, username, password, calendar_name

    def _calendar(self):
        import caldav

        client = caldav.DAVClient(url=self.url, username=self.username or None, password=self.password or None)
        calendars = client.principal().calendars()
        if not calendars:
            raise ToolError("No calendars found on the CalDAV server.")
        if self.calendar_name:
            for c in calendars:
                if (getattr(c, "name", None) or "").casefold() == self.calendar_name.casefold():
                    return c
            raise ToolError(f"Calendar '{self.calendar_name}' not found on the server.")
        return calendars[0]

    def list(self, start: datetime, end: datetime) -> list[EventView]:
        cal = self._calendar()
        try:
            found = cal.search(start=start, end=end, event=True, expand=True)
        except TypeError:  # very old caldav
            found = cal.date_search(start, end, expand=True)
        views: list[EventView] = []
        for item in found:
            parsed = Calendar.from_ical(item.data)
            for comp in parsed.walk("VEVENT"):
                views.append(_event_view(comp))
        return sorted(views, key=lambda e: _as_dt(e.start))

    def add(self, ev: Event) -> None:
        self._calendar().save_event(wrap_calendar(ev).to_ical().decode())


def get_backend(ctx: ToolContext):
    c = ctx.settings.calendar
    if c.backend == "caldav":
        pw = ctx.services.secrets.get("caldav_password") or ""
        return CalDavCalendar(c.caldav_url, c.username, pw, c.calendar_name)
    return LocalCalendar(ctx.services.paths.calendar_file)


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #
@tool(
    "calendar_list_events",
    "List calendar events in a date range (default: today and the next 7 days).",
    params({
        "start_date": {"type": "string", "description": "YYYY-MM-DD (default today)"},
        "days": {"type": "integer", "minimum": 1, "maximum": 60, "description": "Number of days (default 7)"},
    }),
    group="calendar",
    timeout_s=45,
)
def calendar_list_events(ctx: ToolContext, start_date: str = "", days: int = 7) -> str:
    start_v = parse_when(start_date) if start_date else datetime.now().astimezone().date()
    start = _as_dt(start_v if isinstance(start_v, date) and not isinstance(start_v, datetime) else start_v.date())
    end = start + timedelta(days=days)
    events = get_backend(ctx).list(start, end)
    if not events:
        return f"No events between {start:%a %d %b} and {end - timedelta(days=1):%a %d %b}."
    return "\n".join(e.format() for e in events[:40])


def _event_times(args: dict) -> tuple[Union[date, datetime], Union[date, datetime]]:
    start = parse_when(args["start"])
    if args.get("end"):
        end = parse_when(args["end"])
    elif isinstance(start, datetime):
        end = start + timedelta(minutes=int(args.get("duration_minutes") or 60))
    else:
        end = start + timedelta(days=1)
    if type(start) is not type(end):  # mixed all-day / timed → treat as timed
        start, end = _as_dt(start), _as_dt(end)
    if end <= start:
        raise ToolError("The event must end after it starts.")
    return start, end


def _confirm_event(args: dict, ctx: ToolContext) -> ConfirmSpec:
    start, end = _event_times(args)
    view = EventView(args["title"], start, end, args.get("location", ""))
    target = "your CalDAV calendar" if ctx.settings.calendar.backend == "caldav" else "your local calendar"
    return ConfirmSpec(
        title=f"Add event to {target}?",
        details=view.format() + (f"\n{args['description']}" if args.get("description") else ""),
        voice_prompt=f"Shall I add {args['title']} on {view.format().split('  ')[0]}?",
    )


@tool(
    "calendar_create_event",
    "Create a calendar event. The user is asked to confirm.",
    params({
        "title": {"type": "string"},
        "start": {"type": "string", "description": "Start, YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day)"},
        "end": {"type": "string", "description": "Optional end, YYYY-MM-DDTHH:MM"},
        "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 1440},
        "location": {"type": "string"},
        "description": {"type": "string"},
    }, ["title", "start"]),
    risk=Risk.CONFIRM,
    confirm=_confirm_event,
    group="calendar",
    timeout_s=45,
)
def calendar_create_event(ctx: ToolContext, title: str, start: str, end: str = "", duration_minutes: int = 60,
                          location: str = "", description: str = "") -> str:
    s, e = _event_times({"start": start, "end": end, "duration_minutes": duration_minutes})
    ev = build_event(title, s, e, location, description)
    get_backend(ctx).add(ev)
    msg = f"Added '{title}' – {EventView(title, s, e, location).format()}."
    if ctx.settings.calendar.open_in_native_app:
        ics = ctx.services.paths.tmp_dir / f"event-{uuid.uuid4().hex[:8]}.ics"
        ics.write_bytes(wrap_calendar(ev).to_ical())
        try:
            open_with_default_app(str(ics))
            msg += " Also opened it in your calendar app for import."
        except Exception as exc:
            log.warning("Opening .ics failed: %s", exc)
    return msg
