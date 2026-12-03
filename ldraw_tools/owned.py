"""My parts: build only with the LEGO pieces the user owns.

The inventory is a JSON file of LDraw part codes, LDraw colour codes and
quantities, imported from Rebrickable set part lists. When it is switched on,
``search parts`` only returns owned parts and ``build`` fails when a model uses
more of a part (in a colour) than the user has.

Standard library only, so it also runs and tests without the parts library.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
API = "https://rebrickable.com/api/v3/lego"
VERSION = 1


def inventory_path(value=None):
    return Path(value or os.environ.get("LDRAW_NOVA_INVENTORY") or ROOT / "my-parts.json").expanduser()


def part_key(code):
    """'Parts\\3001.DAT' -> '3001'."""
    code = str(code).replace("\\", "/").strip().casefold()
    if code.startswith("parts/"):
        code = code[len("parts/"):]
    return code.removesuffix(".dat")


def empty():
    return dict(version=VERSION, active=True, match_colours=True, sets=[], parts=[], unmapped=[])


def load(path=None):
    path = inventory_path(path)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION or not isinstance(data.get("parts"), list):
        raise ValueError(f"{path} is not a my-parts inventory (version {VERSION})")
    return data


def active(path=None):
    """The inventory when it exists and is switched on, otherwise None."""
    data = load(path)
    return data if data and data.get("active", True) and data["parts"] else None


def save(data, path=None):
    path = inventory_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as f:
            tmp = Path(f.name)
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    return path


# --- Rebrickable ---------------------------------------------------------------

def set_number(value):
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.]+(-\d+)?", value):
        raise ValueError(f"'{value}' is not a LEGO set number like 10305 or 10305-1")
    return value if re.search(r"-\d+$", value) else value + "-1"


def _get(url, key, *, opener=None, retries=3):
    request = urllib.request.Request(url, headers={"Authorization": "key " + key, "Accept": "application/json",
                                                   "User-Agent": "ldraw-nova-my-parts"})
    opener = opener or urllib.request.urlopen
    for attempt in range(retries + 1):
        try:
            with opener(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries:
                time.sleep(float(exc.headers.get("Retry-After") or 2) + attempt)
                continue
            if exc.code == 404:
                raise LookupError(url) from exc
            if exc.code in (401, 403):
                raise ValueError("Rebrickable rejected the API key; check REBRICKABLE_API_KEY") from exc
            raise ValueError(f"Rebrickable request failed: HTTP {exc.code}") from exc


def ldraw_colour(colour):
    ids = ((colour.get("external_ids") or {}).get("LDraw") or {}).get("ext_ids") or []
    return int(ids[0]) if ids else int(colour["id"])


def ldraw_parts(part):
    ids = (part.get("external_ids") or {}).get("LDraw") or []
    return [part_key(i) for i in ids] + [part_key(part["part_num"])]


def fetch_set(number, key, *, opener=None, pause=1.1):
    """A set's name and its parts, minifigure parts and spares included."""
    number = set_number(number)
    quoted = urllib.parse.quote(number)
    try:
        info = _get(f"{API}/sets/{quoted}/", key, opener=opener)
    except LookupError:
        raise ValueError(f"Rebrickable has no set {number}") from None
    rows, url = [], (f"{API}/sets/{quoted}/parts/?page_size=1000&inc_part_details=1"
                     f"&inc_color_details=1&inc_minifig_parts=1")
    while url:
        time.sleep(pause)  # Rebrickable allows about one request per second
        page = _get(url, key, opener=opener)
        rows.extend(page.get("results", []))
        url = page.get("next")
    return dict(set_num=info.get("set_num", number), name=info.get("name", number)), rows


def library_has(library, code):
    if library is None:
        return True
    parts = Path(library) / "parts"
    return (parts / f"{code}.dat").is_file()


def merge(data, set_info, rows, *, copies=1, library=None):
    """Add one set's rows; returns how many pieces were added and left unmapped."""
    totals = {(p["part"], p["colour"]): p for p in data["parts"]}
    unmapped = {(u["rebrickable_part"], u["colour"]): u for u in data["unmapped"]}
    added = skipped = 0
    for row in rows:
        quantity = int(row["quantity"]) * copies
        colour = ldraw_colour(row["color"])
        candidates = ldraw_parts(row["part"])
        code = next((c for c in candidates if library_has(library, c)), None)
        if code is None:
            entry = unmapped.setdefault((row["part"]["part_num"], colour), dict(
                rebrickable_part=row["part"]["part_num"], name=row["part"].get("name", ""),
                colour=colour, colour_name=row["color"].get("name", ""), quantity=0))
            entry["quantity"] += quantity
            skipped += quantity
            continue
        entry = totals.setdefault((code, colour), dict(part=code, colour=colour, quantity=0,
                                  name=row["part"].get("name", ""), colour_name=row["color"].get("name", ""),
                                  rgb=row["color"].get("rgb")))
        entry["quantity"] += quantity
        added += quantity
    data["parts"] = sorted(totals.values(), key=lambda p: (p["part"], p["colour"]))
    data["unmapped"] = sorted(unmapped.values(), key=lambda u: (u["rebrickable_part"], u["colour"]))
    sets = [s for s in data["sets"] if s["set_num"] != set_info["set_num"]]
    previous = next((s for s in data["sets"] if s["set_num"] == set_info["set_num"]), None)
    sets.append(dict(set_info, copies=copies + (previous["copies"] if previous else 0)))
    data["sets"] = sorted(sets, key=lambda s: s["set_num"])
    return added, skipped


def import_sets(numbers, *, key=None, path=None, replace=False, copies=1, library=None, opener=None):
    key = key or os.environ.get("REBRICKABLE_API_KEY", "")
    if not key:
        raise ValueError("Set REBRICKABLE_API_KEY (free at rebrickable.com: Account > Settings > API) "
                         "to import set part lists")
    data = empty() if replace else (load(path) or empty())
    owned = {s["set_num"] for s in data["sets"]}
    report = []
    for number in numbers:
        if set_number(number) in owned:
            report.append(dict(set_num=set_number(number), skipped="already imported; use --replace to "
                               "rebuild the inventory from a full list of sets"))
            continue
        info, rows = fetch_set(number, key, opener=opener)
        added, unmapped = merge(data, info, rows, copies=copies, library=library)
        owned.add(info["set_num"])
        report.append(dict(set_num=info["set_num"], name=info["name"], pieces=added, pieces_without_ldraw_part=unmapped))
    data["active"] = True
    written = save(data, path)
    return dict(inventory=str(written), imported=report, **totals(data))


def totals(data):
    return dict(sets=len(data["sets"]), distinct_parts=len({p["part"] for p in data["parts"]}),
                pieces=sum(p["quantity"] for p in data["parts"]),
                active=data.get("active", True), match_colours=data.get("match_colours", True))


def library_names(library, code, colour):
    """Part description and colour name from the installed library, when there is one."""
    name = colour_name = ""
    if library is None:
        return name, colour_name
    part = Path(library) / "parts" / f"{code}.dat"
    if part.is_file():
        first = part.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        name = first[2:].strip() if first.startswith("0 ") else ""
    config = Path(library) / "LDConfig.ldr"
    if config.is_file():
        match = re.search(rf"^\s*0\s+!COLOUR\s+(\S+)\s+CODE\s+{colour}\s", config.read_text(encoding="utf-8", errors="replace"), re.M)
        colour_name = match[1].replace("_", " ") if match else ""
    return name, colour_name


def add_loose(part, colour, quantity, *, path=None, library=None):
    """Record loose pieces that are not part of an imported set."""
    if quantity == 0:
        raise ValueError("Quantity must be nonzero")
    data = load(path) or empty()
    code, colour = part_key(part), int(colour)
    if library is not None and quantity > 0 and not library_has(library, code):
        raise ValueError(f"{code}.dat is not in the parts library; search parts --all-parts finds its LDraw number")
    entry = next((p for p in data["parts"] if p["part"] == code and p["colour"] == colour), None)
    if entry is None:
        name, colour_name = library_names(library, code, colour)
        entry = dict(part=code, colour=colour, quantity=0, name=name, colour_name=colour_name, rgb=None)
        data["parts"].append(entry)
    entry["quantity"] = max(0, entry["quantity"] + quantity)
    data["parts"] = sorted((p for p in data["parts"] if p["quantity"]), key=lambda p: (p["part"], p["colour"]))
    save(data, path)
    return dict(part=code, colour=colour, quantity=entry["quantity"], **totals(data))


def configure(*, path=None, on=None, match_colours=None):
    data = load(path)
    if data is None:
        raise ValueError("No inventory yet; import sets with: my-parts import SET [SET ...]")
    if on is not None:
        data["active"] = on
    if match_colours is not None:
        data["match_colours"] = match_colours
    save(data, path)
    return totals(data)


# --- Use -------------------------------------------------------------------------

def owned_counts(data, *, match_colours=None):
    match = data.get("match_colours", True) if match_colours is None else match_colours
    counts = Counter()
    for p in data["parts"]:
        counts[(p["part"], p["colour"]) if match else p["part"]] += p["quantity"]
    return counts


def owned_codes(data):
    return sorted({p["part"] for p in data["parts"]})


def colours_of(data):
    result = {}
    for p in data["parts"]:
        result.setdefault(p["part"], []).append(dict(colour=p["colour"], name=p["colour_name"], quantity=p["quantity"]))
    return result


def compare(used, data, *, match_colours=None):
    """used: iterable of (part, colour, quantity). Shortages, worst first."""
    match = data.get("match_colours", True) if match_colours is None else match_colours
    have = owned_counts(data, match_colours=match)
    need = Counter()
    for part, colour, quantity in used:
        need[(part_key(part), int(colour)) if match else part_key(part)] += quantity
    names = {p["part"]: p["name"] for p in data["parts"]}
    available = colours_of(data)
    short = []
    for key, quantity in need.items():
        if quantity <= have[key]:
            continue
        part, colour = key if match else (key, None)
        row = dict(part=part, needed=quantity, owned=have[key], missing=quantity - have[key])
        if colour is not None:
            row["colour"] = colour
        if part in names:
            row["name"] = names[part]
            row["owned_colours"] = [f"{c['colour']} {c['name']} x{c['quantity']}" for c in available[part]]
        short.append(row)
    short.sort(key=lambda r: (-r["missing"], r["part"]))
    return dict(fits=not short, pieces_used=sum(need.values()), shortages=short)


def diagnostics(used, data):
    """Build errors for parts the model uses beyond the inventory."""
    result = compare(used, data)
    rows = []
    for s in result["shortages"]:
        colour = f" in colour {s['colour']}" if "colour" in s else ""
        if s["owned"] == 0 and not s.get("owned_colours"):
            action = "You do not own this part: replace it with an owned part (search parts lists only owned parts)."
        elif s["owned"] == 0:
            action = "Owned only in other colours: " + ", ".join(s["owned_colours"]) + ". Recolour or replace it."
        else:
            action = "Use fewer, or substitute an owned part or colour."
        rows.append(dict(code="inventory.shortage", severity="error",
                         message=f"{s['part']}{colour}: uses {s['needed']}, owns {s['owned']}",
                         part=s["part"] + ".dat", count=s["missing"], action=action))
    return rows


def summary(data, query=None, limit=200):
    """Compact listing for planning: owned parts grouped by part, with colours."""
    def plain(text):  # "Brick  1 x  1" and "1x1" compare equal
        return re.sub(r"(\d)\s*x\s*(\d)", r"\1x\2", " ".join(text.casefold().split()))
    terms = plain(query).split() if query else []
    grouped = {}
    for p in data["parts"]:
        text = plain(f"{p['part']} {p['name']} {p['colour_name']}")
        if terms and not all(t in text for t in terms):
            continue
        g = grouped.setdefault(p["part"], dict(part=p["part"], name=p["name"], total=0, colours=[]))
        g["total"] += p["quantity"]
        g["colours"].append(f"{p['colour']} {p['colour_name']} x{p['quantity']}")
    rows = sorted(grouped.values(), key=lambda g: (-g["total"], g["part"]))
    return dict(**totals(data), matched=len(rows), truncated=len(rows) > limit, parts=rows[:limit],
                sets_owned=[f"{s['set_num']} {s['name']} x{s['copies']}" for s in data["sets"]],
                note="Colour codes are LDraw codes; use them as placement colours.")
