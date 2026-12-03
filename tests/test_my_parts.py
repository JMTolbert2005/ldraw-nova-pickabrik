"""my-parts inventory and building instructions (standard-library parts only)."""
import io
import json
import urllib.parse
from pathlib import Path

import pytest

from ldraw_tools import instructions, owned

SETS = {
    "1234-1": dict(name="Little House", parts=[
        dict(part=dict(part_num="3001", name="Brick 2 x 4", external_ids=dict(LDraw=["3001"])),
             color=dict(id=4, name="Red", rgb="C91A09", external_ids=dict(LDraw=dict(ext_ids=[4]))), quantity=6, is_spare=False),
        dict(part=dict(part_num="3023", name="Plate 1 x 2", external_ids={}),
             color=dict(id=71, name="Light Bluish Gray", rgb="A0A5A9", external_ids=dict(LDraw=dict(ext_ids=[71]))), quantity=3, is_spare=True),
        dict(part=dict(part_num="sticker1", name="Sticker Sheet", external_ids={}),
             color=dict(id=9999, name="[No Color]", rgb="05131D", external_ids={}), quantity=1, is_spare=False),
    ]),
    "5678-1": dict(name="Red Car", parts=[
        dict(part=dict(part_num="3001", name="Brick 2 x 4", external_ids=dict(LDraw=["3001"])),
             color=dict(id=4, name="Red", rgb="C91A09", external_ids=dict(LDraw=dict(ext_ids=[4]))), quantity=2, is_spare=False),
    ]),
}


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener(request, timeout):
    assert request.get_header("Authorization") == "key test-key"
    path = urllib.parse.urlparse(request.full_url).path
    number = path.split("/sets/")[1].split("/")[0]
    if number not in SETS:
        raise owned.urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
    if path.endswith("/parts/"):
        return Response(json.dumps(dict(results=SETS[number]["parts"], next=None)).encode())
    return Response(json.dumps(dict(set_num=number, name=SETS[number]["name"])).encode())


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "ldraw"
    (root / "parts").mkdir(parents=True)
    for code in ("3001", "3023"):
        (root / "parts" / f"{code}.dat").write_text("0 part\n")
    return root


@pytest.fixture
def inventory(tmp_path, library, monkeypatch):
    monkeypatch.setattr(owned.time, "sleep", lambda s: None)
    path = tmp_path / "my-parts.json"
    owned.import_sets(["1234", "5678-1"], key="test-key", path=path, library=library, opener=opener)
    return path


def test_import_maps_parts_colours_and_counts(inventory):
    data = owned.load(inventory)
    counts = owned.owned_counts(data)
    assert counts[("3001", 4)] == 8 and counts[("3023", 71)] == 3
    assert [u["rebrickable_part"] for u in data["unmapped"]] == ["sticker1"]
    assert [s["set_num"] for s in data["sets"]] == ["1234-1", "5678-1"]


def test_reimport_is_skipped_and_copies_multiply(inventory, library):
    report = owned.import_sets(["1234-1"], key="test-key", path=inventory, library=library, opener=opener)
    assert "skipped" in report["imported"][0] and report["pieces"] == 11
    report = owned.import_sets(["1234"], key="test-key", path=inventory, library=library, opener=opener,
                               replace=True, copies=2)
    assert owned.owned_counts(owned.load(inventory))[("3001", 4)] == 12


def test_missing_key_and_unknown_set(tmp_path, monkeypatch):
    monkeypatch.delenv("REBRICKABLE_API_KEY", raising=False)
    with pytest.raises(ValueError, match="REBRICKABLE_API_KEY"):
        owned.import_sets(["1234"], path=tmp_path / "x.json")
    monkeypatch.setattr(owned.time, "sleep", lambda s: None)
    with pytest.raises(ValueError, match="no set 9999-1"):
        owned.import_sets(["9999"], key="test-key", path=tmp_path / "x.json", opener=opener)


def test_compare_reports_shortages_with_owned_colours(inventory):
    data = owned.load(inventory)
    result = owned.compare([("3001.dat", 4, 9), ("3001.dat", 1, 1), ("3023.dat", 71, 2), ("3005.dat", 4, 1)], data)
    assert not result["fits"]
    short = {(s["part"], s.get("colour")): s for s in result["shortages"]}
    assert short[("3001", 4)]["missing"] == 1
    assert short[("3001", 1)]["owned_colours"] == ["4 Red x8"]
    assert ("3023", 71) not in short and short[("3005", 4)]["owned"] == 0
    errors = owned.diagnostics([("3001.dat", 1, 1)], data)
    assert errors[0]["code"] == "inventory.shortage" and "Owned only in other colours" in errors[0]["action"]
    assert owned.compare([("3001.dat", 1, 8)], data, match_colours=False)["fits"]


def test_switches_and_loose_parts(inventory):
    owned.configure(path=inventory, on=False)
    assert owned.active(inventory) is None
    owned.configure(path=inventory, on=True, match_colours=False)
    assert owned.active(inventory)["match_colours"] is False
    owned.add_loose("3003", 14, 4, path=inventory)
    assert owned.owned_counts(owned.load(inventory), match_colours=True)[("3003", 14)] == 4
    owned.add_loose("3003", 14, -4, path=inventory)
    assert "3003" not in owned.owned_codes(owned.load(inventory))
    summary = owned.summary(owned.load(inventory), "brick")
    assert summary["parts"][0] == dict(part="3001", name="Brick 2 x 4", total=8, colours=["4 Red x8"])


MODEL = """0 FILE main.ldr
0 [AI-GENERATED] Tiny tower
0 Name: main.ldr
0 !LDRAW_ORG Model
1 16 0 0 0 1 0 0 0 1 0 0 0 1 base.ldr
0 STEP
1 14 0 -48 0 1 0 0 0 1 0 0 0 1 3001.dat
1 4 50 -36 0 0 -1 0 1 0 0 0 0 1 3023.dat
0 NOFILE
0 FILE base.ldr
0 Base
1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat
1 1 0 -24 0 1 0 0 0 1 0 0 0 1 3001.dat
1 16 0 -24 40 1 0 0 0 1 0 0 0 1 custom.dat
0 NOFILE
0 FILE custom.dat
0 Custom tile
0 !LDRAW_ORG Unofficial_Part
4 16 -10 0 -10 10 0 -10 10 0 10 -10 0 10
0 NOFILE
"""


def test_flatten_expands_submodels_and_keeps_embedded_parts():
    sections = instructions.parse_mpd(MODEL)
    pieces = instructions.flatten(sections)
    assert [(p["ref"], p["colour"]) for p in pieces] == [
        ("3001.dat", 16), ("3001.dat", 1), ("custom.dat", 16), ("3001.dat", 14), ("3023.dat", 4)]
    assert sections["custom.dat"]["is_part"] and not sections["base.ldr"]["is_part"]


def test_layers_go_bottom_up_and_sideways_after_their_neighbours():
    pieces = instructions.flatten(instructions.parse_mpd(MODEL))
    groups = instructions.layered_steps(pieces, per_step=1)
    order = [i for g in groups for i in g]
    assert order.index(0) < order.index(1) < order.index(3)
    assert order.index(4) > order.index(3)  # the sideways plate waits for the brick beside it
    assert sorted(order) == list(range(len(pieces)))


def test_instructions_write_steps_pdf_and_report(tmp_path):
    from PIL import Image
    source = tmp_path / "ai-tiny-tower.mpd"
    source.write_text(MODEL)

    def steps(path, library, outdir, *, steps, views, timeout):
        outdir.mkdir(parents=True, exist_ok=True)
        for n in steps:
            Image.new("RGB", (100, 80), "white").save(outdir / f"step-{n:03}-home.png")
        return [dict(step=n, view="home", file=f"step-{n:03}-home.png") for n in steps]

    def still(path, library, outdir, *, views, timeout):
        outdir.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (100, 80), "white").save(outdir / "home.png")
        return dict(images=[str(outdir / "home.png")])

    report = instructions.make_instructions(source, tmp_path / "manual", None, None, per_step=2,
                                            renderer=steps, still=still)
    assert report["pieces"] == 5 and report["steps"] == 3 and report["largest_step"] == 2
    assert Path(report["pdf"]).read_bytes().startswith(b"%PDF") and report["pages"] == 3 + 1 + 1
    stepped = Path(report["stepped_model"]).read_text()
    assert stepped.startswith("0 FILE ai-tiny-tower-instructions.ldr") and stepped.count("0 STEP") == 3
    assert "0 FILE custom.dat" in stepped and "base.ldr" not in stepped
    assert report["part_pictures"] == 4  # the embedded part keeps a colour swatch
    with pytest.raises(ValueError, match="exists"):
        instructions.make_instructions(source, tmp_path / "manual", None, None, renderer=steps, still=still)
