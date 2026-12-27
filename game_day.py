"""Should the Claude report run now? Prints REPORT, CHECK or STOP and why. Usage: python game_day.py ["YYYY-MM-DD HH:MM" Eastern]
The report task wakes at 40 minutes past several hours. Exactly one wake falls 65 to 125 minutes before the first kickoff.
REPORT: that wake. CHECK: later, with games left: make the report only if today's is missing. STOP: nothing to do."""
import csv, io, sys, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"


def decide(kickoffs, now):
    today = sorted(k for k in kickoffs if k.date() == now.date())
    if not today:
        return "STOP", "no NFL games today"
    left, first = [k for k in today if k > now], today[0]
    until = first - now
    when = f"first kickoff {first:%H:%M} ET, {len(left)} of {len(today)} games left"
    if until > timedelta(minutes=125):
        return "STOP", f"too early, a later wake has it ({when})"
    if until > timedelta(minutes=65):
        return "REPORT", when
    return ("CHECK", when) if left else ("STOP", "all of today's games have started")


def load():
    with urllib.request.urlopen(URL, timeout=60) as r:
        rows = csv.DictReader(io.StringIO(r.read().decode()))
        return [datetime.fromisoformat(f"{g['gameday']} {g['gametime']}").replace(tzinfo=ET) for g in rows
                if g["gameday"] >= "2026-08" and g["gametime"]]


if __name__ == "__main__":
    now = datetime.fromisoformat(sys.argv[1]).replace(tzinfo=ET) if len(sys.argv) > 1 else datetime.now(ET)
    print(*decide(load(), now), sep=": ")
