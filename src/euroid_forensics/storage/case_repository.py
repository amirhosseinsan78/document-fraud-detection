"""Store submitted KTP cases and their original images together in SQLite."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from euroid_forensics.domain.ktp_intake import PROFILE, PROFILE_REVISION, validate_fields
from euroid_forensics.image_processing.loading import MAX_BYTES

PENDING = "Pending review"
APPROVED = "Approved"
REJECTED = "Rejected"
PHOTO_REQUESTED = "New photo requested"
MAX_DECISION_REASON = 500


@dataclass(frozen=True)
class CaseReview:
    case_id: str
    created_at: str
    profile: str
    status: str
    fields: dict
    image: bytes | None
    image_sha256: str
    reason: str | None
    decided_at: str | None


class CaseRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > 2:
                raise ValueError("The case database was created by a newer application version.")
            conn.execute("PRAGMA foreign_keys = ON")
            if version < 2:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_cases ("
                        "id TEXT PRIMARY KEY, created_at TEXT NOT NULL, "
                        "profile TEXT NOT NULL, status TEXT NOT NULL, "
                        "form_json TEXT NOT NULL, image_sha256 TEXT NOT NULL, image BLOB NOT NULL)"
                    )
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_decisions ("
                        "case_id TEXT PRIMARY KEY REFERENCES ktp_cases(id), "
                        "status TEXT NOT NULL, reason TEXT NOT NULL, decided_at TEXT NOT NULL)"
                    )
                    conn.execute("PRAGMA user_version = 2")
            return conn
        except Exception:
            conn.close()
            raise

    def submit(
        self,
        case_id: str,
        values: dict[str, str],
        address_states: dict[str, str],
        image: bytes,
        image_sha256: str,
    ) -> str:
        fields = validate_fields(values, address_states)
        if not image or len(image) > MAX_BYTES:
            raise ValueError("Choose a valid card image before submitting.")
        form = json.dumps(
            {"profile_revision": PROFILE_REVISION, "fields": fields}, ensure_ascii=False
        )
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._connect()) as conn, conn:
            result = conn.execute(
                "INSERT INTO ktp_cases VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (case_id, now, PROFILE, PENDING, form, image_sha256, image),
            )
            if result.rowcount == 0:
                existing = conn.execute(
                    "SELECT form_json, image_sha256 FROM ktp_cases WHERE id = ?", (case_id,)
                ).fetchone()
                if existing != (form, image_sha256):
                    raise ValueError("This case ID already has a different submission.")
        return case_id

    def list_pending(self) -> list[tuple[str, str, str, str]]:
        return self.list_cases(PENDING)

    def list_cases(self, status: str | None = None) -> list[tuple[str, str, str, str]]:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT id, created_at, profile, status FROM ktp_cases "
                "WHERE (? IS NULL OR status = ?) "
                "ORDER BY created_at DESC, id DESC LIMIT 100",
                (status, status),
            ).fetchall()

    def load_review(self, case_id: str) -> CaseReview:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT c.id, c.created_at, c.profile, c.status, "
                "CASE WHEN typeof(c.form_json) = 'text' "
                "AND length(CAST(c.form_json AS BLOB)) <= 65536 THEN c.form_json END, "
                "CASE WHEN typeof(c.image) = 'blob' AND length(c.image) <= ? THEN c.image END, "
                "c.image_sha256, d.reason, d.decided_at "
                "FROM ktp_cases c LEFT JOIN ktp_decisions d ON d.case_id = c.id WHERE c.id = ?",
                (MAX_BYTES, case_id),
            ).fetchone()
        if row is None:
            raise ValueError("This case is no longer available.")
        try:
            fields = json.loads(row[4])["fields"]
            if not isinstance(fields, dict):
                raise ValueError
        except (TypeError, ValueError, KeyError, RecursionError) as exc:
            raise ValueError("The saved form cannot be read.") from exc
        return CaseReview(*row[:4], fields, *row[5:])

    def record_decision(self, case_id: str, status: str, reason: str) -> None:
        if status not in {APPROVED, REJECTED, PHOTO_REQUESTED}:
            raise ValueError("Choose a supported decision.")
        reason = reason.strip()
        if status != APPROVED and not reason:
            raise ValueError("Enter a reason for rejecting or requesting a new photo.")
        if len(reason) > MAX_DECISION_REASON:
            raise ValueError(f"Use at most {MAX_DECISION_REASON} characters for the reason.")
        decided_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._connect()) as conn, conn:
            change = conn.execute(
                "UPDATE ktp_cases SET status = ? WHERE id = ? AND status = ?",
                (status, case_id, PENDING),
            )
            if change.rowcount != 1:
                raise ValueError(
                    "This case is no longer pending review. Reopen it to see its status."
                )
            conn.execute(
                "INSERT INTO ktp_decisions (case_id, status, reason, decided_at) VALUES (?, ?, ?, ?)",
                (case_id, status, reason, decided_at),
            )
