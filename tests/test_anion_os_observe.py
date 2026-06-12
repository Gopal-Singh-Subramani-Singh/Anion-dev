"""tests/test_anion_os_observe.py — OS-level observability for Linux."""

from __future__ import annotations

from anion_metrics import MetricsRegistry
from anion_os_observe import (
    OSObserver,
    mem_used_percent,
    parse_apt_pending,
    parse_failed_units,
    parse_meminfo,
)
from anion_perf import PerfTracer

SYSTEMCTL_FAILED = """\
nginx.service                loaded failed failed nginx
docker.socket                loaded failed failed docker
"""

MEMINFO = """\
MemTotal:       16384000 kB
MemFree:         2048000 kB
MemAvailable:    8192000 kB
Buffers:          512000 kB
"""

APT_SIM = """\
Reading package lists...
Inst libfoo [1.0] (1.1 Debian:stable [amd64])
Inst bar [2.0] (2.1 Debian:stable [amd64])
Conf libfoo (1.1 Debian:stable [amd64])
"""


def test_parse_failed_units():
    units = parse_failed_units(SYSTEMCTL_FAILED)
    assert units == ["nginx.service", "docker.socket"]


def test_parse_failed_units_empty():
    assert parse_failed_units("") == []


def test_parse_meminfo_and_percent():
    mi = parse_meminfo(MEMINFO)
    assert mi["MemTotal"] == 16384000
    assert mem_used_percent(mi) == 50.0


def test_mem_percent_missing_fields():
    assert mem_used_percent({"MemTotal": 100}) is None


def test_parse_apt_pending():
    assert parse_apt_pending(APT_SIM) == 2


def test_observer_with_fake_runner_publishes_metrics():
    reg = MetricsRegistry(tracer=PerfTracer())
    calls = {}

    def runner(args):
        calls["last"] = args
        if args[0] == "systemctl":
            return SYSTEMCTL_FAILED
        if args[0] == "apt-get":
            return APT_SIM
        return ""

    obs = OSObserver(runner=runner, registry=reg)
    snap = obs.sample()

    assert snap["systemd_failed_count"] == 2
    assert "nginx.service" in snap["systemd_failed_units"]
    # load/processes/mem read real /proc on this Linux host — just sane types.
    assert snap["processes"] is None or snap["processes"] > 0

    text = reg.render_prometheus()
    assert "anion_os_systemd_failed_units 2" in text


def test_snapshot_is_failsafe_with_dead_runner():
    obs = OSObserver(runner=lambda args: "", registry=MetricsRegistry(tracer=PerfTracer()))
    snap = obs.snapshot()
    assert snap["systemd_failed_count"] == 0
    assert "load1" in snap and "processes" in snap


def test_periodic_sampler_runs_and_publishes():
    import time as _t

    from anion_os_observe import PeriodicSampler
    reg = MetricsRegistry(tracer=PerfTracer())
    obs = OSObserver(runner=lambda args: SYSTEMCTL_FAILED if args[0] == "systemctl" else "",
                     registry=reg)
    sampler = PeriodicSampler(observer=obs, interval=0.05)
    assert sampler.start() is True
    assert sampler.start() is False  # idempotent
    _t.sleep(0.18)
    sampler.stop()
    assert sampler.samples >= 1
    assert "anion_os_systemd_failed_units 2" in reg.render_prometheus()
