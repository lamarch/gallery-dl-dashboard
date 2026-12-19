import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from app.logparse import LogState, LogTail, sanitize_url, set_id_from_url  # noqa: E402
from fakelog import FakeLog  # noqa: E402


def parse(text):
    st = LogState()
    for line in text.splitlines(True):
        st.feed_line(line)
    return st


def scenario():
    f = FakeLog()
    for _ in range(8):
        f.raw("[%(asctime)s][%(levelname)s] %(name)s: %(message)s")
    f.session_start()
    # Album A: downloaded, skipped, soft-blocked twice then missing, downloaded, end
    f.job_start("a.100")
    f.photo("1001").skipped("1002")
    f.page("1003").no_url_retry("1003").page("1003").no_url_retry("1003").page("1003").no_url_skip("1003")
    f.page("1004").download_retry(1).download("1004", size=1000, avif=False)
    f.end_chain()
    # Album B: power cut in the middle
    f.job_start("a.200")
    f.photo("2001").photo("2002")
    f.at(7200)
    # restart after the power cut, now with the archive
    f.session_start()
    f.job_start("a.200", archive=True)
    f.skipped("2001").skipped("2002").photo("2003").jump("2003", "9999999")
    # Album C: blocked
    f.job_start("a.300", archive=True)
    f.photo("3001").page("3002").blocked("3002")
    f.wrapper_exit(4)
    return f


def test_sessions_and_jobs():
    st = parse(scenario().text())
    assert st.bad_format_lines == 8
    assert len(st.sessions) == 2
    s1, s2 = st.sessions
    assert s1.end_reason == "interrupted" and s1.exit_code is None
    assert s2.end_reason == "exited" and s2.exit_code == 4
    assert s2.archive is True and s1.archive is None
    assert [j.set_id for j in st.jobs] == ["a.100", "a.200", "a.200", "a.300"]
    a, b1, b2, c = st.jobs
    assert a.end_reason == "complete"
    assert b1.end_reason == "interrupted"
    assert b2.end_reason == "jump"
    assert c.end_reason == "blocked"
    assert s1.sleep_seconds["extractor"] == 7200
    assert s1.wait_count == 2 and s1.wait_seconds == 1800


def test_photos():
    st = parse(scenario().text())
    a, b1, b2, c = st.jobs
    assert {k: p.status for k, p in a.photos.items()} == {
        "1001": "downloaded", "1002": "skipped", "1003": "missing", "1004": "downloaded"}
    assert a.photos["1003"].url_retries == 2 and a.photos["1003"].page_requests == 3
    assert a.photos["1004"].download_retries == 1
    assert a.photos["1001"].filename == "20250506_082802_1001.jpg"
    assert a.bytes == 812345 + 1000
    assert {k: p.status for k, p in b2.photos.items()} == {
        "2001": "skipped", "2002": "skipped", "2003": "downloaded"}
    assert c.photos["3002"].status == "skipped"   # page loaded, then blocked: no file


def test_events_and_privacy():
    text = scenario().text()
    st = parse(text)
    kinds = [e.kind for e in st.events]
    assert kinds.count("photo_missing") == 1
    assert kinds.count("photo_retry_url") == 2
    assert kinds.count("wait_429") == 2
    assert "session_interrupted" in kinds and "blocked" in kinds and "jump" in kinds
    assert "download_retry" in kinds and "wrapper_exit" in kinds
    blocked = next(e for e in st.events if e.kind == "blocked")
    assert any("Traceback" in d for d in blocked.details)        # pre-logged traceback
    assert any("setextract" in d for d in blocked.details)       # message continuation
    assert not st.unrecognized, st.unrecognized
    # no CDN token anywhere in what we keep
    dump = repr([(e.message, e.details) for e in st.events]) + repr([j.url for j in st.jobs])
    assert "SECRET" not in dump and "fbcdn" not in dump


def test_sanitize():
    assert sanitize_url("https://scontent.xx.fbcdn.net/v/x.jpg?oh=1&oe=2") == "<cdn>"
    assert sanitize_url("https://www.facebook.com/photo/?fbid=1&set=a.2&__tn__=X") == "/photo/?fbid=1&set=a.2"
    assert set_id_from_url("https://www.facebook.com/media/set/?set=a.123&type=3") == "a.123"
    assert set_id_from_url("https://www.facebook.com/photo/?fbid=1&set=a.123.") in ("a.123", "a.123.")


def test_tail_incremental_and_rotation(tmp_path):
    p = tmp_path / "fb-dl.log"
    text = scenario().text()
    half = len(text) // 2
    p.write_text(text[:half])
    t = LogTail(str(p))
    t.poll()
    with open(p, "a") as fh:
        fh.write(text[half:])
    t.poll()
    full = parse(text)
    assert len(t.state.events) == len(full.events)
    assert [j.end_reason for j in t.state.jobs] == [j.end_reason for j in full.jobs]
    # truncation -> full reparse
    p.write_text(FakeLog().session_start().text())
    t.poll()
    assert t.resets == 1 and len(t.state.sessions) == 1


def test_big_log_speed(tmp_path):
    import time
    f = FakeLog().session_start()
    for a in range(60):
        f.job_start(f"a.{a}")
        for i in range(500):
            f.photo(str(10**6 * (a + 1) + i))
        f.end_chain()
    text = f.text()
    t0 = time.perf_counter()
    st = parse(text)
    dt = time.perf_counter() - t0
    assert len(st.jobs) == 60 and sum(len(j.photos) for j in st.jobs) == 30000
    print(f"{len(text)/1e6:.1f} MB parsed in {dt:.2f}s")
    assert dt < 20


def test_pass_and_session_durations():
    from datetime import timedelta
    f = FakeLog().session_start()
    f.job_start("a.1")                                  # 1 h pause (sleep-extractor)
    f.photo("11").page("12").no_url_retry("12", seconds=900).page("12").download("12")
    f.end_chain()
    f.job_start("a.2")                                  # still running at the end of the log
    f.photo("21")
    st = parse(f.text())
    a, b = st.jobs
    d = a.durations()
    assert d["pause"] == 3600 and d["waits"] == 900
    assert d["total"] == (a.end - a.start).total_seconds()
    assert abs(d["work"] - (d["total"] - 3600 - 900)) < 1e-6 and d["work"] > 0
    # a running pass counts up to "now"
    later = b.last_ts + timedelta(minutes=10)
    assert b.durations(later)["total"] == (later - b.start).total_seconds()
    s = st.sessions[0].durations(later)
    assert s["pause"] == 7200 and s["waits"] == 900
    assert abs(s["active"] - (s["total"] - 7200 - 900)) < 1e-6


def test_album_row_times():
    from app.status import album_rows
    from app.albums import InputAlbum
    f = FakeLog().session_start()
    f.job_start("a.1").photo("11").end_chain()
    f.at(3 * 3600).session_start().job_start("a.1").skipped("11").end_chain()   # 2nd pass
    st = parse(f.text())
    r = album_rows(st, [InputAlbum(1, 1, "a.1", "/media/set/?set=a.1", True)], None, None)[0]
    j1, j2 = st.jobs
    # the log ends right after "Extraction is over": the pass is over at that line
    assert r.first_start == j1.start and r.last_end == j2.ended_at and not r.running
    assert r.time_pause == 7200
    assert abs(r.time_total - sum(j.durations()["total"] for j in st.jobs)) < 1e-6


def test_possible_jump_gallery_dl_1_32_22():
    """1.32.22 logs a *possible* jump and, by default, keeps going."""
    from fakelog import FakeLog
    from app.logparse import LogState
    f = FakeLog()
    f.session_start()
    f.job_start("a.7", sleep_extractor=0)
    f.photo("70001")
    f.log("facebook", "info", "Detected possible jump to the beginning of the set. (70001 -> 99999)")
    f.photo("99999")
    f.end_chain()
    f.job_start("a.8", sleep_extractor=0)                   # "loop": false: stops silently at the jump
    f.photo("80001")
    f.log("facebook", "info", "Detected possible jump to the beginning of the set. (80001 -> 99998)")
    f.job_start("a.9", sleep_extractor=0)
    st = LogState()
    for line in f.text().splitlines():
        st.feed_line(line)
    jobs = {j.set_id: j for j in st.jobs}
    assert jobs["a.7"].end_reason == "complete"             # kept going, reached the end
    assert jobs["a.8"].end_reason == "jump"
    assert [e.kind for e in st.events if e.kind.startswith("jump")] == ["jump_possible", "jump_possible"]
    assert all(e.severity == "info" for e in st.events if e.kind == "jump_possible")


def test_sessions_page_shows_gallery_dl_version(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("httpx")
    from fakelog import FakeLog
    f = FakeLog()
    f.session_start()
    f.job_start("a.1", sleep_extractor=0)
    f.photo("10001")
    log = tmp_path / "fb-dl.log"
    log.write_text(f.text())
    for k, v in {"DATA_DIR": str(tmp_path), "INTEGRITY": "0", "LOG_FILE": str(log),
                 "ALBUMS_FILE": str(tmp_path / "x.txt"), "DOWNLOADS_ROOT": str(tmp_path / "dl")}.items():
        monkeypatch.setenv(k, v)
    import importlib
    import app.main as m
    m = importlib.reload(m)
    from fastapi.testclient import TestClient
    with TestClient(m.app) as c:
        html = c.get("/sessions").text
        assert "gallery-dl 1.32.21" in html                     # in the status line, on every page
        assert "<td class=\"nowrap\">1.32.21</td>" in html     # and per start


def test_photo_without_url_is_not_counted_as_already_had():
    from fakelog import FakeLog
    from app.logparse import LogState
    f = FakeLog().session_start()
    f.job_start("a.6", sleep_extractor=0)
    f.page("6001")
    f.no_url_retry("6001", 900)
    f.page("6001")                                  # served after the retry, already in the archive
    f.page("6002")
    f.no_url_retry("6002", 900)                     # then the container stops
    f.session_start()
    st = LogState()
    for line in f.text().splitlines():
        st.feed_line(line)
    ph = st.jobs[0].photos
    assert ph["6001"].status == "skipped" and ph["6002"].status == "pending"
