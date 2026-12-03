"""Building instructions for a finished model: build steps and a PDF manual.

The model is flattened to world-placed pieces (submodels expanded, embedded
part definitions kept), ordered into steps and written as a stepped MPD. LeoCAD
renders each step with its new pieces highlighted; Pillow lays the renders,
per-step parts callouts and a full parts list out as a PDF.

Ordering ("layers"): pieces are placed bottom-up by height in plate layers.
A piece that is not upright (SNOT, hanging, sideways) is placed right after
the upright pieces near it, so it does not float before its bracket exists.
Small consecutive layers share a step up to --per-step pieces.

Flattening and ordering use the standard library only; rendering needs LeoCAD.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

PART_TYPES = ("part", "subpart", "primitive", "shortcut", "unofficial_part", "unofficial_subpart",
              "unofficial_shortcut", "unofficial_primitive", "8_primitive", "48_primitive")
NEAR = 60.0      # LDU: how close an upright piece must be to anchor a sideways one
LAYER = 8.0      # LDU: one plate


def _key(name):
    return name.replace("\\", "/").strip().casefold()


def parse_mpd(text, name="model.ldr"):
    """Ordered sections: {key: dict(name, lines, is_part)}; the first is the main model."""
    sections, current = {}, None
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        fields = line.split(None, 2)
        if fields[:2] == ["0", "FILE"] and len(fields) == 3:
            current = dict(name=fields[2].strip(), lines=[])
            sections.setdefault(_key(current["name"]), current)
            continue
        if fields[:2] == ["0", "NOFILE"]:
            current = None
            continue
        if current is None:
            if sections:
                continue
            current = dict(name=name, lines=[])
            sections[_key(name)] = current
        current["lines"].append(line)
    for section in sections.values():
        org = next((l.split(None, 2)[2] for l in section["lines"]
                    if l.split(None, 2)[:2] == ["0", "!LDRAW_ORG"] and len(l.split(None, 2)) == 3), "")
        kind = org.split()[0].casefold() if org.split() else ""
        section["is_part"] = section["name"].casefold().endswith(".dat") or kind in PART_TYPES
    if not sections:
        raise ValueError("The file has no LDraw content")
    return sections


def matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def apply(m, v):
    return [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]


IDENTITY = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]


def flatten(sections):
    """World-placed leaf pieces with their top-level step, in source order."""
    main = next(iter(sections.values()))
    pieces = []

    def visit(section, origin, rotation, colour, step, depth):
        if depth > 64:
            raise ValueError("Submodel nesting is too deep or recursive")
        local_step = step
        for line in section["lines"]:
            fields = line.split()
            if fields[:2] == ["0", "STEP"] and depth == 0:
                local_step += 1
                continue
            if not fields or fields[0] != "1" or len(fields) < 15:
                continue
            code = int(fields[1])
            code = colour if code == 16 else code
            numbers = [float(v) for v in fields[2:14]]
            position = numbers[:3]
            matrix = [numbers[3:6], numbers[6:9], numbers[9:12]]
            ref = " ".join(fields[14:])
            world = [a + b for a, b in zip(origin, apply(rotation, position))]
            world_rotation = matmul(rotation, matrix)
            child = sections.get(_key(ref))
            if child is not None and not child["is_part"]:
                visit(child, world, world_rotation, code, local_step if depth == 0 else step, depth + 1)
            else:
                pieces.append(dict(ref=ref, colour=code, position=world, rotation=world_rotation,
                                   step=local_step if depth == 0 else step))

    visit(main, [0.0, 0.0, 0.0], IDENTITY, 16, 0, 0)
    if not pieces:
        raise ValueError("The model places no pieces")
    return pieces


def upright(piece):
    # Local Y stays world Y (up or down the same way) for studs-up pieces.
    return piece["rotation"][1][1] > 0.99


HANGING = re.compile(r"^(wheel|tyre|tire|rim|minifig wheel)", re.I)


def layered_steps(pieces, per_step=6, describe=None):
    """Bottom-up groups of piece indices.

    Sideways pieces and wheels, whose origins are not at the top of a body
    resting on what is below, go right after the upright pieces near them.
    """
    height = [-p["position"][1] for p in pieces]
    layer = [round(h / LAYER) for h in height]
    key = list(map(float, layer))
    def hanging(p):
        return describe is not None and bool(HANGING.match(describe(p["ref"]) or ""))
    standing = [i for i, p in enumerate(pieces) if upright(p) and not hanging(p)]
    is_standing = set(standing)
    for i, p in enumerate(pieces):
        if i in is_standing:
            continue
        near = [layer[j] for j in standing if math.dist(p["position"], pieces[j]["position"]) <= NEAR]
        key[i] = max([layer[i], *near]) + 0.5
    def outer(p):  # a tyre goes on after its wheel
        return describe is not None and bool(re.match(r"^(tyre|tire)", describe(p["ref"]) or "", re.I))
    wheels = [j for j, p in enumerate(pieces) if hanging(p) and not outer(p)]
    for i, p in enumerate(pieces):
        if outer(p):
            near = [key[j] for j in wheels if math.dist(p["position"], pieces[j]["position"]) <= 30]
            if near:
                key[i] = max(key[i], max(near) + 0.25)
    order = sorted(range(len(pieces)), key=lambda i: (key[i], outer(pieces[i]), pieces[i]["position"][2],
                                                      pieces[i]["position"][0], i))
    groups = []
    for k in sorted(set(key)):
        members = [i for i in order if key[i] == k]
        chunks = [members[n:n + per_step] for n in range(0, len(members), per_step)]
        for chunk in chunks:
            if groups and len(groups[-1]) + len(chunk) <= per_step and len(chunks) == 1:
                groups[-1].extend(chunk)
            else:
                groups.append(list(chunk))
    return groups


def source_steps(pieces, per_step=6):
    groups = {}
    for i, p in enumerate(pieces):
        groups.setdefault(p["step"], []).append(i)
    result = []
    for step in sorted(groups):
        members = groups[step]
        result.extend(members[n:n + per_step] for n in range(0, len(members), per_step))
    return result


def number(value):
    value = round(value, 6)
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def placement_line(piece):
    m = piece["rotation"]
    values = [*piece["position"], *m[0], *m[1], *m[2]]
    return f"1 {piece['colour']} " + " ".join(number(v) for v in values) + f" {piece['ref']}"


def stepped_mpd(sections, pieces, groups, name):
    main = next(iter(sections.values()))
    header = []
    for line in main["lines"]:
        fields = line.split()
        if not fields:
            continue
        if fields[0] != "0":
            break
        if fields[:2] in (["0", "STEP"], ["0", "ROTSTEP"]):
            break
        header.append(f"0 Name: {name}" if fields[:2] == ["0", "Name:"] else line)
    body = [f"0 FILE {name}", *header]
    for n, group in enumerate(groups):
        body.extend(placement_line(pieces[i]) for i in group)
        body.append("0 STEP")
    body.append("0 NOFILE")
    for section in sections.values():
        if section["is_part"]:
            body.extend([f"0 FILE {section['name']}", *section["lines"], "0 NOFILE"])
    return "\r\n".join(body) + "\r\n"


def description(sections, ref, parts=None):
    section = sections.get(_key(ref))
    if section is not None:
        first = next((l for l in section["lines"] if l.strip()), "0 " + ref)
        return first[2:].strip() if first.startswith("0 ") else ref
    code = _key(ref).removesuffix(".dat")
    if parts is not None:
        by_code = getattr(parts, "by_code", {}) or {}
        found = by_code.get(code) or by_code.get(ref.removesuffix(".dat"))
        if found:
            return str(found)
    return code


def colours(library):
    """LDraw code -> (name, '#RRGGBB') from LDConfig.ldr."""
    result = {}
    path = Path(library) / "LDConfig.ldr" if library else None
    if path is None or not path.is_file():
        return result
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"\s*0\s+!COLOUR\s+(\S+)\s+CODE\s+(\d+)\s+VALUE\s+(#[0-9A-Fa-f]{6})", line)
        if match:
            result[int(match[2])] = (match[1].replace("_", " "), match[3])
    return result


def callouts(pieces, groups, sections, parts, palette):
    rows = []
    for group in groups:
        counts = Counter((pieces[i]["ref"], pieces[i]["colour"]) for i in group)
        rows.append([dict(part=_key(ref).removesuffix(".dat"), description=description(sections, ref, parts),
                          colour=colour, colour_name=palette.get(colour, (str(colour), None))[0],
                          rgb=palette.get(colour, (None, "#9BA19D"))[1], quantity=quantity)
                     for (ref, colour), quantity in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))])
    return rows


# --- PDF -------------------------------------------------------------------------

PAGE = (1275, 1650)     # US Letter at 150 dpi
MARGIN = 60


def _font(size, bold=False):
    from PIL import ImageFont
    names = (["DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if bold else
             ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"])
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _fit(image, box):
    scale = min(box[0] / image.width, box[1] / image.height)
    return image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))))


def _trim(image):
    """Crop the uniform background around a render."""
    from PIL import ImageChops
    rgb = image.convert("RGB")
    background = rgb.getpixel((0, 0))
    from PIL import Image
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, background))
    box = diff.getbbox()
    if not box:
        return rgb
    pad = 20
    return rgb.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                     min(rgb.width, box[2] + pad), min(rgb.height, box[3] + pad)))


def _swatch(draw, x, y, size, rgb):
    draw.rectangle([x, y, x + size, y + size], fill=rgb or "#9BA19D", outline="#333333", width=2)


def _wrap(draw, text, font, width):
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = (line + " " + word).strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _thumb(rows_image, box):
    from PIL import Image
    try:
        return _fit(_trim(Image.open(rows_image)), box)
    except OSError:
        return None


def _callout_box(page, draw, rows, x, y, width, thumbs):
    """Draw the step's new pieces; returns the box bottom."""
    font, small = _font(26), _font(20)
    line_y = y + 16
    for row in rows:
        picture = thumbs.get((row["part"], row["colour"]))
        picture = _thumb(picture, (84, 64)) if picture else None
        if picture is not None:
            page.paste(picture, (x + 14 + (84 - picture.width) // 2, line_y + (64 - picture.height) // 2))
        else:
            _swatch(draw, x + 40, line_y + 14, 34, row["rgb"])
        draw.text((x + 108, line_y + 14), f"{row['quantity']}x", font=_font(28, True), fill="#111111")
        text_x = x + 176
        lines = _wrap(draw, row["description"], font, width - 196)[:2]
        for n, text in enumerate(lines):
            draw.text((text_x, line_y + n * 30), text, font=font, fill="#111111")
        detail_y = line_y + 30 * len(lines)
        draw.text((text_x, detail_y), f"{row['colour_name']}  ·  part {row['part']}", font=small, fill="#555555")
        line_y = max(detail_y + 34, line_y + 72)
    bottom = line_y + 4
    draw.rounded_rectangle([x, y, x + width, bottom], radius=14, outline="#2B6CB0", width=3)
    return bottom


def write_pdf(path, *, title, step_images, step_rows, final_image, bom_rows, pieces, thumbs=None):
    from PIL import Image, ImageDraw
    thumbs = thumbs or {}
    pages = []
    width, height = PAGE

    cover = Image.new("RGB", PAGE, "white")
    draw = ImageDraw.Draw(cover)
    for n, line in enumerate(_wrap(draw, title, _font(64, True), width - 2 * MARGIN)[:3]):
        draw.text((MARGIN, MARGIN + n * 76), line, font=_font(64, True), fill="#111111")
    picture = _fit(_trim(Image.open(final_image)), (width - 2 * MARGIN, 1050))
    cover.paste(picture, ((width - picture.width) // 2, 330))
    draw.text((MARGIN, height - 200), f"{pieces} pieces  ·  {len(step_images)} steps", font=_font(36), fill="#333333")
    draw.text((MARGIN, height - 140), "AI-generated design. Built with ldraw-nova.", font=_font(24), fill="#777777")
    pages.append(cover)

    for number, (image_path, rows) in enumerate(zip(step_images, step_rows), 1):
        page = Image.new("RGB", PAGE, "white")
        draw = ImageDraw.Draw(page)
        draw.text((MARGIN, MARGIN - 10), str(number), font=_font(110, True), fill="#111111")
        draw.text((width - MARGIN - 220, MARGIN + 10), f"of {len(step_images)}", font=_font(32), fill="#888888")
        bottom = _callout_box(page, draw, rows, MARGIN + 170, MARGIN, width - 2 * MARGIN - 170 - 230, thumbs)
        top = max(bottom, MARGIN + 140) + 30
        picture = _fit(_trim(Image.open(image_path)), (width - 2 * MARGIN, height - top - MARGIN))
        page.paste(picture, ((width - picture.width) // 2, top + (height - top - MARGIN - picture.height) // 2))
        pages.append(page)

    per_page, rows = 26, bom_rows
    for start in range(0, len(rows), per_page):
        page = Image.new("RGB", PAGE, "white")
        draw = ImageDraw.Draw(page)
        draw.text((MARGIN, MARGIN), "Parts list", font=_font(56, True), fill="#111111")
        y = MARGIN + 100
        for row in rows[start:start + per_page]:
            picture = thumbs.get((row["part"], row["colour"]))
            picture = _thumb(picture, (60, 46)) if picture else None
            if picture is not None:
                page.paste(picture, (MARGIN + (60 - picture.width) // 2 - 12, y + (46 - picture.height) // 2))
            else:
                _swatch(draw, MARGIN, y + 4, 34, row["rgb"])
            draw.text((MARGIN + 54, y), f"{row['quantity']}x", font=_font(30, True), fill="#111111")
            text = _wrap(draw, row["description"], _font(26), 760)[0]
            draw.text((MARGIN + 150, y + 2), text, font=_font(26), fill="#111111")
            draw.text((width - MARGIN - 300, y + 4), f"{row['colour_name']} · {row['part']}"[:30], font=_font(22), fill="#555555")
            y += 52
        pages.append(page)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=150)
    return len(pages)


def part_thumbnails(sections, bom, library, folder, still, timeout, skipped, limit=200):
    """One small picture per (part, colour), rendered alone; embedded parts are skipped."""
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for ref, colour in sorted(bom)[:limit]:
        code = _key(ref).removesuffix(".dat")
        if _key(ref) in sections:
            continue
        stem = re.sub(r"[^a-z0-9_-]+", "_", f"{code}-{colour}")
        source = folder / f"{stem}.ldr"
        source.write_text(f"0 {code}\r\n0 Name: {stem}.ldr\r\n1 {colour} 0 0 0 1 0 0 0 1 0 0 0 1 {ref}\r\n",
                          encoding="utf-8", newline="")
        try:
            image = Path(still(source, library, folder / stem, views=("home",), timeout=timeout)["images"][0])
            result[(code, colour)] = image
        except (OSError, ValueError, KeyError, IndexError) as exc:
            skipped.append(f"{code} picture: {exc}"[:200])
    return result


def make_instructions(source, outdir, parts, library, *, per_step=6, order="layers", title=None,
                      render=True, timeout=90, force=False, renderer=None, still=None, thumbnails=True):
    source, outdir = Path(source), Path(outdir)
    if per_step < 1:
        raise ValueError("--per-step must be positive")
    pdf = outdir / "instructions.pdf"
    if pdf.exists() and not force:
        raise ValueError(f"{pdf} exists; use --force to replace it")
    sections = parse_mpd(source.read_text(encoding="utf-8-sig"), source.name)
    pieces = flatten(sections)
    groups = (layered_steps(pieces, per_step, lambda ref: description(sections, ref, parts)) if order == "layers"
              else source_steps(pieces, per_step))
    name = source.stem.removesuffix(".draft") + "-instructions.mpd"
    outdir.mkdir(parents=True, exist_ok=True)
    stepped = outdir / name
    stepped.write_text(stepped_mpd(sections, pieces, groups, Path(name).stem + ".ldr"), encoding="utf-8", newline="")
    palette = colours(library)
    rows = callouts(pieces, groups, sections, parts, palette)
    bom = Counter((p["ref"], p["colour"]) for p in pieces)
    bom_rows = [dict(part=_key(ref).removesuffix(".dat"), description=description(sections, ref, parts),
                     colour=colour, colour_name=palette.get(colour, (str(colour), None))[0],
                     rgb=palette.get(colour, (None, "#9BA19D"))[1], quantity=quantity)
                for (ref, colour), quantity in sorted(bom.items(), key=lambda kv: (kv[0][1], kv[0][0]))]
    main = next(iter(sections.values()))
    model_title = title or next((l[2:].strip() for l in main["lines"] if l.startswith("0 ") and len(l) > 2
                                 and not l.split()[1].startswith(("!", "Name:", "Author:", "FILE", "STEP"))),
                                source.stem)
    model_title = model_title.replace("[AI-GENERATED]", "").strip() or source.stem
    report = dict(model=str(source), stepped_model=str(stepped), order=order, steps=len(groups),
                  pieces=len(pieces), largest_step=max(len(g) for g in groups),
                  steps_detail=[dict(step=n, pieces=[f"{r['quantity']}x {r['description']} ({r['colour_name']})" for r in step])
                                for n, step in enumerate(rows, 1)])
    if render:
        if renderer is None:
            from .external import render_steps as renderer
        images_dir = outdir / "steps"
        numbers = list(range(1, len(groups) + 1))
        images = renderer(stepped, library, images_dir, steps=numbers, views=("home",),
                          timeout=max(timeout, 8 * len(numbers)))
        files = {row["step"]: images_dir / row["file"] for row in images}
        step_images = [files[n] for n in numbers]
        cover, thumbs, skipped = step_images[-1], {}, []
        if still is None:
            from .external import render as still
        try:
            cover = Path(still(source, library, outdir / "cover", views=("home",), timeout=timeout)["images"][0])
        except (OSError, ValueError, KeyError, IndexError) as exc:
            skipped.append(f"cover render: {exc}"[:300])
        if thumbnails:
            thumbs = part_thumbnails(sections, bom, library, outdir / "parts", still, timeout, skipped)
        page_count = write_pdf(pdf, title=model_title, step_images=step_images, step_rows=rows,
                               final_image=cover, bom_rows=bom_rows, pieces=len(pieces), thumbs=thumbs)
        report.update(pdf=str(pdf), pages=page_count, step_images=str(images_dir), part_pictures=len(thumbs))
        if skipped:
            report["not_rendered"] = skipped[:10]
        report["next"] = ("Open instructions.pdf and check a few steps: every new piece should rest on pieces "
                          "already built. Fix bad steps with --order source after editing the model's STEPs, "
                          "or reduce --per-step.")
    else:
        report["next"] = "Render with LeoCAD by rerunning without --no-render."
    (outdir / "instructions.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return report
