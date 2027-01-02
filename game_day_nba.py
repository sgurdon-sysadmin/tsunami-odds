"""Should the NBA report run now? Same answers and rules as game_day.py. Usage: python game_day_nba.py ["YYYY-MM-DD HH:MM" Eastern]"""
import sys, urllib.request
from datetime import datetime
import pandas as pd
from game_day import ET, decide

URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_schedules/nba_schedule_{}.parquet"


def load(now):
    path, _ = urllib.request.urlretrieve(URL.format(now.year + (now.month >= 8)))
    return [t.to_pydatetime() for t in pd.to_datetime(pd.read_parquet(path).date, utc=True).dt.tz_convert(ET)]


if __name__ == "__main__":
    now = datetime.fromisoformat(sys.argv[1]).replace(tzinfo=ET) if len(sys.argv) > 1 else datetime.now(ET)
    print(": ".join(decide(load(now), now)).replace("NFL", "NBA").replace("kickoff", "tip"))
