"""Who made an instrument, its model and serial number, and its photo (v5.0.0).

Ryan, 2026-12-10: "add in the equipment name manufacturer, model, serial
number" and "make it support image uploads ... so its saved server side".

**Where it lives, and why not somewhere that already exists.**
`lem_machine_config.config` is the BENCH's configuration: the station module
writes the whole JSON back on every setup save and keeps only the keys it knows,
so anything this server put there would be dropped by the next save at a bench.
`BoxConfig` is the legacy JSON blob. The identity of a machine is a fact this
server owns, so it gets a table of its own, `lem_equipment_profile`. No bench
reads it or writes it.

**A NEW table, declared centrally.** `snapshot_service.SCHEMA_DDL` imports
`PROFILE_DDL`, never retyping it, so it is declared once at boot like
`lem_equipment_documents`. Nothing goes in `SCHEMA_MIGRATIONS`: that tuple is
for a column added to a table already in the field. A column added here AFTER
v5.0.0 ships needs one.

**Not a snapshot arm.** Every arm shares one statement with the whole floor's
read. This table is read once, held in memory and dropped on every write this
server makes (only this server writes it), so the instruments payload, polled
every few seconds by every screen, costs nothing for it.

**Photos: bytes on disk, metadata in the row.** The `equipment_documents`
order: a save writes the bytes (temp file, then `os.replace`) and then the row;
a removal takes the row and then the bytes. Each file is named from the uid's
`storage_slug` plus the content's own hash and sniffed type, never a name the
client sent, so a refused row write can take back the file it just wrote and
leave the previous photo and its row untouched.

The folder is `photos/` beside the store file (`C:\\ASAPApps\\lem\\store\\
photos\\` in production): a deploy swaps the release folder wholesale and the
store folder is the one place it never touches.

**A store without the table reads as "no profiles".** That is the candidate
boot (`--no-publish`, the store opened read-only) on a store made by v4.4.0,
before any v5 server has declared the table, and it is the one error a read may
turn into empty (`labcore_result.rows`). Any other read failure raises.
"""
from __future__ import annotations

import hashlib
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import quote

from equipment_documents import clean_uid, storage_slug
from labcore_gateway import check_write
from labcore_result import rows as labcore_rows

PROFILE_DDL = (
    "CREATE TABLE IF NOT EXISTS lem_equipment_profile ("
    "machine_uid TEXT PRIMARY KEY, "
    "manufacturer TEXT NOT NULL DEFAULT '', "
    "model TEXT NOT NULL DEFAULT '', "
    "serial_number TEXT NOT NULL DEFAULT '', "
    "photo_ext TEXT NOT NULL DEFAULT '', "
    "photo_version TEXT NOT NULL DEFAULT '', "
    "photo_credit TEXT NOT NULL DEFAULT '', "
    "updated_at TEXT, updated_by TEXT)"
)

#: The three things a person types about an instrument, in the order the
#: record shows them.
DETAIL_FIELDS = ("manufacturer", "model", "serial_number")
FIELD_LABELS = {"manufacturer": "Manufacturer", "model": "Model",
                "serial_number": "Serial number", "credit": "Photo credit"}
MAX_FIELD_CHARS = 80
MAX_CREDIT_CHARS = 200

#: 8 MB. A phone photo of a bench is 2-4 MB; the cut-outs LEM ships are under
#: 300 KB. Anything past this is the wrong file.
MAX_PHOTO_BYTES = 8 * 1024 * 1024

#: What a photo may be, decided from its bytes. No SVG: it is a document that
#: can carry script, served from this origin.
PHOTO_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}

PHOTOS_DIR_ENV = "LEM_PHOTOS_DIR"
_READ_ONLY = ("The LEM store is open read-only (a release being checked), so "
              "nothing was saved.")


class ProfileRejected(ValueError):
    """A value this store will not keep. Says which field, in a sentence."""

    def __init__(self, message: str, field: str = "") -> None:
        super().__init__(message)
        self.field = field


def empty_profile() -> Dict[str, str]:
    return {"manufacturer": "", "model": "", "serial_number": "", "credit": ""}


def sniff_photo(data: bytes) -> Optional[str]:
    """The extension these bytes are, or None if they are not a photo LEM keeps."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def default_photos_root(gateway=None) -> Path:
    """`LEM_PHOTOS_DIR`, else `photos/` beside the store file, else the data dir.

    Beside the store is the default because it is the folder a deploy never
    touches and the backups already look at.
    """
    explicit = os.environ.get(PHOTOS_DIR_ENV, "").strip()
    if explicit:
        return Path(explicit)
    store_path = getattr(gateway, "path", None)
    if store_path:
        return Path(os.path.dirname(os.path.abspath(str(store_path)))) / "photos"
    data = os.environ.get("LEM_DATA_DIR", "").strip()
    if data:
        return Path(data) / "photos"
    return Path(__file__).resolve().parent / "data" / "photos"


def _clean_text(value, field: str, limit: int) -> str:
    text = str(value or "").strip()
    label = FIELD_LABELS.get(field, field)
    if len(text) > limit:
        raise ProfileRejected(
            f"{label} is {len(text)} characters; the limit is {limit}. "
            f"Nothing was saved.", field)
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ProfileRejected(
            f"{label} has a character that cannot be shown. Nothing was saved.",
            field)
    return text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProfileStore:
    """Read and write `lem_equipment_profile` and the photo files.

    The gateway carries the rows and `photos_root` the bytes; both injected so
    the tests run on a throwaway store and a `tmp_path`.
    """

    def __init__(self, gateway, photos_root=None) -> None:
        self.gateway = gateway
        # Not created here: the app factory stays free of side effects. The
        # first photo save makes it.
        self.root = (Path(photos_root) if photos_root is not None
                     else default_photos_root(gateway))
        self._lock = threading.Lock()
        self._cache: Optional[Dict[str, dict]] = None

    # ── reads ───────────────────────────────────────────────────────────
    def all(self) -> Dict[str, dict]:
        """Every stored profile row by uid. Missing table → {}; other failures raise."""
        with self._lock:
            if self._cache is not None:
                return self._cache
        res = self.gateway.read_sql(
            "SELECT machine_uid, manufacturer, model, serial_number, photo_ext, "
            "photo_version, photo_credit, updated_at, updated_by "
            "FROM lem_equipment_profile", [])
        found = {}
        for row in labcore_rows(res):
            uid = clean_uid(row.get("machine_uid"))
            if uid:
                found[uid] = {k: ("" if v is None else v) for k, v in row.items()}
        with self._lock:
            self._cache = found
        return found

    def _row(self, machine_uid: str) -> dict:
        return self.all().get(clean_uid(machine_uid)) or {}

    @staticmethod
    def profile_of(row: dict) -> Dict[str, str]:
        out = empty_profile()
        for field in DETAIL_FIELDS:
            out[field] = str(row.get(field) or "")
        out["credit"] = str(row.get("photo_credit") or "")
        return out

    @staticmethod
    def photo_url(machine_uid: str, row: dict) -> Optional[str]:
        if not row.get("photo_ext") or not row.get("photo_version"):
            return None
        return "/instruments/{}/photo?v={}".format(
            quote(clean_uid(machine_uid), safe=""), row["photo_version"])

    def public(self, machine_uid: str) -> dict:
        """What a page is told: the text, and the photo's URL or None."""
        row = self._row(machine_uid)
        return {"profile": self.profile_of(row),
                "photo": self.photo_url(machine_uid, row)}

    def _path(self, machine_uid: str, version: str, ext: str) -> Path:
        return self.root / "{}.{}.{}".format(storage_slug(machine_uid), version, ext)

    def photo_file(self, machine_uid: str) -> Optional[Tuple[Path, str]]:
        """The stored photo's path and content type, or None."""
        row = self._row(machine_uid)
        ext, version = row.get("photo_ext"), row.get("photo_version")
        if ext not in PHOTO_TYPES or not version:
            return None
        path = self._path(machine_uid, version, ext)
        try:
            if not path.is_file():
                return None
        except OSError:
            return None
        return path, PHOTO_TYPES[ext]

    # ── writes ──────────────────────────────────────────────────────────
    def _refuse_if_read_only(self) -> None:
        if getattr(self.gateway, "read_only", False):
            raise ProfileRejected(_READ_ONLY)

    def _forget(self) -> None:
        with self._lock:
            self._cache = None

    def save_details(self, machine_uid: str, *, manufacturer=None, model=None,
                     serial_number=None, who: str = "") -> Dict[str, str]:
        uid = clean_uid(machine_uid)
        if not uid:
            raise ProfileRejected("No instrument was named. Nothing was saved.")
        values = {
            "manufacturer": _clean_text(manufacturer, "manufacturer", MAX_FIELD_CHARS),
            "model": _clean_text(model, "model", MAX_FIELD_CHARS),
            "serial_number": _clean_text(serial_number, "serial_number", MAX_FIELD_CHARS),
        }
        self._refuse_if_read_only()
        try:
            check_write(self.gateway.sql(
                "INSERT INTO lem_equipment_profile (machine_uid, manufacturer, "
                "model, serial_number, updated_at, updated_by) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(machine_uid) DO UPDATE SET "
                "manufacturer = excluded.manufacturer, model = excluded.model, "
                "serial_number = excluded.serial_number, "
                "updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                [uid, values["manufacturer"], values["model"],
                 values["serial_number"], _now(), str(who or "")]),
                what="the equipment details")
        finally:
            self._forget()
        return self.public(uid)["profile"]

    def save_photo(self, machine_uid: str, data: bytes, *, who: str = "",
                   credit: str = "") -> dict:
        uid = clean_uid(machine_uid)
        if not uid:
            raise ProfileRejected("No instrument was named. Nothing was stored.")
        self._refuse_if_read_only()
        data = bytes(data or b"")
        if not data:
            raise ProfileRejected("That file is empty. Nothing was stored.", "photo")
        if len(data) > MAX_PHOTO_BYTES:
            raise ProfileRejected(
                "That photo is larger than the 8 MB limit. Nothing was stored.",
                "photo")
        ext = sniff_photo(data)
        if ext is None:
            raise ProfileRejected(
                "That file is not a PNG, JPEG or WebP photo. Nothing was stored.",
                "photo")
        credit = _clean_text(credit, "credit", MAX_CREDIT_CHARS)
        version = hashlib.sha256(data).hexdigest()[:12]
        final = self._path(uid, version, ext)

        # Bytes first. A temp name that cannot be mistaken for a photo, then
        # one atomic rename, so a reader never sees half a file.
        self.root.mkdir(parents=True, exist_ok=True)
        temp = self.root / ".{}.{}.tmp".format(storage_slug(uid), uuid.uuid4().hex)
        previous = self._row(uid)
        try:
            temp.write_bytes(data)
            os.replace(temp, final)
        finally:
            if temp.exists():
                temp.unlink()

        # Then the row. If it is refused, take back what was just written —
        # unless it is the file the existing row already names (same bytes).
        try:
            check_write(self.gateway.sql(
                "INSERT INTO lem_equipment_profile (machine_uid, photo_ext, "
                "photo_version, photo_credit, updated_at, updated_by) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(machine_uid) DO UPDATE SET "
                "photo_ext = excluded.photo_ext, "
                "photo_version = excluded.photo_version, "
                "photo_credit = excluded.photo_credit, "
                "updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                [uid, ext, version, credit, _now(), str(who or "")]),
                what="the photo")
        except Exception:
            if not (previous.get("photo_version") == version
                    and previous.get("photo_ext") == ext):
                self._unlink(final)
            raise
        finally:
            self._forget()
        self._sweep(uid, keep=final)
        return self.public(uid)

    def delete_photo(self, machine_uid: str, *, who: str = "") -> bool:
        """Remove the photo. False if there was none. Row first, then bytes."""
        uid = clean_uid(machine_uid)
        self._refuse_if_read_only()
        row = self._row(uid)
        if not row.get("photo_ext"):
            return False
        try:
            check_write(self.gateway.sql(
                "UPDATE lem_equipment_profile SET photo_ext = '', "
                "photo_version = '', photo_credit = '', updated_at = ?, "
                "updated_by = ? WHERE machine_uid = ?",
                [_now(), str(who or ""), uid]),
                what="the photo")
        finally:
            self._forget()
        self._sweep(uid, keep=None)
        return True

    # ── files ───────────────────────────────────────────────────────────
    @staticmethod
    def _unlink(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    def _sweep(self, machine_uid: str, keep: Optional[Path]) -> None:
        """Remove this instrument's other photo files. Never raises: the row is
        already right, and an orphan file costs disk, not correctness."""
        prefix = storage_slug(machine_uid) + "."
        try:
            entries = list(self.root.iterdir())
        except OSError:
            return
        for path in entries:
            if path.name.startswith(prefix) and path != keep:
                self._unlink(path)
