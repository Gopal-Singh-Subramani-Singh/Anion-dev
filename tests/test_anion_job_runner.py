"""tests/test_anion_job_runner.py — Coordinate: recurring job runner."""

from __future__ import annotations

from anion_job_runner import JobRunner


def _runner(tmp_path, t0=1000.0):
    clock = {"t": t0}
    r = JobRunner(store_path=str(tmp_path / "jobs.json"), now=lambda: clock["t"])
    return r, clock


def test_schedule_and_run_due(tmp_path):
    r, clock = _runner(tmp_path)
    hits = []
    r.register("ping", lambda: hits.append(clock["t"]))
    r.schedule("j1", "ping", interval_s=60, first_delay=10)

    assert r.run_due() == 0          # not due yet (t=1000, next=1010)
    clock["t"] = 1015
    assert r.run_due() == 1          # due
    assert hits == [1015]
    # next_run was 1010; reschedules to 1010 + 60 = 1070.
    assert r.list_jobs()[0].next_run == 1070


def test_recurring_reschedules_past_missed_slots(tmp_path):
    r, clock = _runner(tmp_path)
    n = []
    r.register("tick", lambda: n.append(1))
    r.schedule("j", "tick", interval_s=10, first_delay=10)  # next_run=1010
    clock["t"] = 1100               # many slots missed
    r.run_due()
    job = r.list_jobs()[0]
    assert job.runs == 1
    assert job.next_run > 1100      # skipped missed slots, scheduled in future


def test_disabled_job_skipped(tmp_path):
    r, clock = _runner(tmp_path)
    hits = []
    r.register("f", lambda: hits.append(1))
    r.schedule("j", "f", interval_s=5, enabled=False, first_delay=1)
    clock["t"] = 2000
    assert r.run_due() == 0
    assert hits == []


def test_failing_job_isolated_and_recorded(tmp_path):
    r, clock = _runner(tmp_path)
    r.register("boom", lambda: (_ for _ in ()).throw(ValueError("nope")))
    r.schedule("j", "boom", interval_s=5, first_delay=0)
    clock["t"] = 2000
    r.run_due()
    job = r.list_jobs()[0]
    assert "ValueError" in job.last_error
    assert job.runs == 1            # ran (and rescheduled) despite failing


def test_missing_func_recorded(tmp_path):
    r, clock = _runner(tmp_path)
    r.schedule("j", "nonexistent", interval_s=5, first_delay=0)
    clock["t"] = 2000
    r.run_due()
    assert "no registered func" in r.list_jobs()[0].last_error


def test_persistence_round_trip(tmp_path):
    r, _ = _runner(tmp_path)
    r.schedule("daily", "summarize", interval_s=86400, first_delay=100)
    # New runner loads the persisted definition.
    r2 = JobRunner(store_path=str(tmp_path / "jobs.json"))
    jobs = {j.id: j for j in r2.list_jobs()}
    assert "daily" in jobs and jobs["daily"].func == "summarize"
    assert jobs["daily"].interval_s == 86400


def test_remove(tmp_path):
    r, _ = _runner(tmp_path)
    r.schedule("j", "f", interval_s=5)
    assert r.remove("j") is True
    assert r.remove("j") is False
    assert r.list_jobs() == []
