"""debug_reports.py -- the app's debug logs, kept on the server for Kevin and
for whoever debugs a crash.

One JSON file per report in a folder next to the store (/data/debug-reports
in production), so a person can read them with `kubectl exec ... cat`. The
app cleans its log before sending (no mail words, addresses or subjects),
and every line is cleaned again here in case one slipped through.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import threading

# The newest reports kept, for all owners together. A report is at most
# about 1 MB, so the folder stays well under 100 MB.
KEEP_REPORTS = 50
MAX_LINE_CHARS = 500

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_BEARER = re.compile(r"bearer\s+\S+", re.IGNORECASE)
_REPORT_ID = re.compile(r"^dr_[a-z0-9]{16}$")


def clean_line(line: str) -> str:
    """line with any address or bearer token blanked, cut to MAX_LINE_CHARS."""
    cleaned = _BEARER.sub("Bearer [token]", line)
    cleaned = _EMAIL.sub("[email]", cleaned)
    if len(cleaned) > MAX_LINE_CHARS:
        cleaned = cleaned[:MAX_LINE_CHARS] + "…"
    return cleaned


def new_report_id() -> str:
    return "dr_" + secrets.token_hex(8)


def now_text() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class DebugReports:
    """Saves, lists and trims the reports in one folder."""

    def __init__(self, folder: str, keep: int = KEEP_REPORTS):
        self.folder = folder
        self.keep = keep
        self.lock = threading.Lock()
        os.makedirs(folder, mode=0o700, exist_ok=True)

    def save(self, owner_id: str, report: dict) -> dict:
        """Stores a new report for owner_id and returns it with its id and
        time. report holds reason, app_version, platform, note and lines."""
        stored = {
            "id": new_report_id(),
            "owner_id": owner_id,
            "received_at": now_text(),
            "reason": report["reason"],
            "app_version": report["app_version"],
            "platform": report["platform"],
            "note": report.get("note"),
            "lines": [clean_line(line) for line in report["lines"]],
            "analysis": None,
            "analysis_error": None,
        }
        with self.lock:
            self._write(stored)
            self._trim()
        return stored

    def add_analysis(self, report: dict, analysis: str | None, error: str | None) -> dict:
        """Saves Kevin's answer (or why there is none) into the report."""
        report = dict(report, analysis=analysis, analysis_error=error)
        with self.lock:
            self._write(report)
        return report

    def newest(self, owner_id: str, limit: int = 20) -> list[dict]:
        """owner_id's reports, newest first."""
        found = []
        with self.lock:
            for name in self._names_newest_first():
                report = self._read(name)
                if report is not None and report.get("owner_id") == owner_id:
                    found.append(report)
                if len(found) >= limit:
                    break
        return found

    def _path(self, report_id: str) -> str:
        if not _REPORT_ID.match(report_id):
            raise ValueError("not a report id")
        return os.path.join(self.folder, report_id + ".json")

    def _write(self, report: dict) -> None:
        """Writes the whole file under a temporary name first, so a reader
        never sees half a report."""
        path = self._path(report["id"])
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
        # Keep the first save's time as the file's age, so trimming goes
        # by when the report came in, not when Kevin answered.
        if os.path.exists(path):
            first_saved = os.stat(path).st_mtime
            os.utime(temporary, (first_saved, first_saved))
        os.replace(temporary, path)

    def _read(self, name: str) -> dict | None:
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _names_newest_first(self) -> list[str]:
        names = []
        for name in os.listdir(self.folder):
            if name.endswith(".json"):
                names.append(name)
        names.sort(key=lambda name: os.stat(os.path.join(self.folder, name)).st_mtime, reverse=True)
        return names

    def _trim(self) -> None:
        """Deletes the oldest reports past self.keep."""
        for name in self._names_newest_first()[self.keep:]:
            os.remove(os.path.join(self.folder, name))
