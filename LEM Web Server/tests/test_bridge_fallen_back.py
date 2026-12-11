"""Benches that fell back from v2, and benches LabStation registers itself
(2026-12-11).

Since LabStation 1.9-1.15 (Nov 17 - Dec 10) every bench runs the LEM module
LabStation ships, and that module has no v2 sync: it checks in the old way,
through LabCore's `lem_machine_status` / `lem_machine_heartbeat` /
`lem_machine_substatus` / `lem_machine_specs`, and saves its configuration
into LabCore's `lem_machine_config`.

The bridge read those check-ins only for benches that had NEVER synced v2
(`legacy_uids`). Nine benches had - GC 1, GC 2, Multitek NS and S, Eraspec,
Eraspec NIR, OptiMPP 1 and 2, Petro Oxy 1 - so production LEM showed them
frozen at the minute they switched (GC 1, GC 2 and both Multiteks at
2026-11-30 15:27:14, "stopped", both GCs still RED "QC out of spec: 90%
Recovery") while LabCore held a heartbeat from 40 seconds earlier and GREEN
"System nominal" for all four. `/healthz` said `reporting 0 / lagging 9`.

The same one-way street lost configurations. The bridge projects
`lem_machine_config` OUT to LabCore and never reads it back, so:

* T7 Coolant (registered 2026-12-10) and Particle Count (2026-11-17) do not
  exist in LEM at all, while both check in every 30 s;
* ten of the eighteen configurations LEM holds are older than the one the
  bench saved - GC 1's is 2026-11-23 against LabCore's 2026-12-09 - and a
  web edit of any of them would project LEM's stale copy back over the
  bench's mappings.

The rules these tests hold:

1. A v2 bench that has gone quiet (no sync for `V2_QUIET_S`) is read through
   LabCore like any legacy bench. One that is reporting still costs nothing.
2. Newer wins. A LabCore row lands only if it is at least as new as what the
   store holds, so a PC that is merely switched off can never rewind what v2
   reported.
3. A configuration LabCore holds and the store lacks is adopted; one that is
   newer at LabCore replaces the store's; an older one never does, and a
   retired machine is never brought back. Adopting it does not bounce it
   back to LabCore.
4. All of it rides in the state read that already happens every 12 s; the
   full configuration is fetched only for what is new.
"""
import json
import time
from datetime import datetime, timedelta, timezone

import bench_v2_kit as bk
import legacy_kit as kit

#: The bridge's clock in these tests: 2026-12-11 19:00 UTC, an hour after
#: production showed the problem.
NOW = datetime(2026, 12, 11, 19, 0, tzinfo=timezone.utc).timestamp()


def make_store(tmp_path, name="lem.db"):
    from lem_store import LocalStoreGateway
    return LocalStoreGateway(str(tmp_path / name))


def verified_store(tmp_path, lab, name="lem.db"):
    import legacy_import
    store = make_store(tmp_path, name)
    out = legacy_import.Importer(store, lab, sleep=lambda s: None,
                                 chunk=1000).run()
    assert out["state"] == "verified", out
    return store


def bridge_for(store, lab, now=NOW, **kw):
    import bridge
    kw.setdefault("clock", lambda: now)
    return bridge.Bridge(store, lab, **kw)


def empty_labcore():
    lab = kit.LabCore()
    kit.declare_log(lab)
    kit.seed_v39_tables(lab, checklist_rows=2)
    return lab


def v2_cursor(store, uid, last_seen):
    store.sql("INSERT INTO bench_cursor (machine_uid, bench_epoch, acked_seq, "
              "mode, last_seen) VALUES (?, 'ep-' || ?, 5, 'v2', ?)",
              [uid, uid, last_seen])


def store_state(store, uid, status, reason, updated_at, last_poll):
    """What the bench's last v2 sync left in the store."""
    store.sql("INSERT INTO lem_machine_status (machine_uid, title, status, "
              "reason, updated_at) VALUES (?, 'Agilent GC 2', ?, ?, ?) ON "
              "CONFLICT(machine_uid) DO UPDATE SET status = excluded.status, "
              "reason = excluded.reason, updated_at = excluded.updated_at",
              [uid, status, reason, updated_at])
    store.sql("INSERT INTO lem_machine_heartbeat (machine_uid, last_poll) "
              "VALUES (?, ?) ON CONFLICT(machine_uid) DO UPDATE SET "
              "last_poll = excluded.last_poll", [uid, last_poll])


def labcore_checks_in(lab, uid, status, reason, updated_at, last_poll,
                      watching="single_csv //server/gc2/out.csv"):
    """What LabStation's own LEM module writes on the legacy road."""
    lab.x("INSERT INTO lem_machine_status VALUES (?, 'Agilent GC 2', ?, ?, ?) "
          "ON CONFLICT(machine_uid) DO UPDATE SET status = excluded.status, "
          "reason = excluded.reason, updated_at = excluded.updated_at",
          [uid, status, reason, updated_at])
    lab.x("INSERT INTO lem_machine_heartbeat VALUES (?, ?, ?) ON CONFLICT("
          "machine_uid) DO UPDATE SET last_poll = excluded.last_poll, "
          "watching = excluded.watching", [uid, last_poll, watching])


def row(store, sql, args=None):
    got = kit.store_rows(store, sql, args)
    return got[0] if got else None


RED_90 = ("QC out of spec: ASTM D2887/D86 - Distillation in Petroleum "
          "Products, 90% Recovery")


# ── 1 + 2: check-ins from a bench that fell back ─────────────────────────────

class TestABenchThatFellBackChecksInAgain:
    def test_the_production_incident_gc2_is_read_again(self, tmp_path):
        """GC 2 last synced v2 at 2026-11-30 15:27 (local), then LabStation
        replaced its module. LabCore has its check-in from this morning; the
        store must take it."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        v2_cursor(store, "gc-2", "2026-11-30T23:27:14+00:00")
        store_state(store, "gc-2", "RED", RED_90, "2026-11-30T15:27:14",
                    "2026-11-30T15:27:14.662677")
        labcore_checks_in(lab, "gc-2", "GREEN", "System nominal",
                          "2026-12-10T18:14:36.220288",
                          "2026-12-11T10:57:10.114523")
        br = bridge_for(store, lab)

        assert "gc-2" in br.legacy_uids()
        assert br.state_pull()["ok"]

        beat = row(store, "SELECT last_poll, watching FROM "
                          "lem_machine_heartbeat WHERE machine_uid = 'gc-2'")
        assert beat["last_poll"] == "2026-12-11T10:57:10.114523"
        assert beat["watching"] == "single_csv //server/gc2/out.csv"
        st = row(store, "SELECT status, reason FROM lem_machine_status WHERE "
                        "machine_uid = 'gc-2'")
        assert (st["status"], st["reason"]) == ("GREEN", "System nominal")

    def test_a_reporting_v2_bench_still_costs_nothing(self, tmp_path):
        """The promise the bridge was built on still holds for a bench that
        IS syncing: it reports its own state, and when every bench does, the
        state read is not made at all."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        fresh = datetime.fromtimestamp(NOW - 30, timezone.utc).isoformat()
        v2_cursor(store, "gc-2", fresh)
        br = bridge_for(store, lab)
        assert br.legacy_uids() == ["pac-flash-1"]
        v2_cursor(store, "pac-flash-1", fresh)
        mark = len(lab.calls)
        assert br.state_pull()["reads"] == 0
        assert lab.calls[mark:] == []

    def test_quiet_means_longer_than_the_window_not_one_missed_sync(
            self, tmp_path):
        import bridge
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        just_inside = datetime.fromtimestamp(
            NOW - bridge.V2_QUIET_S + 5, timezone.utc).isoformat()
        just_outside = datetime.fromtimestamp(
            NOW - bridge.V2_QUIET_S - 5, timezone.utc).isoformat()
        v2_cursor(store, "gc-2", just_inside)
        v2_cursor(store, "pac-flash-1", just_outside)
        assert bridge_for(store, lab).legacy_uids() == ["pac-flash-1"]

    def test_a_v2_cursor_that_never_said_when_is_not_proof_of_reporting(
            self, tmp_path):
        """No last_seen proves nothing about now. Reading it costs one arm;
        newer-wins makes the read harmless."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        v2_cursor(store, "gc-2", None)
        assert "gc-2" in bridge_for(store, lab).legacy_uids()

    def test_an_older_labcore_row_never_rewinds_what_v2_reported(
            self, tmp_path):
        """A v2 bench whose PC is switched off goes quiet too. LabCore still
        holds whatever it wrote before it ever synced v2; reading that must
        not move the store backwards."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        v2_cursor(store, "gc-2", "2026-12-11T18:00:00+00:00")
        store_state(store, "gc-2", "GREEN", "System nominal",
                    "2026-12-11T09:59:00", "2026-12-11T09:59:30")
        labcore_checks_in(lab, "gc-2", "RED", RED_90, "2026-11-30T15:27:14",
                          "2026-11-30T15:27:14.662677")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        assert row(store, "SELECT last_poll FROM lem_machine_heartbeat WHERE "
                          "machine_uid = 'gc-2'")["last_poll"] == \
            "2026-12-11T09:59:30"
        st = row(store, "SELECT status, updated_at FROM lem_machine_status "
                        "WHERE machine_uid = 'gc-2'")
        assert (st["status"], st["updated_at"]) == ("GREEN",
                                                    "2026-12-11T09:59:00")

    def test_sub_statuses_and_specs_follow_the_same_rule(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        bridge_for(store, lab)._ensure()
        v2_cursor(store, "gc-2", "2026-11-30T23:27:14+00:00")
        store.sql("INSERT INTO lem_machine_substatus (machine_uid, qc, pm, "
                  "calibration, updated_at) VALUES ('gc-2', 'RED', 'UNKNOWN', "
                  "'UNKNOWN', '2026-11-30T15:27:14')")
        store.sql("INSERT INTO lem_machine_specs (machine_uid, test_name, "
                  "sample_id, low, high, updated_at) VALUES ('gc-2', '90%', "
                  "'AF26', 331.48, 338.32, '2026-11-30T15:27:14')")
        lab.x("INSERT INTO lem_machine_substatus VALUES ('gc-2', 'GREEN', "
              "'UNKNOWN', 'UNKNOWN', '2026-12-10T18:14:36')")
        lab.x("INSERT INTO lem_machine_specs (machine_uid, test_name, "
              "sample_id, low, high, updated_at) VALUES ('gc-2', '90%', "
              "'AJ26', 327.96, 334.68, '2026-12-10T18:14:36')")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        assert row(store, "SELECT qc FROM lem_machine_substatus WHERE "
                          "machine_uid = 'gc-2'")["qc"] == "GREEN"
        assert row(store, "SELECT sample_id FROM lem_machine_specs WHERE "
                          "machine_uid = 'gc-2'")["sample_id"] == "AJ26"

        # ...and an OLDER LabCore copy of either leaves the store alone.
        lab.x("UPDATE lem_machine_substatus SET qc = 'RED', updated_at = "
              "'2026-12-01T00:00:00' WHERE machine_uid = 'gc-2'")
        lab.x("UPDATE lem_machine_specs SET sample_id = 'AF26', updated_at = "
              "'2026-12-01T00:00:00' WHERE machine_uid = 'gc-2'")
        assert br.state_pull()["ok"]
        assert row(store, "SELECT qc FROM lem_machine_substatus WHERE "
                          "machine_uid = 'gc-2'")["qc"] == "GREEN"
        assert row(store, "SELECT sample_id FROM lem_machine_specs WHERE "
                          "machine_uid = 'gc-2'")["sample_id"] == "AJ26"

    def test_status_says_how_many_benches_came_back_this_way(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        v2_cursor(store, "gc-2", "2026-11-30T23:27:14+00:00")
        br = bridge_for(store, lab)
        br.state_pull()
        s = br.status()
        assert s["legacy_benches"] == 2
        assert s["fell_back"] == 1

    def test_the_floor_then_calls_it_running(self, tmp_path):
        """End to end, the sentence Ryan reads: /api/machines says the
        bench is running and GREEN, not stopped and RED."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        app = bk.make_app(store, labcore=lab)
        br = app.config["BRIDGE"]
        br.clock = lambda: time.time()
        long_ago = datetime.now(timezone.utc) - timedelta(days=11)
        v2_cursor(store, "gc-2", long_ago.isoformat())
        store_state(store, "gc-2", "RED", RED_90,
                    long_ago.astimezone().replace(tzinfo=None).isoformat(),
                    long_ago.astimezone().replace(tzinfo=None).isoformat())
        just_now = (datetime.now() - timedelta(seconds=40)).isoformat()
        labcore_checks_in(lab, "gc-2", "GREEN", "System nominal", just_now,
                          just_now)
        assert br.state_pull()["ok"]
        app.config["SNAPSHOTS"].refresh()
        got = app.test_client().get("/api/machines").get_json()
        gc2 = [m for m in got["machines"] if m["machine_uid"] == "gc-2"][0]
        assert gc2["status"] == "GREEN"
        assert gc2["module_state"] == "running"
        assert gc2["module_running"] is True


# ── 3 + 4: configurations LabStation saves into LabCore ──────────────────────

T7 = {"title": "T7 Coolant", "source_type": "single_csv",
      "csv_path": "C:\\T7 Export\\T7 coolant results.csv", "last_position": -1,
      "mappings": [{"methods": ["pH Meter"], "selector": {"index": 13}}]}


def labcore_registers(lab, uid, cfg, updated_at, by="ryan"):
    lab.x("INSERT INTO lem_machine_config VALUES (?, ?, ?, ?, ?) ON CONFLICT("
          "machine_uid) DO UPDATE SET title = excluded.title, config = "
          "excluded.config, updated_at = excluded.updated_at, updated_by = "
          "excluded.updated_by",
          [uid, cfg["title"], json.dumps(cfg), updated_at, by])


def store_config(store, uid):
    return row(store, "SELECT title, config, updated_at, updated_by, "
                      "retired_at FROM lem_machine_config WHERE machine_uid = ?",
               [uid])


class TestConfigurationsComeIn:
    def test_a_bench_registered_at_labstation_appears_in_lem(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        labcore_registers(lab, "t7-coolant", T7, "2026-12-11T10:00:54",
                          by="ryan")
        lab.x("INSERT INTO lem_machine_status VALUES ('t7-coolant', 'T7 "
              "Coolant', 'UNKNOWN', 'No QC assigned.', '2026-12-11T10:10:19')")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        got = store_config(store, "t7-coolant")
        assert got is not None
        assert got["title"] == "T7 Coolant"
        assert json.loads(got["config"])["mappings"] == T7["mappings"]
        assert got["updated_by"] == "ryan"
        # From now on it is a bench like any other: its check-in lands.
        assert "t7-coolant" in br.legacy_uids()
        assert br.state_pull()["ok"]
        assert row(store, "SELECT status FROM lem_machine_status WHERE "
                          "machine_uid = 't7-coolant'")["status"] == "UNKNOWN"

    def test_adopting_it_does_not_bounce_it_back_to_labcore(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        labcore_registers(lab, "t7-coolant", T7, "2026-12-11T10:00:54")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        assert br.project() == {"queued": 0}

    def test_a_newer_bench_save_replaces_lems_copy(self, tmp_path):
        """GC 1: LEM held 2026-11-23, the bench saved 2026-12-09."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        newer = {"title": "Agilent GC 2", "source_type": "single_csv",
                 "csv_path": "C:/gc2/out.csv", "last_position": 400705,
                 "skip_ids": ["Blank"]}
        labcore_registers(lab, "gc-2", newer, "2026-12-09T17:42:48",
                          by="sam")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        got = store_config(store, "gc-2")
        assert json.loads(got["config"])["skip_ids"] == ["Blank"]
        assert (got["updated_at"], got["updated_by"]) == (
            "2026-12-09T17:42:48", "sam")
        assert br.project() == {"queued": 0}

    def test_an_older_or_equal_labcore_copy_never_replaces_lems(
            self, tmp_path):
        """A web edit LEM has not projected yet is newer than LabCore's
        copy; reading LabCore back must not revert it."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        store.sql("UPDATE lem_machine_config SET config = ?, updated_at = "
                  "'2026-12-11T09:00:00', updated_by = 'ryan' WHERE "
                  "machine_uid = 'gc-2'",
                  [json.dumps({"title": "Agilent GC 2", "edited": "on the web"})])
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        assert json.loads(store_config(store, "gc-2")["config"]) == {
            "title": "Agilent GC 2", "edited": "on the web"}

    def test_a_retired_machine_is_never_brought_back(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        bridge_for(store, lab)._ensure()
        store.sql("UPDATE lem_machine_config SET retired_at = "
                  "'2026-12-01T00:00:00' WHERE machine_uid = 'gc-2'")
        labcore_registers(lab, "gc-2", {"title": "Agilent GC 2", "x": 1},
                          "2026-12-09T17:42:48")
        br = bridge_for(store, lab)
        assert br.state_pull()["ok"]
        got = store_config(store, "gc-2")
        assert got["retired_at"] == "2026-12-01T00:00:00"
        assert "x" not in json.loads(got["config"])

    def test_it_rides_in_the_read_that_already_happens(self, tmp_path):
        """Nothing new and nothing newer: still ONE read a cycle. A new
        configuration costs one more read, once."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        br = bridge_for(store, lab)
        mark = len(lab.calls)
        assert br.state_pull()["ok"]
        assert [k for k, _s in lab.calls[mark:]] == ["read"]
        labcore_registers(lab, "t7-coolant", T7, "2026-12-11T10:00:54")
        mark = len(lab.calls)
        assert br.state_pull()["ok"]
        assert [k for k, _s in lab.calls[mark:]] == ["read", "read"]
        mark = len(lab.calls)
        assert br.state_pull()["ok"]
        assert [k for k, _s in lab.calls[mark:]] == ["read"]

    def test_a_failed_config_fetch_adopts_nothing_and_says_so(self, tmp_path):
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        labcore_registers(lab, "t7-coolant", T7, "2026-12-11T10:00:54")
        lab.fail_on("SELECT machine_uid, title, config")
        br = bridge_for(store, lab)
        out = br.state_pull()
        assert store_config(store, "t7-coolant") is None
        assert out["ok"] is False
        assert br.status()["state"]["last_error"]
        # Next cycle it is fetched.
        assert br.state_pull()["ok"]
        assert store_config(store, "t7-coolant") is not None

    def test_when_every_bench_reports_new_configs_are_still_found(
            self, tmp_path):
        """With no legacy bench there is no state read to ride in; the
        configuration dates are then asked on their own, once a minute, and
        the full configuration only for what is new."""
        import bridge
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        fresh = datetime.fromtimestamp(NOW - 30, timezone.utc).isoformat()
        v2_cursor(store, "gc-2", fresh)
        v2_cursor(store, "pac-flash-1", fresh)
        br = bridge_for(store, lab)

        def config_reads(mark):
            return sum("lem_machine_config" in s
                       for k, s in lab.calls[mark:] if k == "read")

        mark = len(lab.calls)
        br.cycle(now=NOW)
        assert config_reads(mark) == 1          # the dates; nothing is new
        labcore_registers(lab, "t7-coolant", T7, "2026-12-11T10:00:54")
        mark = len(lab.calls)
        br.cycle(now=NOW + 12)                  # inside the minute: nothing
        assert config_reads(mark) == 0
        assert store_config(store, "t7-coolant") is None
        mark = len(lab.calls)
        br.cycle(now=NOW + bridge.PULL_EVERY_S + 1)
        assert config_reads(mark) == 2          # the dates + the new one
        assert store_config(store, "t7-coolant") is not None

    def test_a_machine_deleted_in_lem_does_not_rise_from_labcores_copy(
            self, tmp_path):
        """Deleted on the web: the store loses the row at once, LabCore only
        when the projected delete lands. In between, LabCore's copy is not a
        machine LEM lacks - it is one LEM is removing."""
        lab = empty_labcore()
        store = verified_store(tmp_path, lab)
        br = bridge_for(store, lab)
        br._ensure()
        store.sql("DELETE FROM lem_machine_config WHERE machine_uid = 'gc-2'")
        assert br.state_pull()["ok"]            # not yet queued
        assert store_config(store, "gc-2") is None
        assert br.project()["queued"] == 1
        assert br.state_pull()["ok"]            # queued, not landed
        assert store_config(store, "gc-2") is None
        assert br.drain(NOW)["sent"] == 1       # landed
        assert br.state_pull()["ok"]
        assert store_config(store, "gc-2") is None
        # The bench is still running and saves itself again: that is a real
        # registration, newer than the delete, and it is adopted.
        labcore_registers(lab, "gc-2", {"title": "Agilent GC 2"},
                          "2026-12-11T10:30:00", by="bench: sam")
        assert br.state_pull()["ok"]
        assert store_config(store, "gc-2")["updated_by"] == "bench: sam"
