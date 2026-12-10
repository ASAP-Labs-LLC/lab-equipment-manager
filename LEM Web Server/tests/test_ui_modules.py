"""The module's three boxes: QC, PM and CAL (LEM v5, 2026-12-10).

Ryan's whiteboard: every instrument is a module with QC / PM / CAL boxes. The
words and tones are decided HERE, server side, from the same tiles the record
draws, so the list, the wall and the record cannot disagree about a box.

Tones are the solid fills Ryan asked for ("it fades into the background"):
good (green), warn (yellow), bad (red), muted (grey, a stopped bench) and none
(dashed, nothing set up)."""
from test_ui_instruments import build, lapsed, machine, row, spec, task


def boxes(m, overrides=None):
    return {b["key"]: b for b in row(build([m], overrides=overrides),
                                     m["machine_uid"])["boxes"]}


def words(m, overrides=None):
    return {k: (b["word"], b["tone"]) for k, b in boxes(m, overrides).items()}


class TestTheQcBox:
    def test_in_spec_is_green(self):
        assert words(machine("a", specs=[spec("X", True)]))["qc"] == ("In spec", "good")

    def test_out_of_spec_is_red(self):
        assert words(machine("a", specs=[spec("X", False), spec("Y", True)]))["qc"] == (
            "Out of spec", "bad")

    def test_a_lapsed_check_is_due(self):
        assert words(machine("a", specs=[lapsed("X")]))["qc"] == ("Due", "warn")

    def test_never_run_on_a_running_bench_has_no_verdict(self):
        assert words(machine("a", specs=[spec("X", None)]))["qc"] == ("No verdict", "warn")

    def test_never_run_on_a_stopped_bench_is_paused(self):
        m = machine("a", specs=[spec("X", None)], running=False, module_state="stopped")
        assert words(m)["qc"] == ("Paused", "muted")

    def test_nothing_assigned_is_none_set(self):
        assert words(machine("a"))["qc"] == ("None set", "none")

    def test_the_box_says_what_the_record_tile_says(self):
        """Its detail is the QC tile's, so hovering the box tells the same
        story the record does."""
        m = machine("a", specs=[spec("X", False), spec("Y", True)])
        r = row(build([m]), "a")
        tile = next(t for t in r["readiness"]["tiles"] if t["key"] == "qc")
        assert boxes(m)["qc"]["detail"] == tile["detail"]


class TestThePmAndCalBoxes:
    def test_no_task_is_not_set(self):
        w = words(machine("a", specs=[spec("X", True)]))
        assert w["pm"] == ("Not set", "none") and w["cal"] == ("Not set", "none")

    def test_each_box_reads_only_its_own_kind(self):
        m = machine("a", maint=[task("pm", "RED", "Monthly PM")])
        w = words(m)
        assert w["pm"] == ("Overdue", "warn")
        assert w["cal"] == ("Not set", "none")

    def test_due_soon(self):
        assert words(machine("a", maint=[task("calibration", "YELLOW")]))["cal"] == (
            "Due soon", "warn")

    def test_on_schedule_says_the_day(self):
        t = dict(task("pm", "GREEN", "Monthly PM"), next_due="2026-10-24")
        assert words(machine("a", maint=[t]))["pm"] == ("Due 24 Oct", "good")

    def test_the_worst_task_of_a_kind_wins(self):
        ts = [dict(task("pm", "GREEN"), uid="p1", next_due="2026-10-24"),
              dict(task("pm", "RED"), uid="p2", name="Weekly PM")]
        assert words(machine("a", maint=ts))["pm"] == ("Overdue", "warn")

    def test_the_detail_names_the_task(self):
        m = machine("a", maint=[task("pm", "RED", "Monthly PM")])
        assert "Monthly PM" in boxes(m)["pm"]["detail"]


class TestTheShape:
    def test_three_boxes_in_the_whiteboard_order(self):
        r = row(build([machine("a")]), "a")
        assert [b["key"] for b in r["boxes"]] == ["qc", "pm", "cal"]
        assert [b["label"] for b in r["boxes"]] == ["QC", "PM", "CAL"]

    def test_every_tone_is_one_the_css_knows(self):
        ms = [machine("a", specs=[spec("X", False)]), machine("b"),
              machine("c", maint=[task("pm", "YELLOW")]),
              machine("d", specs=[spec("X", None)], running=False, module_state="stopped")]
        p = build(ms)
        tones = {b["tone"] for r in p["instruments"] for b in r["boxes"]}
        assert tones <= {"good", "warn", "bad", "muted", "none"}
