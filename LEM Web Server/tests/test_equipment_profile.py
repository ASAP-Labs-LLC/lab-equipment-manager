"""equipment_profile: who made the instrument, its model and serial number, and
its photo (LEM v5, 2026-12-10).

Ryan: "add in the equipment name manufacturer, model, serial number" and
"make it support image uploads ... so its saved server side". The text lives in
the store's `lem_equipment_profile`; the photo's bytes beside the store, its
metadata in the same row."""
import os

import pytest

from labcore_gateway import FakeLabCoreGateway

import equipment_profile as ep

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64


@pytest.fixture
def gw():
    g = FakeLabCoreGateway()
    for stmt in (ep.PROFILE_DDL,):
        assert "error" not in g.sql(stmt)
    yield g
    g.close()


@pytest.fixture
def store(gw, tmp_path):
    return ep.ProfileStore(gw, photos_root=tmp_path / "photos")


class TestTheTable:
    def test_the_ddl_is_registered_with_the_snapshot_schema(self):
        import snapshot_service
        assert ep.PROFILE_DDL in snapshot_service.SCHEMA_DDL

    def test_it_is_a_new_table_and_needs_no_migration(self):
        import snapshot_service
        assert all(t != "lem_equipment_profile" for t, _c, _s in snapshot_service.SCHEMA_MIGRATIONS)

    def test_a_store_without_the_table_reads_as_no_profiles(self, tmp_path):
        g = FakeLabCoreGateway()
        try:
            s = ep.ProfileStore(g, photos_root=tmp_path)
            assert s.all() == {}
            assert s.public("m1") == {"profile": ep.empty_profile(), "photo": None}
        finally:
            g.close()


class TestDetails:
    def test_saved_details_read_back_trimmed(self, store):
        store.save_details("m1", manufacturer="  Agilent ", model="6890 ",
                           serial_number=" US1234 ", who="ryan")
        p = store.public("m1")["profile"]
        assert p["manufacturer"] == "Agilent"
        assert p["model"] == "6890"
        assert p["serial_number"] == "US1234"

    def test_a_blank_field_is_stored_blank_not_none(self, store):
        store.save_details("m1", manufacturer="PAC", model="", serial_number=None, who="ryan")
        p = store.public("m1")["profile"]
        assert p == dict(ep.empty_profile(), manufacturer="PAC")

    def test_an_unknown_instrument_has_an_empty_profile(self, store):
        assert store.public("nobody") == {"profile": ep.empty_profile(), "photo": None}

    @pytest.mark.parametrize("field", ["manufacturer", "model", "serial_number"])
    def test_a_field_over_80_characters_is_refused_by_name(self, store, field):
        kw = {"manufacturer": "", "model": "", "serial_number": ""}
        kw[field] = "x" * 81
        with pytest.raises(ep.ProfileRejected) as e:
            store.save_details("m1", who="ryan", **kw)
        assert e.value.field == field
        assert store.public("m1")["profile"] == ep.empty_profile()

    def test_control_characters_are_refused(self, store):
        with pytest.raises(ep.ProfileRejected):
            store.save_details("m1", manufacturer="PAC\x00", model="", serial_number="", who="ryan")

    def test_saving_details_keeps_the_photo(self, store):
        store.save_photo("m1", PNG, who="ryan")
        store.save_details("m1", manufacturer="PAC", model="OptiMPP", serial_number="", who="ryan")
        assert store.public("m1")["photo"]

    def test_who_and_when_are_recorded(self, store, gw):
        store.save_details("m1", manufacturer="PAC", model="", serial_number="", who="kaden")
        row = gw.read_sql("SELECT updated_by, updated_at FROM lem_equipment_profile "
                          "WHERE machine_uid = 'm1'")["rows"][0]
        assert row["updated_by"] == "kaden" and row["updated_at"]

    def test_the_cache_follows_a_save(self, store):
        assert store.all() == {}
        store.save_details("m1", manufacturer="PAC", model="", serial_number="", who="ryan")
        assert store.all()["m1"]["manufacturer"] == "PAC"


class TestPhoto:
    @pytest.mark.parametrize("data,ext,ctype", [(PNG, "png", "image/png"),
                                                (JPG, "jpg", "image/jpeg"),
                                                (WEBP, "webp", "image/webp")])
    def test_each_kind_is_sniffed_from_its_bytes(self, store, data, ext, ctype):
        store.save_photo("m1", data, who="ryan")
        path, content_type = store.photo_file("m1")
        assert path.suffix == "." + ext and content_type == ctype
        assert path.read_bytes() == data

    def test_a_file_that_is_not_an_image_is_refused(self, store):
        with pytest.raises(ep.ProfileRejected):
            store.save_photo("m1", b"%PDF-1.7 not a picture", who="ryan")
        assert store.photo_file("m1") is None

    def test_an_svg_is_refused(self, store):
        with pytest.raises(ep.ProfileRejected):
            store.save_photo("m1", b"<svg xmlns='http://www.w3.org/2000/svg'/>", who="ryan")

    def test_a_photo_over_the_limit_is_refused(self, store):
        with pytest.raises(ep.ProfileRejected):
            store.save_photo("m1", PNG + b"\x00" * ep.MAX_PHOTO_BYTES, who="ryan")

    def test_the_url_changes_when_the_photo_does(self, store):
        store.save_photo("m1", PNG, who="ryan")
        first = store.public("m1")["photo"]
        store.save_photo("m1", JPG, who="ryan")
        second = store.public("m1")["photo"]
        assert first.startswith("/instruments/m1/photo?v=")
        assert first != second

    def test_replacing_with_another_kind_leaves_one_file(self, store, tmp_path):
        store.save_photo("m1", PNG, who="ryan")
        store.save_photo("m1", JPG, who="ryan")
        files = sorted(p.name for p in (tmp_path / "photos").iterdir())
        assert len(files) == 1 and files[0].endswith(".jpg")

    def test_the_path_comes_from_the_uid_never_from_the_client(self, store, tmp_path):
        store.save_photo("../../evil", PNG, who="ryan")
        path, _ = store.photo_file("../../evil")
        assert path.parent == (tmp_path / "photos")
        assert ".." not in path.name

    def test_two_uids_that_slug_alike_keep_their_own_photos(self, store):
        store.save_photo("bay/1", PNG, who="ryan")
        store.save_photo("bay:1", JPG, who="ryan")
        assert store.photo_file("bay/1")[0] != store.photo_file("bay:1")[0]

    def test_the_credit_is_kept_and_shown(self, store):
        store.save_photo("m1", PNG, who="ryan", credit="Photo: someone, CC BY-SA 4.0")
        assert store.public("m1")["profile"]["credit"] == "Photo: someone, CC BY-SA 4.0"

    def test_a_new_photo_without_a_credit_clears_the_old_credit(self, store):
        store.save_photo("m1", PNG, who="ryan", credit="Photo: someone")
        store.save_photo("m1", JPG, who="ryan")
        assert store.public("m1")["profile"]["credit"] == ""

    def test_remove_takes_the_row_then_the_bytes(self, store, tmp_path):
        store.save_details("m1", manufacturer="PAC", model="", serial_number="", who="ryan")
        store.save_photo("m1", PNG, who="ryan")
        assert store.delete_photo("m1", who="ryan") is True
        assert store.public("m1")["photo"] is None
        assert store.public("m1")["profile"]["manufacturer"] == "PAC"
        assert list((tmp_path / "photos").iterdir()) == []

    def test_removing_nothing_says_so(self, store):
        assert store.delete_photo("m1", who="ryan") is False

    def test_bytes_are_written_before_the_row(self, store, monkeypatch, tmp_path):
        """A refused row write leaves no row pointing at missing bytes, and
        takes back the file it just wrote."""
        from labcore_result import LabCoreRefused

        def refuse(*_a, **_k):
            return {"error": "LabCore is busy", "busy": True}
        monkeypatch.setattr(store.gateway, "sql", refuse)
        with pytest.raises(LabCoreRefused):
            store.save_photo("m1", PNG, who="ryan")
        assert not (tmp_path / "photos").exists() or list((tmp_path / "photos").iterdir()) == []


class TestPeek:
    """The instruments payload is polled by every screen and may not read
    (test_ui_instruments counts every road in). It peeks at memory; the
    poller, the start-up warm-up and every write fill that memory."""

    def test_peek_before_anything_loaded_reads_nothing(self, gw, tmp_path):
        calls = []
        real = gw.read_sql

        def counting(*a, **k):
            calls.append(a[0][:40])
            return real(*a, **k)
        gw.read_sql = counting
        s = ep.ProfileStore(gw, photos_root=tmp_path)
        assert s.peek() == {}
        assert calls == []

    def test_load_if_cold_reads_once(self, gw, tmp_path):
        s = ep.ProfileStore(gw, photos_root=tmp_path)
        s.save_details("m1", manufacturer="PAC", model="", serial_number="", who="ryan")
        fresh = ep.ProfileStore(gw, photos_root=tmp_path)
        assert fresh.peek() == {}
        fresh.load_if_cold()
        assert fresh.peek()["m1"]["manufacturer"] == "PAC"

    def test_a_write_leaves_memory_current(self, store):
        store.save_details("m1", manufacturer="PAC", model="OptiMPP", serial_number="", who="ryan")
        assert store.peek()["m1"]["model"] == "OptiMPP"
        store.save_photo("m1", PNG, who="ryan")
        assert store.peek()["m1"]["photo_ext"] == "png"
        store.delete_photo("m1", who="ryan")
        assert store.peek()["m1"]["photo_ext"] == ""

    def test_public_from_rows_needs_no_store(self):
        rows = {"m1": {"manufacturer": "PAC", "model": "OptiMPP", "serial_number": "",
                       "photo_ext": "png", "photo_version": "abc", "photo_credit": ""}}
        got = ep.public_from("m1", rows)
        assert got["photo"] == "/instruments/m1/photo?v=abc"
        assert got["profile"]["model"] == "OptiMPP"
        assert ep.public_from("m2", rows) == {"profile": ep.empty_profile(), "photo": None}


class TestForget:
    def test_forget_takes_the_row_and_the_files(self, store, tmp_path):
        store.save_details("m1", manufacturer="PAC", model="", serial_number="", who="ryan")
        store.save_photo("m1", PNG, who="ryan")
        store.save_photo("m2", JPG, who="ryan")
        store.forget("m1")
        assert store.public("m1") == {"profile": ep.empty_profile(), "photo": None}
        assert [p.suffix for p in (tmp_path / "photos").iterdir()] == [".jpg"]


class TestReadOnly:
    def test_a_read_only_store_refuses_with_a_sentence(self, tmp_path):
        from lem_store import LocalStoreGateway
        path = str(tmp_path / "lem.db")
        rw = LocalStoreGateway(path)
        rw.sql(ep.PROFILE_DDL)
        rw.close()
        ro = LocalStoreGateway(path, read_only=True)
        try:
            s = ep.ProfileStore(ro, photos_root=tmp_path / "photos")
            with pytest.raises(ep.ProfileRejected) as e:
                s.save_details("m1", manufacturer="PAC", model="", serial_number="", who="ryan")
            assert "read-only" in str(e.value)
            assert isinstance(e.value, ep.ProfileStoreReadOnly)
            with pytest.raises(ep.ProfileRejected):
                s.save_photo("m1", PNG, who="ryan")
            assert not (tmp_path / "photos").exists()
        finally:
            ro.close()


class TestRoot:
    def test_photos_live_beside_the_store_file(self, tmp_path):
        from lem_store import LocalStoreGateway
        g = LocalStoreGateway(str(tmp_path / "store" / "lem.db"))
        try:
            assert ep.default_photos_root(g) == tmp_path / "store" / "photos"
        finally:
            g.close()
