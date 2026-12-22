"""Structured JSON audit logging for API Gateway, CLI, and MCP surfaces."""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timezone
from typing import Any, TextIO


class AuditLogger:
    """Thread-safe structured JSON-lines audit logger."""

    def __init__(
        self,
        surface: str,
        stream: TextIO | None = None,
        sink: list[dict[str, Any]] | None = None,
    ) -> None:
        self.surface = surface
        self._stream = stream if stream is not None else sys.stderr
        self._sink = sink
        self._lock = threading.Lock()

    def record(
        self,
        *,
        operation: str,
        actor: str,
        role: str,
        outcome: str,
        tenant: str | None = None,
        method: str | None = None,
        path: str | None = None,
        status_code: int | None = None,
        dry_run: bool = False,
        event_id: str | None = None,
        kafka_topic: str | None = None,
        error_code: str | None = None,
        mutating: bool = False,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "surface": self.surface,
            "operation": operation,
            "mutating": mutating,
            "actor": actor,
            "role": role,
            "tenant": tenant,
            "outcome": outcome,
            "dry_run": dry_run,
        }
        if method is not None:
            entry["method"] = method
        if path is not None:
            entry["path"] = path
        if status_code is not None:
            entry["status_code"] = status_code
        if event_id is not None:
            entry["event_id"] = event_id
        if kafka_topic is not None:
            entry["kafka_topic"] = kafka_topic
        if error_code is not None:
            entry["error_code"] = error_code

        line = json.dumps(entry, sort_keys=True)
        with self._lock:
            if self._sink is not None:
                self._sink.append(entry)
            if self._stream is not None:
                self._stream.write(line + "\n")
                self._stream.flush()
        return entry
