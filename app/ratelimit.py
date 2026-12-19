"""Facebook rate limits seen in the log: when Facebook stopped serving photos,
how many it had served before, at what pace, and how long it lasted.

A *block* starts at the first sign of a limit (a photo page without download
URL, a 429 wait, a page answering 429, or "temporarily blocked") and ends when
Facebook serves a photo again. The *run* before a block goes from the end of
the previous block (or the first photo in the log) to its start.

"Served" means a photo page that gave its photo: downloaded, or already in the
archive. Archived photos count too: gallery-dl still opens their page (it
follows the album from photo to photo), and that is what Facebook limits.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Optional

SIGNALS = ("photo_retry_url", "wait_429", "blocked")
SERVED = ("downloaded", "skipped")


@dataclass
class Block:
    start: datetime
    end: Optional[datetime]            # None: still going
    kind: str                          # "no download URL" | "HTTP 429" | "blocked"
    set_id: Optional[str]
    served_before: int = 0             # photos served in the run before it
    run_start: Optional[datetime] = None
    served_24h: int = 0                # photos served in the 24 h before it
    skipped: int = 0                   # photos given up during the block
    waits: int = 0

    @property
    def run_hours(self) -> float:
        return max(0.0, (self.start - self.run_start).total_seconds() / 3600) if self.run_start else 0.0

    @property
    def pace(self) -> Optional[float]:
        """Photos served per hour in the run before the block (pauses included)."""
        h = self.run_hours
        return self.served_before / h if h >= 0.1 else None

    def duration(self, now: datetime) -> float:
        return max(0.0, ((self.end or now) - self.start).total_seconds())


@dataclass
class Report:
    blocks: list = field(default_factory=list)          # newest first
    served_total: int = 0
    first_photo: Optional[datetime] = None
    spp: Optional[float] = None                         # seconds per photo now
    request_sleep: Optional[float] = None               # mean "sleep-request" now
    served_last_hour: int = 0
    served_last_24h: int = 0
    last_ts: Optional[datetime] = None                  # last log line
    stale: bool = False                                 # the log has been quiet for hours

    @property
    def until(self) -> Optional[datetime]:
        """End used for a block that is not over: now, or the last log line if the log went quiet."""
        return self.last_ts if self.stale else None

    @property
    def ongoing(self) -> Optional[Block]:
        return self.blocks[0] if self.blocks and self.blocks[0].end is None else None

    def finished(self) -> list:
        return [b for b in self.blocks if b.end is not None]

    def typical(self) -> dict:
        """Medians over the blocks that had a real run before them."""
        bs = [b for b in self.blocks if b.pace is not None]
        if not bs:
            return {}
        done = self.finished()
        return {
            "served": median(b.served_before for b in bs),
            "hours": median(b.run_hours for b in bs),
            "pace": median(b.pace for b in bs),
            "slowest_pace": min(b.pace for b in bs),
            "served_24h": median(b.served_24h for b in bs),
            "lasted": median((b.end - b.start).total_seconds() for b in done) if done else None,
        }

    def suggestion(self) -> Optional[dict]:
        """A pace below the slowest one that still got blocked, as sleep-request."""
        t = self.typical()
        if not t or not self.spp:
            return None
        target = max(10.0, 0.7 * t["slowest_pace"])          # photos per hour
        spp = 3600.0 / target
        overhead = max(0.0, self.spp - (self.request_sleep or 0.0))   # download sleep, transfer...
        center = spp - overhead
        if center <= (self.request_sleep or 0) + 1:
            return {"target": target, "spp": spp, "already": True}
        lo, hi = max(1, round(center * 0.67)), max(2, round(center * 1.33))
        return {"target": target, "spp": spp, "lo": lo, "hi": hi, "already": False,
                "overhead": overhead}


def _served_times(state) -> list:
    out = []
    for s in state.sessions:
        for j in s.jobs:
            for p in j.photos.values():
                if p.status in SERVED:
                    out.append(p.last_ts)
    out.sort()
    return out


def analyse(state, now: datetime, spp: Optional[float] = None) -> Report:
    served = _served_times(state)
    rep = Report(served_total=len(served), first_photo=served[0] if served else None, spp=spp)
    if rep.spp is None:
        # typical time between two photos while it runs normally (waits and 1 h pauses left out)
        recent = served[-500:]
        gaps = [(b - a).total_seconds() for a, b in zip(recent, recent[1:])]
        gaps = [g for g in gaps if 0 < g < 300]
        rep.spp = median(gaps) if len(gaps) >= 5 else None
    rep.served_last_hour = len(served) - bisect_left(served, now - timedelta(hours=1))
    rep.served_last_24h = len(served) - bisect_left(served, now - timedelta(hours=24))
    rep.last_ts = state.last_ts
    rep.stale = bool(state.last_ts and (now - state.last_ts) > timedelta(hours=6))
    s = state.session
    if s is not None and s.sleep_counts.get("request"):
        rep.request_sleep = s.sleep_seconds["request"] / s.sleep_counts["request"]

    events = sorted((e for e in state.events
                     if e.kind in SIGNALS or e.kind == "photo_missing"
                     or (e.kind == "page_status" and "429" in e.message)), key=lambda e: e.ts)
    blocks: list[Block] = []
    cur: Optional[Block] = None
    for e in events:
        if cur is not None and cur.end is None:
            # the block is over once a photo was served after it started
            i = bisect_left(served, cur.start + timedelta(seconds=1))
            if i < len(served) and served[i] <= e.ts:
                cur.end = served[i]
        if e.kind == "photo_missing":
            if cur is not None and (cur.end is None or e.ts <= cur.end):
                cur.skipped += 1
            continue
        if cur is None or cur.end is not None:
            cur = Block(e.ts, None, "", e.set_id)
            blocks.append(cur)
        if e.kind == "wait_429":
            cur.waits += 1
        kind = {"blocked": "blocked", "photo_retry_url": "no download URL"}.get(e.kind, "HTTP 429")
        rank = ("HTTP 429", "no download URL", "blocked")
        if not cur.kind or rank.index(kind) > rank.index(cur.kind):
            cur.kind = kind
    if cur is not None and cur.end is None:
        i = bisect_left(served, cur.start + timedelta(seconds=1))
        if i < len(served):
            cur.end = served[i]
    prev_end = rep.first_photo
    for b in blocks:
        b.run_start = prev_end if prev_end and prev_end <= b.start else None
        lo = bisect_left(served, b.run_start) if b.run_start else 0
        hi = bisect_left(served, b.start)
        b.served_before = max(0, hi - lo)
        b.served_24h = hi - bisect_left(served, b.start - timedelta(hours=24))
        prev_end = b.end or b.start
    rep.blocks = list(reversed(blocks))
    return rep
