"""Optional fog-of-war minimap (v0.8.8).

Phase 1: the engine-side payload builder + the terminal ASCII renderer. The
web canvas panel (phase 2) consumes the SAME payload, so both front ends are
dumb drawers over one source of truth.

Design contract
---------------
- The ENGINE builds a small window around the player from the WorldMap's
  seen registry (rooms the player has PHYSICALLY visited). The payload
  carries GEOMETRY ONLY - never room names (except the current room, which
  the player is standing in), types, descriptions, encounters, traps,
  shrines or any other content. No renderer bug can leak a secret it never
  received.
- Reveal rules:
  1. Only visited rooms get a cell.
  2. Edges come from a visited room's own exits: a way to an unvisited room
     renders as a stub (the player saw the door, so its existence is fair
     game - nothing beyond it is).
  3. Undiscovered secrets are invisible: they are not in the payload at
     all (discovery flags live in the engine and are never consulted).
  4. The window is radius-capped, so the payload physically cannot contain
     cells beyond RADIUS from the player.
- Per frame, per floor: the map shows one (frame, z) at a time. Frames are
  town / dungeon / overworld / poi:<id> (WorldMap.frame_key_for), which
  keeps POI-local room ids from colliding with town/dungeon ids.
"""
import re

MINIMAP_VERSION = 1
RADIUS = 5            # dungeon / town / POI window radius
OVERWORLD_RADIUS = 8  # overworld is sparse; a wider view is cheap

_CHAMBER_RE = re.compile(r"Chamber (\d+)")

# Room-frame glyphs (dungeon / town / POI)
GLYPH_ROOM = "."
GLYPH_STAIRS_UP = "^"
GLYPH_STAIRS_DOWN = "v"
GLYPH_STAIRS_BOTH = "%"
GLYPH_YOU = "@"

# Overworld glyphs (per terrain); roads and sites override terrain.
TERRAIN_GLYPH = {
    "Plains": ".", "Hills": "h", "Forest": "f", "Marsh": "w",
    "Mountain Pass": "M",
}
GLYPH_ROAD = "="
GLYPH_SITE = "!"

ROOM_LEGEND = ". seen   ^ up   v down   % up+down   -/: unexplored way"
OVERWORLD_LEGEND = (". plains  h hills  f forest  w marsh  M mountain"
                    "  = road  ! site  @ you")


# --------------------------------------------------------------------------- #
# Payload builder
# --------------------------------------------------------------------------- #
def _parse_xy(target):
    """(x, y) from a room id like '1_2_-3', or None for plane-switch targets
    ('OVERWORLD') and anything malformed - those are not map edges."""
    parts = str(target).split("_")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def _room_at(world, frame, x, y, z):
    """The stored room record for a position, WITHOUT get_room's narrative
    machinery (no description rewriting, no narrative hints). Mirrors
    get_room's store-resolution order so the payload can never read from the
    wrong store (the classic wrong-store bug class)."""
    rid = f"{x}_{y}_{z}"
    if frame.startswith("poi:"):
        poi_rooms = world._get_poi(frame[4:])
        return poi_rooms.get(rid)
    if frame == "town":
        return world.town_rooms.get(rid)
    if frame == "overworld":
        return world._ow_tile(x, y)
    return world.rooms.get(rid)


def _room_glyph(room):
    up, down = bool(room.get("stairs_up")), bool(room.get("stairs_down"))
    if up and down:
        return GLYPH_STAIRS_BOTH
    if up:
        return GLYPH_STAIRS_UP
    if down:
        return GLYPH_STAIRS_DOWN
    return GLYPH_ROOM


def _chamber_number(name):
    m = _CHAMBER_RE.search(name or "")
    return int(m.group(1)) if m else None


def _frame_label(world, frame, z):
    if frame == "overworld":
        return "Overworld"
    if frame == "town":
        return "Luminaria"
    if frame == "dungeon":
        return f"Floor {z}"
    rec = world.pois.get(frame[4:], {})
    return rec.get("label") or rec.get("type") or "Unknown lands"


def build_map_window(engine, radius=None):
    """Build the fog-of-war window payload for the player's current frame.

    Returns a plain-JSON dict: {version, frame, label, z, radius, center,
    current, cells}. cells holds one entry per SEEN room inside the window
    (plus the current room, always): {x, y, glyph?, terrain?, road?, site?,
    edges?} where edges maps a cardinal direction to 'open' (the neighbour is
    seen) or 'stub' (the neighbour is not)."""
    world = engine.world
    pos = engine.player.data["position"]
    px, py, pz = int(pos["x"]), int(pos["y"]), int(pos["z"])
    frame, fz = world.frame_key_for(px, py, pz)
    if radius is None:
        radius = OVERWORLD_RADIUS if frame == "overworld" else RADIUS
    seen = set(world.seen.get(f"{frame}|{fz}", []))
    seen.add(f"{px}_{py}_{pz}")  # the room you stand in is always known

    cells = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            x, y = px + dx, py + dy
            rid = f"{x}_{y}_{pz}"
            if frame == "overworld":
                if rid not in seen:
                    continue
                tile = world._ow_tile(x, y)
                cells.append({
                    "x": x, "y": y,
                    "terrain": world._ow_terrain(x, y),
                    "road": bool(tile.get("road")),
                    "site": tile.get("poi_ref") or None,
                })
                continue
            if rid not in seen:
                continue
            room = _room_at(world, frame, x, y, pz)
            if room is None:
                continue
            cell = {"x": x, "y": y, "glyph": _room_glyph(room)}
            edges = {}
            for d in ("North", "South", "East", "West"):
                target = room.get("exits", {}).get(d)
                if not target:
                    continue
                xy = _parse_xy(target)
                if xy is None:
                    continue  # plane switch (OVERWORLD): not a map edge
                tx, ty = xy
                if abs(tx - px) > radius or abs(ty - py) > radius:
                    continue  # beyond the window: not in the payload
                edges[d] = ("open" if f"{tx}_{ty}_{pz}" in seen else "stub")
            if edges:
                cell["edges"] = edges
            cells.append(cell)

    cur_room = _room_at(world, frame, px, py, pz) or {}
    current = {
        "num": _chamber_number(cur_room.get("name", "")),
        "name": cur_room.get("name"),
        "stairs_up": bool(cur_room.get("stairs_up")),
        "stairs_down": bool(cur_room.get("stairs_down")),
    }
    return {
        "version": MINIMAP_VERSION,
        "frame": frame,
        "label": _frame_label(world, frame, pz),
        "z": pz,
        "radius": radius,
        "center": {"x": px, "y": py},
        "current": current,
        "cells": cells,
    }


# --------------------------------------------------------------------------- #
# Terminal renderer
# --------------------------------------------------------------------------- #
def render_ascii(payload):
    """Render a build_map_window payload as terminal text."""
    if payload.get("frame") == "overworld":
        return _render_overworld(payload)
    return _render_rooms(payload)


def _render_rooms(p):
    cx, cy = p["center"]["x"], p["center"]["y"]
    r = p["radius"]
    num = (p.get("current") or {}).get("num")
    label = str(num) if num is not None else GLYPH_YOU
    w = max(5, len(label) + 4)   # box width: "+---+" minimum
    gap = 2                      # columns between cells
    pitch_w = w + gap
    pitch_h = 4                  # 3 box rows + 1 connector row
    width = (2 * r + 1) * pitch_w - gap
    height = (2 * r + 1) * pitch_h - 1
    grid = [[" "] * width for _ in range(height)]

    def col_of(x):
        return (x - (cx - r)) * pitch_w

    def row_of(y):
        return (cy + r - y) * pitch_h   # North (+y) is up

    def put(row, col, s):
        for i, ch in enumerate(s):
            c = col + i
            if 0 <= row < height and 0 <= c < width:
                grid[row][c] = ch

    cell_by_pos = {(c["x"], c["y"]): c for c in p["cells"]}
    for cell in p["cells"]:
        x, y = cell["x"], cell["y"]
        col, row = col_of(x), row_of(y)
        if (x, y) == (cx, cy):
            # The current room: a box with its chamber number (or @).
            put(row, col, "+" + "-" * (w - 2) + "+")
            put(row + 1, col, "|" + label.center(w - 2) + "|")
            put(row + 2, col, "+" + "-" * (w - 2) + "+")
        else:
            put(row + 1, col + w // 2, cell.get("glyph", GLYPH_ROOM))
        edges = cell.get("edges", {})
        # Horizontal edges: drawn from the cell itself; a stub is a single
        # dash reaching toward the unknown (adjacent to the KNOWN room).
        if "East" in edges:
            put(row + 1, col + w, "--" if edges["East"] == "open" else "-")
        if "West" in edges:
            west = cell_by_pos.get((x - 1, y))
            if west is None or "East" not in west.get("edges", {}):
                if edges["West"] == "stub":
                    put(row + 1, col - 1, "-")
                else:
                    put(row + 1, col - gap, "--")
        # Vertical edges: drawn from the cell itself (North = +y = up); a
        # stub renders as a dotted colon (the gap is one row - can't halve).
        if "North" in edges:
            put(row - 1, col + w // 2,
                "|" if edges["North"] == "open" else ":")
        if "South" in edges:
            south = cell_by_pos.get((x, y - 1))
            if south is None or "North" not in south.get("edges", {}):
                put(row + pitch_h - 1, col + w // 2,
                    "|" if edges["South"] == "open" else ":")

    cur = p.get("current") or {}
    header = p["label"]
    if num is not None:
        header += f" - Chamber {num}"
    lines = [header, ""]
    lines.extend("".join(row).rstrip() for row in grid)
    lines.append("")
    lines.append(ROOM_LEGEND)
    return "\n".join(lines)


def _render_overworld(p):
    cx, cy = p["center"]["x"], p["center"]["y"]
    r = p["radius"]
    pitch = 2
    width = (2 * r + 1) * pitch - 1
    grid = [[" "] * width for _ in range(2 * r + 1)]
    for cell in p["cells"]:
        x, y = cell["x"], cell["y"]
        if abs(x - cx) > r or abs(y - cy) > r:
            continue
        col = (x - (cx - r)) * pitch
        row = cy + r - y
        if (x, y) == (cx, cy):
            ch = GLYPH_YOU
        elif cell.get("site"):
            ch = GLYPH_SITE
        elif cell.get("road"):
            ch = GLYPH_ROAD
        else:
            ch = TERRAIN_GLYPH.get(cell.get("terrain", ""), "?")
        grid[row][col] = ch
    lines = [f"{p['label']} ({cx}, {cy})", ""]
    lines.extend("".join(row).rstrip() for row in grid)
    lines.append("")
    lines.append(OVERWORLD_LEGEND)
    return "\n".join(lines)
