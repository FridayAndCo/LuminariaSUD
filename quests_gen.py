"""Procedural quest generation (v0.8.9).

Replaces the hardcoded social/explore/fetch quest tier with a generator that
composes objectives from mechanics the game already ships, scaled to the
player's ACTUAL progress and drawn from content they have NOT yet seen.

Design contract (see master memory / proposal):
  * Only ADVERTISED mechanics - every objective resolves through an existing
    button or command (fight, buy/loot+turn-in, descend, visit).
  * Scale to real progress (floor visits, seen registry), not level.
  * Bias toward the unexplored - that is the "reason to push limits".
  * Lean combat/gather/delve; no social/choice/talk quests.
  * Deterministic given (seed, state) - engine stays authoritative, no LLM
    needed to generate. The LLM (when on) only voices the giver + flavor.

The generator emits quest dicts in the SAME shape the existing quest book
consumes (id/giver/archetype/title/text/objective/turn_in/gold), so
quest_candidates -> roll_quest_offer -> accept -> check_quest_completion ->
turn-in all work UNCHANGED.
"""
import random

# --------------------------------------------------------------------------
# Template givers: a small pool of generic archetypes. The giver is set
# dressing; the TARGET (monster/item/floor) is procedural. Each archetype
# carries a few flavor lines so offers do not read identically.
# --------------------------------------------------------------------------
TEMPLATE_GIVERS = [
    {"name": "Sergeant Mara of the Watch", "flavor": "the Watch"},
    {"name": "Captain Halloway", "flavor": "the barracks"},
    {"name": "Barnaby the Tinker", "flavor": "the workshops"},
    {"name": "Ma Baker", "flavor": "the hearth"},
    {"name": "Mistress Valerica", "flavor": "the market"},
    {"name": "Slippery Pete", "flavor": "the back lanes"},
    {"name": "Alchemist Zale", "flavor": "the stills"},
    {"name": "Silas the Stablemaster", "flavor": "the stables"},
    {"name": "Xylos the Archivist", "flavor": "the archive"},
    {"name": "The Town Crier", "flavor": "the square"},
]

# Objective families the generator may emit. social/choice/explore-patrol are
# deliberately absent - they do not map to advertised mechanics cleanly.
FAMILIES = ("slay", "gather", "delve", "recover", "discover")

# Difficulty tiers keyed to dungeon depth bands. A quest's target is drawn
# from the encounter table of the relevant band, so a "Slay 3 Ogres" quest
# only appears when Ogres actually spawn near the player's depth.
DEPTH_BANDS = (
    (1, 2, "shallow"),
    (3, 4, "deep"),
    (5, 6, "deeper"),
    (7, 8, "abyssal"),
)


def _load(path, default):
    try:
        import json
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_content(data_dir):
    """Load the static tables the generator draws from. Returns a dict; the
    engine calls this once at startup and passes the result in."""
    import os
    d = data_dir
    return {
        "encounters": _load(os.path.join(d, "encounter_tables.json"), {}),
        "bestiary": _load(os.path.join(d, "bestiary.json"), {}),
        "items": _load(os.path.join(d, "items_ledger.json"), {}),
    }


# --------------------------------------------------------------------------
# Player-state readers (pure; the engine passes in what it already knows).
# --------------------------------------------------------------------------
def deepest_floor_visited(player):
    """The deepest z the player has actually stood on (z<0 = dungeon)."""
    pos = (player.get("position") or {})
    floors = (player.get("virtue_ledger") or {}).get("floors") or []
    zs = [pos.get("z", 0)] + [int(f) for f in floors if str(f).lstrip("-").isdigit()]
    dungeon_zs = [z for z in zs if z < 0]
    return min(dungeon_zs) if dungeon_zs else 0


def seen_floors(world):
    """Set of dungeon z-levels the minimap registry has ever marked seen."""
    seen = getattr(world, "seen", {}) or {}
    out = set()
    for key in seen.keys():
        # keys look like "dungeon|-3"
        parts = str(key).split("|")
        if len(parts) == 2:
            try:
                out.add(int(parts[1]))
            except ValueError:
                pass
    return out


def monsters_for_band(content, lo, hi):
    """Flatten encounter-table monster names for a depth band [lo,hi]."""
    enc = content.get("encounters", {})
    names = []
    for depth in range(lo, hi + 1):
        table = enc.get(str(depth)) or enc.get(depth) or []
        for entry in table:
            if isinstance(entry, str):
                names.append(entry)
            elif isinstance(entry, list):
                # a group entry - take its first member as a candidate
                for sub in entry:
                    if isinstance(sub, str):
                        names.append(sub)
    # de-dupe, keep order
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def monster_difficulty(content, name):
    """A rough difficulty score from bestiary HP+AC (higher = harder)."""
    b = content.get("bestiary", {}).get(name) or {}
    return int(b.get("hp", 5)) + int(b.get("ac", 12))


# Items that are NOT sensible errand targets - gear, progression, or special
# objects the player should not be asked to farm for a stranger.
_GATHER_EXCLUDE = {
    "Backpack", "Bedroll", "Lantern", "Mirror (small)", "Crowbar", "Hammer",
    "Grappling Hook", "Pole, 10 ft", "Flint and Steel", "Oil (Lantern, 1 pint)",
    "Holy Water, Small Vial", "Case (map or scroll)",
    # Perishables - Monster Meat spoils in 3 ticks, Spoiled Food is worthless;
    # neither is a sensible errand target (the old hardcoded tier avoided them).
    "Monster Meat", "Spoiled Food",
}


def gatherable_items(content, limit=40):
    """Item names that are buyable/lootable CONSUMABLES - the gather/fetch
    target pool. Reagents, provisions, potions, and a few general consumables.
    Skips weapons/armor/gear/quest items (progression, not errands) and an
    explicit exclusion list of special objects."""
    items = content.get("items", {})
    pool = []
    for cat in ("reagents", "provisions", "potions"):
        entries = items.get(cat, [])
        if isinstance(entries, dict):
            entries = list(entries.keys())
        for e in entries:
            name = e.get("name") if isinstance(e, dict) else e
            if name and name not in _GATHER_EXCLUDE:
                pool.append(name)
    # a few genuinely consumable general items (not gear)
    for name in ("Rations, Preserved", "Bottle (Glass)", "Exotic Spices", "Salt"):
        if name not in _GATHER_EXCLUDE:
            pool.append(name)
    # de-dupe, cap
    seen, out = set(), []
    for n in pool:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out[:limit]


# --------------------------------------------------------------------------
# The generator itself.
# --------------------------------------------------------------------------
def _title_for(family, target, rng):
    if family == "slay":
        return rng.choice([
            f"The {target} Problem", f"Cull the {target}",
            f"A {target} Nuisance", f"{target}s in the Dark",
            f"The {target} Menace"])
    if family == "gather":
        return rng.choice([
            f"A Request for {target}", f"{target}, If You Please",
            f"Short on {target}", f"The {target} Errand",
            f"Word from the {target} Trade"])
    if family == "delve":
        return rng.choice([
            f"Downward", f"The Deepening Dark", f"A Delve Below",
            f"What Lies Beneath", f"The Lower Works"])
    if family == "recover":
        return rng.choice([
            f"The Lost {target}", f"Recover the {target}",
            f"{target}, Lost and Found", f"A Retrieval"])
    if family == "discover":
        return rng.choice([
            f"Uncharted", f"A Place Unseen", f"The Forgotten Corner",
            f"Somewhere New", f"Off the Map"])
    return "An Errand"


def _text_for(family, target, count, giver_flavor, rng):
    if family == "slay":
        return rng.choice([
            f"The {target}s have grown bold near {giver_flavor}. Put down {count} of them and the streets breathe easier again.",
            f"Word is the {target}s are multiplying. Cull {count} and I'll see you paid fair.",
            f"{giver_flavor} can't rest while those {target}s are about. {count} of them, and the coast is clear."])
    if family == "gather":
        return rng.choice([
            f"I'm clean out of {target}. Bring me {count} and you'll be first in line next time.",
            f"{giver_flavor} needs {count} of the {target}. Pay's fair, no haggling.",
            f"A customer asked about {target} and I came up short. {count}, dear one, and it's done."])
    if family == "delve":
        return rng.choice([
            f"There's a level down there no one's mapped in living memory. Go down to {target} and mark it. Bring back word.",
            f"The lower works run deeper than the charts admit. Reach level {target} and prove it's there.",
            f"{giver_flavor} says the dark goes further than anyone's measured. Find out how far - level {target}, at least."])
    if family == "recover":
        return rng.choice([
            f"A {target} went missing down below. Find it and bring it up - it belongs to someone who mourns it.",
            f"Lost a {target} in the deep. Retrieve it for me and I won't ask how.",
            f"Something valuable slipped into the dark - a {target}. Recover it and it's yours to keep a portion of."])
    if family == "discover":
        return rng.choice([
            f"There's a place {giver_flavor} has never set foot in. Find it, mark it, and the town owes you one.",
            f"A corner of the dark no one's charted. Seek it out - I'll know when you have.",
            f"{giver_flavor} is curious what lies unturned. Go where no one's gone and come back telling."])
    return "An errand calls."


def generate_quest(content, player, world, rng=None, avoid_families=()):
    """Build ONE procedural quest dict (same shape the quest book consumes).

    content  - dict from load_content()
    player   - player.data dict (position, virtue_ledger)
    world    - the WorldMap (for the seen registry)
    rng      - optional random.Random for deterministic replay
    avoid_families - tuple of families to NOT emit (variety control)

    Returns a quest dict, or None if nothing sensible can be generated.
    """
    rng = rng or random.Random()
    frontier = deepest_floor_visited(player)
    seen = seen_floors(world)

    # --- candidate families, weighted toward the unexplored -------------
    # Delve/discover get a boost when the player has barely scratched the
    # surface; slay/gather/recover are always available.
    families = [f for f in FAMILIES if f not in avoid_families]
    if not families:
        families = list(FAMILIES)
    # Base weights lean COMBAT + GATHER + DELVE (the deepest advertised
    # systems). Discover is a rare seasoning, not a staple - its fallback
    # target is weak and it should not dominate the stream.
    base = {"slay": 3.0, "gather": 2.5, "delve": 2.0, "recover": 1.5, "discover": 0.6}
    weights = []
    for f in families:
        w = base.get(f, 1.0)
        if f in ("delve", "discover") and frontier >= 0:
            w += 1.5   # never delved yet -> a push toward the deep
        elif f == "delve" and len(seen) <= 2:
            w += 1.0   # barely explored -> push deeper
        weights.append(w)
    family = rng.choices(families, weights=weights, k=1)[0]

    # --- pick the band relevant to the player's progress ---------------
    # Mostly near the frontier, occasionally one band deeper (the push).
    if family in ("delve", "discover", "recover") and rng.random() < 0.35:
        band_lo, band_hi = 7, 8   # a stretch quest
    else:
        # band around the frontier
        target_depth = max(1, min(8, abs(frontier) + rng.choice([0, 0, 1])))
        band_lo = max(1, min(7, target_depth))
        band_hi = min(8, band_lo + rng.choice([0, 1]))
    band_name = next((nm for lo, hi, nm in DEPTH_BANDS if lo <= band_lo <= hi), "shallow")

    giver = rng.choice(TEMPLATE_GIVERS)

    # --- build the objective per family ---------------------------------
    objective = None
    title = _title_for(family, "", rng)
    text = ""
    gold = 5

    if family == "slay":
        pool = monsters_for_band(content, band_lo, band_hi)
        if not pool:
            family = "gather"  # fall through
        else:
            # prefer a mid-difficulty monster, scaled count
            pool_sorted = sorted(pool, key=lambda m: monster_difficulty(content, m))
            mid = pool_sorted[len(pool_sorted) // 2]
            count = rng.choice([2, 3, 3, 4])
            objective = {"monster": mid, "count": count}
            title = _title_for("slay", mid, rng)
            text = _text_for("slay", mid, count, giver["flavor"], rng)
            gold = 4 + monster_difficulty(content, mid) // 6 + count

    if family == "gather" and objective is None:
        pool = gatherable_items(content)
        if pool:
            item = rng.choice(pool)
            count = rng.choice([2, 3, 4, 5])
            objective = {"item": item, "qty": count}
            title = _title_for("gather", item, rng)
            text = _text_for("gather", item, count, giver["flavor"], rng)
            gold = 3 + count

    if family == "delve" and objective is None:
        depth = rng.choice([band_lo, band_hi])
        # min_depth: met once the player stands at or below this dungeon level
        # (z = -depth). Verified live off position + virtue-ledger floors.
        objective = {"min_depth": -depth}
        title = _title_for("delve", depth, rng)
        text = _text_for("delve", depth, 1, giver["flavor"], rng)
        gold = 6 + depth * 2

    if family == "recover" and objective is None:
        # A two-step retrieve: delve to a depth AND bring back a specific item.
        # Both steps must be met, so it genuinely pushes the player down.
        pool = gatherable_items(content)
        item = rng.choice(pool) if pool else "Silver Dust"
        depth = rng.choice([band_lo, band_hi])
        objective = {"subs": [
            {"min_depth": -depth},
            {"item": item, "qty": 1},
        ]}
        title = _title_for("recover", item, rng)
        text = _text_for("recover", item, 1, giver["flavor"], rng)
        gold = 8 + depth * 2

    if family == "discover" and objective is None:
        # A genuine exploration objective: reach a dungeon level the player has
        # NOT yet marked seen (per the minimap registry). This pushes into the
        # unknown rather than a town-corner patrol. Uses min_depth, verified
        # against the seen registry + position. If every level is already seen,
        # fall back to the deepest band (still a real delve).
        unseen = [z for z in range(-1, -9, -1) if z not in seen]
        if unseen:
            depth = -min(unseen, key=abs)  # nearest unseen level (absolute smallest)
            depth = abs(depth)
        else:
            depth = rng.choice([band_lo, band_hi])
        objective = {"min_depth": -depth}
        title = _title_for("discover", depth, rng)
        text = _text_for("discover", depth, 1, giver["flavor"], rng)
        gold = 6 + depth * 2

    if objective is None:
        return None

    qid = f"gen_{family}_{rng.randint(0, 10**9):09d}"
    return {
        "id": qid,
        "giver": giver["name"],
        "archetype": family,
        "title": title,
        "text": text,
        "objective": objective,
        "turn_in": "giver",
        "gold": int(gold),
        "procedural": True,
    }
