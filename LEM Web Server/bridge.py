#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bridge.py — the mixed fleet: server v4 while any v3.9 bench is still on the
floor (transfer spec §10.4, piece T-P9).

A v3.9 bench knows nothing of the LEM store. It writes its readings, status
and heartbeat into LabCore's `lem_*` tables and reads its configuration,
corrections, QC library, targets and maintenance from them. While any such
bench exists, server v4 has to carry both directions across:

**In — the legacy pull** (`pull`, every 60 s): `lem_machine_log WHERE rowid >=
cursor ORDER BY rowid LIMIT 20000`, ONE read, applied by
`legacy_import.LegacyWriter` — content keys, so nothing lands twice. The same
read carries a PROOF of everything below the cursor: LabCore's row count and a
positional checksum of (rowid, machine, kind, ts) at rowid <= cursor, summed
off its covering index, compared with the same sums over the rows the store
holds for that numbering, plus the cursor row's full content. Any row that
left the prefix, joined it or now sits at another rowid (a delete; a VACUUM
after deletes, which can slide a never-pulled N3 copy onto the cursor)
changes it, and is answered with a re-walk that adds only what is missing.
Rows carrying `detail.jk` link to
the bench record they project (a v4 bench in legacy projection mode), so its
later v2 sync does not double them (M6). A v3.9 replay burst — a poll of ≥ 20
rows that each have an earlier identical twin — arrives with a VISIBLE
`replay_candidate` annotation: said, never hidden (§10.5 needs a person).

**In — the state arms** (`state_pull`, every 12 s): status, heartbeat,
substatus and effective specs, ONE read, and ONLY for uids not reporting v2
— a bench that is syncing v2 reports its own state and costs this nothing;
one that synced v2 and has been quiet for `V2_QUIET_S` is read again, newest
row wins (LabStation's own LEM module checks in through LabCore only). When
every registered bench is reporting v2 the read is not made at all.

**In — configurations** (`adopt_configs`): every configuration's date rides
in the same read; one LabCore holds that the store lacks, or holds newer,
is fetched and adopted (and marked projected, so it does not bounce). With
no state read to ride in, the dates are asked once a minute on their own.

**No per-arm fallback, anywhere.** A refused or killed read is retried at the
next cycle and nothing else happens. The v3.9 snapshot answered one watchdog
with 18 single-arm reads per refresh for 25 refreshes: +426 reads (baseline
W1). Here one kill costs +0.

**Out — the projection** (`project` + `drain`): the tables a v3.9 module reads
(`lem_machine_control`, `lem_qc_samples`, `lem_qc_specs`,
`lem_machine_targets`, `lem_maintenance`, `lem_correction_factors`,
`lem_meta.live_*`) and `lem_machine_config`. Every change is found by
comparing the store with `projection_state`, written to `projection_outbox`
FIRST (store first: the change cannot be forgotten once made), then sent in
order, upserts before deletes ("upsert first, prune last"), retried with
backoff, never marked landed unless LabCore took it. Projecting a machine's
configuration never overwrites the cursor keys a v3.9 bench keeps in it
(`last_position`, `last_mtime`, `last_result_file`): a web edit cannot rewind
a bench into a replay.

**Out — the downgrade bound** (`mirror_cursors`, every 10 min): for each v2
bench, its mirrored source offset is written into LabCore with a SINGLE-KEY
`json_set(config, '$.last_position', ?)` — only when it changed, through the
outbox. A bench rolled back to the v3.9 module starts from there and replays
at most 15 minutes of prints (DG1), where today it replays everything since
its offset was last saved by hand (09-23/09-24). The spec says "every 15
min"; that is the bound, and a mirror that runs as often as the bound leaves
no room for the bench's own sync lag, so it runs every 10.

There are deliberately NO replica tables and no LabCore DDL: Ryan declined
D2's factor/override replica (decisions.md). Every write here lands in a
table v3.9 already has and reads.

Everything runs only while the bridge is on (`store_meta.bridge`, the switch
custody guards) AND the import is verified. Off, it makes no LabCore call at
all (S4). Every write in this module is a production LabCore write when it
runs live — the server v4 deploy that turns it on is Ryan's (§10.4 `[RYAN]`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

import legacy_import as li
from labcore_result import refusal_of

logger = logging.getLogger(__name__)

PULL_EVERY_S = 60.0
STATE_EVERY_S = 12.0
#: How long a v2 bench may go without a sync before the bridge reads its
#: check-ins through LabCore again. A v2 bench syncs on every poll and is
#: "lagging" after 120 s (bench_api.REPORTING_SECONDS); five minutes is the
#: legacy heartbeat's own period, so a bench that went back to the legacy
#: road (LabStation ships its own LEM module, which has no v2 sync) is read
#: again before the floor could call its heartbeat old. Being read costs no
#: extra LabCore op - the uid joins the state read that already happens -
#: and newer-wins means a bench that is merely switched off is not rewound.
V2_QUIET_S = 300.0
#: The downgrade mirror's cadence. DG1's bound is 15 minutes of replayed
#: prints, and the replay at a downgrade is this interval PLUS how far the
#: bench's last sync lagged its last print, plus any retry of a refused
#: json_set. At 900 s (the spec's "every 15 min") there was no room for that
#: lag: unaligned prints replayed 15.2 min. 600 s leaves 5 minutes for it,
#: for ≤ 6 single-key writes per v2 bench per hour, and only when the
#: offset moved.
MIRROR_EVERY_S = 600.0
PULL_CHUNK = li.CHUNK
#: Outbox retry: 5 s doubling to 5 min.
BACKOFF_MIN_S = 5.0
BACKOFF_MAX_S = 300.0
DRAIN_BATCH = 100

#: v3.9's own columns for each table a v3.9 module reads, and its key.
PROJECTED: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    "lem_machine_config": (("machine_uid",),
                           ("machine_uid", "title", "config", "updated_at",
                            "updated_by")),
    "lem_machine_control": (("machine_uid",),
                            ("machine_uid", "manual_override", "comment",
                             "updated_at")),
    "lem_qc_samples": (("name",), ("name", "sample_id_val", "tests")),
    "lem_qc_specs": (("machine_uid", "test_name"),
                     ("machine_uid", "test_name", "sample_id", "expected",
                      "std_dev", "k", "units")),
    "lem_machine_targets": (("machine_uid", "sample_name", "test_name"),
                            ("machine_uid", "sample_name", "test_name")),
    "lem_maintenance": (("uid",), ("uid", "machine_uid", "name", "kind",
                                   "interval_days", "last_done", "note")),
    "lem_correction_factors": (("machine_uid", "test_name"),
                               ("machine_uid", "test_name", "correction",
                                "units", "updated_at", "updated_by")),
    "lem_meta": (("key",), ("key", "value")),
}
#: Upserts in this order; prunes after all of them, in reverse.
PROJECT_ORDER = ("lem_machine_config", "lem_machine_control", "lem_qc_samples",
                 "lem_qc_specs", "lem_machine_targets", "lem_maintenance",
                 "lem_correction_factors", "lem_meta")
#: Runtime keys a v3.9 bench owns inside its configuration (machine_configs.
#: RUNTIME_KEYS minus the operator's override, which the web sets).
CURSOR_KEYS = ("last_position", "last_mtime", "last_result_file")

_CONFIG_UPSERT = (
    "INSERT INTO lem_machine_config (machine_uid, title, config, updated_at, "
    "updated_by) VALUES (?, ?, ?, ?, ?) ON CONFLICT(machine_uid) DO UPDATE SET "
    "title = excluded.title, updated_at = excluded.updated_at, updated_by = "
    "excluded.updated_by, config = CASE WHEN json_valid(lem_machine_config."
    "config) AND json_valid(excluded.config) THEN json_patch(excluded.config, "
    "(SELECT json_group_object(key, value) FROM json_each(lem_machine_config."
    "config) WHERE key IN ('last_position', 'last_mtime', "
    "'last_result_file'))) ELSE excluded.config END")
CURSOR_MIRROR_SQL = (
    "UPDATE lem_machine_config SET config = json_set(config, "
    "'$.last_position', ?) WHERE machine_uid = ? AND json_valid(config)")

#: The four state arms, one statement, padded to one width.
_STATE_ARMS = (
    ("status", "lem_machine_status",
     ("title", "status", "reason", "updated_at")),
    ("beat", "lem_machine_heartbeat", ("last_poll", "watching")),
    ("sub", "lem_machine_substatus", ("qc", "pm", "calibration", "updated_at")),
    ("spec", "lem_machine_specs",
     ("test_name", "sample_id", "expected", "std_dev", "k", "units", "low",
      "high", "last_qc_at", "last_qc_value", "last_qc_in_spec", "correction",
      "updated_at")),
)
_WIDTH = max(len(c) for _s, _t, c in _STATE_ARMS)
#: Every configuration's date, padded to the state arms' width so it rides
#: in their read; and the same, alone, for a cycle with no state read.
_CONFIG_DATES_ARM = ("SELECT 'cfg' AS src, machine_uid AS uid, updated_at AS c0"
                     + "".join(", NULL AS c%d" % i for i in range(1, _WIDTH))
                     + " FROM lem_machine_config")
_CONFIG_DATES_SQL = ("SELECT 'cfg' AS src, machine_uid AS uid, updated_at AS c0 "
                     "FROM lem_machine_config")


#: The prefix proof's modulus (2^31 - 1, prime): each row's term is reduced
#: by it, so a sum over a million rows stays far inside SQLite's int64.
_PROOF_MOD = 2147483647


def _text_sig(col: str) -> str:
    """A small number from a text column: its length and its last three
    characters (machine uids differ at the end: gc-1, gc-2)."""
    return ("(COALESCE(LENGTH({c}), 0) + COALESCE(unicode(substr({c}, -1)), 0)"
            " * 37 + COALESCE(unicode(substr({c}, -2, 1)), 0) * 1369 + "
            "COALESCE(unicode(substr({c}, -3, 1)), 0) * 50653)").format(c=col)


def _prefix_term(rid: str) -> str:
    """One row's term of the prefix checksum: its rowid times a number made
    of its machine, kind and timestamp — the columns of LabCore's covering
    index `idx_lem_log_uid_kind_ts`, so LabCore sums it without reading the
    table. Positional on purpose: the sum changes when a row leaves the
    prefix, joins it, or sits at another rowid, which is exactly what a
    VACUUM after deletes does. The store computes the same expression over
    `legacy_index` (`rid` = 'src_rowid')."""
    value = ("(COALESCE(CAST(strftime('%s', ts) AS INTEGER), 0) + {u} * 7919 "
             "+ {k} * 104729 + COALESCE(LENGTH(ts), 0) * 13)").format(
                 u=_text_sig("machine_uid"), k=_text_sig("kind"))
    return "((%s %% %d) * (%s %% %d) %% %d)" % (
        rid, _PROOF_MOD, value, _PROOF_MOD, _PROOF_MOD)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_moment(value) -> Optional[datetime]:
    """A timestamp as a naive LOCAL datetime, or None when it is not one.

    The current-state tables hold the bench's local wall time without an
    offset (what v3.9 and LabStation write, and `bench_api.wall_ts` keeps);
    `bench_cursor.last_seen` is UTC with its offset. Both are brought to the
    server's local clock so they can be compared at all."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _newest(values) -> Optional[datetime]:
    moments = [m for m in (_local_moment(v) for v in values) if m is not None]
    return max(moments) if moments else None


def _sha(value) -> str:
    return hashlib.sha256(li._canon(value)).hexdigest()


# ── projection rows ─────────────────────────────────────────────────────────

def _store_columns(store, table: str) -> Optional[List[str]]:
    res = store.read_sql('PRAGMA table_info("%s")' % table)
    if not isinstance(res, dict) or res.get("error"):
        return None
    return [r["name"] for r in res.get("rows") or []]


def _strip_cursor(config):
    if not isinstance(config, str):
        return config
    try:
        parsed = json.loads(config)
    except ValueError:
        return config
    if not isinstance(parsed, dict):
        return config
    return json.dumps({k: v for k, v in parsed.items() if k not in CURSOR_KEYS},
                      sort_keys=True)


def projection_rows(store, table: str) -> Optional[Dict[str, Tuple[list, list]]]:
    """{pk: (key values, projected values)} as LabCore should hold them, or
    None when the store could not be read (never "no rows")."""
    keys, cols = PROJECTED[table]
    have = _store_columns(store, table)
    if not have:
        # Unreadable, or no such table in the store: decide nothing. Read as
        # "no rows" it would prune every row of LabCore's copy.
        return None
    cols = [c for c in cols if c in have]
    where = " WHERE key LIKE 'live\\_%' ESCAPE '\\'" if table == "lem_meta" else ""
    res = store.read_sql('SELECT %s FROM "%s"%s' % (
        ", ".join('"%s"' % c for c in cols), table, where))
    if not isinstance(res, dict) or res.get("error"):
        return None
    out = {}
    for r in res.get("rows") or []:
        values = [r.get(c) for c in cols]
        if table == "lem_machine_config":
            values[cols.index("config")] = _strip_cursor(r.get("config"))
        kv = [r.get(k) for k in keys]
        out[json.dumps(kv, default=str)] = (kv, list(zip(cols, values)))
    return out


def seed_projection_state(store, table: str, only=None) -> None:
    """After an import has made the store equal to LabCore for `table`,
    record that, so the bridge does not re-send ~70 rows LabCore already has.
    `only`: the key values of the rows that ARE LabCore's (rows the store
    kept as newer, or that LabCore lacks, are left out — so they are sent).
    Inside the importer's transaction."""
    if table not in PROJECTED:
        return
    rows = projection_rows(store, table)
    if rows is None:
        raise li.ImportFailed("could not read %s back to seed its projection "
                              "state" % table)
    if only is not None:
        keep = {json.dumps(kv, default=str) for kv in only}
        rows = {pk: v for pk, v in rows.items() if pk in keep}
    li._x(store, "DELETE FROM projection_state WHERE table_name = ?", [table])
    for pk, (_kv, pairs) in rows.items():
        li._x(store, "INSERT INTO projection_state (table_name, pk, sha) "
                     "VALUES (?, ?, ?)", [table, pk, _sha(pairs)])


def _upsert_sql(table: str, pairs: List[Tuple[str, object]]) -> Tuple[str, list]:
    if table == "lem_machine_config":
        d = dict(pairs)
        return _CONFIG_UPSERT, [d.get("machine_uid"), d.get("title"),
                                d.get("config"), d.get("updated_at"),
                                d.get("updated_by")]
    keys, _cols = PROJECTED[table]
    cols = [c for c, _v in pairs]
    rest = [c for c in cols if c not in keys]
    sql = "INSERT INTO %s (%s) VALUES (%s) ON CONFLICT(%s) DO " % (
        table, ", ".join(cols), ", ".join("?" * len(cols)), ", ".join(keys))
    sql += ("UPDATE SET " + ", ".join("%s = excluded.%s" % (c, c) for c in rest)
            if rest else "NOTHING")
    return sql, [v for _c, v in pairs]


def _delete_sql(table: str, kv: list) -> Tuple[str, list]:
    keys, _cols = PROJECTED[table]
    return ("DELETE FROM %s WHERE %s" % (
        table, " AND ".join("%s = ?" % k for k in keys)), list(kv))


# ── the bridge ──────────────────────────────────────────────────────────────

class Bridge:
    """The mixed-fleet bridge. `cycle()` does whatever is due; `start()` runs
    it on a thread. Every method is safe to call directly (the tests do)."""

    def __init__(self, store, labcore, *, clock: Callable[[], float] = time.time,
                 pull_every: float = PULL_EVERY_S,
                 state_every: float = STATE_EVERY_S,
                 mirror_every: float = MIRROR_EVERY_S,
                 chunk: int = PULL_CHUNK) -> None:
        self.store = store
        self.labcore = labcore
        self.clock = clock
        self.pull_every = float(pull_every)
        self.state_every = float(state_every)
        self.mirror_every = float(mirror_every)
        self.chunk = int(chunk)
        self._next = {"pull": 0.0, "state": 0.0, "mirror": 0.0, "drain": 0.0}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._declared = False
        self.info: Dict[str, dict] = {
            "pull": {"last_ok_at": None, "last_error": None, "added": 0,
                     "linked": 0, "renumbered": 0, "cursor": None, "gen": None,
                     "proven_through": None},
            "state": {"last_ok_at": None, "last_error": None, "updated": 0},
            "outbox": {"pending": None, "oldest": None, "last_error": None,
                       "landed": 0},
            "mirror": {"last_at": None, "queued": 0, "ambiguous": []},
            "enabled": {"on": None, "why": "not checked yet"},
        }
        self.legacy_benches: Optional[int] = None
        #: Of those, how many once synced v2 and have gone quiet (§ legacy_uids).
        self.fell_back: Optional[int] = None
        #: Configurations adopted from LabCore (`adopt_configs`), ever.
        self.configs_adopted = 0
        self.replay_candidates = 0

    # ── plumbing ──
    def _note(self, part: str, **kw) -> None:
        with self._lock:
            self.info[part].update(kw)

    def _ensure(self) -> None:
        if self._declared:
            return
        li.ensure_tables(self.store)
        import bench_api
        bench_api.ensure_current_state_tables(self.store)
        self._declared = True

    def enabled(self) -> bool:
        """On only while the switch is on AND the import is verified. A store
        that cannot be read is OFF (nothing is sent on a guess)."""
        res = self.store.read_sql("SELECT key, value FROM store_meta WHERE key "
                                  "IN ('bridge', 'import_state')")
        if not isinstance(res, dict) or res.get("error"):
            self._note("enabled", on=False,
                       why="the store could not be read: %s" % (
                           (res or {}).get("error") if isinstance(res, dict)
                           else res))
            return False
        meta = {r["key"]: r["value"] for r in res.get("rows") or []}
        if (meta.get("import_state") or "not started") != \
                li.cached_status(self.store).get("state"):
            # The import moved on (here, or from the command line in another
            # process): bring /healthz's copy up to date.
            try:
                li.refresh_status(self.store)
            except Exception:                           # noqa: BLE001
                pass
        if (meta.get("bridge") or "on") == "off":
            self._note("enabled", on=False, why="turned off")
            return False
        if meta.get("import_state") != "verified":
            self._note("enabled", on=False,
                       why="the import from LabCore is not verified")
            return False
        self._note("enabled", on=True, why="")
        return True

    def cycle(self, now: Optional[float] = None) -> dict:
        """Everything that is due. Returns what ran."""
        now = self.clock() if now is None else now
        ran = {}
        if not self.enabled():
            return ran
        try:
            self._ensure()
        except li.ImportFailed as exc:
            self._note("state", last_error=str(exc))
            return ran
        if now >= self._next["state"]:
            self._next["state"] = now + self.state_every
            ran["state"] = self.state_pull()
            # The projection is a local comparison: on the state cadence, so
            # a change reaches the outbox within 12 s and costs LabCore
            # nothing until there is something to send.
            ran["project"] = self.project()
        if now >= self._next["pull"]:
            self._next["pull"] = now + self.pull_every
            ran["pull"] = self.pull()
            if not self.legacy_benches:
                # No state read to ride in: a configuration a bench saved
                # into LabCore is still looked for, once a minute.
                ran["configs"] = self.adopt_configs()
        if now >= self._next["mirror"]:
            self._next["mirror"] = now + self.mirror_every
            ran["mirror"] = self.mirror_cursors()
        queued = (ran.get("project") or {}).get("queued") or \
            (ran.get("mirror") or {}).get("queued")
        pending = self.info["outbox"].get("pending")
        if now >= self._next["drain"] and (queued or pending is None
                                           or pending > 0):
            ran["drain"] = self.drain(now)
        return ran

    # ── in: the log ──
    @staticmethod
    def _pull_sql(cursor: int) -> str:
        if cursor <= 0:
            # A fresh numbering: there is no prefix to prove yet.
            # raw-log: LabCore's own table (see the pull)
            return ("SELECT %s FROM lem_machine_log WHERE rowid > ? ORDER BY "
                    "rowid LIMIT ?" % li._LOG_SELECT)
        # ONE statement, two parts: the prefix proof (one row, always there)
        # and the rows from the cursor on, joined to it. The proof scans
        # LabCore's covering index only (the read §10.1 prices for the
        # import's own proof); the rows are a rowid range of the table.
        # raw-log: LabCore's own table (see the pull)
        return ("SELECT p.n AS proof_n, p.s AS proof_s, r.* FROM (SELECT "
                "COUNT(*) AS n, SUM(%s) AS s FROM lem_machine_log INDEXED BY "
                "idx_lem_log_uid_kind_ts WHERE rowid <= ?) AS p LEFT JOIN "
                "(SELECT %s FROM lem_machine_log WHERE rowid >= ? ORDER BY "
                "rowid LIMIT ?) AS r ON 1 ORDER BY r.rid"
                % (_prefix_term("rowid"), li._LOG_SELECT))

    @staticmethod
    def _pull_args(cursor: int, chunk: int) -> list:
        if cursor <= 0:
            return [0, int(chunk)]
        return [int(cursor), int(cursor), int(chunk) + 1]

    def _held_proof(self, gen: int, cursor: int) -> Tuple[int, int]:
        """(rows, checksum) of what the store holds at rowid <= cursor in this
        numbering — the same sums LabCore is asked for. Kept up to date per
        pull in `legacy_proof`; recomputed from `legacy_index` whenever the
        kept one is for another (generation, cursor)."""
        store = self.store
        kept = li.get_meta(store, "legacy_proof")
        try:
            k = json.loads(kept) if kept else None
        except ValueError:
            k = None
        if isinstance(k, dict) and k.get("gen") == gen and \
                k.get("cursor") == cursor:
            return int(k["n"]), int(k["s"])
        n, s = self._held_sums(gen, 0, cursor)
        li.set_meta(store, "legacy_proof", json.dumps(
            {"gen": gen, "cursor": cursor, "n": n, "s": s}))
        return n, s

    def _held_sums(self, gen: int, lo: int, hi: int) -> Tuple[int, int]:
        got = li._q(self.store,
                    "SELECT COUNT(*) AS n, COALESCE(SUM(%s), 0) AS s FROM "
                    "legacy_index WHERE gen = ? AND src_rowid > ? AND "
                    "src_rowid <= ?" % _prefix_term("src_rowid"),
                    [gen, lo, hi])
        return int(got[0]["n"] or 0), int(got[0]["s"] or 0)

    def pull(self) -> dict:
        """One read of LabCore's log from the cursor, carrying the proof that
        the rows below the cursor are still the ones held at those rowids. A
        refusal is retried next cycle; nothing else happens (no fallback)."""
        store = self.store
        try:
            self._ensure()
            gen = int(li.get_meta(store, "legacy_gen") or 0)
            cursor = int(li.get_meta(store, "legacy_cursor") or 0)
        except (li.ImportFailed, ValueError) as exc:
            self._note("pull", last_error="the store: %s" % exc)
            return {"ok": False, "error": str(exc)}
        # LabCore's own table, which has no effective view: the bridge
        # copies every row v3.9 benches wrote.
        try:
            res = self.labcore.read_sql(self._pull_sql(cursor),
                                        self._pull_args(cursor, self.chunk))
        except Exception as exc:                        # noqa: BLE001
            res = {"error": "%s: %s" % (type(exc).__name__, exc)}
        why = refusal_of(res)
        if why is not None:
            self._note("pull", last_error=why)
            return {"ok": False, "error": why}
        rows = list(res.get("rows") or [])
        try:
            if cursor > 0:
                if not rows or "proof_n" not in rows[0]:
                    # The statement always yields the proof row: none at all
                    # is an answer that cannot be read, never "no change".
                    self._note("pull", last_error="LabCore's answer carried "
                                                  "no prefix proof")
                    return {"ok": False, "error": "no prefix proof"}
                theirs = (int(rows[0]["proof_n"] or 0),
                          int(rows[0]["proof_s"] or 0))
                rows = [r for r in rows if r.get("rid") is not None]
                ours = self._held_proof(gen, cursor)
                anchor = li._q(store, "SELECT h FROM legacy_index WHERE gen = ? "
                                      "AND src_rowid = ?", [gen, cursor])
                first = rows[0] if rows else None
                # The prefix proof says whether any row below the cursor left,
                # arrived or moved; the anchor compares the cursor row's whole
                # content, columns the index does not carry included.
                if theirs != ours or not anchor or first is None or \
                        int(first["rid"]) != cursor or \
                        li.row_hash(first) != anchor[0]["h"]:
                    return self._renumbered(gen, cursor, theirs, ours)
                rows = rows[1:]
            if not rows:
                self._note("pull", last_ok_at=_now_iso(), last_error=None,
                           cursor=cursor, gen=gen, proven_through=cursor)
                return {"ok": True, "added": 0}
            writer = li.LegacyWriter(store, gen, annotate=True,
                                     by="lem-bridge")
            with store.transaction():
                writer.apply(rows)
                new = int(rows[-1]["rid"])
                n0, s0 = self._held_proof(gen, cursor) if cursor > 0 else (0, 0)
                dn, ds = self._held_sums(gen, cursor, new)
                li.set_meta(store, "legacy_cursor", new)
                li.set_meta(store, "legacy_cursor_gen", gen)
                li.set_meta(store, "legacy_proof", json.dumps(
                    {"gen": gen, "cursor": new, "n": n0 + dn, "s": s0 + ds}))
            proven, cursor = cursor, new
        except Exception as exc:                        # noqa: BLE001
            # The store's transaction rolled back: the cursor did not move,
            # so the same rows are read again next cycle.
            self._note("pull", last_error="the store: %s" % exc)
            return {"ok": False, "error": str(exc)}
        with self._lock:
            p = self.info["pull"]
            p.update(last_ok_at=_now_iso(), last_error=None, cursor=cursor,
                     gen=gen, proven_through=proven)
            p["added"] += writer.added
            p["linked"] += writer.linked
            self.replay_candidates += writer.candidates
        return {"ok": True, "added": writer.added, "linked": writer.linked,
                "candidates": writer.candidates, "rows": len(rows)}

    def _renumbered(self, gen: int, cursor: int, theirs=None,
                    ours=None) -> dict:
        """The rows at rowid <= cursor are not the rows the store holds
        there: LabCore deleted some, or its rowids moved (a VACUUM after
        deletes). Walk again from the start in a new generation; rows already
        held are found by content, so the walk adds only what is missing."""
        store = self.store
        new = gen + 1
        with store.transaction():
            li.set_meta(store, "legacy_gen", new)
            li.set_meta(store, "legacy_cursor", 0)
            li.set_meta(store, "legacy_cursor_gen", new)
            # The old numbering describes rowids LabCore no longer has.
            li._x(store, "DELETE FROM legacy_index WHERE gen < ?", [new])
        logger.warning("bridge: LabCore's log below rowid %d is not the one "
                       "held (rows, checksum: LabCore %s, held %s; generation "
                       "%d → %d); walking it again — rows already held are "
                       "recognised by content", cursor, theirs, ours, gen, new)
        with self._lock:
            self.info["pull"]["renumbered"] += 1
            self.info["pull"].update(cursor=0, gen=new, last_error=None,
                                     last_ok_at=_now_iso(), proven_through=0)
        return {"ok": True, "renumbered": True, "gen": new}

    # ── in: state ──
    def _benches(self) -> Tuple[List[str], Dict[str, Optional[datetime]]]:
        """(the uids whose state is read through LabCore, and of those the
        ones that once synced v2 -> when LEM last heard from them).

        Read: registered, not retired, and NOT reporting v2 - never synced
        v2, or synced it and has been quiet for longer than `V2_QUIET_S`.
        The second half is new (2026-12-11): since LabStation 1.9 every bench
        runs the LEM module LabStation ships, which checks in through LabCore
        only, and nine benches that had synced v2 were frozen on the floor at
        the minute they switched. A v2 row with no `last_seen` proves nothing
        about now, so it does not count as reporting."""
        store = self.store
        now = self.clock()
        heard: Dict[str, Optional[datetime]] = {}
        for r in li._q(store, "SELECT machine_uid, last_seen FROM bench_cursor "
                              "WHERE mode = 'v2'"):
            uid = r.get("machine_uid")
            if not uid:
                continue
            m = _local_moment(r.get("last_seen"))
            if uid not in heard or (m is not None and (heard[uid] is None
                                                       or m > heard[uid])):
                heard[uid] = m
        read, fell = [], {}
        for r in li._q(store, "SELECT machine_uid FROM lem_machine_config "
                              "WHERE retired_at IS NULL ORDER BY machine_uid"):
            uid = r.get("machine_uid")
            if not uid:
                continue
            if uid in heard:
                last = heard[uid]
                if last is not None and now - last.timestamp() <= V2_QUIET_S:
                    continue                    # reporting: costs nothing
                fell[uid] = last
            read.append(uid)
        return read, fell

    def legacy_uids(self) -> List[str]:
        """Registered, not retired, and not reporting v2 (`_benches`)."""
        return self._benches()[0]

    def state_pull(self) -> dict:
        store = self.store
        try:
            self._ensure()
            uids, fell = self._benches()
        except li.ImportFailed as exc:
            self._note("state", last_error=str(exc))
            return {"ok": False, "error": str(exc)}
        self.legacy_benches = len(uids)
        self.fell_back = len(fell)
        if not uids:
            self._note("state", last_ok_at=_now_iso(), last_error=None)
            return {"ok": True, "skipped": "no legacy benches", "reads": 0}
        marks = ", ".join("?" * len(uids))
        arms = []
        for src, table, cols in _STATE_ARMS:
            padded = list(cols) + ["NULL"] * (_WIDTH - len(cols))
            arms.append("SELECT '%s' AS src, machine_uid AS uid, %s FROM %s "
                        "WHERE machine_uid IN (%s)" % (
                            src, ", ".join("%s AS c%d" % (c, i) for i, c in
                                           enumerate(padded)), table, marks))
        # The configurations' dates ride in the same read: every row, two
        # columns, so a bench registered or edited at LabStation is found
        # within one cycle at no extra op (`adopt_configs`).
        arms.append(_CONFIG_DATES_ARM)
        sql = " UNION ALL ".join(arms)
        try:
            res = self.labcore.read_sql(sql, uids * len(_STATE_ARMS))
        except Exception as exc:                        # noqa: BLE001
            res = {"error": "%s: %s" % (type(exc).__name__, exc)}
        why = refusal_of(res)
        if why is not None:
            self._note("state", last_error=why)
            return {"ok": False, "error": why}
        got: Dict[str, Dict[str, list]] = {}
        for r in res.get("rows") or []:
            got.setdefault(r.get("src"), {}).setdefault(r.get("uid"), []).append(r)
        try:
            with store.transaction():
                changed = self._apply_state(got, fell)
        except Exception as exc:                        # noqa: BLE001
            self._note("state", last_error="the store: %s" % exc)
            return {"ok": False, "error": str(exc)}
        with self._lock:
            self.info["state"]["updated"] += changed
        adopted = self.adopt_configs(
            [{"uid": uid, "updated_at": rows[0].get("c0")}
             for uid, rows in (got.get("cfg") or {}).items()])
        if not adopted.get("ok"):
            return {"ok": False, "updated": changed,
                    "error": adopted.get("error")}
        self._note("state", last_ok_at=_now_iso(), last_error=None)
        return {"ok": True, "updated": changed,
                "adopted": adopted.get("adopted", 0)}

    @staticmethod
    def _lands(theirs: Optional[datetime], mine: Optional[datetime],
               last_v2: Optional[datetime]) -> bool:
        """Newer wins, for a bench that once synced v2: LabCore's row lands
        only if it is at least as new as the store's row AND as the bench's
        last v2 sync. A row LabCore cannot date is not proof of anything
        unless the store holds nothing to lose."""
        floor = max([m for m in (mine, last_v2) if m is not None], default=None)
        if floor is None:
            return True
        return theirs is not None and theirs >= floor

    def _apply_state(self, got, fell=None) -> int:
        """Write what LabCore said into the store. A bench that never synced
        v2 has one writer, LabCore, and is copied; one in `fell` has had two
        (`_lands`)."""
        store = self.store
        fell = fell or {}
        changed = 0
        for src, table, cols in _STATE_ARMS:
            arm = got.get(src) or {}
            if src == "spec":
                for uid, rows in arm.items():
                    want = sorted(([r.get("c%d" % i) for i in range(len(cols))]
                                   for r in rows), key=lambda v: str(v[0]))
                    have = sorted(([r.get(c) for c in cols] for r in li._q(
                        store, "SELECT %s FROM lem_machine_specs WHERE "
                               "machine_uid = ?" % ", ".join(cols), [uid])),
                        key=lambda v: str(v[0]))
                    if want == have:
                        continue
                    at = cols.index("updated_at")
                    if uid in fell and not self._lands(
                            _newest(v[at] for v in want),
                            _newest(v[at] for v in have), fell[uid]):
                        continue
                    li._x(store, "DELETE FROM lem_machine_specs WHERE "
                                 "machine_uid = ?", [uid])
                    for v in want:
                        li._x(store, "INSERT INTO lem_machine_specs (machine_uid, "
                                     "%s) VALUES (?, %s)" % (
                                         ", ".join(cols),
                                         ", ".join("?" * len(cols))), [uid] + v)
                    changed += 1
                continue
            # The column that dates the row: the heartbeat is its poll.
            at = cols.index("last_poll" if src == "beat" else "updated_at")
            for uid, rows in arm.items():
                want = [rows[0].get("c%d" % i) for i in range(len(cols))]
                have = li._q(store, "SELECT %s FROM %s WHERE machine_uid = ?"
                             % (", ".join(cols), table), [uid])
                if have and [have[0].get(c) for c in cols] == want:
                    continue
                if uid in fell and not self._lands(
                        _local_moment(want[at]),
                        _local_moment(have[0].get(cols[at])) if have else None,
                        fell[uid]):
                    continue
                li._x(store, "INSERT INTO %s (machine_uid, %s) VALUES (?, %s) "
                             "ON CONFLICT(machine_uid) DO UPDATE SET %s" % (
                                 table, ", ".join(cols),
                                 ", ".join("?" * len(cols)),
                                 ", ".join("%s = excluded.%s" % (c, c)
                                           for c in cols)), [uid] + want)
                changed += 1
        return changed

    # ── in: configurations a bench saved into LabCore ──
    def adopt_configs(self, dated: Optional[List[dict]] = None) -> dict:
        """Bring into the store each configuration LabCore holds that the
        store lacks, or holds an older copy of. `dated` is [{uid,
        updated_at}] from the state read; None asks LabCore for it (one
        read, used when there is no state read to ride in).

        LabStation's module saves a bench's configuration into LabCore and
        never into LEM, and the bridge only ever projected LEM's copy OUT:
        T7 Coolant and Particle Count checked in every 30 s and did not exist
        in LEM, and ten of eighteen configurations LEM held were older than
        the bench's - a web edit of one would have projected the stale copy
        back over the bench's mappings.

        Never adopted: a retired machine (a person brings it back); one LEM
        deleted whose delete has not reached LabCore yet (it would rise from
        the dead); one with an outbox change still on its way (adopting under
        it would leave LabCore and the projection state disagreeing once it
        lands); and an equal or older copy (LEM's own unprojected edit is
        newer, and stays). The full configuration is fetched only for what
        is adopted. Adopting marks it projected: LabCore already holds it,
        so it does not bounce back."""
        store = self.store
        if dated is None:
            try:
                res = self.labcore.read_sql(_CONFIG_DATES_SQL)
            except Exception as exc:                    # noqa: BLE001
                res = {"error": "%s: %s" % (type(exc).__name__, exc)}
            why = refusal_of(res)
            if why is not None:
                self._note("state", last_error=why)
                return {"ok": False, "error": why}
            dated = [{"uid": r.get("uid"), "updated_at": r.get("c0")}
                     for r in res.get("rows") or []]
        try:
            mine = {r["machine_uid"]: r for r in li._q(
                store, "SELECT machine_uid, updated_at, retired_at FROM "
                       "lem_machine_config")}
            known = set()
            for r in li._q(store, "SELECT pk FROM projection_state WHERE "
                                  "table_name = 'lem_machine_config'"):
                try:
                    known.add(json.loads(r["pk"])[0])
                except (ValueError, TypeError, IndexError):
                    continue
            moving = set()
            for r in li._q(store, "SELECT sql, args FROM projection_outbox "
                                  "WHERE landed_at IS NULL AND table_name = "
                                  "'lem_machine_config'"):
                if r.get("sql") == CURSOR_MIRROR_SQL:
                    continue                    # one key, never the config
                try:
                    moving.add(json.loads(r.get("args") or "[]")[0])
                except (ValueError, TypeError, IndexError):
                    continue
        except li.ImportFailed as exc:
            self._note("state", last_error=str(exc))
            return {"ok": False, "error": str(exc)}
        need = []
        for d in dated:
            uid = d.get("uid")
            if not uid or uid in moving:
                continue
            here = mine.get(uid)
            if here is None:
                if uid not in known:
                    need.append(uid)
                continue
            if here.get("retired_at"):
                continue
            theirs = _local_moment(d.get("updated_at"))
            held = _local_moment(here.get("updated_at"))
            if theirs is not None and (held is None or theirs > held):
                need.append(uid)
        if not need:
            return {"ok": True, "adopted": 0}
        try:
            res = self.labcore.read_sql(
                "SELECT machine_uid, title, config, updated_at, updated_by FROM "
                "lem_machine_config WHERE machine_uid IN (%s)" % ", ".join(
                    "?" * len(need)), list(need))
        except Exception as exc:                        # noqa: BLE001
            res = {"error": "%s: %s" % (type(exc).__name__, exc)}
        why = refusal_of(res)
        if why is not None:
            self._note("state", last_error=why)
            return {"ok": False, "error": why}
        rows = [r for r in res.get("rows") or [] if r.get("machine_uid") in need]
        try:
            with store.transaction():
                for r in rows:
                    li._x(store, "INSERT INTO lem_machine_config (machine_uid, "
                                 "title, config, updated_at, updated_by) VALUES "
                                 "(?, ?, ?, ?, ?) ON CONFLICT(machine_uid) DO "
                                 "UPDATE SET title = excluded.title, config = "
                                 "excluded.config, updated_at = "
                                 "excluded.updated_at, updated_by = "
                                 "excluded.updated_by",
                          [r["machine_uid"], r.get("title") or r["machine_uid"],
                           r.get("config"), r.get("updated_at"),
                           r.get("updated_by")])
                projected = projection_rows(store, "lem_machine_config")
                if projected is None:
                    raise li.ImportFailed("could not read lem_machine_config "
                                          "back to mark what was adopted")
                for r in rows:
                    pk = json.dumps([r["machine_uid"]], default=str)
                    if pk not in projected:
                        continue
                    li._x(store, "INSERT INTO projection_state (table_name, pk, "
                                 "sha) VALUES ('lem_machine_config', ?, ?) ON "
                                 "CONFLICT(table_name, pk) DO UPDATE SET sha = "
                                 "excluded.sha", [pk, _sha(projected[pk][1])])
        except Exception as exc:                        # noqa: BLE001
            self._note("state", last_error="the store: %s" % exc)
            return {"ok": False, "error": str(exc)}
        for r in rows:
            logger.info("bridge: adopted the configuration of %s (%s) saved "
                        "into LabCore at %s by %s", r["machine_uid"],
                        r.get("title"), r.get("updated_at"), r.get("updated_by"))
        with self._lock:
            self.configs_adopted += len(rows)
        return {"ok": True, "adopted": len(rows)}

    # ── out: projection ──
    def project(self) -> dict:
        """Find what changed in the store since it was last projected, and
        write it to the outbox (store first). Local only: no LabCore call."""
        store = self.store
        upserts, deletes, states = [], [], []
        for table in PROJECT_ORDER:
            want = projection_rows(store, table)
            if want is None:
                continue                  # unreadable: decide nothing
            res = store.read_sql("SELECT pk, sha FROM projection_state WHERE "
                                 "table_name = ?", [table])
            if not isinstance(res, dict) or res.get("error"):
                continue
            have = {r["pk"]: r["sha"] for r in res.get("rows") or []}
            for pk, (kv, pairs) in want.items():
                sha = _sha(pairs)
                if have.get(pk) != sha:
                    upserts.append((table, _upsert_sql(table, pairs)))
                    states.append(("set", table, pk, sha))
            if table == "lem_meta":
                continue                  # never prune: the boot publishes these
            for pk in have:
                if pk not in want:
                    deletes.append((table, _delete_sql(table, json.loads(pk))))
                    states.append(("del", table, pk, None))
        if not upserts and not deletes:
            return {"queued": 0}
        now = _now_iso()
        try:
            with store.transaction():
                for table, (sql, args) in upserts + list(reversed(deletes)):
                    li._x(store, "INSERT INTO projection_outbox (sql, args, "
                                 "table_name, created_at) VALUES (?, ?, ?, ?)",
                          [sql, json.dumps(args, default=str), table, now])
                for op, table, pk, sha in states:
                    if op == "set":
                        li._x(store, "INSERT INTO projection_state (table_name, "
                                     "pk, sha) VALUES (?, ?, ?) ON CONFLICT"
                                     "(table_name, pk) DO UPDATE SET sha = "
                                     "excluded.sha", [table, pk, sha])
                    else:
                        li._x(store, "DELETE FROM projection_state WHERE "
                                     "table_name = ? AND pk = ?", [table, pk])
        except Exception as exc:                        # noqa: BLE001
            self._note("outbox", last_error="the store: %s" % exc)
            return {"queued": 0, "error": str(exc)}
        return {"queued": len(upserts) + len(deletes)}

    def drain(self, now: Optional[float] = None) -> dict:
        """Send the outbox to LabCore in order. The first refusal stops the
        drain (order is kept) and backs off; nothing is marked landed that
        LabCore did not take."""
        now = self.clock() if now is None else now
        store = self.store
        res = store.read_sql("SELECT id, sql, args, tries, created_at FROM "
                             "projection_outbox WHERE landed_at IS NULL "
                             "ORDER BY id LIMIT ?", [DRAIN_BATCH])
        if not isinstance(res, dict) or res.get("error"):
            self._note("outbox", last_error="the store: %s" % (res or {}).get(
                "error") if isinstance(res, dict) else res)
            return {"sent": 0}
        sent = 0
        for item in res.get("rows") or []:
            try:
                args = json.loads(item["args"] or "[]")
                answer = self.labcore.sql(item["sql"], args)
            except Exception as exc:                    # noqa: BLE001
                answer = {"error": "%s: %s" % (type(exc).__name__, exc)}
            why = refusal_of(answer)
            if why is not None:
                tries = int(item["tries"] or 0) + 1
                store.sql("UPDATE projection_outbox SET tries = ?, last_error "
                          "= ? WHERE id = ?", [tries, why[:500], item["id"]])
                wait = min(BACKOFF_MAX_S, BACKOFF_MIN_S * 2 ** (tries - 1))
                self._next["drain"] = now + wait
                self._note("outbox", last_error=why)
                break
            store.sql("UPDATE projection_outbox SET landed_at = ?, last_error "
                      "= NULL WHERE id = ?", [_now_iso(), item["id"]])
            sent += 1
        with self._lock:
            self.info["outbox"]["landed"] += sent
        self._refresh_outbox_info()
        return {"sent": sent}

    def _refresh_outbox_info(self) -> None:
        res = self.store.read_sql("SELECT COUNT(*) AS n, MIN(created_at) AS "
                                  "oldest FROM projection_outbox WHERE "
                                  "landed_at IS NULL")
        if isinstance(res, dict) and not res.get("error") and res.get("rows"):
            self._note("outbox", pending=int(res["rows"][0]["n"] or 0),
                       oldest=res["rows"][0]["oldest"])
            if not res["rows"][0]["n"]:
                self._note("outbox", last_error=None)

    # ── out: the downgrade bound ──
    def mirror_cursors(self) -> dict:
        """Each v2 bench's source offset into LabCore's config, one key, only
        when it moved. Through the outbox (store first)."""
        store = self.store
        try:
            v2 = [r["machine_uid"] for r in li._q(
                store, "SELECT DISTINCT machine_uid FROM bench_cursor WHERE "
                       "mode = 'v2' ORDER BY machine_uid")]
            queued, ambiguous = 0, []
            with store.transaction():
                for uid in v2:
                    offsets = []
                    for s in li._q(store, "SELECT src, cursor FROM bench_source "
                                          "WHERE machine_uid = ? ORDER BY src",
                                   [uid]):
                        try:
                            cur = json.loads(s.get("cursor") or "{}")
                        except ValueError:
                            continue
                        off = cur.get("offset") if isinstance(cur, dict) else None
                        if isinstance(off, int) and not isinstance(off, bool) \
                                and off >= 0:
                            offsets.append((s["src"], off))
                    if len(offsets) != 1:
                        if len(offsets) > 1:
                            ambiguous.append(uid)
                        continue
                    src, off = offsets[0]
                    prev = li._q(store, "SELECT last_position FROM cursor_mirror "
                                        "WHERE machine_uid = ?", [uid])
                    if prev and prev[0]["last_position"] == off:
                        continue
                    li._x(store, "INSERT INTO projection_outbox (sql, args, "
                                 "table_name, created_at) VALUES (?, ?, "
                                 "'lem_machine_config', ?)",
                          [CURSOR_MIRROR_SQL, json.dumps([off, uid]),
                           _now_iso()])
                    li._x(store, "INSERT INTO cursor_mirror (machine_uid, src, "
                                 "last_position, queued_at) VALUES (?, ?, ?, ?) "
                                 "ON CONFLICT(machine_uid) DO UPDATE SET src = "
                                 "excluded.src, last_position = "
                                 "excluded.last_position, queued_at = "
                                 "excluded.queued_at", [uid, src, off, _now_iso()])
                    queued += 1
        except Exception as exc:                        # noqa: BLE001
            self._note("mirror", last_error=str(exc))
            return {"queued": 0, "error": str(exc)}
        with self._lock:
            self.info["mirror"].update(last_at=_now_iso(), ambiguous=ambiguous)
            self.info["mirror"]["queued"] += queued
        return {"queued": queued, "ambiguous": ambiguous}

    # ── what it says ──
    def status(self) -> dict:
        with self._lock:
            info = json.loads(json.dumps(self.info, default=str))
        return {"on": info["enabled"]["on"], "why_off": info["enabled"]["why"],
                "legacy_benches": self.legacy_benches,
                "fell_back": self.fell_back,
                "configs_adopted": self.configs_adopted,
                "outbox": info["outbox"], "pull": info["pull"],
                "state": info["state"], "mirror": info["mirror"],
                "replay_candidates": self.replay_candidates,
                "running": bool(self._thread and self._thread.is_alive())}

    def status_items(self) -> List[dict]:
        """Global-status lines (the custody shape): only what needs a person."""
        out = []
        with self._lock:
            ob = dict(self.info["outbox"])
            pull = dict(self.info["pull"])
            on = self.info["enabled"]["on"]
        # Waiting changes are said whether or not the bridge is on now:
        # switched off, they are waiting for it to come back.
        if ob.get("pending"):
            out.append({"key": "bridge_outbox",
                        "level": "amber" if ob.get("last_error") else "info",
                        "message": "%d change%s waiting to reach older "
                                   "benches%s" % (
                                       ob["pending"],
                                       "" if ob["pending"] == 1 else "s",
                                       " (LabCore: %s)" % ob["last_error"][:80]
                                       if ob.get("last_error") else ""),
                        "href": "/settings#transfer", "link": "Open Transfer"})
        if on and pull.get("last_error"):
            out.append({"key": "bridge_pull", "level": "amber",
                        "message": "Readings from older benches are not "
                                   "arriving: LabCore %s" % pull["last_error"][:80],
                        "href": "/settings#transfer", "link": "Open Transfer"})
        return out

    # ── the thread ──
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="lem-bridge",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.cycle()
            except Exception:                           # noqa: BLE001
                logger.exception("bridge: cycle failed; trying again")
            self._stop.wait(1.0)
