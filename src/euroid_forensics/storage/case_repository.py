"""Store submitted KTP cases and their original images together in SQLite."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from euroid_forensics.domain.ktp_intake import PROFILE, PROFILE_REVISION, validate_fields
from euroid_forensics.image_processing.loading import MAX_BYTES

PENDING = "Pending review"


class CaseRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > 1:
                raise ValueError("The case database was created by a newer application version.")
            with conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS ktp_cases ("
                    "id TEXT PRIMARY KEY, created_at TEXT NOT NULL, "
                    "profile TEXT NOT NULL, status TEXT NOT NULL, "
                    "form_json TEXT NOT NULL, image_sha256 TEXT NOT NULL, image BLOB NOT NULL)"
                )
                conn.execute("PRAGMA user_version = 1")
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
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT id, created_at, profile, status FROM ktp_cases "
                "WHERE status = ? ORDER BY created_at DESC, id DESC LIMIT 100",
                (PENDING,),
            ).fetchall()
