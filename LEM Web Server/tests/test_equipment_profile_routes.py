"""The routes for an instrument's details and photo (LEM v5, 2026-12-10).

* Reading is open (a TV wall never signs in); changing needs a person signed
  in, and every change is a config line in the machine's record.
* The photo is served with a long cache only for the URL that names its
  current version, so replacing a photo shows at once everywhere.
* Nothing is written against an instrument LEM does not know (404).
* A refused write is never a 200 (the one LabCoreRefused handler).
* The instruments payload and the record carry `profile` and `photo`, and the
  payload still reads nothing while it is polled."""
from __future__ import annotations

import io
from pathlib import Path

import pytest

import demo_floor
import refusal_shapes
from labcore_gateway import FakeLabCoreGateway
from live_presence import LivePresence
from web_app import create_app

ROOT = Path(__file__).resolve().parent.parent
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


class StubAuth:
    def login(self, u, p):
        return ("Kaden Ortiz", "tok", "") if p == "good" else (None, "", "bad")

    def logout(self, t):
        pass


class SwitchGateway(FakeLabCoreGateway):
    refusing = False

    def sql(self, sql, args=None, **kw):
        if self.refusing and sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            return refusal_shapes.current()
        return super().sql(sql, args, **kw)


@pytest.fixture
def seeded(tmp_path):
    gw = SwitchGateway()
    app = create_app(gw, authenticator=StubAuth(), secret="s",
                     documents_root=str(tmp_path / "docs"), live=LivePresence(),
                     live_token="test-token", photos_root=str(tmp_path / "photos"))
    app.config["TESTING"] = True
    app.config["SNAPSHOTS"].ensure_schema()
    demo_floor.seed(gw, documents_root=str(tmp_path / "docs"))
    app.config["SNAPSHOTS"].refresh()
    yield app, gw
    gw.close()


def signed_in(app):
    c = app.test_client()
    r = c.post("/api/login", json={"username": "kaden", "password": "good"})
    assert r.status_code == 200
    return c


def upload(c, uid, data=PNG, name="gc.png", credit=None):
    form = {"photo": (io.BytesIO(data), name)}
    if credit is not None:
        form["credit"] = credit
    return c.post("/api/ui/instruments/%s/photo" % uid, data=form,
                  content_type="multipart/form-data")


def payload_row(c, uid):
    body = c.get("/api/ui/instruments").get_json()
    return next(r for r in body["instruments"] if r["uid"] == uid)


class TestThePhoto:
    def test_signed_out_cannot_upload(self, seeded):
        app, _ = seeded
        r = upload(app.test_client(), "gc-1")
        assert r.status_code == 401
        assert payload_row(app.test_client(), "gc-1")["photo"] is None

    def test_upload_then_every_page_has_it(self, seeded):
        app, _ = seeded
        c = signed_in(app)
        r = upload(c, "gc-1", credit="Photo: NSEasternShoreChemist, CC BY-SA 4.0")
        assert r.status_code == 200, r.get_data(as_text=True)
        url = r.get_json()["photo"]
        assert url.startswith("/instruments/gc-1/photo?v=")
        anon = app.test_client()
        assert payload_row(anon, "gc-1")["photo"] == url
        rec = anon.get("/api/ui/instruments/gc-1").get_json()
        assert rec["photo"] == url
        assert rec["profile"]["credit"] == "Photo: NSEasternShoreChemist, CC BY-SA 4.0"

    def test_the_photo_is_served_to_anyone_with_its_type(self, seeded):
        app, _ = seeded
        url = upload(signed_in(app), "gc-1").get_json()["photo"]
        r = app.test_client().get(url)
        assert r.status_code == 200
        assert r.mimetype == "image/png"
        assert r.get_data() == PNG
        assert r.headers.get("X-Content-Type-Options") == "nosniff"

    def test_the_versioned_url_is_cached_for_a_year(self, seeded):
        app, _ = seeded
        url = upload(signed_in(app), "gc-1").get_json()["photo"]
        cc = app.test_client().get(url).headers["Cache-Control"]
        assert "max-age=31536000" in cc and "immutable" in cc

    def test_an_old_or_missing_version_is_not_cached(self, seeded):
        app, _ = seeded
        upload(signed_in(app), "gc-1")
        for url in ("/instruments/gc-1/photo", "/instruments/gc-1/photo?v=old"):
            r = app.test_client().get(url)
            assert r.status_code == 200
            assert "no-cache" in r.headers["Cache-Control"], url

    def test_replacing_changes_the_url(self, seeded):
        app, _ = seeded
        c = signed_in(app)
        first = upload(c, "gc-1").get_json()["photo"]
        second = upload(c, "gc-1", JPG, "gc.jpg").get_json()["photo"]
        assert first != second
        assert app.test_client().get(second).mimetype == "image/jpeg"

    def test_no_photo_is_a_404(self, seeded):
        app, _ = seeded
        assert app.test_client().get("/instruments/gc-1/photo").status_code == 404

    def test_an_unknown_instrument_is_refused(self, seeded):
        app, _ = seeded
        r = upload(signed_in(app), "no-such-thing")
        assert r.status_code == 404

    def test_a_file_that_is_not_a_photo_is_refused_with_a_sentence(self, seeded):
        app, _ = seeded
        r = upload(signed_in(app), "gc-1", b"%PDF-1.7", "manual.pdf")
        assert r.status_code == 400
        assert "PNG, JPEG or WebP" in r.get_json()["error"]

    def test_no_file_is_refused(self, seeded):
        app, _ = seeded
        r = signed_in(app).post("/api/ui/instruments/gc-1/photo", data={},
                                content_type="multipart/form-data")
        assert r.status_code == 400

    def test_too_big_is_refused(self, seeded):
        app, _ = seeded
        import equipment_profile as ep
        r = upload(signed_in(app), "gc-1", PNG + b"\x00" * ep.MAX_PHOTO_BYTES)
        assert r.status_code in (400, 413)
        assert "8 MB" in r.get_json()["error"]

    def test_a_refused_write_is_not_a_200(self, seeded):
        app, gw = seeded
        c = signed_in(app)
        gw.refusing = True
        r = upload(c, "gc-1")
        assert r.status_code in (502, 503)
        gw.refusing = False
        assert payload_row(app.test_client(), "gc-1")["photo"] is None

    def test_remove(self, seeded):
        app, _ = seeded
        c = signed_in(app)
        url = upload(c, "gc-1").get_json()["photo"]
        assert app.test_client().delete("/api/ui/instruments/gc-1/photo").status_code == 401
        r = c.delete("/api/ui/instruments/gc-1/photo")
        assert r.status_code == 200 and r.get_json()["removed"] is True
        assert app.test_client().get(url).status_code == 404
        assert payload_row(app.test_client(), "gc-1")["photo"] is None

    def test_a_change_is_in_the_record(self, seeded):
        app, gw = seeded
        upload(signed_in(app), "gc-1")
        rows = gw.read_sql("SELECT test_name FROM lem_machine_log_effective "
                           "WHERE machine_uid = 'gc-1' AND kind = 'config'")["rows"]
        assert any(r["test_name"] == "photo replaced" for r in rows)


class TestTheDetails:
    def test_signed_out_cannot_save(self, seeded):
        app, _ = seeded
        r = app.test_client().post("/api/ui/instruments/gc-1/profile",
                                   json={"manufacturer": "Agilent"})
        assert r.status_code == 401

    def test_save_then_every_page_has_them(self, seeded):
        app, gw = seeded
        r = signed_in(app).post("/api/ui/instruments/gc-1/profile",
                                json={"manufacturer": " Agilent ", "model": "6890",
                                      "serial_number": "US00012345"})
        assert r.status_code == 200, r.get_data(as_text=True)
        want = {"manufacturer": "Agilent", "model": "6890", "serial_number": "US00012345",
                "credit": ""}
        assert r.get_json()["profile"] == want
        anon = app.test_client()
        assert payload_row(anon, "gc-1")["profile"] == want
        assert anon.get("/api/ui/instruments/gc-1").get_json()["profile"] == want
        rows = gw.read_sql("SELECT test_name FROM lem_machine_log_effective "
                           "WHERE machine_uid = 'gc-1' AND kind = 'config'")["rows"]
        assert any(r["test_name"] == "equipment details changed" for r in rows)

    def test_too_long_names_the_field(self, seeded):
        app, _ = seeded
        r = signed_in(app).post("/api/ui/instruments/gc-1/profile",
                                json={"manufacturer": "", "model": "x" * 81,
                                      "serial_number": ""})
        assert r.status_code == 400
        assert r.get_json()["field"] == "model"

    def test_an_unknown_instrument_is_refused(self, seeded):
        app, _ = seeded
        r = signed_in(app).post("/api/ui/instruments/nope/profile",
                                json={"manufacturer": "PAC"})
        assert r.status_code == 404

    def test_not_json_is_refused(self, seeded):
        app, _ = seeded
        r = signed_in(app).post("/api/ui/instruments/gc-1/profile", data="x",
                                content_type="text/plain")
        assert r.status_code == 400


class TestThePayload:
    def test_every_row_has_a_profile_and_a_photo_key(self, seeded):
        app, _ = seeded
        body = app.test_client().get("/api/ui/instruments").get_json()
        for r in body["instruments"]:
            assert set(r["profile"]) == {"manufacturer", "model", "serial_number", "credit"}
            assert "photo" in r

    def test_every_row_has_its_machine_drawing(self, seeded):
        """The drawing a module shows when it shows no photo (Icons, the
        default; Photos with no photo uploaded): always a file that exists."""
        app, _ = seeded
        body = app.test_client().get("/api/ui/instruments").get_json()
        for r in body["instruments"]:
            assert r["icon"].startswith("/static/img/machines/") and r["icon"].endswith(".svg"), r["icon"]
            assert (ROOT / r["icon"].lstrip("/")).is_file(), r["icon"]
        got = app.test_client().get(body["instruments"][0]["icon"])
        assert got.status_code == 200 and got.mimetype == "image/svg+xml"

    def test_the_details_choose_the_drawing(self, seeded):
        app, _ = seeded
        c = signed_in(app)
        r = c.post("/api/ui/instruments/gc-1/profile",
                   json={"manufacturer": "Anton Paar", "model": "SVM 3001", "serial_number": ""})
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json()["icon"] == "/static/img/machines/svm3001.svg"
        anon = app.test_client()
        assert payload_row(anon, "gc-1")["icon"] == "/static/img/machines/svm3001.svg"
        assert anon.get("/api/ui/instruments/gc-1").get_json()["icon"] == "/static/img/machines/svm3001.svg"

    def test_removing_the_instrument_takes_its_profile_and_photo(self, seeded, tmp_path):
        app, gw = seeded
        c = signed_in(app)
        upload(c, "gc-1")
        c.post("/api/ui/instruments/gc-1/profile", json={"manufacturer": "Agilent"})
        store = app.config["PROFILE_STORE"]
        store.forget("gc-1")
        assert store.public("gc-1") == {"profile": {"manufacturer": "", "model": "",
                                                    "serial_number": "", "credit": ""},
                                        "photo": None}
        assert list((tmp_path / "photos").iterdir()) == []


class TestTheQcPage:
    """QC › Checks shows each instrument's photo beside its name (spec §5),
    from the same in-memory profiles: its poll still reads nothing."""

    def test_each_row_carries_its_instruments_photo(self, seeded):
        app, _ = seeded
        url = upload(signed_in(app), "gc-1").get_json()["photo"]
        body = app.test_client().get("/api/ui/quality").get_json()
        rows = body["rows"]
        assert rows, "the demo floor has QC rows"
        for r in rows:
            assert "photo" in r
            assert r["photo"] == (url if r["uid"] == "gc-1" else None)
            assert r["icon"].startswith("/static/img/machines/"), r
