"""Each instrument's machine drawing (LEM v5, 2026-12-10).

Ryan wanted a drawing of each machine beside the photos, toggleable with
them ("Make it togglealbe please between the photo and the icon"), drawn
"head on, simple white icons that give the vibe of the machine". So every
module can always show a drawing, whether or not anyone has uploaded a photo:

* the drawing is chosen from who made it (the record's details), else from
  the instrument's name, else a plain one: never a blank slot;
* the drawings are white (cut through a mask), with nothing in them that
  runs, links out or carries words (the module says the words), made by
  tools/machine_icons.py.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import equipment_profile as ep

ROOT = Path(__file__).resolve().parent.parent
MACHINES = ROOT / "static" / "img" / "machines"


def prof(manufacturer="", model=""):
    return {"manufacturer": manufacturer, "model": model, "serial_number": "", "credit": ""}


@pytest.mark.parametrize("title,profile,want", [
    # the lab's own names, with no details yet
    ("Agilent GC 1", prof(), "agilent-6890"),
    ("Aquamax 3", prof(), "aquamax"),
    ("Auto Grabner", prof(), "grabner"),
    ("Mini Grabner", prof(), "grabner"),
    ("Eraspec", prof(), "eraspec"),
    ("Eraspec NIR", prof(), "eraspec-mir-nir"),
    ("Eravap", prof(), "eravap"),
    ("Multitek NS", prof(), "multitek"),
    ("PAC Flash 2", prof(), "optiflash"),
    ("OptiMPP 1", prof(), "optimpp"),
    ("Petro Oxy 1", prof(), "petrooxy"),
    ("Viscocity", prof(), "svm3001"),
    # the details, as they will be typed into the record
    ("GC 2", prof("Agilent", "6890"), "agilent-6890"),
    ("Water 1", prof("GR Scientific", "Aquamax KF Coulometric"), "aquamax"),
    ("Flash point", prof("Grabner", "MINIFLASH FP Vision"), "grabner"),
    ("Bench 4", prof("eralytics", "ERASPEC MIR+NIR"), "eraspec-mir-nir"),
    ("Sulfur", prof("PAC", "Antek MultiTek NS/S"), "multitek"),
    ("Flash", prof("PAC", "OptiFlash Small Scale"), "optiflash"),
    ("Visc", prof("Anton Paar", "SVM 3001"), "svm3001"),
    ("Oxidation", prof("Anton Paar", "PetroOxy"), "petrooxy"),
    # the details win over the name
    ("GC 3", prof("Anton Paar", "SVM 3001"), "svm3001"),
    # details that name no drawing fall back to the name
    ("OptiMPP 2", prof("PAC", ""), "optimpp"),
    # a machine with no drawing gets the plain one
    ("Pensky 1", prof(), "generic"),
    ("Karl Fischer V20", prof("Mettler Toledo", "V20"), "generic"),
    ("", None, "generic"),
])
def test_the_drawing_is_the_machine(title, profile, want):
    assert ep.machine_icon(profile, title) == want


def test_the_url_names_the_file():
    assert ep.icon_url("aquamax") == "/static/img/machines/aquamax.svg"
    assert ep.icon_url("no-such") == "/static/img/machines/generic.svg"


def test_the_files_are_the_generators_output():
    """tools/machine_icons.py makes them; a hand edit would drift from it."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("machine_icons", ROOT / "tools" / "machine_icons.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert set(mod.SPEC) == {p.stem for p in MACHINES.glob("*.svg")}
    for key, parts in mod.SPEC.items():
        assert (MACHINES / (key + ".svg")).read_text(encoding="utf-8") == mod.svg(key, parts), key


def test_every_drawing_is_a_file():
    assert {p.stem for p in MACHINES.glob("*.svg")} == set(ep.MACHINE_ICONS) | {"generic"}


@pytest.mark.parametrize("path", sorted(MACHINES.glob("*.svg")), ids=lambda p: p.stem)
def test_a_drawing_is_greys_and_nothing_else(path):
    svg = path.read_text(encoding="utf-8")
    assert svg.startswith("<svg") and 'viewBox="' in svg
    assert not re.search(r"<(script|style|text|image|foreignObject|a)\b|\bhref\s*=|\son\w+\s*=", svg, re.I)
    colours = re.findall(r"#([0-9a-fA-F]{6})\b", svg)
    assert colours, "a drawing has fills"
    for c in colours:
        assert c[0:2].lower() == c[2:4].lower() == c[4:6].lower(), (path.name, "#" + c)
    assert not re.search(r"rgba?\(|hsla?\(", svg)
