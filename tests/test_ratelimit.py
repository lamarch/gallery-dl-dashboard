import os
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

from fakelog import FakeLog  # noqa: E402
from app.logparse import LogState, set_log_tz  # noqa: E402
from app.ratelimit import analyse  # noqa: E402

set_log_tz(timezone.utc)


def state_of(f):
    st = LogState()
    for line in f.text().splitlines():
        st.feed_line(line)
    return st


def build():
    f = FakeLog("2026-12-01 08:00:00")
    f.session_start()
    f.job_start("a.1", sleep_extractor=0, archive=True)
    for i in range(1, 41):                       # 40 photos at ~21 s each
        f.photo(f"1{i:04d}")
    f.page("10041")
    f.no_url_retry("10041", 900)                 # block 1: soft block, 2 waits
    f.page("10041")
    f.no_url_retry("10041", 1800)
    f.page("10041").download("10041")            # served again: block 1 over
    for i in range(42, 62):                      # 20 more photos
        f.photo(f"1{i:04d}")
    f.page("10062")
    for n in range(4):
        f.no_url_retry("10062", 900)
        f.page("10062")
    f.no_url_skip("10062")                       # given up: skipped
    f.page("10063")
    f.no_url_retry("10063", 900)                 # still blocked at the end of the log
    return f


def test_blocks():
    f = build()
    st = state_of(f)
    now = f.t.replace(tzinfo=timezone.utc) + timedelta(minutes=5)
    rep = analyse(st, now)
    assert len(rep.blocks) == 2
    second, first = rep.blocks                   # newest first
    assert first.kind == "no download URL" and first.served_before == 40 and first.end is not None
    assert first.waits == 2 and first.skipped == 0
    assert 0.2 < first.run_hours < 0.3 and 150 < first.pace < 200
    assert (first.end - first.start).total_seconds() > 2700           # 900 + 1800 s of waits
    assert second.served_before == 21                                 # 10041 + 20 more
    assert second.skipped == 1 and second.end is None and rep.ongoing is second
    assert second.served_24h == 61
    assert not rep.stale
    later = analyse(st, now + timedelta(days=3))
    assert later.stale and later.until == st.last_ts
    assert rep.served_total == 61
    assert 15 < rep.spp < 30                                          # waits left out


def test_suggestion():
    st = state_of(build())
    rep = analyse(st, datetime(2026, 12, 2, tzinfo=timezone.utc))
    sg = rep.suggestion()
    assert sg and not sg["already"]
    assert sg["target"] < rep.typical()["slowest_pace"]
    assert sg["lo"] < sg["hi"]
    assert sg["spp"] > rep.spp


def test_no_limit():
    f = FakeLog()
    f.session_start()
    f.job_start("a.1", sleep_extractor=0)
    for i in range(1, 6):
        f.photo(f"2{i:04d}")
    rep = analyse(state_of(f), datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert rep.blocks == [] and rep.typical() == {} and rep.suggestion() is None and rep.served_total == 4


def test_page(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("httpx")
    log = tmp_path / "fb-dl.log"
    log.write_text(build().text())
    for k, v in {"DATA_DIR": str(tmp_path), "INTEGRITY": "0", "LOG_FILE": str(log),
                 "ALBUMS_FILE": str(tmp_path / "x.txt"), "DOWNLOADS_ROOT": str(tmp_path / "dl")}.items():
        monkeypatch.setenv(k, v)
    import importlib
    import app.main as m
    m = importlib.reload(m)
    from fastapi.testclient import TestClient
    with TestClient(m.app) as c:
        html = c.get("/limits").text
        assert "had not ended when the log stopped" in html          # the test log is old
        assert "no download URL" in html and "sleep-request" in html
