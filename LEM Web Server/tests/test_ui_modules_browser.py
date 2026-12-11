"""The v5 modules, the Fullscreen wall and the record's photo, in a real browser.

Ryan's whiteboard (2026-12-10): every instrument is a module with its name, a
photo of the machine and QC / PM / CAL boxes; hover shows its checks as range
bars and a click keeps them open; Fullscreen is the wall and every module fits
the screen. These are things a person checks by looking, so they are checked
by measuring what the browser drew:

* Every instrument is a module, and every module has the three boxes.
* A photo sits inside its slot, whole (object-fit: contain), never cropped.
* Photos by default, Icons one click away (Ryan: "Make it togglealbe please
  between the photo and the icon", then "images default for now"): kept
  across a reload, the same on the list and on the wall, set from a TV's
  address, and Photos never leaves a slot blank.
* Hover opens the range bars, leaving closes them; a click pins them past
  the mouse leaving, and Escape lets go.
* Fullscreen fits every module on the screen at 1366x768, 1920x1080 and a 4K
  TV at 100%: nothing below the fold, nothing cut inside a module, and the
  page does not scroll. Exit puts the list back.
* /wall is the modules wall with nothing that changes the lab on it, and
  /wall?show=floor is still the floor wall (TV bookmarks).
* The record adds a photo, says its credit, and saves the four details.
* A phone gets one column and no sideways scroll.

Skipped when selenium or headless Chrome is missing. The port is
``LEM_UI_MODULES_PORT`` (default 5716); a busy port skips.
"""
from __future__ import annotations

import os
import struct
import threading
import time
import zlib

import pytest

webdriver = pytest.importorskip("selenium.webdriver")

import demo_floor  # noqa: E402
from labcore_gateway import FakeLabCoreGateway  # noqa: E402
from web_app import create_app  # noqa: E402

PORT = int(os.environ.get("LEM_UI_MODULES_PORT", "5716"))
PASSWORD = "ui-pass"


def png(w=8, h=6, rgb=(30, 90, 200)) -> bytes:
    """A real PNG (the browser must be able to draw it, not only the store
    sniff it)."""
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from werkzeug.serving import make_server
    root = tmp_path_factory.mktemp("lem-mods")
    gw = FakeLabCoreGateway()
    app = create_app(gw, secret="ui-test", admin_password=PASSWORD, documents_root=str(root / "docs"),
                     photos_root=str(root / "photos"))
    app.config["SNAPSHOTS"].ensure_schema()
    demo_floor.seed(gw, documents_root=str(root / "docs"))
    app.config["SNAPSHOTS"].refresh()
    # two photos and a profile before any page is drawn
    c = app.test_client()
    assert c.post("/api/login", json={"username": "ryan", "password": PASSWORD}).status_code == 200
    import io
    for uid in ("optimpp-1", "gc-1"):
        r = c.post("/api/ui/instruments/%s/photo" % uid, data={"photo": (io.BytesIO(png(40, 30)), uid + ".png")},
                   content_type="multipart/form-data")
        assert r.status_code == 200, r.get_data(as_text=True)
    c.post("/api/ui/instruments/gc-1/profile", json={"manufacturer": "Agilent", "model": "6890", "serial_number": ""})
    try:
        srv = make_server("127.0.0.1", PORT, app, threaded=True)
    except OSError as exc:
        pytest.skip(f"port {PORT} is busy: {exc}")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    srv.base = f"http://127.0.0.1:{PORT}"
    srv.root = root
    srv.count = len([m for m in c.get("/api/ui/instruments").get_json()["instruments"]])
    yield srv
    srv.shutdown()


@pytest.fixture(scope="module")
def drv(server):
    from selenium.webdriver.chrome.options import Options
    opts = Options()
    for arg in ("--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars"):
        opts.add_argument(arg)
    try:
        d = webdriver.Chrome(options=opts)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"headless Chrome unavailable: {exc}")
    yield d
    d.quit()


def _size(d, w, h):
    d.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
        "width": w, "height": h, "deviceScaleFactor": 1, "mobile": w < 700})


def _wait(fn, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    return fn()


def _open(d, base, path="/", size=(1440, 900), theme="dark", art="icon"):
    """`art`: the Icons / Photos choice this browser starts with (None:
    nothing saved, as on a first visit)."""
    _size(d, *size)
    d.get(base + "/help")
    d.execute_script("localStorage.setItem('lem.theme', arguments[0])", theme)
    if art is None:
        d.execute_script("localStorage.removeItem('lem.art')")
    else:
        d.execute_script("localStorage.setItem('lem.art', arguments[0])", art)
    d.get(base + path)
    assert _wait(lambda: d.execute_script("return document.querySelectorAll('.mod, .pill').length")), "no module drew"


def _sign_in(d, base):
    d.get(base + "/help")
    status = d.execute_script(
        "return fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({username:'ryan',password:arguments[0]})}).then(r=>r.status)", PASSWORD)
    assert status == 200


def test_every_instrument_is_a_module_with_qc_pm_and_cal(drv, server):
    _open(drv, server.base)
    got = drv.execute_script("""
        return [...document.querySelectorAll('#inst-cards .mod')].map(m => ({
            uid: m.dataset.uid,
            boxes: [...m.querySelectorAll('.mod-box dt')].map(e => e.textContent),
            words: [...m.querySelectorAll('.mod-box dd')].map(e => e.textContent.trim()),
            pill: m.querySelector('.mod-pill').textContent.trim()}));""")
    assert len(got) == server.count, got
    for m in got:
        assert m["boxes"] == ["QC", "PM", "CAL"], m
        assert all(m["words"]), m
        assert m["pill"], m
    gc = next(m for m in got if m["uid"] == "gc-1")
    make = drv.execute_script("return document.querySelector('.mod[data-uid=\"gc-1\"] .mod-make').textContent")
    assert "Agilent 6890" in make and "No serial number yet" in make, make


@pytest.mark.parametrize("art", ["photo", "icon"])
def test_a_photo_sits_whole_in_its_slot(drv, server, art):
    """The photo (Photos) and the drawing (Icons) alike."""
    _open(drv, server.base, art=art)
    got = _wait(lambda: drv.execute_script("""
        const m = document.querySelector('.mod[data-uid="optimpp-1"]');
        const img = m.querySelector('.mod-photo img'), box = m.querySelector('.mod-photo');
        if (!img || !img.complete || !img.naturalWidth) return null;
        const isPhoto = img.getAttribute('src').startsWith('/instruments/optimpp-1/photo?v=');
        if (isPhoto !== (arguments[0] === 'photo')) return null;
        const a = img.getBoundingClientRect(), b = box.getBoundingClientRect();
        return {fit: getComputedStyle(img).objectFit, inside: a.left >= b.left - .5 && a.right <= b.right + .5
                && a.top >= b.top - .5 && a.bottom <= b.bottom + .5,
                border: getComputedStyle(box).borderStyle};""", art))
    assert got, "the picture never loaded"
    assert got["fit"] == "contain" and got["inside"], got
    assert got["border"] in ("none", ""), "the photo sits straight on the card, no box: %r" % got


PICS = """
const out = {};
for (const m of document.querySelectorAll(arguments[0] + ' .mod')) {
  const img = m.querySelector('.mod-photo img');
  out[m.dataset.uid] = img ? img.getAttribute('src') : null;
}
return out;"""
CHOSEN = """return [...document.querySelectorAll('#' + arguments[0] + ' [data-art]')]
  .filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.textContent.trim());"""


def _photos_where_uploaded(pics):
    """Photos: the two uploaded photos, and every other slot its drawing."""
    return bool(pics) and ((pics.get("gc-1") or "").startswith("/instruments/gc-1/photo?v=")
            and (pics.get("optimpp-1") or "").startswith("/instruments/optimpp-1/photo?v=")
            and all(src and src.startswith("/static/img/machines/")
                    for uid, src in pics.items() if uid not in ("gc-1", "optimpp-1")))


def _all_drawings(pics):
    return bool(pics) and all(src and src.startswith("/static/img/machines/") and src.endswith(".svg")
                              for src in pics.values())


def test_photos_by_default_and_icons_one_click_away(drv, server):
    """Ryan, 2026-12-11, shipping v5.0.0: "images default for now". Photos
    first; a machine with no photo shows its drawing, never a blank slot."""
    from selenium.webdriver.common.by import By
    _open(drv, server.base, art=None)
    pics = drv.execute_script(PICS, "#inst-cards")
    assert len(pics) == server.count
    assert _photos_where_uploaded(pics), pics
    assert pics["pensky-1"] == "/static/img/machines/generic.svg", "no photo: its drawing"
    assert drv.execute_script(CHOSEN, "art-switch") == ["Photos"]
    # every picture is drawn (a missing file would be a broken image)
    assert _wait(lambda: drv.execute_script(
        "return [...document.querySelectorAll('#inst-cards .mod-photo img')]"
        ".every(i => i.complete && i.naturalWidth > 0)")), "a picture did not load"

    drv.find_element(By.CSS_SELECTOR, '#art-switch [data-art="icon"]').click()
    assert _wait(lambda: _all_drawings(drv.execute_script(PICS, "#inst-cards"))), \
        drv.execute_script(PICS, "#inst-cards")
    pics = drv.execute_script(PICS, "#inst-cards")
    assert pics["gc-1"] == "/static/img/machines/agilent-6890.svg", "the drawing is the machine"
    assert pics["optimpp-1"] == "/static/img/machines/optimpp.svg"
    assert drv.execute_script(CHOSEN, "art-switch") == ["Icons"]

    # kept across a reload, as the theme is
    drv.refresh()
    assert _wait(lambda: drv.execute_script("return document.querySelectorAll('#inst-cards .mod').length"))
    assert _all_drawings(drv.execute_script(PICS, "#inst-cards"))
    assert drv.execute_script(CHOSEN, "art-switch") == ["Icons"]

    # the Fullscreen wall shows the same choice, and its own switch changes both
    drv.find_element(By.ID, "fs-open").click()
    assert _wait(lambda: _all_drawings(drv.execute_script(PICS, "#wm-grid")))
    assert drv.execute_script(CHOSEN, "wall-art-switch") == ["Icons"]
    drv.find_element(By.CSS_SELECTOR, '#wall-art-switch [data-art="photo"]').click()
    assert _wait(lambda: _photos_where_uploaded(drv.execute_script(PICS, "#wm-grid")))
    drv.find_element(By.ID, "wm-exit").click()
    assert _wait(lambda: _photos_where_uploaded(drv.execute_script(PICS, "#inst-cards")))
    assert drv.execute_script(CHOSEN, "art-switch") == ["Photos"]


def test_the_switch_works_from_the_keyboard(drv, server):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    _open(drv, server.base, art="icon")
    icons = drv.find_element(By.CSS_SELECTOR, '#art-switch [data-art="icon"]')
    drv.execute_script("arguments[0].focus()", icons)
    icons.send_keys(Keys.ARROW_RIGHT)
    assert _wait(lambda: drv.execute_script(CHOSEN, "art-switch") == ["Photos"])
    assert drv.execute_script("return document.activeElement.dataset.art") == "photo"
    assert _wait(lambda: _photos_where_uploaded(drv.execute_script(PICS, "#inst-cards")))


def test_a_tv_is_set_from_its_address(drv, server):
    """A wall has no mouse: /wall?art=icon sets it, and it stays set."""
    _open(drv, server.base, "/wall?art=icon", size=(1920, 1080), art=None)
    assert _wait(lambda: _all_drawings(drv.execute_script(PICS, "#wm-grid")))
    assert drv.execute_script("return localStorage.getItem('lem.art')") == "icon"
    drv.get(server.base + "/wall")
    assert _wait(lambda: _all_drawings(drv.execute_script(PICS, "#wm-grid")))
    drv.get(server.base + "/wall?art=photo")
    assert _wait(lambda: _photos_where_uploaded(drv.execute_script(PICS, "#wm-grid")))


def test_the_maintenance_table_has_no_switch(drv, server):
    _open(drv, server.base)
    drv.get(server.base + "/?filter=maintenance")
    assert _wait(lambda: drv.execute_script(
        "return document.querySelectorAll('#inst-rows .irow').length > 0"
        " && document.getElementById('art-switch').hidden"))


def test_hover_opens_the_range_bars_and_a_click_keeps_them(drv, server):
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    _open(drv, server.base)
    mod = drv.find_element(By.CSS_SELECTOR, '.mod[data-uid="optimpp-1"] .mod-body')
    away = drv.find_element(By.CSS_SELECTOR, '.topbar')
    shown = "const c=document.querySelector('.checkcard'); return !!(c && !c.hidden);"
    ActionChains(drv).move_to_element(mod).perform()
    assert _wait(lambda: drv.execute_script(shown)), "hover did not open the checks"
    bars = drv.execute_script("""const c = document.querySelector('.checkcard');
        return {rows: c.querySelectorAll('.cc-row').length, results: [...c.querySelectorAll('.cc-result')].map(e => e.className)};""")
    assert bars["rows"] >= 1 and any("t-" in c for c in bars["results"]), bars
    ActionChains(drv).move_to_element(away).perform()
    assert _wait(lambda: not drv.execute_script(shown)), "leaving did not close it"
    ActionChains(drv).move_to_element(mod).click().perform()
    ActionChains(drv).move_to_element(away).perform()
    time.sleep(0.6)
    assert drv.execute_script(shown), "a click keeps the checks open after the mouse leaves"
    drv.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
    assert _wait(lambda: not drv.execute_script(shown)), "Escape lets go of a pinned card"


FIT = """
    const view = document.querySelector('#view-modules');
    const mods = [...view.querySelectorAll('.mod')];
    return {open: !view.hidden, n: mods.length, vw: innerWidth, vh: innerHeight,
            below: mods.filter(m => m.getBoundingClientRect().bottom > innerHeight + .5).map(m => m.dataset.uid),
            right: mods.filter(m => m.getBoundingClientRect().right > innerWidth + .5).map(m => m.dataset.uid),
            cut: mods.filter(m => m.scrollHeight > m.clientHeight + 1 || m.scrollWidth > m.clientWidth + 1).map(m => m.dataset.uid),
            scrolls: document.scrollingElement.scrollHeight > innerHeight + 1 && getComputedStyle(document.body).overflow !== 'hidden',
            head: view.querySelector('.wm-head').getBoundingClientRect().height};"""


@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080), (3840, 2160)], ids=lambda s: "%dx%d" % s)
def test_fullscreen_fits_every_module_on_the_screen(drv, server, size):
    from selenium.webdriver.common.by import By
    _open(drv, server.base, size=size)
    drv.find_element(By.ID, "fs-open").click()
    got = _wait(lambda: (lambda g: g if g["open"] and g["n"] else None)(drv.execute_script(FIT)))
    assert got["n"] == server.count, got
    assert got["below"] == [] and got["right"] == [], got
    assert got["cut"] == [], got
    assert not got["scrolls"], got
    # one line of header, not two (it halved every module at 1366)
    assert got["head"] < size[1] * 0.12, got
    drv.find_element(By.ID, "wm-exit").click()
    assert _wait(lambda: drv.execute_script("return document.querySelector('#view-modules').hidden")), "Exit closes it"


def test_the_wall_is_the_modules_and_changes_nothing(drv, server):
    _size(drv, 1920, 1080)
    drv.get(server.base + "/wall")
    assert _wait(lambda: drv.execute_script(
        "return document.querySelectorAll('[data-testid=wall-modules-view] .mod').length")) == server.count
    gated = drv.execute_script("return document.querySelectorAll('[data-gated], form, [data-act]').length")
    assert gated == 0
    got = drv.execute_script(FIT)
    assert got["below"] == [] and got["cut"] == [], got
    # the photo's credit is not needed on the wall's module, but its count
    # words are readable: the word takes its pill's ink
    ink = drv.execute_script("""return [...document.querySelectorAll('.wm-counts li.s-ok_but, .wm-counts li.s-ok')]
        .map(li => [getComputedStyle(li).color, getComputedStyle(li.querySelector('.wc-w')).color]);""")
    assert ink and all(a == b for a, b in ink), ink
    drv.get(server.base + "/wall?show=floor")
    assert _wait(lambda: drv.execute_script("return !!document.querySelector('[data-view=floor]')"))
    assert not drv.execute_script("return !!document.querySelector('[data-testid=wall-modules-view]')")


def test_a_phone_gets_one_column_and_no_sideways_scroll(drv, server):
    _open(drv, server.base, size=(390, 844))
    got = drv.execute_script("""
        const xs = new Set([...document.querySelectorAll('#inst-cards .mod')].map(m => Math.round(m.getBoundingClientRect().left)));
        return {cols: xs.size, wide: document.scrollingElement.scrollWidth > innerWidth + 1};""")
    assert got == {"cols": 1, "wide": False}, got
    # the page's own name is not cut to "Instru…" by the Fullscreen button;
    # on a phone the button is its icon, and still says what it is
    bar = drv.execute_script("""const t = document.querySelector('.bar-title'), b = document.getElementById('fs-open');
        return {cut: t.scrollWidth > t.clientWidth + 1, name: b.getAttribute('aria-label') || b.textContent.trim(),
                shown: b.getBoundingClientRect().width > 0};""")
    assert bar == {"cut": False, "name": "Fullscreen", "shown": True}, bar


def test_the_record_adds_a_photo_and_saves_the_details(drv, server, tmp_path):
    from selenium.webdriver.common.by import By
    _size(drv, 1440, 1000)
    _sign_in(drv, server.base)
    drv.get(server.base + "/instruments/pensky-1")
    assert _wait(lambda: drv.execute_script("return !!document.getElementById('rec-equip').children.length"))
    assert drv.find_element(By.ID, "photo-open").text == "Add a photo…"
    assert "Not recorded" in drv.find_element(By.ID, "rec-equip").text
    f = tmp_path / "pensky.png"
    f.write_bytes(png(20, 20, (200, 40, 40)))
    drv.find_element(By.ID, "photo-open").click()
    assert _wait(lambda: drv.execute_script("return document.getElementById('photo-sheet').open"))
    drv.find_element(By.ID, "photo-file").send_keys(str(f))
    drv.find_element(By.ID, "photo-credit").send_keys("Photo: the lab")
    drv.find_element(By.ID, "photo-go").click()
    assert _wait(lambda: drv.execute_script(
        "const i=document.querySelector('#rec-photo img'); return !!(i && i.complete && i.naturalWidth)")), "the photo did not show"
    assert drv.find_element(By.ID, "rec-credit").text == "Photo: the lab"
    assert drv.find_element(By.ID, "photo-open").text == "Replace photo…"
    assert drv.find_element(By.ID, "photo-remove").is_displayed()
    drv.find_element(By.ID, "details-open").click()
    assert _wait(lambda: drv.execute_script("return document.getElementById('details-sheet').open"))
    drv.find_element(By.ID, "details-make").send_keys("Koehler")
    drv.find_element(By.ID, "details-serial").send_keys("SN-42")
    drv.find_element(By.ID, "details-go").click()
    assert _wait(lambda: "SN-42" in drv.find_element(By.ID, "rec-equip").text)
    row = drv.find_element(By.ID, "rec-equip").text
    assert "Koehler" in row and "Not recorded" in row, row       # the model was left blank
    # the module on the list has them too
    drv.get(server.base + "/")
    assert _wait(lambda: drv.execute_script(
        "const m=document.querySelector('.mod[data-uid=\"pensky-1\"]'); return !!(m && m.querySelector('.mod-photo img'))"))
    assert "S/N SN-42" in drv.execute_script(
        "return document.querySelector('.mod[data-uid=\"pensky-1\"] .mod-make').textContent")


def test_a_photo_the_store_would_refuse_is_refused_before_sending(drv, server, tmp_path):
    from selenium.webdriver.common.by import By
    _size(drv, 1440, 1000)
    _sign_in(drv, server.base)
    drv.get(server.base + "/instruments/cetane-calc")
    assert _wait(lambda: drv.execute_script("return !!document.getElementById('rec-equip').children.length"))
    f = tmp_path / "plate.heic"
    f.write_bytes(b"not a photo LEM can show")
    drv.find_element(By.ID, "photo-open").click()
    assert _wait(lambda: drv.execute_script("return document.getElementById('photo-sheet').open"))
    drv.find_element(By.ID, "photo-file").send_keys(str(f))
    drv.find_element(By.ID, "photo-go").click()
    err = _wait(lambda: drv.find_element(By.ID, "photo-err").text)
    assert "PNG, JPEG or WebP" in err
    assert drv.execute_script("return document.getElementById('photo-sheet').open"), "the sheet stays open"


# ── v5.0.1 (Ryan, 2026-12-11, on live v5.0.0) ────────────────────────────

PILLS = """
const rows = [...document.querySelectorAll('#inst-cards .pill')];
return rows.map(p => {
  const r = p.getBoundingClientRect(), st = p.querySelector('.pill-state').getBoundingClientRect(),
        nm = p.querySelector('.pill-name').getBoundingClientRect();
  const boxes = [...p.querySelectorAll('.pill-box')];
  return {uid: p.dataset.uid, href: p.getAttribute('href'), h: r.height, tag: p.tagName,
          label: p.getAttribute('aria-label'), boxes: boxes.map(b => b.textContent),
          stateLeftOfName: st.right <= nm.left + 0.5,
          inline: [st, nm, ...boxes.map(b => b.getBoundingClientRect())].every(b => b.top >= r.top - 0.5 && b.bottom <= r.bottom + 0.5),
          nameFits: p.querySelector('.pill-name').scrollWidth <= p.querySelector('.pill-name').clientWidth + 0.5
                    || p.getAttribute('aria-label').startsWith(p.querySelector('.pill-name').textContent),
          inside: [...p.children].every(c => { const b = c.getBoundingClientRect(); return b.left >= r.left - 0.5 && b.right <= r.right + 0.5; })};
});
"""


@pytest.mark.parametrize("size", [(1440, 900), (820, 1180), (390, 844)], ids=lambda s: "%dx%d" % s)
def test_compact_is_a_flight_list_of_pills(drv, server, size):
    """Ryan, 2026-12-11: "make 3 modes, List - as is rn, list compact (which
    would be the simple pill), then floor map". A pill a machine: its state
    on the left of its name, QC PM CAL inline after it, one line, a link."""
    _open(drv, server.base, "/?view=compact", size=size, art=None)
    assert _wait(lambda: drv.execute_script("return document.querySelectorAll('#inst-cards .pill').length")) == server.count
    pills = drv.execute_script(PILLS)
    for p in pills:
        assert p["tag"] == "A" and p["href"].startswith("/instruments/"), p
        assert p["boxes"] == ["QC", "PM", "CAL"], p
        assert p["stateLeftOfName"] and p["inline"] and p["inside"] and p["nameFits"], p
        assert p["h"] <= (56 if size[0] < 1100 else 44), p          # compact: one line, a finger's height on a tablet
        assert p["label"].split(", ")[0] and "QC " in p["label"], p
    # the page says which view it is, and has no pictures to switch
    assert drv.execute_script("return document.querySelector('[data-testid=view-compact]').getAttribute('aria-current')") == "page"
    assert drv.execute_script("return document.getElementById('art-switch').hidden") is True
    assert drv.execute_script("return document.querySelectorAll('#inst-cards .mod').length") == 0
    assert drv.execute_script("return document.documentElement.scrollWidth - innerWidth") <= 0


def test_compact_keeps_itself_across_a_chip_and_list_stays_modules(drv, server):
    from selenium.webdriver.common.by import By
    _open(drv, server.base, "/?view=compact", art=None)
    assert _wait(lambda: drv.execute_script("return document.querySelectorAll('#inst-cards .pill').length"))
    chip = drv.find_elements(By.CSS_SELECTOR, "#inst-chips button, #inst-chips a")[1]
    chip.click()
    assert _wait(lambda: "view=compact" in drv.current_url), drv.current_url
    assert drv.execute_script("return document.querySelectorAll('#inst-cards .mod').length") == 0
    drv.find_element(By.CSS_SELECTOR, "[data-testid=view-list]").click()
    assert _wait(lambda: drv.execute_script("return document.querySelectorAll('#inst-cards .mod').length") == server.count)
    assert drv.execute_script("return document.querySelectorAll('#inst-cards .pill').length") == 0


NOTE = """
const astm = n => 'ASTM D2887/D86 - Distillation in Petroleum Products, ' + n;
const names = ['IBP', '10% Recovery', '50% Recovery', '90% Recovery', 'FBP'];
const r = {uid: 'x-1', title: 'Agilent GC 1', href: '/instruments/x-1',
  readiness: {state: 'ok_but', word: 'Attention', detail: 'QC due on ' + names.map(astm).join(', ')},
  checks: names.map(n => ({name: n.split(' ')[0], test: astm(n), word: 'QC due', key: 'due'})),
  boxes: [{label: 'QC', word: 'Due', tone: 'warn'}, {label: 'PM', word: 'Not set', tone: 'none'}, {label: 'CAL', word: 'Not set', tone: 'none'}],
  profile: {}, bench: {}, last_qc: {}};
const el = LEMModules.moduleEl(r, {hover: false});
document.querySelector('#inst-cards .mgrid').prepend(el);
const n = el.querySelector('.mod-note'), lh = parseFloat(getComputedStyle(n).lineHeight);
return {text: n.textContent, title: n.title, lines: Math.round(n.getBoundingClientRect().height / lh)};
"""


def test_the_qc_note_is_short_and_never_more_than_two_lines(drv, server):
    """Ryan, 2026-12-11: "the QC due text is massive". GC 1's note named its
    five D2887 checks by their full ASTM titles."""
    _open(drv, server.base)
    assert _wait(lambda: drv.execute_script("return document.querySelectorAll('#inst-cards .mod').length"))
    got = drv.execute_script(NOTE)
    assert got["text"] == "QC due on 5 checks", got
    assert got["title"].startswith("QC due on ASTM D2887/D86"), got
    assert got["lines"] <= 2, got
