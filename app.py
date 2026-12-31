"""speaker.guard .cell/ — field-derived speaker guard membrane.

Know WHO said each line before acting on it: a line's speaker is what the
channel's own field, bubble side or header says — never a summary, never the
words themselves. Cannot tell? Verdict is `unknown` and nothing may be drafted
or done on it.

Thin membrane over the parity-gated reference binary
(~/dev/speaker-guard/target/release/speaker-guard, repo:speaker-guard).
All verdict logic lives in the Rust reference implementation; this cell only
routes typed ops to it, contains filesystem access, and fails closed:
  - bad/unknown schema rows -> verdict "unknown" (reference behaviour),
  - missing/oversized/uncontained inputs -> explicit error, never a guess,
  - zero writes outside the job lease scratch dir.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

def _find_bin() -> Path:
    env = os.environ.get("SPEAKER_GUARD_BIN")
    if env:
        return Path(env)
    home = Path.home()
    # bin/ copy first: the fleet disk-guard janitor reclaims stale cargo target/ dirs,
    # so target/release/speaker-guard can vanish under a running cell.
    for p in (home / "dev/speaker-guard/bin/speaker-guard",
              home / "dev/speaker-guard/target/release/speaker-guard"):
        if p.is_file():
            return p
    return home / "dev/speaker-guard/bin/speaker-guard"


BIN = _find_bin()
MAX_LINES_BYTES = 8 * 1024 * 1024   # 8 MB of inline lines per call
MAX_FILE_BYTES = 64 * 1024 * 1024   # 64 MB log tail per Audit call
CELL_VERSION = "0.1.0"


def _health(payload: dict, ctx) -> dict:
    return {
        "ok": BIN.is_file(),
        "cell": "speaker.guard",
        "version": CELL_VERSION,
        "backend": str(BIN),
        "backend_present": BIN.is_file(),
        "tenant": getattr(ctx, "tenant_id", None),
        "ts": time.time(),
    }


# Backwards-compatible name used by early scaffolds.
ping = _health
HealthOp = _health


def _contained_path(raw: str) -> Path:
    """Fail-closed path containment: real path must live under $HOME or /tmp."""
    if not isinstance(raw, str) or not raw or ".." in raw.split("/"):
        raise ValueError("path rejected: empty or traversal")
    p = Path(raw).expanduser().resolve()
    home = Path.home().resolve()
    if not (str(p).startswith(str(home) + os.sep) or str(p).startswith("/tmp/")):
        raise ValueError(f"path rejected: outside $HOME or /tmp ({p})")
    if not p.is_file():
        raise ValueError(f"path rejected: not a file ({p})")
    return p


def _run(args: list[str]) -> subprocess.CompletedProcess:
    if not BIN.is_file():
        raise RuntimeError(f"reference binary missing at {BIN}; refusing to guess verdicts")
    return subprocess.run([str(BIN), *args], capture_output=True, text=True, timeout=120)


def Check(payload: dict, ctx) -> dict:
    """Per-line speaker verdicts (JSONL semantics of the reference binary).

    payload: {"lines": ["<raw jsonl line>", ...]}  OR  {"lines_file": "<path>"}
    optional: {"require_known": true} -> act_gate: any unknown line => ok=false.
    Fail closed: unknown/bad-schema rows come back verdict "unknown"; the cell
    never infers a speaker from content.
    """
    t0 = time.monotonic()
    require_known = bool(payload.get("require_known", False))
    if "lines" in payload:
        lines = payload["lines"]
        if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
            return {"ok": False, "error": "lines must be a list of strings"}
        blob = ("\n".join(lines) + "\n").encode("utf-8")
        if len(blob) > MAX_LINES_BYTES:
            return {"ok": False, "error": f"inline lines exceed {MAX_LINES_BYTES} bytes"}
        fd, tmp = tempfile.mkstemp(prefix="sg-check-", suffix=".jsonl", dir="/tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
            args = ["--format", "lines", "--log", tmp]
            if require_known:
                args.append("--require-known")
            r = _run(args)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    elif "lines_file" in payload:
        try:
            _contained_path(payload["lines_file"])
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        args = ["--format", "lines", "--log", payload["lines_file"]]
        if require_known:
            args.append("--require-known")
        r = _run(args)
    else:
        return {"ok": False, "error": "provide 'lines' (list) or 'lines_file' (contained path)"}

    verdicts = []
    unknown = 0
    total = 0
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            v = json.loads(line)
        except json.JSONDecodeError:
            v = {"verdict": "unknown", "why": "unparseable verdict line"}
        total += 1
        if v.get("verdict") != "known":
            unknown += 1
        verdicts.append(v)

    ok = r.returncode == 0
    if require_known:
        ok = ok and unknown == 0
    return {
        "ok": ok,
        "total": total,
        "unknown": unknown,
        "act_gate": (not ok) if require_known else None,
        "verdicts": verdicts,
        "stderr": r.stderr.strip()[:500] if r.returncode != 0 else "",
        "ms": round((time.monotonic() - t0) * 1000),
    }


def Audit(payload: dict, ctx) -> dict:
    """Tail-audit summary with exact run_audit semantics (buckets, verdict,
    FAIL-no-rows fail-closed). payload: {"log": "<contained path>", "bytes": N?}."""
    t0 = time.monotonic()
    try:
        p = _contained_path(str(payload.get("log", "")))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    nbytes = int(payload.get("bytes", 30_000_000))
    if nbytes <= 0 or nbytes > MAX_FILE_BYTES:
        return {"ok": False, "error": f"bytes must be in (0, {MAX_FILE_BYTES}]"}
    r = _run(["--json", "--bytes", str(nbytes), "--log", str(p)])
    try:
        summary = json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "reference binary returned no JSON", "stderr": r.stderr[:500]}
    return {
        "ok": r.returncode == 0,
        "summary": summary,
        "exit": r.returncode,
        "ms": round((time.monotonic() - t0) * 1000),
    }