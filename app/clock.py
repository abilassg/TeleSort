"""Times for the regular checks. They are counted from 12:00 am, so a check that was started by hand never moves the next one."""
import time
from datetime import datetime, timedelta
from tg import TZ

DAY = 1440; WEEK = 10080
CHOICE = {'syn': (15, 30, 60, 360, DAY), 'bk': (5, 15, 30, 60, 360, DAY), 'mis': (DAY, WEEK)}      # minutes; the first of each is not always the usual one
USUAL = {'syn': 15, 'bk': 5, 'mis': DAY}


def midnight(now, days=0): d = datetime.fromtimestamp(now, TZ).date() + timedelta(days); return int(datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp())
def slots(minutes, now):
    """All times of the day this moment is in, by the clock on the wall, also on a day with a time change."""
    d = datetime.fromtimestamp(now, TZ).date(); return [int(datetime(d.year, d.month, d.day, m // 60, m % 60, tzinfo=TZ).timestamp()) for m in range(0, DAY, minutes)]
def after(minutes, now=None):
    """The next time of a check that runs every so many minutes. A weekly one runs on Monday at 12:00 am."""
    now = time.time() if now is None else now
    if minutes >= WEEK: return midnight(now, 7 - datetime.fromtimestamp(now, TZ).weekday())
    return min([t for t in slots(minutes, now) if t > now], default=midnight(now, 1))
def before(minutes, now=None):
    """The latest time that has passed already."""
    now = time.time() if now is None else now
    if minutes >= WEEK: return midnight(now, -datetime.fromtimestamp(now, TZ).weekday())
    return max(t for t in slots(minutes, now) if t <= now)
