"""Store submitted KTP cases and their original images together in SQLite."""

import json
import sqlite3
import zlib
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from euroid_forensics.document_validation.profiles import DOCUMENT_PROFILES, KTP_PROFILE
from euroid_forensics.fraud_detection.map_cache import pack_map, unpack_map
from euroid_forensics.image_processing.loading import MAX_BYTES, MAX_PIXELS
from euroid_forensics.ocr.ktp import MISMATCH

PENDING = "Pending review"
APPROVED = "Approved"
REJECTED = "Rejected"
PHOTO_REQUESTED = "New photo requested"
RETURNED = "Returned for correction"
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
    revision: int
    ocr: dict
    admin_ocr: dict | None
    forensics: dict | None = None
    image_size: int | None = None
    profile_revision: str | None = None


@dataclass(frozen=True)
class SubmissionReceipt:
    case_id: str
    status: str
    revision: int
    ocr: dict


class CaseRepository:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > 6:
                raise ValueError("The case database was created by a newer application version.")
            conn.execute("PRAGMA foreign_keys = ON")
            if version < 4:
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
                    columns = {column[1] for column in conn.execute("PRAGMA table_info(ktp_cases)")}
                    if "revision" not in columns:
                        conn.execute(
                            "ALTER TABLE ktp_cases ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
                        )
                        conn.execute(
                            "ALTER TABLE ktp_cases ADD COLUMN ocr_json TEXT NOT NULL DEFAULT '{}'"
                        )
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_revisions ("
                        "case_id TEXT NOT NULL REFERENCES ktp_cases(id), revision INTEGER NOT NULL, "
                        "form_json TEXT NOT NULL, image_sha256 TEXT NOT NULL, image BLOB NOT NULL, "
                        "ocr_json TEXT NOT NULL, archived_at TEXT NOT NULL, "
                        "PRIMARY KEY (case_id, revision))"
                    )
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_admin_ocr ("
                        "case_id TEXT NOT NULL REFERENCES ktp_cases(id), revision INTEGER NOT NULL, "
                        "ocr_json TEXT NOT NULL, PRIMARY KEY (case_id, revision))"
                    )
                    conn.execute("PRAGMA user_version = 4")
            if version < 5:
                with conn:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_forensics ("
                        "case_id TEXT NOT NULL REFERENCES ktp_cases(id), revision INTEGER NOT NULL, "
                        "kind TEXT NOT NULL, source_sha256 TEXT NOT NULL, report_json TEXT NOT NULL, "
                        "PRIMARY KEY (case_id, revision, kind))"
                    )
                    conn.execute("PRAGMA user_version = 5")
            if version < 6:
                with conn:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS ktp_forensic_maps ("
                        "case_id TEXT NOT NULL REFERENCES ktp_cases(id), revision INTEGER NOT NULL, "
                        "source_sha256 TEXT NOT NULL, model TEXT NOT NULL, checkpoint_sha256 TEXT NOT NULL, "
                        "kind TEXT NOT NULL, height INTEGER NOT NULL, width INTEGER NOT NULL, "
                        "payload BLOB NOT NULL, digest TEXT NOT NULL, "
                        "PRIMARY KEY(case_id, revision, model, kind))"
                    )
                    conn.execute("PRAGMA user_version = 6")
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
        *,
        ocr: dict | None = None,
        expected_revision: int | None = None,
        confirmed_review: bool = False,
    ) -> str:
        fields = KTP_PROFILE.validate_fields(values, address_states)
        if not image or len(image) > MAX_BYTES:
            raise ValueError("Choose a valid card image before submitting.")
        form = json.dumps(
            {"profile_revision": KTP_PROFILE.revision, "fields": fields}, ensure_ascii=False
        )
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        review = ocr or {}
        if "source_image_sha256" in review and review["source_image_sha256"] != image_sha256:
            raise ValueError("OCR source does not match the submitted image.")
        status = (
            RETURNED
            if not confirmed_review
            and any(field["status"] == MISMATCH for field in review.get("fields", {}).values())
            else PENDING
        )
        ocr_json = json.dumps(review, ensure_ascii=False, allow_nan=False)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT form_json, image_sha256, revision, status, profile FROM ktp_cases WHERE id = ?",
                (case_id,),
            ).fetchone()
            if existing is not None:
                try:
                    saved_revision = json.loads(existing[0]).get("profile_revision")
                except (ValueError, TypeError, AttributeError, RecursionError) as exc:
                    raise ValueError("The saved form cannot be read.") from exc
                if DOCUMENT_PROFILES.require(existing[4], saved_revision) is not KTP_PROFILE:
                    raise ValueError("This case does not belong to the KTP intake workspace.")
            if existing is None:
                if expected_revision is not None:
                    raise ValueError("The original submission no longer exists.")
                conn.execute(
                    "INSERT INTO ktp_cases (id, created_at, profile, status, form_json, "
                    "image_sha256, image, ocr_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (case_id, now, KTP_PROFILE.scope, status, form, image_sha256, image, ocr_json),
                )
            elif expected_revision is None:
                if existing[:3] != (form, image_sha256, 1):
                    raise ValueError("This case ID already has a different submission.")
            elif existing[:3] != (form, image_sha256, expected_revision + 1):
                if existing[2:4] != (expected_revision, RETURNED):
                    raise ValueError("This case has changed. Reopen it before submitting again.")
                if existing[:2] == (form, image_sha256):
                    raise ValueError("Update the form or replace the photo before resubmitting.")
                conn.execute(
                    "INSERT INTO ktp_revisions SELECT id, revision, form_json, image_sha256, "
                    "image, ocr_json, ? FROM ktp_cases WHERE id = ?",
                    (now, case_id),
                )
                conn.execute(
                    "UPDATE ktp_cases SET status = ?, form_json = ?, image_sha256 = ?, image = ?, "
                    "ocr_json = ?, revision = revision + 1 WHERE id = ?",
                    (status, form, image_sha256, image, ocr_json, case_id),
                )
        return case_id

    def receipt(self, case_id: str) -> SubmissionReceipt:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT status, revision, ocr_json FROM ktp_cases WHERE id = ?", (case_id,)
            ).fetchone()
        if row is None:
            raise ValueError("This case is no longer available.")
        return SubmissionReceipt(case_id, row[0], row[1], _read_ocr(row[2]))

    def list_pending(self) -> list[tuple[str, str, str, str]]:
        return self.list_cases(PENDING)

    def list_cases(self, status: str | None = None) -> list[tuple[str, str, str, str]]:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT id, COALESCE((SELECT MAX(r.archived_at) FROM ktp_revisions r "
                "WHERE r.case_id = ktp_cases.id), created_at) AS submitted_at, profile, status "
                "FROM ktp_cases "
                "WHERE (? IS NULL OR status = ?) "
                "ORDER BY submitted_at DESC, id DESC LIMIT 100",
                (status, status),
            ).fetchall()

    def load_review(self, case_id: str) -> CaseReview:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT c.id, c.created_at, c.profile, c.status, "
                "CASE WHEN typeof(c.form_json) = 'text' "
                "AND length(CAST(c.form_json AS BLOB)) <= 65536 THEN c.form_json END, "
                "CASE WHEN typeof(c.image) = 'blob' AND length(c.image) <= ? THEN c.image END, "
                "c.image_sha256, d.reason, d.decided_at, c.revision, c.ocr_json, a.ocr_json, "
                "CASE WHEN typeof(c.image) = 'blob' THEN length(c.image) END "
                "FROM ktp_cases c LEFT JOIN ktp_decisions d ON d.case_id = c.id "
                "LEFT JOIN ktp_admin_ocr a ON a.case_id = c.id AND a.revision = c.revision "
                "WHERE c.id = ?",
                (MAX_BYTES, case_id),
            ).fetchone()
            forensic_rows = (
                conn.execute(
                    "SELECT kind, report_json FROM ktp_forensics WHERE case_id = ? "
                    "AND revision = ? AND source_sha256 = ? AND length(report_json) <= 65536",
                    (case_id, row[9], row[6]),
                ).fetchall()
                if row is not None
                else []
            )
        if row is None:
            raise ValueError("This case is no longer available.")
        try:
            form = json.loads(row[4])
            fields = form["fields"]
            revision = form.get("profile_revision")
            if not isinstance(fields, dict):
                raise ValueError
        except (TypeError, ValueError, KeyError, RecursionError) as exc:
            raise ValueError("The saved form cannot be read.") from exc
        return CaseReview(
            *row[:4],
            fields,
            *row[5:10],
            _read_ocr(row[10]),
            _read_ocr(row[11]) if row[11] is not None else None,
            {kind: _read_forensics(raw) for kind, raw in forensic_rows},
            image_size=row[12],
            profile_revision=revision if isinstance(revision, str) else None,
        )

    def save_admin_ocr(self, case: CaseReview, result: dict) -> None:
        """Record evidence for exactly the revision reviewed by the admin."""
        if "source_image_sha256" in result and result["source_image_sha256"] != case.image_sha256:
            raise ValueError("OCR source does not match the reviewed image.")
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
        with closing(self._connect()) as conn, conn:
            saved = conn.execute(
                "INSERT INTO ktp_admin_ocr (case_id, revision, ocr_json) "
                "SELECT id, revision, ? FROM ktp_cases WHERE id = ? AND revision = ? "
                "AND image_sha256 = ? "
                "ON CONFLICT(case_id, revision) DO UPDATE SET ocr_json = excluded.ocr_json",
                (payload, case.case_id, case.revision, case.image_sha256),
            )
            if saved.rowcount != 1:
                raise ValueError("This case has changed. Reopen it before running OCR again.")

    def save_forensics(
        self, case: CaseReview, kind: str, report: dict, *, results=(), shape=None
    ) -> None:
        """Save summary and optional quantized visual maps in one transaction."""
        if kind not in {"file", "models", "visual", "classical"}:
            raise ValueError("Unknown forensic report type.")
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
        if len(payload) > 65536:
            raise ValueError("Forensic report exceeds storage limit.")
        maps = []
        if kind == "models" and shape:
            for result in results:
                if result.get("status") != "Experimental result":
                    continue
                if result.get("source_sha256") != case.image_sha256:
                    raise ValueError("Model result source does not match the reviewed image.")
                for key in ("localization", "confidence_map"):
                    if result.get(key) is not None:
                        blob, digest = pack_map(result[key], shape)
                        maps.append(
                            (
                                case.case_id,
                                case.revision,
                                case.image_sha256,
                                result["model"],
                                result["checkpoint_sha256"],
                                key,
                                *shape,
                                blob,
                                digest,
                            )
                        )
        with closing(self._connect()) as conn, conn:
            saved = conn.execute(
                "INSERT INTO ktp_forensics (case_id, revision, kind, source_sha256, report_json) "
                "SELECT id, revision, ?, image_sha256, ? FROM ktp_cases "
                "WHERE id = ? AND revision = ? AND image_sha256 = ? "
                "ON CONFLICT(case_id, revision, kind) DO UPDATE SET report_json = excluded.report_json, "
                "source_sha256 = excluded.source_sha256",
                (kind, payload, case.case_id, case.revision, case.image_sha256),
            )
            if saved.rowcount != 1:
                raise ValueError("This case has changed. Reopen it before running forensics again.")
            if kind == "models":
                conn.execute(
                    "DELETE FROM ktp_forensic_maps WHERE case_id = ? AND revision = ?",
                    (case.case_id, case.revision),
                )
                conn.executemany(
                    "INSERT INTO ktp_forensic_maps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", maps
                )

    def restore_model_maps(self, case: CaseReview, results, shape):
        """Only attach cached maps matching this revision, source, checkpoint and dimensions."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT model, checkpoint_sha256, kind, payload, digest FROM ktp_forensic_maps "
                "WHERE case_id = ? AND revision = ? AND source_sha256 = ? "
                "AND height = ? AND width = ? AND length(payload) <= ?",
                (case.case_id, case.revision, case.image_sha256, *shape, MAX_PIXELS + 65536),
            ).fetchall()
        for result in results:
            if (
                result.get("status") != "Experimental result"
                or result.get("source_sha256") != case.image_sha256
            ):
                continue
            for model, checkpoint, kind, blob, digest in rows:
                if (
                    model == result.get("model")
                    and checkpoint == result.get("checkpoint_sha256")
                    and kind in {"localization", "confidence_map"}
                ):
                    try:
                        result[kind] = unpack_map(blob, digest, shape)
                    except (ValueError, zlib.error):
                        continue
        return results

    def record_decision(self, case_id: str, status: str, reason: str) -> str:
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
        return decided_at


def _read_ocr(raw):
    try:
        if not isinstance(raw, str) or len(raw) > 262144:
            raise ValueError
        data = json.loads(raw)
        rows = data.get("fields", {}) if isinstance(data, dict) else None
        if (
            isinstance(rows, dict)
            and all(isinstance(x, dict) and isinstance(x.get("status"), str) for x in rows.values())
            and (data.get("note") is None or isinstance(data["note"], str))
        ):
            return data
    except (ValueError, TypeError, RecursionError):
        pass
    return {"note": "The saved OCR result is unavailable. Review the photo manually."}


def _read_forensics(raw):
    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError, RecursionError):
        pass
    return {}
