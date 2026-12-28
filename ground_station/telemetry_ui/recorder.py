"""Black-box telemetry session recorder writing JSONL logs for post-run analysis."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, TextIO


RECORDINGS_DIR = Path(__file__).resolve().parent / "recordings"


class BlackBoxRecorder:
    """Thread-safe (caller-locked) JSONL recorder for UGV telemetry and events."""

    def __init__(self, output_dir: Path = RECORDINGS_DIR) -> None:
        self._output_dir = output_dir
        self._fh: TextIO | None = None
        self.active: bool = False
        self.filepath: str = ""
        self.started_ts: float = 0.0
        self.records: int = 0

    def start(self, source: str = "idle") -> dict[str, Any]:
        if self.active:
            return self.status()
        self._output_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        path = self._output_dir / f"ugv_{stamp}.jsonl"
        self._fh = path.open("w", encoding="utf-8")
        self.active = True
        self.filepath = str(path.name)
        self.started_ts = time.time()
        self.records = 0
        self._write_line({"kind": "session_start", "ts": self.started_ts, "source": source})
        return self.status()

    def write_tick(self, snapshot: dict[str, Any], logs: list[dict[str, str]]) -> None:
        if not self.active or self._fh is None:
            return
        now = time.time()
        for entry in logs:
            self._write_line({"kind": "log", "ts": now, "entry": entry})
        self._write_line(
            {
                "kind": "telemetry",
                "ts": now,
                "gps": snapshot.get("gps"),
                "accel": snapshot.get("accel"),
                "radio": snapshot.get("radio"),
                "power": snapshot.get("power"),
                "drive": snapshot.get("drive"),
                "alerts": snapshot.get("alerts"),
            }
        )
        if self.records % 5 == 0:
            self._fh.flush()

    def stop(self) -> dict[str, Any]:
        if not self.active:
            return self.status()
        if self._fh is not None:
            self._write_line({"kind": "session_end", "ts": time.time(), "records": self.records})
            self._fh.flush()
            self._fh.close()
            self._fh = None
        self.active = False
        return self.status()

    def _write_line(self, obj: dict[str, Any]) -> None:
        if self._fh is None:
            return
        self._fh.write(json.dumps(obj, separators=(",", ":")) + "\n")
        self.records += 1

    def status(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "file": self.filepath,
            "records": self.records,
            "started_ts": self.started_ts,
        }
