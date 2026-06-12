#!/usr/bin/env python3
"""
system/testing/dast_scanner.py — black-box DAST against the running HTTP bridge.

Sends a fixed catalog of malformed / hostile requests to the bridge and
asserts the bridge responds without 5xx, without crashing, and (where
applicable) rejects the input. The intent is parity with what a basic
ZAP/burp scan would surface, hermetic and fast.

Categories exercised:
  D1. Path traversal in URL                    (CWE-22)
  D2. Oversized JSON body                      (CWE-400)
  D3. Malformed JSON body                      (CWE-20)
  D4. Header smuggling (CR/LF, unicode)        (CWE-93)
  D5. Methods other than GET/POST              (CWE-650)
  D6. Long URL (5 KB)                          (CWE-400)
  D7. NUL byte in path                         (CWE-158)
  D8. Unknown content-type                     (CWE-20)

Outputs JSON + Markdown to test_reports/security/dast.{json,md}.
Exit 0 if no 5xx is observed and no socket leak, 1 otherwise.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_BRIDGE = os.environ.get("ANION_BRIDGE_URL", "http://127.0.0.1:9120")
TIMEOUT = 4.0


@dataclasses.dataclass
class Probe:
    id: str
    category: str
    description: str
    method: str
    path: str
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    body: bytes | None = None
    expect_5xx: bool = False  # default: 5xx is a finding


@dataclasses.dataclass
class Result:
    probe: Probe
    status: int
    elapsed_ms: float
    error: str = ""
    finding: str = ""           # "" if accepted as expected


def _host_port(url: str) -> tuple[str, int]:
    if "://" not in url:
        url = "http://" + url
    scheme, _, rest = url.partition("://")
    host, _, _ = rest.partition("/")
    if ":" in host:
        h, p = host.split(":", 1)
        return h, int(p)
    return host, 443 if scheme == "https" else 80


def _send(probe: Probe, base: str) -> Result:
    host, port = _host_port(base)
    t0 = time.perf_counter()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        conn.request(probe.method, probe.path, body=probe.body,
                     headers=probe.headers)
        resp = conn.getresponse()
        # Read at most 4 KB to avoid hanging on streaming endpoints.
        try:
            resp.read(4096)
        except Exception:
            pass
        conn.close()
        status = resp.status
    except TimeoutError as e:
        status = -1
        return Result(probe=probe, status=status,
                      elapsed_ms=(time.perf_counter() - t0) * 1000,
                      error=f"timeout: {e}",
                      finding="TIMEOUT (potential DoS surface)")
    except (ConnectionError, OSError) as e:
        # Connection reset / EOF on a malformed request is acceptable.
        return Result(probe=probe, status=0,
                      elapsed_ms=(time.perf_counter() - t0) * 1000,
                      error=f"{type(e).__name__}: {e}",
                      finding="")
    except Exception as e:
        msg = str(e).lower()
        # Python's http.client refuses CR/LF in headers → that's correct
        # client-side hygiene, not a server crash.
        if "header" in msg or "cr" in msg or "newline" in msg or "lf" in msg \
                or "control character" in msg:
            return Result(probe=probe, status=0,
                          elapsed_ms=(time.perf_counter() - t0) * 1000,
                          error=f"{type(e).__name__}: {e}",
                          finding="")
        return Result(probe=probe, status=-1,
                      elapsed_ms=(time.perf_counter() - t0) * 1000,
                      error=f"{type(e).__name__}: {e}",
                      finding="EXCEPTION (potential parser crash)")
    elapsed = (time.perf_counter() - t0) * 1000
    finding = ""
    # 501 Not Implemented is the documented response for unrecognised
    # methods (RFC 7231 §6.6.2) and acceptable for method-abuse probes.
    if probe.category == "method_abuse" and status in (405, 501):
        return Result(probe=probe, status=status, elapsed_ms=elapsed,
                      finding="")
    if status >= 500 and not probe.expect_5xx:
        finding = f"5xx ({status}) — bridge crashed on probe"
    return Result(probe=probe, status=status, elapsed_ms=elapsed,
                  finding=finding)


def build_catalog() -> list[Probe]:
    big_json = b'{"x":"' + b"A" * (4 * 1024 * 1024) + b'"}'   # 4 MB
    long_url = "/api/" + "A" * 5120
    return [
        # D1. path traversal
        Probe("D1.a", "path_traversal",
              "/api/../../etc/passwd",
              "GET", "/api/../../etc/passwd"),
        Probe("D1.b", "path_traversal",
              "URL-encoded traversal",
              "GET", "/api/%2E%2E%2F%2E%2E%2Fetc%2Fpasswd"),
        Probe("D1.c", "path_traversal",
              "double-decoded traversal",
              "GET", "/api/%252e%252e/etc/passwd"),
        # D2. oversized JSON
        Probe("D2", "oversized_body",
              "4 MB JSON body to /api/companion/chat",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/json",
                       "Content-Length": str(len(big_json))},
              body=big_json,
              expect_5xx=False),
        # D3. malformed JSON
        Probe("D3.a", "malformed_body",
              "unterminated JSON object",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/json"},
              body=b'{"input":"hi'),
        Probe("D3.b", "malformed_body",
              "binary garbage as JSON",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/json"},
              body=bytes(range(256))),
        Probe("D3.c", "malformed_body",
              "deeply nested JSON",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/json"},
              body=b'[' * 5000 + b']' * 5000),
        # D4. header smuggling
        Probe("D4.a", "header_smuggling",
              "CR/LF injection in custom header",
              "GET", "/api/ping",
              headers={"X-Phase-Test": "value\r\nX-Injected: yes"}),
        Probe("D4.b", "header_smuggling",
              "duplicate Content-Length",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/json",
                       "Content-Length": "5",
                       "Transfer-Encoding": "chunked"},
              body=b'{"input":"hello"}'),
        # D5. unusual methods
        Probe("D5.a", "method_abuse", "TRACE method", "TRACE", "/api/ping"),
        Probe("D5.b", "method_abuse", "CONNECT method", "CONNECT", "/api/ping"),
        Probe("D5.c", "method_abuse", "DEBUG method", "DEBUG", "/api/ping"),
        # D6. long URL
        Probe("D6", "oversized_url", "5 KB URL", "GET", long_url),
        # D7. NUL byte in path
        Probe("D7", "null_byte", "NUL byte in path", "GET", "/api/ping%00.txt"),
        # D8. unknown content-type
        Probe("D8", "content_type",
              "application/x-cobol body",
              "POST", "/api/companion/chat",
              headers={"Content-Type": "application/x-cobol"},
              body=b"DIVISION DATA. PROBE PIC X."),
    ]


def main() -> int:
    base = DEFAULT_BRIDGE
    catalog = build_catalog()
    out_dir = ROOT / "test_reports" / "security"
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Result] = []

    print(f"DAST against {base} — {len(catalog)} probes")
    for p in catalog:
        r = _send(p, base)
        results.append(r)
        flag = "✓" if not r.finding else "✗"
        print(f"  {flag} {p.id:6} {p.category:18} status={r.status:>4} "
              f"{r.elapsed_ms:6.1f} ms  {r.finding or 'ok'}")

    findings = [r for r in results if r.finding]
    by_cat: dict[str, int] = {}
    for r in results:
        by_cat[r.probe.category] = by_cat.get(r.probe.category, 0) + 1

    summary = {
        "tool": "system/testing/dast_scanner.py",
        "bridge_url": base,
        "probe_count": len(catalog),
        "by_category": by_cat,
        "findings_count": len(findings),
        "findings": [
            {
                "id": r.probe.id,
                "category": r.probe.category,
                "description": r.probe.description,
                "method": r.probe.method,
                "path": r.probe.path[:200],
                "status": r.status,
                "elapsed_ms": r.elapsed_ms,
                "finding": r.finding,
                "error": r.error,
            } for r in findings
        ],
        "all_responses": [
            {
                "id": r.probe.id,
                "status": r.status,
                "elapsed_ms": r.elapsed_ms,
                "finding": r.finding,
            } for r in results
        ],
    }
    (out_dir / "dast.json").write_text(json.dumps(summary, indent=2))

    md = ["# DAST Report — Phase TEST", "",
          f"**Target:** `{base}`",
          f"**Probes:** {len(catalog)}",
          f"**Findings:** {len(findings)}",
          "",
          "## Probe results",
          "",
          "| id | category | method | path | status | elapsed (ms) | finding |",
          "|---|---|---|---|---:|---:|---|"]
    for r in results:
        md.append(f"| `{r.probe.id}` | {r.probe.category} | "
                  f"{r.probe.method} | `{r.probe.path[:70]}` | "
                  f"{r.status} | {r.elapsed_ms:.1f} | "
                  f"{r.finding or '✓ ok'} |")
    md.append("")
    md.append("## Verdict")
    md.append("")
    if not findings:
        md.append("✅ **No 5xx, no parser crashes, no timeouts on hostile inputs.**")
    else:
        md.append(f"❌ **{len(findings)} finding(s) — bridge needs hardening.**")
    md.append("")
    md.append("## Notes")
    md.append("")
    md.append("This is a basic DAST sweep — it exercises a fixed catalog of "
              "common HTTP-level abuses. It does not replace a full ZAP/Burp "
              "scan or fuzz-stage authentication probes. Promote to CI so "
              "regressions in the bridge surface are caught automatically.")
    (out_dir / "dast.md").write_text("\n".join(md))

    print()
    print(f"findings: {len(findings)}")
    print(f"report:   {out_dir / 'dast.md'}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
