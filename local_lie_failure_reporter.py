"""Best-effort, compact diagnostics for failures of the local CT lie service.

Reports are deliberately independent from licensing.  They contain no device,
licence, card, or authorization information and are sent later with jitter so a
partner outage cannot create a simultaneous client burst.
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

REPORT_PATH = "/api/v1/local-lie-service-failure-report"
MAX_DETAIL_BYTES = 2048
RETRY_SECONDS = (60.0, 5 * 60.0, 15 * 60.0, 60 * 60.0)
_lock = threading.Lock()
_sender_started: set[Path] = set()


def _queue_path(app_root: Path) -> Path:
    return app_root / "work" / "local_lie_failure_reports.json"


def _utf8_limit(text: str, limit: int = MAX_DETAIL_BYTES) -> str:
    raw = str(text or "").encode("utf-8", "replace")[:limit]
    return raw.decode("utf-8", "ignore")


def _redact(text: str) -> str:
    """Avoid turning vendor diagnostics into a CT-card or product-key export."""

    value = str(text or "")
    value = re.sub(r"(?i)(ct_[a-z0-9_-]{4,})", "[CT_CARD]", value)
    value = re.sub(r"(?i)((?:key|secret|token|card)\s*[=:]\s*)[^\s,;]+", r"\1[REDACTED]", value)
    return value


def _latest_log_detail(service_root: Path | None, reason: str) -> str:
    base = f"reason: {reason}".strip()
    if service_root is None:
        return _utf8_limit(_redact(base))
    logs = service_root / "data" / "logs"
    try:
        candidates = [p for p in logs.glob("*.log") if p.is_file()]
        # The newest vendor record is the evidence for this particular outage.
        path = max(candidates, key=lambda p: p.stat().st_mtime)
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - MAX_DETAIL_BYTES), 0)
            tail = handle.read().decode("utf-8", "replace")
        # Start at a full line when the tail began mid-line.
        if size > MAX_DETAIL_BYTES and "\n" in tail:
            tail = tail.split("\n", 1)[1]
        return _utf8_limit(_redact(f"{base}\nlog:{path.name}\n{tail}"))
    except (OSError, ValueError):
        return _utf8_limit(_redact(base))


def _equipment_id() -> str:
    """Read only the public equipment label; this is not authorization data."""

    try:
        import config_store
        document = json.loads(config_store.config_section_file("license").read_text(encoding="utf-8"))
        local = document.get("_local", {}) if isinstance(document, dict) else {}
        value = str(local.get("equipment_id", "")).strip() if isinstance(local, dict) else ""
        return value if len(value) == 8 else ""
    except (OSError, ValueError, json.JSONDecodeError):
        return ""


def _read_queue(path: Path) -> list[dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    except (OSError, ValueError, json.JSONDecodeError):
        return []


def _write_queue(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def queue_report(app_root: Path | str, service_root: Path | None, failure_type: str, reason: str, version: str) -> None:
    """Persist a compact report and arrange one jittered background send."""

    if failure_type not in {"init_failed", "backend_aborted"}:
        return
    root = Path(app_root)
    now = time.time()
    report = {
        "id": str(uuid.uuid4()), "type": failure_type, "version": str(version or "")[:40],
        "equipment_id": _equipment_id(),
        "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "detail": _latest_log_detail(service_root, reason),
        "due_at": now + random.uniform(0.0, 30.0), "attempts": 0,
    }
    path = _queue_path(root)
    with _lock:
        rows = _read_queue(path)
        rows.append(report)
        _write_queue(path, rows)
    _ensure_sender(root)


def start_pending_sender(app_root: Path | str) -> None:
    """Resume reports queued before an earlier application exit."""

    _ensure_sender(Path(app_root))


def _ensure_sender(root: Path) -> None:
    root = root.resolve()
    with _lock:
        if root in _sender_started:
            return
        _sender_started.add(root)
    threading.Thread(target=_send_loop, args=(root,), name="local-lie-failure-report", daemon=True).start()


def _post(payload: dict[str, Any]) -> bool:
    try:
        import licensing
        from pinned_tls import post_json
        answer = post_json(
            licensing.ACTIVATION_SERVER_ENDPOINT, REPORT_PATH, payload,
            licensing.runtime_root() / licensing.ACTIVATION_SERVER_PIN_FILE,
        )
        return isinstance(answer, dict) and answer.get("ok") is True
    except Exception:
        LOG.info("local lie failure report deferred", exc_info=True)
        return False


def _send_loop(root: Path) -> None:
    path = _queue_path(root)
    while True:
        with _lock:
            rows = _read_queue(path)
        if not rows:
            with _lock:
                _sender_started.discard(root)
            return
        now = time.time()
        row = min(rows, key=lambda value: float(value.get("due_at", now)))
        wait = max(0.0, float(row.get("due_at", now)) - now)
        if wait:
            time.sleep(min(wait, 1.0))
            continue
        payload = {key: row[key] for key in ("id", "type", "version", "equipment_id", "at", "detail")}
        delivered = _post(payload)
        with _lock:
            latest = _read_queue(path)
            for index, candidate in enumerate(latest):
                if candidate.get("id") != row.get("id"):
                    continue
                if delivered:
                    latest.pop(index)
                else:
                    candidate["attempts"] = int(candidate.get("attempts", 0)) + 1
                    retry = RETRY_SECONDS[min(candidate["attempts"] - 1, len(RETRY_SECONDS) - 1)]
                    candidate["due_at"] = time.time() + retry + random.uniform(0.0, 30.0)
                break
            _write_queue(path, latest)


__all__ = ["queue_report", "start_pending_sender"]
