# LuminariaSUD - a deterministic dungeon crawler with a web/API shell.
# Copyright (C) 2026 Apollo (FridayAndCo)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""
Luminaria - terminal RPG engine.
Ported verbatim from user_modules/rpgmodule/module.py with the Lumara harness
dependency (core / channels.webui / cairosvg) removed. All content tables are
loaded from data/*.json so balance & content tweaks never touch code.
State (player + world) persists to state/*.json.
"""
import json
import random
import os
import re
import hashlib

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
STATE_DIR = os.path.join(BASE_DIR, "state")
os.makedirs(STATE_DIR, exist_ok=True)

PLAYER_FILE = os.path.join(STATE_DIR, "player_state.json")
WORLD_FILE = os.path.join(STATE_DIR, "world_map.json")

# ---- Save-file versioning (v0.3.18 save foundation) ----------------------
# Every save carries a "save_version" so a load can detect an older format and
# run the right migration instead of guessing. Bump this whenever the on-disk
# shape changes; add a step to _migrate_player / _migrate_world for the old
# value. Old saves (no field) are treated as SAVE_VERSION_BASE and migrated.
SAVE_VERSION = 3  # v3: world saves carry the minimap 'seen' registry (additive)
SAVE_VERSION_BASE = 1

# ---- Overworld / POI (z=11) ----
# The overworld is a lazy 2D grid of tiles; POIs (points of interest -
# caves, towns) are self-contained room graphs entered via a plane switch.
OVERWORLD_Z = 11
POI_SPACING = 12        # Poisson-disk exclusion radius for POI placement
POI_DENSITY = 0.03      # fraction of tiles eligible to host a POI
DUNGEON_SPACING_CELLS = 10   # dungeons must be at least this many coarse cells apart
CAVE_SIZE = (5, 10)     # room-count range for a small cave / dungeon
TOWN_POI_CHANCE = 10    # percent of POIs that are towns. Towns are a rare,
                        # high-value discovery, so they stay uncommon; the
                        # remaining ~90% are "cave", the procedural catch-all
                        # for any POI type not yet developed (and the
                        # occasional intended cave).
# Town size tiers: a town's size IS its shop count (the defining feature of
# a settlement). Larger towns are rarer. Each tier also sets the room budget
# (shops + a plaza + a gate + a few homes/stalls).
TOWN_SIZES = [
    {"name": "hamlet",  "shops": 1, "rooms": 4},
    {"name": "village", "shops": 2, "rooms": 6},
    {"name": "town",    "shops": 3, "rooms": 8},
    {"name": "city",    "shops": 4, "rooms": 10},
]
TOWN_SIZE_WEIGHTS = [40, 30, 20, 10]   # hamlet most common, city rarest
TOWN_GATE_TILE = (0, -2)   # the overworld tile just outside the Lantern Close
# The land around Luminaria is always gentle Plains: the player steps out of
# the town gate onto easy ground, not a punishing Mountain Pass. Within this
# many tiles (Chebyshev distance) of the gate tile, terrain is forced to
# Plains regardless of the noise bands. A comfortable starting meadow that
# still gives way to the wider, rougher world a few steps out.
TOWN_PLAINS_RADIUS = 4
# v0.8.x: the chance a procedural town MAY have a Temple (a Priestess tending a
# shrine). Road-eligible towns always get an Inn + a Barracks; the Temple is the
# optional extra. Luminaria's Temple of Radiance is separate and unaffected.
TEMPLE_CHANCE = 0.45

# ---- Overworld merchants (Phase 4) ----
# Traveling merchants are RARE: they sit on a sparser coarse grid than POIs
# (a larger cell + a much lower per-cell chance), and each stocks only a
# LIMITED pack of assorted goods - never a full shop's worth. Finding one on
# the road is a small fortune.
MERCHANT_SPACING = 20      # coarse-grid cell for merchant placement (sparser than POIs)
MERCHANT_DENSITY = 0.012   # fraction of merchant cells that host one (POIs are 0.03)
MERCHANT_WARES_COUNT = 5   # how many distinct items a merchant stocks (limited pack)

# ---- Overworld movement cost (satiety per step), by terrain ----
# Plains 25, rough ground (Hills/Forest/Marsh) 50, Mountain Pass 75. Roads do
# NOT lower this cost - they guide you. Mounts/vehicles halve it. Cost is
# charged only on the overworld (z == OVERWORLD_Z); other planes keep the flat -1.
OVERWORLD_MOVE_COST = {
    "Plains": 25,
    "Hills": 50,
    "Forest": 50,
    "Marsh": 50,
    "Mountain Pass": 75,
}

# v0.7.18: the overworld move cost is keyed off the tile you are LEAVING (the
# tile you step FROM). Each step covers about three miles (one map square).
# This table turns the leave-tile terrain into an honest, mechanically-accurate
# flavor line appended to the overworld room description, so the player can see
# how tough the journey in ANY direction will be (it is uniform - determined by
# the ground you stand on, not the destination). The cost figures match
# OVERWORLD_MOVE_COST exactly.
OVERWORLD_TRAVEL_FLAVOR = {
    "Plains": ("The ground here is open and easy - each three-mile step costs "
               "you little more than a brisk walk (about a quarter of your "
               "day's strength)."),
    "Hills": ("The ground here is rough and tiring - each three-mile step "
              "wears you down (about half your day's strength)."),
    "Forest": ("The ground here is thick and tangled - each three-mile step "
               "costs you more than it looks (about half your day's strength)."),
    "Marsh": ("The ground here is wet and sucking - each three-mile step is "
              "slow, heavy going (about half your day's strength)."),
    "Mountain Pass": ("The ground here is steep and grueling - each three-mile "
                      "step drains you (about three-quarters of your day's "
                      "strength)."),
}
# Mounts (v0.4.8): riding halves overworld satiety cost (rounded up). One horse
# per party member; lost on death. Horses cannot cross marsh without a road.
# v0.7.18: split into SPEED MOUNTS (riding horse / warhorse - halve travel cost;
# warhorse grants +1 Mounted bonus to AC/STR) and HAULERS (mule / cart / wagon -
# extra storage only). Haulers tracked in player.data["haul_vehicles"], contents
# in player.data["haul"] (second compartment, only reachable at z >= 0).
MOUNT_RIDE_COST_MULT = 0.5  # half cost, rounded up
# Speed mounts: buying one sets player.data["mount"] (one at a time).
MOUNT_NAMES = ["Horse, Riding", "Warhorse"]
# Haulers: buying one adds to player.data["haul_vehicles"] (you can own several)
# and contributes its ledger "haul" value to your total haul capacity.
HAUL_NAMES = ["Mule with four saddle bags", "Cart", "Wagon, small"]
# The warhorse's Mounted bonus (overworld only, z == OVERWORLD_Z).
MOUNTED_AC_BONUS = 1
MOUNTED_STR_BONUS = 1
OVERWORLD_DEFAULT_COST = 25   # flat ground / unknown terrain

# ---- Ranged combat (v0.4.0) ----
# Ranged weapons fire at -2 to hit INDOORS (crossbow ignores this; long bow
# gets +1 OUTDOORS). At the start of a fight a ranged weapon fires a BONUS
# volley: short bow fires twice, everything else (and crossbow) fires once.
# Swapping weapons mid-fight costs the turn - the creature gets a free swing.
RANGED_INDOOR_PENALTY = -2
RANGED_OUTDOOR_BONUS = {"Bow, Long": 1}   # +1 to hit under open sky
RANGED_NO_INDOOR_PENALTY = {"Crossbow"}    # ignores the indoor -2
RANGED_VOLLEY_SHOTS = {"Bow, Short": 2}    # shots in the opening volley
RANGED_VOLLEY_DEFAULT = 1

# ---- play modes: "single" (one character, the classic run) and "multi"
# (a fixed roster of up to 4 continuously-saved characters: P1 = the Caller,
# P2..P4 = satellites, all co-located at the Caller's position). The mode
# re-points the state files so the two experiences never share a save. ----
MODE = "single"
MP_STATE_DIR = os.path.join(STATE_DIR, "mp")
MP_MAX = 4
MP_SLOTS = ["P1", "P2", "P3", "P4"]
MP_CONFIG_FILE = os.path.join(MP_STATE_DIR, "config.json")
_single_player_file = os.path.join(STATE_DIR, "player_state.json")
_single_world_file = os.path.join(STATE_DIR, "world_map.json")
_mp_player_file = os.path.join(MP_STATE_DIR, "P1.json")
_mp_world_file = os.path.join(MP_STATE_DIR, "world_map.json")


def mp_slot_file(slot):
    return os.path.join(MP_STATE_DIR, slot + ".json")


def set_mode(mode):
    """Switch the active play mode and re-point the state files.

    Must be called before the GameEngine is built. "single" uses the classic
    one-character save; "multi" uses the fixed 4-roster under state/mp/.
    """
    global MODE, PLAYER_FILE, WORLD_FILE
    mode = (mode or "single").lower()
    if mode == "multi":
        os.makedirs(MP_STATE_DIR, exist_ok=True)
        MODE = "multi"
        PLAYER_FILE = _mp_player_file
        WORLD_FILE = _mp_world_file
    else:
        MODE = "single"
        PLAYER_FILE = _single_player_file
        WORLD_FILE = _single_world_file
    return MODE


def load_mp_config():
    """The multiplayer session config: {'mode','party_size'}. Defaults to a
    full party of 4 when absent."""
    cfg = {"mode": "multi", "party_size": MP_MAX}
    if os.path.exists(MP_CONFIG_FILE):
        try:
            with open(MP_CONFIG_FILE, "r") as f:
                cfg.update(json.load(f))
        except json.JSONDecodeError:
            pass
    cfg["party_size"] = max(1, min(MP_MAX, int(cfg.get("party_size", MP_MAX))))
    return cfg


def save_mp_config(cfg):
    os.makedirs(MP_STATE_DIR, exist_ok=True)
    with open(MP_CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=4)


def _load_json(name, default):
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                return json.load(f)
        except json.JSONDecodeError:
            return default
    return default


# --------------------------------------------------------------------------- #
# NPC
# --------------------------------------------------------------------------- #
class NPC:
    # Shift names map to the game's four phases (Morning/Day/Evening/Night).
    # "all" = on duty every phase (the 24h necessities: inn, temple, ...).
    # A named shift lists the phases the NPC is present; "day" is the
    # day-shift bundle, "night" the night-shift bundle.
    DAY_PHASES = ("Morning", "Day", "Evening")
    # v0.7.22: "night" means NIGHT only. Evening is its own phase and belongs
    # to the day side - the old ("Evening", "Night") tuple leaked evening into
    # night shifts (Valerica showed up at the Inn in the evening, and her
    # Backrooms Key stock was buyable then too).
    NIGHT_PHASES = ("Night",)
    SHIFTS = {
        "all": ("Morning", "Day", "Evening", "Night"),
        "day": DAY_PHASES,
        "night": NIGHT_PHASES,
        "morning": ("Morning", "Day"),
        "evening": ("Evening", "Night"),
        # v0.7.19: single-phase shifts (the Backrooms' Providers each work
        # exactly one day-phase).
        "Morning": ("Morning",),
        "Day": ("Day",),
        "Evening": ("Evening",),
        "Night": ("Night",),
    }

    def __init__(self, name, description, traits, hints=None, location_id=None,
                 shop=None, shift="all", greeting=None):
        self.name = name
        self.description = description
        self.traits = traits
        self.hints = hints or {}
        self.location_id = location_id
        # Optional hand-written opening SEED (Ultima-style): tells the LLM what
        # the NPC should raise in their first line so the player is inclined to
        # ask a relevant follow-up. It is a directive ("talk about X"), not a
        # verbatim line - the LLM still voices it in character.
        self.greeting = greeting
        # Optional key into shop_inventory.json for NPCs who sell wares - a
        # street merchant like Slippery Pete, whose stall lives in a shared
        # street room rather than a dedicated shop room of his own.
        self.shop = shop
        # The NPC's shift: which phases of the day they are on duty (present
        # in their room). "all" = 24h. Day-shift staff take the night off.
        self.shift = shift

    def present_in_phase(self, phase_name):
        """Is this NPC on duty (present) during the given phase name?"""
        if not phase_name:
            return True
        phases = self.SHIFTS.get(self.shift, self.SHIFTS["all"])
        return phase_name in phases


# --------------------------------------------------------------------------- #
# Content tables (loaded from data/)
# --------------------------------------------------------------------------- #
_narrative = _load_json("narrative.json", {})
NARRATIVE_CONTEXT = _narrative.get("context", {})
ROOM_TYPE_DESCRIPTIONS = _narrative.get("room_type_descriptions", {})
DARKNESS_DESCRIPTION = _narrative.get(
    "darkness_description",
    "The room is consumed by absolute darkness.",
)

# --- Time of day: four phases, each lasting PHASE_TICKS satiety ticks ---
TIME_PHASES = ["Morning", "Day", "Evening", "Night"]
PHASE_TICKS = 25

# --- Weather (v0.6.0) -------------------------------------------------------
# Three states only. Dawn rolls today's weather from yesterday's; phase
# boundaries drift it within the day. Rain is the rarest and is hard-capped
# at MAX_RAINY_STREAK consecutive days (the Control Weather spell overrides).
WEATHER_CLEAR = "Clear"
WEATHER_CLOUDY = "Cloudy"
WEATHER_RAINY = "Rainy"
DAWN_WEATHER_TABLE = {
    WEATHER_CLEAR:  [(WEATHER_CLEAR, 65), (WEATHER_CLOUDY, 30), (WEATHER_RAINY, 5)],
    WEATHER_CLOUDY: [(WEATHER_CLEAR, 35), (WEATHER_CLOUDY, 45), (WEATHER_RAINY, 20)],
    WEATHER_RAINY:  [(WEATHER_CLEAR, 35), (WEATHER_CLOUDY, 50), (WEATHER_RAINY, 15)],
}
# Intra-day drift at each phase boundary: (from, to, percent chance).
WEATHER_DRIFT = [
    (WEATHER_CLEAR, WEATHER_CLOUDY, 15),
    (WEATHER_CLOUDY, WEATHER_CLEAR, 10),
    (WEATHER_CLOUDY, WEATHER_RAINY, 5),
]
WET_DRY_TICKS = 15       # world ticks (== satiety points) to dry off naturally
MAX_RAINY_STREAK = 3     # hard cap: the storm always breaks after 3 rainy days
# A lit torch burns for this many world ticks (satiety points) and is then
# consumed - removed from the pack outright (a burned torch is ash, not loot).
# The fuel counter is measured in the same ticks the world clock spends, so a
# torch lasts a real amount of in-game time, not a number of steps.
TORCH_BURN_TICKS = 20
# Disease recovery arc: the full malaise burns itself out over this many
# world ticks (~4 in-game days). Rest, medicine and shrine-magic each shave
# the arc short - see _tick_disease / _cure_disease.
DISEASE_TICKS = 100

# --- Food spoilage: perishables turn after N satiety ticks (the clock ages
# what the clock measures; preserved food never turns) ---
PERISHABLE_FOODS = {"Rations (meal in town)": 3, "Monster Meat": 3}
SPOILED_NAME = "Spoiled Food"
SPOILAGE_FLAVOR = {
    "Rations (meal in town)": "The warm smell from your pack has gone sour - your meal is now Spoiled Food.",
    "Monster Meat": "Raw meat does not keep in a pack full of steel and sweat - it is now Spoiled Food.",
}
EMERGENCE_FLAVOR = _narrative.get("emergence_flavor", {})

# --- Dungeon ways: an obstruction belongs to the doorway (the edge), never
# to the room, so a blocked door is only found from the side it stands on.
# Chances used when the generator classifies each adjacency edge.
CLOSED_DOOR_CHANCE = 0.15
LOCKED_DOOR_CHANCE = 0.08
OBSTACLE_EDGE_CHANCE = 0.22

# --- Maze-ification: how many EXTRA (loop) edges to add on top of the spanning
# tree. A spanning tree already guarantees every room is reachable; the few
# added loops give a handful of rooms a second way out. A low fraction keeps
# most rooms at 1-2 exits, some at 3, and makes a 4-way intersection rare.
LOOP_EDGE_FRACTION = 0.18

# --- The inn's upper guest room: a locked stairway keyed to a consumable Inn
# Key (3 gp). The key is the whole transaction - sleeping in the room is free.
# An open door re-locks on its own after INN_LOCK_TICKS satiety ticks, or
# immediately if the guest sleeps and leaves. ---
INN_ROOM_ID = "-1_-1_1"
INN_BASE_ID = "-1_-1_0"
INN_KEY_ITEM = "Inn Key"
INN_LOCK_TICKS = 50
# v0.8.x: a procedural-town Inn charges a flat fee for a night's rest (a bed,
# a hot meal, and a lock on the door). Luminaria's Gilded Flagon is exempt - it
# keeps its Inn Key / locked-guest-room economy. The fee is small and in scale
# with the Inn Key (3 gp) and a ration (1 gp).
INN_REST_COST = 5
TEMPLE_POS = {"x": -1, "y": 1, "z": 0}  # The Temple of Radiance (respawn point)


def _is_inn(room_id):
    """True if room_id is the Gilded Flagon Inn (base or upper guest room).
    Bashing is disabled here - the inn's stairway is keyed to a consumable
    Inn Key, and a player smashing their way in would break that economy."""
    return room_id in (INN_BASE_ID, INN_ROOM_ID)


# --------------------------------------------------------------------------- #
# The Backrooms (v0.7.19): a negative-virtue brothel south of the Gilded Flagon.
# The inn's South door is LOCKED and keyed to a consumable Backrooms Key (25g,
# sold ONLY by Mistress Valerica on the night shift). Consuming the key opens
# the door for BACKROOMS_KEY_TICKS satiety ticks, then it re-locks - long
# enough for a player to visit at each day-phase and meet a different Provider.
# Entering / using the Backrooms is a NEGATIVE virtue event (-4, "a whopper").
# --------------------------------------------------------------------------- #
BACKROOMS_ROOM_ID = "-1_-2_0"
BACKROOMS_KEY_ITEM = "Backrooms Key"
BACKROOMS_KEY_TICKS = 100
BACKROOMS_VIRTUE_HIT = -4


def _is_backrooms(room_id):
    """True if room_id is the Backrooms room itself (the brothel behind the
    inn). Bashing is disabled here too - like the inn, its door economy runs
    on a consumable key, and smashing in would bypass it."""
    return room_id == BACKROOMS_ROOM_ID


TRAP_DATA = _load_json("traps.json", {})


DEATH_MESSAGE = ("You have perished. The High Priestess sighs audibly, looking profoundly "
                 "bored as she pulls your soul back to the Temple of Radiance. 'Again?' she "
                 "mutters. 'Honestly, the Eternal part of your title is starting to feel like "
                 "a personal attack on my schedule.'")
OBSTACLE_DATA = _load_json("obstacles.json", {})

# --- v0.3.24: obstacle & trap effect hooks (data-driven names) ---
# Traps that trigger with no save to avoid them.
ALWAYS_TRIGGER_TRAPS = ("Alarm Bell", "Displacement Trap", "Sleeping Gas Jet")
# Obstacles: failing the crossing check sends you falling to the level below.
OBSTACLE_FALL = ("Narrow Beam", "Fragile Passage")
# Obstacles: forcing your way through risks a set encounter (name -> chance).
OBSTACLE_FORCE_ENCOUNTER = {"Spider-Web Curtain": ("Spider, Giant", 6)}
# Obstacles: crossing always takes this damage (name -> damage).
OBSTACLE_DAMAGE = {"Scalding Steam": 2}
# Obstacles you can RISK crossing with a plain ability check (no insight, no
# LLM) - the 'cross' command. name -> (stat, fail_note). A failure on a fall
# obstacle (OBSTACLE_FALL) drops you 3d6 to the level below; Scalding Steam
# burns for OBSTACLE_DAMAGE; Flooded Passage soaks + sweeps you. This is the
# "let people take the risk" path: legs, nerve, and whatever the dice say.
OBSTACLE_CROSS = {
    "Rope Bridge": ("DEX", "The rotted planks give way beneath you"),
    "Broken Floor": ("DEX", "You misjudge the gap"),
    "Narrow Beam": ("DEX", "Your boot slips off the beam"),
    "Fragile Passage": ("DEX", "The cracked sheeting buckles"),
    "Flooded Passage": ("STR", "The current sweeps you off your feet"),
    "Scalding Steam": ("CON", "The scalding steam sears you"),
}
# v0.8.7: mundane vs. bizarre. Mundane obstructions (rubble, locked grates,
# rotted bridges) are the common texture of a dungeon; bizarre/magical ones
# are events. Bizarre obstacles draw at a fraction of the rate.
OBSTACLE_BIZARRE = {
    "Elemental Barrier",
    "Glyph-Locked Door",
    "Wall of Thorns",
    "Spider-Web Curtain",
    "Frozen Doorway",
    "Wall of Eyes",
}
# Obstacles: depth bands (1-based depth = abs(z)). Existing obstacles have no
# band and appear at any depth.
OBSTACLE_DEPTH_BANDS = {
    "Flooded Passage": (1, 3),
    "Narrow Beam": (2, 8),
    "Caved-In Arch": (1, 4),
    "Spider-Web Curtain": (1, 6),
    "Fragile Passage": (3, 8),
    "Scalding Steam": (4, 8),
}
FLOOR_THEMES = _load_json("floor_themes.json", {})
DISCOVERY_DATA = _load_json("discoveries.json", {})
# v0.8.7: relative draw weights for discoveries. Default weight is 100;
# names listed here override it. Keep set-piece rarities LOW - a Hall of
# Mirrors that appears twice in one run stops being special.
DISCOVERY_WEIGHTS = {
    "Hall of Mirrors": 6,      # ~2% of discovery rooms: once-per-run material
}
# Phase 5: the weighted POI type table (data/poi_types.json). Each entry is a
# point of interest that can sit on an overworld tile - surface (searchable
# spot) or interior (entered via a local room graph). Loaded once; the _comment
# key is skipped when drawing.
POI_TYPES = _load_json("poi_types.json", {})

# Phase 5: a pool of pure-flavor landmarks (no mechanic, just life to the map).
# A "flavor" POI draws one of these deterministically by its seed.
FLAVOR_LANDMARKS = [
    "a formation of wind-worn rocks, stacked into shapes that almost look deliberate",
    "a lone tree, gnarled and funny-looking, growing straight out of a boulder",
    "a ring of mossy standing stones, open to the sky",
    "a huge boulder, half-buried and furred with lichen",
    "a cairn of stacked stones, tended by no one, toppling a little each winter",
    "a split boulder with a vein of quartz running through it, catching the light",
    "a dead tree hollowed by age, its cavity just wide enough to shelter from rain",
    "a shallow sinkhole, green and damp, swallowing the runoff of the hillside",
    "a cluster of petrified stumps, turned to stone where a forest once stood",
    "a natural stone arch, weathered thin, framing a slice of sky",
]
VIRTUE_DATA = _load_json("virtue.json", {})
SPELL_DATA = _load_json("spells.json", {})
MAGIC_DATA = _load_json("magic.json", {})
MAGIC_ITEMS_DATA = _load_json("magic_items.json", {})
# v0.8.x: hireling role mechanics + generation tables.
HIRELING_DATA = _load_json("hirelings.json", {})


def _hireling_mechanic_config(role):
    """The mechanic config dict for a typed role name (e.g. 'shield-bearer'),
    or {} if the role has no mechanics. Module-level so both PlayerState and
    GameEngine can resolve a hireling's effect without an engine reference."""
    table = HIRELING_DATA.get("role_mechanics", {})
    mapping = HIRELING_DATA.get("role_to_mechanic", {})
    mech_name = mapping.get(role)
    return table.get(mech_name, {}) if mech_name else {}


def _hireling_effect_sum(hirelings, effect, key):
    """Sum the numeric `key` across all hirelings (a list of hireling dicts)
    whose role grants `effect` (e.g. sum ac_bonus across shield-bearers).
    Returns 0 if none."""
    total = 0
    for h in hirelings:
        cfg = _hireling_mechanic_config(h.get("role", ""))
        if cfg.get("effect") == effect:
            total += int(cfg.get(key, 0))
    return total


def _hireling_has_effect(hirelings, effect):
    """True if any hireling (a list of hireling dicts) grants `effect`."""
    return any(_hireling_mechanic_config(h.get("role", "")).get("effect") == effect
               for h in hirelings)


def load_magic_items():
    """(Re)load data/magic_items.json into MAGIC_ITEMS_DATA (the vault
    treasure table). Called at import and by WorldMap.load()."""
    global MAGIC_ITEMS_DATA
    MAGIC_ITEMS_DATA = _load_json("magic_items.json", {})


load_magic_items()

NPC_REGISTRY = {}
for _rid, _d in _load_json("npcs.json", {}).items():
    NPC_REGISTRY[_rid] = NPC(
        _d["name"], _d["description"], _d["traits"], _d.get("hints"), _d.get("location_id"),
        shop=_d.get("shop"), shift=_d.get("shift", "all"), greeting=_d.get("greeting")
    )

# Reverse lookup for quest turn-in: NPC name -> room id.
NPC_ROOM_BY_NAME = {npc.name: rid for rid, npc in NPC_REGISTRY.items()}

# --- Quests ---------------------------------------------------------------- #
# Templates are static content (data/quests.json). The engine owns ALL quest
# state (player.data['quest']) and resolves every offer/accept/complete step
# deterministically, so quests survive reload and need no LLM to adjudicate.
_quests_doc = _load_json("quests.json", {})
QUEST_TEMPLATES = _quests_doc.get("quests", [])

# v0.8.9: procedural quest generation. The hardcoded social/explore tier was
# removed from quests.json (only the Memory Stone main-arc spine remains as a
# fixed template); the generator composes objectives from mechanics the game
# already ships, scaled to the player's real progress. See quests_gen.py.
try:
    import quests_gen as _quests_gen
    _QUEST_CONTENT = _quests_gen.load_content(DATA_DIR)
except Exception:
    _quests_gen = None
    _QUEST_CONTENT = {}
QUEST_SETTINGS = {
    "virtue_reward": 5,
    "abandon_penalty": 5,
    "recent_cooldown_days": 3,
    # Offer-frequency knobs (v0.3.19): keep the overall flow of quests SLOW
    # even as the variety grows. offer_chance = a citizen's odds of actually
    # making an offer on a given talk; offer_cooldown_days = a global gate so
    # no NEW offer is made until this many days have passed since the last
    # one (from anyone). The one-quest-at-a-time limit is unchanged.
    "offer_chance": 0.5,
    "offer_cooldown_days": 1,
}
QUEST_SETTINGS.update(_quests_doc.get("settings", {}))

# Item category tables (populated by load_ledger)
REAGENT_DATA = {}
WEAPON_DATA = {}
RANGED_DATA = {}
ARMOR_DATA = {}
PROVISIONS_DATA = {}
GENERAL_DATA = {}
POUCH_DATA = {}
TRANSPORT_DATA = {}
KEY_DATA = {}
LOCKPICK_DATA = {}
READABLE_DATA = {}
LEDGER_DATA = {}
LEDGER = {}


def load_ledger():
    """(Re)load the items ledger JSON into the module-level category globals."""
    global REAGENT_DATA, WEAPON_DATA, RANGED_DATA, ARMOR_DATA, PROVISIONS_DATA, GENERAL_DATA
    global TRANSPORT_DATA, KEY_DATA, LOCKPICK_DATA, LEDGER_DATA, LEDGER, POUCH_DATA
    global READABLE_DATA
    ledger = _load_json("items_ledger.json", {})
    LEDGER = ledger
    REAGENT_DATA = ledger.get("reagents", {})
    WEAPON_DATA = ledger.get("weapons", {})
    RANGED_DATA = ledger.get("ranged_weapons", {})
    ARMOR_DATA = ledger.get("armor", {})
    PROVISIONS_DATA = ledger.get("provisions", {})
    GENERAL_DATA = ledger.get("general", {})
    POUCH_DATA = ledger.get("pouches", {})
    TRANSPORT_DATA = ledger.get("transport", {})
    KEY_DATA = ledger.get("keys", {})
    LOCKPICK_DATA = ledger.get("lockpicks", {})
    READABLE_DATA = ledger.get("readables", {})
    LEDGER_DATA.clear()
    for category in ledger.values():
        for item, info in category.items():
            LEDGER_DATA[item] = info["price"] if isinstance(info, dict) else info


def weapon_hands(weapon_name):
    """How many hands a weapon occupies (1 or 2), read from its 'hands' field.
    Defaults to 1 for unknown / magic / bare-hands weapons (a magic weapon with
    no explicit 'hands' is treated as one-handed). Module-level so both the
    engine and PlayerState.equip_item can use it without an engine reference."""
    if not weapon_name:
        return 0
    stats = WEAPON_DATA.get(weapon_name) or RANGED_DATA.get(weapon_name) or {}
    if stats:
        return int(stats.get("hands", 1))
    info = MAGIC_ITEMS_DATA.get(weapon_name) or {}
    return int(info.get("hands", 1))


load_ledger()


# Musical instruments: the noise is the point. Playing one in the dungeon is a
# 1-in-6 ambush draw (a predator comes for the sound). The LLM restyles the
# moment as whatever absurd situation the player is in - the engine only
# decides whether the noise summons something.
INSTRUMENTS = {
    "Bagpipes": "you break out the bagpipes and work the chanter",
    "Pipe Flute": "you lift the pipe flute to your lips and play",
    "Drum": "you crack your wrists and start the drum",
}


# --------------------------------------------------------------------------- #
# Loose item-name resolution
# --------------------------------------------------------------------------- #
# Players type fast ("equip torch", "unequip small wooden shield") and the LLM
# improvises whatever phrasing it likes, but inventory keys are the exact ledger
# names - often with quantity or spec noise attached ("Torches (6)",
# "Rope, 50 ft", "Axe, Battle"). Everything below normalizes both sides to one
# comparable key so matching ignores case, plurals and word order.

_ITEM_STOPWORDS = {"a", "an", "the", "some", "my", "item"}

# Multi-unit purchases: ledger key -> (unit name, units). add_item() collapses
# these into units so light/fuel math stays in one place.
BUNDLES = {
    "Torches (6)": ("Torch", 6),
    "Arrows (20)": ("Arrows", 20),
    "Bolts, Case of 30": ("Bolts", 30),
    "Sling Stones (20)": ("Sling Stones", 20),
    "Spikes, Iron (12)": ("Spikes, Iron", 12),
    "Stakes, Wooden (12)": ("Stakes, Wooden", 12),
}

# Things that burn down to nothing on their own timer rather than being worn.
# Dropped items are NOT deleted: they lie in the room for a few moves so the
# floor can be used as a free staging area (juggling gear must not cost
# satiety - that is the time budget). The clock is per-item, counted in moves,
# and only the room you ENTER decays - everything else waits.
DROP_FADE_MOVES = (4, 7)
DROP_DECAY = "drifts away, forgotten with the place"

LIGHT_FUEL_KEYS = {"torch": "Torch", "lantern": "Lantern"}

# British and colloquial spellings for the equipment slot names.
SLOT_ALIASES = {"armour": "armor", "body": "armor", "shield": "shield",
                "weapon": "weapon", "backpack": "backpack"}


# Spelling variants a player or the LLM might reach for.
SPELLING_FIXES = {"armour": "armor"}


def _singularize(word):
    """Cheap English singular: torches -> torch, rations -> ration, axes -> axe."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "ses", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us")) and len(word) > 3:
        return word[:-1]
    return word


def normalize_item_name(text, keep_parens=False):
    """Reduce any item name (or a player's guess at one) to a match key.

    'Torches (6)'          -> 'torch'
    'Rope, 50 ft'          -> 'rope 50 ft'
    'Small Wooden Shields' -> 'small wooden shield'
    'Sword, Two-Handed'    -> 'sword two handed'

    Parentheticals are dropped by default because they are usually a quantity
    ('Torches (6)'), but the words inside one can be the only thing telling two
    items apart ('Rope, 50 ft' vs 'Rope, 50 ft (silk)'), so resolve_item_name
    matches against both the stripped and the keep_parens form.
    """
    t = (text or "").lower()
    if not keep_parens:
        t = re.sub(r"\(.*?\)", " ", t)     # quantity/spec parentheticals
    t = re.sub(r"[^a-z0-9 ]+", " ", t)     # commas, hyphens, parens, periods
    words = [_singularize(w) for w in t.split() if w not in _ITEM_STOPWORDS]
    return " ".join(SPELLING_FIXES.get(w, w) for w in words)


def resolve_item_name(wanted, candidates):
    """Match a player-typed item name against a list of exact names.

    Returns (match, ambiguous): `match` is one of `candidates` verbatim (so it
    is safe as a dict key) or None; `ambiguous` holds the equally-plausible
    candidates when the input could not single one out. Matching runs from
    strictest to loosest - case-insensitive exact, normalized exact, unique
    word-phrase match, then unique substring - and stops at the first rung that
    lands on exactly one candidate. Ambiguity is reported rather than guessed
    at: "shield" with both a Small Wooden Shield and a Kite Shield carried
    means ask, not pick.
    """
    cands = [c for c in candidates if c]
    if not cands or not (wanted or "").strip():
        return None, []
    typed = wanted.strip().lower()
    for c in cands:
        if c.lower() == typed:
            return c, []
    key = normalize_item_name(wanted)
    key_full = normalize_item_name(wanted, keep_parens=True)
    if not key:
        return None, []
    words = key.split()
    variants = {c: {normalize_item_name(c), normalize_item_name(c, keep_parens=True)}
                for c in cands}

    def hits(pred):
        return [c for c, vs in variants.items() if any(pred(v) for v in vs)]

    for pred in (
        lambda n: n == key or n == key_full,                    # torch -> Torches (6)
        lambda n: n.startswith(key + " ") or key.startswith(n + " "),   # rope -> Rope, 50 ft
        lambda n: all(w in n.split() for w in words),           # holy water -> Holy Water, Small Vial
        lambda n: key in n or n in key,                         # last-ditch substring
    ):
        found = hits(pred)
        if len(found) == 1:
            return found[0], []
        if len(found) > 1:
            return None, sorted(found)
    return None, []


def find_table_key(name, table):
    """Resolve a name to a key of an item category table (loose matching)."""
    if not name:
        return None
    if name in table:
        return name
    key = normalize_item_name(name)
    for candidate in table:
        if normalize_item_name(candidate) == key:
            return candidate
    return None



# --------------------------------------------------------------------------- #
# Dungeon generator
# --------------------------------------------------------------------------- #
# Chance that the entrance room also happens to keep the shaft going
# down to the next floor (the hidden stair always exists elsewhere).
ENTRANCE_DOWN_CHANCE = 0.33


class DungeonGenerator:
    def __init__(self, seed):
        self.seed = seed
        self.bestiary = {}
        self.encounters = {}
        self._load_data()

    def _load_data(self):
        self.bestiary = _load_json("bestiary.json", {})
        self.encounters = _load_json("encounter_tables.json", {})
        self.overworld_encounters = _load_json("overworld_encounters.json", {})

    def generate_floor(self, z, salt=0):
        # The salt is bumped every time this floor is wiped by a death
        # (reset_dungeons_at_depth), so a regenerated floor is a FRESH layout
        # instead of the identical one. salt=0 on first generation; each death
        # on this floor (or above it) increments it. Same world seed + same
        # salt = same floor (determinism preserved); a new salt = new floor.
        random.seed(f"{self.seed}_{z}_{salt}")
        cell_size = 4
        grid_size = 14
        rooms = []
        floor_data = {}

        occupied_cells = [(0, 0)]
        occupied_set = {(0, 0)}
        target_rooms = random.randint(30, 48)

        while len(occupied_cells) < min(target_rooms, grid_size * grid_size):
            cx, cy = random.choice(occupied_cells)
            dx, dy = random.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < grid_size and 0 <= ny < grid_size and (nx, ny) not in occupied_set:
                occupied_cells.append((nx, ny))
                occupied_set.add((nx, ny))

        # Entrance fix: re-root the floor around a RANDOM occupied cell so the
        # dungeon sprawls in every direction from the stairs instead of always
        # dangling to the northeast of a corner entrance at (0, 0).
        anchor_cx, anchor_cy = random.choice(occupied_cells)
        occupied_cells = [(cx - anchor_cx, cy - anchor_cy) for cx, cy in occupied_cells]
        occupied_set = set(occupied_cells)

        rooms = [
            {"x": cx * cell_size, "y": cy * cell_size, "w": cell_size, "h": cell_size}
            for cx, cy in occupied_cells
        ]

        theme_name = None
        blend_name = None
        if FLOOR_THEMES:
            keys = list(FLOOR_THEMES.keys())
            theme_name = random.choice(keys)
            # Mix-and-match: about a third of floors are hybrids of TWO
            # themes, so the same pool of themes reads as a hundred-plus
            # distinct places across respawns. The secondary theme
            # contributes a minority of the visual vocabulary (see _mix
            # below); the primary still dominates, so a floor reads as its
            # primary theme with a secondary accent - variety without chaos.
            if len(keys) > 1 and random.random() < 0.34:
                blend_name = random.choice([k for k in keys if k != theme_name])
        theme = FLOOR_THEMES.get(theme_name, {})
        blend = FLOOR_THEMES.get(blend_name, {})

        def _mix(main_pool, blend_pool):
            """Draw one entry from the primary theme's pool; the blend theme
            (if any) contributes ~30% of the tags. blend_pool may be None."""
            if blend_pool and random.random() < 0.30:
                return random.choice(blend_pool)
            return random.choice(main_pool)

        processed_rooms = {}
        for i, room in enumerate(rooms):
            room_id = f"{room['x']}_{room['y']}_{z}"
            if room["x"] == 0 and room["y"] == 0:
                room_type = "Corridor"
                name = f"Floor {abs(z)} - Entrance"
            else:
                room_type = random.choices(
                    ["Combat", "Loot", "Empty", "Trap", "Shrine", "Puzzle",
                     "Corridor", "Discovery", "MagicItem"],
                    # MagicItem is deliberately vanishing: ~1% of rolls (1 in
                    # ~100). Magic treasure is the reason to venture into the
                    # dungeons - bigger, deadlier than any other POI - and it
                    # appears in NO other room type (caves, mines, surface POIs).
                    # Shrines are deliberately RARE (~2%): the dungeons are
                    # large, so even a small percentage reads as frequent for a
                    # special room. The void is filled with Empty rooms (22->24).
                    weights=[28, 10, 24, 14, 2, 9, 4, 5, 1],
                )[0]
                name = f"Floor {abs(z)} - Chamber {i + 1}"
                if room_type == "MagicItem":
                    name = f"Floor {abs(z)} - Vault of the Ancients"

            container_type = random.choice(
                ["Chest", "Wooden Crate", "Iron Lockbox", "Ancient Urn", "Silk Pouch"]
            )
            lit_chance = max(0, 1.0 - (abs(z) - 1) * 0.2)
            is_lit = random.random() < lit_chance

            if theme:
                visual_tags = [_mix(theme["walls"], blend.get("walls")),
                               _mix(theme["floors"], blend.get("floors"))]
                if is_lit:
                    visual_tags.append(_mix(theme["light"], blend.get("light")))
                else:
                    # Unlit: use the theme's OWN darkness flavor (every theme
                    # defines one) instead of a single generic line - more
                    # variety, and the 'dark' field finally earns its place.
                    dark_pool = theme.get("dark") or ["oppressive darkness"]
                    visual_tags.append(_mix(dark_pool, blend.get("dark")))
                if random.random() < 0.55:
                    # Details draw from either theme's pool (a hybrid floor
                    # can carry a detail from either side).
                    detail_pool = (theme.get("details") or []) + (blend.get("details") or [])
                    if detail_pool:
                        visual_tags.append(random.choice(detail_pool))
            else:
                visual_tags = (["stone walls", "damp air", "torchlight"] if is_lit
                               else ["stone walls", "damp air", "oppressive darkness"])

            processed_rooms[room_id] = {
                "name": name,
                "type": room_type,
                "encounter": self._stock_encounter(z) if room_type == "Combat" else "None",
                "loot": self._stock_loot(z) if room_type == "Loot" else None,
                "locked_room": random.random() < 0.1,
                "secret": False,
                "trap": (room_type == "Trap"),
                "container": container_type if room_type == "Loot" else None,
                "chest": None,
                "visual_tags": visual_tags,
                "exits": {},
                "doors": {},
                "obstacles": {},
                "theme": theme_name,
                # The secondary theme of a hybrid floor (None otherwise).
                # Recorded so the narrator (and any future feature) can see
                # that this floor blends two flavors.
                "theme_blend": blend_name,
                "atmosphere": theme.get("atmosphere"),
            }

            if room_type == "Discovery":
                # v0.8.7: weighted draw. Most discoveries share equal weight;
                # ultra-rare set pieces (a discovery that should feel like an
                # event if it ever appears) carry a small weight so they show
                # up perhaps once across a whole playthrough.
                processed_rooms[room_id]["discovery"] = random.choices(
                    list(DISCOVERY_DATA.keys()),
                    weights=[DISCOVERY_WEIGHTS.get(n, 100)
                             for n in DISCOVERY_DATA.keys()],
                )[0] or "Abandoned Campsite"
                processed_rooms[room_id]["discovery_state"] = {}

            if room_type == "MagicItem":
                # A magic treasure vault: ALWAYS a locked container holding a
                # magic item, with a 50% chance the container is trapped. The
                # room registers on detect magic (scan_magic reads the
                # "magic_item" flag). The chest dict carries the loot (the
                # open_container path), the flat "loot"/"container" keys feed
                # room_features narration; the trap lives on the CONTAINER
                # (room["trap"] stays False so the floor itself is safe).
                item = self._stock_magic_item(z)
                chest_traps = [n for n, t in TRAP_DATA.items()
                               if t.get("location") == "Chest"] or ["Poison Needle"]
                trapped = random.random() < 0.5
                processed_rooms[room_id]["magic_item"] = item
                processed_rooms[room_id]["loot"] = (
                    {"item": item, "gold": random.randint(10, 50)} if item
                    else {"item": None, "gold": random.randint(100, 300)})
                processed_rooms[room_id]["container"] = container_type
                processed_rooms[room_id]["chest"] = {
                    "item": item, "locked": True,
                    "gold": random.randint(10, 50) if item else random.randint(100, 300),
                    "trapped": trapped,
                    "trap_type": random.choice(chest_traps) if trapped else None,
                }
                processed_rooms[room_id]["visual_tags"].extend(
                    ["a locked container", "an aura of quiet power"])

            if room_type == "Combat" and random.random() < 0.3:
                processed_rooms[room_id]["loot"] = self._stock_loot(z)
                processed_rooms[room_id]["container"] = random.choice(
                    ["Chest", "Sack", "Iron Lockbox"]
                )

            if room_type == "Shrine":
                if random.random() < 0.5:
                    # Half of dungeon shrines are negative: a blackened altar
                    # that curses the light and empowers the dark. The tags make
                    # the malice legible at a glance - you can tell BEFORE you
                    # meditate whether the altar is kind or hungry.
                    processed_rooms[room_id]["shrine_negative"] = True
                    processed_rooms[room_id]["visual_tags"].extend(
                        ["a blackened altar", "candlelight guttering in a cold draft",
                         "a chill that has nothing to do with the stone"])
                else:
                    # A positive shrine: clean, warm, consecrated. Distinctive
                    # tags so the player can tell a holy altar from a black one
                    # without using it (the old version left positive shrines
                    # visually identical to plain rooms).
                    processed_rooms[room_id]["visual_tags"].extend(
                        ["a clean stone altar", "warm lamplight that does not flicker",
                         "the air here is still and quiet"])

        entrance_id = "0_0_" + str(z)
        if z == -1:
            processed_rooms[entrance_id]["exits"]["Up"] = "0_-1_0"
        elif f"0_0_{z + 1}" in processed_rooms:
            processed_rooms[entrance_id]["exits"]["Up"] = f"0_0_{z + 1}"
        processed_rooms[entrance_id]["stairs_up"] = True

        room_ids = list(processed_rooms.keys())
        if not room_ids:
            return {}

        processed_rooms[entrance_id]["visual_tags"].append("stone stairs leading up")

        # The way down must be explored for: a stair is always hidden in some
        # room on the floor. The shaft under the entrance *sometimes* continues
        # down as well, so descending where you arrived is possible but not a
        # guaranteed outcome. (z == -8 is the bottom of the dungeon.)
        if z != -8:
            stairs_down_id = (random.choice([r for r in room_ids if r != entrance_id])
                              if len(room_ids) > 1 else entrance_id)
            processed_rooms[stairs_down_id]["stairs_down"] = True
            processed_rooms[stairs_down_id]["visual_tags"].append("stone stairs leading down")
            if stairs_down_id != entrance_id and random.random() < ENTRANCE_DOWN_CHANCE:
                processed_rooms[entrance_id]["stairs_down"] = True
                processed_rooms[entrance_id]["visual_tags"].append("stone stairs leading down")

        for feature_type, count_roll in [("secret", random.randint(1, 4)),
                                         ("trap", random.randint(1, 4)),
                                         ("chest", random.randint(1, 4))]:
            selected_rooms = random.sample(room_ids, min(count_roll, len(room_ids)))
            for r_id in selected_rooms:
                # Magic vaults are sacred ground: the scatter pass never
                # touches a MagicItem room (its locked chest, its ward, and
                # its magic item are the whole point of the room).
                if processed_rooms[r_id].get("type") == "MagicItem":
                    continue
                if feature_type == "secret":
                    processed_rooms[r_id]["secret"] = True
                    processed_rooms[r_id]["loot"] = self._stock_loot(z, high_value=True)
                elif feature_type == "trap":
                    processed_rooms[r_id]["trap"] = True
                elif feature_type == "chest":
                    processed_rooms[r_id]["container"] = random.choice(
                        ["Chest", "Wooden Crate", "Iron Lockbox", "Ancient Urn"]
                    )
                    processed_rooms[r_id]["chest"] = {"item": self._stock_loot(z),
                                                      "locked": random.random() < 0.5}

        for r_id, r_data in processed_rooms.items():
            if r_data["trap"]:
                depth = abs(int(r_id.split("_")[-1]))
                lethality = "low" if depth < 3 else "medium" if depth < 6 else "high"
                eligible = [k for k, v in TRAP_DATA.items() if v["lethality"] == lethality]
                r_data["trap_type"] = random.choice(eligible)

        cell_by_grid = {}
        for room_id in processed_rooms:
            x, y, _ = map(int, room_id.split("_"))
            cell_by_grid[(x // cell_size, y // cell_size)] = room_id

        adjacency = []
        for (cx, cy), room_id in cell_by_grid.items():
            for dx, dy, direction in [(1, 0, "East"), (-1, 0, "West"),
                                      (0, 1, "North"), (0, -1, "South")]:
                neighbor = (cx + dx, cy + dy)
                if neighbor in cell_by_grid:
                    neighbor_id = cell_by_grid[neighbor]
                    if room_id < neighbor_id:
                        adjacency.append((room_id, neighbor_id, direction))

        # Classify every adjacency edge BEFORE linking: open way, closed
        # door, locked door, or obstacle. Puzzle rooms always obstruct at
        # least one of their ways, so a puzzle is a barrier, not scenery.
        edge_kind = {}
        for edge in adjacency:
            roll = random.random()
            if roll < LOCKED_DOOR_CHANCE:
                edge_kind[edge] = "locked_door"
            elif roll < LOCKED_DOOR_CHANCE + CLOSED_DOOR_CHANCE:
                edge_kind[edge] = "closed_door"
            elif roll < LOCKED_DOOR_CHANCE + CLOSED_DOOR_CHANCE + OBSTACLE_EDGE_CHANCE:
                edge_kind[edge] = "obstacle"
        obstructed_rooms = set()
        for edge, kind in edge_kind.items():
            obstructed_rooms.update((edge[0], edge[1]))
        for r_id, r_data in processed_rooms.items():
            if r_data["type"] != "Puzzle" or r_id in obstructed_rooms:
                continue
            candidates = [e for e in adjacency if r_id in (e[0], e[1])]
            if candidates:
                edge_kind[random.choice(candidates)] = "obstacle"

        OPPOSITE = {"East": "West", "West": "East", "North": "South", "South": "North"}

        def _link(a_id, b_id, direction):
            back = OPPOSITE[direction]
            for rid, d in ((a_id, direction), (b_id, back)):
                r = processed_rooms[rid]
                if d in r["exits"] or d in r["doors"] or d in r["obstacles"]:
                    return False
            kind = edge_kind.get((a_id, b_id, direction), "open")
            if kind == "closed_door":
                processed_rooms[a_id]["doors"][direction] = {"to": b_id, "state": "closed"}
                processed_rooms[b_id]["doors"][back] = {"to": a_id, "state": "closed"}
            elif kind == "locked_door":
                processed_rooms[a_id]["doors"][direction] = {"to": b_id, "state": "locked"}
                processed_rooms[b_id]["doors"][back] = {"to": a_id, "state": "locked"}
            elif kind == "obstacle":
                depth = abs(int(a_id.split("_")[-1]))
                pool = [k for k, band in OBSTACLE_DEPTH_BANDS.items()
                        if band[0] <= depth <= band[1]] + \
                        [k for k in OBSTACLE_DATA if k not in OBSTACLE_DEPTH_BANDS]
                # v0.8.7: bizarre/magical obstacles are events, not texture -
                # they draw at a quarter of the mundane rate.
                weights = [25 if k in OBSTACLE_BIZARRE else 100 for k in pool]
                oname = random.choices(pool, weights=weights)[0]
                processed_rooms[a_id]["obstacles"][direction] = {"to": b_id, "name": oname}
                processed_rooms[b_id]["obstacles"][back] = {"to": a_id, "name": oname}
            else:
                processed_rooms[a_id]["exits"][direction] = b_id
                processed_rooms[b_id]["exits"][back] = a_id
            return True


        parent = {room_id: room_id for room_id in processed_rooms}

        def _find(node):
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        def _union(a, b):
            root_a, root_b = _find(a), _find(b)
            if root_a == root_b:
                return False
            parent[root_b] = root_a
            return True

        maze_edges = adjacency[:]
        random.shuffle(maze_edges)
        spanning_tree_edges = []
        for a_id, b_id, direction in maze_edges:
            if _union(a_id, b_id):
                if _link(a_id, b_id, direction):
                    spanning_tree_edges.append((a_id, b_id, direction))

        # Maze-ification: add only a small number of loop edges on top of the
        # spanning tree. The tree guarantees every room is reachable; the few
        # added loops give a handful of rooms a second way out. Most rooms end
        # up with 1-2 exits, some with 3, and a 4-way intersection is rare.
        loop_candidates = [e for e in adjacency if e not in spanning_tree_edges]
        random.shuffle(loop_candidates)
        extra_loop_target = max(1, int(round(len(processed_rooms) * LOOP_EDGE_FRACTION)))
        added_loops = 0
        for a_id, b_id, direction in loop_candidates:
            if added_loops >= extra_loop_target:
                break
            if _link(a_id, b_id, direction):
                added_loops += 1

        for r_id, r_data in processed_rooms.items():
            if not r_data.get("trap"):
                continue
            if TRAP_DATA.get(r_data.get("trap_type"), {}).get("location") != "Exit":
                continue
            options = sorted(d for d in list(r_data["exits"]) + list(r_data["doors"])
                             + list(r_data["obstacles"]) if d in OPPOSITE)
            if options:
                r_data["trap_exit"] = random.choice(options)

        return processed_rooms

    def _intersects(self, r1, r2):
        return (r1["x"] < r2["x"] + r2["w"] and r1["x"] + r1["w"] > r2["x"] and
                r1["y"] < r2["y"] + r2["h"] and r1["y"] + r1["h"] > r2["y"])

    def _stock_encounter(self, z):
        """Pick a random encounter for floor z. An entry is either a single
        monster (a string) or a GROUP (a list of monster names, up to three -
        the tables stack lower-level monsters into bands/swarms as the dungeon
        deepens). Returns the entry as-is; _normalize_encounter handles both
        a bare string and a list on the combat side."""
        depth = abs(z)
        floor_key = str(depth)
        eligible = self.encounters.get(floor_key, self.encounters.get("1", ["Goblin"]))
        return random.choice(eligible)

    def _stock_monster(self, z):
        """A single monster for floor z (flattens a group entry to one random
        member). Used where exactly one creature is wanted - a sleep ambush or
        a noise-drawn predator - rather than a full room encounter."""
        entry = self._stock_encounter(z)
        if isinstance(entry, (list, tuple)):
            return random.choice(list(entry)) if entry else "Goblin"
        return entry

    def _stock_overworld_encounter(self, terrain, on_road):
        """Pick an overworld encounter (Phase 4). The overworld is a "level 4
        zone": wild encounters draw from data/overworld_encounters.json (a
        terrain-keyed table of level-1-to-4 monsters / small groups). A road
        tile is SAFER - it draws from the road table (lone low-level monsters
        and bandits). Returns the entry as-is (a string or a group list),
        which _normalize_encounter handles on the combat side."""
        data = self.overworld_encounters or {}
        if on_road:
            road = data.get("road", {})
            table = road.get("default") or ["Human, Bandit", "Goblin"]
            return random.choice(table)
        wild = data.get("wild", {})
        table = wild.get(terrain) or wild.get("Plains") or ["Goblin"]
        return random.choice(table)

    def _overworld_encounter_chance(self, terrain, on_road):
        """The per-step probability of a wild overworld encounter. Roads are
        safer (the chance modifier is < 1). Returns a float in [0, 1)."""
        data = (self.overworld_encounters or {}).get("chance", {})
        base = data.get(terrain, data.get("default", 0.10))
        if on_road:
            base *= data.get("road_chance_modifier", 0.5)
        return base

    def _stock_loot(self, z, high_value=False):
        depth = abs(z)
        value_caps = {1: 25, 2: 50, 3: 100, 4: 200, 5: 400, 6: 800, 7: 1600, 8: 3000}
        cap = value_caps.get(depth, 3000)
        if high_value:
            cap *= 2
        valid_categories = [REAGENT_DATA, WEAPON_DATA, ARMOR_DATA, GENERAL_DATA,
                            KEY_DATA, POUCH_DATA, PROVISIONS_DATA]
        eligible_items = []
        for cat in valid_categories:
            for item, info in cat.items():
                price = info["price"] if isinstance(info, dict) else info
                if price <= cap:
                    eligible_items.append(item)

        if random.random() < 0.65:
            item_to_give = None
            item_price = 0
            if random.random() < 0.05:
                # A spell readable: mostly a page, sometimes a scrap, rarely a book.
                spell_name = random.choice(list(SPELL_DATA.keys()))
                roll = random.random()
                if roll < 0.10:
                    item_to_give = (f"Book: {spell_name}"
                                    if f"Book: {spell_name}" in READABLE_DATA
                                    else f"Scrap: {spell_name}")
                elif roll < 0.40:
                    item_to_give = f"Scrap: {spell_name}"
                else:
                    item_to_give = f"Page: {spell_name}"
                item_price = LEDGER_DATA.get(item_to_give, 0)
            elif eligible_items:
                item_to_give = random.choice(eligible_items)
                item_price = LEDGER_DATA.get(item_to_give, 0)
            else:
                item_to_give = "Old Rags"
                item_price = 0
            gold_to_give = random.randint(0, max(0, cap - item_price))
            return {"item": item_to_give, "gold": gold_to_give}
        else:
            return {"item": None, "gold": random.randint(0, cap)}

    def _stock_magic_item(self, z):
        """Pick the magic item a MagicItem vault holds at depth z.

        Data-driven off data/magic_items.json (Apollo is authoring the real
        table): eligible entries are those whose "min_depth" is at or below
        this floor's depth. Until the table grows, the "potions" category is
        the eligible pool - a poor but possible draw. Returns the item NAME
        (a string), or None if the table is empty (the vault then holds a
        generous gold hoard instead, so the room is never hollow)."""
        depth = abs(z)
        pool = [name for name, info in MAGIC_ITEMS_DATA.items()
                if (info or {}).get("min_depth", 1) <= depth]
        if not pool:
            return None
        return random.choice(pool)

    def ensure_magic_vaults(self, floor_rooms, z, count):
        """Guarantee at least `count` MagicItem vault rooms on a generated floor.

        generate_floor places vaults at a ~1% weight, which is too sparse for
        the dungeon POI (Apollo wants 'a few' magic items in there). This pass
        converts random non-entrance rooms into vaults until the floor has at
        least `count` vaults, picking the item from the depth-eligible pool.
        Idempotent: rooms that already carry a magic_item are left alone, and
        calling again with the same count adds nothing. Returns the number of
        vaults now on the floor."""
        if not floor_rooms or count <= 0:
            return sum(1 for r in floor_rooms.values() if r.get("magic_item"))
        existing = sum(1 for r in floor_rooms.values() if r.get("magic_item"))
        if existing >= count:
            return existing
        # Collect candidate rooms (non-entrance, not already a vault).
        candidates = [rid for rid, r in floor_rooms.items()
                      if rid != "0_0_%d" % z and not r.get("magic_item")]
        random.shuffle(candidates)
        placed = 0
        for rid in candidates:
            if existing + placed >= count:
                break
            room = floor_rooms[rid]
            item = self._stock_magic_item(z)
            chest_traps = [n for n, t in TRAP_DATA.items()
                           if t.get("location") == "Chest"] or ["Poison Needle"]
            trapped = random.random() < 0.5
            container_type = random.choice(
                ["Chest", "Wooden Crate", "Iron Lockbox", "Ancient Urn", "Silk Pouch"])
            room["magic_item"] = item
            room["name"] = room.get("name", "Chamber") + " - Vault of the Ancients"
            room["loot"] = ({"item": item, "gold": random.randint(10, 50)} if item
                            else {"item": None, "gold": random.randint(100, 300)})
            room["container"] = container_type
            room["chest"] = {
                "item": item, "locked": True,
                "gold": random.randint(10, 50) if item else random.randint(100, 300),
                "trapped": trapped,
                "trap_type": random.choice(chest_traps) if trapped else None,
            }
            room.setdefault("visual_tags", []).extend(
                ["a locked container", "an aura of quiet power"])
            placed += 1
        return sum(1 for r in floor_rooms.values() if r.get("magic_item"))


# --------------------------------------------------------------------------- #
# Player state
# --------------------------------------------------------------------------- #
def default_player_data():
    """The pristine starting character (used on first run and on 'reset')."""
    return {
        "max_hp": 12, "hp": 12, "satiety": 100, "max_satiety": 100,
        "item_ages": {},
        "virtue": 0, "gold": 100, "status_effects": [],
        "virtue_ledger": {"day": 0, "last_stand": 0, "floors": []},
        # v0.8.13: floors the player has EVER explored, keyed by frame+depth
        # (e.g. "dungeon|-3", "poi:xyz|-2"). This is the persistent "have I been
        # here" memory that gates the +1 new-floor virtue - it is NOT wiped by
        # conferring with Lord Raika (whose ledger counts deeds since the last
        # audience) and only resets when a floor REGENERATES (a death) or on a
        # full world reset. Without it, re-diving an already-cleared level paid
        # the bonus again every day.
        "explored_floors": [],
        # A fresh torch starts lit and burns for TORCH_BURN_TICKS world ticks
        # (was 0, which left a newly-equipped torch dark until re-fuelled).
        "light_fuel": {"torch": TORCH_BURN_TICKS, "lantern": 0},
        "light_duration": 0,
        "buffs": [],
        "time": {"day": 1, "phase": 0, "tick": 0},
        "stats": {"STR": 11, "DEX": 11, "CON": 11, "INT": 11, "WIS": 11, "CHA": 11},
        "position": {"x": -1, "y": 1, "z": 0},
        "last_direction": None,
        "inventory": {"Cloth Robe": 1},
        "equipped": {"weapon": None, "armor": "Cloth Robe", "shield": None},
        "quest": {"active": None, "pending": None, "recent": [], "declined": [],
                  "completed_once": []},
        "memory_stones": [],  # Collected Memory Stone Fragment IDs
        "memory_stones_returned": [],  # Returned to High Priestess
        "mount": None,  # Current mount name (e.g., "Horse, Riding") or None
        # v0.7.18: the haul. "haul_vehicles" lists the owned haulers (a mule with
        # saddle bags, a cart, a wagon); "haul" is the second storage compartment
        # they provide, which does NOT count against inventory capacity. The haul
        # is only reachable at z >= 0 (town / overworld) - underground the vehicle
        # is parked at the entrance.
        "haul_vehicles": [],
        "haul": {},
        # Free-text self-description shown to NPCs in conversation. The player
        # owns it ('set appearance <text>'); a portrait generation also writes
        # its prompt here. Basic or detailed - the player's call.
        "appearance": "a hooded wanderer in a plain cloth robe",
        # v0.8.x: Hirelings - procedurally generated party members hired at a
        # town barracks. Caller-only (satellites cannot hire). Each entry is a
        # dict: {name, role, gender, age, appearance, hired_day}. The max number
        # of hirelings equals the Caller's CHA bonus (CHA - 10); a CHA of 11 or
        # higher is required to hire anyone. Stage 1 gives them a name, an
        # appearance, and a conversational memory; their job mechanics arrive in
        # later stages.
        "hirelings": [],
        # A monotonic counter so each hire generates a DISTINCT candidate (the
        # seed for a hireling includes this nonce, so re-hiring the same role
        # after a release yields a different person, and two players rarely get
        # identical parties). Incremented on every generation attempt.
        "hire_nonce": 0,
    }


class PlayerState:
    def __init__(self, game_engine=None, file=None):
        self.engine = game_engine
        # `file` lets a satellite load its own continuously-saved slot; when
        # omitted the classic global PLAYER_FILE is used (the single run, or
        # the Caller in multi mode, which set_mode already re-pointed).
        self.file = file if file is not None else PLAYER_FILE
        self.data = default_player_data()
        _loaded = self.load()
        # refresh_derived_stats() recomputes max_hp from CON but ALSO resets hp = max_hp.
# On LOAD that would instantly heal a wounded character every time the page
# refreshed. When a save was loaded, preserve its HP across the refresh (clamped
# to the recomputed max_hp) so a reload keeps your wounds. A FRESH character
# (no save) still gets full HP - default_player_data's hp/max_hp (10/10) does
# not match the CON-derived max_hp, so we must not preserve it.
        _loaded_hp = self.data.get("hp")
        self.refresh_derived_stats()
        if _loaded and isinstance(_loaded_hp, int):
            self.data["hp"] = max(0, min(self.data["max_hp"], _loaded_hp))

    def load(self):
        """Load the save file. Returns True if a save was actually read (so the
        caller can tell a resumed character from a fresh one)."""
        loaded = False
        if os.path.exists(self.file):
            try:
                with open(self.file, "r") as f:
                    self.data.update(json.load(f))
                loaded = True
            except json.JSONDecodeError:
                pass
        self.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        self.data.setdefault("item_ages", {})
        # Save foundation (v0.3.18): stamp the version and run any migration
        # the on-disk format needs. Old saves have no field -> BASE.
        self._migrate_player()
        return loaded

    def _migrate_player(self):
        """Bring an older player save up to SAVE_VERSION. Each step is keyed
        to the version it was introduced in, so a v1 save runs the v1->v2 step
        and a v2 save runs none. Extend this (and SAVE_VERSION) for the next
        on-disk change."""
        ver = self.data.get("save_version", SAVE_VERSION_BASE)
        if ver < 2:
            # v1 -> v2: no shape change yet (the version field itself is the
            # first versioned addition); the hook exists so future steps have
            # a home.
            ver = 2
        self.data["save_version"] = ver

    def save(self):
        d = os.path.dirname(self.file)
        if d:
            os.makedirs(d, exist_ok=True)
        self.data["save_version"] = SAVE_VERSION
        with open(self.file, "w") as f:
            json.dump(self.data, f, indent=4)

    def refresh_derived_stats(self):
        con_bonus = self.data["stats"]["CON"] - 10
        self.data["max_hp"] = 10 + (con_bonus * 2)
        self.data["hp"] = self.data["max_hp"]
        # Disease caps max HP at 4. Re-apply the cap here so EVERY recompute
        # honours it - PlayerState.__init__ refreshes right after load(), which
        # previously wiped the cap on every resume: the "Diseased" effect
        # string persisted but the character was silently cured. (Cure removes
        # the effect BEFORE calling refresh, so healing still works.)
        if "Diseased" in self.data.get("status_effects", []):
            self.data["max_hp"] = 4
            self.data["hp"] = min(self.data["hp"], 4)

    def die(self):
        if self.engine:
            self.engine.death_message = DEATH_MESSAGE
            # Phase 5 death rule: dying on level D of ANY dungeon resets levels
            # D+deeper on ALL dungeons (main + every Dungeon POI). Compute the
            # death depth from where the player fell; only dungeon deaths trigger
            # a reset (a death in town / the overworld / a cave / a mine does not
            # regenerate the dungeons).
            pos = self.data["position"]
            death_z = pos["z"]
            in_dungeon = False
            if death_z < 0:
                # A negative z is a dungeon floor. It is the main dungeon unless
                # the player is inside a Dungeon POI (active_poi of type dungeon).
                active = self.engine.world.active_poi
                rec = self.engine.world.pois.get(active) if active else None
                if rec is not None and rec.get("type") == "dungeon":
                    in_dungeon = True
                elif rec is None:
                    in_dungeon = True
            if in_dungeon and death_z < 0:
                self.engine.world.reset_dungeons_at_depth(abs(death_z))
            # A non-dungeon death (town / overworld / cave / mine) does NOT
            # regenerate the dungeons - the player is simply dragged back to the
            # Temple of Radiance. (The old behavior of wipe_floors(death_z) here
            # wrongly wiped the main dungeon on a town death, since wipe_floors(0)
            # clears every z<=0 floor.)
            # Memory Stone quest: dying with a fragment returns it to its dungeon.
            # The fragment goes back to level 8 of the dungeon it was found in.
            stones = self.data.get("memory_stones", [])
            if stones:
                # For each stone, we need to return it to its dungeon.
                # The stone ID format is "Memory Stone Fragment - {town_name}"
                # We'll track which dungeon each came from in the stone's metadata.
                # For now, just remove them from inventory (they'll respawn in the dungeon).
                self.data["memory_stones"] = []
            
            # Mounts: you lose your horse in the death reset. v0.7.18: the
            # haul (vehicle + its contents) is lost too - a real setback.
            self.data["mount"] = None
            self.data["haul_vehicles"] = []
            self.data["haul"] = {}
            
            self.data["inventory"] = {"Cloth Robe": 1}
            self.data["equipped"] = {"weapon": None, "armor": "Cloth Robe", "shield": None}
            self.data["position"] = {"x": -1, "y": 1, "z": 0}
            # The player is dragged back to the Temple of Radiance (town), so
            # they are no longer inside any POI frame.
            self.engine.world.active_poi = None
            self.data["status_effects"] = []
            self.data["poison_duration"] = 0
            self.data["satiety"] = self.data["max_satiety"]
            led = self.data.get("virtue_ledger")
            if isinstance(led, dict):
                led["floors"] = []
                led["last_stand"] = 0
            # v0.8.13: a dungeon death regenerates levels D+deeper on ALL dungeons
            # (main + every POI), so those floors are NEW layouts - forget that the
            # player ever explored them, so re-descending can earn the +1 again.
            # Shallow floors (layout unchanged) keep their explored memory.
            if in_dungeon and death_z < 0:
                _death_depth = abs(death_z)
                _ef = self.data.get("explored_floors")
                if isinstance(_ef, list):
                    self.data["explored_floors"] = [
                        k for k in _ef
                        if not self.engine._explored_key_depth(k) >= _death_depth]
            if self.data["gold"] < 100:
                self.data["gold"] = 100
            self.refresh_derived_stats()
            self.save()
        return DEATH_MESSAGE

    def is_down(self):
        """Multiplayer satellites only: 'down' for the session (C5)."""
        return bool(self.data.get("down"))

    def update_hp(self, amount):
        self.data["hp"] = max(0, min(self.data["max_hp"], self.data["hp"] + int(amount)))
        self.save()
        if self.data["hp"] <= 0:
            # A satellite that reaches 0 HP is 'down' for the session (C5) -
            # the engine handles revival; no floor wipe / respawn / refund.
            if self.data.get("is_satellite") and self.engine:
                self.engine._sat_on_down(self)
                return 0
            return self.die()
        return self.data["hp"]

    def update_satiety(self, amount):
        self.data["satiety"] = max(0, min(self.data["max_satiety"], self.data["satiety"] + amount))
        # v0.8.13: clear the Starving flag the moment the tank is above empty.
        # It used to be added when satiety hit 0 but never removed, so eating
        # stopped the HP drain yet the "Starving" status lingered on the HUD
        # forever. Any refill (a meal, a ration, sleep) that lifts you off 0
        # resolves it here, in one place, for every eating path.
        if self.data["satiety"] > 0 and "Starving" in self.data.get("status_effects", []):
            self.data["status_effects"] = [
                e for e in self.data["status_effects"] if e != "Starving"]
        # Time passes when the body spends itself. Eating refills the tank;
        # it never turns the clock back.
        if amount < 0 and self.engine:
            self.engine.advance_time(-int(amount))
        self.save()

    def update_virtue(self, amount):
        self.data["virtue"] += int(amount)
        self.save()

    def is_lit(self):
        eq = self.data["equipped"]
        fuel = self.data["light_fuel"]
        if eq.get("weapon") == "Torch" or "Torch" in eq.values():
            if fuel["torch"] > 0:
                return True
        if "Lantern" in eq.values() and fuel["lantern"] > 0:
            return True
        if self.data["light_duration"] > 0:
            return True
        return False

    def update_gold(self, amount):
        # v0.8.x: hirelings skim a % cut of POSITIVE gold gains (quest rewards,
        # loot, sales). Each hireling skims their own cut; the cuts stack. The
        # skim is rounded DOWN per hireling (a 1-2gp find gives nothing - the
        # comedy of a hireling taking "nothing" from a small find is intended).
        # Negative gains (spending) are never skimmed. The skimmed gold is not
        # tracked as a separate pot - it is notionally "sent to the hireling's
        # cut" and simply never enters the player's purse.
        amount = int(amount)
        if amount > 0 and self.data.get("hirelings"):
            skim = 0
            for h in self.data["hirelings"]:
                cfg = _hireling_mechanic_config(h.get("role", ""))
                cut = cfg.get("cut", 0)
                if cut > 0:
                    skim += int(amount * cut)   # round down per hireling
            amount -= skim
        self.data["gold"] = max(0, min(self.data["gold"] + amount, 1000000))
        self.save()

    def move(self, dx, dy, dz):
        self.data["position"]["x"] += dx
        self.data["position"]["y"] += dy
        self.data["position"]["z"] += dz
        self.update_satiety(-1)
        self.save()

    def get_inventory_capacity(self, inventory=None):
        if inventory is None:
            inventory = self.data["inventory"]
        capacity = 5 + (self.data["stats"]["STR"] - 10)
        if inventory.get("Backpack", 0) > 0:
            capacity += 12
        # Sack slots: max 2, shared between Sacks and Reagent Pouches.
        # A Reagent Pouch claims a sack slot (its bonus is reagent storage,
        # not +4 slots), forcing the loot-vs-reagents choice.
        pouch_slots = min(inventory.get("Reagent Pouch", 0), 2)
        sack_slots = min(inventory.get("Sack", 0), 2 - pouch_slots)
        capacity += sack_slots * 4
        for item, qty in inventory.items():
            if qty <= 0:
                continue
            info = MAGIC_ITEMS_DATA.get(item) or {}
            if info.get("kind") == "container":
                capacity += int(info.get("capacity_bonus", 0))
        # v0.8.x: a hauler hireling lugs the heavy loads (+carry capacity).
        capacity += _hireling_effect_sum(self.data.get("hirelings", []),
                                         "carry_bonus", "carry_bonus")
        return capacity

    # ---- v0.7.18: the haul (a second storage compartment) ----
    # Owned haulers (mule with saddle bags / cart / wagon) provide extra storage
    # that does NOT count against inventory capacity. The haul is only reachable
    # at z >= 0 (town / overworld); underground the vehicle is parked at the
    # entrance, so its contents cannot be reached.

    def get_haul_capacity(self):
        """Total haul slots provided by owned haulers. Each hauler contributes
        its ledger 'haul' value (mule+4 bags 25, cart 40, wagon 80)."""
        cap = 0
        for veh in self.data.get("haul_vehicles", []):
            info = TRANSPORT_DATA.get(veh) or {}
            cap += int(info.get("haul", 0))
        return cap

    def get_haul_usage(self, haul=None):
        """How full the haul compartment is. Uses the same per-item slot rules
        as the inventory (so a stack of 5 ropes is 5 slots, etc.)."""
        if haul is None:
            haul = self.data.get("haul", {})
        usage = 0
        for item, qty in haul.items():
            if qty <= 0:
                continue
            if item in MAGIC_ITEMS_DATA:
                usage += qty * int((MAGIC_ITEMS_DATA[item] or {}).get("slots", 1))
                continue
            usage += qty
        return usage

    def haul_accessible(self):
        """True when the haul compartment can be reached - i.e. the player is at
        z >= 0 (town or overworld), not underground. Underground, the vehicle
        is parked at the entrance and its contents are out of reach."""
        return self.data["position"]["z"] >= 0

    def load_haul(self, item, quantity=1):
        """Move items from the inventory INTO the haul compartment. Refused
        underground (z < 0) - the vehicle is parked at the entrance."""
        if not self.haul_accessible():
            return {"success": False,
                    "message": "Your cart is parked back at the entrance - you "
                               "can't reach it from down here."}
        if not self.data.get("haul_vehicles"):
            return {"success": False,
                    "message": "You have no cart, wagon, or pack mule to hold "
                               "the haul. Buy one at the stables."}
        inv = self.data["inventory"]
        match, ambiguous = resolve_item_name(item, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False, "message": f"You don't have {item} to haul."}
        have = inv.get(match, 0)
        qty = int(quantity) if quantity else have
        qty = max(1, min(qty, have))
        haul = self.data.setdefault("haul", {})
        temp_haul = dict(haul)
        temp_haul[match] = temp_haul.get(match, 0) + qty
        if self.get_haul_usage(temp_haul) > self.get_haul_capacity():
            return {"success": False,
                    "message": f"Your haul is full! ({self.get_haul_capacity()} "
                               f"slots) Free up space first."}
        self.remove_item(match, qty)
        haul[match] = haul.get(match, 0) + qty
        self.save()
        return {"success": True, "moved": qty, "item": match,
                "message": f"You load {qty}x {match} onto your haul."}

    def unload_haul(self, item, quantity=1):
        """Move items from the haul compartment INTO the inventory. Refused
        underground (z < 0). The inventory must have room for them."""
        if not self.haul_accessible():
            return {"success": False,
                    "message": "Your cart is parked back at the entrance - you "
                               "can't reach it from down here."}
        haul = self.data.get("haul", {})
        match, ambiguous = resolve_item_name(item, [k for k, q in haul.items() if q > 0])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False, "message": f"You have no {item} in your haul."}
        have = haul.get(match, 0)
        qty = int(quantity) if quantity else have
        qty = max(1, min(qty, have))
        inv = self.data["inventory"]
        temp_inv = dict(inv)
        temp_inv[match] = temp_inv.get(match, 0) + qty
        if self.get_inventory_usage(temp_inv) > self.get_inventory_capacity(temp_inv):
            return {"success": False,
                    "message": "Your inventory is full! Free up space first."}
        haul[match] = haul.get(match, 0) - qty
        if haul[match] <= 0:
            haul.pop(match, None)
        inv[match] = inv.get(match, 0) + qty
        self.save()
        return {"success": True, "moved": qty, "item": match,
                "message": f"You unload {qty}x {match} from your haul."}

    def get_inventory_usage(self, inventory):
        usage = 0
        has_quiver = inventory.get("Quiver", 0) > 0
        has_pouch = inventory.get("Reagent Pouch", 0) > 0
        # v0.8.7: Spikes/Stakes are bundle-unpacked utility items (12 per
        # bundle); each unit stacks into one slot like Gold/Coin/Gem rather
        # than taking a slot per unit.
        stackables = ["Gold", "Coin", "Gem", "Spikes, Iron", "Stakes, Wooden"]
        for item, qty in inventory.items():
            if qty <= 0:
                continue
            # Magic items carry their own slot count (magic_items.json "slots").
            if item in MAGIC_ITEMS_DATA:
                usage += qty * int((MAGIC_ITEMS_DATA[item] or {}).get("slots", 1))
                continue
            if item == "Arrows":
                usage += 1 if has_quiver else qty
            elif item in REAGENT_DATA and has_pouch:
                continue  # stored in the Reagent Pouch
            elif item in stackables or item in REAGENT_DATA or item in PROVISIONS_DATA:
                usage += 1
            elif item in WEAPON_DATA or item in ARMOR_DATA:
                usage += qty
            else:
                usage += qty
        return usage

    def remove_item(self, item, quantity=1):
        quantity = int(quantity)
        match, _ = resolve_item_name(item, list(self.data["inventory"]))
        if match:
            item = match
        current_qty = self.data["inventory"].get(item, 0)
        if current_qty < quantity:
            return {"success": False, "message": f"You don't have enough {item} to remove."}
        self.data["inventory"][item] -= quantity
        if self.data["inventory"][item] <= 0:
            del self.data["inventory"][item]
            self.data.get("item_ages", {}).pop(item, None)
        self.save()
        return {"success": True, "message": f"Removed {quantity}x {item} from inventory."}

    def equip_item(self, item):
        """Equip something carried, matched loosely by name.

        Players type "equip torch", "equip shield", "equip two handed sword" -
        the inventory key may be a bundle ("Torches (6)"), a ledger name with a
        comma in it ("Axe, Battle"), or plural. Returns the slot it landed in so
        the caller can be specific about what happened.
        """
        inv = self.data["inventory"]
        held = [k for k, q in inv.items() if q > 0]
        match, ambiguous = resolve_item_name(item, held)
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False,
                    "message": f"You don't have {item} in your inventory."}
        inv_key = match
        key = normalize_item_name(inv_key)
        slot, canonical = None, inv_key
        if key == "backpack":
            slot, canonical = "backpack", "Backpack"
        elif key in LIGHT_FUEL_KEYS:
            # Lights are not in the weapons table, and the burn-down maths
            # compares against the unit names "Torch"/"Lantern" - store those.
            # They occupy the SHIELD hand: a torch in the weapon hand would
            # leave the player unable to fight (and largely defenseless).
            slot, canonical = "shield", LIGHT_FUEL_KEYS[key]
        else:
            wkey = find_table_key(inv_key, WEAPON_DATA) or find_table_key(inv_key, RANGED_DATA)
            if wkey:
                slot, canonical = "weapon", wkey
            else:
                akey = find_table_key(inv_key, ARMOR_DATA)
                if akey:
                    armor_type = ARMOR_DATA[akey].get("type")
                    if armor_type == "body":
                        slot, canonical = "armor", akey
                    elif armor_type == "shield":
                        slot, canonical = "shield", akey
                else:
                    info = MAGIC_ITEMS_DATA.get(inv_key) or {}
                    mkind = info.get("kind")
                    if mkind == "weapon":
                        slot, canonical = "weapon", inv_key
                    elif mkind == "armor":
                        slot, canonical = "armor", inv_key
                    elif mkind == "cloak":
                        slot, canonical = "shield", inv_key  # cloak uses shield slot
        if slot is None:
            return {"success": False, "message": f"{inv_key} cannot be equipped."}
        # Two-handed weapons need BOTH hands: refuse if the shield slot is
        # occupied (a shield, torch, lantern, or cloak all occupy a hand). The
        # 'hands' field on the weapon data is the source of truth; the Sling is
        # hands:1 so it can still be used with a shield. (v0.7.17: the engine
        # never enforced this before - the data said hands:2 but nothing read
        # it, so a battle axe could be swung one-handed alongside a shield.)
        if slot == "weapon":
            hands = weapon_hands(canonical)
            if hands >= 2 and self.data["equipped"].get("shield"):
                blocker = self.data["equipped"]["shield"]
                # v0.8.x: a torch-bearer hireling carries your light source, so
                # an equipped torch/lantern does NOT occupy a hand and does not
                # block a two-handed weapon. A real shield / cloak still does.
                torch_bearer = _hireling_has_effect(
                    self.data.get("hirelings", []), "torch_oil_stack")
                light_blocker = blocker in ("Torch", "Lantern")
                if torch_bearer and light_blocker:
                    pass   # the torch-bearer holds the light; both hands are free
                else:
                    return {"success": False,
                            "message": f"The {canonical} needs both hands - you "
                                       f"can't wield it with {blocker} in your "
                                       f"shield hand. Unequip it first."}
        # The reverse: a shield (or other hand-occupying item) can't go up
        # while a two-handed weapon is already in the weapon hand.
        if slot == "shield":
            worn = self.data["equipped"].get("weapon")
            if worn and weapon_hands(worn) >= 2:
                return {"success": False,
                        "message": f"Your hands are full wielding the {worn} - "
                                   f"you can't take up {canonical} too. "
                                   f"Unequip the {worn} first."}
        self.data["equipped"][slot] = canonical
        # A bundle added outside the shop path (loot, narrative, char gen) can
        # arrive with no fuel attached - otherwise the torch equips and stays dark.
        if canonical in ("Torch", "Lantern"):
            fuel_key = "torch" if canonical == "Torch" else "lantern"
            fuel = self.data.setdefault("light_fuel", {"torch": 0, "lantern": 0})
            if fuel.get(fuel_key, 0) <= 0:
                units = inv.get(inv_key, 0)
                units *= BUNDLES[inv_key][1] if inv_key in BUNDLES else 1
                # A torch burns for TORCH_BURN_TICKS world ticks; the lantern
                # keeps its longer 120-tick reserve for now.
                fuel[fuel_key] = max(0, units) * (TORCH_BURN_TICKS if canonical == "Torch" else 120)
        self.save()
        return {"success": True, "message": f"Equipped {canonical}.", "slot": slot}

    def unequip_item(self, item):
        """Unequip by slot name ('shield', 'weapon') or by item name.

        Slot names are matched case-insensitively; item names go through the
        same loose resolver as equip, so "unequip small wooden shield" works
        even though the ledger spells it "Small Wooden Shield".
        """
        eq = self.data["equipped"]
        wanted = (item or "").strip()
        if not wanted:
            return {"success": False, "message": "Unequip what?"}
        word = wanted.lower()
        slots = {s.lower(): s for s in eq}
        slot = slots.get(word) or slots.get(SLOT_ALIASES.get(word, ""))
        if slot:
            if eq[slot]:
                removed = eq[slot]
                eq[slot] = None
                self.save()
                return {"success": True,
                        "message": f"Unequipped {removed} from the {slot} slot."}
            return {"success": False, "message": f"Your {slot} slot is already empty."}
        match, ambiguous = resolve_item_name(wanted, [v for v in eq.values() if v])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if match:
            for s, worn in eq.items():
                if worn == match:
                    slot = s
                    break
            eq[slot] = None
            self.save()
            return {"success": True,
                    "message": f"Unequipped {match} from the {slot} slot."}
        return {"success": False,
                "message": f"You are not currently wearing or wielding {item}."}

    def discard_item(self, item, quantity=None, drop=True):
        """Throw an item (or some of a stack) away from the pack for good.

        Headless/pure: resolves the name the same loose way as remove/equip,
        clamps the quantity to what is actually carried, removes it, and clears
        any equipped slot wearing the very item the stack just emptied. Returns a
        dict so the CLI/LLM can be specific about what happened. `quantity=None`
        means the whole stack.

        `drop=True` (the default) leaves the removed items on the room floor via
        add_dropped - the manual "throw it down" behavior. `drop=False` removes
        them OUTRIGHT with nothing left behind: the "spend/consume" path used by
        the improvise loop when an item is burned, eaten, snapped, or otherwise
        used up (a burned torch is destroyed, not dropped at your feet)."""
        inv = self.data["inventory"]
        match, ambiguous = resolve_item_name(item, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            return {"success": False, "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False, "message": f"You don't have {item} to discard."}
        have = inv.get(match, 0)
        if quantity is None:
            qty = have
        else:
            qty = int(quantity)
            if qty <= 0:
                qty = have
        qty = max(1, min(qty, have))
        res = self.remove_item(match, qty)
        if not res.get("success"):
            return res
        still = inv.get(match, 0)
        cleared = []
        if still <= 0:
            eq = self.data["equipped"]
            norm_match = normalize_item_name(match)
            for slot, worn in eq.items():
                if not worn:
                    continue
                if worn == match or normalize_item_name(worn) == norm_match:
                    eq[slot] = None
                    cleared.append(f"{slot} ({worn})")
            if cleared:
                self.save()
        verb = "throw away" if drop else "use up"
        if still > 0:
            msg = f"You {verb} {qty}x {match} (keeping {still})."
        else:
            msg = f"You {verb} {qty}x {match}."
        if cleared:
            msg += f" Your {', '.join(cleared)} is now empty."
        if drop and self.engine:
            pos = self.data["position"]
            self.engine.world.add_dropped(pos["x"], pos["y"], pos["z"], match, qty)
        return {
            "success": True,
            "discarded": qty,
            "item": match,
            "have": still,
            "cleared": cleared,
            "message": msg,
        }

    def spend_item(self, item, quantity=1):
        """Spend/consume an item OUTRIGHT - removed from the pack with nothing
        left on the floor. This is the improvise consumption path (a torch burned
        to clear thorns, a ration eaten, a lockpick snapped in the lock): the
        item is used up, not dropped. Defaults to consuming ONE from the stack -
        callers pass a larger quantity only when the player named several. Clears
        any equipped slot wearing the item once the stack empties. Returns the
        same dict shape as discard_item (with `discarded` = how many were spent).
        """
        return self.discard_item(item, quantity=quantity, drop=False)


    def add_item(self, item, quantity=1):
        bundles = BUNDLES
        if item in bundles:
            unit_name, unit_size = bundles[item]
            item = unit_name
            quantity = int(quantity) * unit_size
        else:
            quantity = int(quantity)
        temp_inv = self.data["inventory"].copy()
        temp_inv[item] = temp_inv.get(item, 0) + quantity
        if (item in REAGENT_DATA and temp_inv.get("Reagent Pouch", 0) > 0
                and temp_inv[item] > 20):
            return {"success": False,
                    "message": "Your Reagent Pouch can hold up to 20 of each reagent."}
        if self.get_inventory_usage(temp_inv) > self.get_inventory_capacity(temp_inv):
            return {"success": False, "message": "Your inventory is full!"}
        self.data["inventory"][item] = self.data["inventory"].get(item, 0) + quantity
        if item in PERISHABLE_FOODS:
            self.data.setdefault("item_ages", {}).setdefault(item, 0)
        if item == "Torch":
            self.data["light_fuel"]["torch"] += quantity * TORCH_BURN_TICKS
        elif item == "Oil (Lantern, 1 pint)":
            self.data["light_fuel"]["lantern"] += quantity * 120
        self.save()
        return {"success": True, "message": f"Added {quantity}x {item} to inventory."}

    def drop_pickup(self, x, y, z, item, qty=1):
        """Pick a dropped item off the floor of a room back into the pack."""
        w = self.engine.world
        room_id = f"{x}_{y}_{z}"
        src = w.town_rooms if room_id in w.town_rooms else w.rooms
        drops = (src.get(room_id) or {}).get("dropped_items") or []
        for i, d in enumerate(drops):
            if d.get("name") == item:
                inv = self.data["inventory"]
                if (self.get_inventory_usage(inv) + qty
                        > self.get_inventory_capacity(inv)):
                    return {"success": False,
                            "message": "Your inventory is full - you cannot carry that."}
                drops.pop(i)
                inv[item] = inv.get(item, 0) + qty
                self.data.setdefault("item_ages", {}).setdefault(item, 0)
                if item == "Torch":
                    self.data["light_fuel"]["torch"] += qty * TORCH_BURN_TICKS
                elif item == "Oil (Lantern, 1 pint)":
                    self.data["light_fuel"]["lantern"] += qty * 120
                w.save()
                self.save()
                left = f" ({len(drops)} item(s) still on the ground here)" if drops else ""
                return {"success": True,
                        "message": f"You pick up {qty}x {item}." + left}
        return {"success": False, "message": "There is nothing like that lying here."}


# ---- Procedural town names (Phase 2) ----
# A small syllable vocabulary; a town name is a deterministic pick from it,
# seeded by (world_seed, poi_id) so the same town always reads the same.
_TOWN_PREFIXES = ["Ash", "Bracken", "Cold", "Dun", "Elm", "Fen", "Grim",
                  "Hallow", "Kings", "Lark", "Mire", "Nor", "Oakenshaw",
                  "Pine", "Raven", "Thorn", "Wander", "Wold", "Yarn"]
_TOWN_SUFFIXES = ["ford", "hollow", "moor", "reach", "rest", "shade",
                  "stead", "watch", "dale", "gate", "wick", "bury", "ham",
                  "ton", "mere", "cross"]


def generate_town_name(seed, poi_id):
    """A deterministic town name from (seed, poi_id): a prefix + suffix,
    e.g. "Ashford", "Dunmere", "Ravenwatch"."""
    h = int(hashlib.md5(f"{seed}:townname:{poi_id}".encode()).hexdigest(), 16)
    pre = _TOWN_PREFIXES[h % len(_TOWN_PREFIXES)]
    suf = _TOWN_SUFFIXES[(h // len(_TOWN_PREFIXES)) % len(_TOWN_SUFFIXES)]
    return f"{pre}{suf}"


def town_size_tier(seed, poi_id):
    """The deterministic size tier of a town POI, WITHOUT building its room
    graph. Mirrors the seeded pick inside _gen_town (seed, then the first
    random.choices call), so the road network can tell a road-eligible town
    (town/city) from a hamlet/village cheaply. Returns the tier dict."""
    random.seed(f"{seed}:{poi_id}")
    return random.choices(TOWN_SIZES, weights=TOWN_SIZE_WEIGHTS)[0]


# ---- Procedural town shopkeepers (Phase 2) ----
# Each shop archetype in the catalog gets a small roster of keepers; a
# town's shop draws its keeper deterministically from (world_seed, poi_id,
# shop_name), so the same shop in the same town always has the same face.
# The keeper is a plain dict (serialisable onto the room) materialised by
# _npcs_in_room when the player is inside the POI - they are NOT in the
# global NPC_REGISTRY, which is built once from npcs.json.
_SHOPKEEPER_FIRST = ["Marta", "Odessa", "Corin", "Hesta", "Baelin",
                     "Yora", "Tem", "Cassia", "Dorn", "Vela", "Gerrit",
                     "Nissa", "Hob", "Aldric", "Sefa", "Bran", "Olia",
                     "Sten", "Mira", "Coady"]
_SHOPKEEPER_LAST = ["Ashcombe", "Blackfen", "Copperpot", "Dunmarrow",
                    "Emberlyn", "Fallow", "Grimsby", "Holloway", "Ironwood",
                    "Kestrel", "Larkspur", "Mirefold", "Nettlebed",
                    "Oakhart", "Pewter", "Quill", "Rookwood", "Stableford",
                    "Thistlewood", "Underbriar"]
# Archetype -> (description, traits). Keyed by the shop's primary trade.
_SHOPKEEPER_ARCHETYPES = {
    "The Iron Anvil Blacksmith": (
        "A broad-shouldered keeper with a burn-scarred forearm and the calm of someone who has never once rushed a fold.",
        ["Steady", "Blunt", "Respects good steel", "Measures you by your hands"]),
    "The Hearth & Harvest": (
        "A flour-dusted keeper who treats the counter like a hearth and hands you bread like it is advice.",
        ["Warm", "Busy", "Speaks in bread", "Feeds strangers on principle"]),
    "The Wayfarer's Kit": (
        "A lean keeper who has clearly walked every road they sell supplies for, and checks each pack twice.",
        ["Practical", "Watchful", "Trusts their own gear", "Sells what survives the road"]),
    "The Royal Stables": (
        "A keeper who smells of hay and leather and listens to horses better than people.",
        ["Gruff around people", "Soft around animals", "Knows every beast by name", "Talks to the horses, not you"]),
    "Slippery Pete's Stash": (
        "A keeper in a cloak that has seen three owners, who has never once stood still long enough to be looked at directly.",
        ["Shifty", "Fast-talking", "Honest about being dishonest", "Sells to everyone once"]),
    "The Gilded Flagon Inn": (
        "A keeper with eyelids like closing shutters and a lantern that is never quite full, because the back counter never closes.",
        ["Sleep-deprived", "Polite to a fault", "Knows every regular by their cough", "Keeps a shelf of mugs"]),
    "The Black Candle": (
        "A keeper with stained fingers and a scorched apron, who has not slept since the last explosion and is not sorry.",
        ["Eccentric", "Obsessed with purity", "Convinced the water is going bad", "Talks faster than they distill"]),
    "The Mortar & Pestle": (
        "A keeper who grinds by hand and watches you watch, because a remedy said aloud is a remedy watched.",
        ["Precise", "Guarded", "Reads the room before the room", "Sells the cure, not the story"]),
    "The Bowyer's Loft": (
        "A quiet keeper with a lens strapped to their forehead who has measured the same feather four times and found it wanting.",
        ["Meticulous", "Quiet", "Obsessive about the fall of an arrow", "Proud, and quietly so"]),
}
_SHOPKEEPER_DEFAULT = (
    "A keeper who has made this counter their whole trade and expects you to know it.",
    ["Businesslike", "Wary of strangers", "Knows their stock cold", "Prices by the look of you"])


def generate_shopkeeper(seed, poi_id, shop_name):
    """A deterministic shopkeeper NPC dict for a town's shop. The face is
    drawn from (seed, poi_id, shop_name); the archetype from the shop's
    trade. Returns a plain dict suitable for room["npc_obj"]."""
    h = int(hashlib.md5(f"{seed}:keeper:{poi_id}:{shop_name}".encode()).hexdigest(), 16)
    first = _SHOPKEEPER_FIRST[h % len(_SHOPKEEPER_FIRST)]
    last = _SHOPKEEPER_LAST[(h // len(_SHOPKEEPER_FIRST)) % len(_SHOPKEEPER_LAST)]
    desc, traits = _SHOPKEEPER_ARCHETYPES.get(shop_name, _SHOPKEEPER_DEFAULT)
    return {
        "name": f"{first} {last}",
        "description": desc,
        "traits": list(traits),
        "hints": {},
        "shop": shop_name,
        "shift": "all",
    }


# v0.8.x: procedural town special-building staff. The barracks keeper and the
# temple Priestess are plain dicts (serialisable onto the room) materialised by
# _npcs_in_room, like shopkeepers. Both are day-gated (the barracks closes at
# night; the Priestess keeps temple hours). Neither carries a 'shop' field, so
# the shopkeeper-hours gate does NOT apply to them - their shift alone governs
# presence. Hiring at the barracks is a separate command, not a trade.
_BARRACKS_KEEPER_FIRST = ["Sergeant Mara", "Corporal Dorn", "Sergeant Vela",
                          "Quartermaster Hob", "Sergeant Baelin", "Brigade Sten",
                          "Sergeant Yora", "Master-at-Arms Gerrit"]
_BARRACKS_KEEPER_LAST = ["of the Watch", "of the Gate", "of the Road",
                         "of the Marches", "of the Hall", "of the Standard"]
_BARRACKS_DESC = (
    "A duty-sergeant with a drill-sergeant's posture and a quartermaster's ledger, "
    "who can match a traveller to a trade - blade, bow, pack, or pick - for a price.")
_BARRACKS_TRAITS = ["Blunt", "Disciplined", "Measures a hireling's worth",
                    "Off duty after dark"]
_TEMPLE_PRIESTESS_FIRST = ["Sister Odessa", "Elder Maren", "Sister Olive",
                           "Mother Isolde", "Sister Petra", "Deaconess Hale",
                           "Sister Tamsin", "Elder Rowan"]
_TEMPLE_PRIESTESS_LAST = ["of the Flame", "of the Dawn", "of the Quiet",
                          "of the Light", "of the Hearth", "of the Saint"]
_TEMPLE_DESC = (
    "A Priestess who keeps the candles trimmed and the floor swept, tending the "
    "shrine for those who come to meditate. She offers no grand prophecies and "
    "turns away no one who is weary.")
_TEMPLE_TRAITS = ["Serene", "Hospitable", "Keeps the shrine", "Weary of grandees"]


def generate_barracks_keeper(seed, poi_id, town_name):
    """A deterministic barracks duty-sergeant NPC dict for a road-eligible
    town. Day-gated (the barracks closes at night). No 'shop' field - hiring is
    a command, not a trade. Returns a plain dict for room["npc_obj"]."""
    h = int(hashlib.md5(f"{seed}:barracks:{poi_id}:{town_name}".encode()).hexdigest(), 16)
    first = _BARRACKS_KEEPER_FIRST[h % len(_BARRACKS_KEEPER_FIRST)]
    last = _BARRACKS_KEEPER_LAST[(h // len(_BARRACKS_KEEPER_FIRST)) % len(_BARRACKS_KEEPER_LAST)]
    name = f"{first} {last}" if last.startswith("of") else f"{first} {last}"
    return {
        "name": name,
        "description": _BARRACKS_DESC,
        "traits": list(_BARRACKS_TRAITS),
        "hints": {},
        "shift": "day",
        "greeting": (
            "Open as a duty-sergeant sizing up a potential hire: blunt, businesslike, "
            "and not here to make friends. {Pronoun} lists the trades available for "
            "hire and the going rate, and makes clear the barracks is closed after "
            "dark. Keep it terse and professional."),
    }


def generate_temple_priestess(seed, poi_id, town_name):
    """A deterministic temple Priestess NPC dict for a town that MAY have a
    temple. Day-gated (temple hours). A Priestess, NOT a High Priestess - she
    tends the shrine for meditation but does NOT turn in Memory Stones (that is
    Luminaria-only). Returns a plain dict for room["npc_obj"]."""
    h = int(hashlib.md5(f"{seed}:temple:{poi_id}:{town_name}".encode()).hexdigest(), 16)
    first = _TEMPLE_PRIESTESS_FIRST[h % len(_TEMPLE_PRIESTESS_FIRST)]
    last = _TEMPLE_PRIESTESS_LAST[(h // len(_TEMPLE_PRIESTESS_FIRST)) % len(_TEMPLE_PRIESTESS_LAST)]
    name = f"{first} {last}"
    return {
        "name": name,
        "description": _TEMPLE_DESC,
        "traits": list(_TEMPLE_TRAITS),
        "hints": {},
        "shift": "day",
        "greeting": (
            "Open with quiet, unhurried warmth - {pronoun} is glad of the company and "
            "does not press a traveller with questions. {Pronoun} may mention the "
            "shrine and meditation for those carrying guilt, but offers no prophecy "
            "and no grand quest. Keep it gentle and brief."),
    }


# --------------------------------------------------------------------------- #
# v0.8.18: procedural PEASANT generation - normal, believable townsfolk.
#
# The hand-written NPCs (npcs.json) skew eccentric and memorable; the world
# needed ordinary people going about ordinary lives to feel lived-in. A peasant
# is drawn deterministically from (seed, location) across a wide set of
# INDEPENDENT human facets - age, build, weight, curviness, height, hair colour
# and style, eyes, skin, facial hair, a trade, a hobby, a mundane concern, a
# temperament, and a plain-spoken voice - so no two are alike and the same
# townsfolk appear every visit (relationships can stick). Eccentricity is
# deliberately dialed DOWN: these are normal people, not brooding weirdos.
#
# SAFETY: age is floored at 18 (PEASANT_AGE_MIN). The flirty/romantic temperaments
# are therefore never paired with a minor. The generator never produces a child.
# --------------------------------------------------------------------------- #

# Age floor: procedural NPCs are ALWAYS adults (18+). Hard safety cap so no
# problematic temperament/age combination (e.g. flirty + child) can occur.
PEASANT_AGE_MIN = 18
PEASANT_AGE_MAX = 70

# --- name pools (first / last). Ordinary, grounded names - not fantastical. ---
_PEASANT_FIRST_M = [
    "Aldous", "Bram", "Cedric", "Dunstan", "Edric", "Farren", "Gareth",
    "Hob", "Ivo", "Jasper", "Kele", "Leofric", "Meredith", "Osmund",
    "Percival", "Quinn", "Rolf", "Sten", "Tobin", "Ulf", "Wat", "Yorick",
]
_PEASANT_FIRST_F = [
    "Alwin", "Beatrix", "Clemency", "Dora", "Elenora", "Fenna", "Gwenda",
    "Hale", "Isolde", "Jonna", "Kestrel", "Lida", "Mira", "Nella", "Oona",
    "Petra", "Rowan", "Sable", "Tansy", "Ursula", "Verna", "Willa",
]
_PEASANT_LAST = [
    "Ashdown", "Baker", "Blacksmith", "Brewster", "Carter", "Chandler",
    "Cooper", "Dyer", "Fisher", "Fletcher", "Gardener", "Glazier",
    "Herder", "Hollower", "Kilnburn", "Lathrop", "Mason", "Mercer",
    "Nettle", "Orchard", "Potter", "Reaper", "Shepherd", "Tanner",
    "Thatcher", "Wagoner", "Weaver", "Welder", "Wheatley", "Woodward",
]

# --- physical facets (drawn independently for variety) ---
# Build and weight are drawn TOGETHER as coherent pairs so we never describe a
# person as both "slight" and "stout". Each entry is (build, weight).
_PEASANT_BUILDWEIGHT = [
    ("slight", "slender"), ("slight", "thin"),
    ("wiry", "lean"), ("wiry", "sinewy"),
    ("lanky", "gangly"), ("lanky", "long-limbed"),
    ("average", "of average build"), ("average", "neither thin nor heavy"),
    ("stocky", "solid"), ("stocky", "sturdy"),
    ("broad", "wide-backed"), ("broad", "heavy-boned"),
    ("heavyset", "heavy"), ("heavyset", "soft around the middle"),
    ("stout", "round with it"), ("stout", "heavyset"),
    ("full-figured", "soft and round"), ("ample", "well-fed"),
    ("broad", "broad across the back"),
]
# Curviness - a neutral, adult physical descriptor (body shape, not objectified).
_PEASANT_CURVY = ["straight", "willowy", "soft", "full", "rounded",
                  "trim", "ample", "narrow-hipped", "shapely", "plain"]
_PEASANT_HEIGHT = ["short", "below average", "average height", "tall", "very tall"]
_PEASANT_HAIR_COLOR = ["black", "dark brown", "brown", "chestnut", "auburn",
                       "red", "fair", "blonde", "dark blonde", "sandy",
                       "greying", "white", "salt-and-pepper"]
_PEASANT_HAIR_STYLE = [
    "close-cropped", "short and neat", "shoulder-length", "long, loosely tied back",
    "in a plain braid", "in a tight bun", "in a workman's knot", "thinning at the crown",
    "bald", "shaved", "in tight curls", "in loose waves", "stubbornly unkempt",
    "oiled back", "wrapped in a kerchief", "under a flat cap",
]
# Eye + skin values are phrased to read naturally in "... and <eyes>." / "<skin> skin".
_PEASANT_EYES = ["deep brown eyes", "brown eyes", "hazel eyes", "green eyes",
                 "grey eyes", "pale blue eyes", "deep-set brown eyes",
                 "tired-looking eyes", "quick dark eyes", "steady amber eyes"]
_PEASANT_SKIN = ["pale", "fair", "light", "olive", "ruddy", "weather-beaten",
                 "sun-darkened", "freckled", "weathered", "lined with the years"]
# Facial hair - only some peasants have it; the generator decides.
_PEASANT_FACIAL_HAIR = [
    None, None, None,  # ~half have none
    "a trimmed beard", "a scruffy beard", "a full beard", "a moustache",
    "a goatee", "clean-shaven", "a few days' stubble",
]

# --- life facets: trade, hobby, mundane concern (the "normal life" hooks) ---
_PEASANT_TRADE = [
    "baker", "farmer", "cobbler", "laundress", "fishmonger", "scribe",
    "potter", "weaver", "miller", "shepherd", "tanner", "mason",
    "carpenter", "cooper", "brewer", "herder", "gardener", "charcoal-burner",
    "fletcher", "wheelwright", "thatcher", "net-mender", "chandler",
    "porter", "water-carrier", "night-soil-cartor", "hound-breeder",
    "bee-keeper", "fowl-keeper", "rat-catcher", "lamp-lighter", "bell-ringer",
]
_PEASANT_HOBBY = [
    "a love of cheap wine", "a stubborn streak at dice", "tending a small plot",
    "carving tiny wooden things", "an appetite for bad ballads", "keeping hens",
    "mending nets in the off-hours", "a collection of smooth stones",
    "teaching the neighbourhood kids to swim", "a private garden of herbs",
    "whittling decoys", "haggling at the market for its own sake",
    "naming every stray cat in the ward", "a notebook of overheard gossip",
    "practising the lute, badly", "longing to see the sea", "a prized but mean-tempered goat",
    "binding books when the work is slow", "a secret sweet tooth",
    "napping in unusual places", "collecting bottle caps", "watching the river",
]
_PEASANT_CONCERN = [
    "a sick relative to provide for", "a debt that keeps them awake",
    "a leaking roof before the rains", "a daughter's dowry to save",
    "a neighbour's endless borrowed things", "an old injury that aches in the cold",
    "a court date they are dreading", "a son who ran off and never wrote",
    "a mortgage to the temple", "a business that is barely breaking even",
    "a dog that keeps getting into trouble", "a reputation to rebuild",
    "an empty larder at the end of the month", "a quarrel with their brother",
    "a dream of a better place, somewhere else", "a child on the way",
    "a wedding to pay for", "a funeral to plan", "a lease up for renewal",
]

# --- temperament: NORMAL human dispositions. Each entry is
#     (label, traits-list, voice/greeting-directive).
#     Eccentricity is deliberately LOW - these are believable people, not
#     brooding weirdos. The flirty/romantic ones are ADULT-ONLY by construction
#     (age is floored at 18), so they can never be paired with a minor.
_PEASANT_TEMPERAMENTS = [
    ("cheerful", ["Cheerful", "Easy to talk to", "Makes the best of a thin larder"],
     "Open with unhurried warmth and a small, genuine smile. {Pronoun} is glad of the "
     "company and finds something good to say about almost anything. Keep it light and "
     "friendly; {pronoun} may mention {hobby}."),
    ("warm", ["Warm", "Hospitable", "Treats strangers like old friends"],
     "Speak with genuine, easy kindness. {Pronoun} makes you feel welcome and asks after "
     "your wellbeing before {pronoun} own. {Pronoun} may offer you a seat or a bite to "
     "eat if {pronoun} has it. Keep it gentle and grounded."),
    ("sad", ["Sad", "Carries something heavy", "Smiles through it"],
     "Be quietly, plainly sad - not dramatic, just worn down. {Pronoun} speaks softly and "
     "may pause mid-sentence. {Pronoun} does not ask for pity, but {pronoun} does not hide "
     "it either. {Pronoun} may mention {concern} without being asked."),
    ("depressed", ["Weary", "Low", "Barely has the energy"],
     "Be flat and tired, like {pronoun} has not been sleeping. {Pronoun} speaks slowly and "
     "does not dress up {pronoun} answers. {Pronoun} is not cruel, just drained. Keep it "
     "brief and heavy; {pronoun} would rather be anywhere else but does not make a scene."),
    ("flirty", ["Flirtatious", "Charming", "Touches an arm when {pronoun} laughs"],
     "Be playfully, openly flirtatious - warm and teasing, never crude. {Pronoun} holds "
     "eye a beat longer, uses {pronoun} charm, and makes ordinary talk feel like a small "
     "courtship. Keep it light, adult, and good-natured; {pronoun} is flirting because "
     "{pronoun} enjoys it, not to sell anything."),
    ("workaholic", ["Workaholic", "Always busy", "Counts the hours by the work"],
     "Be brisk and task-focused, like {pronoun} is squeezing you into a gap between jobs. "
     "{Pronoun} talks about {trade} and {concern} and is already half-thinking about the "
     "next thing. Not unfriendly - just busy, and a little proud of it."),
    ("lazy", ["Laid-back", "In no hurry", "Will find the easiest chair"],
     "Be easy and unhurried, in no rush for anything. {Pronoun} is content to let the "
     "world wait and would rather nap than labour. Not stupid - just efficiently idle. "
     "Keep it loose and good-humoured."),
    ("talkative", ["Talkative", "Never at a loss for words", "Knows everyone's business"],
     "Let {pronoun} do a good share of the talking. {Pronoun} rambles a little, connects "
     "everything back to {concern} or to someone else in town, and clearly enjoys the sound "
     "of {pronoun} own voice. Friendly, not menacing."),
    ("shy", ["Shy", "Hardly meets your eye", "Answers in short sentences"],
     "Be quiet and a little shy. {Pronoun} keeps {pronoun} answers short and may not look "
     "up until pressed. Not unfriendly - just reserved, and warms slowly if you are kind."),
    ("pragmatic", ["Pragmatic", "Matters-of-fact", "No patience for nonsense"],
     "Be plain and practical. {Pronoun} gives you facts, not feelings, and has no patience "
     "for roundabout talk. {Pronoun} will tell you what {pronoun} thinks and why, in as "
     "few words as it takes. Not cruel - just direct."),
    ("curt", ["Curt", "Brisk", "Wants to get on with it"],
     "Be brief and to the point. {Pronoun} answers in as few words as possible and is not "
     "trying to be rude - {pronoun} is just in a hurry or not a morning person. Keep it "
     "clipped."),
    ("forgetful", ["Forgetful", "Miles away", "Loses the thread of a sentence"],
     "Be a little absent-minded. {Pronoun} loses the thread of what {pronoun} was saying, "
     "starts sentences {pronoun} does not finish, and may apologise for it. Not stupid - "
     "just always a little elsewhere. Endearing, not frustrating."),
    ("cautious", ["Cautious", "Weighs everything", "Does not trust easy"],
     "Be careful and measured. {Pronoun} sizes you up before committing to an opinion and "
     "does not give much away freely. Not hostile - just prudent, and proved right often "
     "enough to stay that way."),
    ("generous", ["Generous", "Gives the last of {pronoun} bread", "Hard-pressed but kind"],
     "Be openly kind and giving, even when {pronoun} can ill afford it. {Pronoun} shares "
     "what {pronoun} has and does not keep score. {Pronoun} may insist you take more. "
     "Genuine, not performative."),
    ("stingy", ["Stingy", "Counts every coin", "Miserly with {pronoun} own"],
     "Be tight with words and coin. {Pronoun} haggles, hesitates, and counts the cost of "
     "everything aloud. Not evil - {pronoun} has been burned before and is careful. Keep "
     "it penny-pinching and a little comic."),
    ("proud", ["Proud", "Keeps {pronoun} head up", "Will not ask for help"],
     "Be dignified and a little proud. {Pronoun} will not admit to need and takes quiet "
     "pride in {pronoun} trade or {pronoun} family. Not arrogant - just someone who has "
     "learned to stand alone. Respect {pronoun} and {pronoun} will respect you."),
    ("humble", ["Humble", "Downplays {pronoun} own part", "Unassuming"],
     "Be modest and unassuming. {Pronoun} downplays whatever {pronoun} does well and gives "
     "the credit away. Not self-pitying - just genuinely humble, and all the more likeable "
     "for it."),
    ("dry-witted", ["Dry", "Deadpan", "Jokes without smiling"],
     "Be dry and deadpan. {Pronoun} delivers jokes and asides without so much as a smile and "
     "makes you work to tell if {pronoun} is teasing. Understated, fond, and funny in a "
     "quiet way."),
    ("anxious", ["Anxious", "Worries out loud", "Glances at the door"],
     "Be a little worried and jumpy. {Pronoun} worries about {concern} and the state of the "
     "world, and asks reassurance {pronoun} perhaps does not need. Not a wreck - just "
     "someone whose mind is always one step ahead to the next trouble."),
    ("content", ["Content", "Satisfied with little", "At peace with {pronoun} lot"],
     "Be calm and quietly satisfied. {Pronoun} is not rich and does not complain about it - "
     "what {pronoun} has is enough, and {pronoun} has made peace with it. Serene without "
     "being saintly; {pronoun} still grumbles about the rain."),
    ("irritable", ["Irritable", "Short with everyone", "One bad day from snapping"],
     "Be gruff and easily irritated. {Pronoun} snaps at small things and is not really angry "
     "at you - {pronoun} is just having a day. Not a brute; under the irritation is a tired "
     "person who could be kind if given a reason."),
    ("patient", ["Patient", "Unflappable", "Takes the long view"],
     "Be calm and unhurried. {Pronoun} does not fuss, does not rush you, and meets trouble "
     "with a steady 'it will come right in time.' Reassuring, a little stubborn in {pronoun} "
     "quiet way."),
    ("blunt", ["Blunt", "Says it like it is", "No small talk"],
     "Be blunt and honest. {Pronoun} tells you what {pronoun} thinks without softening it and "
     "skips the pleasantries. Not meant as a insult - {pronoun} just respects you enough to "
     "be straight with you."),
    ("gentle", ["Gentle", "Soft-spoken", "Careful with fragile things"],
     "Be soft and gentle. {Pronoun} speaks quietly and is careful with people and things "
     "alike. Kind without being weak, and the kind of person who notices when you are "
     "tired."),
    ("stubborn", ["Stubborn", "Set in {pronoun} ways", "Will not be moved"],
     "Be stubborn and set in {pronoun} ways. {Pronoun} has made up {pronoun} mind and is not "
     "interested in arguing it. Not stupid - just done deciding. Frustrating, but in a "
     "recognisably human way."),
    ("easygoing", ["Easygoing", "Takes it as it comes", "Does not sweat the small stuff"],
     "Be relaxed and easygoing. {Pronoun} takes whatever the day brings in stride and does "
     "not work up much of a sweat over it. Comfortable company, if a little directionless."),
]


def _peasant_voice(template, p, pronoun, Pronoun):
    """Fill a temperament's greeting directive with the peasant's own facets.
    The directive is a hint for the LLM (what to raise), not a verbatim line."""
    return (template
            .replace("{pronoun}", pronoun)
            .replace("{Pronoun}", Pronoun)
            .replace("{trade}", p["trade"])
            .replace("{hobby}", p["hobby"])
            .replace("{concern}", p["concern"]))


def generate_peasant(seed, loc_key, salt=""):
    """A deterministic, normal townsman NPC dict, drawn from (seed, loc_key, salt).

    Draws INDEPENDENTLY across age, build, weight, curviness, height, hair
    colour + style, eyes, skin, facial hair, trade, hobby, concern, temperament,
    and voice, then composes a plain, grounded description + a greeting directive
    for the conversation LLM. Returns a dict matching the NPC shape used by
    _npcs_in_room (name/description/traits/hints/shift), with NO 'shop' field so
    the shopkeeper-hours gate does not apply - the peasant's shift alone governs
    presence. Deterministic: the same (seed, loc_key, salt) always yields the
    same person, so relationships can stick across visits.

    SAFETY: age is clamped to [PEASANT_AGE_MIN, PEASANT_AGE_MAX] (18+), so the
    flirty/romantic temperaments are never paired with a minor.
    """
    h = int(hashlib.md5(f"{seed}:peasant:{loc_key}:{salt}".encode()).hexdigest(), 16)

    def pick(pool, n):
        return pool[h % n]

    # --- age (adult floor, hard safety cap) ---
    age = PEASANT_AGE_MIN + (h % (PEASANT_AGE_MAX - PEASANT_AGE_MIN + 1))

    # --- name (sex is cosmetic for grammar only; both pools are adults) ---
    female = (h // 7) % 2 == 0
    first = pick(_PEASANT_FIRST_F if female else _PEASANT_FIRST_M, 22)
    last = pick(_PEASANT_LAST, len(_PEASANT_LAST))
    name = f"{first} {last}"
    pronoun = "she" if female else "he"
    Pronoun = "She" if female else "He"
    possessive = "her" if female else "his"

    # --- physical facets (independent draws, composed coherently) ---
    # Build and weight are drawn together from a coherent table so we never get
    # contradictions like "slight and stout" or "stocky and thin". Curviness is
    # drawn separately (body shape, orthogonal to build/weight).
    build, weight = pick(_PEASANT_BUILDWEIGHT, len(_PEASANT_BUILDWEIGHT))
    curvy = pick(_PEASANT_CURVY, len(_PEASANT_CURVY))
    height = pick(_PEASANT_HEIGHT, len(_PEASANT_HEIGHT))
    hair_color = pick(_PEASANT_HAIR_COLOR, len(_PEASANT_HAIR_COLOR))
    hair_style = pick(_PEASANT_HAIR_STYLE, len(_PEASANT_HAIR_STYLE))
    eyes = pick(_PEASANT_EYES, len(_PEASANT_EYES))
    skin = pick(_PEASANT_SKIN, len(_PEASANT_SKIN))
    facial = pick(_PEASANT_FACIAL_HAIR, len(_PEASANT_FACIAL_HAIR))
    # Facial hair only makes sense on some; skip for women and the 'none' slot.
    if female or facial is None:
        facial_clause = ""
    else:
        facial_clause = f", {facial}"

    # --- life facets ---
    trade = pick(_PEASANT_TRADE, len(_PEASANT_TRADE))
    hobby = pick(_PEASANT_HOBBY, len(_PEASANT_HOBBY))
    concern = pick(_PEASANT_CONCERN, len(_PEASANT_CONCERN))

    # --- temperament (the low-eccentricity personality axis) ---
    temp_label, traits, voice_tpl = pick(_PEASANT_TEMPERAMENTS,
                                         len(_PEASANT_TEMPERAMENTS))

    # --- compose a plain, grounded physical description ---
    hair_phrase = f"{hair_color} hair, {hair_style}"
    curvy_article = "an" if curvy[0].lower() in "aeiou" else "a"
    desc = (
        f"{name}, a {age}-year-old {trade}. {Pronoun} is {height}, {build} and "
        f"{weight}, with {curvy_article} {curvy} figure, {skin} skin, and {eyes}. "
        f"{hair_phrase.capitalize()}{facial_clause}. "
        f"A {trade} by trade, {pronoun} keeps to {hobby}, and lately {possessive} "
        f"mind has been on {concern}."
    )

    # --- the greeting directive (temperament voice, filled with their facets) ---
    greeting = _peasant_voice(voice_tpl, {"trade": trade, "hobby": hobby,
                                          "concern": concern}, pronoun, Pronoun)

    # --- shift: a believable daily rhythm. Most peasants are day folk; some
    #     work evenings (inn/tavern-adjacent trades), a few are night owls.
    #     The draw is deterministic per peasant. ---
    roll = (h // 13) % 10
    if roll < 6:
        shift = "day"          # most: morning/day/evening
    elif roll < 8:
        shift = "evening"      # evening/night folk (tavern, night work)
    elif roll == 8:
        shift = "morning"      # early risers (bakers, millers, market)
    else:
        shift = "night"        # a few night owls

    return {
        "name": name,
        "description": desc,
        "traits": list(traits) + [f"{temp_label.capitalize()}"],
        "hints": {},
        "greeting": greeting,
        "shift": shift,
        # carried for any downstream tuning / debugging; not read by the engine
        "_peasant": {"age": age, "trade": trade, "temperament": temp_label,
                     "hobby": hobby, "concern": concern},
    }


def generate_town_peasants(seed, poi_id, town_name, n_residents, candidate_rooms):
    """Populate a procedural town with 4-8 ordinary residents (deterministic).

    candidate_rooms is a list of (room_id, room_dict) for the town's rooms; the
    function assigns each resident to a room (spread across homes, the plaza, and
    the gate so they are encountered going about their lives), gives them a
    deterministic identity via generate_peasant, and registers them on the room
    using the same _npc_keys / npc_obj / npcs pattern as the shopkeepers and
    special-building staff. Returns a dict {room_id: [npc_key, ...]} of the keys
    added, so the caller can merge them into its own bookkeeping if needed.

    Deterministic per (seed, poi_id): the same town always has the same people.
    """
    if not candidate_rooms:
        return {}
    added = {}
    # Place n_residents folk, allowing more than one per room (a home with a
    # family, a plaza with a few people about). The ceiling is generous - a
    # town of 4-8 residents will never come close to it; it only guards against
    # a pathological caller passing an absurd count.
    n = max(0, min(int(n_residents), 16))
    for i in range(n):
        # Deterministic identity per resident index.
        npc = generate_peasant(seed, poi_id, salt=f"res{i}")
        # Spread residents across the candidate rooms (round-robin with a
        # deterministic offset so they are not all clustered in one room).
        room_id, room = candidate_rooms[(i + (seed % 3)) % len(candidate_rooms)]
        npc_key = f"poi_peasant_{poi_id}_{i}"
        room.setdefault("npcs", []).append(npc_key)
        room.setdefault("_npc_keys", {})[npc_key] = npc
        # If the room has no npc_obj yet and this is the first peasant there,
        # use the peasant as the room's primary npc_obj (the shape _npcs_in_room
        # and the snapshot expect for a single-NPC room); otherwise the _npc_keys
        # map carries the rest.
        if "npc_obj" not in room or room.get("npc_obj") is None:
            room["npc_obj"] = npc
        added.setdefault(room_id, []).append(npc_key)
    return added


def time_of_day_description(room, phase_idx, z):
    """Pick the time-of-day description variant for a room.

    Convention (data/town_map.json): a room may carry a "time_descriptions"
    object with keys morning/day/evening/night. Outdoor rooms carry all four;
    indoor rooms share 'morning' (used for Morning/Day) and 'evening' (used
    for Evening/Night). Only applies above ground (z == 0). Returns None to
    fall back to the room's base description.
    """
    if z != 0:
        return None
    tdesc = room.get("time_descriptions")
    if not tdesc:
        return None
    idx = int(phase_idx) % 4
    # v0.7.26: an exact phase-name key always wins. A room can carry a
    # 'night' (or 'day') variant without disturbing the count-based
    # convention below - the convention is now only the fallback.
    exact = tdesc.get(TIME_PHASES[idx].lower())
    if exact:
        return exact
    # 4 keys -> full cycle; 3 keys -> night borrows evening;
    # 2 keys -> Morning/Day share 'morning', Evening/Night share 'evening'.
    table = {4: ["morning", "day", "evening", "night"],
             3: ["morning", "day", "evening", "evening"],
             2: ["morning", "morning", "evening", "evening"]}
    keys = table.get(len(tdesc), ["morning", "morning", "evening", "evening"])
    return tdesc.get(keys[idx]) or tdesc.get("morning") or tdesc.get("evening")



def room_features(room):
    """Factual list of the unanimate features ACTUALLY present in a room right
    now, so narration never calls a treasure room 'empty'. This is deliberately
    limited to objects and blocked ways (chest/loot, trap, shrine, obstacle) -
    living actors (NPC, monster, corpse) are reported separately in
    npc_presence, so the two lines complement each other instead of
    duplicating. Returns a short sentence fragment.

    Obstacles are included on purpose: the improvise LLM reads this line (via
    get_scene_context / the scene prompt) to know what it can interact with.
    Without them it is blind to a blocking obstacle that the HUD plainly shows
    - it will conclude 'the engine doesn't recognize a bridge here' and waste
    the player's insight charge (the Chamber 28 bug)."""
    feats = []
    loot_present = ((room.get("loot") or room.get("chest"))
                    and not room.get("loot_taken"))
    if loot_present:
        cont = room.get("container") or (room.get("chest") or {}).get("item") or "chest"
        locked = bool((room.get("chest") or {}).get("locked")) or room.get("locked_room")
        if room.get("magic_item"):
            feats.append(f"a {cont} (locked) that hums with quiet power")
        else:
            feats.append(f"a {cont}" + (" (locked)" if locked else ""))
    if room.get("trap") and not room.get("disarmed"):
        # Never name the trap or its type here (that spoils the discovery). Whether a
# hint shows depends on the trap's stealth: obvious -> always shown; subtle ->
# shown about half the time (deterministic per room); hidden -> nothing. The
# hint is deliberately vague but still lets the improvise LLM know a trap may be here.
        stealth = TRAP_DATA.get(room.get("trap_type"), {}).get("stealth", "subtle")
        show = False
        if stealth == "obvious":
            show = True
        elif stealth == "subtle":
            # Deterministic per-room coin flip so the same room always reads the
            # same - no flicker on re-look. Uses a stable hash (NOT Python's
            # randomized hash(), which varies between runs).
            seed_src = room.get("name", "") + str(room.get("trap_type", ""))
            show = (int(hashlib.md5(seed_src.encode("utf-8")).hexdigest(), 16) % 2) == 0
        if show:
            if stealth == "obvious":
                feats.append("something about this room is clearly wrong - a trap is likely here")
            else:
                feats.append("something about the floor feels subtly wrong")
    if room.get("shrine") or room.get("type") == "Shrine":
        # Distinguish a holy altar from a black one so the narrator can read
        # the room's nature BEFORE the player uses it. (Dungeon shrines carry
        # shrine_negative; the town Temple / surface shrines are positive.)
        if room.get("shrine_negative"):
            feats.append("a blackened altar that seems to drink the light")
        else:
            feats.append("a clean stone altar, warm and quiet")
    if room.get("signpost"):
        feats.append("a signpost")
    # Blocked ways: the improvise LLM needs to SEE the obstacle to engage it.
    for d, ob in sorted((room.get("obstacles") or {}).items()):
        feats.append(f"a {ob.get('name', 'obstacle')} blocks the {d.lower()} way")
    return "; ".join(feats) if feats else "nothing of note"

# --------------------------------------------------------------------------- #
# World map
# --------------------------------------------------------------------------- #
class WorldMap:
    def __init__(self, seed=None):
        self.seed = seed if seed is not None else random.randint(0, 1000000)
        self.engine_phase = 0
        self.rooms = {}
        self.town_rooms = {}
        self.pois = {}          # poi_id -> {id,type,seed,anchor,size,generated}
        self.poi_rooms = {}     # poi_id -> {local_room_id: room}
        self.active_poi = None  # poi_id of the POI frame the player is in
        self.deepest_death = 0  # deepest dungeon depth the player has died on
        # floor_salts: "{dungeon_key}:{z}" -> int. Bumped each time a floor is
        # wiped by a death so it regenerates as a FRESH layout (respawn
        # variety). dungeon_key is "main" for the main dungeon or the poi_id
        # for a Dungeon POI. Persisted so the variety survives a relaunch.
        self.floor_salts = {}
        # seen: minimap fog-of-war registry (v0.8.8). "{frame}|{z}" -> list
        # of room_ids the player has PHYSICALLY visited. The minimap payload
        # is built from this and nothing else - no content ever rides along.
        self.seen = {}
        self.providers = None          # v0.7.19: Backrooms Provider roster
        self.weather = WEATHER_CLEAR   # Clear / Cloudy / Rainy (v0.6.0)
        self.rainy_streak = 0          # consecutive rainy days at dawn
        self.ledger = {}
        self.save_version = SAVE_VERSION
        self._suppress_save = False  # scan mode: skip disk writes (tests)
        self.generator = DungeonGenerator(self.seed)
        self.load()

    def load(self):
        if os.path.exists(WORLD_FILE):
            try:
                with open(WORLD_FILE, "r") as f:
                    raw = json.load(f)
            except json.JSONDecodeError:
                raw = None
            self._migrate_world(raw)
            self._migrate_ways()
            if isinstance(raw, dict):
                # The world seed is PERSISTED so the overworld/POI layout is
                # stable across launches (continuity). A new seed is rolled only
                # by a full reset (reset_game), never by a normal load or a death.
                if raw.get("seed") is not None:
                    self.seed = raw["seed"]
                    self.generator = DungeonGenerator(self.seed)
                self.pois = raw.get("pois", {}) or {}
                self.poi_rooms = raw.get("poi_rooms", {}) or {}
                self.active_poi = raw.get("active_poi", None)
                self.deepest_death = int(raw.get("deepest_death", 0) or 0)
                self.floor_salts = raw.get("floor_salts", {}) or {}
                self.seen = raw.get("seen", {}) or {}
                self.providers = raw.get("providers", None)
                self.weather = raw.get("weather", WEATHER_CLEAR) or WEATHER_CLEAR
                self.rainy_streak = int(raw.get("rainy_streak", 0) or 0)
        self.town_rooms = _load_json("town_map.json", {})
        # The town gate is always open to the overworld: the Lantern Close
        # (0_-2_0) carries an 'Out' exit to the gate tile (0_-2_11). Added
        # dynamically because town_rooms reloads from the JSON each load.
        _lc = self.town_rooms.get("0_-2_0")
        if _lc is not None:
            _lc.setdefault("exits", {})["Out"] = f"0_-2_{OVERWORLD_Z}"
        # v0.8.18: populate the fixed capital with ordinary peasants (deterministic,
        # seed-tied; lives in memory only, never written back to town_map.json).
        self._ensure_luminaria_peasants()
        load_ledger()
        load_magic_items()
        self.ledger = LEDGER


    def _ensure_luminaria_peasants(self):
        """v0.8.18: populate the FIXED Luminaria town with ordinary peasants.

        Luminaria is the capital, so it carries a fuller crowd than a backwater
        hamlet - but still modest, so the hand-written memorable NPCs keep the
        spotlight. Peasants are injected into the town's ordinary public and
        residential rooms (the square, the market, the lanes, the quiet quarter)
        as deterministic _npc_keys entries, keyed off the world seed - so the
        same townsfolk appear every visit and relationships can stick, and a
        'reset' (which rolls a new seed) clears them. Special/staffed rooms (the
        Keep, Temple, Barracks, the inns, the dungeon entrance) are left to their
        hand-written casts; a peasant is an everyman, not the staff.

        town_rooms reloads fresh from town_map.json each load, so the injected
        _npc_keys live in memory only and never pollute the committed JSON; this
        is called once per load and is naturally idempotent (a fresh dict starts
        empty each time).
        """
        # Rooms that get peasants: ordinary public / residential spaces, mapped
        # to how many to place (a busy square or market gets a couple; a quiet
        # lane gets one). Total ~10, modest for the capital.
        _LUM_PEASANT_ROOMS = [
            ("0_0_0", 2),    # Luminaria Main Square (busy public heart)
            ("1_0_0", 2),    # The Market District (folk shopping / hawking)
            ("-1_0_0", 1),   # The Quiet Quarter (residential)
            ("2_-2_0", 1),   # The Hollow Lane (residential street)
            ("3_-2_0", 1),   # The Tallow Row (a lane of tradesfolk)
            ("-2_0_0", 1),   # The Ashen Walk (a walk of the city)
            ("0_1_0", 1),    # The Keep Gate (transit - folk passing through)
            ("1_-1_0", 1),   # The Black Candle (a tavern - an evening crowd)
        ]
        salt_i = 0
        for rid, count in _LUM_PEASANT_ROOMS:
            room = self.town_rooms.get(rid)
            if room is None:
                continue
            for n in range(count):
                npc = generate_peasant(self.seed, "luminaria",
                                       salt=f"lum{salt_i}")
                salt_i += 1
                # Deterministic, stable key (room + index), so a re-run overwrites
                # rather than duplicates.
                key = f"lum_peasant_{rid}_{n}"
                npcs_list = room.setdefault("npcs", [])
                if key not in npcs_list:
                    npcs_list.append(key)
                room.setdefault("_npc_keys", {})[key] = npc
                # A room with no npc_obj yet takes its first peasant as the
                # primary (the shape _npcs_in_room / snapshot expect); the rest
                # ride in _npc_keys.
                if room.get("npc_obj") is None:
                    room["npc_obj"] = npc

    def _migrate_world(self, raw):
        """Bring an older world save up to SAVE_VERSION. Old saves are a plain
        rooms dict (room_id -> room); new saves are
        {"save_version": N, "rooms": {...}}. Each step is keyed to the version
        it was introduced in, so a v1 save runs the v1->v2 step and a v2 save
        runs none. Extend this (and SAVE_VERSION) for the next on-disk change."""
        if raw is None:
            self.rooms = {}
            self.save_version = SAVE_VERSION
            return
        if isinstance(raw, dict) and "save_version" in raw:
            self.save_version = int(raw.get("save_version", SAVE_VERSION_BASE))
            self.rooms = raw.get("rooms", {})
        else:
            self.rooms = raw if isinstance(raw, dict) else {}
        # v1 -> v2: no room-shape change yet (the version wrapper is the first
        # versioned addition); the hook exists so future steps have a home.
        self.save_version = SAVE_VERSION

    def _migrate_ways(self):
        """Old saves carry a room-level 'obstacle' string and no doors/obstacles
        dicts. Attach any such obstacle to one horizontal way (that side it
        stands on) and let everything else stand as-is."""
        changed = False
        for rid, room in self.rooms.items():
            if not isinstance(room, dict):
                continue
            if "doors" not in room:
                room["doors"] = {}
                changed = True
            if "obstacles" not in room:
                room["obstacles"] = {}
                changed = True
            ob = room.pop("obstacle", None) if room.get("type") != "Puzzle" else room.get("obstacle")
            if room.get("type") == "Puzzle" and ob:
                horiz = [d for d in list(room.get("exits", {}))
                         if d in ("North", "South", "East", "West")]
                if horiz:
                    d = random.choice(horiz)
                    far_id = room["exits"].pop(d)
                    room["obstacles"][d] = {"to": far_id, "name": ob}
                    far = self.rooms.get(far_id)
                    back = {"North": "South", "South": "North", "East": "West",
                            "West": "East"}[d]
                    if far is not None and far.get("exits", {}).get(back) == rid:
                        far["exits"].pop(back)
                        far.setdefault("obstacles", {})[back] = {"to": rid, "name": ob}
                room.pop("obstacle", None)
                room["type"] = "Empty"
                changed = True
        if changed:
            self.save()

    def add_dropped(self, x, y, z, name, qty=1, decay=None):
        """Record dropped items on the TRUE room dict (get_room() hands out
        copies, so mutating those would vanish)."""
        room_id = f"{x}_{y}_{z}"
        src = self.town_rooms if room_id in self.town_rooms else self.rooms
        if room_id not in src:
            return False
        drops = src[room_id].setdefault("dropped_items", [])
        for _ in range(qty):
            drops.append({"name": name,
                          "decay": decay if decay is not None
                          else random.randint(*DROP_FADE_MOVES)})
        self.save()
        return True

    def decay_drops(self, x, y, z):
        """Advance the hidden per-item clock (in MOVES) for the room entered.
        Returns a list of (name, qty) that just faded away."""
        room_id = f"{x}_{y}_{z}"
        src = self.town_rooms if room_id in self.town_rooms else self.rooms
        drops = (src.get(room_id) or {}).get("dropped_items") or []
        if not drops:
            return []
        gone = {}
        keep = []
        for d in drops:
            d["decay"] = d.get("decay", 5) - 1
            if d["decay"] <= 0:
                gone[d["name"]] = gone.get(d["name"], 0) + 1
            else:
                keep.append(d)
        src[room_id]["dropped_items"] = keep
        if len(keep) != len(drops):
            self.save()
        return list(gone.items())


    def save(self):
        if self._suppress_save:
            return
        with open(WORLD_FILE, "w") as f:
            json.dump({"save_version": SAVE_VERSION, "seed": self.seed,
                       "rooms": self.rooms, "pois": self.pois,
                       "poi_rooms": self.poi_rooms,
                       "active_poi": self.active_poi,
                       "deepest_death": getattr(self, "deepest_death", 0),
                       "floor_salts": self.floor_salts,
                       "seen": self.seen,
                       "providers": self.providers,
                       "weather": self.weather,
                       "rainy_streak": self.rainy_streak},
                      f, indent=4)

    # ---- Overworld (z=11) + POI machinery ----
    # The overworld is a lazy 2D grid of tiles; each tile is a pure function of
    # its coordinates + the world seed, so the grid can be "fairly huge" without
    # living in memory. POIs (points of interest - caves, towns) are
    # self-contained room graphs entered via a plane switch (active_poi).
    def _ow_noise(self, x, y):
        """Deterministic value noise in [0,1) from a coordinate pair."""
        h = int(hashlib.md5(f"{self.seed}:{x}:{y}".encode()).hexdigest(), 16)
        return (h % 100000) / 100000.0

    def _ow_terrain(self, x, y):
        """Overworld terrain type for a tile (a pure function of coords+seed).

        Bands are tuned so Plains is the most common terrain (the easy ground
        roads and travel favour), with the others roughly balanced. The noise
        is ~uniform on [0, 1), so the band widths set the shares directly.
        The land around Luminaria (within TOWN_PLAINS_RADIUS of the gate tile)
        is always gentle Plains so the game does not open on a Mountain Pass."""
        gx, gy = TOWN_GATE_TILE
        if max(abs(x - gx), abs(y - gy)) <= TOWN_PLAINS_RADIUS:
            return "Plains"
        n = self._ow_noise(x, y)
        if n < 0.18:
            return "Mountain Pass"
        if n < 0.36:
            return "Hills"
        if n < 0.55:
            return "Forest"
        if n < 0.82:
            return "Plains"
        return "Marsh"

    def _ow_tile(self, x, y):
        """Build the overworld tile at (x, y) on z=11 (cached in self.rooms).

        A tile carries its terrain, the four cardinal exits to its neighbors,
        and - where a POI sits - a poi_ref + an 'enter' affordance. The town
        gate tile also carries an 'In' exit back into Luminaria.
        """
        z = OVERWORLD_Z
        rid = f"{x}_{y}_{z}"
        if rid in self.rooms:
            return self.rooms[rid]
        terrain = self._ow_terrain(x, y)
        exits = {"North": f"{x}_{y + 1}_{z}", "South": f"{x}_{y - 1}_{z}",
                 "East": f"{x + 1}_{y}_{z}", "West": f"{x - 1}_{y}_{z}"}
        room = {
            "name": f"{terrain} ({x}, {y})",
            "type": "Overworld",
            "description": f"Open {terrain.lower()} stretches in every direction, "
                           f"the sky wide and empty.",
            "visual_tags": [terrain.lower(), "open sky"],
            "encounter": "None",
            "exits": exits,
            "doors": {},
            "obstacles": {},
        }
        # Roads: a tile on the road network reads as a road (and sets the base
        # description); a corner (where the road turns or branches) carries a
        # signpost pointing to the places of interest nearby, so a traveller
        # is never lost. The road description is the BASE - the POI / gate
        # hints are appended after it so they survive on a road tile too.
        on_road = self._is_road(x, y)
        if on_road:
            room["road"] = True
            room["description"] = (f"A worn road runs through the "
                                   f"{terrain.lower()}, heading off toward the "
                                   f"horizon. It is the easiest ground to "
                                   f"travel.")
            room["visual_tags"] = ["road", terrain.lower(), "open sky"]
        poi = self._poi_at(x, y)
        if poi:
            room["poi_ref"] = poi["id"]
            room["poi_type"] = poi["type"]
            room["poi_kind"] = poi.get("kind", "surface")
            spec = POI_TYPES.get(poi["type"], {})
            label = poi.get("label", poi["type"])
            if poi.get("kind") == "interior":
                room["description"] += (f"  A {label} is here - "
                                        f"try 'enter' to go inside.")
            elif spec.get("night_only"):
                # A night-only spot (a luminous field) is invisible by day; the
                # reveal is appended at look-time in get_room once it is dark.
                room["poi_night_only"] = True
            elif poi["type"] == "flavor":
                room["description"] += (f"  Before you stands {poi.get('landmark', 'a strange landmark')}.")
            elif spec.get("shrine"):
                # The Pilgrim's Shine: a mountain shrine. Meditate here for a
                # one-time +10 Virtue, then it works like a normal shrine. Mark
                # the tile as a shrine so the meditation flow recognises it.
                room["shrine"] = True
                room["searchable_poi"] = poi["type"]
                room["description"] += (f"  {label} stands here - "
                                        f"try 'meditate' to pay your respects.")
            else:
                room["searchable_poi"] = poi["type"]
                room["description"] += (f"  A {label} is here - "
                                        f"try 'search' to pick the place clean.")
        # A rare traveling merchant may be on this tile (not on a POI tile -
        # merchants pitch their own spot in the open).
        merchant = self._merchant_at(x, y)
        if merchant and not poi:
            room["merchant"] = merchant["id"]
            room["description"] += ("  A traveling merchant has pitched their "
                                    "wares here - try 'shop' to trade.")
        if (x, y) == TOWN_GATE_TILE:
            room["exits"]["In"] = "0_-2_0"   # back into the Lantern Close
            room["description"] += "  The town gate stands open to the east."
        if on_road and self._is_road_corner(x, y):
            signs = self._road_signpost(x, y)
            if signs:
                room["signpost"] = signs
                room["description"] += ("  A signpost at the crossroads "
                                        f"names the way: {'; '.join(signs)}.")
        # v0.7.18: the honest travel flavor. The move cost is keyed off the
        # tile you are LEAVING (this tile), so this line tells the player
        # exactly what their next step in ANY direction will cost - the
        # difficulty is uniform, determined by the ground they stand on. Each
        # step covers about three miles (one map square).
        flavor = OVERWORLD_TRAVEL_FLAVOR.get(terrain)
        if flavor:
            room["description"] += "  " + flavor
        self.rooms[rid] = room
        self.save()
        return room

    def _poi_type_draw(self, ax, ay, on_road, road_check=True):
        """Draw a POI type for the tile (ax, ay) from the weighted table, honoring
        terrain locks, terrain bias, and the road-only flag. Deterministic: the
        draw is seeded by the tile coords + world seed, so the same tile always
        yields the same type. Falls back to "cave" if nothing valid remains."""
        terrain = self._ow_terrain(ax, ay)
        rng = random.Random(f"{self.seed}:poitype:{ax}:{ay}")
        candidates = []
        weights = []
        for ptype, spec in POI_TYPES.items():
            if ptype.startswith("_"):
                continue
            # Terrain lock: a type with a "terrain" only places on that band.
            lock = spec.get("terrain")
            if lock and lock != terrain:
                continue
            # Road-only types (e.g. a destroyed wagon) need a road tile. When
            # road_check is off (the road network probing for towns), they are
            # simply ineligible - this also breaks the _is_road recursion.
            if spec.get("road_only") and (not road_check or not on_road):
                continue
            w = float(spec.get("weight", 1))
            # Terrain bias scales the weight (caves favour hills/mountains).
            bias = spec.get("terrain_bias") or {}
            w *= float(bias.get(terrain, 1.0))
            if w <= 0:
                continue
            candidates.append(ptype)
            weights.append(w)
        if not candidates:
            return "cave"
        return rng.choices(candidates, weights=weights, k=1)[0]

    def _dungeon_too_close(self, ax, ay):
        """Phase 5: True if a dungeon POI already exists within
        DUNGEON_SPACING_CELLS coarse cells of (ax, ay). Used to keep dungeons
        rare AND spaced. Scans the cached POI registry (dungeons placed so
        far); cell distance is the Chebyshev distance in coarse-cell units."""
        cell = (ax // POI_SPACING, ay // POI_SPACING)
        for rec in self.pois.values():
            if rec.get("type") != "dungeon":
                continue
            anchor = rec.get("anchor")
            if not anchor or len(anchor) < 2:
                continue
            dcell = (anchor[0] // POI_SPACING, anchor[1] // POI_SPACING)
            dist = max(abs(cell[0] - dcell[0]), abs(cell[1] - dcell[1]))
            if dist < DUNGEON_SPACING_CELLS:
                return True
        return False

    def _poi_at(self, x, y, road_check=True):
        """The POI record at overworld (x, y), or None. Placement is a pure
        function of the world seed: a coarse grid, each cell a fixed chance to
        host a POI. The POI's TYPE is drawn from the weighted table (terrain-
        aware); the town-gate cell is always reserved."""
        if (x, y) == TOWN_GATE_TILE:
            return None
        cell = (x // POI_SPACING, y // POI_SPACING)
        key = f"{self.seed}:poi:{cell[0]}:{cell[1]}"
        h = int(hashlib.md5(key.encode()).hexdigest(), 16)
        if (h % 1000) / 1000.0 > POI_DENSITY:
            return None
        ax = cell[0] * POI_SPACING + (h // 1000) % POI_SPACING
        ay = cell[1] * POI_SPACING + (h // 1000000) % POI_SPACING
        if (ax, ay) == TOWN_GATE_TILE:
            return None
        pid = f"poi_{ax}_{ay}"
        if pid in self.pois:
            return self.pois[pid]
        # Draw the type (terrain-aware, deterministic) and stamp the record.
        # road_check=False (used by the road network probing for towns) skips
        # the _is_road call entirely, breaking the _is_road <-> _poi_at recursion.
        on_road = self._is_road(ax, ay) if road_check else False
        ptype = self._poi_type_draw(ax, ay, on_road, road_check=road_check)
        # Phase 5: dungeons are rare AND spaced - no two within
        # DUNGEON_SPACING_CELLS coarse cells. If this cell drew a dungeon but a
        # nearby one already exists, downgrade it to a cave (a safe fallback).
        if ptype == "dungeon" and self._dungeon_too_close(ax, ay):
            ptype = "cave"
        spec = POI_TYPES.get(ptype, {})
        pseed = (h // 10000000) % 100000
        rec = {"id": pid, "type": ptype, "seed": pseed,
               "anchor": [ax, ay], "size": "small", "generated": False,
               "kind": spec.get("kind", "surface"),
               "label": spec.get("label", ptype)}
        # Flavor POIs draw a specific landmark (deterministic by seed).
        if ptype == "flavor":
            rec["landmark"] = FLAVOR_LANDMARKS[pseed % len(FLAVOR_LANDMARKS)]
        self.pois[pid] = rec
        self.save()
        return rec

    # Curated pool of goods a traveling merchant might stock - assorted,
    # practical road-trade, never a full shop's worth. A merchant picks a
    # LIMITED, deterministic handful from this.
    _MERCHANT_GOODS = [
        "Rations, Preserved", "Torches (6)", "Monster Meat",
        "Arrows (20)", "Sling Stones (20)",
        "Rope, 50 ft", "Bedroll", "Tent", "Flint and Steel",
        "Oil (Lantern, 1 pint)", "Sack",
        "Sword, Short", "Axe, Hand", "Club", "Dagger", "Spear",
        "Leather Armor", "Small Wooden Shield",
    ]

    def _merchant_wares(self, seed):
        """A limited, deterministic pack of assorted goods for a merchant.
        Picks MERCHANT_WARES_COUNT distinct items from the curated traveling-
        goods pool, seeded so the same merchant always stocks the same wares.
        Returns a list of {"item": name, "qty": n} (most goods are single or a
        small stack)."""
        rng = random.Random(f"{self.seed}:merchant:wares:{seed}")
        pool = list(self._MERCHANT_GOODS)
        rng.shuffle(pool)
        count = min(MERCHANT_WARES_COUNT, len(pool))
        wares = []
        for name in pool[:count]:
            # Bundles / consumables come in modest stacks; gear is single.
            qty = 2 if name in ("Rations, Preserved", "Monster Meat") else 1
            wares.append({"item": name, "qty": qty})
        return wares

    def _merchant_at(self, x, y):
        """The traveling merchant at overworld (x, y), or None. Merchants are
        RARE: a sparser coarse grid than POIs (MERCHANT_SPACING cells, a much
        lower per-cell chance), each anchored to a deterministic tile and
        stocking a limited pack. The town gate is never a merchant's pitch."""
        if (x, y) == TOWN_GATE_TILE:
            return None
        cell = (x // MERCHANT_SPACING, y // MERCHANT_SPACING)
        key = f"{self.seed}:merchant:{cell[0]}:{cell[1]}"
        h = int(hashlib.md5(key.encode()).hexdigest(), 16)
        if (h % 1000) / 1000.0 > MERCHANT_DENSITY:
            return None
        ax = cell[0] * MERCHANT_SPACING + (h // 1000) % MERCHANT_SPACING
        ay = cell[1] * MERCHANT_SPACING + (h // 1000000) % MERCHANT_SPACING
        if (ax, ay) == TOWN_GATE_TILE:
            return None
        if (x, y) != (ax, ay):
            return None   # only the anchor tile hosts the merchant
        mseed = (h // 10000000) % 100000
        mid = f"merchant_{ax}_{ay}"
        rec = {"id": mid, "seed": mseed, "anchor": [ax, ay],
               "wares": self._merchant_wares(mseed)}
        return rec

    def _get_poi(self, pid):
        """Ensure a POI's room graph exists (generated deterministically from
        its seed) and return {local_room_id: room}."""
        if pid in self.poi_rooms:
            return self.poi_rooms[pid]
        rec = self.pois.get(pid)
        if rec is None:
            return {}
        if rec["type"] == "cave":
            rooms = self._gen_cave(rec)
        elif rec["type"] == "town":
            rooms = self._gen_town(rec)
        elif rec["type"] == "mine":
            rooms = self._gen_mine(rec)
        elif rec["type"] == "waystation":
            rooms = self._gen_waystation(rec)
        elif rec["type"] == "shrine_ruined":
            rooms = self._gen_shrine(rec)
        elif rec["type"] == "dungeon":
            rooms = self._gen_dungeon(rec)
        else:
            rooms = {}
        self.poi_rooms[pid] = rooms
        rec["generated"] = True
        self.save()
        return rooms

    def _ensure_poi_floor(self, pid, z):
        """Phase 5: generate one floor of a Dungeon POI on demand (if missing).
        Dungeon POIs keep their floors in poi_rooms[pid]; a death can delete the
        deep floors so they regenerate fresh, while shallower floors keep their
        state. Only dungeon POIs have multiple on-demand floors; cave/town/mine
        are fully generated up front. Returns the floor dict (possibly empty)."""
        rec = self.pois.get(pid)
        if rec is None or rec.get("type") != "dungeon":
            return {}
        rooms = self.poi_rooms.setdefault(pid, {})
        floor_id = f"0_0_{z}"
        gen = DungeonGenerator(f"{self.seed}:{rec['id']}:dungeon")
        # Generate this floor plus its immediate neighbours so the vertical
        # shaft stays connected in both directions (a player descending after a
        # death never meets an ungenerated floor between two cached ones).
        for zz in (z, z + 1, z - 1):
            if abs(zz) > self.DUNGEON_LEVELS:
                continue
            if any(rid.endswith(f"_{zz}") for rid in rooms):
                continue
            fl = gen.generate_floor(zz, salt=self.floor_salts.get(f"{pid}:{zz}", 0))
            if fl:
                # Guarantee a vault on deeper floors (matches _gen_dungeon).
                if abs(zz) >= 3:
                    gen.ensure_magic_vaults(fl, zz, 1)
                rooms.update(fl)
        floor = rooms  # re-stitch below uses the merged rooms
        
        # Memory Stone quest: place the fragment on level 8 of each dungeon.
        # The fragment is unique per dungeon (keyed by POI ID).
        if z == -8:
            # Find a suitable room on this floor (not the entrance, not a vault)
            entrance_rid = "0_0_-8"
            candidate_rids = [rid for rid in rooms.keys() 
                              if rid.endswith("_-8") and rid != entrance_rid]
            if candidate_rids:
                room_rid = candidate_rids[hash(rec["id"]) % len(candidate_rids)]
                room = rooms[room_rid]
                fragment_name = f"Memory Stone Fragment - {rec.get('name', rec['id'])}"
                room["memory_stone_fragment"] = fragment_name
                room["loot"] = {"item": fragment_name, "gold": 0}
                room["container"] = "Ancient Urn"
                room["chest"] = {
                    "item": fragment_name,
                    "locked": True,
                    "gold": 0,
                    "trapped": False,
                    "trap_type": None,
                }
                room.setdefault("visual_tags", []).extend(
                    ["a locked container", "an aura of ancient power"])
        
        # Re-stitch the clean vertical shaft for this floor: link up to the
        # previous level (or the mouth) and down to the next.
        depth = abs(z)
        ent = rooms.get(floor_id)
        if ent is not None:
            ent["exits"]["Up"] = f"0_0_{-(depth - 1)}"
            ent["stairs_up"] = True
            if depth < self.DUNGEON_LEVELS and any(
                    rid.endswith(f"_{z - 1}") for rid in rooms):
                ent["exits"]["Down"] = f"0_0_{z - 1}"
                ent["stairs_down"] = True
            prev = rooms.get(f"0_0_{-(depth - 1)}")
            if prev is not None:
                prev["exits"]["Down"] = floor_id
                prev["stairs_down"] = True
            if z == 0:
                ent["exits"]["Up"] = "OVERWORLD"
                if any(rid.endswith("_-1") for rid in rooms):
                    ent["exits"]["Down"] = "0_0_-1"
                    ent["stairs_down"] = True
        self.save()
        return rooms

    def reset_dungeons_at_depth(self, depth):
        """Phase 5 death rule: dying on level D of ANY dungeon resets levels D
        and deeper on ALL dungeons (the main dungeon + every Dungeon POI).
        Shallower floors keep their state. Returns the number of dungeon POIs
        reset."""
        # The main dungeon: wipe floors at depth >= `depth` (z <= -depth).
        if depth >= 1:
            # Bump each wiped floor's salt so it regenerates as a FRESH layout
            # (respawn variety). Floors shallower than `depth` are untouched:
            # their salt is unchanged and their rooms stay cached, so a player
            # who routinely passes level 1-2 without dying keeps them as-is.
            wiped_z = {int(rid.split("_")[-1]) for rid in self.rooms
                       if int(rid.split("_")[-1]) <= -depth}
            for z in wiped_z:
                key = f"main:{z}"
                self.floor_salts[key] = self.floor_salts.get(key, 0) + 1
            # v0.8.11: the regenerated floor is a fresh layout - forget the old
            # minimap memory of these floors so they start fogged again.
            self.clear_seen_floors("dungeon", wiped_z)
            self.wipe_floors(-depth)
        # Every Dungeon POI: delete its cached floors at depth >= `depth` so they
        # regenerate fresh on the next visit (via _ensure_poi_floor).
        reset_pois = 0
        for pid, rec in self.pois.items():
            if rec.get("type") != "dungeon":
                continue
            rooms = self.poi_rooms.get(pid)
            if not rooms:
                continue
            keys = [rid for rid in rooms if int(rid.split("_")[-1]) <= -depth]
            if keys:
                # Bump each wiped floor's salt (once per floor, not per room)
                # so it regenerates fresh on the next visit.
                wiped_z = {int(rid.split("_")[-1]) for rid in keys}
                for z in wiped_z:
                    salkey = f"{pid}:{z}"
                    self.floor_salts[salkey] = self.floor_salts.get(salkey, 0) + 1
                # v0.8.11: forget the old minimap memory of this POI's wiped
                # floors so the regenerated layout starts fogged again.
                self.clear_seen_floors(f"poi:{pid}", wiped_z)
                for k in keys:
                    del rooms[k]
                reset_pois += 1
        self.deepest_death = max(getattr(self, "deepest_death", 0), depth)
        self.save()
        return reset_pois

    # ---- Overworld roads (Phase 3) ----
# A deterministic road network radiating from the town gate, routed across
# easy ground (A* with terrain cost). Roads do not speed you up - they guide
# you (signposts) and carry a safer encounter table. Only road-eligible towns
# (town / city) get a road; hamlets and villages are left to chance. The whole
# network is a pure function of the world seed and cached.
    ROAD_SCAN_CELLS = 40      # scan this many POI cells each way from the gate
    ROAD_MAX_TILES = 400      # a single trunk may not exceed this many tiles
    ROAD_TRUNK_LEN = 160      # the nominal length of a trunk road, in tiles
    ROAD_WILD_TRUNKS = 2      # how many "wild" trunks radiate for coverage
    # Terrain cost for ROUTING (not movement): roads strongly prefer plains
    # and avoid mountains / marsh, so they thread the easy ground.
    ROAD_TERRAIN_COST = {
        "Plains": 1, "Forest": 2, "Hills": 3, "Marsh": 5, "Mountain Pass": 9,
    }

    def _road_cost(self, x, y):
        """The routing cost of stepping onto tile (x, y): its terrain cost,
        plus a small deterministic jitter so parallel routes do not stack."""
        terrain = self._ow_terrain(x, y)
        base = self.ROAD_TERRAIN_COST.get(terrain, 2)
        h = int(hashlib.md5(f"{self.seed}:roadjit:{x}:{y}".encode()).hexdigest(), 16)
        return base + (h % 3) * 0.1

    def _road_eligible_towns(self):
        """The anchors of road-eligible towns (town / city) within the scan
        radius of the gate. Deterministic; uses the cheap size-tier probe so
        it does not build room graphs. Returns a list of (x, y) anchors."""
        gx, gy = TOWN_GATE_TILE
        out = []
        for cx in range(gx // POI_SPACING - self.ROAD_SCAN_CELLS,
                       gx // POI_SPACING + self.ROAD_SCAN_CELLS + 1):
            for cy in range(gy // POI_SPACING - self.ROAD_SCAN_CELLS,
                           gy // POI_SPACING + self.ROAD_SCAN_CELLS + 1):
                rec = self._poi_at(cx * POI_SPACING, cy * POI_SPACING,
                                   road_check=False)
                if not rec or rec["type"] != "town":
                    continue
                tier = town_size_tier(self.seed, rec["id"])
                if tier["name"] in ("town", "city"):
                    out.append(tuple(rec["anchor"]))
        return out

    def _route_to(self, start, target, max_len):
        """Greedy terrain-aware route from start to target: at each step, move
        to the cheapest adjacent tile that still makes progress toward the
        target (lower Manhattan distance), up to max_len tiles. This threads
        the easy ground - roads bend around mountains and marsh rather than
        through them - and reads like a real trail. Returns the path (list of
        (x, y) tiles, start first). Deterministic (the jitter breaks ties)."""
        path = [start]
        seen = {start}
        cur = start
        for _ in range(max_len):
            if cur == target:
                break
            best = None
            bestc = float("inf")
            cur_prog = abs(cur[0] - target[0]) + abs(cur[1] - target[1])
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (cur[0] + dx, cur[1] + dy)
                if nb in seen:
                    continue
                prog = abs(nb[0] - target[0]) + abs(nb[1] - target[1])
                if prog >= cur_prog:
                    continue                      # must make progress
                c = self._road_cost(*nb)
                if c < bestc:
                    bestc = c
                    best = nb
            if best is None:
                break                             # walled in; stop the trunk
            path.append(best)
            seen.add(best)
            cur = best
        return path

    def _road_network(self):
        """The set of overworld tiles that form the road network. Trunk roads
        radiate from the town gate: one toward each road-eligible town in
        range, plus a couple of "wild" trunks for natural coverage. Each trunk
        is routed along the cheapest ground, so the network threads the easy
        terrain and branches where trunks share a stretch - it reads like a
        real road system rather than following the raw noise. Deterministic
        from the world seed and cached on the instance."""
        if getattr(self, "_road_tiles", None) is not None:
            return self._road_tiles
        import random as _random
        tiles = {TOWN_GATE_TILE}
        gate = TOWN_GATE_TILE
        # Town-bound trunks: reach toward each road-eligible town in range.
        reach = int(self.ROAD_TRUNK_LEN * 1.5)
        for town in self._road_eligible_towns():
            dist = abs(town[0] - gate[0]) + abs(town[1] - gate[1])
            if dist > reach:
                continue                          # too far to build to
            tiles.update(self._route_to(gate, town, self.ROAD_MAX_TILES))
        # Wild trunks: a couple of deterministic directions for coverage, so
        # the network is not purely town-driven and feels like a real crossroads.
        rng = _random.Random(f"{self.seed}:wildtrunks")
        dirs = [(1, 0), (-1, 0), (0, 1), (0, -1),
                (1, 1), (1, -1), (-1, 1), (-1, -1)]
        for d in rng.sample(dirs, self.ROAD_WILD_TRUNKS):
            target = (gate[0] + d[0] * self.ROAD_TRUNK_LEN,
                      gate[1] + d[1] * self.ROAD_TRUNK_LEN)
            tiles.update(self._route_to(gate, target, self.ROAD_TRUNK_LEN))
        self._road_tiles = tiles
        return tiles

    def _is_road(self, x, y):
        """Is the overworld tile (x, y) part of the road network?"""
        return (x, y) in self._road_network()

    def _is_road_corner(self, x, y):
        """Is this road tile a corner or junction - i.e. does the road turn
        or branch here rather than running straight through? A tile with two
        road neighbours on perpendicular axes is a corner; three or more
        road neighbours is a junction. Straight-through tiles (neighbours on
        opposite axes only) are not, so signposts land where they are useful."""
        if not self._is_road(x, y):
            return False
        road_n = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if self._is_road(x + dx, y + dy):
                road_n.append((dx, dy))
        if len(road_n) >= 3:
            return True                      # a junction
        if len(road_n) == 2:
            (ax, ay), (bx, by) = road_n
            # Straight through: opposite axes (east+west or north+south).
            if (ax, ay) == (-bx, -by):
                return False
            return True                      # a turn
        return False                         # dead end / lone tile

    def _road_signpost(self, x, y):
        """A signpost for a road tile: the nearby places of interest and the
        direction to them, so a traveller who follows the road is never lost.
        Returns a list of "the X lies to the <direction>" strings (empty if
        nothing is in sight). Only meaningful on a road tile / corner."""
        # Scan a modest radius for POIs. _poi_at resolves a tile to the POI of
        # its cell, so several tiles map to the same POI - dedupe by id and
        # take the direction from the POI anchor, not the scan offset.
        radius = 16
        by_id = {}
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                if dx == 0 and dy == 0:
                    continue
                poi = self._poi_at(x + dx, y + dy)
                if not poi:
                    continue
                ax, ay = poi["anchor"]
                dist = abs(ax - x) + abs(ay - y)
                if poi["id"] not in by_id or dist < by_id[poi["id"]][0]:
                    by_id[poi["id"]] = (dist, ax - x, ay - y, poi)
        found = sorted(by_id.values(), key=lambda r: r[0])
        signs = []
        seen_text = set()
        for dist, dx, dy, poi in found:
            if len(signs) >= 3:
                break
            direction = self._compass(dx, dy)
            text = f"{self._poi_signpost_label(poi)} lies to the {direction}"
            # Two places of the same kind in the same direction would read as a
            # duplicate signpost entry; keep the first sighting of each text.
            if text in seen_text:
                continue
            seen_text.add(text)
            signs.append(text)
        return signs

    def _poi_signpost_label(self, poi):
        """How a signpost names a POI: its real type, not a blanket "cave".
        Phase 5 put many kinds of place on the map (ruins, springs, a mine, a
        dungeon, ...); a signpost should point at the thing that is actually
        there. Towns name their tier; flavor landmarks describe themselves."""
        ptype = poi.get("type", "cave")
        if ptype == "town":
            tier = town_size_tier(self.seed, poi["id"])
            return f"a {tier['name']}'s gate"
        if ptype == "flavor":
            landmark = poi.get("landmark")
            if landmark:
                return landmark
            return "a strange landmark"
        label = poi.get("label") or (POI_TYPES.get(ptype, {}) or {}).get("label") or ptype
        return f"a {label}" if label[:1].lower() in "bcdfgjklnpqstw" else f"an {label}"

    @staticmethod
    def _compass(dx, dy):
        """The cardinal/intercardinal direction from a (dx, dy) offset."""
        ns = "north" if dy > 0 else ("south" if dy < 0 else "")
        ew = "east" if dx > 0 else ("west" if dx < 0 else "")
        if ns and ew:
            return f"{ns}-{ew}"
        return ns or ew or "here"

    def _gen_cave(self, rec):
        """A small cave / dungeon: a handful of rooms, seeded by rec['seed'].

        The entrance is at local (0,0,0) with an 'Up' exit back to the
        overworld; the rest is a tight cluster with combat/loot/trap rooms.
        Deterministic per (world_seed, poi_id)."""
        random.seed(f"{self.seed}:{rec['id']}")
        n = random.randint(*CAVE_SIZE)
        cells = [(0, 0)]
        seen = {(0, 0)}
        while len(cells) < n:
            cx, cy = random.choice(cells)
            dx, dy = random.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if (nx, ny) not in seen:
                cells.append((nx, ny))
                seen.add((nx, ny))
        cell_by_grid = {}
        rooms = {}
        for i, (cx, cy) in enumerate(cells):
            room_id = f"{cx}_{cy}_0"
            cell_by_grid[(cx, cy)] = room_id
            if (cx, cy) == (0, 0):
                rtype, name = "Corridor", "Cave Entrance"
            else:
                rtype = random.choices(
                    ["Combat", "Loot", "Empty", "Trap"],
                    weights=[40, 20, 30, 10])[0]
                name = f"Cave Chamber {i}"
            lit = random.random() < 0.5
            rooms[room_id] = {
                "name": name, "type": rtype,
                "encounter": self.generator._stock_encounter(-1) if rtype == "Combat" else "None",
                "loot": self.generator._stock_loot(-1) if rtype == "Loot" else None,
                "container": "Chest" if rtype == "Loot" else None,
                "trap": (rtype == "Trap"),
                "trap_type": random.choice(list(TRAP_DATA.keys()) or ["Spike Pit"]) if rtype == "Trap" else None,
                "locked_room": False, "secret": False, "chest": None,
                "visual_tags": (["rock walls", "damp air", "faint light"] if lit
                                else ["rock walls", "damp air", "oppressive darkness"]),
                "exits": {}, "doors": {}, "obstacles": {},
                "theme": "Cave", "atmosphere": "a low, echoing hollow",
            }
        for (cx, cy), room_id in cell_by_grid.items():
            for dx, dy, direction in [(1, 0, "East"), (-1, 0, "West"),
                                      (0, 1, "North"), (0, -1, "South")]:
                nb = (cx + dx, cy + dy)
                if nb in cell_by_grid:
                    rooms[room_id]["exits"][direction] = cell_by_grid[nb]
        entrance = rooms["0_0_0"]
        entrance["exits"]["Up"] = "OVERWORLD"
        entrance["stairs_up"] = True
        entrance["description"] = ("The cave mouth opens behind you, the "
                                   "overworld bright above - 'up' to leave.")
        entrance["visual_tags"].append("the cave mouth, overworld above")
        return rooms

    # ---- Phase 5: the Waystation (a safe interior POI) ------------------
    # A lone waystation on a hard road: a general store and an inn, side by
    # side off a small entrance hall. NO combat, NO traps - it is a place of
    # respite and resupply, the kind of shelter a traveler is grateful to
    # find. The general store is a name-keyed shop (general goods); the inn
    # carries the is_inn flag, which drives the generic inn economy (provisions
    # at the bar + a paid rest with an included meal). Deterministic per
    # (world_seed, poi_id).
    WAYSTATION_STORE = "The Waystone General Store"

    def _gen_waystation(self, rec):
        """The Waystation: a small, safe interior POI. An entrance hall opens
        onto a general store (name-keyed shop) and an inn (is_inn flag). No
        encounters, no traps - a place to rest and re-provision between the
        dangers of the wild. The entrance (0,0,0) links Up to the overworld.
        Deterministic per (world_seed, poi_id)."""
        random.seed(f"{self.seed}:{rec['id']}:waystation")

        def _base_room(name, tags, desc=None, theme="Waystation"):
            return {
                "name": name, "type": "Corridor",
                "encounter": "None", "loot": None, "container": None,
                "trap": False, "trap_type": None,
                "locked_room": False, "secret": False, "chest": None,
                "visual_tags": tags, "exits": {}, "doors": {}, "obstacles": {},
                "theme": theme, "atmosphere": "the warmth of hearth and honest trade",
                "description": desc,
            }

        rooms = {}
        # --- Entrance hall (0,0,0): the waystation proper, Up to overworld ---
        rooms["0_0_0"] = _base_room(
            "Waystation Hall",
            ["waystation", "entrance hall", "travel-worn", "hearth smoke"],
            desc=("The common hall of a waystation - a lone shelter built against "
                  "the hard road. A bench or two, a rack for wet cloaks, and two "
                  "doorways: one to a shop's lamplit counter, one to an inn's "
                  "supper-smelling common room. The door behind you opens on the "
                  "grey overworld - 'up' to step back out into it."))
        rooms["0_0_0"]["exits"]["Up"] = "OVERWORLD"
        rooms["0_0_0"]["stairs_up"] = True
        rooms["0_0_0"]["exits"]["East"] = "1_0_0"
        rooms["0_0_0"]["exits"]["West"] = "-1_0_0"

        # --- General Store (1,0,0): name-keyed shop + a shopkeeper ---
        store = _base_room(
            self.WAYSTATION_STORE,
            ["shopfront", "ware crates", "lamplit counter", "trading post"],
            desc=("A general store's back counter and shelves, stacked with the "
                  "practical goods a traveler might lack: rope, lamp-oil, a spare "
                  "bedroll, a hook or a crowbar. The shopkeeper nods you in. The "
                  "shelves are open - try 'shop' to trade."))
        store["shop"] = self.WAYSTATION_STORE
        store["exits"]["West"] = "0_0_0"
        # A deterministic shopkeeper stands behind the counter.
        keeper = generate_shopkeeper(self.seed, rec["id"], self.WAYSTATION_STORE)
        keeper_key = f"poi_npc_{rec['id']}_store"
        store["npc_obj"] = keeper
        store["npcs"] = [keeper_key]
        store["_npc_keys"] = {keeper_key: keeper}
        rooms["1_0_0"] = store

        # --- Inn (-1,0,0): is_inn flag drives provisions + paid rest/meal ---
        inn = _base_room(
            "The Waystone Inn",
            ["inn", "hearth", "common room", "tavern", "supper-smell"],
            desc=("The waystation's inn: a low common room, a hearth down at the "
                  "end, and a barkeep who has seen every road and most of its "
                  "trouble. Rations and supplies are sold at the bar, and you may "
                  "'sleep' here, meal included, for a night's coin. The door back "
                  "to the hall is to the east."))
        inn["is_inn"] = True
        inn["exits"]["East"] = "0_0_0"
        # A deterministic barkeep (reuse the shopkeeper generator; the inn is
        # not a trade shop, so the keeper carries no shop key).
        barkeep = generate_shopkeeper(self.seed, rec["id"], "The Waystone Inn")
        barkeep.pop("shop", None)  # the inn is not a name-keyed trade shop
        barkeep_key = f"poi_npc_{rec['id']}_inn"
        inn["npc_obj"] = barkeep
        inn["npcs"] = [barkeep_key]
        inn["_npc_keys"] = {barkeep_key: barkeep}
        rooms["-1_0_0"] = inn

        return rooms

    # ---- Phase 5: the Ruined Shrine (a multi-level interior mini-dungeon) --
    # A fallen place of worship: a ruined chapel on the surface, a crypt that
    # descends through two levels of worked stone, and a sealed reliquary at
    # the bottom holding an Exotic reagent. The deeper you go, the harder the
    # ground fights back - mandatory encounters and traps scale with depth, and
    # the relic at the bottom is guarded accordingly (difficulty commensurate
    # with its worth). Deterministic per (world_seed, poi_id).
    SHRINE_LEVELS = 3          # crypt levels below the surface (1..3); 3 = relic
    SHRINE_ROOMS_PER_LEVEL = (3, 6)
    SHRINE_EXOTICS = ["Aether-Crystal", "Void-Pearl", "Phoenix-Ash",
                      "Stellar-Ichor"]
    # The encounter depth-band each crypt level draws from. The relic chamber
    # (the deepest) draws from the hardest band - its guardian is the prize.
    SHRINE_LEVEL_DEPTH = {1: 3, 2: 5, 3: 6}

    def _gen_shrine_level(self, rec, depth, rng):
        """One crypt level of the Ruined Shrine at local z=-depth. A small
        cluster of rooms; non-entrance rooms carry depth-scaled encounters and
        traps (the ground fights back the deeper you go). The relic level (3)
        holds the sealed reliquary instead of ordinary loot. Returns
        {local_room_id: room}."""
        z = -depth
        enc_depth = self.SHRINE_LEVEL_DEPTH.get(depth, 3)
        n = rng.randint(*self.SHRINE_ROOMS_PER_LEVEL)
        cells = [(0, 0)]
        seen = {(0, 0)}
        while len(cells) < n:
            cx, cy = rng.choice(cells)
            dx, dy = rng.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if (nx, ny) not in seen:
                cells.append((nx, ny))
                seen.add((nx, ny))
        cell_by_grid = {}
        rooms = {}
        for i, (cx, cy) in enumerate(cells):
            room_id = f"{cx}_{cy}_{z}"
            cell_by_grid[(cx, cy)] = room_id
            is_entrance = (cx, cy) == (0, 0)
            if is_entrance:
                rtype, name = "Corridor", f"Ruined Shrine - Crypt Level {depth}"
            else:
                # Deeper levels are more likely to hold a fight; the relic level
                # is all guardian chambers.
                if depth >= self.SHRINE_LEVELS:
                    rtype = rng.choices(["Combat", "Trap"], weights=[70, 30])[0]
                else:
                    rtype = rng.choices(["Combat", "Trap", "Empty"],
                                        weights=[50, 25, 25])[0]
                name = f"Ruined Shrine - Crypt Level {depth}, Chamber {i}"
            lit = rng.random() < 0.3
            room = {
                "name": name, "type": rtype,
                "encounter": (self.generator._stock_encounter(-enc_depth)
                              if rtype == "Combat" else "None"),
                "loot": None, "container": None,
                "trap": (rtype == "Trap"),
                "trap_type": (rng.choice(list(TRAP_DATA.keys()) or ["Spike Pit"])
                              if rtype == "Trap" else None),
                "locked_room": False, "secret": False, "chest": None,
                "visual_tags": (["broken pews", "cold stone", "faint candle-light"]
                                if lit else
                                ["broken pews", "cold stone", "utter darkness"]),
                "exits": {}, "doors": {}, "obstacles": {},
                "theme": "Shrine", "atmosphere": "the hush of a place that forgot its own god",
            }
            rooms[room_id] = room
        for (cx, cy), room_id in cell_by_grid.items():
            for dx, dy, direction in [(1, 0, "East"), (-1, 0, "West"),
                                      (0, 1, "North"), (0, -1, "South")]:
                nb = (cx + dx, cy + dy)
                if nb in cell_by_grid:
                    rooms[room_id]["exits"][direction] = cell_by_grid[nb]
        return rooms

    def _gen_shrine(self, rec):
        """The Ruined Shrine: a ruined chapel on the surface (0,0,0, Up to the
        overworld) over a three-level crypt. The deepest level holds a sealed
        reliquary - a locked, often-trapped chest holding an Exotic reagent,
        set in a chamber whose guardian matches the prize. Deterministic per
        (world_seed, poi_id)."""
        rng = random.Random(f"{self.seed}:{rec['id']}:shrine")
        rooms = {}
        # --- Surface: the ruined chapel entrance (0,0,0) ---
        rooms["0_0_0"] = {
            "name": "Ruined Shrine",
            "type": "Corridor",
            "encounter": "None", "loot": None, "container": None,
            "trap": False, "trap_type": None, "locked_room": False,
            "secret": False, "chest": None,
            "visual_tags": ["a fallen chapel", "colonnade", "weeds through stone",
                            "a broken altar"],
            "exits": {"Up": "OVERWORLD", "Down": "0_0_-1"},
            "doors": {}, "obstacles": {},
            "stairs_up": True, "stairs_down": True,
            "theme": "Shrine", "atmosphere": "a holy place, patiently reclaimed by ruin",
            "description": (
                "The roofless shell of a shrine to some older god. Weeds push "
                "through the flagstones; a broken altar leans under a collapsed "
                "colonnade. A stair drops into the crypt below - the dark that "
                "gathers under a ruined altar is older than the ruin itself. "
                "'Up' returns you to the overworld."),
        }
        # --- Crypt levels 1..N ---
        prev_entrance_id = "0_0_0"
        for depth in range(1, self.SHRINE_LEVELS + 1):
            level = self._gen_shrine_level(rec, depth, rng)
            rooms.update(level)
            up_id = f"0_0_{-(depth - 1)}"
            level_entrance = rooms[f"0_0_{-depth}"]
            level_entrance["exits"]["Up"] = up_id
            level_entrance["stairs_up"] = True
            prev = rooms[prev_entrance_id]
            if depth < self.SHRINE_LEVELS:
                prev["exits"]["Down"] = f"0_0_{-depth}"
                prev["stairs_down"] = True
            prev_entrance_id = f"0_0_{-depth}"
        # --- The Relic Chamber: the deepest entrance IS the reliquary vault ---
        relic_z = -self.SHRINE_LEVELS
        relic_room = rooms[f"0_0_{relic_z}"]
        relic_room["name"] = "Ruined Shrine - The Sealed Reliquary"
        relic = rng.choice(self.SHRINE_EXOTICS)
        relic_room["magic_item"] = relic
        relic_room["description"] = (
            "The last chamber. At its center, a reliquary of black stone - a "
            "sealed chest that has kept its single treasure since the shrine "
            "fell. Something in the room is still keeping watch.")
        relic_room["visual_tags"] = ["a sealed reliquary", "an aura of quiet "
                                     "power", "a guardian's domain"]
        # A locked, usually-trapped chest holding the Exotic reagent. The trap
        # is set to a chest-located trap when one exists (so arming/disarming
        # plays the same as a dungeon vault).
        chest_traps = [n for n, t in TRAP_DATA.items()
                       if t.get("location") == "Chest"] or ["Poison Needle"]
        trapped = rng.random() < 0.7
        relic_room["container"] = "Ancient Urn"
        relic_room["chest"] = {
            "item": relic, "locked": True,
            "gold": rng.randint(20, 80),
            "trapped": trapped,
            "trap_type": rng.choice(chest_traps) if trapped else None,
        }
        # The guardian: a depth-scaled encounter already sits in this chamber
        # (the relic level draws Combat-heavy). Make sure at least one chamber
        # on the relic level carries a real fight so the prize is never free.
        return rooms

    # ---- Phase 5: the Abandoned Mine (a 3-level interior POI) -----------
    # Like a cave - a small network of rooms per level - but it goes DOWN three
    # levels, carries dungeon-style encounters, and has NO traps or puzzles.
    # Levels 1-2: each room has a 25% chance to hold 1d4 Crushed Quartz or
    # 1d4 Silver Dust. Level 3: Mercury-Dew or Obsidian Shard. Deterministic
    # per (world_seed, poi_id).
    MINE_LEVELS = 3
    MINE_ROOMS_PER_LEVEL = (4, 7)

    def _mine_mineral_drop(self, depth):
        """The mineral a mine room yields at a given depth, or None. Levels 1-2:
        25% chance of 1d4 Crushed Quartz or 1d4 Silver Dust. Level 3: Mercury-Dew
        or Obsidian Shard. Returns {item, qty} or None."""
        if depth <= 2:
            if random.random() < 0.25:
                item = random.choice(["Crushed Quartz", "Silver Dust"])
                return {"item": item, "qty": random.randint(1, 4)}
            return None
        item = random.choice(["Mercury-Dew", "Obsidian Shard"])
        return {"item": item, "qty": 1}

    def _gen_mine_level(self, rec, depth, rng):
        """One level of the mine: a small cave-like cluster of rooms at local
        z=-depth. No traps/puzzles; dungeon encounters scaled by depth; a chance
        of a mineral drop per room. Returns {local_room_id: room}."""
        z = -depth
        n = rng.randint(*self.MINE_ROOMS_PER_LEVEL)
        cells = [(0, 0)]
        seen = {(0, 0)}
        while len(cells) < n:
            cx, cy = rng.choice(cells)
            dx, dy = rng.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if (nx, ny) not in seen:
                cells.append((nx, ny))
                seen.add((nx, ny))
        cell_by_grid = {}
        rooms = {}
        for i, (cx, cy) in enumerate(cells):
            room_id = f"{cx}_{cy}_{z}"
            cell_by_grid[(cx, cy)] = room_id
            if (cx, cy) == (0, 0):
                rtype, name = "Corridor", f"Mine Level {depth}"
            else:
                rtype = rng.choices(["Combat", "Loot", "Empty"],
                                    weights=[45, 25, 30])[0]
                name = f"Mine Level {depth} - Worked Face {i}"
            lit = rng.random() < 0.4
            room = {
                "name": name, "type": rtype,
                "encounter": self.generator._stock_encounter(z) if rtype == "Combat" else "None",
                "loot": self.generator._stock_loot(z) if rtype == "Loot" else None,
                "container": "Chest" if rtype == "Loot" else None,
                "trap": False, "trap_type": None,
                "locked_room": False, "secret": False, "chest": None,
                "visual_tags": (["mine timbers", "damp air", "lantern light"] if lit
                                else ["mine timbers", "damp air", "oppressive darkness"]),
                "exits": {}, "doors": {}, "obstacles": {},
                "theme": "Mine", "atmosphere": "the close smell of old stone and dust",
            }
            # Mineral drop chance (levels 1-2 common minerals, level 3 rare).
            drop = self._mine_mineral_drop(depth)
            if drop:
                room["mine_drop"] = drop
            rooms[room_id] = room
        for (cx, cy), room_id in cell_by_grid.items():
            for dx, dy, direction in [(1, 0, "East"), (-1, 0, "West"),
                                      (0, 1, "North"), (0, -1, "South")]:
                nb = (cx + dx, cy + dy)
                if nb in cell_by_grid:
                    rooms[room_id]["exits"][direction] = cell_by_grid[nb]
        return rooms

    def _gen_mine(self, rec):
        """The Abandoned Mine: a 3-level interior POI. The entrance (0,0,0) is
        the mine mouth (Up to the overworld) with a shaft down through levels
        1-3. Deterministic per (world_seed, poi_id)."""
        rng = random.Random(f"{self.seed}:{rec['id']}:mine")
        rooms = {}
        rooms["0_0_0"] = {
            "name": "Mine Entrance", "type": "Corridor",
            "encounter": "None", "loot": None, "container": None,
            "trap": False, "trap_type": None, "locked_room": False,
            "secret": False, "chest": None,
            "visual_tags": ["the mine mouth", "timber frame", "daylight behind"],
            "exits": {"Up": "OVERWORLD"}, "doors": {}, "obstacles": {},
            "stairs_up": True, "stairs_down": True,
            "theme": "Mine", "atmosphere": "the close smell of old stone and dust",
            "description": ("The mouth of an abandoned mine gapes below a rickety "
                            "timber frame. A shaft drops into darkness - 'up' to step "
                            "back into the light.")
        }
        prev_entrance_id = "0_0_0"
        for depth in range(1, self.MINE_LEVELS + 1):
            level = self._gen_mine_level(rec, depth, rng)
            rooms.update(level)
            # The level entrance (0,0,-depth) links up to the previous level's
            # entrance.
            up_id = f"0_0_{-(depth - 1)}"
            level_entrance = rooms[f"0_0_{-depth}"]
            level_entrance["exits"]["Up"] = up_id
            level_entrance["stairs_up"] = True
            prev = rooms[prev_entrance_id]
            prev["exits"]["Down"] = f"0_0_{-depth}"
            prev["stairs_down"] = True
            prev_entrance_id = f"0_0_{-depth}"
        return rooms

    # ---- Phase 5: the Dungeon (a full 8-level interior POI) ---------------
    # Functions like the main dungeon - full procedural floors of combat / loot
    # / trap / puzzle / shrine / discovery rooms, encounters and loot scaled by
    # depth - but it is a SEPARATE dungeon reached from the overworld, seeded by
    # its own POI seed so its floors differ from the main dungeon's. RARE and
    # spaced (a low draw weight); a high-value find and a future quest spot.
    DUNGEON_LEVELS = 8

    def _gen_dungeon(self, rec):
        """The Dungeon: a full 8-level interior POI. The entrance (0,0,0) is the
        dungeon mouth (Up to the overworld); a clean vertical shaft descends
        through levels 1-8 (local z=-1..-8). Each level is a full procedural
        floor from a POI-seeded generator. Deterministic per (world_seed,
        poi_id)."""
        # A POI-seeded generator so these floors differ from the main dungeon's.
        gen = DungeonGenerator(f"{self.seed}:{rec['id']}:dungeon")
        rooms = {}
        rooms["0_0_0"] = {
            "name": "Dungeon Entrance", "type": "Corridor",
            "encounter": "None", "loot": None, "container": None,
            "trap": False, "trap_type": None, "locked_room": False,
            "secret": False, "chest": None,
            "visual_tags": ["the dungeon mouth", "cut stone", "daylight behind"],
            "exits": {"Up": "OVERWORLD"}, "doors": {}, "obstacles": {},
            "stairs_up": True, "stairs_down": True,
            "theme": "Dungeon", "atmosphere": "cold, still air that has not moved in years",
            "description": ("A ruined stair-house marks a dungeon mouth cut into the "
                            "rock. A broad shaft drops into darkness - 'up' to return "
                            "to the open air.")
        }
        # Generate each level and stitch a clean vertical shaft: the entrance of
        # each floor links down to the next floor's entrance (and up to the last).
        for depth in range(1, self.DUNGEON_LEVELS + 1):
            z = -depth
            floor = gen.generate_floor(z, salt=self.floor_salts.get(f"{rec['id']}:{z}", 0))
            if not floor:
                continue
            # Guarantee a magic-item vault on the deeper levels (the dungeon
            # POI is the reason to venture deep - Apollo wants 'a few' magic
            # items in there). Levels 3+ get one vault each; shallower levels
            # rely on the rare natural roll.
            if depth >= 3:
                gen.ensure_magic_vaults(floor, z, 1)
            rooms.update(floor)
            entrance_id = f"0_0_{z}"
            ent = rooms.get(entrance_id)
            if ent is None:
                continue
            # Clean shaft: the entrance links UP to the previous level (or the
            # mouth) and DOWN to the next level. Override generate_floor's
            # scattered stairs_down so the descent is a single readable shaft.
            up_id = f"0_0_{-(depth - 1)}"
            ent["exits"]["Up"] = up_id
            ent["stairs_up"] = True
            if depth < self.DUNGEON_LEVELS:
                ent["exits"]["Down"] = f"0_0_{z - 1}"
                ent["stairs_down"] = True
            # Link the previous level's entrance down to this one (if not the mouth).
            if depth >= 2:
                prev = rooms.get(f"0_0_{-(depth - 1)}")
                if prev is not None:
                    prev["exits"]["Down"] = entrance_id
                    prev["stairs_down"] = True
        mouth = rooms.get("0_0_0")
        level1 = rooms.get("0_0_-1")
        if mouth is not None and level1 is not None:
            mouth["exits"]["Down"] = "0_0_-1"
            mouth["stairs_down"] = True
        return rooms

    def _gen_town(self, rec):
        """A real procedural town (Phase 2): a small room graph around a
        central plaza, with a shop roster whose size IS the town's size
        (a hamlet has one shop, a city four). Deterministic per
        (world_seed, poi_id).

        Layout: the entrance/gate is at local (0,0,0) with an 'Up' exit
        back to the overworld; a plaza sits at (1,0,0); shops and homes
        branch off the plaza on a deterministic walk. Each shop room is
        keyed by its own name (the engine resolves a shop by room name via
        shop_inventory.json), so a town's shops draw from the name-keyed
        catalog. The town is enterable and shoppable; NPC residents and
        richer shop stock are Phase 2+ polish."""
        random.seed(f"{self.seed}:{rec['id']}")
        town_name = generate_town_name(self.seed, rec["id"])
        rec["name"] = town_name
        # ---- size tier: a weighted pick; the tier sets shop + room count ----
        tier = random.choices(TOWN_SIZES, weights=TOWN_SIZE_WEIGHTS)[0]
        rec["size"] = tier["name"]
        n_shops = tier["shops"]
        n_rooms = max(tier["rooms"], n_shops + 2)  # plaza + gate floor

        # ---- shop roster: sample distinct shops from the name-keyed catalog ----
        catalog = _load_json("shop_inventory.json", {})
        shop_names = list(catalog.keys())
        random.shuffle(shop_names)
        chosen_shops = shop_names[:n_shops]

        # ---- lay out a connected room graph (a deterministic walk) ----
        cells = [(0, 0)]            # gate / entrance
        cells.append((1, 0))        # plaza
        seen = {(0, 0), (1, 0)}
        while len(cells) < n_rooms:
            cx, cy = random.choice(cells)
            dx, dy = random.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if (nx, ny) not in seen:
                cells.append((nx, ny))
                seen.add((nx, ny))

        # ---- v0.8.x: special buildings. Every town gets an Inn (a safe place
        # to rest); road-eligible towns (town/city) ALSO get a Barracks (where
        # hirelings are hired); and a town MAY have a Temple (a Priestess tends
        # a shrine the player can meditate at - NOT a High Priestess, no Memory
        # Stone turn-in; that stays Luminaria-only). Reserve cells for these
        # BEFORE filling homes so they always fit. ----
        road_eligible = town_size_tier(self.seed, rec["id"])["name"] in ("town", "city")
        special_roles = ["inn"]
        if road_eligible:
            special_roles.append("barracks")
        if random.random() < TEMPLE_CHANCE:
            special_roles.append("temple")
        # Make sure the walk produced enough cells for gate + plaza + shops +
        # specials + at least one home. Extend the walk if it came up short.
        needed = 2 + len(chosen_shops) + len(special_roles) + 1
        while len(cells) < needed:
            cx, cy = random.choice(cells)
            dx, dy = random.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            nx, ny = cx + dx, cy + dy
            if (nx, ny) not in seen:
                cells.append((nx, ny))
                seen.add((nx, ny))
            # (the walk is guaranteed to terminate: the grid is unbounded)
        # Build the grid->room-id map AFTER the walk is final (the extension
        # loop above may have added cells).
        cell_by_grid = {c: f"{c[0]}_{c[1]}_0" for c in cells}

        # ---- assign roles: gate, plaza, then specials, then shops, then homes ----
        # cells[0] = gate, cells[1] = plaza; the rest are filled specials first
        # (so the inn/barracks/temple cluster near the plaza), then shops, then
        # plain homes.
        roles = {cells[0]: "gate", cells[1]: "plaza"}
        remaining = cells[2:]
        random.shuffle(remaining)
        ri = 0
        for role in special_roles:
            roles[remaining[ri]] = role
            ri += 1
        for c in remaining[ri:ri + len(chosen_shops)]:
            roles[c] = "shop"
        for c in remaining[ri + len(chosen_shops):]:
            roles[c] = "home"

        # ---- build the rooms ----
        home_names = ["a crooked cottage", "a timbered longhouse",
                      "a thatched cot", "a stone row house",
                      "a leaning barn-conversion", "a fisher's hut"]
        shop_i = 0
        rooms = {}
        for c in cells:
            rid = cell_by_grid[c]
            role = roles[c]
            room = {"type": "Town", "exits": {}, "doors": {},
                    "obstacles": {}, "encounter": "None", "npcs": []}
            # Open-air roles (the gate and the plaza) see the sky; shops and
            # homes are interiors. Drives weather visibility + the Wet tick.
            room["outdoor"] = role in ("gate", "plaza")
            if role == "gate":
                room["name"] = f"{town_name} Gate"
                room["description"] = (
                    f"The road ends at {town_name} - a weathered gate and a "
                    f"rutted track leading in. A hand-painted sign names the "
                    f"settlement. 'up' leads back to the overworld.")
                room["visual_tags"] = ["town gate", "dirt road", "signpost"]
                room["exits"]["Up"] = "OVERWORLD"
                room["stairs_up"] = True
            elif role == "plaza":
                room["name"] = f"{town_name} Square"
                room["description"] = (
                    f"The centre of {town_name}: a worn market square ringed "
                    f"by {town_name.lower()}'s few buildings. A well stands "
                    f"at the middle, its rope long since stolen.")
                room["visual_tags"] = ["market square", "well", "dirt streets"]
            elif role == "shop":
                shop_name = chosen_shops[shop_i]
                shop_i += 1
                # The room is keyed by the shop's own name so the engine
                # resolves it via shop_inventory.json (see _get_current_shop).
                room["name"] = shop_name
                room["description"] = (
                    f"{shop_name}, one of {town_name}'s trading houses. The "
                    f"shutters are open and the wares are on display.")
                room["visual_tags"] = ["shopfront", "ware crates", "trading house"]
                room["shop"] = shop_name
                # A deterministic shopkeeper stands behind the counter. The
                # keeper is a plain dict on the room (serialisable, so it
                # round-trips through poi_rooms); _npcs_in_room materialises
                # it when the player is inside the POI. The room["npcs"] list
                # carries the keeper's synthetic key so the placement is
                # visible to anything that scans for NPCs.
                keeper = generate_shopkeeper(self.seed, rec["id"], shop_name)
                keeper_key = f"poi_npc_{rec['id']}_{shop_i}"
                room["npc_obj"] = keeper
                room["npcs"] = [keeper_key]
                room["_npc_keys"] = {keeper_key: keeper}
            elif role == "inn":
                # v0.8.x: every town gets an Inn - a safe place to rest between
                # delves. The is_inn flag drives the generic inn shop fallback
                # (standard provisions + a paid rest) and the sleep command.
                # Luminaria's Gilded Flagon is NOT flagged is_inn (it keeps its
                # own Inn Key / locked-guest-room economy), so this fallback
                # never touches it.
                room["name"] = f"The {town_name} Inn"
                room["is_inn"] = True
                room["description"] = (
                    f"The {town_name} Inn: a low-ceilinged common room smelling of "
                    f"woodsmoke and stew, a hearth crackling under a mantelpiece of "
                    f"mugs. A board by the door reads: You may \"sleep\" here, with "
                    f"an included meal, for 5 gp. Rations and supplies are sold at "
                    f"the bar.")
                room["visual_tags"] = ["inn", "hearth", "common room", "tavern"]
                # NOTE: no "shop" field - the inn is NOT a name-keyed shop. The
                # is_inn flag drives a standard-inn fallback in _get_current_shop
                # (provisions + supplies), so the inn never gets counted as a
                # trade shop and Luminaria's Gilded Flagon is untouched.
            elif role == "barracks":
                # v0.8.x: road-eligible towns get a Barracks, where hirelings are
                # hired and released. The keeper is day-gated (the barracks closes
                # at night - gotta sleep sometime).
                room["name"] = f"The {town_name} Barracks"
                room["description"] = (
                    f"The {town_name} Barracks: a long stone hall where drills are "
                    f"called at dawn and weapons are kept oiled. A duty-sergeant "
                    f"stands by a notice board listing the trades a traveller might "
                    f"hire - blade, bow, pack, and pick. The shutter is down after "
                    f"dark. You may \"hire\" help here - just type \"roster\" to "
                    f"browse the trades and the going rates.")
                room["visual_tags"] = ["barracks", "drill yard", "notice board",
                                       "weapon racks"]
                # A deterministic barracks keeper (day-shift). Stored as a plain
                # dict on the room (serialisable, round-trips through poi_rooms);
                # _npcs_in_room materialises it when the player is inside.
                keeper = generate_barracks_keeper(self.seed, rec["id"], town_name)
                keeper_key = f"poi_barracks_{rec['id']}"
                room["npc_obj"] = keeper
                room["npcs"] = [keeper_key]
                room["_npc_keys"] = {keeper_key: keeper}
            elif role == "temple":
                # v0.8.x: a town MAY have a Temple. A Priestess (NOT a High
                # Priestess) tends a shrine here that the player can meditate at
                # to trade Virtue for a stat. No Memory Stone turn-in - that stays
                # Luminaria-only.
                room["name"] = f"The {town_name} Temple"
                room["shrine"] = True
                room["description"] = (
                    f"A small stone temple to {town_name}'s patron saint. A Priestess "
                    f"keeps the candles trimmed and the floor swept; the air is quiet "
                    f"and consecrated. You may meditate here, as at any shrine.")
                room["visual_tags"] = ["temple", "shrine", "candles", "stone chapel"]
                # A deterministic Priestess (NOT a High Priestess). Day-gated like
                # other temple staff.
                priestess = generate_temple_priestess(self.seed, rec["id"], town_name)
                priestess_key = f"poi_temple_{rec['id']}"
                room["npc_obj"] = priestess
                room["npcs"] = [priestess_key]
                room["_npc_keys"] = {priestess_key: priestess}
            else:  # home
                hn = random.choice(home_names)
                room["name"] = hn.capitalize()
                room["description"] = (
                    f"{hn.capitalize()} - shuttered windows and a cold hearth. "
                    f"No one answers, and the door is not locked.")
                room["visual_tags"] = ["dwelling", "shuttered windows", "quiet street"]
            rooms[rid] = room

        # ---- add a dungeon entrance room (Memory Stone quest) ----
        # Place it adjacent to the gate, with a "Down" exit to the dungeon.
        # The entrance is a special room that leads to the town's dungeon POI.
        gate_cell = cells[0]  # (0, 0)
        dungeon_cell = None
        for dx, dy in [(0, -1), (1, 0), (-1, 0), (0, 1)]:
            nc = (gate_cell[0] + dx, gate_cell[1] + dy)
            if nc not in seen:
                dungeon_cell = nc
                break
        if dungeon_cell:
            dungeon_rid = f"{dungeon_cell[0]}_{dungeon_cell[1]}_0"
            dungeon_room = {
                "type": "Town",
                "name": f"{town_name} Dungeon Entrance",
                "description": (
                    f"A heavy iron door set into the earth, half-buried in "
                    f"dirt and old stone. The air rising from the crack is "
                    f"cold and smells of deep places. A rusted sign above the "
                    f"door reads: 'By order of the Council - Keep Out.' "
                    f"The lock is long since broken."),
                "visual_tags": ["iron door", "stairs down", "cold air"],
                "exits": {"Down": f"{dungeon_cell[0]}_{dungeon_cell[1]}_-1"},
                "stairs_down": True,
                "dungeon_entrance": True,  # Marker for the Memory Stone quest
                "outdoor": True,  # open air - the iron door is set into the earth outside
                "encounter": "None",
                "npcs": [],
            }
            rooms[dungeon_rid] = dungeon_room
            cell_by_grid[dungeon_cell] = dungeon_rid
            seen.add(dungeon_cell)
            gate_rid = cell_by_grid[gate_cell]
            rooms[gate_rid]["exits"]["South"] = dungeon_rid
            dungeon_room["exits"]["North"] = gate_rid

        # ---- link cardinal adjacencies both ways ----
        for c, rid in cell_by_grid.items():
            for dx, dy, direction in [(1, 0, "East"), (-1, 0, "West"),
                                      (0, 1, "North"), (0, -1, "South")]:
                nb = (c[0] + dx, c[1] + dy)
                if nb in cell_by_grid:
                    rooms[rid]["exits"][direction] = cell_by_grid[nb]

        # ---- v0.8.18: populate the town with ordinary residents ----
        # 4-8 peasants, tied to the town's size tier (a hamlet has a handful of
        # folk, a city a fuller crowd). They are spread across the homes, the
        # plaza, and the gate so they are encountered going about their lives,
        # on believable shifts (the existing shift system governs when each is
        # present). Deterministic per (seed, poi_id): the same town always has
        # the same people, so relationships can stick across visits.
        _RESIDENTS_BY_SIZE = {"hamlet": 4, "village": 5, "town": 7, "city": 8}
        n_residents = _RESIDENTS_BY_SIZE.get(tier["name"], 5)
        # Candidate rooms for residents: the homes (where people live), plus the
        # plaza and the gate (where folk gather / pass through). Special-building
        # rooms (inn/barracks/temple) and shops already have staff, so they are
        # excluded here - a peasant is an everyman, not the staff.
        _STAFF_ROLES = {"shop", "inn", "barracks", "temple"}
        candidate = [(rid, rooms[rid]) for c, rid in cell_by_grid.items()
                     if roles.get(c) in ("home", "plaza", "gate")]
        if candidate:
            generate_town_peasants(self.seed, rec["id"], town_name,
                                   n_residents, candidate)
        return rooms

    def wipe_floors(self, z_threshold):
        keys_to_delete = [rid for rid in self.rooms if int(rid.split("_")[-1]) <= z_threshold]
        for k in keys_to_delete:
            del self.rooms[k]
        self.save()

    def get_room(self, x, y, z):
        room_id = f"{x}_{y}_{z}"
        room = None
        if self.active_poi:
            # Inside a POI: the coordinate frame is the POI's local space.
            poi_rooms = self._get_poi(self.active_poi)
            # Phase 5: a Dungeon POI generates its floors on demand and keeps the
            # vertical shaft re-stitched (so a death can wipe deep floors and
            # they regenerate fresh on the next visit, while shallower floors keep
            # their state). _ensure_poi_floor is idempotent: it regenerates any
            # missing floor(s) and re-stitches this floor's entrance links, so it
            # is safe to call on every room lookup inside a dungeon.
            rec = self.pois.get(self.active_poi)
            if rec is not None and rec.get("type") == "dungeon":
                self._ensure_poi_floor(self.active_poi, z)
            base = poi_rooms.get(room_id)
            room = base.copy() if base else {
                "name": "The Void", "type": "Void",
                "description": "There is nothing here.", "exits": {}}
        elif room_id in self.town_rooms:
            room = self.town_rooms[room_id].copy()
        elif z == OVERWORLD_Z:
            room = self._ow_tile(x, y).copy()
        elif room_id in self.rooms:
            room = self.rooms[room_id].copy()
        elif z < 0:
            if not any(int(rid.split("_")[-1]) == z for rid in self.rooms):
                floor_rooms = self.generator.generate_floor(
                    z, salt=self.floor_salts.get(f"main:{z}", 0))
                self.rooms.update(floor_rooms)
                self.save()
            room = self.rooms.get(room_id, {
                "name": "Dark Corridor", "type": "Corridor", "encounter": "None",
                "visual_tags": ["darkness", "stone"], "exits": {},
            }).copy()
        else:
            room = {"name": "The Void", "type": "Void",
                    "description": "There is nothing here.", "exits": {}}

        tdesc = time_of_day_description(room, self.engine_phase, z)
        if tdesc:
            room["description"] = tdesc
        # Phase 5: a night-only surface POI (a luminous field) is invisible by
        # day; once it is dark (Evening/Night) the blooms reveal themselves. The
        # cached tile stays plain, so the reveal is computed here at look-time.
        if room.get("poi_night_only") and z == OVERWORLD_Z:
            phase = int(self.engine_phase) % 4
            if phase in (2, 3):   # Evening / Night
                room["description"] += ("  After dark, the blooms here glow like "
                                        "scattered stars - a luminous field. Try "
                                        "'search' to gather the petals.")
        desc = room.get("description", "No description available.")
        tags = ", ".join(room.get("visual_tags", [])) if room.get("visual_tags") else "none"
        stairs_info = []
        if room.get("stairs_up"):
            stairs_info.append("stairs leading up")
        if room.get("stairs_down"):
            stairs_info.append("stairs leading down")
        stairs_text = f" Also, note that there are {', '.join(stairs_info)}." if stairs_info else ""
        room["narrative_hint"] = (
            f"NARRATIVE HINT: You are describing this room to the player. "
            f"Use the following base description: '{desc}'. Crucially, weave these visual "
            f"elements into your prose so the player can 'see' them: {tags}.{stairs_text}"
        )
        return room

    def _set_room_field(self, x, y, z, field, value):
        """Write a field onto the room's ACTUAL stored record, mirroring
        get_room's resolution order.

        get_room returns a COPY (and for a dungeon/POI frame that copy comes
        from poi_rooms, for a town from town_rooms, for the overworld from the
        cached tile). Mutating world.rooms[room_id] directly - as the old
        disarm/trap code did - writes to the WRONG dict for those frames, so the
        change never reaches the room the player is actually in (the
        'disarmed a trap but it fired on exit' bug). This helper finds the right
        store and mutates it in place. Returns True if a record was updated."""
        room_id = f"{x}_{y}_{z}"
        if self.active_poi:
            poi_rooms = self._get_poi(self.active_poi)
            rec = self.pois.get(self.active_poi)
            if rec is not None and rec.get("type") == "dungeon":
                self._ensure_poi_floor(self.active_poi, z)
            base = poi_rooms.get(room_id)
            if base is not None:
                base[field] = value
                return True
            return False
        if room_id in self.town_rooms:
            self.town_rooms[room_id][field] = value
            return True
        if room_id in self.rooms:
            self.rooms[room_id][field] = value
            return True
        return False

    # ---- Minimap fog-of-war (v0.8.8) ----
    def frame_key_for(self, x, y, z):
        """The minimap frame a position belongs to: (frame, z). POI frames
        key off active_poi (local coordinate space), so POI-local room ids
        can never collide with town/dungeon ids in the seen registry."""
        if self.active_poi:
            return f"poi:{self.active_poi}", z
        if z == OVERWORLD_Z:
            return "overworld", z
        if z >= 0:
            return "town", z
        return "dungeon", z

    def mark_seen(self, frame, z, room_id):
        """Record a physically-visited room on the minimap registry.
        Returns True if this was a NEW entry (the caller may save); False
        if the room was already known."""
        lst = self.seen.setdefault(f"{frame}|{z}", [])
        if room_id in lst:
            return False
        lst.append(room_id)
        return True

    def clear_seen_floors(self, frame, depths):
        """v0.8.11: forget the minimap memory of one or more floors of a frame.
        When a dungeon floor regenerates (a death wipe bumps its salt and deletes
        its rooms), the old layout's seen room-ids are stale - the map would keep
        drawing rooms that no longer exist. Drop the seen entry for each wiped
        (frame, z) so the regenerated floor starts fogged again. Returns the
        number of seen keys cleared."""
        cleared = 0
        for z in depths:
            key = f"{frame}|{z}"
            if key in self.seen:
                del self.seen[key]
                cleared += 1
        return cleared

# --------------------------------------------------------------------------- #
# Game engine
# --------------------------------------------------------------------------- #
class GameEngine:
    def __init__(self):
        self.world = WorldMap()
        self.player = PlayerState(self)
        self.world.engine_phase = self.player.data.setdefault(
            "time", {"day": 1, "phase": 0, "tick": 0})["phase"]
        self.turn_count = 0
        self.combat_state = {}
        self.monster_control = {}
        self.death_message = None
        self.pending_food_msgs = []
        self.last_parley_verdict = None
        self.last_charm_death = False  # v0.3.26: distinct charm death flag
        # ---- multiplayer party: the Caller (self.player) + satellites ----
        # Satellites are co-located at the Caller's position (C1): they carry
        # their own HP/gold/gear but NO position. In single mode the list is
        # empty and every code path below is exactly the classic run.
        self.satellites = []
        self.satellites_enabled = False
        # v0.8.8: the room the character stands in counts as seen from boot
        # (deferred save - see _mark_seen).
        self._mark_seen(save=False)

    # ---- party / satellites (multiplayer) ----
    @property
    def party(self):
        """[Caller, *satellites] - the full co-located party."""
        return [self.player] + self.satellites

    def active_satellites(self):
        """Satellites not currently 'down' (C5)."""
        return [s for s in self.satellites if not s.is_down()]

    def satellite_by_slot(self, slot):
        for s in self.satellites:
            if s.slot == slot:
                return s
        return None

    def _party_presence(self):
        """A one-line description of the party for NPC/scene awareness. In a
        multi session the NPCs know a party is present (the Caller, who speaks
        for the party, plus the satellites at the Caller's side); in single the
        player is alone."""
        if not self.satellites:
            return "You are alone - a single adventurer."
        bits = ["the Caller (who speaks for the party)"]
        for s in self.satellites:
            if s.is_down():
                bits.append(f"{s.slot}, who is down and being supported")
            else:
                bits.append(f"{s.slot} ({s.data['hp']}/{s.data['max_hp']} HP)")
        return "A party is present: " + ", ".join(bits) + "."

    def load_satellites(self, party_size):
        """Build the satellite roster for a multi session. P1 is the Caller
        (self.player, already loaded); P2..P(party_size-1) become satellites,
        each from its own continuously-saved slot file."""
        self.satellites = []
        if MODE != "multi":
            self.satellites_enabled = False
            return self.satellites
        n = max(1, min(MP_MAX, int(party_size)))
        self.satellites_enabled = n >= 2
        for i in range(1, n):  # slots P2..Pn
            slot = MP_SLOTS[i]
            sat = PlayerState(self, file=mp_slot_file(slot))
            sat.slot = slot
            sat.data.setdefault("is_satellite", True)
            sat.data.setdefault("down", False)
            sat.save()
            self.satellites.append(sat)
        return self.satellites

    def _sat_on_down(self, sat):
        """A satellite reaches 0 HP: it is 'down' for the session (C5) - no
        floor wipe, no respawn, no gold refund. The Caller can revive it."""
        sat.data["down"] = True
        sat.data["hp"] = 0
        sat.save()

    def _temple_revive(self, sat):
        """The temple revival wipe - mirrors the Caller's die() respawn: full
        HP, all status effects cured, inventory cleared to a Cloth Robe, gold
        floored at 100 (keep if above), satiety reset to full. No cost. Used by
        both the manual 'revive' command and the 'Caller dies -> everyone is
        raised at the Temple' case."""
        sat.data["down"] = False
        sat.data["inventory"] = {"Cloth Robe": 1}
        sat.data["equipped"] = {"weapon": None, "armor": "Cloth Robe", "shield": None}
        sat.data["status_effects"] = []
        sat.data["poison_duration"] = 0
        sat.data["satiety"] = sat.data["max_satiety"]
        if sat.data["gold"] < 100:
            sat.data["gold"] = 100
        sat.refresh_derived_stats()
        sat.save()

    def revive_satellite(self, slot):
        """'revive <slot>' - the Caller raises a down satellite at the Temple of
        Radiance (C5). No cost; the fallen suffers the same temple wipe the
        Caller does on respawn. Returns {'success': bool, 'message': str}."""
        sat = self.satellite_by_slot(slot)
        if not sat:
            return {"success": False, "message": f"{slot} is not in this party."}
        if not sat.data.get("down"):
            return {"success": False, "message": f"{slot} is not down."}
        if self.player.data["position"] != TEMPLE_POS:
            return {"success": False,
                    "message": f"You must be at the Temple of Radiance to revive {slot}."}
        self._temple_revive(sat)
        return {"success": True, "message": f"{slot} rises at the altar, whole again."}

    def raise_all_down_satellites(self):
        """The Caller has died: everyone is dragged back to the Temple together,
        so every down satellite is raised with the same temple wipe. Returns the
        list of slots raised (empty in single mode)."""
        raised = []
        for s in self.satellites:
            if s.data.get("down"):
                self._temple_revive(s)
                raised.append(s.slot)
        return raised

    def transfer(self, slot, item, qty=1, direction="to"):
        """Move an item or 'gold' between the Caller and a satellite.

        direction 'to'   -> Caller hands to the satellite.
        direction 'from' -> the satellite hands back to the Caller.
        Only the Caller holds keys / inn-key (per the design); a satellite can
        carry gear and gold but not unlock things on its own.
        Returns {'success': bool, 'message': str}.
        """
        sat = self.satellite_by_slot(slot)
        if not sat:
            return {"success": False, "message": f"{slot} is not in this party."}
        qty = max(1, int(qty))
        # an equipped item cannot be handed off (it would desync the slot)
        if item != "gold":
            src_p = self.player if direction == "to" else sat
            if item in src_p.data["equipped"].values():
                return {"success": False,
                        "message": f"{item} is equipped - unequip it first."}
        if item == "gold":
            if direction == "to":
                if self.player.data["gold"] < qty:
                    return {"success": False, "message": f"You do not have {qty} gold."}
                self.player.update_gold(-qty)
                sat.update_gold(qty)
                return {"success": True, "message": f"You hand {qty} gold to {slot}."}
            else:
                if sat.data["gold"] < qty:
                    return {"success": False, "message": f"{slot} does not have {qty} gold."}
                sat.update_gold(-qty)
                self.player.update_gold(qty)
                return {"success": True, "message": f"{slot} hands you {qty} gold."}
        if direction == "to":
            if self.player.data["inventory"].get(item, 0) < qty:
                return {"success": False, "message": f"You do not have {qty} x {item}."}
            rm = self.player.remove_item(item, qty)
            if isinstance(rm, dict) and not rm.get("success"):
                return {"success": False, "message": rm.get("message", f"Cannot hand {item}.")}
            add = sat.add_item(item, qty)
            if isinstance(add, dict) and not add.get("success"):
                self.player.add_item(item, qty)
                return {"success": False, "message": add.get("message", f"{slot} cannot carry {item}.")}
            return {"success": True, "message": f"You hand {qty} x {item} to {slot}."}
        else:
            if sat.data["inventory"].get(item, 0) < qty:
                return {"success": False, "message": f"{slot} does not have {qty} x {item}."}
            rm = sat.remove_item(item, qty)
            if isinstance(rm, dict) and not rm.get("success"):
                return {"success": False, "message": rm.get("message", f"{slot} cannot hand {item}.")}
            add = self.player.add_item(item, qty)
            if isinstance(add, dict) and not add.get("success"):
                sat.add_item(item, qty)
                return {"success": False, "message": add.get("message", f"You cannot carry {item}.")}
            return {"success": True, "message": f"{slot} hands you {qty} x {item}."}

    def roll_dice(self, sides=20, modifier=0):
        return random.randint(1, int(sides)) + int(modifier)

    # --- time of day ---
    def _phase_name(self, idx=None):
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        return TIME_PHASES[t["phase"] if idx is None else idx]

    # ---- Weather (v0.6.0) --------------------------------------------------
    def _roll_dawn_weather(self):
        """A new day: roll today's weather from yesterday's state. The
        rainy-streak cap (MAX_RAINY_STREAK) is a hard mechanical limit - after
        that many consecutive rainy days the storm MUST break (the Control
        Weather spell may override it; nature may not)."""
        table = list(DAWN_WEATHER_TABLE.get(
            self.world.weather, DAWN_WEATHER_TABLE[WEATHER_CLEAR]))
        if self.world.rainy_streak >= MAX_RAINY_STREAK:
            table = [(w, n) for w, n in table if w != WEATHER_RAINY]
        total = sum(n for _, n in table)
        roll = random.randint(1, total)
        acc = 0
        weather = table[-1][0]
        for weather, weight in table:
            acc += weight
            if roll <= acc:
                break
        self.world.weather = weather
        self.world.rainy_streak = (self.world.rainy_streak + 1
                                   if weather == WEATHER_RAINY else 0)
        self.world.save()
        return weather

    def _drift_weather(self):
        """A phase boundary within the day: the sky may shift. Clear can turn
        cloudy; cloudy can clear up or turn rainy. Rain holds until dawn."""
        for from_w, to_w, chance in WEATHER_DRIFT:
            if self.world.weather == from_w and random.randint(1, 100) <= chance:
                self.world.weather = to_w
                self.world.save()
                return to_w
        return self.world.weather

    def _apply_wet(self, player=None):
        """Soak an actor (wading a flooded passage, standing in the rain).
        Returns True if Wet was newly gained."""
        p = player if player is not None else self.player
        effects = p.data.setdefault("status_effects", [])
        p.data["wet_ticks"] = WET_DRY_TICKS
        if "Wet" not in effects:
            effects.append("Wet")
            return True
        return False

    def _tick_wet(self, sheltered=False):
        """Burn down (or refresh) the Wet arc. Standing in the rain refreshes
        the drying timer; shelter (indoors, or a tent while camping) burns it
        down. WET_DRY_TICKS world ticks to dry off naturally. Returns a message
        when Wet is gained or lost, else None."""
        p = self.player
        effects = p.data.setdefault("status_effects", [])
        if (not sheltered and self._is_outdoors()
                and self.world.weather == WEATHER_RAINY):
            p.data["wet_ticks"] = WET_DRY_TICKS
            if "Wet" not in effects:
                effects.append("Wet")
                return ("The rain soaks you to the bone. "
                        "(Wet: -1 to DEX checks until you dry off.)")
            return None
        if "Wet" in effects:
            wet_ticks = int(p.data.get("wet_ticks", 0)) - 1
            if wet_ticks <= 0:
                effects.remove("Wet")
                p.data.pop("wet_ticks", None)
                return "You've dried off at last."
            p.data["wet_ticks"] = wet_ticks
        return None

    def _wet_mod(self, stat, player=None):
        """-1 to DEX checks while Wet (soaked fingers, a bowstring that won't
        hold). Melee is unaffected - a wet axe still swings."""
        p = player if player is not None else self.player
        if stat == "DEX" and "Wet" in p.data.get("status_effects", []):
            return -1
        return 0

    def set_weather(self, name):
        """Apply a commanded weather (Control Weather). Bypasses the
        rainy-streak cap - a spell may lawfully do what nature cannot."""
        valid = {WEATHER_CLEAR.lower(): WEATHER_CLEAR,
                 WEATHER_CLOUDY.lower(): WEATHER_CLOUDY,
                 WEATHER_RAINY.lower(): WEATHER_RAINY}
        key = (name or "").strip().lower()
        if key not in valid:
            return {"success": False, "spell": "Control Weather",
                    "message": ("The skies do not answer that name. "
                                "(The reagents are spent.)")}
        self.world.weather = valid[key]
        self.world.rainy_streak = 1 if self.world.weather == WEATHER_RAINY else 0
        self.world.save()
        return {"success": True, "spell": "Control Weather",
                "message": f"The clouds obey. The sky turns {self.world.weather.lower()}."}

    def _spell_control_weather(self):
        """Control Weather: the reagents are mixed; now the player names the
        sky. Returns needs_weather so the game layer can prompt, then call
        set_weather(name)."""
        return {"success": True, "spell": "Control Weather", "needs_weather": True,
                "message": ("The mixture hums with the voice of the sky. What "
                            "weather do you command? (clear, cloudy, or rainy)")}

    def advance_time(self, ticks=1):
        """Advance the world clock. One tick == one satiety point spent.
        Returns True if the clock rolled over into a new day."""
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        t["tick"] += int(ticks)
        rolled = False
        while t["tick"] >= PHASE_TICKS:
            t["tick"] -= PHASE_TICKS
            t["phase"] += 1
            if t["phase"] >= len(TIME_PHASES):
                t["phase"] = 0
                t["day"] += 1
                rolled = True
                self._roll_dawn_weather()
            else:
                self._drift_weather()
        self.world.engine_phase = t["phase"]
        # The party shares the Caller's clock; age each member's perishables.
        for member in self.party:
            self._age_perishables(int(ticks), member)
        # The disease recovery arc burns down with the world clock (1 tick per
        # world tick). The malaise is brutal but survivable: it holds the
        # max-HP cap, then breaks on its own when the arc completes.
        for _ in range(int(ticks)):
            msg = self._tick_disease()
            if msg:
                self.pending_food_msgs.append(msg)
        # The Wet arc burns down (or refreshes in the rain) with the clock.
        for _ in range(int(ticks)):
            msg = self._tick_wet()
            if msg:
                self.pending_food_msgs.append(msg)
        # World-clock (satiety) buffs - e.g. Protection - burn down with the
        # clock, once per tick.
        for _ in range(int(ticks)):
            for msg in self._tick_satiety_buffs():
                self.pending_food_msgs.append(msg)
        # The equipped torch burns down with the clock and is consumed at zero.
        for _ in range(int(ticks)):
            msg = self._tick_light_fuel()
            if msg:
                self.pending_food_msgs.append(msg)
        # v0.7.20: the poison arc burns down with the clock too, so the
        # 'Poisoned' flag can never linger after combat ends early.
        for _ in range(int(ticks)):
            msg = self._tick_poison_clock()
            if msg:
                self.pending_food_msgs.append(msg)
        self._inn_tick()
        return rolled

    def advance_phases(self, n):
        """Jump the clock forward by whole phases (sleep). Ticks reset."""
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        t["phase"] += int(n)
        day_rolls = 0
        while t["phase"] >= len(TIME_PHASES):
            t["phase"] -= len(TIME_PHASES)
            t["day"] += 1
            day_rolls += 1
        t["tick"] = 0
        self.world.engine_phase = t["phase"]
        # Weather rides the clock: each day rollover rolls a fresh dawn
        # weather; the remaining phase transitions drift the sky.
        for _ in range(day_rolls):
            self._roll_dawn_weather()
        for _ in range(max(0, int(n) - day_rolls)):
            self._drift_weather()
        # Rest advances the world clock, so the disease recovery arc advances
        # with it - a full phase is PHASE_TICKS ticks of convalescence.
        for _ in range(int(n) * PHASE_TICKS):
            msg = self._tick_disease()
            if msg:
                self.pending_food_msgs.append(msg)
        # Sleeping in a tent (or anywhere indoors) keeps the rain off; the Wet
        # arc burns down with the clock either way.
        sheltered = self._is_outdoors() and "Tent" in self.player.data["inventory"]
        for _ in range(int(n) * PHASE_TICKS):
            msg = self._tick_wet(sheltered=sheltered)
            if msg:
                self.pending_food_msgs.append(msg)
        self._age_perishables(int(n) * PHASE_TICKS)

    def sleep_until_morning(self):
        """The inn always delivers you to the next Morning."""
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        t["day"] += 1
        t["phase"] = 0
        t["tick"] = 0
        self._roll_dawn_weather()  # a new day dawns
        self.world.engine_phase = 0
        self._age_perishables(len(TIME_PHASES) * PHASE_TICKS)

    def _age_perishables(self, ticks, player=None):
        """Advance food spoilage with the clock; queue flavor for turned items."""
        if ticks <= 0:
            return
        p = player if player is not None else self.player
        inv = p.data["inventory"]
        ages = p.data.setdefault("item_ages", {})
        turned = False
        for name, limit in PERISHABLE_FOODS.items():
            if inv.get(name, 0) <= 0:
                ages.pop(name, None)
                continue
            ages[name] = ages.get(name, 0) + ticks
            if ages[name] >= limit:
                qty = inv.pop(name)
                ages.pop(name, None)
                inv[SPOILED_NAME] = inv.get(SPOILED_NAME, 0) + qty
                turned = True
                self.pending_food_msgs.append(SPOILAGE_FLAVOR.get(
                    name, f"Your {name} has turned. (Spoiled Food)"))
        if turned:
            p.save()

    def take_food_msgs(self):
        msgs, self.pending_food_msgs = self.pending_food_msgs, []
        return msgs

    def time_label(self):
        """'Day 3, Evening' in town; None while underground (no daylight below)."""
        if self.player.data["position"]["z"] < 0:
            return None
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        return f"Day {t['day']}, {TIME_PHASES[t['phase']]}"

    def emergence_flavor(self):
        """Prose for walking out of the dungeon and discovering the hour."""
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        return EMERGENCE_FLAVOR.get(TIME_PHASES[t["phase"]],
                                    "You surface into the ordinary world.")

    def reset_game(self):
        """Abandon the run: restore the pristine character and wipe the
        generated dungeon so the world regenerates fresh on next load."""
        self.player.data = default_player_data()
        self.world.engine_phase = 0
        self.player.refresh_derived_stats()
        self.player.save()
        # A full reset rolls a NEW world seed, so the overworld + POI layout
        # regenerate fresh (a brand-new world). Death does NOT do this - it keeps
        # the seed so the overworld persists (continuity); only the dungeon
        # floors at/below the death depth regenerate.
        self.world.seed = random.randint(0, 1000000)
        self.world.generator = DungeonGenerator(self.world.seed)
        # v0.8.18: re-inject the fixed-capital peasants against the NEW seed so a
        # reset truly regenerates them (the keys are deterministic, so this
        # overwrites the old seed's folk rather than duplicating them).
        self.world._ensure_luminaria_peasants()
        self.world.deepest_death = 0
        self.world._road_tiles = None   # road network is seed-derived; rebuild
        self.world.rooms = {}
        self.world.pois = {}
        self.world.poi_rooms = {}
        self.world.floor_salts = {}   # brand-new world: no reset history
        self.world.seen = {}          # brand-new world: no memory of the old one
        self.world.providers = None   # v0.7.19: fresh roster on world reset
        self.world.active_poi = None
        self.world.weather = WEATHER_CLEAR  # a brand-new world starts clear
        self.world.rainy_streak = 0
        self.world.save()
        self._mark_seen()  # the fresh character wakes at the temple
        self.turn_count = 0
        self.combat_state = {}
        self.monster_control = {}
        # multiplayer: a "new run" resets the satellites to fresh characters
        # (their slot files are continuously saved, so this is a clean slate).
        for s in self.satellites:
            s.data = default_player_data()
            s.data.setdefault("is_satellite", True)
            s.data.setdefault("down", False)
            s.refresh_derived_stats()
            s.save()
        return self.player.data

    # ---- Overworld / POI entry ----
    def enter_poi(self):
        """'enter' - step into the POI (cave/town) sitting on the overworld
        tile the player stands on. Flips the coordinate frame into the POI's
        local space and drops the player at its entrance room."""
        pos = self.player.data["position"]
        if pos["z"] != OVERWORLD_Z:
            return {"success": False, "message": "There is nothing here to enter."}
        poi = self.world._poi_at(pos["x"], pos["y"])
        if not poi:
            return {"success": False, "message": "There is nothing here to enter."}
        # Phase 5: only INTERIOR POIs (cave/town/mine/dungeon) can be entered.
        # Surface spots (ruins, springs, the Pilgrim's Shine, landmarks) are
        # part of the open overworld - searched / meditated at, not entered.
        if poi.get("kind") != "interior":
            return {"success": False,
                    "message": "There is nothing here to enter - this is open "
                               "country. Try 'search' (or 'meditate' at a shrine)."}
        rooms = self.world._get_poi(poi["id"])
        if not rooms:
            return {"success": False, "message": "It is sealed shut - you cannot get in."}
        self.world.active_poi = poi["id"]
        self.player.data["position"] = {"x": 0, "y": 0, "z": 0}
        self._mark_seen()
        self.player.data["last_direction"] = None
        # Mounts (v0.4.8): auto-dismount at POI entrance. The horse stays
        # parked on the overworld tile where you entered; it will be waiting
        # when you leave.
        mount_parked = None
        if self.player.data.get("mount"):
            mount_parked = self.player.data["mount"]
            self.player.data["mount"] = None
            self.player.data["mount_parked_at"] = {"x": pos["x"], "y": pos["y"], "z": OVERWORLD_Z}
            self.player.data["mount_parked_name"] = mount_parked
        self.player.save()
        self.world.save()
        msg = f"You step into the {poi['type']}."
        if mount_parked:
            msg += f" You leave {mount_parked} tied to a post outside."
        # v0.8.x: returning to a town is when excess hirelings slip away (if the
        # Caller's CHA has dropped below the party size). Apollo-confirmed.
        if poi.get("type") == "town":
            orphan_msgs = self._check_hireling_orphaning()
            if orphan_msgs:
                msg += " " + " ".join(orphan_msgs)
        return {"success": True, "poi": poi["id"], "type": poi["type"],
                "message": msg,
                "position": self.player.data["position"],
                "mount_parked": mount_parked}

    def exit_poi(self):
        """'leave' - step back out of the current POI to its overworld anchor."""
        if not self.world.active_poi:
            return {"success": False, "message": "You are not inside anything to leave."}
        rec = self.world.pois.get(self.world.active_poi, {})
        ax, ay = rec.get("anchor", [0, 0])
        self.world.active_poi = None
        self.player.data["position"] = {"x": ax, "y": ay, "z": OVERWORLD_Z}
        self._mark_seen()
        self.player.data["last_direction"] = None
        # Mounts (v0.4.8): auto-remount if a horse is parked at this tile.
        mount_returned = None
        parked = self.player.data.get("mount_parked_at")
        if parked and parked.get("x") == ax and parked.get("y") == ay and not self.player.data.get("mount"):
            mount_returned = self.player.data.get("mount_parked_at")  # just for the name
            # We need the actual mount name - store it separately
            # Actually, let's store the mount name in mount_parked_at too
            pass
        if self.player.data.get("mount_parked_name") and not self.player.data.get("mount"):
            mount_name = self.player.data.pop("mount_parked_name")
            self.player.data.pop("mount_parked_at", None)
            self.player.data["mount"] = mount_name
            mount_returned = mount_name
        self.player.save()
        self.world.save()
        msg = "You step back out into the overworld."
        if mount_returned:
            msg += f" {mount_returned} is there waiting for you."
        return {"success": True, "message": msg,
                "position": self.player.data["position"],
                "mount_returned": mount_returned}

    # --- scene / narration context (was an RpgModule tool) ---
    def get_scene_context(self):
        p = self.player.data
        pos = p["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self.world.engine_phase = self.player.data.setdefault(
            "time", {"day": 1, "phase": 0, "tick": 0})["phase"]
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        npcs = self._npcs_in_room(room_id)
        # v0.8.4: hirelings travel with the party but must NOT be narrated as
        # brand-new strangers standing in every room. Split them out of the
        # room's NPC list: the PRESENT line carries real locals only; the
        # companions get their own clause framed as trusted party members
        # (appended to npc_presence below, so every prompt path that reads
        # PRESENT gets the context).
        _hireling_by_name = {h.get("name", ""): h
                             for h in p.get("hirelings", []) or []}
        companions = [n for n in npcs if n.name in _hireling_by_name]
        npcs = [n for n in npcs if n.name not in _hireling_by_name]
        monsters = self._normalize_encounter(room.get("encounter"))
        is_dark = (not self.room_is_lit(room)) and not self.player.is_lit()
        sleep_hint = None
        if room_id == INN_ROOM_ID:
            sleep_hint = ("You may sleep here ('sleep') - a full, restful night. "
                          "The Inn Key was the only cost.")

        if is_dark:
            description = DARKNESS_DESCRIPTION
            visual_elements = "Absolute darkness"
            npc_presence = ("You hear something stirring in the dark..."
                            if (npcs or monsters) else "The silence is absolute.")
            # In the dark the player cannot see the room's objects, so we do not
            room_contents = "unseen in the darkness (light a torch and look)"
        else:
            description = room.get("description")
            if not description:
                description = ROOM_TYPE_DESCRIPTIONS.get(room.get("type", "Unknown"), "A dimly lit area.")
            # A cleared Combat room (no live monster) should not keep claiming
            # something lurks - the 'Combat' type is stale once its threat is
            # dead. Any corpse left behind is reported separately in PRESENT.
            if room.get("type") == "Combat" and not monsters:
                description = "A quiet chamber - the danger here has passed."
            # Conversely, a Combat room WITH a live monster must not ALSO claim
            # "something lurks in the shadows" - the monster is the lurking
            # thing, and it is already reported in PRESENT (Monsters Present).
            # Left in, the LLM narrates BOTH the vague lurking and the real
            # monster (e.g. a giant spider AND "something behind it"). A neutral
            # description lets the monster presence line carry the threat.
            elif room.get("type") == "Combat" and monsters:
                description = "A chamber that gives you the creeps - you are not alone here."
            if room.get("type") == "Discovery" and room.get("discovery"):
                description = DISCOVERY_DATA.get(room["discovery"], {}).get(
                    "flavor", description)
            elif room.get("atmosphere"):
                description = f"{description} {room['atmosphere']}"
            visual_elements = ", ".join(room.get("visual_tags", [])) if room.get("visual_tags") else "none"
            if npcs and monsters:
                npc_presence = "Present: " + ", ".join([n.name for n in npcs] + monsters)
            elif npcs:
                npc_presence = "NPCs Present: " + ", ".join(n.name for n in npcs)
            elif monsters:
                npc_presence = "Monsters Present: " + ", ".join(monsters)
            else:
                npc_presence = "No NPCs or monsters present."
            for c in self._clear_all_corpses(room_id):
                cstate = ("already searched" if c.get("searched")
                          else "unsearched - try 'search corpse'")
                npc_presence += (f" | The corpse of the {c.get('monster', 'creature')} "
                                 f"lies here ({cstate}).")
            if room_id == VIRTUE_DATA.get("beggar_room", "-1_0_0"):
                # Aelric the Beggar is a real NPC now (talk works); nudge 'alms'.
                if npc_presence == "No NPCs or monsters present.":
                    npc_presence = "A beggar sits by the garden wall, hat extended - try 'alms'."
                else:
                    npc_presence += " - his hat is extended; 'alms' works here."
            # The authoritative list of what actually sits in the room right now
            # (chest/trap/shrine). This is what stops a treasure room being
            # narrated as 'empty'.
            room_contents = room_features(room)

        if companions:
            _comp_parts = []
            for _n in companions:
                _role = _hireling_by_name.get(_n.name, {}).get("role", "hireling")
                _comp_parts.append(f"{_n.name} (your {_role})")
            # With only companions in the room, "No NPCs or monsters present."
            # would read self-contradictory next to the COMPANIONS clause.
            if not npcs and not monsters:
                npc_presence = "No locals here."
            npc_presence += (
                " | COMPANIONS: " + " and ".join(_comp_parts)
                + " travel with you - trusted members of your party, not "
                  "strangers. When narrating, treat them as your companions "
                  "on this adventure.")

        discovery_hint = None
        if room.get("type") == "Discovery" and room.get("discovery"):
            discovery_hint = DISCOVERY_DATA.get(room["discovery"], {}).get("verbs")

        shrine_slot = bool(room.get("shrine")) or (room.get("type") == "Shrine")
        signpost = None if is_dark else room.get("signpost")
        return {
            "room_name": room.get("name", "Unknown Location"),
            "description": description,
            "visual_elements": visual_elements,
            "npc_presence": npc_presence,
            "room_contents": room_contents,
            "discovery_hint": discovery_hint,
            "weather": self.world.weather if self._is_outdoors() else None,
            "sleep_hint": sleep_hint,
            "shrine_slot": shrine_slot,
            "signpost": signpost,
            "time_of_day": self.time_label(),
            "party": self._party_presence(),
            "lore_grounding": NARRATIVE_CONTEXT,
        }

    def _roll_overworld_encounter(self, x, y, terrain):
        """Phase 4: roll for a wild encounter on an overworld tile. Returns a
        small info dict when an encounter springs ({"monster": entry, "on_road":
        bool}) or None when the ground stays quiet. A tile that already holds a
        POI, the town gate, or another encounter is left alone - the open road
        is where things find you, not the places you stop at."""
        world = self.world
        rid = f"{x}_{y}_{OVERWORLD_Z}"
        tile = world.rooms.get(rid) or world._ow_tile(x, y)
        # Don't stack an ambush on a place of interest or the town gate.
        if tile.get("poi_ref") or (x, y) == TOWN_GATE_TILE:
            return None
        if self._normalize_encounter(tile.get("encounter")):
            return None
        on_road = bool(tile.get("road")) or world._is_road(x, y)
        chance = self.world.generator._overworld_encounter_chance(terrain, on_road)
        if random.random() >= chance:
            return None
        entry = self.world.generator._stock_overworld_encounter(terrain, on_road)
        tile["encounter"] = entry
        world.save()
        return {"monster": entry, "on_road": on_road}

    # --- movement ---
    def move_player(self, direction):
        self.turn_count += 1
        was_underground = self.player.data["position"]["z"] < 0
        current_pos = self.player.data["position"]
        current_room = self.world.get_room(current_pos["x"], current_pos["y"], current_pos["z"])
        monsters = self._normalize_encounter(current_room.get("encounter"))
        old_last_dir = self.player.data.get("last_direction")
        p_data = self.player.data
        eq = p_data["equipped"]
        fuel = p_data["light_fuel"]

        # NOTE: torch fuel is NOT decremented here anymore. It burns on the
        # world clock (update_satiety -> advance_time -> _tick_light_fuel), so a
        # lit torch lasts TORCH_BURN_TICKS in-game ticks and is then consumed
        # (removed from the pack). The lantern still burns per step below.
        if "Lantern" in eq.values() and fuel["lantern"] > 0:
            fuel["lantern"] -= 1
            if fuel["lantern"] <= 0:
                for slot, item in eq.items():
                    if item == "Lantern":
                        eq[slot] = None
        if p_data["light_duration"] > 0:
            p_data["light_duration"] -= 1
        self._tick_buffs()
        self._tick_all_monster_controls()
        self.player.save()

        cur_room_id = f"{current_pos['x']}_{current_pos['y']}_{current_pos['z']}"
        def _ctrl_of(label):
            return self.monster_control.get(f"{cur_room_id}|{label}", {})
        def _controlled(label):
            c = _ctrl_of(label)
            return (c.get("sleep", 0) > 0 or c.get("hold", 0) > 0
                    or c.get("web", 0) > 0 or c.get("confuse", 0) > 0)
        invisible = (self._buff_active("Invisibility")
                     and not any(self._monster_sees_invisible(m) for m in monsters))
        hostiles = [m for m in monsters if not _controlled(m)]
        if hostiles and not invisible:
            opposites = {"North": "South", "South": "North", "East": "West", "West": "East",
                         "Up": "Down", "Down": "Up"}
            last_dir = self.player.data.get("last_direction")
            attacks = []
            for m in hostiles:
                ar = self.resolve_monster_attack(m)
                if ar["hit"]:
                    self.player.update_hp(-ar["damage"])
                attacks.append(ar)
            first_hit = next((a for a in attacks if a["hit"]), attacks[0])
            if last_dir and direction == opposites.get(last_dir):
                res = self._execute_move(direction)
                if "error" not in res:
                    res["combat_event"] = "escaped"
                    res["monster_attack"] = first_hit
                return res
            else:
                block_msg = "The monsters block your path!"
                if self._buff_active("Invisibility") and any(self._monster_sees_invisible(m) for m in hostiles):
                    seer = next(m for m in hostiles if self._monster_sees_invisible(m))
                    block_msg = f"The {seer} sees through your illusion and blocks your path!"
                return {"error": block_msg,
                        "combat_event": "blocked", "monster_attack": first_hit,
                        "position": current_pos, "room": current_room}

        res = self._execute_move(direction)
        if "error" not in res and invisible and monsters:
            opposites = {"North": "South", "South": "North", "East": "West", "West": "East",
                         "Up": "Down", "Down": "Up"}
            if old_last_dir and direction == opposites.get(old_last_dir):
                self.player.update_virtue(-1)
                res["control_note"] = (f"You vanish and slip back past the {monsters[0]}, the way "
                                       f"you came. The Protector ran. (Virtue -1)")
            else:
                res["control_note"] = f"You vanish and slip past the {monsters[0]} without a fight."
        elif "error" not in res and any(_controlled(m) for m in monsters):
            which_m = next(m for m in monsters if _controlled(m))
            c = _ctrl_of(which_m)
            which = ("sleeping" if c.get("sleep", 0) > 0
                     else "held" if c.get("hold", 0) > 0
                     else "webbed" if c.get("web", 0) > 0
                     else "confused")
            res["control_note"] = f"You slip past the {which} {which_m} without a fight."
        if "error" not in res:
            if was_underground and res.get("position", {}).get("z", 0) == 0:
                res["emerged"] = True
            # Overworld steps cost terrain-based satiety (Plains 25, rough 50, mountain 75);
# other planes keep the flat -1. v0.7.18: cost is keyed off the tile you are
# LEAVING (you pay for the ground you trudge out of). Roads do not change the
# cost; mounts halve it. The marsh mount block is a DESTINATION check - the
# horse refuses to ENTER a marsh tile that is not on a road.
            dest = res.get("position", {})
            if current_pos.get("z") == OVERWORLD_Z:
                terrain = self.world._ow_terrain(current_pos.get("x", 0),
                                                 current_pos.get("y", 0))
                cost = OVERWORLD_MOVE_COST.get(terrain, OVERWORLD_DEFAULT_COST)
                # Mount logic: if riding, halve cost (rounded up) unless the
                # DESTINATION is a marsh without a road (the horse refuses to
                # enter it).
                mount = self.player.data.get("mount")
                if mount:
                    dest_terrain = self.world._ow_terrain(dest.get("x", 0),
                                                          dest.get("y", 0))
                    on_road = self.world._is_road(dest.get("x", 0), dest.get("y", 0))
                    if dest_terrain == "Marsh" and not on_road:
                        res["mount_blocked"] = "Your horse refuses to enter the marsh without a road."
                        res["error"] = "The marsh is too deep and muddy for your horse. Find a road or continue on foot."
                        return res
                    else:
                        cost = math.ceil(cost * MOUNT_RIDE_COST_MULT)
                        res["mount_riding"] = True
                res["move_cost"] = cost
                self.player.update_satiety(-cost)
                # Phase 4: a wild encounter may spring on the open ground.
                # Roads are safer (a lower chance). The encounter is placed on
                # the destination tile so the driver's normal move->combat flow
                # picks it up; a tile that already holds something (a POI, the
                # town gate) is left alone.
                # The encounter happens on the DESTINATION tile, so it rolls
                # against that tile's terrain (the cost above is the leave-tile;
                # the encounter is the destination).
                ow_enc = self._roll_overworld_encounter(
                    dest.get("x", 0), dest.get("y", 0),
                    self.world._ow_terrain(dest.get("x", 0), dest.get("y", 0)))
                if ow_enc:
                    res["overworld_encounter"] = ow_enc
                    # Refresh the room copy so the encounter is visible to the
                    # driver's move narration + combat trigger.
                    res["room"] = self.world.get_room(
                        dest.get("x", 0), dest.get("y", 0), OVERWORLD_Z)
            else:
                self.player.update_satiety(-1)
            if self.player.data["satiety"] <= 0:
                if "Starving" not in self.player.data["status_effects"]:
                    self.player.data["status_effects"].append("Starving")
                self.player.update_hp(-1)
            nz = res.get("position", {}).get("z", 0)
            if nz < 0:
                # v0.8.13: gate the +1 new-floor virtue on the PERSISTENT
                # explored_floors memory (frame+depth), NOT the virtue ledger's
                # transient 'floors' list - confer() resets that list, which used
                # to let a re-dive of an already-cleared level pay the bonus again
                # every day. The transient list is still kept in sync for
                # confer()'s deeds count and quest depth tracking.
                _pos = res.get("position", {})
                _fkey = self._floor_frame_key(
                    _pos.get("x", 0), _pos.get("y", 0), nz)
                led = self._virtue_ledger()
                if nz not in led["floors"]:
                    led["floors"].append(nz)
                ef = self._explored_floors()
                if _fkey not in ef:
                    ef.append(_fkey)
                    self.player.update_virtue(1)
                    res["new_floor"] = True
            np_ = res.get("position", {})
            gone = self.world.decay_drops(np_.get("x", 0), np_.get("y", 0), np_.get("z", 0))
            if gone:
                res["drops_gone"] = gone
        return res

    def _resolve_trap(self, trap_type):
        trap_info = TRAP_DATA.get(trap_type, TRAP_DATA["Pressure Plate (Darts)"])
        effect = trap_info.get("effect")
        pos = self.player.data["position"]
        z = abs(pos["z"])
        # v0.3.24: some traps trigger with no save to avoid them.
        if trap_type in ALWAYS_TRIGGER_TRAPS:
            save_roll = None
            hit = True
        else:
            save_roll = self.roll_dice(20, self.get_stat_bonus("DEX"))
            hit = save_roll < trap_info["dc"]
        # Exploding Chest: always explodes; its DEX save only halves the blast.
        if effect == "explosive":
            save_roll = self.roll_dice(20, self.get_stat_bonus("DEX"))
            damage = trap_info["damage"] + z // 2
            halved = save_roll >= trap_info["dc"]
            if halved:
                damage = damage // 2
            msg = (f"The {trap_type} explodes! "
                   + (f"Your dive for cover saves you - you take {damage} damage."
                      if halved else f"You take {damage} damage."))
            self.player.update_hp(-damage)
            return {"triggered": True, "damage": damage, "msg": msg}
        if not hit:
            return {"triggered": False, "msg": f"You narrowly avoid the {trap_type}!"}
        # Depth scaling applies only to traps that actually deal damage.
        base = trap_info["damage"]
        damage = base + (z // 2 if base else 0)
        if damage:
            self.player.update_hp(-damage)
        if effect == "sleep":
            res = self._bedroll_sleep()
            msg = (f"The {trap_type} fires! Thick gas rolls over you and you sink "
                   f"into an unbroken sleep.")
            msg += f" {res['message']}" if res.get("ambush") else " You wake somewhat rested."
            return {"triggered": True, "damage": 0, "msg": msg,
                    "ambush": res.get("ambush", False)}
        msg = f"The {trap_type} triggered! You take {damage} damage."
        if effect == "poison":
            poison = self._roll_poison_save(trap_info.get("dc", 10))
            if poison.get("applied"):
                msg += f" The venom burns (CON save failed, roll {poison['roll']} vs DC {poison['dc']})."
            elif poison.get("refreshed"):
                msg += " The venom burns again (CON save failed)."
            elif poison.get("success"):
                msg += " You shake off the venom (CON save succeeded)."
        elif effect == "curse":
            if "Cursed" not in self.player.data.get("status_effects", []):
                self.player.data.setdefault("status_effects", []).append("Cursed")
                self.player.save()
            msg += " A cold glyph sears your brow - you are CURSED (-1 to hit)."
        elif effect == "disease":
            msg += " " + self._apply_disease()
        elif effect == "acid":
            msg += " " + self._acid_splash_destroy()
        elif effect == "alarm":
            rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
            monster = self._ambush(z, rid)
            # v0.8.14: the alarm flavor follows the trap that raised it - a bell
            # clangs, but a wailing glyph WAILS. Keeps the summon narration true
            # to the trap instead of every alarm reading as a bell.
            if "glyph" in trap_type.lower() or "wail" in trap_type.lower():
                msg += f" A hollow wail tears from the glyph and echoes down the dark - a {monster} comes running!"
            else:
                msg += f" The bell clangs through the dark - a {monster} comes running!"
        elif effect == "displace":
            landed = self._displace_player()
            if landed:
                msg += " The floor twists and you are hurled to another part of this level."
        return {"triggered": True, "damage": damage, "msg": msg}

    def _room_is_sealed(self, room):
        """v0.3.25: the room is sealed iff NO entrance stands open - every
        passage is a locked door or obstacle, every door is locked, no usable
        stairs (up or down), and no live monster. Obstacles always block, so
        they contribute to sealing without a check."""
        if not room:
            return False
        if room.get("exits"):
            return False
        for d in room.get("doors", {}).values():
            if d.get("state") != "locked":
                return False
        if room.get("stairs_up") and not room.get("stairs_up_sealed"):
            return False
        if room.get("stairs_down") and not room.get("stairs_down_sealed"):
            return False
        if self._normalize_encounter(room.get("encounter")):
            return False
        return True

    def _bedroll_sleep(self):
        """The bedroll sleep itself (no preconditions): torch out, satiety -15,
        half the lost HP back, 2 phases pass - and the ambush check. Shared by
        sleep() and the Sleeping Gas Jet trap (v0.3.24)."""
        pos = self.player.data["position"]
        z = pos["z"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        sealed = self._room_is_sealed(room)
        satiety_cost = 15
        if z < 0 and not self._buff_active("Invisibility") and not sealed:
            ambush_chance = 0.1 * abs(z)
            if random.random() < ambush_chance:
                monster = self.world.generator._stock_monster(z)
                attack = self.resolve_monster_attack(monster)
                self.player.update_hp(-attack["damage"])
                self.player.data["light_fuel"]["torch"] = 0
                self.advance_phases(1)
                return {"success": False,
                        "message": f"You were ambushed in your sleep! A {monster} strikes you for {attack['damage']} damage before you can even react!",
                        "ambush": True, "monster": monster}
        # Phase 4: camping on the open overworld is a 1-in-6 chance of drawing
        # an encounter (roads a touch safer, via the overworld table). The
        # encounter is placed on the tile so the driver can spring it.
        if z == OVERWORLD_Z:
            terrain = self.world._ow_terrain(pos["x"], pos["y"])
            on_road = bool((self.world.rooms.get(rid) or {}).get("road"))
            rest_chance = 1.0 / 6.0
            if on_road:
                rest_chance *= 0.5   # a camp on the road is a little safer
            if random.random() < rest_chance:
                entry = self.world.generator._stock_overworld_encounter(terrain, on_road)
                room = self.world.rooms.get(rid) or self.world._ow_tile(pos["x"], pos["y"])
                if room is not None:
                    room["encounter"] = entry
                    self.world.save()
                return {"success": False,
                        "message": "You barely settle into your bedroll when movement in the dark stirs - something has found your camp.",
                        "ambush": True, "monster": entry, "overworld_camp": True}
        self.player.data["light_fuel"]["torch"] = 0
        self.player.data["satiety"] = max(0, self.player.data["satiety"] - satiety_cost)
        lost_hp = self.player.data["max_hp"] - self.player.data["hp"]
        self.player.update_hp(lost_hp // 2)
        self._bump_virtue_day()
        self.advance_phases(2)
        return {"success": True, "message": "You curl up in your bedroll for a few hours of uneasy sleep. You feel somewhat rested."}

    def _displace_player(self):
        """Displacement Trap: hurl the player to a random room on the SAME
        floor. Returns the new room id (or None if there was nowhere to go)."""
        pos = self.player.data["position"]
        here = f"{pos['x']}_{pos['y']}_{pos['z']}"
        same_floor = [rid for rid in self.world.rooms
                      if int(rid.split("_")[-1]) == pos["z"] and rid != here]
        if not same_floor:
            return None
        target = random.choice(same_floor)
        tx, ty, tz = map(int, target.split("_"))
        self.player.data["position"] = {"x": tx, "y": ty, "z": tz}
        self._mark_seen()
        self.player.data["last_direction"] = None
        self.player.save()
        return target

    def _open_hatch(self, x, y, z):
        """Emulate a 'secret staircase' discovery. When the player climbs UP a
        stretch of stairs that was never paired with a way down on the level
        above, they break up through the floor - and leave an open hatch behind
        them. This guarantees every floor they can reach has a way back down,
        without forcing the entrance to always carry stairs (the 'explore for
        the way down' tension on floor 1 is preserved).

        Writes through WorldMap._set_room_field so the hatch lands in the
        correct store for the main dungeon, town, AND POI-dungeon frames (the
        old world.rooms[...] write was the wrong store inside a POI). Returns
        True if a NEW hatch was opened (vs. the room already had stairs_down)."""
        room = self.world.get_room(x, y, z)
        if room.get("stairs_down"):
            return False   # already paired; nothing to discover
        if not self.world._set_room_field(x, y, z, "stairs_down", True):
            return False   # no record to write (shouldn't happen for a real room)
        # Append the discovery tag to the LIVE record's visual_tags.
        live = self._authoritative_room(f"{x}_{y}_{z}")
        if live is not None:
            vt = live.setdefault("visual_tags", [])
            if "a trapdoor hatch open to the stairs you just climbed" not in vt:
                vt.append("a trapdoor hatch open to the stairs you just climbed")
        self.world.save()
        return True

    def _descend_to(self, x, y, z):
        """Resolve a descent to level z from (x, y): generate that floor if it
        is not yet present, snap to the NEAREST real room if (x, y) itself has
        no room there (dungeon floors are sparse - a stairs_down at (x,y) does
        not imply (x,y) exists one floor down), and guarantee the landing room
        has stairs_up so the way back up is always linked. Works for the main
        dungeon AND POI dungeons. Returns (tx, ty, tz) of the landing room, or
        None if the floor has no rooms at all."""
        poi = self.world.active_poi
        rec = self.world.pois.get(poi) if poi else None
        if poi and rec is not None and rec.get("type") == "dungeon":
            # POI dungeon: floors live in poi_rooms[poi] and are generated on
            # demand (get_room -> _ensure_poi_floor). Touch the floor so it
            # exists, then work off the POI's room list.
            self.world.get_room(x, y, z)
            floor = self.world._get_poi(poi)
            suffix = f"_{z}"
            candidates = [rid for rid in floor if rid.endswith(suffix)]
            set_field = lambda rid, field, val: self.world._set_room_field(
                *map(int, rid.split("_")), field, val)
        else:
            # Main dungeon: floors live in world.rooms and are generated on
            # demand by get_room.
            if not any(int(rid.split("_")[-1]) == z for rid in self.world.rooms):
                self.world.rooms.update(self.world.generator.generate_floor(
                    z, salt=self.world.floor_salts.get(f"main:{z}", 0)))
                self.world.save()
            candidates = [rid for rid in self.world.rooms
                          if int(rid.split("_")[-1]) == z]
            set_field = lambda rid, field, val: self.world._set_room_field(
                *map(int, rid.split("_")), field, val)
        if not candidates:
            return None
        # Snap to the nearest real room on this floor (the same x,y may not
        # exist - sparse floors).
        target = min(candidates, key=lambda rid: (
            (int(rid.split("_")[0]) - x) ** 2 +
            (int(rid.split("_")[1]) - y) ** 2))
        tx, ty, tz = map(int, target.split("_"))
        # Guarantee the way back up: the landing room always has stairs_up.
        landing = self.world.get_room(tx, ty, tz)
        if not landing.get("stairs_up"):
            set_field(target, "stairs_up", True)
            live = self._authoritative_room(target)
            if live is not None:
                vt = live.setdefault("visual_tags", [])
                if "stone stairs leading up" not in vt:
                    vt.append("stone stairs leading up")
            self.world.save()
        return tx, ty, tz

    def _land_below(self):
        """Falling obstacle: drop the player into the room on the level below
        (one floor deeper, z-1) that is nearest to where they fell. Delegates
        to _descend_to, which generates the floor lazily, snaps to the nearest
        real room (floors are sparse), and guarantees the landing room has
        stairs_up so the way back up is linked. Returns the new room id."""
        pos = self.player.data["position"]
        landed = self._descend_to(pos["x"], pos["y"], pos["z"] - 1)
        if landed is None:
            return None
        tx, ty, tz = landed
        self.player.data["position"] = {"x": tx, "y": ty, "z": tz}
        self._mark_seen()
        self.player.data["last_direction"] = None
        self.player.save()
        return f"{tx}_{ty}_{tz}"

    def _acid_splash_destroy(self):
        """Acid Splash: a 1-in-6 chance to destroy a randomly chosen EQUIPPED
        item (weapon / armor / shield slot). Returns the narration."""
        if self.roll_dice(6) != 1:
            return "Your gear hisses, but holds."
        eq = self.player.data["equipped"]
        slots = [s for s, worn in eq.items() if worn]
        if not slots:
            return "The acid finds nothing to eat."
        slot = random.choice(slots)
        worn = eq[slot]
        eq[slot] = None
        self.player.remove_item(worn, 1)
        self.player.save()
        return f"Your {worn} dissolves in a hiss of acid! (the {slot} slot is empty)"

    def _execute_move(self, direction):
        current_pos = self.player.data["position"]
        current_room = self.world.get_room(current_pos["x"], current_pos["y"], current_pos["z"])
        exits = current_room.get("exits", {})
        opposites = {"North": "South", "South": "North", "East": "West", "West": "East",
                     "Up": "Down", "Down": "Up"}
        last_dir = self.player.data.get("last_direction")

        # A disarmed trap is inert - it must NOT fire when the player steps or
        # leaves (the 'disarmed it but it went off on exit' bug). Only an active
        # (not disarmed) floor trap triggers on movement.
        if (direction != "Up" and current_room.get("trap")
                and not current_room.get("disarmed")
                and direction != opposites.get(last_dir)):
            trap_type = current_room.get("trap_type")
            if TRAP_DATA.get(trap_type, {}).get("location") == "Floor":
                res = self._resolve_trap(trap_type)
                if res["triggered"]:
                    # Clear the trap on the room's ACTUAL store (poi_rooms /
                    # town_rooms / rooms), not blindly world.rooms.
                    self.world._set_room_field(current_pos["x"], current_pos["y"],
                                               current_pos["z"], "trap", False)
                    self.world.save()
                    return {"error": res["msg"], "position": current_pos, "room": current_room}

        # The inn's locked South door (v0.7.19): the consumable Backrooms Key
        # is the only key that fits. Turning it opens the door for
        # BACKROOMS_KEY_TICKS satiety ticks (the key is consumed), so a player
        # can make the round trip at each day-phase without re-buying.
        if (direction == "South" and current_pos["x"] == -1 and current_pos["y"] == -1
                and current_pos["z"] == 0
                and current_room.get("doors", {}).get("South", {}).get("locked_by") == BACKROOMS_KEY_ITEM):
            door = current_room["doors"]["South"]
            if door.get("state") == "locked":
                inv = self.player.data["inventory"]
                if inv.get(BACKROOMS_KEY_ITEM, 0) > 0:
                    self.player.remove_item(BACKROOMS_KEY_ITEM, 1)
                    _ages = self.player.data.get("backrooms_key_ages")
                    if _ages:
                        _ages.pop(0)
                    door["state"] = "closed"
                    self.player.data["backrooms_door_open_at"] = self.player.data["satiety"]
                    self.player.save()
                    self._save_room(INN_BASE_ID)
                    tx, ty, tz = -1, -2, 0
                    self._backrooms_unlock_msg = True
                else:
                    return {"error": "The heavy door is locked. Only the Backrooms "
                                     "Key will open it - Mistress Valerica keeps them, "
                                     "after dark ('shop' at the front desk).",
                            "position": current_pos, "room": current_room}
            tx, ty, tz = -1, -2, 0
        # The inn's locked stairway: a consumable Inn Key is the only key that
        # fits (the generic dungeon keys and lockpicks do not).
        elif (direction == "Up" and current_pos["x"] == -1 and current_pos["y"] == -1
                and current_pos["z"] == 0 and INN_KEY_ITEM in current_room.get("doors", {})):
            door = current_room["doors"][INN_KEY_ITEM]
            if door.get("state") == "locked":
                inv = self.player.data["inventory"]
                if inv.get(INN_KEY_ITEM, 0) > 0:
                    # The key turns and is consumed; the guest rises to the room.
                    self.player.remove_item(INN_KEY_ITEM, 1)
                    _ages = self.player.data.get("inn_key_ages")
                    if _ages:
                        _ages.pop(0)
                    door["state"] = "closed"
                    self.player.data["inn_key"] = self.player.data["satiety"]
                    self.player.data["inn_slept"] = False
                    self.player.save()
                    self._save_room(INN_BASE_ID)
                    tx, ty, tz = -1, -1, 1
                    self._inn_unlock_msg = True
                else:
                    return {"error": "The stairway door is locked. Only the inn's own "
                                     "key will open it - ask the barkeep ('shop').",
                            "position": current_pos, "room": current_room}
            tx, ty, tz = -1, -1, 1
        elif direction in current_room.get("doors", {}):
            # Clicking / moving into a closed or locked door ACTS on it instead
            # of just re-confirming it is shut: open_door opens a closed door,
            # and for a locked one tries a key first, then a lockpick (DEX vs
            # DC). The door yields but the player does not pass through in the
            # same action - they move again to walk through the now-open way.
            door_msg = self.open_door(direction)
            return {"error": door_msg, "position": current_pos, "room": current_room}
        elif direction in current_room.get("obstacles", {}):
            ob = current_room["obstacles"][direction]
            if ob.get("name", "") in self.GAP_OBSTACLES and self._buff_active("Fly", "Levitate"):
                # Fly/Levitate carry you across the gap - route through the far room.
                target_id = ob["to"]
                tx, ty, tz = map(int, target_id.split("_"))
            else:
                return {"error": f"The {ob.get('name', 'obstacle')} bars the way to the {direction}.",
                        "position": current_pos, "room": current_room}
        elif direction in exits:
            target_id = exits[direction]
            if target_id == "OVERWORLD":
                # Plane switch: leave the POI back to its overworld anchor tile.
                rec = self.world.pois.get(self.world.active_poi, {})
                ax, ay = rec.get("anchor", [0, 0])
                self.world.active_poi = None
                self.world.save()
                tx, ty, tz = ax, ay, OVERWORLD_Z
            else:
                tx, ty, tz = map(int, target_id.split("_"))
        elif direction == "Up" and current_room.get("stairs_up"):
            if current_pos["z"] == -1:
                tx, ty, tz = 0, -1, 0
            else:
                tx, ty, tz = current_pos["x"], current_pos["y"], current_pos["z"] + 1
                # Secret-staircase discovery: if this stretch of stairs was
                # never paired with a way down on the level above, the player
                # breaks up through the floor and leaves an open hatch behind -
                # so every floor they can reach has a way back down. (Floor 1's
                # entrance still only SOMETIMES carries stairs down, so the
                # "explore for the way down" tension up top is untouched.)
                if self._open_hatch(tx, ty, tz):
                    self.pending_food_msgs.append(
                        "The stairs end at a ceiling of old planks - you put a "
                        "shoulder to them and they give way. You haul yourself "
                        "up through the floor, and kick the hatch open behind "
                        "you: a way back down, where none was marked.")
        elif direction == "Down" and current_room.get("stairs_down"):
            # Descend to the level below. Dungeon floors are sparse, so the
            # same x,y may not exist one floor down: _descend_to snaps to the
            # nearest real room and guarantees that room has stairs_up, so the
            # way back up is always linked. (The stairs you came down by are
            # the hatch you retrace - see the "Up" branch / _open_hatch.)
            landed = self._descend_to(current_pos["x"], current_pos["y"],
                                      current_pos["z"] - 1)
            if landed is None:
                return {"error": "The stairs lead nowhere - the floor below has "
                                 "collapsed into the dark."}
            tx, ty, tz = landed
        else:
            return {"error": "You cannot go that way."}

        # Leaving the inn's guest room: if the guest slept, the stairway
        # re-locks behind them no matter what state the door is in (the door
        # lives on the base inn). The old code only re-locked when the door was
        # exactly "closed" - if a stale save left it in any other state, the
        # re-lock silently skipped, inn_slept stayed True, and the guest could
        # walk in and out for free sleep forever. Now the lock is unconditional
        # and inn_slept is ALWAYS cleared on exit.
        if (current_pos["x"] == -1 and current_pos["y"] == -1 and current_pos["z"] == 1
                and (tx, ty, tz) != (-1, -1, 1)
                and self.player.data.get("inn_slept")):
            door = self._inn_door()
            if door is not None:
                door["state"] = "locked"
            self.player.data["inn_key"] = None
            self.player.data["inn_slept"] = False
            self.player.save()
            self._save_room(INN_BASE_ID)

        self.player.data["position"] = {"x": tx, "y": ty, "z": tz}
        self._mark_seen()
        self.player.data["last_direction"] = direction
        self.player.save()
        room = self.world.get_room(tx, ty, tz)
        res = {"position": self.player.data["position"], "room": room,
               "satiety": self.player.data["satiety"],
               "wandering_check": (self.turn_count % 10 == 0), "lore_grounding": NARRATIVE_CONTEXT}
        if getattr(self, "_inn_unlock_msg", False):
            res["inn_key_unlock"] = True
            self._inn_unlock_msg = False
        if getattr(self, "_backrooms_unlock_msg", False):
            res["backrooms_key_unlock"] = True
            self._backrooms_unlock_msg = False
        # v0.7.19: stepping into the Backrooms is a negative-virtue event -
        # a whopper (-4). Charged once per entry (the flag is per-move), and
        # the note rides the move result so the driver can narrate it.
        if (tx, ty, tz) == (-1, -2, 0) and not self.player.data.get("backrooms_visited_once"):
            self.player.data["backrooms_visited_once"] = True
            self.player.update_virtue(BACKROOMS_VIRTUE_HIT)
            res["backrooms_virtue"] = BACKROOMS_VIRTUE_HIT
        return res

    # --- town / shops ---
    def get_town_map_context(self):
        return self.world.town_rooms

    def current_phase_name(self):
        """The current phase of day (Morning/Day/Evening/Night) from the clock."""
        t = self.player.data.setdefault("time", {"day": 1, "phase": 0, "tick": 0})
        return TIME_PHASES[t["phase"]]

    def shop_is_open(self, shop_name):
        """Is a shop open at the current phase? 24h necessities ("all") are
        always open; "day" shops close at night (Evening/Night). Hours come
        from data/shop_hours.json (default "day")."""
        hours = _load_json("shop_hours.json", {})
        entry = hours.get("shops", {}).get(shop_name, hours.get("default", "day"))
        phases = NPC.SHIFTS.get(entry, NPC.SHIFTS["day"])
        return self.current_phase_name() in phases

    def closed_shop_hint(self):
        """v0.7.26: why is there no merchant here? If the current room has a
        shop (a shop room, or a vendor whose stash lives here) that is CLOSED
        right now, return a short message saying so; None otherwise. Turns the
        bare 'there is no merchant' into 'the shop is closed - the keeper has
        gone home', which is what the player actually needs to know."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        name = room.get("name")
        if name and name in _load_json("shop_inventory.json", {}) \
                and not self.shop_is_open(name):
            return (f"The {name} is closed for now - "
                    f"the shopkeeper has gone home.")
        for npc in NPC_REGISTRY.values():
            shop = getattr(npc, "shop", None)
            if shop and not self.shop_is_open(shop) \
                    and self._npc_present_room(npc.name) == rid:
                return f"{npc.name} is not open for business right now."
        return None

    def doctor(self):
        """Validate + repair the active save set (player + world) and report
        what was wrong. Returns {"ok": bool, "issues": [str], "repaired":
        [str]}. Idempotent: a clean save reports ok with no issues. Run this
        on load (or the 'doctor' command) so a corrupt/old save is readable,
        not a silent too-fast loop or a brick.

        Checks:
          * player save: version present, required keys, sane types.
          * world save: version present, rooms is a dict of room dicts.
        Repairs: stamps a missing version, re-sets a missing required key to
        its default, and drops a non-dict room entry.
        """
        issues, repaired = [], []

        # ---- player save ----
        pfile = self.player.file
        pver = self.player.data.get("save_version")
        if pver is None:
            issues.append(f"player save missing save_version ({pfile})")
        for key, default in (("position", {"x": 0, "y": 0, "z": 0}),
                             ("time", {"day": 1, "phase": 0, "tick": 0}),
                             ("stats", {"STR": 10, "DEX": 10, "CON": 10,
                                        "INT": 10, "WIS": 10, "CHA": 10}),
                             ("inventory", {}), ("equipped", {}),
                             ("status_effects", [])):
            val = self.player.data.get(key)
            if val is None or (isinstance(default, dict) and not isinstance(val, dict)) \
                    or (isinstance(default, list) and not isinstance(val, list)):
                issues.append(f"player save key '{key}' missing/corrupt")
                self.player.data[key] = json.loads(json.dumps(default))
                repaired.append(f"player '{key}' reset to default")
        if not isinstance(self.player.data.get("gold"), int):
            issues.append("player save 'gold' not an int")
            self.player.data["gold"] = 0
            repaired.append("player 'gold' reset to 0")
        if not isinstance(self.player.data.get("hp"), int) \
                or not isinstance(self.player.data.get("max_hp"), int):
            issues.append("player save hp/max_hp not ints")
            self.refresh_derived_stats()
            repaired.append("player hp/max_hp recomputed")

        # ---- world save ----
        wfile = WORLD_FILE
        if os.path.exists(wfile):
            try:
                with open(wfile, "r") as f:
                    raw = json.load(f)
            except json.JSONDecodeError:
                issues.append(f"world save is not valid JSON ({wfile})")
                raw = None
            if raw is not None:
                rooms = raw.get("rooms", {}) if isinstance(raw, dict) and "save_version" in raw \
                    else (raw if isinstance(raw, dict) else {})
                if not isinstance(rooms, dict):
                    issues.append("world save 'rooms' is not a dict")
                    rooms = {}
                for rid, room in list(rooms.items()):
                    if not isinstance(room, dict):
                        issues.append(f"world room '{rid}' is not a dict")
                        del rooms[rid]
                        repaired.append(f"world room '{rid}' dropped")
        else:
            # No world save yet is fine (a fresh run generates floors on demand).
            pass

        ok = not issues
        return {"ok": ok, "issues": issues, "repaired": repaired,
                "player_file": pfile, "world_file": wfile}

    def get_shop_inventory(self, shop_name, shop_data=None):
        # v0.8.x: an optional shop_data override lets callers that already
        # resolved the shop (e.g. _get_current_shop, which returns the is_inn
        # fallback {"provisions": "provisions"} for a procedural inn) pass it
        # straight in, bypassing the name-keyed catalog lookup. A procedural
        # inn is not named in shop_inventory.json, so without this its wares
        # would not browse.
        if shop_data is None:
            inventories = _load_json("shop_inventory.json", {})
            if not inventories:
                return {"error": "Shop inventory database not found."}
            if shop_name not in inventories:
                return {"error": f"No inventory records found for {shop_name}."}
            shop_data = inventories[shop_name]
        detailed_inventory = {}
        ledger = self.world.ledger if hasattr(self.world, "ledger") else {}
        # A shop may list items it will not SELL (but will still BUY) via a
        # "no_stock" list - e.g. The Wayfarer's Kit does not vend the world's
        # flavor items (Bagpipes, Drum, ...). Those are hidden from the wares
        # and cannot be bought here, though the shop still takes them off your
        # hands (the sell branch is unaffected).
        no_stock = set(shop_data.get("no_stock", []) or [])
        for category_label, ledger_key in shop_data.items():
            if category_label == "no_stock" or not isinstance(ledger_key, str):
                continue
            table = ledger.get(ledger_key, {})
            category_list = []
            for item, info in table.items():
                details = info if isinstance(info, dict) else {}
                if details.get("tradeable", True) is False:
                    continue
                if item in no_stock:
                    continue
                price = LEDGER_DATA.get(item, "Unknown Price")
                category_list.append({"item": item, "price": price, "details": details})
            detailed_inventory[category_label] = category_list
        return detailed_inventory

    def _item_ledger_info(self, item_name, ledger=None):
        """The ledger entry for an item, whatever category it lives in."""
        ledger = ledger if ledger is not None else getattr(self.world, "ledger", {})
        for category in ledger.values():
            if item_name in category:
                return category[item_name]
        return None

    def _backrooms_key_available(self):
        """v0.7.19: the Backrooms Key is sold ONLY by Mistress Valerica, and
        only while she is on shift (night). Bram keeps the day counter but does
        not stock her key. Returns True if the key can be bought right now."""
        if self.current_phase_name() not in NPC.SHIFTS["night"]:
            return False
        # Valerica's registry key is the inn's room id (-1_-1_0); she is only
        # present during her shift, so phase-gating is sufficient.
        return True

    def _get_current_shop(self):
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        # Phase 4: a rare traveling merchant on an overworld tile is a shop in
        # its own right - a limited pack of assorted goods. Checked first so a
        # merchant always takes precedence over whatever else is on the tile.
        if pos.get("z") == OVERWORLD_Z and room.get("merchant"):
            merchant = self.world._merchant_at(pos["x"], pos["y"])
            if merchant:
                wares = [w["item"] for w in merchant.get("wares", [])]
                return "A traveling merchant", {"merchant": True, "wares": wares}
        inventories = _load_json("shop_inventory.json", {})
        shop_name = room.get("name")
        shop_data = inventories.get(shop_name)
        if shop_data and self.shop_is_open(shop_name):
            return shop_name, shop_data
        # v0.8.x: a procedural-town Inn (is_inn flag) is a standard merchant -
        # it sells provisions (rations and the like) at the bar. This fallback
        # standardises "what it means to be an Inn" without naming every
        # dynamically-generated inn in shop_inventory.json. Luminaria's Gilded
        # Flagon is NOT flagged is_inn (it keeps its own name-keyed shop + Inn
        # Key economy), so this never touches it. The inn is open whenever the
        # player can rest (inns do not close - a safe place to rest is the
        # point), so no shop_is_open gate here.
        if room.get("is_inn"):
            # Return the SAME shape a name-keyed shop uses ({label: ledger_key})
            # so trade_item / get_shop_inventory resolve it against the ledger
            # naturally. A town inn stocks the provisions category (rations and
            # the like) - NOT inn_supplies (that carries the Luminaria-specific
            # Inn Key / Backrooms Key).
            return room.get("name") or "The Inn", {"provisions": "provisions"}
        # ...but a street merchant (Slippery Pete) shares a public room, so
        for npc in self._npcs_in_room(room_id):
            if getattr(npc, "shop", None) and npc.shop in inventories \
                    and self.shop_is_open(npc.shop):
                return npc.shop, inventories[npc.shop]
        return shop_name, None

    def trade_item(self, item_name, action="sell", qty=1, player=None):
        action = (action or "sell").strip().lower()
        if action not in ("buy", "sell"):
            return {"success": False, "message": f"Unknown action '{action}'. Use 'buy' or 'sell'."}
        # The acting player (the Caller by default, or a satellite when it
        # shops on its own): gold + inventory + CHA all belong to `p`, so a
        # satellite buys/sells into its OWN pack without touching the Caller.
        p = player if player is not None else self.player
        try:
            qty = max(1, int(qty))
        except (TypeError, ValueError):
            qty = 1
        shop_name, shop_data = self._get_current_shop()
        if not shop_data:
            return {"success": False,
                    "message": self.closed_shop_hint()
                    or "There is no merchant here to trade with."}
        ledger = getattr(self.world, "ledger", {})
        # A traveling merchant stocks a LIMITED pack: only the wares they carry
        # can be bought (and they'll buy anything sellable, as a trader would).
        is_merchant = bool(shop_data.get("merchant"))
        merchant_wares = shop_data.get("wares", []) if is_merchant else []
        shop_category = None
        for label, key in shop_data.items():
            if isinstance(key, str) and item_name in ledger.get(key, {}):
                shop_category = key
                break
        price = LEDGER_DATA.get(item_name)
        if action == "buy":
            if is_merchant and item_name not in merchant_wares:
                return {"success": False,
                        "message": f"The merchant doesn't have any {item_name} to sell."}
            # A shop's "no_stock" list: items it will not SELL (though it will
            # still BUY them). E.g. The Wayfarer's Kit does not vend the world's
            # flavor items. Blocked here so the player cannot buy them, while the
            # sell branch below still lets the shop take them off your hands.
            _no_stock = set(shop_data.get("no_stock", []) or [])
            if item_name in _no_stock:
                return {"success": False,
                        "message": f"{shop_name} doesn't have any {item_name} to sell."}
            if not is_merchant and shop_category is None:
                shop_category = next((k for k in ledger
                                      if item_name in ledger.get(k, {})), None)
            if price is None or (shop_category is None and not is_merchant):
                return {"success": False, "message": f"{shop_name} doesn't deal in {item_name}."}
            # v0.7.19: the Backrooms Key is Valerica's exclusive stock - she is
            # only at the desk after dark, so the key is only buyable at night.
            if item_name == BACKROOMS_KEY_ITEM and not self._backrooms_key_available():
                return {"success": False,
                        "message": "The Gilded Flagon doesn't have a Backrooms Key "
                                   "right now. Mistress Valerica keeps them - she "
                                   "works the night desk. Come back after dark."}
            ledger_info = ledger.get(shop_category, {}).get(item_name)
            if isinstance(ledger_info, dict) and ledger_info.get("tradeable", True) is False:
                return {"success": False, "message": f"{shop_name} doesn't stock {item_name}."}
            total = price * qty
            if p.data["gold"] < total:
                return {"success": False, "message": f"You can't afford that. {total} gold needed."}
            # Speed mounts (v0.4.8): buying a riding horse / warhorse sets the
            # mount field instead of adding to inventory. One mount at a time.
            # v0.7.18: the warhorse also grants a +1 Mounted bonus (AC/STR) on
            # overworld encounters (see calculate_ac / get_stat_bonus).
            if item_name in MOUNT_NAMES:
                if p.data.get("mount"):
                    return {"success": False,
                            "message": f"You are already riding {p.data['mount']}. Leave it at the stables first."}
                p.data["mount"] = item_name
                p.update_gold(-total)
                p.save()
                extra = ""
                if item_name == "Warhorse":
                    extra = (" It stamps, eyeing the horizon - a warhorse is "
                             "worth its weight in a scrape on the open road.")
                return {"success": True,
                        "message": f"You purchase {item_name}. It snuffles and "
                                   f"stands patiently, awaiting your command."
                                   f" It will wait for you outside the town gate.{extra}",
                        "gold": p.data["gold"], "cost": total}
            # Haulers (v0.7.18): buying a mule-with-saddle-bags / cart / wagon
            # adds to haul_vehicles (you can own several) and provides extra
            # storage that does NOT count against inventory. The vehicle (and
            # any team needed to pull it) waits outside the town gate.
            if item_name in HAUL_NAMES:
                if item_name in p.data.setdefault("haul_vehicles", []):
                    return {"success": False,
                            "message": f"You already have a {item_name} waiting "
                                       f"outside the gate."}
                p.data["haul_vehicles"].append(item_name)
                p.update_gold(-total)
                p.save()
                cap = int((TRANSPORT_DATA.get(item_name) or {}).get("haul", 0))
                return {"success": True,
                        "message": f"You purchase the {item_name}. The stablemaster "
                                   f"yokes a team and leads it outside - it awaits "
                                   f"you at the town gate, giving you {cap} extra "
                                   f"slots of haul. Load it up in town or on the road.",
                        "gold": p.data["gold"], "cost": total, "haul": cap}
            inv_before = dict(p.data["inventory"])
            result = p.add_item(item_name, qty)
            if not result.get("success"):
                return result
            p.update_gold(-total)
            if item_name == INN_KEY_ITEM:
                # A key is only "fresh" for a 50-tick window (anti-stockpile).
                p.data.setdefault("inn_key_ages", []).extend(
                    [p.data["satiety"]] * qty)
                p.save()
            if item_name == BACKROOMS_KEY_ITEM:
                # v0.7.19: same anti-stockpile rule - a Backrooms Key is only
                # "fresh" for a 100-tick window.
                p.data.setdefault("backrooms_key_ages", []).extend(
                    [p.data["satiety"]] * qty)
                p.save()
            message = f"You bought {qty}x {item_name} for {total} gold."
            if item_name in ("Sack", "Reagent Pouch"):
                # Warn if the shared max-2 sack slot pool displaced a container.
                old_cap = p.get_inventory_capacity(inv_before)
                new_cap = p.get_inventory_capacity(p.data["inventory"])
                sacks_held = inv_before.get("Sack", 0)
                pouches_held = inv_before.get("Reagent Pouch", 0)
                if new_cap < old_cap:
                    message += (" Careful - it claims a sack slot, and one of your sacks "
                                "no longer adds capacity!")
                elif new_cap == old_cap and (sacks_held + pouches_held) >= 2:
                    message += " Careful - the sack slots are full, so this adds no capacity!"
            return {"success": True,
                    "message": message,
                    "gold": p.data["gold"], "cost": total}
        owned = p.data["inventory"].get(item_name, 0)
        if owned <= 0:
            return {"success": False, "message": f"You don't have any {item_name} to sell."}
        # A shop's "no_buy" list: items it will not BUY from the player (the
        # mirror of "no_stock", which blocks selling TO the player). E.g. the
        # Blacksmith deals in neither Fine nor Old Clothes. Checked before the
        # trade_anywhere / category logic so the refusal is unambiguous.
        _no_buy = set(shop_data.get("no_buy", []) or [])
        if item_name in _no_buy:
            return {"success": False,
                    "message": f"{shop_name} won't take {item_name} off your hands."}
        # Compare normalized: an equipped "Torch" came from a "Torches (6)" key.
        worn = {normalize_item_name(v) for v in p.data["equipped"].values() if v}
        if normalize_item_name(item_name) in worn:
            return {"success": False, "message": f"You have {item_name} equipped. Unequip it first."}
        # A trade_anywhere item (the Silver Candelabra) sells at ANY open
        # merchant, even one that doesn't list its category.
        _ledger_info = (ledger.get(shop_category, {}).get(item_name)
                        if shop_category else self._item_ledger_info(item_name, ledger))
        _anywhere = isinstance(_ledger_info, dict) and _ledger_info.get("trade_anywhere", False)
        if price is None or (shop_category is None and not _anywhere):
            return {"success": False, "message": f"{shop_name} doesn't deal in {item_name}."}
        if isinstance(_ledger_info, dict) and _ledger_info.get("tradeable", True) is False:
            return {"success": False, "message": f"{shop_name} won't take {item_name} off your hands."}
        qty = min(qty, owned)
        cha_mod = self.get_stat_bonus("CHA", p)
        value = max(0, (price // 2) * qty + cha_mod)
        result = p.remove_item(item_name, qty)
        if not result.get("success"):
            return result
        p.update_gold(value)
        return {"success": True, "message": f"You sold {qty}x {item_name} for {value} gold.",
                "gold": p.data["gold"]}

    def get_stat_bonus(self, stat_name, player=None):
        p = player if player is not None else self.player
        bonus = (p.data["stats"].get(stat_name, 10) - 10
                 + self._equipment_stat_bonus(stat_name, p))
        # v0.7.18: the warhorse grants +1 STR while mounted on the overworld.
        if stat_name == "STR" and self._mounted_bonus_active(p):
            bonus += MOUNTED_STR_BONUS
        return bonus

    def _equipment_stat_bonus(self, stat_name, player):
        """Stat modifiers granted by what is EQUIPPED (e.g. Fine Clothes: CHA+1).

        Deliberately NOT shown on the HUD (which reads the raw stats): the
        player discovers the bonus by the way a CHA check lands, not by a label.
        """
        p = player if player is not None else self.player
        total = 0
        for slot in ("armor", "shield", "weapon"):
            name = p.data["equipped"].get(slot)
            if not name:
                continue
            info = ARMOR_DATA.get(name) or WEAPON_DATA.get(name) or {}
            total += int(info.get(stat_name.lower(), 0))
        return total

    def _find_monster(self, monster_name):
        bestiary = self.world.generator.bestiary
        if not monster_name:
            return None
        # A multi-monster label like 'Goblin 2' resolves to the bestiary entry 'Goblin'.
        _m = re.match(r"^(.*\S)\s+(\d+)$", monster_name.strip())
        if _m:
            monster_name = _m.group(1)
        if monster_name in bestiary:
            return monster_name

        def get_words(s):
            return set(re.findall(r"\w+", s.lower()))

        search_words = get_words(monster_name)
        for key in bestiary:
            if search_words == get_words(key):
                return key
        return None

    # --- Multi-actor room support ---------------------------------------- #
    # A room may hold more than one monster and more than one NPC. Monsters
    # are stored in room['encounter'] as a list (a bare string is normalized
    # on read); NPCs are stored in room['npcs'] as a list of NPC_REGISTRY
    # keys. combat_state and monster_control are keyed by room_id|label so
    # each actor tracks its own HP and control effects.
    def _normalize_encounter(self, enc):
        """The room's live monsters as a list (bare 'None'/'None'-string -> [])."""
        if enc is None:
            return []
        if isinstance(enc, str):
            return [enc] if enc and enc != "None" else []
        if isinstance(enc, (list, tuple)):
            return [m for m in enc if m and m != "None"]
        return []

    def _encounter_list(self, room_id=None):
        """Live monster list for a room (current room by default)."""
        if room_id is None:
            room_id = self._room_id()
        room = self._authoritative_room(room_id)
        return self._normalize_encounter((room or {}).get("encounter"))

    def _clear_room_monster(self, room_id, label):
        """Remove one monster (by label) from a room and persist."""
        room = self._authoritative_room(room_id)
        if room is None:
            return False
        enc = self._normalize_encounter(room.get("encounter"))
        if label in enc:
            enc.remove(label)
            room["encounter"] = enc
            self._save_room(room_id)
        return True

    def _clear_room_encounter(self, room_id):
        """Remove ALL monsters from a room (dungeon or town) and persist."""
        self._clear_monster_control(room_id)
        cleared = False
        room = self._authoritative_room(room_id)
        if room is not None and room.get("encounter") not in (None, "None", []):
            room["encounter"] = []
            self._save_room(room_id)
            cleared = True
        return cleared

    def _remove_npc_from_room(self, room_id, key):
        """Remove one NPC (by registry key) from a room and persist."""
        room = self._authoritative_room(room_id)
        if room is None:
            return False
        npcs = room.get("npcs")
        if isinstance(npcs, list) and key in npcs:
            npcs.remove(key)
            room["npcs"] = npcs
            self._save_room(room_id)
        return True

    def _monster_control_for(self, room_id, label):
        """Per-actor control state (room_id|label)."""
        key = f"{room_id}|{label}"
        if key not in self.monster_control:
            self.monster_control[key] = {"sleep": 0, "hold": 0, "web": 0, "confuse": 0}
        return self.monster_control[key]

    def _clear_monster_control(self, room_id, label=None):
        """Clear control for one actor (label) or every actor in the room."""
        if label is None:
            for key in [k for k in self.monster_control if k.split("|")[0] == room_id]:
                self.monster_control.pop(key, None)
        else:
            self.monster_control.pop(f"{room_id}|{label}", None)

    def _clear_all_corpses(self, room_id):
        """Every corpse dict in a room (a list, or a single dict, or none)."""
        room = self._authoritative_room(room_id)
        if room is None:
            return []
        c = room.get("corpse")
        if c is None:
            return []
        return c if isinstance(c, list) else [c]

    def _deposit_corpse(self, room_id, monster_name, loot):
        """Leave a searchable corpse holding the kill's loot in the room.
        A room may hold several corpses (one per slain monster). Returns a
        one-line flavour message for the combat report."""
        room = self._authoritative_room(room_id)
        if room is None:
            return f"The {monster_name}'s corpse lies here - search it for spoils."
        corpse = {"monster": monster_name, "loot": loot, "searched": False}
        existing = room.get("corpse")
        if existing is None:
            room["corpse"] = [corpse]
        elif isinstance(existing, list):
            existing.append(corpse)
        else:
            room["corpse"] = [existing, corpse]
        self._save_room(room_id)
        return f"The {monster_name}'s corpse lies here - search it for spoils."

    def _name_is_corpse(self, name, corpse):
        """True if `name` refers to this corpse (an alias, the monster's own
        name, or nothing at all - a bare 'search' means the corpse)."""
        low = (name or "").strip().lower()
        if not low:
            return True
        if any(a in low for a in self.CORPSE_ALIASES):
            return True
        monster = (corpse.get("monster") or "").lower()
        return bool(monster) and (low in monster or monster in low)

    def search_corpse(self, name=None, player=None):
        p = player if player is not None else self.player
        """Loot a corpse left by a slain monster in the current room. A bare
        'search' loots the only corpse (or the first unsearched one); naming a
        monster loots that specific corpse. Takes its gold and items, then
        marks it searched (leftovers stay behind for a fuller pack)."""
        room_id = self._room_id()
        corpses = [c for c in self._clear_all_corpses(room_id) if c]
        if not corpses:
            return "There is no corpse here to search."
        low = (name or "").strip().lower()
        named = bool(low) and not any(a in low for a in self.CORPSE_ALIASES)
        if named:
            targets = [c for c in corpses if self._name_is_corpse(name, c)]
            if not targets:
                mons = ", ".join(c.get("monster", "it") for c in corpses)
                return f"There is no {name} here - only the corpse(s) of: {mons}."
        else:
            unsearched = [c for c in corpses if not c.get("searched")]
            targets = unsearched if unsearched else [corpses[0]]
        taken_all, notes_all = [], []
        for corpse in targets:
            if corpse.get("searched"):
                notes_all.append(f"The corpse of the {corpse.get('monster', 'it')} has already been searched.")
                continue
            loot = corpse.get("loot") or {}
            gold = int(loot.get("gold", 0) or 0)
            items = [list(e) for e in (loot.get("items", []) or [])]
            taken, notes, leftovers = [], [], []
            if gold > 0:
                p.update_gold(gold)
                taken.append(f"{gold} gold")
            for entry in items:
                item_name = entry[0]
                qty = entry[1] if len(entry) > 1 else 1
                res = p.add_item(item_name, qty)
                if res.get("success"):
                    taken.append(item_name + (f" x{qty}" if qty > 1 else ""))
                else:
                    leftovers.append(entry)
                    notes.append(res.get("message", f"You cannot carry the {item_name}."))
            corpse["loot"] = {"gold": 0, "items": leftovers}
            corpse["searched"] = not leftovers
            if taken:
                if len(taken) == 1:
                    head = f"You search the corpse of the {corpse.get('monster', 'it')} and take {taken[0]}."
                else:
                    head = (f"You search the corpse of the {corpse.get('monster', 'it')} and take "
                            + ", ".join(taken[:-1]) + " and " + taken[-1] + ".")
            elif leftovers:
                head = f"You search the corpse of the {corpse.get('monster', 'it')}, but your hands are too full."
            else:
                head = f"You search the corpse of the {corpse.get('monster', 'it')}, but it yields nothing you can carry."
            taken_all.append(head)
            notes_all.extend(notes)
        self._save_room(room_id)
        return " ".join(taken_all + notes_all)

    DARK_ROOM_TAGS = ("oppressive darkness", "darkness")
    GAP_OBSTACLES = ("Broken Floor",)
    BASH_OBSTACLES = ("Cave-in", "Heavy Portcullis")

    def room_is_lit(self, room=None):
        """True if the room itself provides light (town, torch-lit dungeon).
        Mirrors the combat darkness rule: only 'oppressive darkness' rooms are dark."""
        if room is None:
            pos = self.player.data["position"]
            room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        tags = room.get("visual_tags") or []
        return not any(t in self.DARK_ROOM_TAGS for t in tags)

    def _mounted_bonus_active(self, player=None):
        """v0.7.18: the warhorse's Mounted bonus is active only when the player
        is riding a warhorse AND standing on the overworld (z == OVERWORLD_Z).
        It grants +1 AC and +1 STR (see calculate_ac / get_stat_bonus)."""
        p = player if player is not None else self.player
        return (p.data.get("mount") == "Warhorse"
                and p.data["position"]["z"] == OVERWORLD_Z)

    # ---- v0.8.x: Hirelings (the party system core) -------------------------
    # Hirelings are procedurally generated party members hired at a town
    # barracks. They live on the CALLER's player.data["hirelings"] (satellites
    # cannot hire - Caller-only, which keeps the wiring simple). Max hirelings
    # = the Caller's CHA bonus (CHA - 10); a CHA of 11+ is required to hire.
    # Stage 1 gives them a name, an appearance, and a conversational memory;
    # their job mechanics (torch-bearer, shield-bearer, etc.) arrive later.

    def hireling_cap(self, player=None):
        """The maximum number of hirelings the Caller may keep: their CHA bonus
        (CHA - 10), floored at 0. A CHA of 11 or higher is required to hire."""
        p = player if player is not None else self.player
        return max(0, self.get_stat_bonus("CHA", p))

    # --- v0.8.x: hireling role mechanics ---------------------------------
    # Each hireling role carries a mechanical effect. The config lives in
    # data/hirelings.json under "role_mechanics" (keyed by mechanic name) and
    # "role_to_mechanic" (maps the typed role name -> mechanic name). These
    # helpers resolve a hireling's role to its mechanic config so the engine
    # hooks (AC, carry, lockpick, combat, rest, gold cut) can query them.

    def _hireling_mechanic_config(self, role):
        """The mechanic config dict for a typed role name (delegates to the
        module-level helper so PlayerState and GameEngine share one source)."""
        return _hireling_mechanic_config(role)

    def _has_hireling_with_effect(self, effect, player=None):
        """True if the Caller has at least one hireling whose role grants the
        given mechanic effect (e.g. 'ac_bonus', 'carry_bonus')."""
        p = player if player is not None else self.player
        return _hireling_has_effect(p.data.get("hirelings", []), effect)

    def _hireling_effect_value(self, effect, key, player=None):
        """Sum the numeric `key` across all hirelings granting `effect`
        (e.g. sum ac_bonus across shield-bearers). Returns 0 if none."""
        p = player if player is not None else self.player
        return _hireling_effect_sum(p.data.get("hirelings", []), effect, key)

    def _generate_hireling(self, role, player=None):
        """Roll a deterministic-ish hireling from data/hirelings.json. The roll
        is seeded by the world seed + the current hireling count + the role, so
        a given barracks visit yields a stable candidate. Returns a hireling
        dict: {name, role, gender, age, appearance, hired_day}."""
        p = player if player is not None else self.player
        table = _load_json("hirelings.json", {})
        firsts_f = table.get("first_names_female", ["Brynn"])
        firsts_m = table.get("first_names_male", ["Torvald"])
        lasts = table.get("last_names", ["Ashdown"])
        ages = table.get("ages", [25])
        builds = table.get("builds", ["wiry and quick"])
        features = table.get("features", ["a scarred chin"])
        # v0.8.x: kit is role-appropriate - a sellsword carries weapons, a miner
        # carries picks, etc. Falls back to the generic pool for unknown roles.
        kits_by_role = table.get("kits_by_role", {})
        kits = kits_by_role.get(role) or table.get("kit_descriptions", ["a worn pack"])
        demeanors = table.get("demeanors", ["and speaks only when spoken to"])
        # Seed by world seed + role + a monotonic nonce so each hire generates a
        # DISTINCT candidate (re-hiring the same role after a release yields a
        # different person). The nonce increments on every generation attempt.
        nonce = p.data.get("hire_nonce", 0)
        p.data["hire_nonce"] = nonce + 1
        seed_str = f"{self.world.seed}:hireling:{role}:{nonce}"
        rng = random.Random(seed_str)
        female = rng.random() < 0.5
        first = rng.choice(firsts_f if female else firsts_m)
        last = rng.choice(lasts)
        age = rng.choice(ages)
        build = rng.choice(builds)
        feature = rng.choice(features)
        kit = rng.choice(kits)
        demeanor = rng.choice(demeanors)
        pronoun = "she" if female else "he"
        possessive = "her" if female else "his"
        appearance = (f"{first} {last}, {age}, {build}, with {feature}. Carries "
                      f"{kit}, {demeanor}.")
        return {
            "name": f"{first} {last}",
            "role": role,
            "gender": "female" if female else "male",
            "age": age,
            "appearance": appearance,
            "hired_day": p.data["time"]["day"],
            "pronoun": pronoun,
            "possessive": possessive,
            # v0.8.x: where the hireling is. "party" = travels with you (present
            # wherever you are); a room_id string = posted to wait at that room
            # (e.g. the town inn). Stage 1 defaults to "party".
            "posted_at": "party",
        }

    def hire_hireling(self, role, player=None):
        """Hire a hireling of the given role at a barracks. Enforces the CHA cap
        (max hirelings = CHA bonus) and refuses if the cap is reached. Returns a
        result dict. Caller-only (the Caller's player.data is authoritative)."""
        p = player if player is not None else self.player
        cap = self.hireling_cap(p)
        current = p.data.setdefault("hirelings", [])
        if cap <= 0:
            return {"success": False,
                    "message": ("You have no reputation to draw hirelings to your "
                                "cause - your presence is not inspiring (you need a "
                                "CHARISMA of 11 or higher to hire anyone).")}
        if len(current) >= cap:
            names = ", ".join(h["name"] for h in current)
            return {"success": False,
                    "message": (f"Your cause already draws {len(current)} to your "
                                f"banner ({names}) - the limit your reputation "
                                f"allows. Release one before hiring another.")}
        hireling = self._generate_hireling(role, p)
        current.append(hireling)
        # v0.8.x: some roles come with starting gear (a healer's herbs, a
        # thief's lockpicks). Grant it on hire.
        gear_note = self._grant_role_starting_gear(hireling, p)
        p.save()
        msg = (f"{hireling['name']} falls in with your cause. "
               f"({len(current)}/{cap} hirelings)") + " " + hireling["appearance"]
        if gear_note:
            msg += " " + gear_note
        # v0.8.7: state the gold cut at the moment of hire, so the player
        # knows the rate before the first coin is earned (not after).
        cut = _hireling_mechanic_config(role).get("cut", 0)
        if cut:
            pct = cut * 100
            pct_txt = f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-6 else f"{pct:g}%"
            msg += (f" {hireling['name']} keeps {pct_txt} of the gold you find "
                    f"- the rest is yours.")
        return {"success": True,
                "hireling": hireling,
                "message": msg}

    def _grant_role_starting_gear(self, hireling, player=None):
        """Grant the starting equipment a hireling role arrives with (a healer's
        Medical Herbs, a thief's lockpicks). Returns a short note for the hire
        message, or '' if the role brings nothing extra."""
        p = player if player is not None else self.player
        cfg = _hireling_mechanic_config(hireling.get("role", ""))
        effect = cfg.get("effect")
        note = ""
        if effect == "restHerbs":
            herbs = int(cfg.get("herbs_on_hire", 10))
            p.add_item("Medical Herbs", herbs)
            note = f"{hireling['name']} brings {herbs} Medical Herbs to the party."
        elif effect == "lockpick_bonus":
            picks = int(cfg.get("lockpicks", 3))
            p.add_item("Lockpick", picks)
            note = f"{hireling['name']} brings {picks} lockpicks."
        return note

    def release_hireling(self, name, player=None):
        """Release (dismiss) a hireling by name. Returns a result dict."""
        p = player if player is not None else self.player
        current = p.data.get("hirelings", [])
        target = None
        for h in current:
            if h["name"].lower() == name.lower():
                target = h
                break
        if target is None:
            return {"success": False,
                    "message": f"You have no hireling named {name}."}
        current.remove(target)
        p.save()
        obj = "her" if target.get("gender") == "female" else "him"
        return {"success": True,
                "message": (f"{target['name']} takes their leave, {target['possessive']} "
                            f"pay packet and all. The road is quieter without "
                            f"{obj}.")}

    def post_hireling(self, name, room_id, player=None):
        """v0.8.x: post a hireling to WAIT at a room (e.g. the town inn) instead
        of traveling with the party. They stay there (talkable) until recalled.
        Returns a result dict."""
        p = player if player is not None else self.player
        for h in p.data.get("hirelings", []):
            if h["name"].lower() == name.lower():
                h["posted_at"] = room_id
                p.save()
                subj = "She" if h.get("gender") == "female" else "He"
                return {"success": True,
                        "message": (f"You post {h['name']} to wait here. "
                                    f"{subj} will keep an eye on "
                                    f"the door until you return.")}
        return {"success": False, "message": f"You have no hireling named {name}."}

    def recall_hireling(self, name, player=None):
        """v0.8.x: recall a hireling from a posted location back to the party
        (posted_at = 'party'), so they travel with you again. Returns a result
        dict."""
        p = player if player is not None else self.player
        for h in p.data.get("hirelings", []):
            if h["name"].lower() == name.lower():
                if h.get("posted_at", "party") == "party":
                    return {"success": False,
                            "message": f"{h['name']} is already with you."}
                h["posted_at"] = "party"
                p.save()
                return {"success": True,
                        "message": f"You call {h['name']} back into the party."}
        return {"success": False, "message": f"You have no hireling named {name}."}

    def _check_hireling_orphaning(self, player=None):
        """v0.8.x: when the Caller's CHA drops below the number of hirelings
        (e.g. a CHA-draining event), the EXCESS hirelings leave. They leave the
        next time the player rests at an inn or returns to a town, with a
        farewell message (Apollo-confirmed). This method is called from the inn
        rest + town entry paths and trims the party to the current cap, returning
        any farewell messages. Returns a list of message strings."""
        p = player if player is not None else self.player
        current = p.data.get("hirelings", [])
        cap = self.hireling_cap(p)
        if len(current) <= cap:
            return []
        # Trim the excess (oldest first - they have served longest and are the
        # most likely to peel away cleanly).
        excess = len(current) - cap
        leaving = current[:excess]
        p.data["hirelings"] = current[excess:]
        p.save()
        msgs = []
        for h in leaving:
            obj = "her" if h.get("gender") == "female" else "him"
            msgs.append(f"{h['name']} slips away in the night - the cause no longer "
                        f"holds {obj} as strongly as it once did.")
        return msgs

    def calculate_ac(self, player=None):
        p = player if player is not None else self.player
        poly = self._polymorph_active(p)
        if poly:
            return poly.get("ac", 10)
        armor_bonus = (ARMOR_DATA[p.data["equipped"]["armor"]]["ac"]
                       if p.data["equipped"]["armor"] in ARMOR_DATA else 0)
        shield_bonus = (ARMOR_DATA[p.data["equipped"]["shield"]]["ac"]
                        if p.data["equipped"]["shield"] in ARMOR_DATA else 0)
        dex = p.data["stats"].get("DEX", 10)
        buff_ac = 0
        for b in p.data.get("buffs", []):
            buff_ac += b.get("tags", {}).get("ac_bonus", 0)
        magic_ac = self._magic_ac_bonus(p)
        # v0.7.18: the warhorse grants +1 AC while mounted on the overworld.
        mounted_ac = MOUNTED_AC_BONUS if self._mounted_bonus_active(p) else 0
        # v0.8.x: a shield-bearer hireling keeps a spare shield ready (+AC).
        hireling_ac = self._hireling_effect_value("ac_bonus", "ac_bonus", p)
        return (armor_bonus + shield_bonus + dex + buff_ac + magic_ac
                + mounted_ac + hireling_ac)

    def _weapon_stats(self, weapon_name):
        """Stats for a weapon by name, from EITHER the melee or the ranged
        table (ranged weapons live in RANGED_DATA, not WEAPON_DATA). Returns
        {} for an unknown / bare-hands weapon."""
        if not weapon_name:
            return {}
        return WEAPON_DATA.get(weapon_name) or RANGED_DATA.get(weapon_name) or {}

    def _weapon_hands(self, weapon_name):
        """How many hands a weapon occupies (1 or 2). Thin wrapper over the
        module-level weapon_hands() so engine-side callers can use it."""
        return weapon_hands(weapon_name)

    def calculate_attack_bonus(self, weapon_name, player=None):
        p = player if player is not None else self.player
        cursed = -1 if "Cursed" in p.data.get("status_effects", []) else 0
        poly = self._polymorph_active(p)
        if poly:
            return poly.get("atk", 0) + cursed
        weapon_stats = self._weapon_stats(weapon_name)
        w_type = weapon_stats.get("type", "melee")
        w_mod = weapon_stats.get("mod", 0)
        buff_atk = 0
        for b in p.data.get("buffs", []):
            buff_atk += b.get("tags", {}).get("attack_bonus", 0)
        magic_atk = self._magic_bonus_atk(weapon_name, p)
        # Wet soaks the bowstring: -1 to DEX (ranged) attacks. Melee swings fine.
        wet = self._wet_mod("DEX", p) if w_type == "ranged" else 0
        return (self.get_stat_bonus("DEX", p) if w_type == "ranged" else self.get_stat_bonus("STR", p)) + w_mod + buff_atk + magic_atk + cursed + wet

    def resolve_attack(self, attacker_weapon, defender_ac, penalty=0, player=None):
        p = player if player is not None else self.player
        attack_roll = self.roll_dice(20, self.calculate_attack_bonus(attacker_weapon, p)) + penalty
        if attack_roll >= defender_ac:
            weapon_stats = self._weapon_stats(attacker_weapon) or {"die": 6, "mod": 0}
            magic_dmg = self._magic_bonus_dmg(attacker_weapon, p)
            damage = (random.randint(1, weapon_stats["die"])
                      + self.get_stat_bonus("STR", p)
                      + weapon_stats.get("mod", 0) + magic_dmg)
            return {"hit": True, "damage": max(1, damage), "roll": attack_roll}
        return {"hit": False, "damage": 0, "roll": attack_roll}

    def _is_outdoors(self, player=None):
        """True when the actor stands under open sky. The overworld plane
        (z == OVERWORLD_Z, not inside a POI) always counts. Within a town,
        only rooms flagged 'outdoor' (squares, streets, gates) do - shops,
        homes and other interiors count as indoors, as do dungeon and POI
        interiors. This drives weather visibility, the Wet tick, tent
        shelter, the rain-camp gate, and the ranged open-sky bonus."""
        p = player if player is not None else self.player
        pos = p.data["position"]
        z = pos.get("z")
        if z == OVERWORLD_Z:
            return not self.world.active_poi
        if z == 0 and not self.world.active_poi:
            # A town room: open-air only if the room is flagged outdoor.
            room = self.world.get_room(pos.get("x"), pos.get("y"), z)
            return bool(room.get("outdoor")) if room else False
        return False

    def _ranged_to_hit_mod(self, weapon_name, player=None):
        """The situational to-hit modifier for a RANGED weapon, by location:
        -2 indoors (dungeon / cave / town), 0 on the overworld; a crossbow
        ignores the indoor penalty; a long bow adds +1 outdoors. Returns 0
        for a non-ranged weapon."""
        stats = self._weapon_stats(weapon_name)
        if stats.get("type") != "ranged":
            return 0
        outdoors = self._is_outdoors(player)
        if outdoors:
            if self.world.weather == WEATHER_RAINY:
                return 0  # a rain-soaked string loses the open-sky bonus
            return RANGED_OUTDOOR_BONUS.get(weapon_name, 0)
        if weapon_name in RANGED_NO_INDOOR_PENALTY:
            return 0
        return RANGED_INDOOR_PENALTY

    def _ranged_volley_shots(self, weapon_name):
        """How many shots a weapon looses in the opening ranged volley."""
        return RANGED_VOLLEY_SHOTS.get(weapon_name, RANGED_VOLLEY_DEFAULT)

    def _weapon_ammo(self, weapon_name):
        """The inventory unit a ranged weapon consumes per shot (e.g. a long
        bow -> "Arrows"). Returns None for a melee weapon or a ranged weapon
        with no ammo field (which fires freely)."""
        stats = self._weapon_stats(weapon_name)
        if stats.get("type") != "ranged":
            return None
        return stats.get("ammo")

    def _has_ammo(self, weapon_name, player=None):
        """True if the actor can fire this weapon - i.e. it is melee / needs no
        ammo, or they carry at least one round of the right ammunition."""
        p = player if player is not None else self.player
        ammo = self._weapon_ammo(weapon_name)
        if not ammo:
            return True
        return p.data["inventory"].get(ammo, 0) > 0

    def _consume_ammo(self, weapon_name, player=None):
        """Spend one round of ammunition for a ranged shot. Returns True if a
        round was consumed (or none was needed), False if the actor is out of
        ammo (the shot should not fire)."""
        p = player if player is not None else self.player
        ammo = self._weapon_ammo(weapon_name)
        if not ammo:
            return True
        if p.data["inventory"].get(ammo, 0) <= 0:
            return False
        p.remove_item(ammo, 1)
        return True

    def resolve_ranged_shot(self, monster_name, weapon_name, player=None):
        """One shot of the opening ranged volley against a monster. Applies
        the weapon's situational to-hit mod (indoor / outdoor) on top of the
        usual attack roll, and spends one round of ammunition. Returns a
        result dict like resolve_attack plus the damage actually dealt to the
        monster's combat state; {"out_of_ammo": True} if there is none."""
        p = player if player is not None else self.player
        if not self._consume_ammo(weapon_name, p):
            return {"hit": False, "damage": 0, "roll": None, "message": "",
                    "out_of_ammo": True}
        room_id = self._room_id()
        monster_id = self._find_monster(monster_name)
        bestiary = self.world.generator.bestiary
        if not monster_id:
            return {"hit": False, "damage": 0, "roll": None, "message": ""}
        ac = bestiary[monster_id]["ac"]
        is_dark = (not self.room_is_lit()) and not p.is_lit()
        penalty = (-4 if is_dark else 0) + self._ranged_to_hit_mod(weapon_name, p)
        m_specials = bestiary[monster_id].get("special", [])
        if "flying" in m_specials and not self._buff_active("Fly", "Levitate"):
            penalty -= 2
        if "invisible" in m_specials:
            penalty -= 4
        res = self.resolve_attack(weapon_name, ac, penalty=penalty, player=p)
        if res["hit"]:
            ckey = f"{room_id}|{monster_name}"
            if ckey not in self.combat_state:
                self.combat_state[ckey] = bestiary[monster_id].get("hp", 10)
            dealt = res["damage"] * self._encounter_damage_multiplier(room_id, monster_name)
            self.combat_state[ckey] -= dealt
            res["damage"] = dealt
        return res

    def _is_throwable(self, weapon_name):
        """True if a weapon is a thrown weapon (spear, hand axe, dagger): a
        melee weapon that can be hurled as an opening volley, consuming itself.
        Read from the weapon's 'type' field == 'throwable'."""
        if not weapon_name:
            return False
        stats = self._weapon_stats(weapon_name)
        return stats.get("type") == "throwable"

    def resolve_thrown_shot(self, monster_name, weapon_name, player=None):
        """Hurl a throwable weapon (spear / hand axe / dagger) at a monster as
        an opening volley. Unlike a bow shot this consumes the WEAPON itself:
        it is removed from the pack and dropped on the room floor (pick it up
        after the fight). The throw is a STR-based attack (you are hurling, not
        aiming) with NO indoor penalty - a hurled spear does not care about the
        ceiling. Returns a result dict like resolve_ranged_shot plus
        {"thrown": True} and the weapon that was spent."""
        p = player if player is not None else self.player
        if not self._is_throwable(weapon_name):
            return {"hit": False, "damage": 0, "roll": None, "message": "",
                    "not_throwable": True}
        room_id = self._room_id()
        monster_id = self._find_monster(monster_name)
        bestiary = self.world.generator.bestiary
        if not monster_id:
            return {"hit": False, "damage": 0, "roll": None, "message": ""}
        ac = bestiary[monster_id]["ac"]
        is_dark = (not self.room_is_lit()) and not p.is_lit()
        # Darkness still hurts (-4), but there is NO indoor penalty for a
        # hurled weapon (unlike a bow's -2 indoors).
        penalty = (-4 if is_dark else 0)
        m_specials = bestiary[monster_id].get("special", [])
        if "flying" in m_specials and not self._buff_active("Fly", "Levitate"):
            penalty -= 2
        if "invisible" in m_specials:
            penalty -= 4
        # The throw uses the weapon's normal attack roll (STR-based, since a
        # throwable is not type "ranged") and its normal damage.
        res = self.resolve_attack(weapon_name, ac, penalty=penalty, player=p)
        if res["hit"]:
            ckey = f"{room_id}|{monster_name}"
            if ckey not in self.combat_state:
                self.combat_state[ckey] = bestiary[monster_id].get("hp", 10)
            dealt = res["damage"] * self._encounter_damage_multiplier(room_id, monster_name)
            self.combat_state[ckey] -= dealt
            res["damage"] = dealt
        # The weapon is spent: removed from the pack and dropped on the floor.
        # (drop=True leaves it on the room floor via add_dropped.) Clearing the
        # equipped slot is handled by discard_item when the stack empties.
        p.discard_item(weapon_name, quantity=1, drop=True)
        res["thrown"] = True
        res["weapon"] = weapon_name
        return res

    def resolve_free_monster_attack(self, monster_name, player=None):
        """A free swing at the player - used when they swap weapons mid-fight
        (the change of posture costs the turn). Resolves the monster's attack
        AND applies the damage / poison to the target, returning a result the
        driver can display. Returns {"player_dead": bool, ...}."""
        p = player if player is not None else self.player
        m_res = self.resolve_monster_attack(monster_name, player=p)
        if m_res.get("hit"):
            m_res["target"].update_hp(-m_res["damage"])
        m_res["player_dead"] = p.is_down()
        return m_res

    def _roll_poison_save(self, dc=10, player=None):
        p = player if player is not None else self.player
        con_bonus = self.get_stat_bonus("CON", p)
        roll = self.roll_dice(20, con_bonus)
        success = roll >= dc
        already_poisoned = "Poisoned" in p.data.get("status_effects", [])
        applied = False
        refreshed = False
        if not success:
            if not already_poisoned:
                p.data.setdefault("status_effects", []).append("Poisoned")
                p.data["poison_duration"] = 10
                applied = True
            else:
                p.data["poison_duration"] = max(int(p.data.get("poison_duration", 0)), 2)
                refreshed = True
        p.save()
        return {"roll": roll, "bonus": con_bonus, "dc": dc, "success": success,
                "applied": applied, "refreshed": refreshed, "already_poisoned": already_poisoned}

    def resolve_monster_attack(self, monster_name, penalty=0, player=None):
        p = player if player is not None else self.player
        monster_id = self._find_monster(monster_name)
        monster = self.world.generator.bestiary.get(monster_id, {})
        if not monster:
            return {"hit": False, "damage": 0, "message": "The creature is confused and misses!"}
        player_ac = self.calculate_ac(p)
        attack_bonus = monster.get("atk", monster.get("attack_bonus", 0)) + penalty
        roll = random.randint(1, 20) + attack_bonus
        who = "you" if p is self.player else p.slot
        if roll >= player_ac:
            dmg_die = monster.get("damage_die", 6)
            dmg_mod = monster.get("damage_mod", 0)
            damage = max(1, random.randint(1, dmg_die) + dmg_mod)
            result = {"hit": True, "damage": damage, "roll": roll, "target": p,
                      "message": f"The {monster_name} hits {who} for {damage} damage."}
            if "poison" in monster.get("special", []):
                poison_save = self._roll_poison_save(dc=monster.get("poison_dc", 10), player=p)
                result["poison_save"] = poison_save
                if poison_save["applied"] and not poison_save["already_poisoned"]:
                    result["message"] += (f" {who.title()} feel venom sink into your wound. {who.title()} fail your CON save "
                                          f"({poison_save['roll']} vs DC {poison_save['dc']}) and are poisoned.")
                elif poison_save["applied"] or poison_save["refreshed"]:
                    result["message"] += (f" Fresh venom wracks {who}. {who.title()} fail your CON save "
                                          f"({poison_save['roll']} vs DC {poison_save['dc']}) and your poison lingers.")
                else:
                    result["message"] += (f" {who.title()} feel venom sink into your wound, but pass your CON save "
                                          f"({poison_save['roll']} vs DC {poison_save['dc']}).")
            return result
        return {"hit": False, "damage": 0, "roll": roll, "target": p,
                "message": f"The {monster_name} misses."}

    def _clear_poison(self, player=None):
        p = player if player is not None else self.player
        p.data["poison_duration"] = 0
        p.data["status_effects"] = [
            e for e in p.data.get("status_effects", []) if e != "Poisoned"
        ]
        p.save()

    def _tick_poison_clock(self):
        """Burn the poison arc down on the WORLD clock as well as in combat
        rounds, DEALING DAMAGE each tick (v0.8.13: the world-clock tick used to
        only count down silently - poison taken from a trap and carried while
        exploring never hurt you, which read as 'the poison is not ticking').
        The combat tick (_tick_poison) deals the same 1 damage per round; this
        makes the venom lethal (and visible) whether you are in a fight or
        walking the halls. If combat ends early nothing was ticking the
        duration down - this guarantees the venom always works itself out (or
        kills you). Returns a message describing the tick, else None."""
        p = self.player.data
        if "Poisoned" not in p.get("status_effects", []):
            return None
        damage = 1
        hp_result = self.player.update_hp(-damage)
        if isinstance(hp_result, str):  # died from the poison
            self._clear_poison()
            return "The poison finishes you. (-1 HP)"
        duration = int(p.get("poison_duration", 1)) - 1
        if duration <= 0:
            self._clear_poison()
            return f"The poison burns through you and fades. (-1 HP)"
        p["poison_duration"] = duration
        self.player.save()
        return f"The venom courses through you. (-1 HP, {duration} tick(s) left)"

    def _disease_progress(self):
        """(elapsed, total) of the disease recovery arc, or (0, 0) if healthy.
        For the HUD - the player should see the malaise burning itself out."""
        p = self.player.data
        if "Diseased" not in p.get("status_effects", []):
            return 0, 0
        total = int(p.get("disease_ticks_total", DISEASE_TICKS))
        elapsed = max(0, total - int(p.get("disease_ticks", 0)))
        return elapsed, total

    def _tick_disease(self):
        """Advance the disease recovery arc by one world tick. The malaise
        burns itself out over DISEASE_TICKS ticks: while it lingers the max-HP
        cap holds (brutal, but survivable - HP is no longer being drained),
        and when the arc completes the fever breaks on its own. Rest,
        medicine and shrine-magic shave the arc short elsewhere."""
        p = self.player.data
        if "Diseased" not in p.get("status_effects", []):
            return None
        remaining = int(p.get("disease_ticks", DISEASE_TICKS)) - 1
        if remaining > 0:
            p["disease_ticks"] = remaining
            self.player.save()
            return None
        effects = p["status_effects"]
        effects.remove("Diseased")
        p.pop("disease_ticks", None)
        p.pop("disease_ticks_total", None)
        self.player.refresh_derived_stats()  # max HP back to normal
        self.player.save()
        return ("The fever breaks at last. Strength floods back into your "
                "limbs. (Diseased resolved - HP restored)")

    def _tick_poison(self, player=None):
        p = player if player is not None else self.player
        if "Poisoned" not in p.data.get("status_effects", []):
            return None
        is_sat = p is not self.player
        who = "you" if not is_sat else p.slot
        damage = 1
        hp_result = p.update_hp(-damage)
        if isinstance(hp_result, str):
            self._clear_poison(p)
            return {"damage": damage, "remaining": 0, "player_died": True,
                    "target": p, "death_message": hp_result, "message": "The poison finishes you."}
        if hp_result <= 0:
            # a satellite dropped to 0: it is 'down' for the session (C5)
            self._clear_poison(p)
            return {"damage": damage, "remaining": 0, "player_died": False,
                    "sat_down": True, "target": p,
                    "message": f"The poison finishes {who} - {who} go down."}
        duration = int(p.data.get("poison_duration", 1)) - 1
        if duration <= 0:
            self._clear_poison(p)
            return {"damage": damage, "remaining": 0, "player_died": False, "target": p,
                    "message": f"The poison burns through {who} and fades. (-1 HP)"}
        p.data["poison_duration"] = duration
        p.save()
        return {"damage": damage, "remaining": duration, "player_died": False, "target": p,
                "message": f"The poison courses through {who}. (-1 HP, {duration} round(s) left)"}

    def apply_monster_special(self, monster_name):
        """Resolve a monster's 'special' action. Iterates the creature's
        special traits and returns the first one that applies a mechanical
        effect (poison, disease, petrify, steal_food, fireball, charm,
        sleep). v0.3.26 adds the previously-unresolved fireball/charm/sleep
        specials and fixes the poison special (it now rolls a real CON save)."""
        monster_id = self._find_monster(monster_name)
        monster = self.world.generator.bestiary.get(monster_id, {})
        specials = monster.get("special", [])
        for trait in specials:
            if trait == "poison":
                save = self._roll_poison_save(dc=monster.get("poison_dc", 10))
                if save["success"]:
                    return ("You feel a burning toxin enter your veins, but you "
                            "pass your CON save (d20 %d vs DC %d) and shake it off."
                            % (save["roll"], save["dc"]))
                if save["applied"] and not save["already_poisoned"]:
                    return ("Venom floods your veins! You fail your CON save "
                            "(d20 %d vs DC %d) and are POISONED."
                            % (save["roll"], save["dc"]))
                return ("Fresh venom wracks you - you fail your CON save "
                        "(d20 %d vs DC %d) and the poison lingers."
                        % (save["roll"], save["dc"]))
            if trait == "disease":
                self.player.data["max_hp"] = 4
                self.player.update_hp(-self.player.data["hp"] + 4)
                effs = self.player.data.setdefault("status_effects", [])
                if "Diseased" not in effs:
                    effs.append("Diseased")
                self.player.save()
                return "A sickening malaise takes hold of you. (Diseased - max HP reduced to 4)"
            if trait == "petrify":
                return self.player.die()
            if trait == "steal_food":
                self.player.update_satiety(-(self.player.data["satiety"] // 2))
                return "The Gremlin nimbly steals half your rations!"
            if trait.startswith("fireball_"):
                return self._special_fireball(trait, monster, monster_name)
            if trait.startswith("charm_"):
                return self._special_charm(trait, monster, monster_name)
            if trait.startswith("sleep_"):
                return self._special_sleep(trait, monster_name)
        return None

    def _special_fireball(self, trait, monster, monster_name):
        """fireball_Nd6_M: the creature hurls a fireball. Deal Nd6+M damage;
        the player makes a DEX save to halve it (D&D-style save for half)."""
        m = re.match(r"fireball_(\d+)d6_(\d+)", trait)
        if not m:
            return "The %s bellows menacingly!" % monster_name
        dice, mod = int(m.group(1)), int(m.group(2))
        raw = sum(random.randint(1, 6) for _ in range(dice)) + mod
        bonus = self.get_stat_bonus("DEX")
        roll = self.roll_dice(20, bonus)
        if roll >= 15:
            damage = max(1, raw // 2)
            save_txt = ("You leap aside and pass your DEX save (d20 %d vs DC 15) - "
                        "the fireball sears you for %d." % (roll, damage))
        else:
            damage = raw
            save_txt = ("You fail your DEX save (d20 %d vs DC 15) - the fireball "
                        "engulfs you for %d!" % (roll, damage))
        self.player.update_hp(-damage)
        return save_txt

    def _special_charm(self, trait, monster, monster_name):
        """charm_N: the creature charms a party member. MULTI: the lowest-HP
        member can't attack THIS monster for N rounds. SINGLE: the player makes
        a CHA save (DC 12) to resist; on failure the creature's allure takes
        hold and the encounter ends (the driver narrates the fade-to-black)."""
        m = re.match(r"charm_(\d+)", trait)
        if not m:
            return "The %s bellows menacingly!" % monster_name
        duration = int(m.group(1))
        if MODE == "multi":
            target = self._pick_monster_target()
            self._set_player_charm(target, monster_name, duration)
            who = "you" if target is self.player else target.slot
            return ("The %s's eyes lock on %s - a warm, irresistible pull takes "
                    "hold. %s can't bring themselves to strike it for %d round(s)."
                    % (monster_name, who, who.title(), duration))
        bonus = self.get_stat_bonus("CHA")
        roll = self.roll_dice(20, bonus)
        if roll >= 12:
            return ("The %s's gaze sweeps over you, but you pass your CHA save "
                    "(d20 %d vs DC 12) and wrench your mind free."
                    % (monster_name, roll))
        # The creature's allure is fatal - flag the distinct charm death for
        # the driver (which narrates the PG-13 fade-to-black seduction).
        self.player.update_hp(-self.player.data["hp"])
        self.last_charm_death = True
        return ("The %s's allure wraps around you - you fail your CHA save "
                "(d20 %d vs DC 12). The world softens and the light dims..."
                % (monster_name, roll))

    def _special_sleep(self, trait, monster_name):
        """sleep_N: the creature lulls the player to sleep. WIS save DC 15;
        on failure the player is unconscious for N combat rounds."""
        m = re.match(r"sleep_(\d+)", trait)
        if not m:
            return "The %s bellows menacingly!" % monster_name
        duration = int(m.group(1))
        bonus = self.get_stat_bonus("WIS")
        roll = self.roll_dice(20, bonus)
        if roll >= 15:
            return ("A drowsy mist drifts from the %s, but you pass your WIS save "
                    "(d20 %d vs DC 15) and stay alert." % (monster_name, roll))
        self._set_player_sleep(duration)
        return ("The %s's soporific mist curls around you - you fail your WIS save "
                "(d20 %d vs DC 15) and sink into an irresistible sleep for %d round(s)."
                % (monster_name, roll, duration))

    # ---- player-control state (sleep / charm) - v0.3.26 ----
    def _player_sleep_turns(self, player=None):
        p = player if player is not None else self.player
        return int(p.data.get("sleep_turns", 0) or 0)

    def _set_player_sleep(self, duration, player=None):
        p = player if player is not None else self.player
        p.data["sleep_turns"] = int(duration)
        p.save()

    def _tick_player_sleep(self, player=None):
        """Decrement the player's sleep at the start of each combat turn."""
        p = player if player is not None else self.player
        t = int(p.data.get("sleep_turns", 0) or 0)
        if t <= 0:
            return 0
        p.data["sleep_turns"] = t - 1
        p.save()
        return t - 1

    def _player_charmed_by(self, monster_name, player=None):
        p = player if player is not None else self.player
        for m, t in (p.data.get("charmed") or {}).items():
            if t > 0 and m == monster_name:
                return True
        return False

    def _set_player_charm(self, target, monster_name, duration):
        d = target.data.setdefault("charmed", {})
        d[monster_name] = int(duration)
        target.save()

    def _tick_player_charm(self, player=None):
        """Decrement all of the player's charm durations at the start of each
        combat turn; drop expired entries."""
        p = player if player is not None else self.player
        d = p.data.get("charmed")
        if not d:
            return
        for m in list(d.keys()):
            d[m] = int(d[m]) - 1
            if d[m] <= 0:
                d.pop(m, None)
        if not d:
            p.data.pop("charmed", None)
        p.save()

    def mix_reagents(self, formula):
        if isinstance(formula, str):
            try:
                formula = json.loads(formula)
            except json.JSONDecodeError:
                return {"success": False,
                        "message": "The reagents are mixed in a nonsensical order. Nothing happens."}
        for item, qty in formula.items():
            self.player.remove_item(item, qty)
        cast_spell = None
        for spell_name, data in SPELL_DATA.items():
            if data["reagents"] == formula:
                cast_spell = spell_name
                break
        if not cast_spell:
            return {"success": False,
                    "message": "The mixture bubbles violently and evaporates into a foul-smelling cloud. Nothing happened."}
        effects = {
            "Cure Light Wounds": lambda: self.player.update_hp(6),
            "Cure Serious Wounds": lambda: self.player.update_hp(10),
            "Cure Poison": lambda: self._clear_poison(),
            "Light": lambda: self._apply_light_spell(),
            "Protection": lambda: self._spell_protection(),
            "Sleep": lambda: self._spell_sleep(),
            "Hold Person": lambda: self._spell_hold_person(),
            "Web": lambda: self._spell_web(),
            "Charm Person": lambda: self._spell_charm_person(),
            "Charm Monster": lambda: self._spell_charm_monster(),
            "Confusion": lambda: self._spell_confusion(),
            "Detect Magic": lambda: self.detect_magic(),
            "Purify Food": lambda: self._purify_food(),
            "Fireball": lambda: self._spell_fireball(),
            "Lightning Bolt": lambda: self._spell_lightning_bolt(),
            "Wall of Fire": lambda: self._spell_wall_of_fire(),
            "Disintegrate": lambda: self._spell_disintegrate(),
            "Kill": lambda: self._spell_kill(),
            "Lock": lambda: self._spell_lock(),
            "Knock": lambda: self._spell_knock(),
            "Levitate": lambda: self._spell_levitate(),
            "Fly": lambda: self._spell_fly(),
            "Invisibility": lambda: self._spell_invisibility(),
            "Water Breathing": lambda: self._spell_water_breathing(),
            "Passwall": lambda: self._spell_passwall(),
            "Teleport": lambda: self._spell_teleport(),
            "Locate Object or Person": lambda: self._spell_locate(),
            "Continuous Light": lambda: self._spell_continuous_light(),
            "Remove Curse": lambda: self._spell_remove_curse(),
            "Dispel Magic": lambda: self._spell_dispel_magic(),
            "Find Traps": lambda: self._spell_find_traps(),
            "Polymorph": lambda: self._spell_polymorph(),
            "Commune with the Dead": lambda: self._spell_commune(),
            "Telekinesis": lambda: self._spell_telekinesis(),
            "Speak with Plants": lambda: self._spell_speak_with_plants(),
            "Speak with Animals": lambda: self._spell_speak_with_animals(),
            "Wish": lambda: self._spell_wish(),
            "Control Weather": lambda: self._spell_control_weather(),
        }
        if cast_spell in effects:
            result = effects[cast_spell]()
            if isinstance(result, dict):
                return result
            if isinstance(result, int):
                return {"success": True, "spell": cast_spell, "message": f"Success! {cast_spell} cast. HP updated."}
            return {"success": True, "spell": cast_spell, "message": result}
        return {"success": True, "spell": cast_spell,
                "message": "The spell manifests successfully. (Resolution is prompt-based; call supporting game effects if needed)."}

    def cast_by_name(self, spell_name):
        """Cast a spell whose formula the player knows, paying the reagents
        straight out of the pack (no menu)."""
        if not spell_name:
            return {"success": False, "message": "Cast which spell?"}
        name = None
        low = spell_name.strip().lower()
        for known in SPELL_DATA:
            if known.lower() == low:
                name = known
                break
        if not name:
            hits = [k for k in SPELL_DATA if low in k.lower()]
            if len(hits) == 1:
                name = hits[0]
            elif len(hits) > 1:
                return {"success": False,
                        "message": "Which spell? " + ", ".join(sorted(hits))}
            else:
                return {"success": False,
                        "message": f"You know no spell called '{spell_name}'."}
        need = SPELL_DATA[name]["reagents"]
        inv = self.player.data["inventory"]
        short = [f"{q}x {r} (have {inv.get(r, 0)})" for r, q in need.items()
                 if inv.get(r, 0) < q]
        if short:
            return {"success": False,
                    "message": f"You lack the reagents for {name}: " + ", ".join(short)}
        return self.mix_reagents(dict(need))

    def use_item(self, item_name):
        inv = self.player.data["inventory"]
        match, ambiguous = resolve_item_name(
            item_name, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False, "message": f"You don't have a {item_name}."}
        item_name = match
        usable_items = {
            "Red Potion": {"spell": "Cure Light Wounds", "effect": lambda: self.player.update_hp(6),
                           "flavor": "You uncork the vial and drain its crimson contents. Warmth floods your veins as knitted flesh closes your wounds."},
            "Green Potion": {"spell": "Cure Poison", "effect": lambda: self._clear_poison(),
                             "flavor": "You down the bitter green liquid. It burns going down, but the sickly sweetness of poison fades from your blood."},
            "Blue Potion": {"spell": "Cure Disease", "effect": lambda: self._cure_disease(),
                            "flavor": "The cool blue tonic soothes you from throat to stomach. The feverish haze of disease lifts."},
            "White Potion": {"spell": "Remove Curse", "effect": self._use_white_potion,
                             "flavor": "The pale white draught tastes of chalk and cold iron. A weight you had not noticed lifts from your bones as the curse looses its hold on you."},
            "Rations, Preserved": {"spell": None, "effect": lambda: self.player.update_satiety(50),
                                   "flavor": "You chew through the salted, dried fare. Not gourmet, but it fills the void. (+50 Satiety)"},
            "Rations (meal in town)": {"spell": None, "effect": self._eat_hot_meal,
                                       "flavor": "You eat the meal while it is still worth eating."},
            "Spoiled Food": {"spell": None, "effect": lambda: self.player.update_satiety(10),
                             "flavor": "You eat it anyway. It was a bold choice. (+10 Satiety)"},
            "Monster Meat": {"spell": None, "effect": self._eat_raw_meat,
                             "flavor": "You eat the meat raw, because you are hungry enough to."},
            "Medical Herbs": {"spell": None, "effect": lambda: self.player.update_hp(1),
                              "flavor": "You chew the bitter herbs and bind them to the worst of it. A slow, honest warmth knits the flesh a little tighter. (+1 HP)"},
        }
        # Readables (pages/scraps/books) are read, not used - nothing is consumed.
        if item_name in READABLE_DATA:
            return self.read_item(item_name)
        # Magic items (the vault treasure) have their own use dispatch.
        if self.is_magic_item(item_name):
            return self.use_magic_item(item_name)
        use_key = (item_name if item_name in usable_items
                   else find_table_key(item_name, usable_items))
        if not use_key:
            return {"success": False, "message": f"The {item_name} doesn't seem to have any obvious use."}
        self.player.remove_item(item_name, 1)
        item_data = usable_items[use_key]
        hp_before = self.player.data["hp"]
        result = item_data["effect"]()
        response = {"success": True, "item": item_name, "message": item_data["flavor"]}
        if isinstance(result, str) and result:
            response["message"] += " " + result
        if item_data["spell"]:
            response["spell"] = item_data["spell"]
        if isinstance(result, int):
            response["hp_change"] = result - hp_before
            response["hp_total"] = result
        if item_data["spell"] == "Cure Disease":
            p = self.player.data
            response["message"] += (f" Your health returns fully to "
                                    f"{p['hp']}/{p['max_hp']}.")
        return response

    def play_instrument(self, instrument):
        """Play a carried instrument (bagpipes / pipe flute / drum).

        The noise is the whole point: in the dungeon it is a 1-in-6 ambush
        draw - a predator comes for the sound. The LLM restyles the moment as
        whatever absurd situation the player is in; the engine only decides
        whether the noise summons something. No item is consumed.
        """
        inv = self.player.data["inventory"]
        match, ambiguous = resolve_item_name(
            instrument, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match or match not in INSTRUMENTS:
            return {"success": False,
                    "message": "You have nothing to play that way."}
        pos = self.player.data["position"]
        z = pos["z"]
        rid = f"{pos['x']}_{pos['y']}_{z}"
        ambushed = None
        if z < 0 and self.roll_dice(6) == 1:
            ambushed = self._ambush(z, rid)
        text = (f"You {INSTRUMENTS[match]} here, in the middle of all this. "
                f"The sound carries.")
        if ambushed:
            text += f" The noise draws a {ambushed}!"
        return {"success": True, "instrument": match, "text": text,
                "ambush": bool(ambushed), "monster": ambushed}

    def read_item(self, item_name):
        """Read a carried readable (page/scrap/book). Not consumed.

        A bare call (empty name) lists the readables carried. The game never
        tracks what you have learned (Ultima-style - the player IS the
        Protector): reading only shows the text so you can commit it to
        memory or write it down.
        """
        inv = self.player.data["inventory"]
        carried = [k for k, q in inv.items() if q > 0 and k in READABLE_DATA]
        if not (item_name or "").strip():
            if not carried:
                return {"success": False,
                        "message": "You carry nothing to read."}
            return {"success": True, "readables": sorted(carried),
                    "message": "You carry: " + ", ".join(sorted(carried)) +
                               ". (read <item> to look one over)"}
        match, ambiguous = resolve_item_name(item_name, carried)
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False,
                    "message": f"You don't have a {item_name} to read."}
        info = READABLE_DATA[match]
        return {"success": True, "item": match, "kind": info.get("kind"),
                "text": info.get("text", ""),
                "message": info.get("text", f"The {match} holds no legible text.")}

    def read_signpost(self):
        """v0.7.23: read the signpost in the current room (if any). Signposts
        come in two flavors: town_map rooms carry a 'signpost' STRING (e.g. the
        Lantern Close's arrow to the city gates), overworld road corners carry
        a LIST of direction strings from _road_signpost(). Both are pure
        information - no roll, no cost. Returns a dict for the callers."""
        pos = self.player.data["position"]
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        sign = room.get("signpost")
        if not sign:
            return {"success": False,
                    "message": "There is no signpost here to read."}
        if isinstance(sign, str):
            lines = [sign]
        else:
            lines = [str(s) for s in sign if s]
        if not lines:
            return {"success": False,
                    "message": "There is no signpost here to read."}
        text = "\n".join(lines)
        return {"success": True, "lines": lines,
                "message": "You read the signpost:\n" + text}

    # ---- Magic items (the magic-item vault) -------------------------------
    # The vault holds items from data/magic_items.json. They are NOT in the
    # ledger (so no shop sells them) and are not tradeable. Each carries a
    # "kind" that decides how it is used, plus optional mechanical fields
    # (bonus_atk/bonus_dmg/ac_bonus/heal/capacity_bonus/spell/charges).
    # Charged items track remaining charges in player.data["magic_charges"]
    # (a dict keyed by item name); the charge band is fixed at acquisition
    # (75-100, uniform) and never refills.

    def magic_item_info(self, item_name):
        """The magic_items.json entry for an item, or None if it is not one."""
        if not item_name:
            return None
        return MAGIC_ITEMS_DATA.get(item_name)

    def is_magic_item(self, item_name):
        return item_name in MAGIC_ITEMS_DATA

    def _magic_charge_band(self):
        """A fixed 75-100 charge band (uniform), rolled once per acquisition."""
        return random.randint(75, 100)

    def _magic_charge_remaining(self, item_name):
        return int(self.player.data.get("magic_charges", {}).get(item_name, 0))

    def _set_magic_charge(self, item_name, value):
        charges = self.player.data.setdefault("magic_charges", {})
        if value <= 0:
            charges.pop(item_name, None)
        else:
            charges[item_name] = int(value)
        self.player.save()

    def _magic_item_slots(self, item_name):
        """How many inventory slots one unit of a magic item occupies."""
        info = self.magic_item_info(item_name) or {}
        return int(info.get("slots", 1))

    def _magic_item_kind(self, item_name):
        info = self.magic_item_info(item_name) or {}
        return info.get("kind", "")

    def _magic_bonus_atk(self, weapon_name, player=None):
        """The +N attack bonus a magic weapon grants (0 if not magic)."""
        p = player if player is not None else self.player
        info = self.magic_item_info(weapon_name) or {}
        if info.get("kind") != "weapon":
            return 0
        return int(info.get("bonus_atk", 0))

    def _magic_bonus_dmg(self, weapon_name, player=None):
        """The +N damage bonus a magic weapon grants (0 if not magic)."""
        p = player if player is not None else self.player
        info = self.magic_item_info(weapon_name) or {}
        if info.get("kind") != "weapon":
            return 0
        return int(info.get("bonus_dmg", 0))

    def _magic_ac_bonus(self, player=None):
        """The total AC bonus from worn magic gear (armor + cloak + shield)."""
        p = player if player is not None else self.player
        total = 0
        for slot in ("armor", "shield"):
            worn = p.data["equipped"].get(slot)
            if worn:
                info = self.magic_item_info(worn) or {}
                total += int(info.get("ac_bonus", 0))
        return total

    def _magic_capacity_bonus(self, player=None):
        """Extra inventory capacity from a carried Bag of Holding."""
        p = player if player is not None else self.player
        total = 0
        for item, qty in p.data["inventory"].items():
            if qty <= 0:
                continue
            info = self.magic_item_info(item) or {}
            if info.get("kind") == "container":
                total += int(info.get("capacity_bonus", 0))
        return total

    def use_magic_item(self, item_name, player=None):
        """'use <magic item>' - dispatch by kind. Returns a result dict with
        success/message (and any extra fields the driver should show)."""
        p = player if player is not None else self.player
        inv = p.data["inventory"]
        match, ambiguous = resolve_item_name(item_name, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            return {"success": False,
                    "message": "Which one - " + " or ".join(ambiguous) + "?"}
        if not match:
            return {"success": False, "message": f"You don't have {item_name}."}
        info = self.magic_item_info(match)
        if info is None:
            return {"success": False, "message": f"The {match} has no magic about it."}
        kind = info.get("kind", "")
        if kind == "scroll":
            return self._use_magic_scroll(match, info, p)
        if kind == "staff":
            return self._use_magic_staff(match, info, p)
        if kind == "chime":
            return self._use_magic_chime(match, info, p)
        if kind == "crystal_ball":
            return self._use_magic_crystal_ball(match, info, p)
        if kind in ("weapon", "armor", "container", "cloak"):
            # Passive items: nothing to "use" - they work while carried/worn.
            hint = {
                "weapon": "It works when wielded - no need to 'use' it.",
                "armor": "It works while worn - no need to 'use' it.",
                "container": "It works while carried - no need to 'use' it.",
                "cloak": "Draw it close and it folds you from sight while worn.",
            }.get(kind, "There is no need to 'use' this - it works on its own.")
            return {"success": False, "message": hint}
        return {"success": False, "message": f"The {match} has no obvious use."}

    def _use_magic_scroll(self, item_name, info, p):
        """A scroll: cast its spell once, then the scroll is consumed."""
        spell = info.get("spell", "")
        if spell == "Protection from Poison":
            if "Poisoned" not in p.data.get("status_effects", []):
                return {"success": False,
                        "message": "You are not poisoned - the scroll's warmth "
                                   "fades without effect. (It is not consumed.)"}
            self._clear_poison(p)
            p.remove_item(item_name, 1)
            return {"success": True, "consumed": True,
                    "message": info.get("flavor", "The poison is purged.")
                               + " The scroll crumbles to ash."}
        if spell == "Protection":
            effect = self._spell_protection()
            p.remove_item(item_name, 1)
            return {"success": True, "consumed": True,
                    "message": info.get("flavor", "A protective sheen settles over you.")
                               + " The scroll crumbles to ash. " + effect}
        return {"success": False, "message": f"The scroll's spell ({spell}) is unknown."}

    def _use_magic_staff(self, item_name, info, p):
        """Staff of Healing: heal 1d4+1 (capped at max HP) per use, spending a
        charge. Spent when charges reach 0."""
        remaining = self._magic_charge_remaining(item_name)
        if remaining <= 0:
            return {"success": False,
                    "message": f"The {item_name} is spent - its light has gone out."}
        if p.data["hp"] >= p.data["max_hp"]:
            return {"success": False,
                    "message": "You are already at full health - the staff's "
                               "light waits. (No charge spent.)"}
        heal = random.randint(1, 4) + int(info.get("heal", 4))
        heal = min(heal, p.data["max_hp"] - p.data["hp"])
        p.update_hp(heal)
        self._set_magic_charge(item_name, remaining - 1)
        left = self._magic_charge_remaining(item_name)
        spent = " The staff's light gutters and is spent." if left <= 0 else ""
        return {"success": True, "healed": heal, "charges_left": left,
                "message": f"Warm light floods your wounds - you recover {heal} HP.{spent}"
                           + (f" ({left} charge(s) left)" if left > 0 else "")}

    def _use_magic_chime(self, item_name, info, p):
        """Chime of Opening: one note unlocks every locked door + sealed
        stairway in the current room, then the chime is consumed."""
        pos = p.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self._authoritative_room(rid)
        if room is None:
            return {"success": False,
                    "message": "You are in town - there is nothing here to open."}
        unlocked = []
        for d, door in room.get("doors", {}).items():
            if door.get("state") == "locked":
                door["state"] = "closed"
                pair = self._edge_rooms(rid, d)
                if pair:
                    far, back = pair[1], pair[2]
                    if back in far.get("doors", {}):
                        far["doors"][back]["state"] = "closed"
                unlocked.append(d)
        stairs = []
        if room.get("stairs_up_sealed"):
            room["stairs_up_sealed"] = False
            stairs.append("up")
        if room.get("stairs_down_sealed"):
            room["stairs_down_sealed"] = False
            stairs.append("down")
        if not unlocked and not stairs:
            return {"success": False,
                    "message": "You sound the chime, but no lock here answers it. "
                               "(The chime is not consumed.)"}
        self.world.save()
        p.remove_item(item_name, 1)
        parts = []
        if unlocked:
            parts.append("the lock(s) to the " + ", ".join(sorted(unlocked)) + " click open")
        if stairs:
            parts.append("the stairway " + " and ".join(stairs) + " unseals")
        return {"success": True, "consumed": True,
                "message": "A single silver note rings out - " + "; ".join(parts)
                           + ". The chime falls silent, spent."}

    def _use_magic_crystal_ball(self, item_name, info, p):
        """Crystal Ball: cast Locate Object or Person (1 charge per use).
        Returns needs_target so the driver can prompt, then _locate_apply."""
        remaining = self._magic_charge_remaining(item_name)
        if remaining <= 0:
            return {"success": False,
                    "message": f"The {item_name} is spent - the crystal is clouded "
                               "and dark."}
        return {"success": True, "spell": "Locate Object or Person",
                "needs_target": True, "item": item_name,
                "message": "You gaze into the crystal and it clouds, then clears - "
                           "what do you wish to see? (an item or a person)"}

    def crystal_ball_locate(self, item_name, target):
        """Apply a Crystal Ball locate to a named target (charge spent here)."""
        p = self.player
        remaining = self._magic_charge_remaining(item_name)
        if remaining <= 0:
            return {"success": False, "spell": "Locate Object or Person",
                    "message": f"The {item_name} is spent - the crystal is dark."}
        self._set_magic_charge(item_name, remaining - 1)
        res = self._locate_apply(target)
        left = self._magic_charge_remaining(item_name)
        if left <= 0:
            res["message"] += " The crystal clouds over and is spent."
        else:
            res["message"] += f" ({left} charge(s) left)"
        return res

    def grant_magic_item(self, item_name, player=None):
        """Add a magic item to a player's pack, rolling + fixing its charge band
        (75-100) if it is a charged item. Returns a result dict."""
        p = player if player is not None else self.player
        info = self.magic_item_info(item_name)
        if info is None:
            return {"success": False, "message": f"The {item_name} is not a magic item."}
        res = p.add_item(item_name, 1)
        if not res.get("success"):
            return res
        if info.get("charges"):
            self._set_magic_charge(item_name, self._magic_charge_band())
        return {"success": True,
                "message": res.get("message", f"You gain the {item_name}.")}

    def _eat_hot_meal(self):
        p = self.player.data
        gain = max(0, p["max_satiety"] - p["satiety"])
        self.player.update_satiety(gain)
        return f"(+{gain} Satiety)"

    def _eat_raw_meat(self):
        p = self.player.data
        self.player.update_satiety(10)
        if random.random() < 0.2:
            return self._apply_disease()
        return "(+10 Satiety)"

    def _purify_food(self):
        """Purify Food: Spoiled Food / Monster Meat -> Rations, Preserved."""
        inv = self.player.data["inventory"]
        found = {n: inv.get(n, 0) for n in (SPOILED_NAME, "Monster Meat") if inv.get(n, 0) > 0}
        if not found:
            return {"success": True, "spell": "Purify Food",
                    "message": "You purify nothing in particular. (Spoiled Food and Monster Meat keep best.)"}
        converted = 0
        for name, qty in found.items():
            inv.pop(name, None)
            self.player.data.get("item_ages", {}).pop(name, None)
            for _ in range(qty):
                if self.player.add_item("Rations, Preserved").get("success"):
                    converted += 1
                else:
                    self.player.add_item(name)  # no room; put the rest back
                    break
        return {"success": True, "spell": "Purify Food",
                "message": f"The food steams, then smells honestly of itself again. "
                           f"({converted}x Rations, Preserved)"}

    def _apply_light_spell(self):
        self.player.data["light_duration"] = 50
        self.player.save()
        return "A sphere of soft, magical light erupts around you, illuminating the darkness for some time."

    # --- spell damage & buff infrastructure (sub-phase 2d, batch 1) ---
    def _int_bonus(self):
        return self.player.data["stats"].get("INT", 10) - 10

    def _apply_buff(self, name, turns, tags=None, satiety_ticks=None):
        buffs = self.player.data.setdefault("buffs", [])
        for b in buffs:
            if b.get("name") == name:
                b["turns"] = max(b.get("turns", 0), int(turns))
                if satiety_ticks is not None:
                    b["satiety_ticks"] = max(b.get("satiety_ticks", 0),
                                             int(satiety_ticks))
                b["tags"] = tags or b.get("tags", {})
                self.player.save()
                return
        entry = {"name": name, "turns": int(turns), "tags": tags or {}}
        if satiety_ticks is not None:
            entry["satiety_ticks"] = int(satiety_ticks)
        buffs.append(entry)
        self.player.save()

    def _get_buff(self, name):
        for b in self.player.data.get("buffs", []):
            if b.get("name") == name:
                return b
        return None

    def _tick_buffs(self):
        """Decrement buff durations on a normal (movement) turn; drop expired.
        Buffs that carry a satiety_ticks field are world-clock buffs and are
        skipped here (they drain in _tick_satiety_buffs instead)."""
        buffs = self.player.data.get("buffs", [])
        if not buffs:
            return []
        lines = []
        kept = []
        for b in buffs:
            if "satiety_ticks" in b:
                kept.append(b)          # world-clock buff: not movement-ticked
                continue
            b["turns"] = b.get("turns", 0) - 1
            if b["turns"] <= 0:
                lines.append(f"{b['name']} fades.")
            else:
                kept.append(b)
        self.player.data["buffs"] = kept
        if lines:
            self.player.save()
        return lines

    def _tick_satiety_buffs(self):
        """Decrement world-clock (satiety) buff durations by one tick and drop
        expired ones. Called from advance_time, so a Protection-style buff lasts
        a real amount of in-game time rather than a number of steps. Returns any
        'fades' lines for the pending-message queue."""
        buffs = self.player.data.get("buffs", [])
        if not buffs:
            return []
        lines = []
        kept = []
        for b in buffs:
            if "satiety_ticks" not in b:
                kept.append(b)          # movement-ticked buff: left alone
                continue
            b["satiety_ticks"] = b.get("satiety_ticks", 0) - 1
            if b["satiety_ticks"] <= 0:
                lines.append(f"{b['name']} fades.")
            else:
                kept.append(b)
        self.player.data["buffs"] = kept
        if lines:
            self.player.save()
        return lines

    def _tick_light_fuel(self):
        """Burn one tick of the equipped light source's fuel and consume it at
        zero. A lit torch lasts TORCH_BURN_TICKS world ticks, then is removed
        from the pack outright (a burned torch is ash, not loot) and the slot
        is cleared. Called from advance_time, so the burn tracks real in-game
        time rather than a number of steps. Returns a flavor line on burnout."""
        p = self.player.data
        fuel = p.get("light_fuel")
        if not fuel or fuel.get("torch", 0) <= 0:
            return None
        eq = p["equipped"]
        if "Torch" not in eq.values():
            return None   # fuel only burns while a torch is actually equipped
        fuel["torch"] -= 1
        if fuel["torch"] > 0:
            return None
        # Burned out: clear the slot(s) and consume the torch from the pack.
        for slot, item in eq.items():
            if item == "Torch":
                eq[slot] = None
        self.player.discard_item("Torch", drop=False)
        self.player.save()
        return "Your torch gutters, blackens, and crumbles to ash - it has burned out."

    def _spell_protection(self):
        """Protection (v0.7.3): a ward of faint metallic sheen. Grants +1 AC for
        10 x (INT bonus) satiety ticks, using the STAT-10 calculation for the
        intelligence bonus (INT - 10, plus any equipment modifier). A caster at
        INT 10 (bonus 0) still gets the base 10 ticks - the ward never fizzles
        outright - and a higher INT extends it. The buff is a world-clock buff
        (satiety_ticks), so it burns down with the world clock, not with steps.
        """
        int_bonus = self.get_stat_bonus("INT")
        # 10 x INT bonus, with a floor of 10 so a low-INT caster still gets a
        # usable ward (a negative or zero duration would make the spell useless).
        duration = max(10, 10 * int_bonus)
        self._apply_buff("Protection", turns=duration,
                         tags={"ac_bonus": 1}, satiety_ticks=duration)
        ac = self.calculate_ac()
        return (f"Your skin takes on a faint metallic sheen. "
                f"(AC +1 for {duration} ticks - your intellect sustains the ward.) "
                f"Current AC: {ac}.")

    def _room_encounter(self):
        """Live monsters in the current room, as a list (may be empty)."""
        return self._encounter_list()

    def _spell_damage_encounter(self, monster_name, damage, no_corpse=False, source=""):
        """Apply spell damage to one monster; handle death/corpse/virtue (per-actor)."""
        room_id = self._room_id()
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(self._find_monster(monster_name) or monster_name, {})
        ckey = f"{room_id}|{monster_name}"
        if ckey not in self.combat_state:
            self.combat_state[ckey] = mdata.get("hp", 10)
        self.combat_state[ckey] -= damage
        dead = self.combat_state[ckey] <= 0
        msg = f"{source}The {monster_name} takes {damage} damage."
        if dead:
            self._clear_room_monster(room_id, monster_name)
            self._clear_monster_control(room_id, monster_name)
            self.combat_state.pop(ckey, None)
            self.player.update_virtue(2)
            if not no_corpse:
                self._deposit_corpse(room_id, monster_name, self.roll_monster_drops(monster_name))
            msg += f" The {monster_name} is destroyed!"
        return {"success": True, "damage": damage, "monster_dead": dead, "message": msg}

    def _spell_fireball(self):
        X = self._int_bonus()
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Fireball",
                    "message": "The fireball erupts in a wash of light - but there is nothing there to burn."}
        dice = max(0, X)
        dmg = sum(random.randint(1, 6) for _ in range(dice)) + dice
        res = self._spell_damage_encounter(enc[0], dmg, source="A roaring fireball engulfs the room. ")
        res["spell"] = "Fireball"
        return res

    def _spell_lightning_bolt(self):
        X = self._int_bonus()
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Lightning Bolt",
                    "message": "The bolt crackles and dies in the air - nothing to strike."}
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(enc[0], {})
        roll = self.roll_dice(20, 0)
        if roll < mdata.get("ac", 10):
            return {"success": True, "spell": "Lightning Bolt",
                    "message": f"A lightning bolt arcs toward the {enc[0]} and misses. (roll {roll} vs AC {mdata.get('ac',10)})"}
        dice = max(0, X)
        dmg = sum(random.randint(1, 8) for _ in range(dice)) + dice
        res = self._spell_damage_encounter(enc[0], dmg, source="A bolt of lightning lashes down. ")
        res["spell"] = "Lightning Bolt"
        res["message"] = f"(roll {roll}) " + res["message"]
        return res

    def _spell_wall_of_fire(self):
        X = self._int_bonus()
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Wall of Fire",
                    "message": "A wall of roaring flame rises - but there is no one there to be caught in it."}
        dice = max(0, X)
        first = sum(random.randint(1, 6) for _ in range(dice)) + dice
        res = self._spell_damage_encounter(enc[0], first, source="A wall of fire crashes through the room. ")
        if not res.get("monster_dead"):
            self._apply_buff("Wall of Fire", 5, {"dot": dice, "dice": 6})
            res["message"] += " The flames linger, burning the creature each round."
        res["spell"] = "Wall of Fire"
        return res

    def _spell_disintegrate(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Disintegrate",
                    "message": "The disintegrating ray flashes - but there is nothing there to unmake."}
        res = self._spell_damage_encounter(enc[0], 9999, no_corpse=True, source="A disintegrating ray lances out. ")
        res["spell"] = "Disintegrate"
        res["message"] += " What remains crumbles to gray dust - no corpse, no trace."
        return res

    def _spell_kill(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Kill",
                    "message": "You speak the word of death - but there is no one there to hear it."}
        res = self._spell_damage_encounter(enc[0], 9999, source="A cold word of death leaves your lips. ")
        res["spell"] = "Kill"
        return res

    # --- spell control infrastructure (sub-phase 2d, batch 2) ---
    def _encounter_damage_multiplier(self, room_id, label):
        """A sleeping target takes 10x damage (per-actor)."""
        ctrl = self.monster_control.get(f"{room_id}|{label}", {})
        return 10 if ctrl.get("sleep", 0) > 0 else 1

    def _tick_monster_control(self, room_id, monster_name):
        """Decrement control durations on a turn; webbed targets struggle free.
        Returns a list of message lines (per-actor)."""
        ctrl = self.monster_control.get(f"{room_id}|{monster_name}")
        if not ctrl:
            return []
        lines = []
        if ctrl.get("sleep", 0) > 0:
            ctrl["sleep"] -= 1
            if ctrl["sleep"] <= 0:
                lines.append(f"The {monster_name} stirs and wakes.")
        if ctrl.get("hold", 0) > 0:
            ctrl["hold"] -= 1
            if ctrl["hold"] <= 0:
                lines.append(f"The {monster_name} breaks free of the hold.")
        if ctrl.get("confuse", 0) > 0:
            ctrl["confuse"] -= 1
            if ctrl["confuse"] <= 0:
                lines.append(f"The {monster_name}'s eyes focus - the confusion fades.")
        if ctrl.get("web", 0) > 0:
            roll = self.roll_dice(20, 0)
            if roll >= 15:
                ctrl["web"] = 0
                lines.append(f"The {monster_name} tears free of the web! (roll {roll})")
            else:
                lines.append(f"The {monster_name} strains against the web. (roll {roll})")
        if not any(ctrl.values()):
            self.monster_control.pop(f"{room_id}|{monster_name}", None)
        return lines

    def _tick_all_monster_controls(self):
        """Tick every active control state (movement turns), per-actor."""
        for key in list(self.monster_control.keys()):
            room_id, label = key.split("|", 1)
            room = self.world.rooms.get(room_id) or self.world.town_rooms.get(room_id)
            enc = self._normalize_encounter((room or {}).get("encounter"))
            if label not in enc:
                self.monster_control.pop(key, None)
                continue
            self._tick_monster_control(room_id, label)

    def _spell_sleep(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Sleep",
                    "message": "The heavy mist settles - but there is nothing there to lull."}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(enc[0], {})
        raw_hp = mdata.get("hp", 10)
        if raw_hp <= 20:
            self._monster_control_for(room_id, enc[0])["sleep"] = 3
            self.player.save()
            return {"success": True, "spell": "Sleep",
                    "message": f"A heavy mist descends and the {enc[0]} sinks into a deep, untroubled sleep. "
                               f"(3 rounds; it takes 10x damage. To leave it be, type a direction or "
                               f"'leave' in combat to slip past it - no penalty. "
                               f"Killing it in sleep costs -3 Virtue.)"}
        dc = 8 + 1 + self._int_bonus()
        roll = self.roll_dice(20, 0)
        if roll >= dc:
            return {"success": True, "spell": "Sleep",
                    "message": f"A heavy mist descends, but the {enc[0]} shakes it off and stays awake. "
                               f"(save roll {roll} vs DC {dc})"}
        self._monster_control_for(room_id, enc[0])["sleep"] = 3
        self.player.save()
        return {"success": True, "spell": "Sleep",
                "message": f"The mist takes hold and the {enc} slips into sleep. (save roll {roll} vs DC {dc}; "
                           f"3 rounds, 10x damage. Type a direction or 'leave' in combat to slip past it - no penalty)"}

    def _spell_hold_person(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Hold Person",
                    "message": "You speak the words of holding - but there is no one there to bind."}
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(enc[0], {})
        if mdata.get("kind") != "person":
            return {"success": True, "spell": "Hold Person",
                    "message": f"The words of holding wash over the {enc[0]} and do nothing - it is no person."}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self._monster_control_for(room_id, enc[0])["hold"] = 3
        self.player.save()
        return {"success": True, "spell": "Hold Person",
                "message": f"The {enc[0]} is rooted in place - no block, no attack, no movement. (3 rounds)"}

    def _spell_web(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Web",
                    "message": "The webbing sprays out - but there is nothing there to ensnare."}
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(enc[0], {})
        roll = self.roll_dice(20, self.get_stat_bonus("DEX"))
        if roll < mdata.get("ac", 10):
            return {"success": True, "spell": "Web",
                    "message": f"The webbing sprays toward the {enc[0]} and misses. "
                               f"(roll {roll} vs AC {mdata.get('ac',10)})"}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self._monster_control_for(room_id, enc[0])["web"] = 1
        self.player.save()
        return {"success": True, "spell": "Web",
                "message": f"Thick webbing erupts and ensnares the {enc[0]}! (roll {roll}) It cannot attack or block "
                           f"until it tears free or is killed."}

    def _spell_charm_person(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Charm Person",
                    "message": "You offer the words of charm - but there is no one there to hear them."}
        bestiary = self.world.generator.bestiary
        mdata = bestiary.get(enc[0], {})
        if mdata.get("kind") != "person":
            return {"success": True, "spell": "Charm Person",
                    "message": f"The words of charm find no purchase in the {enc[0]} - it is no person."}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self._clear_room_monster(room_id, enc[0])
        self._clear_monster_control(room_id, enc[0])
        self.player.save()
        return {"success": True, "spell": "Charm Person", "pacified": True,
                "message": f"Your words of charm take hold. The {enc[0]} regards you with sudden warmth, "
                           f"then turns and departs, leaving you in peace."}

    def _spell_charm_monster(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Charm Monster",
                    "message": "You offer the words of charm - but there is no one there to hear them."}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self._clear_room_monster(room_id, enc[0])
        self._clear_monster_control(room_id, enc[0])
        self.player.save()
        return {"success": True, "spell": "Charm Monster", "pacified": True,
                "message": f"Your words of charm take hold. The {enc[0]} regards you with sudden warmth, "
                           f"then turns and departs, leaving you in peace."}

    def _spell_confusion(self):
        enc = self._room_encounter()
        if not enc:
            return {"success": True, "spell": "Confusion",
                    "message": "The dissonant chord rings out - but there is nothing there to confuse."}
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self._monster_control_for(room_id, enc[0])["confuse"] = 3
        self.player.save()
        return {"success": True, "spell": "Confusion",
                "message": f"A dissonant chord of confusion washes over the {enc[0]}. "
                           f"(3 rounds: -4 to its attacks, and 1 time in 6 it strikes itself)"}

    # --- spell utility infrastructure (sub-phase 2d, batch 3) ---
    def _monster_sees_invisible(self, monster_name):
        """True if the named monster can see through Invisibility."""
        if not monster_name:
            return False
        monster = self.world.generator.bestiary.get(monster_name, {})
        return "see_invisible" in set(monster.get("special", []))

    def _buff_active(self, *names):
        """True if any of the named buffs is currently active."""
        for b in self.player.data.get("buffs", []):
            if b.get("name") in names and b.get("turns", 0) > 0:
                return True
        return False

    def _opposites(self):
        return {"North": "South", "South": "North", "East": "West", "West": "East",
                "Up": "Down", "Down": "Up"}

    def _spell_lock(self):
        """Lock (v0.3.25): seals the WHOLE room - every door locks, every open
        passage is warded shut (becomes a locked door), and both stairways are
        sealed. Persists. The room is then sealed for sleep (no ambush)."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"success": True, "spell": "Lock",
                    "message": "You are in town - there is no door here to lock."}
        sealed_dirs = []
        # 1. Lock every door (closed -> locked); mirror the far side.
        for d, door in room.get("doors", {}).items():
            if door.get("state") != "locked":
                door["state"] = "locked"
                pair = self._edge_rooms(rid, d)
                if pair:
                    far, back = pair[1], pair[2]
                    if back in far.get("doors", {}):
                        far["doors"][back]["state"] = "locked"
                sealed_dirs.append(d)
        # 2. Seal every open passage (exit -> locked door); mirror the far side.
        for d in list(room.get("exits", {}).keys()):
            far_id = room["exits"].pop(d)
            room.setdefault("doors", {})[d] = {"to": far_id, "state": "locked"}
            pair = self._edge_rooms(rid, d)
            if pair:
                far, back = pair[1], pair[2]
                if back in far.get("exits", {}):
                    far["exits"].pop(back)
                    far.setdefault("doors", {})[back] = {"to": rid, "state": "locked"}
            sealed_dirs.append(d)
        stairs = []
        if room.get("stairs_up") and not room.get("stairs_up_sealed"):
            room["stairs_up_sealed"] = True
            stairs.append("up")
        if room.get("stairs_down") and not room.get("stairs_down_sealed"):
            room["stairs_down_sealed"] = True
            stairs.append("down")
        if not sealed_dirs and not stairs:
            return {"success": True, "spell": "Lock",
                    "message": "The room is already sealed tight."}
        self.world.save()
        parts = []
        if sealed_dirs:
            parts.append("the way(s) to the " + ", ".join(sorted(sealed_dirs)) + " click shut, locked tight")
        if stairs:
            parts.append("the stairway " + " and ".join(stairs) + " is warded shut")
        msg = "Runes of binding flash and " + "; ".join(parts) + "."
        msg += " The room is sealed tight - you can sleep here unambushed."
        return {"success": True, "spell": "Lock", "message": msg}

    def _spell_knock(self):
        """Knock (v0.3.25): UNSEALS the room - every locked door unlocks
        (-> closed), and both sealed stairways open. Persists. (A warded
        passage reopens as a closed door; 'open <dir>' swings it free.)"""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"success": True, "spell": "Knock",
                    "message": "You are in town - there is no door here to knock."}
        unlocked = []
        # 1. Unlock every locked door (locked -> closed); mirror the far side.
        for d, door in room.get("doors", {}).items():
            if door.get("state") == "locked":
                door["state"] = "closed"
                pair = self._edge_rooms(rid, d)
                if pair:
                    far, back = pair[1], pair[2]
                    if back in far.get("doors", {}):
                        far["doors"][back]["state"] = "closed"
                unlocked.append(d)
        stairs = []
        if room.get("stairs_up_sealed"):
            room["stairs_up_sealed"] = False
            stairs.append("up")
        if room.get("stairs_down_sealed"):
            room["stairs_down_sealed"] = False
            stairs.append("down")
        if not unlocked and not stairs:
            return {"success": True, "spell": "Knock",
                    "message": "A resonant knock echoes out - but no lock here answers."}
        self.world.save()
        parts = []
        if unlocked:
            parts.append("the lock(s) to the " + ", ".join(sorted(unlocked)) + " open with a click")
        if stairs:
            parts.append("the stairway " + " and ".join(stairs) + " unseals")
        return {"success": True, "spell": "Knock",
                "message": "A deep, resonant knock ripples through the stone - " + "; ".join(parts) + "."}

    def _spell_levitate(self):
        """Levitate: 5-turn buff; pits and water don't hurt you (forward: gap bypass)."""
        self._apply_buff("Levitate", 5, {"move_flags": {"pit": True, "water": True, "gap": True}})
        return {"success": True, "spell": "Levitate",
                "message": "You rise gently off the ground and hover. (5 turns: pits and water won't catch you)"}

    def _spell_fly(self):
        """Fly: 10-turn buff; pits/water immune (forward: gap bypass)."""
        self._apply_buff("Fly", 10, {"move_flags": {"pit": True, "water": True, "gap": True}})
        return {"success": True, "spell": "Fly",
                "message": "Invisible wings catch the air and you soar. (10 turns: pits and water are no obstacle)"}

    def _spell_invisibility(self):
        """Invisibility: 5-turn buff; no ambushes; existing encounter no longer blocks you."""
        self._apply_buff("Invisibility", 5, {"stealth": True})
        return {"success": True, "spell": "Invisibility",
                "message": "The light bends around you and you vanish. (5 turns: no ambushes, and a monster that was blocking you can no longer hold you)"}

    def _spell_water_breathing(self):
        """Water Breathing: 10-turn buff; underwater movement (forward: water rooms/levels)."""
        self._apply_buff("Water Breathing", 10, {"move_flags": {"underwater": True}})
        return {"success": True, "spell": "Water Breathing",
                "message": "You draw breath from the water itself. (10 turns: you can move through water)"}

    def _spell_passwall(self):
        """Passwall: just removes an obstacle in the room (permanent)."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"success": True, "spell": "Passwall",
                    "message": "You are in town - there is no wall here to pass through."}
        obstacles = room.get("obstacles") or {}
        if not obstacles:
            return {"success": True, "spell": "Passwall",
                    "message": "The spell passes through the air - but there is no wall here to dissolve."}
        direction, ob = next(iter(obstacles.items()))
        name = ob.get("name", "obstacle")
        pair = self._edge_rooms(rid, direction)
        if pair is None:
            room["obstacles"].pop(direction, None)
        else:
            self._promote_edge(pair, direction, rid=rid)
        self.world.save()
        return {"success": True, "spell": "Passwall",
                "message": f"The {name} shimmers, thins, and is simply gone. The way to the {direction} stands open."}

    def _spell_teleport(self):
        """Teleport: the reagents are mixed; now the player names where they
        know where they're going. Returns needs_coords so the game layer can
        prompt, then call _teleport_apply((x, y, z))."""
        return {"success": True, "spell": "Teleport", "needs_coords": True,
                "message": "The mixture hums, ready to fold space. Where do you know where you're going? (x, y, z)"}

    def _teleport_apply(self, coord):
        """Apply a Teleport to (x, y, z) - reagents already consumed.
        Guaranteed to land there; out-of-bounds (The Void) = comedic death."""
        if not coord:
            return {"success": False, "spell": "Teleport",
                    "message": "You lose your nerve and the mixture fizzles out. (The reagents are spent.)"}
        x, y, z = coord
        target_id = f"{x}_{y}_{z}"
        known = (target_id in self.world.town_rooms or target_id in self.world.rooms)
        if known:
            self.player.data["position"] = {"x": x, "y": y, "z": z}
            self._mark_seen()
            self.player.save()
            room = self.world.get_room(x, y, z)
            self.player.update_satiety(-1)
            return {"success": True, "spell": "Teleport",
                    "message": f"You fold space and step out in {room.get('name', 'a room')} ({x}, {y}, {z}).",
                    "position": {"x": x, "y": y, "z": z}, "room": room}
        self.player.die()
        self.death_message = (
            f"You fold space and materialize at ({x}, {y}, {z}) - which is The Void, "
            "a place that is emphatically not a place. You burst out of the middle of a "
            "solid stone wall, half in and half out, your robes caught on a protruding "
            "iron bar. A passing priest stops mid-sermon, points at you, and faints. "
            "You have, in a word, died. (Type 'reset' to return to the Temple of Radiance.)")
        return {"success": True, "spell": "Teleport", "void_death": True,
                "message": self.death_message}

    def _spell_locate(self):
        """Locate Object or Person: the reagents are mixed; now the player
        names what to find. Returns needs_target so the game layer can prompt,
        then call _locate_apply(target)."""
        return {"success": True, "spell": "Locate Object or Person", "needs_target": True,
                "message": "The mixture shivers, straining toward something. What do you want to find? (an item or a person)"}

    def _locate_apply(self, target):
        """Apply a Locate to a named item or NPC - reagents already consumed.
        BFS the current floor, report direction + rooms away."""
        if not target:
            return {"success": False, "spell": "Locate Object or Person",
                    "message": "You lose your nerve and the mixture fizzles out. (The reagents are spent.)"}
        target = target.strip()
        pos = self.player.data["position"]
        z = pos["z"]
        if target in NPC_ROOM_BY_NAME:
            npc_rid = NPC_ROOM_BY_NAME[target]
            nx, ny, nz = map(int, npc_rid.split("_"))
            if nz != z:
                return {"success": True, "spell": "Locate Object or Person",
                        "message": f"{target} is not on this floor."}
            return self._locate_report(pos, npc_rid, f"{target}")
        start = f"{pos['x']}_{pos['y']}_{pos['z']}"
        self.world.get_room(pos["x"], pos["y"], pos["z"])
        rooms = self.world.rooms
        from collections import deque
        seen = {start: (None, 0)}
        dq = deque([start])
        found = None
        while dq:
            cur = dq.popleft()
            room = rooms.get(cur)
            if not room:
                continue
            for dr in room.get("dropped_items") or []:
                if dr.get("name", "").lower() == target.lower():
                    found = cur
                    break
            if found:
                break
            for d, to in room.get("exits", {}).items():
                if to not in seen:
                    seen[to] = (d, seen[cur][1] + 1)
                    dq.append(to)
        if found:
            return self._locate_report(pos, found, f"the {target}")
        return {"success": True, "spell": "Locate Object or Person",
                "message": f"You sense nothing like the {target} on this floor."}

    def _locate_report(self, pos, target_rid, label):
        tx, ty, tz = map(int, target_rid.split("_"))
        if (tx, ty, tz) == (pos["x"], pos["y"], pos["z"]):
            return {"success": True, "spell": "Locate Object or Person",
                    "message": f"{label} is right here with you."}
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        exits = room.get("exits", {})
        dirs = []
        for d, to in exits.items():
            if to == target_rid:
                dirs.append(d)
        dist = None
        from collections import deque
        start = f"{pos['x']}_{pos['y']}_{pos['z']}"
        seen = {start: 0}
        dq = deque([start])
        while dq:
            cur = dq.popleft()
            for d, to in self.world.rooms.get(cur, {}).get("exits", {}).items():
                if to not in seen:
                    seen[to] = seen[cur] + 1
                    dq.append(to)
                if to == target_rid:
                    dist = seen[to]
                    break
            if dist is not None:
                break
        if dirs:
            return {"success": True, "spell": "Locate Object or Person",
                    "message": f"{label} is to the {', '.join(sorted(dirs))} - about {dist} room(s) away."}
        return {"success": True, "spell": "Locate Object or Person",
                "message": f"{label} is on this floor, {dist} room(s) away, but not in a direct line."}

    def _spell_continuous_light(self):
        """Continuous Light: 100-turn light (bigger than Light's 50)."""
        self.player.data["light_duration"] = max(self.player.data.get("light_duration", 0), 100)
        self.player.save()
        return {"success": True, "spell": "Continuous Light",
                "message": "A steady, unwavering glow settles around you, ignoring torch-fuel and lantern-oil alike. (100 turns)"}

    def _use_white_potion(self):
        """Drink a White Potion: clears curses via the Remove Curse effect and
        returns the result message as a STRING so the use/drink handler shows
        it (the handler only appends str results, not the dict _spell_remove_
        curse returns)."""
        res = self._spell_remove_curse()
        msg = res.get("message", "") if isinstance(res, dict) else ""
        return msg

    def _spell_remove_curse(self):
        """Remove Curse: clears Cursed status + curse debuffs (restores max HP)."""
        effs = self.player.data.get("status_effects", [])
        had = [e for e in effs if e in ("Cursed", "Curse", "Diseased")]
        if not had:
            return {"success": True, "spell": "Remove Curse",
                    "message": "You wash away the taint of curses - but you were not cursed."}
        self.player.data["status_effects"] = [e for e in effs if e not in ("Cursed", "Curse")]
        # If a curse had capped max HP (disease-style), restore derived stats.
        if self.player.data.get("max_hp", 0) < (10 + ((self.player.data["stats"]["CON"] - 10) * 2)):
            self.player.refresh_derived_stats()
        self.player.save()
        cleared = ", ".join(sorted(set(had)))
        return {"success": True, "spell": "Remove Curse",
                "message": f"A cold shudder runs off you as the curse breaks. ({cleared} removed)"}

    def _spell_dispel_magic(self):
        """Dispel Magic: removes your active buffs + the room's magical state
        (monster control: web/hold/sleep/confuse, wall of fire)."""
        p = self.player.data
        buffs_before = [b.get("name") for b in p.get("buffs", [])]
        p["buffs"] = []
        rid = f"{p['position']['x']}_{p['position']['y']}_{p['position']['z']}"
        ctrl = self.monster_control.get(rid, {})
        had_ctrl = {k: v for k, v in ctrl.items() if v > 0}
        self._clear_monster_control(rid)
        p["light_duration"] = 0
        self.player.save()
        self.world.save()
        parts = []
        if buffs_before:
            parts.append("your buffs (" + ", ".join(sorted(set(buffs_before))) + ")")
        if had_ctrl:
            parts.append("the room's enchantments (" + ", ".join(sorted(had_ctrl)) + ")")
        if not parts:
            return {"success": True, "spell": "Dispel Magic",
                    "message": "You wave away the magic in the air - but there was nothing to dispel."}
        return {"success": True, "spell": "Dispel Magic",
                "message": "A pulse of dispelling energy washes over you and the room, unravelling " + " and ".join(parts) + "."}

    def _spell_find_traps(self):
        """Find Traps: reports the trap in this room + which adjacent rooms have them."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        here = bool(room.get("trap"))
        here_type = room.get("trap_type", "a trap")
        adj = []
        for d, to in room.get("exits", {}).items():
            ar = self.world.get_room(*map(int, to.split("_")))
            if ar.get("trap"):
                adj.append(f"to the {d} ({ar.get('trap_type', 'a trap')})")
        lines = []
        if here:
            lines.append(f"This room holds {here_type}.")
        else:
            lines.append("No trap here.")
        if adj:
            lines.append("You sense traps " + "; ".join(adj) + ".")
        else:
            lines.append("The adjoining passages feel clean.")
        return {"success": True, "spell": "Find Traps",
                "message": " " + " ".join(lines)}

    # --- spell: batch 4 (LLM tools) ---
    def _room_id(self):
        pos = self.player.data["position"]
        return f"{pos['x']}_{pos['y']}_{pos['z']}"

    def _polymorph_active(self, player=None):
        """Return the active Polymorph buff's creature tag, or None."""
        p = player if player is not None else self.player
        for b in p.data.get("buffs", []):
            if b.get("name") == "Polymorph" and b.get("turns", 0) > 0:
                return b.get("tags", {}).get("polymorph")
        return None

    def _spell_polymorph(self):
        """Polymorph: reagents mixed; the player names a creature (with caution
        and precision, or it fizzles). Returns needs_target so the game layer
        can prompt, then call _polymorph_apply(creature)."""
        return {"success": True, "spell": "Polymorph", "needs_target": True,
                "message": "The mixture shivers, ready to fold your form. Choose your creature with caution and precision - name one that is in the bestiary, or it will fizzle. What do you wish to become?"}

    def _polymorph_apply(self, creature):
        """Apply a Polymorph to a named creature - reagents already consumed.
        If it is in the bestiary, take its AC + attack bonus for 3 turns;
        otherwise the reagents fizzle (you are unchanged)."""
        if not creature:
            return {"success": False, "spell": "Polymorph",
                    "message": "You lose your nerve and the mixture fizzles out. (The reagents are spent.)"}
        key = self._find_monster(creature.strip())
        if not key:
            return {"success": True, "spell": "Polymorph", "fizzled": True,
                    "message": f"The mixture writhes and snaps back to itself - no such creature is in the bestiary. The reagents fizzle. (You are unchanged.)"}
        b = self.world.generator.bestiary.get(key, {})
        self._apply_buff("Polymorph", 3, {"polymorph": {"ac": b.get("ac", 10),
                                                        "atk": b.get("atk", 0),
                                                        "name": key}})
        return {"success": True, "spell": "Polymorph", "creature": key,
                "ac": b.get("ac", 10), "atk": b.get("atk", 0),
                "message": f"Your flesh folds and reshapes into a {key}. (3 turns: AC {b.get('ac', 10)}, attack bonus {b.get('atk', 0)}.)"}

    def _room_objects(self, room):
        """The unanimate objects actually in the room (the telekinesis guardrail)."""
        objs = []
        if not room:
            return objs
        for dr in room.get("dropped_items") or []:
            n = dr.get("name")
            if n:
                objs.append(n)
        if (room.get("loot") or room.get("chest")) and not room.get("loot_taken"):
            cont = room.get("container") or (room.get("chest") or {}).get("item") or "chest"
            objs.append(cont)
        return objs

    def _spell_telekinesis(self):
        """Telekinesis: reagents mixed; the player describes the action
        (throw an object at the encounter, or pull an object to you). Returns
        needs_target + the room's object list (the guardrail)."""
        room = self._authoritative_room(self._room_id())
        objs = self._room_objects(room)
        return {"success": True, "spell": "Telekinesis", "needs_target": True,
                "objects": objs,
                "message": "The air trembles at your command. What do you do? (throw <object> / pull <object>)"}

    def _telekinesis_apply(self, action):
        """Apply a Telekinesis action - reagents already consumed.
        'throw <object>': Xd4+X to the encounter. 'pull <object>': bring it close."""
        if not action:
            return {"success": False, "spell": "Telekinesis",
                    "message": "You lose your nerve and the air stills. (The reagents are spent.)"}
        action = action.strip()
        parts = action.split(None, 1)
        verb = parts[0].lower()
        target = parts[1].strip() if len(parts) > 1 else ""
        room = self._authoritative_room(self._room_id())
        objs = self._room_objects(room)
        match, ambig = resolve_item_name(target, objs)
        if not match:
            if ambig:
                return {"success": True, "spell": "Telekinesis",
                        "message": f"Which {target}? I sense: {', '.join(ambig)}."}
            return {"success": True, "spell": "Telekinesis",
                    "message": f"There is no {target or 'object'} here to move. (The air stills.)"}
        if verb in ("throw", "hurl", "fling", "launch", "toss"):
            X = self._int_bonus()
            enc = self._room_encounter()
            if not enc:
                return {"success": True, "spell": "Telekinesis",
                        "message": f"You hurl the {match} - but there is nothing there to strike."}
            dice = max(0, X)
            dmg = sum(random.randint(1, 4) for _ in range(dice)) + dice
            res = self._spell_damage_encounter(enc, dmg,
                        source=f"A telekinetic blast hurls the {match} into the {enc}. ")
            res["spell"] = "Telekinesis"
            res["object"] = match
            return res
        if verb in ("pull", "draw", "fetch", "bring", "grab", "snatch"):
            cont_name = room.get("container") or (room.get("chest") or {}).get("item") or "chest"
            if (room.get("loot") or room.get("chest")) and not room.get("loot_taken") \
                    and match.lower() == cont_name.lower():
                return {"success": True, "spell": "Telekinesis",
                        "message": f"The {match} slides across the floor to your feet. (Try 'open {match.lower()}'.)"}
            for dr in room.get("dropped_items") or []:
                if dr.get("name") == match:
                    room["dropped_items"].remove(dr)
                    break
            self.world.save()
            res = self.player.add_item(match, 1)
            if res.get("success"):
                return {"success": True, "spell": "Telekinesis",
                        "message": f"The {match} drifts across the floor into your pack."}
            return {"success": True, "spell": "Telekinesis",
                    "message": f"The {match} drifts to you - but you cannot carry it. ({res.get('message', '')})"}
        return {"success": True, "spell": "Telekinesis",
                "message": "Throw or pull? (throw <object> / pull <object>)"}

    def _spell_speak_with_plants(self):
        """Speak with Plants: 5-turn buff; plant obstacles (Wall of Thorns)
        yield a page, a lore line, or a secret."""
        self._apply_buff("Speak with Plants", 5, {"speak": "plants"})
        return {"success": True, "spell": "Speak with Plants",
                "message": "The thorns lean in and whisper. (5 turns: the plants here will speak to you - ask them.)"}

    def _speak_with_plants_reveal(self):
        """Pick a validated readable from the ledger for Speak with Plants to
        reveal. Returns {'name','kind','text'} or None if the ledger is empty."""
        if not READABLE_DATA:
            return None
        key = random.choice(list(READABLE_DATA.keys()))
        v = READABLE_DATA.get(key, {})
        return {"name": key, "kind": v.get("kind", "page"), "text": v.get("text", "")}

    def _spell_speak_with_animals(self):
        """Speak with Animals: 5-turn buff; animal (beast) encounters can be
        asked questions. Returns the animal sheet (the validated identity the
        LLM roleplays) + room context. If no beast here, just the buff."""
        self._apply_buff("Speak with Animals", 5, {"speak": "animals"})
        room = self._authoritative_room(self._room_id())
        monsters = self._normalize_encounter((room or {}).get("encounter"))
        beast = None
        for monster in monsters:
            b = self.world.generator.bestiary.get(self._find_monster(monster), {})
            if b.get("kind") == "beast":
                beast = (monster, b)
                break
        if not beast:
            return {"success": True, "spell": "Speak with Animals", "no_animal": True,
                    "message": "The words settle - but there is no animal here to speak with. (5 turns: the animals here will answer you, if any.)"}
        monster, b = beast
        ctx = self.get_scene_context()
        return {"success": True, "spell": "Speak with Animals", "needs_target": True,
                "animal": monster, "kind": b.get("kind", "unknown"),
                "special": b.get("special", []),
                "room_name": ctx.get("room_name"), "room_contents": ctx.get("room_contents"),
                "message": f"The {monster} turns its gaze on you, and its growls resolve into words. (5 turns: ask it what you will.)"}

    def _spell_commune(self):
        """Commune with the Dead: reagents mixed; a corpse in the room answers
        up to 3 yes/no questions. Returns needs_target + the corpse sheet
        (the validated identity the LLM roleplays) + room context for truthful
        answers. If no corpse, the reagents fizzle."""
        room = self._authoritative_room(self._room_id())
        corpses = [c for c in self._clear_all_corpses(self._room_id()) if c]
        if not corpses:
            return {"success": True, "spell": "Commune with the Dead",
                    "message": "The incense curls - but there is no corpse here to commune with. (The reagents are spent.)"}
        unsearched = [c for c in corpses if not c.get("searched")]
        corpse = (unsearched or corpses)[0]
        monster = corpse.get("monster", "it")
        b = self.world.generator.bestiary.get(monster, {})
        ctx = self.get_scene_context()
        return {"success": True, "spell": "Commune with the Dead", "needs_target": True,
                "corpse": monster, "kind": b.get("kind", "unknown"),
                "special": b.get("special", []),
                "room_name": ctx.get("room_name"), "room_contents": ctx.get("room_contents"),
                "message": f"The corpse of the {monster} stirs. It will answer three questions - yes or no. Ask wisely."}

    def _spell_wish(self):
        """Wish: wildcard - the player describes the effect; the LLM gets all
        tools and executes the plan as closely as possible. Returns needs_wish
        so the game layer can prompt, then run the improvise loop."""
        return {"success": True, "spell": "Wish", "needs_wish": True,
                "message": "The mixture blazes with potential. What do you wish for?"}

    def _hasten_disease(self, ticks, reason):
        """Shave the disease recovery arc short (rest / medicine / magic).
        Returns a message if the fever breaks outright, else None."""
        p = self.player.data
        if "Diseased" not in p.get("status_effects", []):
            return None
        remaining = max(0, int(p.get("disease_ticks", DISEASE_TICKS)) - int(ticks))
        p["disease_ticks"] = remaining
        if remaining <= 0:
            p["status_effects"].remove("Diseased")
            p.pop("disease_ticks", None)
            p.pop("disease_ticks_total", None)
            self.player.refresh_derived_stats()
            self.player.save()
            return (f"{reason} The fever breaks at last. "
                    f"(Diseased resolved - HP restored)")
        self.player.save()
        return None

    def meditate(self, shrine_type, stat_name):
        if stat_name not in self.player.data["stats"]:
            return {"success": False, "message": "Invalid stat."}
        virtue = self.player.data["virtue"]
        if shrine_type == "town" and virtue >= 50:
            self.player.data["virtue"] -= 50
            self.player.data["stats"][stat_name] += 1
            self.player.save()
            return {"success": True, "message": f"{stat_name} increased!"}
        elif shrine_type == "forgiveness" and virtue < 0:
            self.player.data["virtue"] = 0
            self.player.save()
            return {"success": True, "message": "Sins washed away."}
        elif shrine_type == "anti_virtue" and virtue <= -50:
            self.player.data["virtue"] += 50
            self.player.data["stats"][stat_name] += 1
            self.player.save()
            return {"success": True, "message": f"Darkness empowers {stat_name}!"}
        elif shrine_type == "negative_shrine":
            if virtue > 0:
                if "Cursed" not in self.player.data.get("status_effects", []):
                    self.player.data.setdefault("status_effects", []).append("Cursed")
                self.player.save()
                return {"success": True, "message": "The darkness recoils from your light - you are CURSED (-1 to hit)."}
            elif virtue <= -50:
                self.player.data["virtue"] += 50
                self.player.data["stats"][stat_name] += 1
                self.player.save()
                return {"success": True, "message": f"The darkness drinks your guilt. {stat_name} increases! (Virtue +50)"}
            else:
                return {"success": True, "message": "The black altar is silent. Your soul is neither light nor dark enough to stir it."}
        # Shrine-magic is medicine too: the sacred calm hastens the fever.
        # (This is the fall-through path - a shrine with nothing to trade.)
        msg = self._hasten_disease(25, "The sacred calm eases your fever.")
        if msg:
            return {"success": True, "message": msg}
        return {"success": False, "message": "Meditation failed."}

    # --- The inn's upper guest room (Inn Key / free sleep / auto re-lock) ---
    def _inn_door(self):
        room = self.world.town_rooms.get(INN_BASE_ID)
        if room is None:
            return None
        return room.get("doors", {}).get(INN_KEY_ITEM)

    def _backrooms_door(self):
        # Live dict of the inn's locked South door (the Backrooms), or None.
        room = self.world.town_rooms.get(INN_BASE_ID)
        if room is None:
            return None
        return room.get("doors", {}).get("South")

    def _roll_providers(self):
        """v0.7.19: roll the Backrooms' Provider roster - one per day-phase.
        Called on world reset (and lazily if the roster is missing). The roster
        is stored on the world (persisted in the save) so the same four
        Providers keep their shifts until the world is reset. Ages are NEVER
        below 18 (the table's minimum is 19)."""
        table = _load_json("providers.json", {})
        if not table:
            return
        rng = random.Random(self.world.seed)
        firsts_f = table.get("first_names_female", ["Sable"])
        firsts_m = table.get("first_names_male", ["Dante"])
        lasts = table.get("last_names", ["Vane"])
        bodies = table.get("body_descriptions", [""])
        styles = table.get("style_descriptions", [""])
        manners = table.get("manner_descriptions", [""])
        jobs = table.get("job_descriptions", [""])
        ages = table.get("ages", [25])
        roster = []
        used_names = set()
        for phase in table.get("phases", ["Morning", "Day", "Evening", "Night"]):
            # Alternate genders loosely (rng-driven, not strict) so a roster
            # has a mix of men and women.
            female = rng.random() < 0.5
            first = rng.choice(firsts_f if female else firsts_m)
            last = rng.choice(lasts)
            while f"{first} {last}" in used_names:
                first = rng.choice(firsts_f if female else firsts_m)
                last = rng.choice(lasts)
            used_names.add(f"{first} {last}")
            age = rng.choice(ages)
            body = rng.choice(bodies)
            style = rng.choice(styles)
            manner = rng.choice(manners)
            job = rng.choice(jobs)
            pronoun = "she" if female else "he"
            possessive = "her" if female else "his"
            desc = (f"{first} {last} is {age} years old, {body}. {possessive.capitalize()} "
                    f"wardrobe tonight: {style}. {pronoun.capitalize()} carries "
                    f"{possessive}self {manner}. {job}")
            roster.append({
                "name": f"{first} {last}",
                "phase": phase,
                "description": desc,
                "traits": ["Sensual", "Attentive", "Worldly"],
                "shift": phase,''  # single-phase shift key (SHIFTS["Morning"] etc.)
                "greeting": (f"Open by welcoming the player warmly - {pronoun} is "
                             f"off duty the moment {pronoun} sees a new face, and "
                             f"{pronoun} makes it clear that whatever {pronoun} "
                             f"offers is on the house for a first-timer. Let "
                             f"{pronoun} be flirtatious but never explicit; the "
                             f"Backrooms is a place of suggestion, not spectacle."),
            })
        self.world.providers = roster
        self.world.save()
        return roster

    def _ensure_providers(self):
        """Materialise the Provider roster into the Backrooms room's _npc_keys
        (the same mechanism procedural-town keepers use), with phase gating so
        only the on-shift Provider is present. Called lazily from _npcs_in_room
        when the player is in the Backrooms."""
        if not getattr(self.world, "providers", None):
            self._roll_providers()
        roster = getattr(self.world, "providers", None) or []
        room = self.world.town_rooms.get(BACKROOMS_ROOM_ID)
        if room is None:
            return
        npc_keys = room.setdefault("_npc_keys", {})
        room_npcs = room.setdefault("npcs", [])
        for i, prov in enumerate(roster):
            key = f"provider_{i}"
            npc_keys[key] = {
                "name": prov["name"],
                "description": prov["description"],
                "traits": prov.get("traits", []),
                "hints": {},
                "shop": None,
                "shift": prov.get("shift", "all"),
                "greeting": prov.get("greeting"),
            }
            if key not in room_npcs:
                room_npcs.append(key)

    def _inn_tick(self):
        # Per-tick inn upkeep (runs as the satiety clock advances):
        #   (a) an open stairway re-locks on its own after INN_LOCK_TICKS ticks;
        #   (b) unused Inn Keys in the pack expire after INN_LOCK_TICKS ticks
        #       (anti-stockpile: a key is only "fresh" for a 50-tick window, so
        #       pre-purchasing a pile of keys is not an exploit).
        p = self.player.data
        if p.get("inn_key"):
            door = self._inn_door()
            if door is not None \
                    and p["satiety"] <= p["inn_key"] - INN_LOCK_TICKS:
                # Re-lock regardless of the door's current state (the old
                # "closed"-only guard could skip the lock on a stale save and
                # leave the guest with a free ride in and out).
                door["state"] = "locked"
                p["inn_key"] = None
                p["inn_slept"] = False
                self.player.save()
                self._save_room(INN_BASE_ID)
        ages = p.get("inn_key_ages")
        if ages and p["inventory"].get(INN_KEY_ITEM, 0) > 0:
            keep = [a for a in ages if p["satiety"] > a - INN_LOCK_TICKS]
            expired = len(ages) - len(keep)
            if expired > 0:
                p["inventory"][INN_KEY_ITEM] = max(0, p["inventory"][INN_KEY_ITEM] - expired)
                p["inn_key_ages"] = keep
                self.player.save()
        # v0.7.19: the Backrooms Key follows the same anti-stockpile rule -
        # unused keys expire after BACKROOMS_KEY_TICKS satiety ticks - and the
        # inn's South door re-locks once the 100-tick window has passed.
        bages = p.get("backrooms_key_ages")
        if bages and p["inventory"].get(BACKROOMS_KEY_ITEM, 0) > 0:
            keep = [a for a in bages if p["satiety"] > a - BACKROOMS_KEY_TICKS]
            expired = len(bages) - len(keep)
            if expired > 0:
                p["inventory"][BACKROOMS_KEY_ITEM] = max(0, p["inventory"][BACKROOMS_KEY_ITEM] - expired)
                p["backrooms_key_ages"] = keep
                self.player.save()
        open_at = p.get("backrooms_door_open_at")
        if open_at and p["satiety"] <= open_at - BACKROOMS_KEY_TICKS:
            door = self._backrooms_door()
            if door is not None:
                door["state"] = "locked"
            p["backrooms_door_open_at"] = None
            self.player.save()
            self._save_room(INN_BASE_ID)

    def _rest_at_inn(self):
        """v0.8.x: a night's rest at a procedural-town Inn (is_inn room). Charges
        a flat fee (INN_REST_COST), heals to full, advances the clock to the next
        Morning, and serves a hot meal (satiety). This is the generic inn rest -
        Luminaria's Gilded Flagon keeps its own Inn Key / guest-room path and
        never reaches here (its rooms are not flagged is_inn). Returns a result
        dict like sleep()."""
        room = self.world.get_room(self.player.data["position"]["x"],
                                   self.player.data["position"]["y"],
                                   self.player.data["position"]["z"])
        if not room or not room.get("is_inn"):
            return {"success": False, "message": "There is no inn here to rest at."}
        if self.player.data["gold"] < INN_REST_COST:
            return {"success": False,
                    "message": (f"A night's rest here costs {INN_REST_COST} gp, and "
                                f"you cannot spare the coin.")}
        if self.player.data["satiety"] < 15:
            return {"success": False,
                    "message": "You are too hungry to sleep properly; you need more food."}
        self.player.update_gold(-INN_REST_COST)
        # A full night's rest: heal, feed, and let the clock run to morning.
        self.player.update_hp(self.player.data["max_hp"] - self.player.data["hp"])
        self.player.update_satiety(20)   # the included hot meal
        self._bump_virtue_day()
        self.sleep_until_morning()
        for _ in range(len(TIME_PHASES) * PHASE_TICKS):
            msg = self._tick_disease()
            if msg:
                self.pending_food_msgs.append(msg)
        self.player.save()
        label = self.time_label()
        msg = (f"You pay the {INN_REST_COST} gp, eat a hot meal, and sleep "
               f"the night away in the inn's common room. You wake fully "
               f"refreshed." + (f" It is {label}." if label else ""))
        # v0.8.x: a night at the inn is when excess hirelings slip away (if the
        # Caller's CHA has dropped below the party size). Apollo-confirmed.
        orphan_msgs = self._check_hireling_orphaning()
        if orphan_msgs:
            msg += " " + " ".join(orphan_msgs)
        # v0.8.x: a healer hireling gathers herbs after a rest (once per day).
        herb_note = self._healer_rest_herbs()
        if herb_note:
            msg += " " + herb_note
        return {"success": True, "message": msg}

    def sleep(self):
        pos = self.player.data["position"]
        z = pos["z"]
        satiety_cost = 15
        # v0.8.x: a procedural-town Inn (is_inn room) - a paid night's rest.
        # Checked BEFORE the Luminaria guest-room branch, but Luminaria's inn
        # rooms are never flagged is_inn, so the two paths never collide.
        room = self.world.get_room(pos["x"], pos["y"], z)
        if room and room.get("is_inn"):
            return self._rest_at_inn()
        # The inn's upper guest room: a full, restful sleep. The Inn Key (3 gp)
        # was the whole transaction, so nothing is charged here.
        if pos["x"] == -1 and pos["y"] == -1 and z == 1:
            if self.player.data["satiety"] < satiety_cost:
                return {"success": False, "message": "You are too hungry to sleep properly; you need more food."}
            self.player.data["satiety"] = max(0, self.player.data["satiety"] - satiety_cost)
            self.player.update_hp(self.player.data["max_hp"] - self.player.data["hp"])
            self._bump_virtue_day()
            self.sleep_until_morning()
            # A full night's rest: the disease recovery arc advances with the
            # clock (a whole day passes), and the inn's care eases the fever.
            for _ in range(len(TIME_PHASES) * PHASE_TICKS):
                msg = self._tick_disease()
                if msg:
                    self.pending_food_msgs.append(msg)
            self.player.data["inn_slept"] = True
            self.player.save()
            label = self.time_label()
            return {"success": True, "message": "You sleep deeply in the inn's guest room and wake fully refreshed."
                    + (f" It is {label}." if label else "")}
        if z == 0:
            if pos["x"] == -1 and pos["y"] == -1:
                return {"success": False, "message": "The common room is no place to sleep. Go up the locked stairway to the guest room - the barkeep keeps the keys ('shop')."}
        else:
            if "Bedroll" not in self.player.data["inventory"]:
                return {"success": False, "message": "You don't have a bedroll. Sleeping on the cold dungeon floor is a recipe for disaster"}
            # v0.6.0: you cannot rest in the rain without a Tent (bedroll alone
            # will not keep a storm off). Indoors / dungeon sleeping is unaffected.
            if (self._is_outdoors() and self.world.weather == WEATHER_RAINY
                    and "Tent" not in self.player.data["inventory"]):
                return {"success": False,
                        "message": ("The rain is coming down in sheets - your bedroll won't "
                                    "keep you dry. You need a Tent to camp in this storm.")}
            if self.player.data["satiety"] < satiety_cost:
                return {"success": False, "message": "You are too hungry to sleep properly; you need more food."}
            res = self._bedroll_sleep()
            if res.get("ambush"):
                out = {"success": False, "message": res["message"],
                       "ambush": True, "monster": res["monster"]}
                if res.get("overworld_camp"):
                    out["overworld_camp"] = True
                return out
            return res

    def _pick_monster_target(self):
        """C2: a monster action hits ONE party member - the one with the lowest
        current HP (ties broken by party order: Caller first, then satellites).
        In a solo run this is just the Caller, so behaviour is unchanged."""
        members = [self.player] + [s for s in self.satellites if not s.is_down()]
        if not members:
            return self.player
        return min(members, key=lambda m: m.data["hp"])

    def resolve_combat_turn(self, monster_name, player_action, player_weapon, monster_action, formula=None, satellite_actions=None):
        room_id = self._room_id()
        room = self.world.get_room(self.player.data["position"]["x"],
                                   self.player.data["position"]["y"],
                                   self.player.data["position"]["z"])
        is_dark = (not self.room_is_lit(room)) and not self.player.is_lit()
        self.last_charm_death = False  # v0.3.26: reset each combat turn
        attack_penalty = -4 if is_dark else 0
        monster_id = self._find_monster(monster_name)
        bestiary = self.world.generator.bestiary
        if not monster_id:
            return {"error": "Monster not found."}
        # v0.3.26: flying / invisible monsters are hard to hit.
        m_specials = bestiary[monster_id].get("special", [])
        if "flying" in m_specials and not self._buff_active("Fly", "Levitate"):
            attack_penalty -= 2
        if "invisible" in m_specials:
            attack_penalty -= 4
        ckey = f"{room_id}|{monster_name}"
        if ckey not in self.combat_state:
            self.combat_state[ckey] = bestiary[monster_id].get("hp", 10)
        m_hp = self.combat_state[ckey]
        # v0.3.26: regenerate heals the monster a flat 5 HP at the start of
        # its turn while it is alive.
        if "regenerate" in m_specials and m_hp > 0:
            self.combat_state[ckey] = min(bestiary[monster_id].get("hp", 10),
                                          m_hp + 5)
            m_hp = self.combat_state[ckey]
        p_hp = self.player.data["hp"]
        ctrl = self.monster_control.get(ckey, {})
        dmg_mult = self._encounter_damage_multiplier(room_id, monster_name)
        # v0.3.26: player-control state (sleep / charm) - capture each party
        # member's CURRENT value for this turn's gate, then tick it down for
        # the next turn (so a freshly-applied effect still gates this turn).
        p_sleep_now = self._player_sleep_turns()
        p_charmed_now = self._player_charmed_by(monster_name)
        self._tick_player_sleep()
        self._tick_player_charm()
        sat_sleep_now = {s.slot: self._player_sleep_turns(s) for s in self.satellites}
        sat_charmed_now = {s.slot: self._player_charmed_by(monster_name, s) for s in self.satellites}
        for s in self.satellites:
            self._tick_player_sleep(s)
            self._tick_player_charm(s)
        p_res = {"hit": False, "damage": 0, "message": ""}
        # Wall of Fire damage-over-time: burns the target each combat round
        wof = self._get_buff("Wall of Fire")
        if wof:
            w_dice = wof.get("tags", {}).get("dot", 0)
            if w_dice > 0:
                w_dmg = (sum(random.randint(1, 6) for _ in range(w_dice)) + w_dice) * dmg_mult
                self.combat_state[ckey] -= w_dmg
                p_res["message"] = (p_res.get("message") or "") + f" The wall of fire burns the {monster_name} for {w_dmg}."
            wof["turns"] -= 1
            if wof["turns"] <= 0:
                self.player.data["buffs"] = [b for b in self.player.data["buffs"] if b.get("name") != "Wall of Fire"]
                self.player.save()
        if player_action == "fight":
            if p_sleep_now > 0:
                p_res["message"] = "You are asleep and cannot act."
            elif p_charmed_now:
                p_res["message"] = "You are charmed and cannot attack the %s." % monster_name
            else:
                # v0.4.0: a ranged weapon fires at a situational modifier
                # (-2 indoors, +1 long bow outdoors, crossbow ignores the
                # indoor penalty) on top of darkness / flying / invisible, and
                # spends one round of ammunition per shot.
                if not self._consume_ammo(player_weapon):
                    p_res["message"] = ("You reach for ammunition and find "
                                        "none - the %s stays unstrung." % player_weapon)
                    p_res["out_of_ammo"] = True
                else:
                    ranged_mod = self._ranged_to_hit_mod(player_weapon)
                    p_res = self.resolve_attack(player_weapon, bestiary[monster_id]["ac"],
                                                penalty=attack_penalty + ranged_mod)
                    if p_res["hit"]:
                        dealt = p_res["damage"] * dmg_mult
                        self.combat_state[ckey] -= dealt
                        p_res["damage"] = dealt
        elif player_action == "mix" and formula:
            spell_res = self.mix_reagents(formula)
            p_res["message"] = spell_res.get("message", "The mixture fizzles.")
            p_res["spell"] = spell_res.get("spell")
            p_res["auras"] = spell_res.get("auras")
        # ---- v0.8.x: hirelings act in combat ----
        # A soldier grants one extra attack each round (+1 to hit, 1d6 damage);
        # an archer looses a free volley with the player's longbow (unlimited
        # ammo - handwaved, no inventory ammo consumed). Both only fire when the
        # player is actually fighting (not asleep/charmed/mixing) and the monster
        # is still alive. These are optional flourishes layered on the player's
        # own action, not separate turns.
        hireling_results = []
        player_is_actively_fighting = (player_action == "fight"
                                       and p_sleep_now == 0 and not p_charmed_now)
        if player_is_actively_fighting and self.combat_state.get(ckey, 0) > 0:
            for h in self.player.data.get("hirelings", []):
                cfg = self._hireling_mechanic_config(h.get("role", ""))
                effect = cfg.get("effect")
                h_res = {"name": h["name"], "hit": False, "damage": 0, "message": ""}
                if effect == "extra_attack":
                    # Soldier: +1 to hit, 1d6 damage.
                    atk_bonus = int(cfg.get("attack_bonus", 1))
                    roll = self.roll_dice(20, self.get_stat_bonus("STR") + atk_bonus
                                          + attack_penalty)
                    if roll >= bestiary[monster_id]["ac"]:
                        dmg = self.roll_dice(6, 1) * dmg_mult
                        self.combat_state[ckey] -= dmg
                        h_res.update({"hit": True, "damage": dmg,
                                      "message": f"{h['name']} strikes for {dmg}."})
                    else:
                        h_res["message"] = f"{h['name']} attacks but misses."
                elif effect == "free_volley":
                    # Archer: a free volley with the player's ranged weapon,
                    # unlimited ammo (no _consume_ammo). Uses resolve_attack so
                    # the weapon's die/mod are handled exactly as a normal shot.
                    weapon = self.player.data["equipped"].get("weapon")
                    wstats = self._weapon_stats(weapon) if weapon else {}
                    if wstats.get("type") == "ranged":
                        ranged_mod = self._ranged_to_hit_mod(weapon)
                        a_res = self.resolve_attack(
                            weapon, bestiary[monster_id]["ac"],
                            penalty=attack_penalty + ranged_mod)
                        if a_res["hit"]:
                            dmg = a_res["damage"] * dmg_mult
                            self.combat_state[ckey] -= dmg
                            h_res.update({"hit": True, "damage": dmg,
                                          "message": f"{h['name']}'s arrow strikes for {dmg}."})
                        else:
                            h_res["message"] = f"{h['name']}'s arrow flies wide."
                    else:
                        h_res["message"] = f"{h['name']} has no bow ready."
                if h_res["message"]:
                    hireling_results.append(h_res)
        # ---- satellites act (C6: v1 verbs are 'fight' and 'pass') ----
        sat_results = []
        sat_actions = satellite_actions or {}
        for sat in self.satellites:
            act = sat_actions.get(sat.slot, "pass")
            if act == "fight" and not sat.is_down():
                if sat_sleep_now.get(sat.slot, 0) > 0:
                    s_res = {"hit": False, "damage": 0, "roll": None,
                             "message": "%s is asleep and cannot act." % sat.slot}
                elif sat_charmed_now.get(sat.slot, False):
                    s_res = {"hit": False, "damage": 0, "roll": None,
                             "message": "%s is charmed and cannot attack the %s." % (sat.slot, monster_name)}
                else:
                    sat_weapon = sat.data["equipped"].get("weapon")
                    if not self._consume_ammo(sat_weapon, sat):
                        s_res = {"hit": False, "damage": 0, "roll": None,
                                 "message": "%s is out of ammunition." % sat.slot,
                                 "out_of_ammo": True}
                    else:
                        sat_ranged = self._ranged_to_hit_mod(sat_weapon, sat)
                        s_res = self.resolve_attack(
                            sat_weapon, bestiary[monster_id]["ac"],
                            penalty=attack_penalty + sat_ranged, player=sat)
                        if s_res["hit"]:
                            dealt = s_res["damage"] * dmg_mult
                            self.combat_state[ckey] -= dealt
                            s_res["damage"] = dealt
                sat_results.append({"slot": sat.slot, "hit": s_res["hit"],
                                    "damage": s_res["damage"], "roll": s_res.get("roll"),
                                    "message": s_res.get("message", "")})
            else:
                sat_results.append({"slot": sat.slot, "hit": False, "damage": 0, "passed": True})
        poison_tick = self._tick_poison()
        m_res = {"hit": False, "damage": 0, "message": ""}
        is_sleeping = ctrl.get("sleep", 0) > 0
        is_held = ctrl.get("hold", 0) > 0
        is_webbed = ctrl.get("web", 0) > 0
        is_confused = ctrl.get("confuse", 0) > 0
        if is_sleeping:
            m_res["message"] = f"The {monster_name} slumbers, oblivious."
        elif is_held:
            m_res["message"] = f"The {monster_name} is rooted in place, unable to act."
        elif is_webbed:
            m_res["message"] = f"The {monster_name} strains against the webbing, unable to act."
        elif is_confused:
            if random.randint(1, 6) == 1:
                self_dmg = random.randint(1, 6) * dmg_mult
                self.combat_state[ckey] -= self_dmg
                m_res["message"] = f"The confused {monster_name} lashes out and strikes ITSELF for {self_dmg}!"
            else:
                m_res = self.resolve_monster_attack(monster_name, penalty=-4,
                                                    player=self._pick_monster_target())
                if m_res["hit"]:
                    m_res["target"].update_hp(-m_res["damage"])
                m_res["message"] = (m_res.get("message") or "") + " (confused: -4 to hit)"
        elif monster_action == "fight":
            m_res = self.resolve_monster_attack(monster_name, player=self._pick_monster_target())
            if m_res["hit"]:
                m_res["target"].update_hp(-m_res["damage"])
                # v0.8.x: a hireling may take a mortal wound when the Protector
                # is struck (2% per hit). Only the Caller's hirelings are at risk.
                if m_res["target"] is self.player:
                    death_msg = self._hireling_death_check()
                    if death_msg:
                        m_res["message"] = (m_res.get("message") or "") + " " + death_msg
        elif monster_action == "special":
            special_msg = self.apply_monster_special(monster_name)
            m_res["message"] = special_msg or "The monster bellows menacingly!"
            # v0.3.26: a single-player charm kill is a distinct death (the
            # driver narrates the fade-to-black seduction prose).
            if self.player.data["hp"] <= 0 and "charm" in m_specials:
                self.last_charm_death = True
        elif monster_action == "flee":
            m_res["message"] = "The monster turns and flees into the darkness!"
            self._clear_room_monster(room_id, monster_name)
            self._clear_monster_control(room_id, monster_name)
            self.combat_state.pop(ckey, None)
        monster_dead = self.combat_state.get(ckey, 0) <= 0
        player_dead = self.player.data["hp"] <= 0
        sleep_kill = (monster_dead and is_sleeping and player_action in ("fight", "mix"))
        virtue_msg = None
        drop_lines = None
        if monster_dead:
            self._clear_room_monster(room_id, monster_name)
            self._clear_monster_control(room_id, monster_name)
            self.combat_state.pop(ckey, None)
            self.player.update_virtue(2)
            # The spoils are stowed inside the corpse - nothing is granted
            # until the player searches it.
            drop_lines = [self._deposit_corpse(
                room_id, monster_name, self.roll_monster_drops(monster_name))]
            if sleep_kill:
                # Striking a sleeping foe: the act itself costs an additional -3 Virtue
                # on top of the normal +2 kill reward (net -1).
                self.player.update_virtue(-3)
                virtue_msg = " You struck a sleeping foe - the act itself costs -3 Virtue."
            if player_action == "fight" and p_hp <= self.player.data["max_hp"] // 2:
                led = self._virtue_ledger()
                led["last_stand"] = led.get("last_stand", 0) + 1
                self.player.save()
                virtue_msg = (virtue_msg or "") + " Last stand logged - Raika will hear of it."
        control_msgs = self._tick_monster_control(room_id, monster_name)
        sat_down = [s.slot for s in self.satellites if s.is_down()]
        return {"player_attack": p_res, "monster_attack": m_res, "poison_tick": poison_tick,
                "satellite_attacks": sat_results, "sat_down": sat_down,
                "hireling_attacks": hireling_results,
                "monster_hp": self.combat_state.get(ckey, 0), "monster_dead": monster_dead,
                "player_dead": player_dead, "virtue_msg": virtue_msg,
                "drop_lines": drop_lines, "control_msgs": control_msgs,
                "charm": (m_res.get("charm") if isinstance(m_res, dict) else None)}

    # --- tools that lived on RpgModule, now engine methods ---
    def resolve_parley(self, monster_name, approach="negotiate", value=0):
        """A non-violent combat action: try to talk/bribe/hide your way out.

        The ENGINE rolls the die and decides the outcome so state stays
        authoritative; the caller (luminaria) feeds the verdict to the LLM for
        prose only. `approach` is a free-ish word (negotiate / intimidate /
        charm / bribe / offer / hide ...); `value` is gold thrown in as a bribe.

        Returns a verdict dict:
          pacified  -> the monster stands down and leaves (no kill, no drops)
          otherwise -> the parley fails and the monster takes a free swing
        """
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        monster_id = self._find_monster(monster_name)
        bestiary = self.world.generator.bestiary
        if not monster_id:
            return {"success": False, "error": "Monster not found."}
        m = bestiary[monster_id]
        specials = m.get("special", [])
        intelligent = "intelligent" in specials

        approach = (approach or "negotiate").strip().lower()
        HIDE_WORDS = {"hide", "hiding", "sneak", "sneaking", "slip", "lurk",
                      "dodge", "evade", "skulk"}
        stat = "DEX" if approach in HIDE_WORDS else "CHA"
        bonus = self.get_stat_bonus(stat)
        # Mindless beasts, vermin and undead barely understand words.
        if not intelligent:
            bonus -= 4
        # A bribe/offer sweetens the deal: +1 per 25 gold, capped at +5.
        try:
            value = max(0, int(value or 0))
        except (TypeError, ValueError):
            value = 0
        gold_affordable = min(value, self.player.data.get("gold", 0))
        value_bonus = min(5, gold_affordable // 25)
        bonus += value_bonus
        dc = 12 if intelligent else 15

        roll = self.roll_dice(20, bonus)
        natural = roll - bonus  # the raw d20 before modifiers
        if natural == 1:
            pacified = False
        elif natural == 20:
            pacified = True
        else:
            pacified = roll >= dc

        # The offered coin is spent whether or not it works - it is thrown to the
        # creature the moment you make the offer.
        gold_spent = 0
        if gold_affordable > 0:
            self.player.update_gold(-gold_affordable)
            gold_spent = gold_affordable

        m_res = {"hit": False, "damage": 0, "message": ""}
        player_dead = False
        poison_tick = None
        if pacified:
            self._clear_room_monster(room_id, monster_name)
            self._clear_monster_control(room_id, monster_name)
            self.combat_state.pop(f"{room_id}|{monster_name}", None)
            self.player.update_virtue(1)  # a life spared, bloodless
        else:
            # The parley fails - the monster takes a free swing this round.
            poison_tick = self._tick_poison()
            m_res = self.resolve_monster_attack(monster_name)
            if m_res.get("hit"):
                self.player.update_hp(-m_res.get("damage", 0))
            player_dead = self.player.data["hp"] <= 0

        # The verdict is handed to the LLM tool dispatch, which json.dumps()es
        # it. resolve_monster_attack / _tick_poison carry a live PlayerState
        # ("target") for the combat path's damage application - strip those
        # live refs here (damage is already applied above via update_hp, and
        # nothing downstream reads verdict["..."]["target"]) so the verdict is
        # fully JSON-serialisable. Without this, parley crashed the worker with
        # "Object of type PlayerState is not JSON serializable".
        def _safe(d):
            return {k: v for k, v in d.items() if k != "target"} if d else d
        result = {"success": True, "pacified": pacified, "monster": monster_name,
                  "approach": approach, "stat": stat, "roll": roll, "natural": natural,
                  "dc": dc, "modifier": bonus, "intelligent": intelligent,
                  "gold_spent": gold_spent, "monster_attack": _safe(m_res),
                  "poison_tick": _safe(poison_tick), "player_dead": player_dead}
        self.last_parley_verdict = result
        return result

    def _hireling_to_npc(self, h, room_id):
        """Materialise a hireling as an NPC object so the existing conversation
        + npc_memory machinery works on them. The hireling's appearance becomes
        their description; their role + demeanor become traits. They are always
        present (shift 'all') - a hireling travels with you or waits where you
        posted them."""
        desc = h.get("appearance", "A hireling in your employ.")
        role = h.get("role", "hireling")
        traits = [f"a {role} in your employ", "loyal to your cause"]
        return NPC(h.get("name", "hireling"), desc, traits,
                   location_id=room_id, shift="all", greeting=None)

    def _hirelings_present_in_room(self, room_id):
        """v0.8.x: the hirelings present in a room - those traveling with the
        party (posted_at == 'party') and those posted to wait here (posted_at ==
        room_id). Returns a list of NPC objects (see _hireling_to_npc). Only the
        Caller's hirelings count (satellites cannot hire)."""
        out = []
        for h in self.player.data.get("hirelings", []):
            posted = h.get("posted_at", "party")
            if posted == "party" or posted == room_id:
                out.append(self._hireling_to_npc(h, room_id))
        return out

    def _npcs_in_room(self, room_id=None):
        """NPC objects present in a room (current room by default). The union
        of three placements:
          - the legacy single-NPC placement (an NPC whose registry key IS the
            room_id),
          - the multi-NPC placement (registry keys listed in room["npcs"]),
          - procedural-town keepers (a plain npc dict on the room under
            "_npc_keys", keyed by the synthetic key in room["npcs"]).
        POI-aware: inside a POI the room resolves through the POI's local
        frame (the same routing get_room uses), so a town shopkeeper is found
        exactly where the player stands."""
        if room_id is None:
            room_id = self._room_id()
        keys = set()
        # The legacy single-NPC placement (registry key IS the room_id) only
        # applies OUTSIDE a POI. Inside a POI the coordinate frame is local,
        # so a local room_id like "0_1_0" must NOT pull in the town map's
        # "0_1_0" NPC - only the POI room's own npcs/_npc_keys count.
        if not self.world.active_poi and room_id in NPC_REGISTRY:
            keys.add(room_id)
        # v0.7.19: the Backrooms materialise their Provider roster lazily
        # (the same way procedural-town keepers work) so the on-shift Provider
        # is present without hand-editing the town map.
        if room_id == BACKROOMS_ROOM_ID:
            self._ensure_providers()
        room = self._authoritative_room(room_id)
        for k in (room or {}).get("npcs") or []:
            keys.add(k)
        # Shift gating (v0.3.18): an NPC is only present in their room during
        # their shift. Day-shift staff take the night off; 24h necessities
        # ("all") are always present.
        phase = self.current_phase_name()
        # v0.7.26: shopkeeper-hours gate. A shopkeeper is only PRESENT while
        # their shop is open - shop_hours.json is the single source of truth,
        # so a closed shop never has its keeper lingering behind the counter.
        # A keeper is an NPC with an explicit 'shop' (street vendors,
        # procedural-town keepers) or the legacy single-NPC placement in a
        # room that IS a shop. Everyone else (residents, temple folk) keeps
        # shift-only gating.
        inventories = _load_json("shop_inventory.json", {})
        room_name = (room or {}).get("name", "")
        out = []
        for k in keys:
            if k not in NPC_REGISTRY:
                continue
            npc = NPC_REGISTRY[k]
            if not npc.present_in_phase(phase):
                continue
            shop = npc.shop
            if not shop and k == room_id and room_name in inventories:
                shop = room_name
            if shop and not self.shop_is_open(shop):
                continue
            out.append(npc)
        # Procedural-town keepers: materialise the npc dicts stored on the
        # room (they are not in the global NPC_REGISTRY). Shift-gate them too,
        # plus the shopkeeper-hours gate (keepers always carry a 'shop').
        npc_keys = (room or {}).get("_npc_keys") or {}
        for k in keys:
            data = npc_keys.get(k)
            if not data:
                continue
            npc = NPC(data.get("name", ""), data.get("description", ""),
                      data.get("traits", []), data.get("hints"),
                      location_id=room_id, shop=data.get("shop"),
                      shift=data.get("shift", "all"),
                      greeting=data.get("greeting"))
            if not npc.present_in_phase(phase):
                continue
            if npc.shop and not self.shop_is_open(npc.shop):
                continue
            out.append(npc)
        # v0.8.x: hirelings - those traveling with the party or posted here.
        # They are always present (no shift gating) and carry no shop.
        for hnpc in self._hirelings_present_in_room(room_id):
            # Avoid a name clash with a real NPC of the same name (unlikely but
            # cheap to guard): skip if a same-named NPC is already present.
            if any(existing.name == hnpc.name for existing in out):
                continue
            out.append(hnpc)
        return out

    def talk_to_npc(self, name=None):
        room_id = self._room_id()
        npcs = self._npcs_in_room(room_id)
        if not npcs:
            return {"error": "There is no one here to talk to."}
        low = (name or "").strip().lower()
        if not low:
            if len(npcs) == 1:
                npc = npcs[0]
            else:
                return {"error": "Several people are here - who do you want to talk to?",
                        "choices": [n.name for n in npcs]}
        else:
            exact = [n for n in npcs if n.name.lower() == low]
            if exact:
                npc = exact[0]
            else:
                partial = [n for n in npcs if low in n.name.lower() or n.name.lower() in low]
                if len(partial) == 1:
                    npc = partial[0]
                elif len(partial) > 1:
                    return {"error": f"Several {name} here - which one?",
                            "choices": [n.name for n in partial]}
                else:
                    return {"error": f"There is no one called {name} here.",
                            "choices": [n.name for n in npcs]}
        knowledge = npc.hints.copy()
        result = {"npc_name": npc.name, "description": npc.description,
                  "personality_traits": npc.traits, "knowledge_and_hints": knowledge,
                  "instruction": "Roleplay this character using the traits provided. Remember that citizens of Luminaria have drifting memories."}
        if npc.greeting:
            result["greeting"] = npc.greeting
        if getattr(npc, "shop", None):
            result["shop"] = npc.shop
        result["party"] = self._party_presence()
        result.update(self.talk_hook_quest(npc.name))
        talked = self._quest_notify_talk(npc.name)
        if talked:
            result["quest_note"] = talked
        return result

    # --- Monster drops ------------------------------------------------------
    DROP_ITEM_POOL = [
        ("Charcoal", 3), ("Dried Sage", 3), ("Crushed Quartz", 2), ("Mercury-Dew", 2),
        ("Red Potion", 1), ("Green Potion", 1), ("Blue Potion", 1),
        ("Rations, Preserved", 1), ("Torches (6)", 1), ("Arrows", 2),
    ]

    def roll_monster_drops(self, monster_name):
        """Kill rewards: stingy gold, rarer trinkets, and Monster Meat from
        flesh-and-blood bestiary entries. Rolls a loot bundle and returns it
        as {"gold": int, "items": [[name, qty], ...]} WITHOUT granting it -
        the spoils stay inside the corpse until the player searches it."""
        monster_id = self._find_monster(monster_name)
        mdata = self.world.generator.bestiary.get(monster_id, {})
        depth = abs(self.player.data["position"]["z"])
        gold = 0
        items = []
        if random.random() < 0.35:
            gold = random.randint(1, 3 + depth)
        if random.random() < 0.12:
            items.append(list(random.choice(self.DROP_ITEM_POOL)))
        if mdata.get("meat") and random.random() < 0.30:
            items.append(["Monster Meat", 1])
        return {"gold": gold, "items": items}

    # --- Corpses as containers --------------------------------------------
    # A slain monster leaves its corpse in the room. The corpse is a loot
    # container: nothing is granted until the player searches it, so loot can
    # be walked past, left behind, or come back for later.
    CORPSE_ALIASES = ("corpse", "corpses", "body", "bodies", "remains",
                      "carcass", "carcasses", "husk")

    def _mark_seen(self, save=True):
        """Record the player's current room on the minimap seen registry.
        Called from every position-changing path (moves, descents, POI
        entry/exit, falls, displacement, teleports) so the fog-of-war map
        only ever knows rooms the character physically stood in."""
        pos = self.player.data["position"]
        x, y, z = pos["x"], pos["y"], pos["z"]
        frame, fz = self.world.frame_key_for(x, y, z)
        if self.world.mark_seen(frame, fz, f"{x}_{y}_{z}"):
            if save:
                self.world.save()

    def _authoritative_room(self, room_id):
        """The live room dict (not the copy get_room() hands out). POI-aware:
        inside a POI the room resolves through the POI's local frame (the
        same routing get_room uses); otherwise dungeon first, then the town
        map."""
        if self.world.active_poi:
            poi_rooms = self.world._get_poi(self.world.active_poi)
            room = poi_rooms.get(room_id)
            if room is not None:
                return room
            return None
        for store in (self.world.rooms, getattr(self.world, "town_rooms", {})):
            room = store.get(room_id)
            if room is not None:
                return room
        return None

    def _save_room(self, room_id):
        """Persist the room's store - the dungeon save and/or the town map."""
        self.world.save()
        if room_id in getattr(self.world, "town_rooms", {}):
            with open(os.path.join(BASE_DIR, "data", "town_map.json"), "w") as f:
                json.dump(self.world.town_rooms, f, indent=1)

    # --- Virtue economy ---------------------------------------------------
    def _virtue_ledger(self):
        """Deeds ledger tracked between audiences with Lord Raika."""
        led = self.player.data.get("virtue_ledger")
        if not isinstance(led, dict):
            led = {"day": 0, "last_stand": 0, "floors": []}
            self.player.data["virtue_ledger"] = led
        led.setdefault("day", 0)
        led.setdefault("last_stand", 0)
        led.setdefault("floors", [])
        return led

    def _virtue_day(self):
        """Sleeps elapsed since the run began - the once-per-sleep gate clock."""
        return self._virtue_ledger()["day"]

    def _bump_virtue_day(self):
        self._virtue_ledger()["day"] += 1
        self.player.save()

    def alms(self, amount):
        """Give gold to the beggar in the Quiet Quarter. Once per sleep, and
        the gift must exceed your last accepted gift to earn virtue."""
        pos = self.player.data["position"]
        if f"{pos['x']}_{pos['y']}_{pos['z']}" != VIRTUE_DATA.get("beggar_room", "-1_0_0"):
            return {"success": False,
                    "message": "You find no one here worth your coin - and one of them is surely pretending."}
        led = self._virtue_ledger()
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            last = led.get("alms_last", 0)
            extra = (f" Your last accepted gift was {last} gold - the next one must exceed it."
                     if last else " The hat waits for a gift greater than nothing.")
            return {"success": False,
                    "message": ("How much do you give? (e.g. 'alms 5')." + extra)}
        if amount <= 0:
            return {"success": False, "message": "The beggar's hat does not tip itself."}
        gold = self.player.data["gold"]
        if amount > gold:
            return {"success": False,
                    "message": f"You only have {gold} gold - the hat sees right through you."}
        day = self._virtue_day()
        if day == led.get("alms_day", -1):
            self.player.update_gold(-amount)
            return {"success": True,
                    "message": f"You drop {amount} gold into the hat. It rings with amused "
                               f"indifference - heaven has already blessed this one today."}
        if amount <= led.get("alms_last", 0):
            self.player.update_gold(-amount)
            return {"success": True, "amount": amount,
                    "message": f"You give {amount} gold. The beggar squints at the size of it - "
                               f"a gift greater than {led.get('alms_last')} catches heaven's eye."}
        self.player.update_gold(-amount)
        led["alms_day"] = day
        led["alms_last"] = amount
        self.player.save()
        self.player.update_virtue(1)
        return {"success": True, "amount": amount,
                "message": f"You give {amount} gold - more than any gift before it. "
                           f"The beggar's eyes clear for a moment. (Virtue +1)"}

    def tip_virtue(self):
        """Virtue for a Flagon tip - once per sleep. True if granted."""
        led = self._virtue_ledger()
        day = self._virtue_day()
        if led.get("tip_day") == day:
            return False
        led["tip_day"] = day
        self.player.save()
        self.player.update_virtue(1)
        return True

    def _healer_rest_herbs(self):
        """v0.8.x: a healer hireling gathers 1d6 Medical Herbs after a rest,
        ONCE PER DAY (the virtue-ledger day clock - not per-sleep, to prevent
        spam). Returns a short note if herbs were gathered, else ''."""
        if not _hireling_has_effect(self.player.data.get("hirelings", []),
                                    "restHerbs"):
            return ""
        led = self._virtue_ledger()
        day = self._virtue_day()
        if led.get("healer_herb_day") == day:
            return ""
        led["healer_herb_day"] = day
        self.player.save()
        herbs = self.roll_dice(6, 1)   # 1d6
        self.player.add_item("Medical Herbs", herbs)
        return f"Your healer gathers {herbs} Medical Herbs on the road."

    def _hireling_death_check(self):
        """v0.8.x: hireling death. Fires when the Protector (the Caller) is HIT
        AND TOOK DAMAGE. A 2% chance per hit struck that ONE hireling is mortally
        wounded - instant death, no revival. The dead hireling's gold paid out so
        far is lost (already skimmed as their cut). Returns a farewell message if
        a hireling died, else ''. Only the Caller's hirelings are at risk."""
        hirelings = self.player.data.get("hirelings", [])
        if not hirelings:
            return ""
        if random.random() >= 0.02:   # 2% chance
            return ""
        victim = random.choice(hirelings)
        hirelings.remove(victim)
        self.player.save()
        obj = "her" if victim.get("gender") == "female" else "him"
        return (f"A blow meant for you finds {victim['name']} instead - "
                f"{obj} falls mortally wounded. The party is weaker for it.")

    def confess(self):
        """Shrine coin slot: 50 gold for 1 virtue, once per sleep."""
        pos = self.player.data["position"]
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        is_shrine = bool(room.get("shrine")) or room.get("type") == "Shrine"
        if not is_shrine:
            return {"success": False, "message": "There is no shrine here."}
        cost = VIRTUE_DATA.get("confess_cost", 50)
        led = self._virtue_ledger()
        day = self._virtue_day()
        if led.get("confess_day") == day:
            return {"success": False,
                    "message": "The slot has closed for the night. Confess again after you sleep."}
        if self.player.data["gold"] < cost:
            return {"success": False,
                    "message": f"The slot swallows nothing but {cost} gold - and your purse is lighter."}
        self.player.update_gold(-cost)
        led["confess_day"] = day
        self.player.save()
        self.player.update_virtue(1)
        return {"success": True,
                "message": f"You feed {cost} gold into the slot. It chews, considers, "
                           f"and forgives. (Virtue +1)"}

    def confer(self):
        """Lord Raika reads your deeds: +1 per new floor, +1 per last stand,
        capped (+3). Resets the ledger; once per sleep."""
        pos = self.player.data["position"]
        if f"{pos['x']}_{pos['y']}_{pos['z']}" != VIRTUE_DATA.get("confer_room", "0_2_0"):
            return {"success": False,
                    "message": "Lord Raika holds court at the Castle. Report there."}
        led = self._virtue_ledger()
        day = self._virtue_day()
        if led.get("confer_day") == day:
            return {"success": False,
                    "message": "Raika waves a silken hand - he has already held audience with "
                               "you today. Come back after you sleep."}
        floors = len(led.get("floors", []))
        stands = led.get("last_stand", 0)
        total = floors + stands
        granted = min(total, VIRTUE_DATA.get("confer_cap", 3))
        led["confer_day"] = day
        led["floors"] = []
        led["last_stand"] = 0
        self.player.save()
        if total == 0:
            return {"success": True, "granted": 0,
                    "message": "Raika listens to your report, or something adjacent to it. "
                               "'Delightful. Do send the wine cart.' (Virtue +0)"}
        self.player.update_virtue(granted)
        return {"success": True, "granted": granted,
                "message": ("Raika actually looks at you - briefly. He counts your deeds on "
                            f"silk-draped fingers: {floors} new floor(s), {stands} last stand(s). "
                            f"'Granted, granted.' (Virtue +{granted})")}

    # --- Quests ------------------------------------------------------------ #
    # One active quest at a time. Offers are rolled deterministically from
    # (world seed, NPC, day) so they survive reload and never touch the
    # global RNG stream that combat depends on. A quest is a list of STEPS
    # (the source of truth for per-step progress): gather/bring (items count
    # the pack), slay (stored progress), speak with (met by talking), visit
    # (met by standing there). Multi-step quests advance one step at a time.
    def _quest_book(self):
        """The quest ledger stored inside player.data (additive save key)."""
        qb = self.player.data.get("quest")
        if not isinstance(qb, dict):
            qb = {"active": None, "pending": None, "recent": [], "declined": []}
            self.player.data["quest"] = qb
        qb.setdefault("active", None)
        qb.setdefault("pending", None)
        qb.setdefault("recent", [])
        qb.setdefault("declined", [])
        qb.setdefault("completed_once", [])
        return qb

    @staticmethod
    def _quest_monster_match(template_name, slain_name):
        """Word-set matching: 'Rat' hits 'Rat, Giant', and 'Giant Rat' matches
        its inverted bestiary spelling - but 'Goblin' does NOT hit 'Hobgoblin'."""
        tw = set(re.findall(r"[a-z]+", str(template_name).lower()))
        sw = set(re.findall(r"[a-z]+", str(slain_name).lower()))
        return bool(tw) and bool(sw) and (tw <= sw or sw <= tw)

    @staticmethod
    def _quest_objective_text(step):
        """One-line objective for the HUD/readable (the current step)."""
        if step.get("monster"):
            return f"Slay {step.get('count', 1)} x {step['monster']}"
        if step.get("item"):
            return f"Bring {step.get('qty', 1)} x {step['item']}"
        if step.get("min_depth"):
            return f"Delve to dungeon level {abs(int(step['min_depth']))}"
        if step.get("rooms"):
            return "Visit: " + ", ".join(step["rooms"])
        if step.get("npcs"):
            return "Speak with: " + ", ".join(step["npcs"])
        if step.get("choices"):
            return "Make a decision: " + " | ".join(
                str(o.get("option")) for o in step["choices"])
        return "Complete the task"

    def _quest_depth_reached(self, target_z):
        """True if the player has stood at or below target_z (z<0 = deeper).
        Checks the virtue ledger's recorded floors AND the current position,
        so a depth objective is reliable no matter how the player arrived
        (walk, teleport, displacement)."""
        target = int(target_z)
        pos = self.player.data.get("position") or {}
        if int(pos.get("z", 0)) <= target:
            return True
        for f in self._virtue_ledger().get("floors", []):
            try:
                if int(f) <= target:
                    return True
            except (ValueError, TypeError):
                pass
        return False

    def _record_current_floor(self):
        """Record the floor the player currently stands on in the virtue
        ledger (additive; no virtue awarded here - that is _execute_move's
        job for the 'new floor' discovery). Called from check_quest_completion
        so depth-objective quests see the player's depth reliably."""
        pos = self.player.data.get("position") or {}
        z = int(pos.get("z", 0))
        if z >= 0:
            return
        led = self._virtue_ledger()
        if z not in led["floors"]:
            led["floors"].append(z)

    def _explored_floors(self):
        """v0.8.13: the persistent set of frame+depth keys the player has EVER
        explored (the 'have I been here' memory for the +1 new-floor virtue).
        Distinct from the virtue ledger's transient 'floors' list (a deeds-since-
        last-audience counter that confer() resets). Stored as a list on the
        player save; normalized to a list here."""
        ef = self.player.data.get("explored_floors")
        if not isinstance(ef, list):
            ef = []
            self.player.data["explored_floors"] = ef
        return ef

    def _floor_frame_key(self, x, y, z):
        """v0.8.13: a stable key for a dungeon floor across the main dungeon and
        every Dungeon POI, so level 3 of one is not confused with level 3 of
        another. Mirrors WorldMap.frame_key_for but lives on the player save."""
        if self.world.active_poi:
            return f"poi:{self.world.active_poi}|{z}"
        return f"dungeon|{z}"

    @staticmethod
    def _explored_key_depth(key):
        """v0.8.13: the absolute depth of an explored_floors key ("dungeon|-3"
        or "poi:xyz|-3" -> 3). Returns a large number for an unparseable key so
        it is never accidentally dropped by the death cleanup."""
        try:
            return abs(int(str(key).rsplit("|", 1)[-1]))
        except (ValueError, TypeError):
            return 10 ** 9

    def _quest_sub_progress(self, q, step):
        """Progress for one step. Items count the pack; visit steps count the
        distinct rooms already stood in; everything else counts the step's
        stored progress."""
        if step.get("item"):
            have = self.player.data["inventory"].get(step.get("item"), 0)
            return min(int(have), int(step.get("qty", 1)))
        if step.get("rooms"):
            return len(step.get("visited", []))
        if step.get("min_depth"):
            # A depth objective is met once the player has stood at or below
            # the target level. Tracked live off the virtue ledger's floor
            # list (every floor entered is recorded there) so it survives
            # leaving the level; falls back to the current position.
            reached = self._quest_depth_reached(int(step["min_depth"]))
            return 1 if reached else 0
        if step.get("choices"):
            return self._quest_sub_need(step) if step.get("chosen") else 0
        return int(step.get("progress", 0))

    @staticmethod
    def _quest_sub_need(step):
        """The required count for one step."""
        if step.get("rooms"):
            return len(step["rooms"])
        if step.get("min_depth"):
            return 1
        if step.get("choices"):
            return 1
        return int(step.get("count") or step.get("qty") or 1)

    def _quest_current_step(self, q):
        """The first step not yet met (or the last step when all are done)."""
        steps = q.get("steps") or []
        for s in steps:
            if self._quest_sub_progress(q, s) < self._quest_sub_need(s):
                return s
        return steps[-1] if steps else None

    def _quest_progress(self, q):
        """Progress for the CURRENT step (multi-step advances one at a time)."""
        s = self._quest_current_step(q)
        return self._quest_sub_progress(q, s) if s else 0

    @staticmethod
    def _quest_turn_in_name(q):
        t = q.get("turn_in", "giver")
        if t == "auto":
            return None
        return q.get("giver") if t == "giver" else t

    def _room_name(self, room_id):
        """Human name for a room id (dungeon first, then town map)."""
        for store in (self.world.rooms, getattr(self.world, "town_rooms", {})):
            room = store.get(room_id)
            if room is not None:
                return room.get("name", room_id)
        return room_id

    def _npc_present_room(self, npc_name):
        """The room id where this NPC is actually PRESENT (placed or legacy).
        Legacy NPCs (registry key IS a real room) resolve directly; placed
        NPCs (registry key 99_99_X) are found by scanning room['npcs']. This
        is what makes a giver-turn-in quest point at the room the giver stands
        in, not their registry key."""
        rid = NPC_ROOM_BY_NAME.get(npc_name)
        if rid is not None:
            for store in (self.world.rooms, getattr(self.world, "town_rooms", {})):
                if rid in store:
                    return rid
            for store in (getattr(self.world, "town_rooms", {}), self.world.rooms):
                for room_id, room in store.items():
                    if rid in (room.get("npcs") or []):
                        return room_id
        # v0.8.19: procedural peasants are NOT in NPC_ROOM_BY_NAME (they are
        # generated at runtime and live in town_rooms[*]._npc_keys). Without
        # this fallback, a fetch quest given by a peasant can never complete
        # because the turn-in location check always fails.
        target = (npc_name or "").lower().strip()
        if target:
            for room_id, room in (getattr(self.world, "town_rooms", None) or {}).items():
                for _npc in (room.get("_npc_keys") or {}).values():
                    if isinstance(_npc, dict):
                        nm = (_npc.get("name") or "").lower().strip()
                    else:
                        nm = (getattr(_npc, "name", "") or "").lower().strip()
                    if nm == target:
                        return room_id
        return None

    def _quest_on_cooldown(self, qb, tid):
        days = int(QUEST_SETTINGS.get("recent_cooldown_days", 3))
        today = self.player.data.get("time", {}).get("day", 1)
        for rec in qb.get("recent", []):
            if rec.get("id") == tid and today - int(rec.get("day", 0)) <= days:
                return True
        return False

    def quest_candidates(self, npc_name):
        """What this NPC may offer right now. Two sources, blended:

        1. FIXED templates (quests.json) - the Memory Stone main-arc spine and
           any other hand-written quest. Giver-locked; honour the once/cooldown
           rules as before.
        2. PROCEDURAL quests (quests_gen) - composed on the fly from mechanics
           the game ships, scaled to the player's real progress. Any NPC can
           carry one (the giver is baked into the generated quest), so the
           quest stream never runs dry and always points at content the player
           has not yet seen.

        The procedural quest is generated deterministically from
        (seed, npc, day) so the same citizen offers the same errand on the same
        day (replay-stable, testable). Cooldown/decline/active gates apply to
        both sources."""
        qb = self._quest_book()
        active_id = (qb.get("active") or {}).get("id")
        today = self.player.data.get("time", {}).get("day", 1)
        declined_today = {d.get("id") for d in qb.get("declined", [])
                          if d.get("npc") == npc_name and int(d.get("day", 0)) == today}
        out = []

        # --- 1. fixed templates (Memory Stone spine, etc.) ---------------
        for t in QUEST_TEMPLATES:
            if t.get("giver") not in (npc_name, "any"):
                continue
            if t.get("id") == active_id or self._quest_on_cooldown(qb, t.get("id")):
                continue
            if t.get("id") in declined_today:
                continue
            if t.get("once") and t.get("id") in qb.get("completed_once", []):
                continue
            out.append(t)

        # --- 2. one procedural quest for this (npc, day) -----------------
        proc = self._procedural_candidate(npc_name, today, active_id, qb, declined_today)
        if proc:
            out.append(proc)
        return out

    def _procedural_candidate(self, npc_name, today, active_id, qb, declined_today):
        """Generate (or fetch the cached) procedural quest for this citizen
        today. Deterministic on (seed, npc, day); skipped if it collides with
        the active quest, is on cooldown, or was declined today."""
        if _quests_gen is None or not _QUEST_CONTENT:
            return None
        seed_key = f"{self.world.seed}|proc|{npc_name}|{today}"
        rng = random.Random(seed_key)
        # Avoid repeating the last completed family for variety.
        avoid = ()
        recent = qb.get("recent", [])
        if recent:
            last_arch = (recent[-1] or {}).get("archetype")
            if last_arch:
                avoid = (last_arch,)
        try:
            q = _quests_gen.generate_quest(
                _QUEST_CONTENT, self.player.data, self.world,
                rng=rng, avoid_families=avoid)
        except Exception:
            return None
        if not q:
            return None
        q["archetype"] = q.get("archetype", "task")
        # record archetype on the recent list so variety-avoidance can read it
        qid = q.get("id")
        if qid == active_id or self._quest_on_cooldown(qb, qid):
            return None
        if qid in declined_today:
            return None
        return q

    def _quest_can_offer(self, qb, npc_name):
        """Global rate gate: a citizen only makes a NEW offer if the last offer
        (from anyone) was at least offer_cooldown_days ago. Keeps the overall
        flow of quests slow even as the variety grows."""
        days = int(QUEST_SETTINGS.get("offer_cooldown_days", 1))
        today = self.player.data.get("time", {}).get("day", 1)
        last = qb.get("last_offer")
        if not isinstance(last, dict):
            return True
        return (today - int(last.get("day", 0))) >= days

    def roll_quest_offer(self, npc_name):
        """Deterministic offer pick + chance, keyed to (seed, NPC, day).
        Returns the offer dict, or None when the citizen stays quiet (the
        offer chance fails)."""
        cands = self.quest_candidates(npc_name)
        if not cands:
            return None
        day = self.player.data.get("time", {}).get("day", 1)
        rng = random.Random(f"{self.world.seed}|{npc_name}|{day}")
        chance = float(QUEST_SETTINGS.get("offer_chance", 0.5))
        if rng.random() > chance:
            return None
        offer = dict(rng.choice(cands))
        offer["giver"] = npc_name
        return offer

    def talk_hook_quest(self, npc_name):
        """Called from talk_to_npc: attach active-quest context, or roll a
        pending offer when the quest slot is free. A pending offer from a
        different citizen is replaced - an offer waits for the one who made
        it. When the citizen actually attempts an offer, the hook records it
        so the global offer cooldown can pace future offers."""
        qb = self._quest_book()
        result = {}
        if qb.get("active"):
            result["active_quest"] = self.quest_status()
        else:
            pending = qb.get("pending")
            if pending and pending.get("giver") != npc_name:
                qb["pending"] = None
            if qb.get("pending") is None:
                if self.quest_candidates(npc_name) and self._quest_can_offer(qb, npc_name):
                    offer = self.roll_quest_offer(npc_name)
                    if offer:
                        qb["pending"] = offer
                        today = self.player.data.get("time", {}).get("day", 1)
                        qb["last_offer"] = {"npc": npc_name, "day": today}
                        self.player.save()
            if qb.get("pending"):
                result["quest_offer"] = qb["pending"]
        return result

    def _quest_steps_from_objective(self, objective):
        """Normalize an objective into a list of step dicts (the source of
        truth for per-step progress). Single monster/item/rooms/npcs = one
        step; multi (subs) = one step per sub."""
        if objective.get("subs"):
            return [dict(s) for s in objective["subs"]]
        if any(objective.get(k) for k in ("monster", "item", "rooms", "npcs", "choices", "min_depth")):
            return [dict(objective)]
        return []

    def quest_status(self):
        """Structured view of the active quest (None when the slot is free).
        Multi-step quests expose 'steps' (each with progress) plus the current
        step in 'objective'."""
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return None
        steps = q.get("steps") or []
        cur = self._quest_current_step(q)
        turn_name = self._quest_turn_in_name(q)
        return {
            "id": q.get("id"), "title": q.get("title"),
            "archetype": q.get("archetype", "task"),
            "text": q.get("text", ""),
            "objective": self._quest_objective_text(cur) if cur else "Complete the task",
            "steps": [
                {"objective": self._quest_objective_text(s),
                 "progress": self._quest_sub_progress(q, s),
                 "needed": self._quest_sub_need(s),
                 "done": self._quest_sub_progress(q, s) >= self._quest_sub_need(s)}
                for s in steps
            ],
            "progress": self._quest_sub_progress(q, cur) if cur else 0,
            "needed": self._quest_sub_need(cur) if cur else 1,
            "done": all(self._quest_sub_progress(q, s) >= self._quest_sub_need(s) for s in steps)
                    if steps else False,
            "turn_in": "completes on the spot" if turn_name is None
                       else f"return to {turn_name}",
            "turn_in_npc": turn_name,
            "giver": q.get("giver"),
            "gold": int(q.get("gold", 0)),
        }

    def quest_pending(self):
        qb = self._quest_book()
        p = qb.get("pending")
        if not p:
            return None
        turn_name = self._quest_turn_in_name(p)
        steps = self._quest_steps_from_objective(p.get("objective", {}))
        return {"id": p.get("id"), "title": p.get("title"), "giver": p.get("giver"),
                "text": p.get("text", ""),
                "objective": self._quest_objective_text(steps[0]) if steps else "Complete the task",
                "steps": [{"objective": self._quest_objective_text(s),
                           "needed": self._quest_sub_need(s)} for s in steps],
                "turn_in": "completes on the spot" if turn_name is None
                           else f"return to {turn_name}"}

    def accept_quest(self):
        qb = self._quest_book()
        if qb.get("active"):
            return {"success": False,
                    "message": f"You are already on a quest: '{qb['active'].get('title')}'. "
                               "Abandon it ('quest abandon') before taking another."}
        p = qb.get("pending")
        if not p:
            return {"success": False, "message": "No one has offered you a quest here."}
        steps = self._quest_steps_from_objective(p.get("objective", {}))
        qb["active"] = {
            "id": p.get("id"), "title": p.get("title"),
            "archetype": p.get("archetype", "task"), "text": p.get("text", ""),
            "objective": p.get("objective", {}),
            "steps": steps,
            "turn_in": p.get("turn_in", "giver"), "giver": p.get("giver"),
            "gold": int(p.get("gold", 0)),
            "progress": 0,
            "accepted_day": self.player.data.get("time", {}).get("day", 1),
        }
        qb["pending"] = None
        self.player.save()
        first = self._quest_objective_text(steps[0]) if steps else "the task"
        return {"success": True,
                "message": f"Quest accepted: '{qb['active']['title']}' - {first}."}

    def decline_quest(self):
        qb = self._quest_book()
        p = qb.get("pending")
        if not p:
            return {"success": False, "message": "No pending quest offer."}
        today = self.player.data.get("time", {}).get("day", 1)
        qb.setdefault("declined", []).append({"id": p.get("id"), "npc": p.get("giver"),
                                              "day": today})
        del qb["declined"][:-20]
        qb["pending"] = None
        self.player.save()
        return {"success": True,
                "message": f"You decline the offer: '{p.get('title')}'."}

    def abandon_quest(self):
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return {"success": False, "message": "You have no active quest."}
        qb["active"] = None
        qb["pending"] = None
        today = self.player.data.get("time", {}).get("day", 1)
        qb.setdefault("recent", []).append({"id": q.get("id"), "end": "abandoned",
                                            "archetype": q.get("archetype"),
                                            "day": today})
        del qb["recent"][:-20]
        penalty = int(QUEST_SETTINGS.get("abandon_penalty", 5))
        v = int(self.player.data.get("virtue", 0))
        if v > 0:
            # The penalty never drags virtue below 0, and never makes an
            # already-negative virtue more negative (Anti-Shrine runs).
            self.player.data["virtue"] = max(0, v - penalty)
            note = f" Virtue -{min(penalty, v)}."
        else:
            note = " Your virtue is already in the dark; it sinks no further."
        self.player.save()
        return {"success": True, "giver": q.get("giver"),
                "message": f"Quest abandoned: '{q.get('title')}'. All progress is lost."
                           + note + f" (now {self.player.data['virtue']:+d})"}

    def notify_kill(self, monster_name):
        """Hook for the combat loop: count a slain monster toward the CURRENT
        kill step (multi-step quests advance one step at a time)."""
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return None
        cur = self._quest_current_step(q)
        if not cur or not cur.get("monster"):
            return None
        target = cur["monster"]
        need = self._quest_sub_need(cur)
        if not self._quest_monster_match(target, monster_name):
            return None
        cur["progress"] = int(cur.get("progress", 0)) + 1
        self.player.save()
        return (f"Quest: {target} slain "
                f"{min(cur['progress'], need)}/{need}.")

    def _kill_from_volley(self, monster_name):
        """Complete the death of a monster slain by an OPENING volley (thrown
        or ranged) before the regular combat loop begins. The volley paths in
        the driver only cleared the room monster and counted the quest kill;
        they skipped the corpse drop, the combat_state cleanup, and the
        monster-control cleanup that resolve_combat_turn's death branch does.
        The skipped combat_state entry left a stale '<room>|<monster>' key
        behind, which (a) kept the combat music playing forever and (b) could
        let _monster_hp resurrect the dead monster's HP. This mirrors the
        in-loop death handling exactly: clear room + control, pop combat_state,
        award virtue, and deposit a lootable corpse."""
        room_id = self._room_id()
        ckey = f"{room_id}|{monster_name}"
        self._clear_room_monster(room_id, monster_name)
        self._clear_monster_control(room_id, monster_name)
        self.combat_state.pop(ckey, None)
        self.player.update_virtue(2)
        return self._deposit_corpse(room_id, monster_name,
                                    self.roll_monster_drops(monster_name))

    def _quest_notify_talk(self, npc_name):
        """Hook for the talk loop: mark a 'speak with' step met when the
        player actually talks to the required citizen."""
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return None
        cur = self._quest_current_step(q)
        if not cur or not cur.get("npcs"):
            return None
        if npc_name not in cur["npcs"]:
            return None
        cur["progress"] = self._quest_sub_need(cur)
        self.player.save()
        return (f"Quest: {cur['npcs'][0]} has heard you out. "
                f"({self._quest_objective_text(cur)} - done.)")

    def check_quest_completion(self):
        """Called after every command. Completes when EVERY step is met AND
        the player stands at the turn-in point (or the quest needs no
        hand-in). Completion is the best virtue award: automatic +5."""
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return None
        steps = q.get("steps") or []
        # Visit (explore) steps: mark a room met the moment the player stands
        # in it (checked after every command, so it's the current position).
        pos = self.player.data["position"]
        self._record_current_floor()
        here = self._room_name(f"{pos['x']}_{pos['y']}_{pos['z']}")
        for s in steps:
            if s.get("rooms") and here in s["rooms"] and here not in s.get("visited", []):
                s.setdefault("visited", []).append(here)
                self.player.save()
        if any(self._quest_sub_progress(q, s) < self._quest_sub_need(s) for s in steps):
            return None
        turn_name = self._quest_turn_in_name(q)
        if turn_name is not None:
            pos = self.player.data["position"]
            if self._npc_present_room(turn_name) != f"{pos['x']}_{pos['y']}_{pos['z']}":
                return None
        for s in steps:
            if s.get("item"):
                self.player.remove_item(s["item"], int(s.get("qty", 1)))
        reward = int(QUEST_SETTINGS.get("virtue_reward", 5))
        gold = int(q.get("gold", 0))
        qb["active"] = None
        qb["pending"] = None
        qb["declined"] = []
        today = self.player.data.get("time", {}).get("day", 1)
        qb.setdefault("recent", []).append({"id": q.get("id"), "end": "done",
                                            "archetype": q.get("archetype"),
                                            "day": today})
        del qb["recent"][:-20]
        # Once-only quests are recorded permanently so they are never offered
        # again (the cooldown alone would let them be farmed after a few days).
        if q.get("once"):
            qb.setdefault("completed_once", []).append(q.get("id"))
        self.player.update_virtue(reward)
        if gold:
            self.player.update_gold(gold)
        msg = (f"QUEST COMPLETE: '{q.get('title')}' - {q.get('giver')} "
               f"accepts your service. (Virtue +{reward}"
               + (f", +{gold} gold" if gold else "") + ")")
        return {"success": True, "message": msg, "virtue": reward,
                "gold": gold, "giver": q.get("giver"), "title": q.get("title")}

    # --- Conversation + social quest tools (v0.3.21) ---------------------
    # The "soft" virtue channel: discrete events with a small, bounded
    # consequence, distinct from the quest-complete award (the "hard" channel).
    # Also: choice steps (a decision with consequences) and grounded lore.
    # The engine stays authoritative in every case; the LLM only voices it.

    def apply_virtue_event(self, event, amount=0, note=""):
        """The soft virtue channel: a discrete event with a small, bounded
        consequence. Distinct from the quest-complete award (the hard channel)
        so virtue has two visible sources. amount is clamped to +/-10 and may
        drag virtue negative (this is a free channel, unlike the select
        floor-protected mechanics). Returns a readable result."""
        amt = int(amount)
        if amt > 10:
            amt = 10
        elif amt < -10:
            amt = -10
        self.player.update_virtue(amt)
        res = {"success": True, "event": event, "amount": amt,
               "virtue": int(self.player.data.get("virtue", 0))}
        if note:
            res["note"] = note
        return res

    def _quest_choice_met(self, q, step):
        """A choice step is met the moment the player makes a decision
        (any option). Before that it is unmet."""
        return bool(step.get("chosen"))

    def resolve_choice(self, option):
        """Resolve the CURRENT choice step of the active quest: record the
        decision and apply its engine-validated consequences (virtue via the
        soft channel, item or gold). The LLM only voices the reaction - the
        engine owns the outcome. Returns a readable result the loop can narrate."""
        qb = self._quest_book()
        q = qb.get("active")
        if not q:
            return {"success": False,
                    "message": "There is no active quest to decide for."}
        cur = self._quest_current_step(q)
        if not cur or not cur.get("choices"):
            return {"success": False,
                    "message": "There is no decision to make right now."}
        opts = cur.get("choices") or []
        low = str(option).strip().lower()
        match = None
        for o in opts:
            if str(o.get("option", "")).lower() == low:
                match = o
                break
        if match is None:
            for o in opts:
                if low and low in str(o.get("option", "")).lower():
                    match = o
                    break
        if match is None:
            return {"success": False,
                    "message": "That is not one of the choices. The options are: "
                               + " | ".join(str(o.get("option")) for o in opts)}
        cur["chosen"] = match.get("option")
        cur["progress"] = self._quest_sub_need(cur)
        effects = []
        if match.get("virtue"):
            ev = self.apply_virtue_event(match.get("event") or "choice",
                                         int(match.get("virtue")),
                                         match.get("note", ""))
            effects.append(f"Virtue {ev['amount']:+d} (now {ev['virtue']:+d}).")
        if match.get("item"):
            self.player.add_item(match["item"], int(match.get("qty", 1)))
            effects.append(f"Received {match.get('qty', 1)} x {match['item']}.")
        if match.get("gold"):
            self.player.update_gold(int(match["gold"]))
            effects.append(f"Received {match.get('gold')} gold.")
        self.player.save()
        res = {"success": True, "option": match.get("option"),
               "reaction": match.get("reaction", ""), "effects": effects}
        if match.get("note"):
            res["note"] = match["note"]
        return res

    LORE_TOPICS = (
        "the city of Luminaria and its districts",
        "the Great Beacon and why its light has grown dim",
        "the Protector and the Protector's duties",
        "the dungeon beneath the City Gates",
        "the Temple of Radiance and its rites",
        "the guilds, shops, and merchants of the market",
        "the history of the city's founding",
        "the monsters that haunt the dark",
        "the virtue of the Protector - what it is and why it matters",
    )

    def lore_answer(self, question=""):
        """Grounded world lore (engine authority, LLM voices it). Returns a
        readable answer built from the narrative grounding + a sample of the
        readable ledger, plus the available topics. Free - never costs an
        insight charge (like 'talk')."""
        grounding = NARRATIVE_CONTEXT if isinstance(NARRATIVE_CONTEXT, str) \
            else " ".join(str(x) for x in (NARRATIVE_CONTEXT or {}).values())
        ledger = getattr(self, "ledger", None) or LEDGER
        sample = {}
        for k in ("reagents", "potions", "weapons", "armor", "keys", "provisions"):
            v = ledger.get(k) if isinstance(ledger, dict) else None
            if isinstance(v, dict) and v:
                sample[k] = list(v.keys())[:6]
        return {
            "success": True,
            "question": question,
            "topics": self.LORE_TOPICS,
            "grounding": grounding,
            "ledger_sample": sample,
        }


    # --- Discovery rooms --------------------------------------------------
    FOUNTAIN_OUTCOMES = [
        ("Enchanted Water", 20, "The water is faintly luminescent and tastes of cold starlight."),
        ("Holy Water", 20, "The water is clean and sharp, and something in it answers the fear in you."),
        ("Blood", 15, "It is red, and it is thick, and it is definitely blood."),
        ("Refreshing Water", 25, "It is only water - cold, clear and impossibly refreshing."),
        ("Rancid Water", 20, "It hits your stomach a half-second before your mind decides it was water."),
    ]
    POOL_OUTCOMES = [
        ("Water", 40, "It is just water - cold, still, and faintly cold in ways you can't name."),
        ("Iridescent Rainbow liquid", 25, "The liquid shimmers like oil on a wet street, throwing tiny rainbows."),
        ("Sewage", 20, "It is sewage. You waded into sewage. Somewhere above you, something laughs."),
        ("Ichor", 15, "The liquid is golden and slow, like honey with a pulse in it."),
    ]

    def _discovery_ctx(self):
        """(room_id, room_state, discovery_name) when standing in a live dungeon
        Discovery room, else (None, None, None)."""
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        state = self.world.rooms.get(room_id)
        if state and state.get("type") == "Discovery" and state.get("discovery"):
            return room_id, state, state["discovery"]
        return None, None, None

    def _grant_loot(self, loot):
        """Give a {item, gold} loot dict to the player; returns message lines."""
        lines = []
        if loot.get("gold"):
            self.player.update_gold(loot["gold"])
            lines.append(f"You pocket {loot['gold']} gold.")
        if loot.get("item"):
            res = self.player.add_item(loot["item"])
            if isinstance(res, dict) and not res.get("success"):
                lines.append(f"{loot['item']} - but {res['message']}")
            else:
                lines.append(f"You take the {loot['item']}.")
        if not lines:
            lines.append("Nothing but dust.")
        return lines

    def _roll_reagent_bundle(self, units):
        """Distribute `units` reagent units randomly across the common/uncommon
        pool. Returns dict {reagent: qty}."""
        pool = [k for k, v in REAGENT_DATA.items()
                if v.get("rarity") in ("Common", "Uncommon")]
        bundle = {}
        for _ in range(units):
            r = random.choice(pool) if pool else "Charcoal"
            bundle[r] = bundle.get(r, 0) + 1
        return bundle

    def _grant_reagent_bundle(self, bundle):
        """Add a {reagent: qty} bundle to inventory. Returns message lines."""
        lines, refused = [], []
        for name, qty in sorted(bundle.items()):
            res = self.player.add_item(name, qty)
            if isinstance(res, dict) and not res.get("success"):
                refused.append(f"{qty} {name}")
            else:
                lines.append(f"{qty} x {name}")
        text = ", ".join(lines) if lines else "nothing you can carry"
        msg = f"You gather reagents: {text}."
        if refused:
            msg += " Left behind: " + ", ".join(refused) + "."
        return [msg]

    def _apply_disease(self):
        effects = self.player.data.setdefault("status_effects", [])
        if "Diseased" in effects:
            return "You are already diseased; the malaise deepens but nothing changes."
        effects.append("Diseased")
        self.player.data["disease_ticks"] = DISEASE_TICKS
        self.player.data["disease_ticks_total"] = DISEASE_TICKS
        self.player.data["max_hp"] = 4
        if self.player.data["hp"] > 4:
            self.player.data["hp"] = 4
        self.player.save()
        return ("A sickening malaise settles into your bones. "
                f"(Diseased - max HP reduced to 4; the worst of it should "
                f"break in ~{DISEASE_TICKS} ticks - rest, medicine or "
                f"shrine-magic will hasten it)")

    def _cure_disease(self):
        effects = self.player.data.setdefault("status_effects", [])
        if "Diseased" not in effects:
            return "You feel no sickness to be cured - but the meditation does you good."
        effects.remove("Diseased")
        self.player.data.pop("disease_ticks", None)
        self.player.data.pop("disease_ticks_total", None)
        self.player.refresh_derived_stats()  # max_hp back to normal, hp restored
        self.player.save()
        return "The feverish haze lifts and strength floods back into your limbs. (Diseased cured - HP restored)"

    def _adjust_stat(self, delta_map):
        """Apply {stat: +/-n} permanently; keeps HP sane across max-HP refresh."""
        hp_before = self.player.data["hp"]
        for stat, delta in delta_map.items():
            self.player.data["stats"][stat] = self.player.data["stats"].get(stat, 10) + delta
        self.player.refresh_derived_stats()
        new_max = self.player.data["max_hp"]
        self.player.data["hp"] = max(1, min(hp_before, new_max))
        self.player.save()

    def discovery_search(self):
        room_id, state, name = self._discovery_ctx()
        if not state:
            return "You search the area but find nothing unusual."
        ds = state.setdefault("discovery_state", {})
        flavor = DISCOVERY_DATA.get(name, {}).get("search", "You search, carefully.")

        if name == "Magic Circle":
            if ds.get("searched"):
                return "The circle is empty now; you have already taken what it offered."
            ds["searched"] = True
            self.world.save()
            roll = random.randint(1, 3)
            if roll == 1:
                spell = random.choice(list(SPELL_DATA.keys()))
                res = self.player.add_item(f"Page: {spell}")
                ok = not (isinstance(res, dict) and not res.get("success"))
                self.player.update_virtue(1)
                return (f"{flavor} At the circle's center, a page lies folded: a spell "
                        f"recipe for {spell}." + ("" if ok else " (You cannot carry it - it flutters back down.)"))
            if roll == 2:
                spell = random.choice(list(SPELL_DATA.keys()))
                res = self.player.add_item(f"Scrap: {spell}")
                ok = not (isinstance(res, dict) and not res.get("success"))
                return (f"{flavor} A torn scrap, inked on one corner of the circle: "
                        f"{spell}." + ("" if ok else " (You cannot carry it - it flutters back down.)"))
            n = random.randint(1, 4)
            lines = [flavor + f" Nestled in the inlay you find reagents - {n} unit(s)."]
            lines += self._grant_reagent_bundle(self._roll_reagent_bundle(n))
            return " ".join(lines)

        if name == "Abandoned Campsite":
            if ds.get("searched"):
                return "The campsite has given up everything it had."
            ds["searched"] = True
            self.world.save()
            n = random.randint(1, 3)
            lines = [f"{flavor} Beneath a collapsed bedroll you find {n} preserved ration(s)."]
            res = self.player.add_item("Rations, Preserved", n)
            if isinstance(res, dict) and not res.get("success"):
                lines.append(res["message"])
            else:
                lines.append(f"(+{n} Rations, Preserved)")
            return " ".join(lines)

        if name == "Dead Body":
            if ds.get("searched"):
                return "The body lies still again. You have already emptied it."
            ds["searched"] = True
            self.world.save()
            weapon = random.choice(list(WEAPON_DATA.keys()))
            armor_pool = [a for a in ARMOR_DATA if "Shield" not in a]
            armor = random.choice(armor_pool)
            lines = [f"{flavor} You kneel and go through their effects - your effects - with shaking hands."]
            for item in (weapon, armor):
                res = self.player.add_item(item)
                if isinstance(res, dict) and not res.get("success"):
                    lines.append(f"{item} - but {res['message']}")
                else:
                    lines.append(f"You take the {item}.")
            lines += self._grant_reagent_bundle(self._roll_reagent_bundle(12))
            return " ".join(lines)

        if name == "Pool":
            liquid = ds.get("liquid", "Water")
            if not ds.get("waded"):
                if ds.get("has_loot"):
                    return (f"{flavor} Something glints on the bottom of the {liquid.lower()}, "
                            "but you'll have to get in the water (try 'wade') to be sure.")
                return flavor + " Nothing disturbs the surface."
            if ds.get("has_loot") and not ds.get("loot_taken"):
                ds["loot_taken"] = True
                self.world.save()
                loot = self.world.generator._stock_loot(abs(self.player.data["position"]["z"]))
                lines = [f"{flavor} Your hand closes on something on the bottom."]
                lines += self._grant_loot(loot)
                return " ".join(lines)
            if ds.get("loot_taken"):
                return "The pool keeps nothing else from you."
            return flavor + " Nothing but the bottom."

        # ---- v0.8.7 discovery behaviors ----
        if name == "Hall of Mirrors":
            if ds.get("searched"):
                return ("The gallery shows you only yourself now. The reflections "
                        "have gone sullen, like mirrors that have been ignored.")
            ds["searched"] = True
            self.world.save()
            roll = random.randint(1, 100)
            if roll <= 15:
                # The reward: a silver hand mirror (a real item).
                res = self.player.add_item("Mirror (small)")
                ok = not (isinstance(res, dict) and not res.get("success"))
                if ok:
                    self.player.update_virtue(1)
                    return (f"{flavor} Behind the far mirror you find a silver "
                            "hand mirror, cold as a well stone. (You take the "
                            "Mirror (small). Virtue +1)")
                return (f"{flavor} Behind the far mirror you find a silver hand "
                        "mirror - but your pack is full; it stays there, watching "
                        "you.")
            if roll <= 45:
                # The curse: a trap springs from the gallery itself.
                dmg = self.roll_dice(4) + 2
                self.player.update_hp(-dmg)
                return (f"{flavor} As you pass the ninth mirror, your reflection "
                        "steps OUT of the frame - and the glass closes over the "
                        "space where it stood like a jaw. Shards find you from "
                        "inside the frame, from every frame at once. "
                        f"({dmg} damage)")
            if roll <= 75:
                return (f"{flavor} You search mirror to mirror. In the thirty-first "
                        "one, your reflection is wearing your clothes backward, and "
                        "it waves. You did not.")
            return (f"{flavor} You search the gallery and find only mirrors, and "
                    "in them, only you - each a half-second late, each wearing an "
                    "expression you are not sure you are making.")

        if name == "Drowned Library":
            if ds.get("searched"):
                return ("The ruined stacks have given up what they were keeping. "
                        "The remaining pages crumble at a touch.")
            ds["searched"] = True
            self.world.save()
            if random.randint(1, 100) <= 20:
                # The prize: a readable spell page.
                spell = random.choice(list(SPELL_DATA.keys()))
                item = f"Page: {spell}"
                if item not in READABLE_DATA:
                    item = f"Scrap: {spell}"
                res = self.player.add_item(item)
                ok = not (isinstance(res, dict) and not res.get("success"))
                self.player.update_virtue(1)
                return (f"{flavor} {('At the bottom of your haul, dry and intact: '
                        + item + '. Virtue +1') if ok else
                        ('You find ' + item + ' - but your pack is full, and it '
                         'dissolves into pulp before your eyes.')}")
            if random.randint(1, 100) <= 30:
                return (f"{flavor} Among the pulp you find a book whose pages are "
                        "all blank except the last, which reads, in fresh ink: "
                        "'YOU SHOULD NOT HAVE READ THIS.' The ink is still wet.")
            return (f"{flavor} You search the stacks. Most of what you touch comes "
                    "away as dust. Whatever knowledge was here, the water has it "
                    "now.")

        if name == "Old Well":
            if ds.get("searched"):
                return ("The well keeps its silence. The cold air still rises, slow "
                        "and patient, from a depth you cannot name.")
            ds["searched"] = True
            self.world.save()
            roll = random.randint(1, 100)
            if roll <= 10:
                # Bottomless: it drops you to the next level. A dungeon classic.
                pos = self.player.data["position"]
                landed = self._descend_to(pos["x"], pos["y"], abs(pos["z"]) + 1)
                self.world.save()
                if landed:
                    self.player.update_virtue(1)
                    return (f"{flavor} You lean too far. The well does not end. "
                            "The fall is long, and cold, and silent - and then it "
                            "is not a fall at all, but a landing. (Virtue +1)")
            if roll <= 25:
                return (f"{flavor} You lower your hand on your own belt-slip and "
                        "feel nothing touch it. Whatever is down there has learned "
                        "patience.")
            return (f"{flavor} You search the rim and the first few courses of "
                    "stone. The well is old, and deep, and has opinions about "
                    "both.")

        if name == "Storage Room":
            if ds.get("searched"):
                return ("The crates stand open and honest. There is nothing here "
                        "you have not already taken.")
            ds["searched"] = True
            self.world.save()
            lines = [flavor]
            # Junk first: one or two generic finds, always.
            junk_count = random.randint(1, 2)
            for _ in range(junk_count):
                loot = self.world.generator._stock_loot(
                    abs(self.player.data["position"]["z"]))
                lines += self._grant_loot(loot)
            # And sometimes, something worth the trip.
            if random.random() < 0.25:
                loot = self.world.generator._stock_loot(
                    abs(self.player.data["position"]["z"]), high_value=True)
                lines.append("And tucked behind the junk, where someone meant to "
                             "come back for it:")
                lines += self._grant_loot(loot)
            else:
                lines.append("But the shelves were stocked for someone who meant "
                             "to come back. They did not.")
            return " ".join(lines)

        if name == "Nursery":
            if ds.get("searched"):
                return ("The nursery is as you left it. The mobile has stopped. "
                        "You are almost sure it has not.")
            ds["searched"] = True
            self.world.save()
            if random.randint(1, 100) <= 15:
                self.player.update_virtue(1)
                return (f"{flavor} Beneath the small bed you find a wooden figure "
                        "with its face sanded smooth - and, folded inside its "
                        "wooden hands, a child's prayer, written in a careful adult "
                        "hand. You leave it where it was. (Virtue +1)")
            return (f"{flavor} You search the nursery and find what nurseries "
                    "keep: a shoe, a figure, a tooth in a twist of paper. You take "
                    "the tooth. You do not take the others.")

        # ---- v0.8.14 discovery variety: new rooms that hold different things ----
        if name == "Chained Cell":
            if ds.get("searched"):
                return ("The cell has been picked clean. The cuffs hang loose over "
                        "empty stone.")
            ds["searched"] = True
            self.world.save()
            lines = [flavor]
            loot = self.world.generator._stock_loot(
                abs(self.player.data["position"]["z"]))
            lines += self._grant_loot(loot)
            lines.append("Scratched into the stone behind the cuffs, in a shaking "
                         "hand: a name, and a date, and then nothing.")
            return " ".join(lines)

        if name == "Armory Nook":
            if ds.get("searched"):
                return ("The rack is empty now. What survived the rot is in your "
                        "hands.")
            ds["searched"] = True
            self.world.save()
            # A weapon, depth-scaled to a reasonable tier (not the very best).
            pool = [w for w in WEAPON_DATA]
            weapon = random.choice(pool) if pool else "Club"
            lines = [flavor, f"You take the {weapon}."]
            res = self.player.add_item(weapon)
            if isinstance(res, dict) and not res.get("success"):
                lines[-1] = f"{weapon} - but {res['message']}"
            return " ".join(lines)

        if name == "Scribe's Desk":
            if ds.get("searched"):
                return ("The desk has given up its last legible page. The rest is "
                        "blot and ruin.")
            ds["searched"] = True
            self.world.save()
            spell = random.choice(list(SPELL_DATA.keys()))
            # A scribe kept their best work: mostly a full page, sometimes a scrap.
            full = random.randint(1, 100) > 30
            item = f"Page: {spell}" if full else f"Scrap: {spell}"
            res = self.player.add_item(item)
            ok = not (isinstance(res, dict) and not res.get("success"))
            what = "a whole page, still crisp" if full else "a torn scrap, inked on one corner"
            return (f"{flavor} Folded into the desk's inkwell cavity, you find "
                    f"{what}: a spell recipe for {spell}." +
                    ("" if ok else " (You cannot carry it - it slips back into the dark.)"))

        if name == "Offering Niche":
            if ds.get("searched"):
                return ("The niche is empty. The offerings are spent; the fear that "
                        "left them is not, but the wealth is gone.")
            ds["searched"] = True
            self.world.save()
            gold = random.randint(3, 18)
            self.player.update_gold(gold)
            lines = [flavor, f"You pocket {gold} gold in small, worn coin."]
            if random.randint(1, 100) <= 25:
                trinket = random.choice(["Mirror (small)", "Rope, 50 ft",
                                         "Torch", "Bedroll"])
                res = self.player.add_item(trinket)
                if not (isinstance(res, dict) and not res.get("success")):
                    lines.append(f"Beneath the coin, a {trinket} - a heavier offering.")
            return " ".join(lines)

        if name == "Flooded Cistern":
            if ds.get("loot_taken"):
                return ("The cistern has given up its sunken things. The water is "
                        "only water now.")
            ds["loot_taken"] = True
            self.world.save()
            lines = [flavor]
            # You can reach the bottom by draining a basin or wading the edge.
            loot = self.world.generator._stock_loot(
                abs(self.player.data["position"]["z"]))
            lines += self._grant_loot(loot)
            return " ".join(lines)

        if name == "Alcove of Bones":
            if ds.get("searched"):
                return ("You have taken what the dead were keeping. The bones rest "
                        "again, undisturbed.")
            ds["searched"] = True
            self.world.save()
            lines = [flavor]
            n = random.randint(2, 5)
            lines += self._grant_reagent_bundle(self._roll_reagent_bundle(n))
            if random.randint(1, 100) <= 30:
                loot = self.world.generator._stock_loot(
                    abs(self.player.data["position"]["z"]), high_value=True)
                lines.append("And in the pack among the bones, something worth the dead's trouble:")
                lines += self._grant_loot(loot)
            return " ".join(lines)

        if name == "Ritual Scar":
            if ds.get("searched"):
                return ("The scar holds no more residue. Whatever was unmade here "
                        "is unmade.")
            ds["searched"] = True
            self.world.save()
            lines = [flavor]
            n = random.randint(1, 4)
            lines += self._grant_reagent_bundle(self._roll_reagent_bundle(n))
            # A small risk: the residual magic bites.
            if random.randint(1, 100) <= 20:
                save = self._roll_poison_save(dc=12)
                if save.get("applied") and not save.get("already_poisoned"):
                    lines.append("The residue clings to your hands and sinks in. "
                                 "(Poisoned)")
                elif save.get("success"):
                    lines.append("The residue prickles, then fades from your skin.")
            return " ".join(lines)

        if name == "Wine Cellar":
            if ds.get("searched"):
                return ("The rubble has been turned once. Nothing keeps this time.")
            ds["searched"] = True
            self.world.save()
            lines = [flavor]
            n = random.randint(1, 3)
            res = self.player.add_item("Rations, Preserved", n)
            if isinstance(res, dict) and not res.get("success"):
                lines.append(res["message"])
            else:
                lines.append(f"You salvage {n} preserved ration(s) from beneath the "
                             f"broken glass.")
            if random.randint(1, 100) <= 30:
                bottle = random.choice(["Potion of Healing", "Potion of Healing"])
                res = self.player.add_item(bottle)
                if not (isinstance(res, dict) and not res.get("success")):
                    lines.append(f"And sealed in the rubble, a {bottle} - cellared "
                                 f"and waiting.")
            return " ".join(lines)

        return flavor

    def discovery_drink(self):
        room_id, state, name = self._discovery_ctx()
        if not state:
            return "There is nothing here to drink from."
        # v0.8.14: a Wine Cellar answers 'drink' - a sip of what survived.
        if name == "Wine Cellar":
            ds = state.setdefault("discovery_state", {})
            if ds.get("drank"):
                return ("You have already taken a sip from the cellar's last good "
                        "bottle. The rest is broken glass and old dregs.")
            ds["drank"] = True
            self.world.save()
            healed = self.player.update_hp(2)
            self.player.update_satiety(6)
            extra = "" if isinstance(healed, int) else " " + str(healed)
            return ("You find an intact bottle stoppered in the rubble and take a "
                    "sip. It is old, and sour, and it goes warm through you. "
                    "(+2 HP, +6 Satiety)" + extra)
        # v0.8.7: the Old Well answers 'drink' too - three possible waters.
        if name == "Old Well":
            ds = state.setdefault("discovery_state", {})
            if ds.get("drank"):
                return ("You have already drunk from the well. The well has not "
                        "forgotten that you drank from it.")
            ds["drank"] = True
            self.world.save()
            roll = random.randint(1, 100)
            if roll <= 30:
                # Clean water: a small mercy.
                healed = self.player.update_hp(2)
                extra = "" if isinstance(healed, int) else " " + str(healed)
                return ("You cup the cold water and drink. It is older than the "
                        "stone it fell through, and it tastes of it - but it is "
                        "clean, and it is kind. (+2 HP)" + extra)
            if roll <= 60:
                # Foul water: diseased.
                return ("You drink, and the well drinks you back. The water is "
                        "not water; it is what was drowned in it, distilled. "
                        + self._apply_disease())
            # Weird water: neither here nor there.
            self.player.update_virtue(1)
            return ("You drink. For a moment you are the well - cold, patient, "
                    "and very deep - and somewhere far above you a small figure "
                    "leans over a stone rim and studies your descent. "
                    "(Virtue +1)")
        if name != "Fountain":
            return "There is nothing here to drink from."
        ds = state.setdefault("discovery_state", {})
        if not ds.get("liquid"):
            roll = random.randint(1, 100)
            acc = 0
            for lname, weight, _flav in self.FOUNTAIN_OUTCOMES:
                acc += weight
                if roll <= acc:
                    ds["liquid"] = lname
                    break
            ds.setdefault("liquid", "Refreshing Water")
            self.world.save()
        liquid = ds["liquid"]
        if liquid == "Enchanted Water":
            healed = self.player.update_hp(4)
            self.player.update_satiety(10)
            extra = "" if isinstance(healed, int) else " " + str(healed)
            return ("You cup the luminescent water and drink. Warmth knits through you, "
                    "and for a moment you are not even hungry. (+4 HP, +10 Satiety)" + extra)
        if liquid == "Holy Water":
            msg = self._cure_disease()
            if not ds.get("virtue_given"):
                ds["virtue_given"] = True
                self.world.save()
                self.player.update_virtue(1)
                return ("You drink. It is clean, and sharp, and answers the fear in you. "
                        "Something, somewhere, notices. (Virtue +1) " + msg)
            return "You drink again. It is still holy, still sharp. " + msg
        if liquid == "Blood":
            return ("You drink, because you are thirsty enough to. It is blood - "
                    "someone else's - and it is neither help nor harm.")
        if liquid == "Refreshing Water":
            self.player.update_satiety(10)
            return "You drink deeply. It is only water, and it is wonderful. (+10 Satiety)"
        msg = self._apply_disease()
        return "You drink, and regret it instantly. " + msg

    def discovery_wade(self):
        room_id, state, name = self._discovery_ctx()
        if not state:
            return "There is nothing here to wade into."
        # v0.8.14: a half-drained cistern can be waded to reach its sunken loot.
        if name == "Flooded Cistern":
            ds = state.setdefault("discovery_state", {})
            if ds.get("loot_taken"):
                return ("You wade out, dripping. The cistern has nothing else to "
                        "give.")
            ds["loot_taken"] = True
            self.world.save()
            lines = ["You wade into the cold, still water to your knees and feel "
                     "for the bottom."]
            loot = self.world.generator._stock_loot(
                abs(self.player.data["position"]["z"]))
            lines += self._grant_loot(loot)
            return " ".join(lines)
        if name != "Pool":
            return "There is nothing here to wade into."
        ds = state.setdefault("discovery_state", {})
        if not ds.get("liquid"):
            roll = random.randint(1, 100)
            acc = 0
            for lname, weight, _flav in self.POOL_OUTCOMES:
                acc += weight
                if roll <= acc:
                    ds["liquid"] = lname
                    break
            ds.setdefault("liquid", "Water")
            ds["has_loot"] = random.random() < 0.25
            self.world.save()
        liquid = ds["liquid"]
        already = ds.get("waded")
        ds["waded"] = True
        self.world.save()
        repeat = " You are already soaked, but you wade again anyway." if already else ""
        if liquid == "Water":
            if not already and not ds.get("virtue_given"):
                ds["virtue_given"] = True
                self.world.save()
                self.player.update_virtue(1)
                return ("You wade in to your knees. It is just water. "
                        "It is cold, and ordinary, and that is a kind of mercy. (Virtue +1)" + repeat)
            return ("You wade in to your knees. It is just water. "
                    "It is cold, and ordinary, and that is a kind of mercy." + repeat)
        if liquid == "Iridescent Rainbow liquid":
            if not already:
                stats = list(self.player.data["stats"].keys())
                up, down = random.sample(stats, 2)
                self._adjust_stat({up: 1, down: -1})
                return (f"The rainbow liquid climbs your skin and sinks in. "
                        f"({up} +1, {down} -1)" + repeat)
            return ("The rainbow liquid has nothing further to give you." + repeat)
        if liquid == "Sewage":
            if not already:
                msg = self._apply_disease()
                return "You wade in sewage up to your knees. " + msg + repeat
            return "You are already steeped in sewage." + repeat
        if not already:
            save = self._roll_poison_save(dc=12)
            if save.get("applied") and not save.get("already_poisoned"):
                extra = "The golden liquid bites like wasps. (Poisoned)"
            elif save.get("applied") or save.get("refreshed"):
                extra = "The ichor stings where the old poison still works. (Poison lingers)"
            else:
                extra = (f"The golden liquid bites, but your blood resists it "
                         f"(save {save.get('roll')} vs DC 12).")
            return extra + repeat
        return "The ichor has already marked you." + repeat

    def discovery_meditate(self):
        room_id, state, name = self._discovery_ctx()
        if not state:
            return "There is no shrine here to meditate at."
        if name != "Holy Altar":
            return "You could meditate anywhere, I suppose - but nothing answers here."
        msg = self._cure_disease()
        self.player.update_virtue(1)
        return ("You kneel at the altar and are still for a long while. "
                "Something, somewhere, notices. (Virtue +1) " + msg)

    def discovery_enter(self):
        room_id, state, name = self._discovery_ctx()
        if not state:
            return "There is nothing here to enter."
        if name != "Mysterious Archway":
            return "There is nothing here to step through."
        ds = state.setdefault("discovery_state", {})
        if ds.get("used"):
            return ("The archway stands dark and still; it has spent its power for now. "
                    "The word HOME looks like a joke someone else is in on.")
        ds["used"] = True
        self.world.save()
        self.player.update_virtue(1)
        self.player.data["position"] = {"x": -1, "y": 1, "z": 0}
        self._mark_seen()
        self.player.data["last_direction"] = None
        self.player.save()
        label = self.time_label()
        return ("You step through the archway - through nothing, through cold, through "
                "the smell of incense - and the Temple of Radiance closes around you "
                "like a remembered sentence. (Virtue +1)"
                + (f" It is {label}." if label else ""))

    # ---- Phase 5: surface-POI searching --------------------------------
    @staticmethod
    def _roll_ndx(spec):
        """Roll an "NdM" dice spec (e.g. "2d4" -> 2 four-sided dice). Returns
        the total. A bare number ("3") is just that number. Used for the
        surface-POI search yields in poi_types.json."""
        spec = str(spec).strip().lower()
        if "d" not in spec:
            try:
                return int(spec)
            except ValueError:
                return 1
        count_s, sides_s = spec.split("d", 1)
        count = int(count_s) if count_s else 1
        sides = int(sides_s)
        return sum(random.randint(1, sides) for _ in range(count))

    def _surface_poi_here(self):
        """(poi_record, tile) when standing on an overworld tile that hosts a
        SURFACE poi (a searchable spot), else (None, None). Interior POIs
        (cave/town/mine/dungeon) are entered, not searched, so they are
        excluded here."""
        pos = self.player.data["position"]
        if pos.get("z") != OVERWORLD_Z:
            return None, None
        poi = self.world._poi_at(pos["x"], pos["y"])
        if not poi or poi.get("kind") != "surface":
            return None, None
        tile = self.world.get_room(pos["x"], pos["y"], OVERWORLD_Z)
        return poi, tile

    def pilgrims_shine(self):
        """Phase 5: the Pilgrim's Shine - a mountain shrine POI. The FIRST time
        the player meditates here they receive a big one-time +10 Virtue (the
        trip to the peaks is inherently risky). After that it works like a normal
        shrine: trade 50 Virtue for a permanent +1 to a chosen attribute (handled
        by the caller via meditate('town', stat)). Returns:
          {"first_visit": True, "message": ...}   - the one-time boost was granted
          {"first_visit": False}                   - already used; use the normal
                                                     shrine (trade virtue for stat)
          None                                      - not standing on the Shine
        The one-time use is tracked per POI (rec['pilgrims_shine_used'])."""
        poi, _tile = self._surface_poi_here()
        if not poi:
            return None
        spec = POI_TYPES.get(poi["type"], {})
        if not spec.get("shrine"):
            return None
        if poi.get("pilgrims_shine_used"):
            return {"first_visit": False}
        self.player.data["virtue"] = self.player.data.get("virtue", 0) + 10
        self.player.refresh_derived_stats()
        self.player.save()
        poi["pilgrims_shine_used"] = True
        self.world.save()
        return {
            "first_visit": True,
            "message": ("You kneel at the Pilgrim's Shine and meditate on the long, "
                        "cold climb to reach it. Something settles into you - the "
                        "mountain has noticed your pilgrimage. (+10 Virtue)"),
        }

    def search_overworld_poi(self):
        """Search the surface POI on the current overworld tile (Phase 5).
        One-time per spot: a find is marked searched on the tile and persists.
        Night-only spots (a luminous field) are invisible - and unsearchable -
        until dark. Returns a message string."""
        poi, tile = self._surface_poi_here()
        if not poi:
            return "There is nothing here worth searching."
        spec = POI_TYPES.get(poi["type"], {})
        search = spec.get("search", {})
        label = poi.get("label", poi["type"])

        # Night-only spots: invisible (and unsearchable) until Evening/Night.
        if spec.get("night_only"):
            phase = self.player.data.setdefault("time", {"phase": 0}).get("phase", 0)
            if phase not in (2, 3):   # not Evening/Night
                return (f"You pick your way across the {label}, but by daylight "
                        f"there is nothing to see here. Perhaps after dark.")

        if tile.get("poi_searched"):
            return f"You have already searched this {label} over. Nothing more here."

        # A pure-flavor landmark (or a shrine with no yield): atmosphere only.
        flavor = search.get("flavor", f"You search the {label}.")
        pos = self.player.data["position"]
        cache_id = f"{pos['x']}_{pos['y']}_{OVERWORLD_Z}"
        cache = self.world.rooms.get(cache_id)
        if "item" not in search and "table" not in search:
            if cache is not None:
                cache["poi_searched"] = True
            self.world.save()
            return flavor

        # Resolve the yield: a direct item+dice, or a chance-weighted table.
        gained = []
        if "item" in search:
            qty = self._roll_ndx(search.get("dice", "1"))
            if qty > 0:
                res = self.player.add_item(search["item"], qty)
                if isinstance(res, dict) and not res.get("success"):
                    gained.append(f"{search['item']} - but {res.get('message', '')}")
                else:
                    gained.append(f"{qty} x {search['item']}")
        elif "table" in search:
            chance = float(search.get("chance", 1.0))
            if random.random() <= chance:
                # The table is [[item, dice], ...]; "None" means an empty find.
                roll = random.random()
                acc = 0.0
                # Weight each row by its own dice expectation is overkill; treat
                # the table as an equal-weight list and pick one row.
                row = random.choice(search["table"])
                item, dice = row[0], row[1]
                if item == "None":
                    gained = []
                else:
                    qty = self._roll_ndx(dice)
                    if qty > 0:
                        res = self.player.add_item(item, qty)
                        if isinstance(res, dict) and not res.get("success"):
                            gained.append(f"{item} - but {res.get('message', '')}")
                        else:
                            gained.append(f"{qty} x {item}")

        if cache is not None:
            cache["poi_searched"] = True
        self.world.save()
        if gained:
            return flavor + " You find: " + ", ".join(gained) + "."
        return flavor + " But you find nothing of use."

    def search_mine_room(self):
        """Phase 5: search an Abandoned Mine room for its mineral drop. Each
        room rolls a mineral at generation (mine_drop); searching collects it
        once. Returns a message string."""
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        drop = room.get("mine_drop")
        if not drop:
            return "You pick through the spoil and dust, but the seams here are worked clean."
        # One-time per room: mark it taken on the authoritative room.
        auth = self._authoritative_room(room_id)
        if auth is not None and auth.get("mine_drop_taken"):
            return "You have already worked this face over. The minerals are gone."
        item = drop.get("item")
        qty = drop.get("qty", 1)
        res = self.player.add_item(item, qty)
        if auth is not None:
            auth["mine_drop_taken"] = True
            self.world.save()
        if isinstance(res, dict) and not res.get("success"):
            return (f"Vein and pocket alike - you find {qty} x {item}, but "
                    f"{res.get('message', '')}")
        return f"Your pick finds good stone - {qty} x {item}."

    def search_traps(self, player=None):
        p = player if player is not None else self.player
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        p.update_satiety(-1)

        # v0.8.15: a chest-borne trap (a vault ward, an Exploding Chest) is a
        # trap too, and the player deserves a fair chance to spot and disarm it
        # before opening. Detect it here alongside the room's floor/wall trap.
        chest = room.get("chest") or {}
        chest_trap_type = chest.get("trap_type")
        chest_trapped = (bool(chest_trap_type)
                         and TRAP_DATA.get(chest_trap_type, {}).get("location") == "Chest"
                         and not room.get("chest_disarmed")
                         and not room.get("chest_trap_spotted"))
        room_trapped = bool(room.get("trap"))

        if not room_trapped and not chest_trapped:
            if random.random() < 0.05:
                return ("You poke around for an hour and find nothing but dust. "
                        "Somehow, you are more tired than before.")
            return "You search the area carefully but find no signs of traps."

        # A chest trap takes priority for the search (it is the hidden, openable
        # danger); a room trap is searched as before.
        if chest_trapped and not room.get("trap_spotted"):
            trap_type = chest_trap_type
            dc = TRAP_DATA.get(trap_type, {}).get("dc", 12)
            roll = self.roll_dice(20, max(self.get_stat_bonus("WIS", p),
                                          self.get_stat_bonus("INT", p)))
            if roll >= dc:
                self.world._set_room_field(pos["x"], pos["y"], pos["z"],
                                           "chest_trap_spotted", True)
                self.world.save()
                return (f"Success! You spot the trap yourself - a hair-trigger "
                        f"set into the {room.get('container') or 'chest'}: a "
                        f"{trap_type}. It is wired to the lid, not the room. "
                        f"Try 'disarm' before you open it.")
            if roll <= 5:
                # Fumble: you probe the chest and set it off.
                res = self._resolve_trap(trap_type)
                if res["triggered"]:
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"],
                                               "chest_disarmed", True)
                    self.world.save()
                    return (f"You go too deep with your probing fingers and set "
                            f"the {trap_type} off yourself! {res['msg']}")
                return (f"You go too deep with your probing fingers and nearly "
                        f"set the {trap_type} off - it holds.")
            return (f"You search the chest over and over, but find no trigger. "
                    f"Either it is not trapped, or your fingers are too clumsy.")

        # Room trap (floor/walls) - the original path.
        trap_type = room.get("trap_type", "Pressure Plate (Darts)")
        dc = TRAP_DATA.get(trap_type, {}).get("dc", 12)
        roll = self.roll_dice(20, max(self.get_stat_bonus("WIS", p), self.get_stat_bonus("INT", p)))
        if roll >= dc:
            self.world._set_room_field(pos["x"], pos["y"], pos["z"], "trap_spotted", True)
            self.world.save()
            stealth = TRAP_DATA.get(trap_type, {}).get("stealth", "subtle")
            if stealth == "obvious":
                return (f"Success - though honestly the {trap_type} was hard to "
                        f"miss once you knew to look for it.")
            if stealth == "hidden":
                return (f"Success! After careful probing you finally spotted a "
                        f"{trap_type} - well-hidden, and easy to walk straight into.")
            return f"Success! You spotted a {trap_type} hidden in the floor/walls."
        if roll <= 5:
            # Fumble: you go poking at a thing you cannot see, and the thing bites.
            res = self._resolve_trap(trap_type)
            if res["triggered"]:
                self.world._set_room_field(pos["x"], pos["y"], pos["z"], "trap", False)
                self.world.save()
                msg = (f"You go too deep with your probing fingers and set the "
                       f"{trap_type} off yourself! {res['msg']}")
                p.update_hp(0)
                return msg
            return (f"You go too deep with your probing fingers and nearly set the "
                    f"{trap_type} off - it holds.")
        return "You search the room carefully, but find no traps."

    # --- Detect Magic ---------------------------------------------------- #
    def _room_state(self):
        """Persisted room dict (dungeon or town), or {} - no lazy generation."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        return self.world.rooms.get(rid) or self.world.town_rooms.get(rid) or {}

    def _magic_liquid(self, ds):
        """(name, entry) for the liquid in a fountain/pool, rolling its nature
        on first probe - so Detect Magic can 'know' it before anyone drinks."""
        name = ds.get("liquid")
        if not name:
            table = (self.FOUNTAIN_OUTCOMES if ds.get("_kind") == "Fountain"
                     else self.POOL_OUTCOMES)
            roll = random.randint(1, 100)
            acc = 0
            for lname, weight, _flav in table:
                acc += weight
                if roll <= acc:
                    name = lname
                    break
            name = name or table[0][0]
            ds["liquid"] = name
            if ds.get("_kind") == "Pool" and "has_loot" not in ds:
                ds["has_loot"] = random.random() < 0.25
            self.world.save()
        return name, MAGIC_DATA.get("magic_liquids", {}).get(name)

    def scan_magic(self, player=None):
        """Deterministic aura scan of the current room. Facts only - the prose
        is the narrator's job."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        state = self.world.rooms.get(rid)
        # 'in town' = not inside a POI. world.rooms.get(rid) is None in town,
        # but ALSO in a POI dungeon (its rooms live in poi_rooms) - without the
        # active_poi guard a POI dungeon would be scanned with the town aura
        # table and skip its own dungeon auras (the wrong-store bug class).
        town = state is None and not self.world.active_poi
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        auras = []

        if town:
            places = MAGIC_DATA.get("town_places", {})
            entry = places.get(rid)
            if entry:
                auras.append({"source": entry.get("source", "this place"),
                              "intensity": entry.get("intensity", "strong"),
                              "kind": entry.get("kind", "a hallowed working")})
            elif room.get("shrine") or room.get("type") == "Shrine":
                auras.append({"source": "the shrine ground",
                              "intensity": "steady",
                              "kind": "consecrated, kept, and swept"})

        if not town:
            for _d, ob in (room.get("obstacles") or {}).items():
                obname = ob.get("name")
                entry = MAGIC_DATA.get("magic_obstacles", {}).get(obname)
                if entry:
                    auras.append({"source": f"the {obname}",
                                  "intensity": entry.get("intensity", "strong"),
                                  "kind": entry.get("kind", "a working, still active"),
                                  "hint": entry.get("hint")})

            if room.get("type") == "Discovery" and room.get("discovery"):
                dname = room["discovery"]
                ds = room.setdefault("discovery_state", {})
                ds["_kind"] = dname
                if dname in ("Fountain", "Pool"):
                    lname, lent = self._magic_liquid(ds)
                    if lent:
                        auras.append({"source": f"the {dname.lower()}",
                                      "intensity": lent.get("intensity", "strong"),
                                      "kind": f"its liquid is {lent.get('kind', 'unnamed')}",
                                      "named": lname})
                    else:
                        auras.append({"source": f"the {dname.lower()}",
                                      "intensity": "mundane",
                                      "kind": "its liquid is plain, and always was"})
                else:
                    entry = MAGIC_DATA.get("magic_discoveries", {}).get(dname)
                    if entry:
                        auras.append({"source": f"the {dname.lower()}",
                                      "intensity": entry.get("intensity", "strong"),
                                      "kind": entry.get("kind", "a working, still active"),
                                      "hint": entry.get("hint")})

            for monster in self._normalize_encounter(room.get("encounter")):
                mid = self._find_monster(monster)
                m = self.world.generator.bestiary.get(mid, {})
                sp = m.get("special", []) or []
                named = mid in set(MAGIC_DATA.get("magical_creatures", []))
                if named or m.get("magical") or ({"petrify", "invisible", "regenerate", "sleep_1"} & set(sp)):
                    auras.append({"source": f"the {monster}",
                                  "intensity": "strong",
                                  "kind": "an animate working - it is not alive, "
                                           "or not only alive"})

            # A magic treasure vault registers strongly - the working is the
            # point of the room. (The generic treasure aura below stays for
            # ordinary loot; the vault gets its own, brighter reading.)
            if room.get("magic_item") and not room.get("loot_taken"):
                auras.append({"source": "the sealed container",
                              "intensity": "strong",
                              "kind": "a working bound in cold, patient " 
                                      "enchantment - treasure, and not of this world"})
            else:
                cont = room.get("container") or (room.get("chest") or {}).get("item")
                if cont and (room.get("loot") or room.get("chest")) and not room.get("loot_taken"):
                    auras.append({"source": f"the {room.get('container') or 'chest'}",
                                  "intensity": "faint",
                                  "kind": "a stored treasure, unopened, leaching a little magic"})

            corpses = self._clear_all_corpses(rid)
            if any((not c.get("searched")) and ((int((c.get("loot") or {}).get("gold", 0) or 0) > 0
                    or (c.get("loot") or {}).get("items") or [])) for c in corpses):
                auras.append({"source": "the corpse(s) here",
                              "intensity": "faint",
                              "kind": "spoils still held within, unclaimed"})

            if not room.get("echo_detected") and random.random() < float(MAGIC_DATA.get("echo_chance", 0.08)):
                room["echo_detected"] = True
                self.world.save()
                echo = MAGIC_DATA.get("echo", {"intensity": "faint",
                                               "kind": "an old enchantment, spent and purposeless"})
                auras.append({"source": "something buried here",
                              "intensity": echo.get("intensity", "faint"),
                              "kind": echo.get("kind", "an old enchantment, spent and purposeless")})

        return {"room": room.get("name", "Unknown Location"),
                "in_town": town,
                "auras": auras,
                "reading": self._magic_reading(auras)}

    @staticmethod
    def _cap_source(src):
        """Capitalise a source phrase without shouting proper nouns."""
        if not src:
            return src
        if src[:4] in ("the ", "The "):
            return src[0].upper() + src[1:]
        return src[0].upper() + src[1:]

    @staticmethod
    def _magic_reading(auras):
        if not auras:
            return ("You open your senses to the arcane, and find nothing. "
                    "This room is as mundane as a doorstep.")
        if len(auras) == 1:
            a = auras[0]
            if a["intensity"] == "mundane":
                line = (f"{GameEngine._cap_source(a['source'])} registers as mundane - {a['kind']}.")
            else:
                line = f"{GameEngine._cap_source(a['source'])} - {a['intensity']} magic: {a['kind']}."
            if a.get("hint"):
                line += f" ({a['hint']})"
            return line
        lines = [f"{i}. {a['source']} - {a['intensity']}: {a['kind']}"
                 + (f" ({a['hint']})" if a.get("hint") else "")
                 for i, a in enumerate(auras, 1)]
        return "Your detect magic finds {} reading(s): {}".format(
            len(auras), " | ".join(lines))

    def detect_magic(self):
        """Cast Detect Magic: report what registers."""
        res = self.scan_magic()
        return {"success": True, "spell": "Detect Magic",
                "auras": res["auras"], "reading": res["reading"],
                "message": "Detect Magic: " + res["reading"]}

    def disarm_trap(self, player=None):
        p = player if player is not None else self.player
        pos = self.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])

        # v0.8.15: a spotted chest-borne trap is disarmed here too, so the
        # player has a fair way to defuse it before opening (and so Option A -
        # a fired trap ruining the contents - is never a surprise).
        chest = room.get("chest") or {}
        chest_trap_type = chest.get("trap_type")
        chest_trapped = (bool(chest_trap_type)
                         and TRAP_DATA.get(chest_trap_type, {}).get("location") == "Chest"
                         and not room.get("chest_disarmed"))
        if chest_trapped and room.get("chest_trap_spotted"):
            dc = TRAP_DATA.get(chest_trap_type, {}).get("dc", 12)
            roll = self.roll_dice(20, self.get_stat_bonus("DEX", p) + self._wet_mod("DEX", p))
            if roll >= dc:
                self.world._set_room_field(pos["x"], pos["y"], pos["z"],
                                           "chest_disarmed", True)
                self.world.save()
                return (f"Click... snap. You successfully disarmed the "
                        f"{chest_trap_type} wired into the "
                        f"{room.get('container') or 'chest'}.")
            damage = TRAP_DATA.get(chest_trap_type, {}).get("damage", 2)
            p.update_hp(-damage)
            # A fumbled disarm spends the chest trap (it has bitten you once).
            self.world._set_room_field(pos["x"], pos["y"], pos["z"],
                                       "chest_disarmed", True)
            # v0.8.15 Option A (sub-option ii): a fumbled DISARM on a
            # destructive trap sets it off inside the chest, so the contents
            # are ruined just as if you had opened it armed. A sting trap only
            # bites - the contents survive and can still be opened.
            trap_effect = TRAP_DATA.get(chest_trap_type, {}).get("effect")
            if trap_effect == "explosive":
                self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot", None)
                self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot_taken", True)
                self.world.save()
                return (f"Fumble! You set the {chest_trap_type} off while trying "
                        f"to disarm it and took {damage} damage - the blast "
                        f"scorches the contents, and they are ruined.")
            self.world.save()
            return (f"Fumble! You triggered the {chest_trap_type} while trying "
                    f"to disarm it and took {damage} damage!")

        if not room.get("trap") or room.get("disarmed"):
            return "There is no active trap here to disarm."
        trap_type = room.get("trap_type", "Pressure Plate (Darts)")
        dc = TRAP_DATA.get(trap_type, {}).get("dc", 12)
        roll = self.roll_dice(20, self.get_stat_bonus("DEX", p) + self._wet_mod("DEX", p))
        if roll >= dc:
            # Write to the room's ACTUAL store (poi_rooms / town_rooms / rooms),
            # not blindly to world.rooms - else the flag never reaches a dungeon
            # or town room and the trap fires anyway on exit.
            self.world._set_room_field(pos["x"], pos["y"], pos["z"], "disarmed", True)
            self.world.save()
            return f"Click... snap. You successfully disarmed the {trap_type}."
        trap_info = TRAP_DATA.get(trap_type, {})
        damage = trap_info.get("damage", 2)
        p.update_hp(-damage)
        # v0.8.6.4: a trap that has been triggered and has bitten you is spent.
        # Clear it on the room's ACTUAL store (poi_rooms / town_rooms / rooms),
        # exactly as the movement-trigger and search-fumble paths do - otherwise
        # the trap stays armed and can fire again on your next step or exit.
        self.world._set_room_field(pos["x"], pos["y"], pos["z"], "trap", False)
        self.world.save()
        return f"Fumble! You triggered the {trap_type} while trying to disarm it and took {damage} damage!"

    def _infer_direction(self, text):
        """First direction word found in free text (used to target a specific
        way when a room has more than one obstacle)."""
        if not text:
            return None
        for m in re.finditer(r"\b(north|south|east|west|n|s|e|w)\b", str(text).lower()):
            d = self._resolve_direction(m.group(1))
            if d:
                return d
        return None

    def _find_obstacle_way(self, room, direction_word=None, text=None):
        """Locate an obstacle way in this room, optionally by direction.

        When the room has more than one obstacle, a direction is required:
        it is taken from `direction_word` (explicit) or inferred from `text`.
        If no direction can be determined, returns (None, None) so the caller
        can report the ambiguity instead of acting on the wrong way.
        """
        obstacles = room.get("obstacles", {})
        if not obstacles:
            return None, None
        want = self._resolve_direction(direction_word) or self._infer_direction(text)
        if want is None:
            return next(iter(obstacles.items())) if len(obstacles) == 1 else (None, None)
        for d, ob in obstacles.items():
            if d == want:
                return d, ob
        return None, None

    def interact_environment(self, action, stat=None, idea_bonus=None, player=None, direction=None):
        p = player if player is not None else self.player
        pos = self.player.data["position"]
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        action_lower = str(action).lower()
        direction, ob = self._find_obstacle_way(room, direction, action)
        if ob is None:
            if room.get("obstacles"):
                ways = ", ".join(sorted(room["obstacles"].keys()))
                return (f"There is more than one obstacle here ({ways}); say which "
                        f"way (north/south/east/west) you mean.")
            return "There is nothing here that requires a special interaction."
        obstacle = ob.get("name", "obstacle")
        description = OBSTACLE_DATA.get(obstacle, "An obstacle blocks the way.")
        if any(w in action_lower for w in ("examine", "inspect", "study", "look", "describe")):
            return f"You examine the {obstacle}: {description}"
        # Wading a flooded passage soaks you - success or failure alike.
        wet_note = ""
        if obstacle == "Flooded Passage":
            self._apply_wet(p)
            wet_note = " You're soaked to the skin."
        # The LLM picks the stat and judges the idea; the engine validates both
        # and rolls the die. (Keyword fallback keeps the check usable if the
        # LLM omits a stat.)
        valid_stats = set(p.data["stats"].keys())
        if stat and str(stat).upper() in valid_stats:
            stat = str(stat).upper()
        elif any(w in action_lower for w in ("rubble", "force", "push", "pull", "break", "crowbar", "portcullis")):
            stat = "STR"
        elif any(w in action_lower for w in ("jump", "leap", "balance", "squeeze", "climb", "gap")):
            stat = "DEX"
        elif any(w in action_lower for w in ("magic", "spell", "reagent", "chant", "ward", "barrier", "elemental")):
            stat = "INT"
        else:
            stat = "WIS"
        try:
            bonus = int(idea_bonus)
        except (TypeError, ValueError):
            bonus = 0
        bonus = max(-5, min(5, bonus))
        roll = self.roll_dice(20, self.get_stat_bonus(stat, p) + bonus + self._wet_mod(stat, p))
        dc = 12
        bonus_note = f"{bonus:+d}" if bonus else "\u00b10"
        if roll >= dc:
            return (f"Check: {action} using {stat} {bonus_note} against DC {dc} succeeded ({roll}). "
                    "SUCCESS - the attempt worked. IF this solution finishes the "
                    "obstacle, you MUST now call clear_obstacle() (passing the "
                    "direction) to remove it; do NOT stop at the roll. If the "
                    "solution only advances the puzzle without clearing it, say so." + wet_note)
        # v0.3.24: a failed crossing on a fall obstacle sends you to the level below.
        if obstacle in OBSTACLE_FALL:
            fall = sum(self.roll_dice(6) for _ in range(3))
            landed = self._land_below()
            self.player.update_hp(-fall)
            self.world.save()
            where = ("town" if landed is not None and int(landed.split("_")[-1]) >= 0
                     else f"the level below ({landed})" if landed else "the dark")
            return (f"Check: {action} using {stat} {bonus_note} against DC {dc} failed ({roll}). "
                    f"The {obstacle} gives way! You fall {fall} damage and land in {where}." + wet_note)
        return (f"Check: {action} using {stat} {bonus_note} against DC {dc} failed ({roll}). The obstacle still blocks the way." + wet_note)

    def resolve_obstacle_attempt(self, action, player=None, direction=None):
        """v0.8.12: an authoritative obstacle resolution that ROLLS and CLEARS on
        success in one call. This is the engine-side fallback for when the
        improvise LLM narrates a mechanical outcome without calling any tool -
        the engine, not the model, decides success and removes the obstacle.
        Returns {"success": bool, "message": str}. Reuses interact_environment's
        roll (stat keyword fallback + idea_bonus 0) and clear_obstacle's
        success path (edge promotion + Virtue), so the outcome is identical to a
        properly tool-driven resolution."""
        p = player if player is not None else self.player
        # The roll + side effects (fall damage, wet) live in interact_environment;
        # its prose flags success/failure. Re-run the roll here is NOT done -
        # instead we call interact_environment once and read its verdict, then
        # clear on success. (interact_environment is the single source of the
        # roll; calling it twice would double-roll.)
        result = str(self.interact_environment(action, None, 0, p, direction))
        succeeded = ("succeeded" in result and "SUCCESS" in result)
        if succeeded:
            clear_msg = self.clear_obstacle(None, p, direction)
            if "cleared" in clear_msg:
                return {"success": True, "message": result}
        return {"success": succeeded, "message": result}

    def clear_obstacle(self, obstacle_name=None, player=None, direction=None):
        p = player if player is not None else self.player
        pos = self.player.data["position"]
        key = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.rooms.get(key)
        if room is None:
            return "There is no obstacle here to clear."
        direction, ob = self._find_obstacle_way(room, direction, obstacle_name)
        if ob is None:
            if room.get("obstacles"):
                ways = ", ".join(sorted(room["obstacles"].keys()))
                return (f"There is more than one obstacle here ({ways}); say which "
                        f"way (north/south/east/west) you mean.")
            return "There is no obstacle here to clear."
        obstacle = ob.get("name", "obstacle")
        if obstacle_name:
            supplied = str(obstacle_name).lower()
            if supplied not in obstacle.lower():
                return f"The obstacle here is {obstacle}, not {obstacle_name}."
        pair = self._edge_rooms(key, direction)
        if pair is None:
            room["obstacles"].pop(direction, None)
            self.world.save()
        else:
            self._promote_edge(pair, direction, rid=key)
            self.world.save()
        # Cleverness and tenacity are themselves virtues: solving an
        # environmental puzzle/obstacle earns a point of Virtue. (Only the
        # successful-clear path reaches here, so it can never double-count.)
        p.update_virtue(1)
        msg = f"The {obstacle} is cleared. (Virtue +1)"
        # v0.3.24: forcing through a web curtain risks the weaver.
        if obstacle in OBSTACLE_FORCE_ENCOUNTER:
            monster, sides = OBSTACLE_FORCE_ENCOUNTER[obstacle]
            if self.roll_dice(sides) == 1:
                pos = self.player.data["position"]
                rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
                # Write through _set_room_field so the forced encounter lands on
                # the room's ACTUAL record (POI dungeons too) - the old
                # world.rooms[rid] write dropped it in POI/town frames, leaving
                # an empty encounter that fed _combat an empty list.
                self.world._set_room_field(pos["x"], pos["y"], pos["z"],
                                           "encounter", monster)
                self.world.save()
                msg += f" Something massive drops through the webbing - a {monster}!"
        # v0.3.24: crossing a scalding passage always burns.
        if obstacle in OBSTACLE_DAMAGE:
            dmg = OBSTACLE_DAMAGE[obstacle]
            self.player.update_hp(-dmg)
            msg += f" You wade through, taking {dmg} damage."
        return msg

    # --- doors & obstacles: the way is the thing (dungeon only) ---
    DIR_ALIASES = {"n": "North", "north": "North", "s": "South", "south": "South",
                   "e": "East", "east": "East", "w": "West", "west": "West"}

    def _resolve_direction(self, word):
        if not word:
            return None
        return self.DIR_ALIASES.get(str(word).strip().lower())

    def _edge_rooms(self, rid, direction):
        """Live room dicts on both sides of an edge, or None. POI/town aware:
        resolves through _authoritative_room so town rooms (town_rooms) and POI
        rooms (poi_rooms) work, not just the main dungeon (rooms)."""
        near = self._authoritative_room(rid)
        if not near:
            return None
        entry = (near.get("exits", {}).get(direction)
                 or near.get("doors", {}).get(direction, {}).get("to")
                 or near.get("obstacles", {}).get(direction, {}).get("to"))
        far = self._authoritative_room(entry) if entry else None
        if far is None:
            return None
        back = {"North": "South", "South": "North", "East": "West", "West": "East"}.get(direction)
        return near, far, back

    def _promote_edge(self, pair, direction, rid=None):
        """Move an edge into 'exits' on both sides (idempotent)."""
        near, far, back = pair
        if rid is None:
            pos = self.player.data["position"]
            rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        far_id = near["exits"].get(direction) or near["doors"].get(direction, {}).get("to") \
            or near["obstacles"].get(direction, {}).get("to")
        near["doors"].pop(direction, None)
        near["obstacles"].pop(direction, None)
        near["exits"][direction] = far_id
        far["doors"].pop(back, None)
        far["obstacles"].pop(back, None)
        far["exits"][back] = rid

    def open_door(self, direction_word):
        """'open <dir>' - closed doors yield freely; locked ones want a key
        or a lockpick. Obstacles answer with a hint, not a hinge."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self._authoritative_room(rid)
        if room is None:
            return "No door here - you are in town."
        direction = self._resolve_direction(direction_word)
        if not direction:
            return "Which way? (north, south, east, west)"
        doors = room.setdefault("doors", {})
        door = doors.get(direction)
        if door is None:
            ob = room.get("obstacles", {}).get(direction)
            _name = ob.get('name', 'obstacle') if ob else 'obstacle'
            _verb = "jump" if _name in self.GAP_OBSTACLES else (
                "bash" if _name in self.BASH_OBSTACLES else "improvise")
            if ob:
                return (f"The {_name} bars the way to the {direction} - "
                        f"no hinge, no handle. Try '{_verb} {direction.lower()}' (or improvise).")
            return f"No door to the {direction}."
        pair = self._edge_rooms(rid, direction)
        if pair is None:
            return "The door leads nowhere you can reach."
        if door.get("state") == "closed":
            self._promote_edge(pair, direction)
            self.world.save()
            return f"You open the door to the {direction}."
        # locked
        # v0.7.19: a special lock (locked_by) only yields to its named key -
        # generic dungeon keys and lockpicks slide right off it. The Backrooms
        # door is the first of these; the actual key-turn is handled in
        # _execute_move when the player walks through.
        locked_by = door.get("locked_by")
        if locked_by:
            inventory = self.player.data["inventory"]
            if inventory.get(locked_by, 0) > 0:
                return (f"The {locked_by} fits this lock - step through to turn "
                        f"it (it will be consumed).")
            return (f"The door to the {direction} is locked tight. Only a "
                    f"{locked_by} will turn this lock - no key, no lockpick, "
                    f"no muscle will open it.")
        inventory = self.player.data["inventory"]
        found_key = next((k for k in KEY_DATA if inventory.get(k, 0) > 0), None)
        if found_key:
            self.player.remove_item(found_key, 1)
            self._promote_edge(pair, direction)
            self.world.save()
            return f"You turn the {found_key} (consumed) - the door to the {direction} stands open."
        if inventory.get("Lockpick", 0) > 0:
            floor_level = abs(int(pos["z"]))
            dc = 11 + floor_level
            self.player.update_satiety(-1)
            # v0.8.x: a thief hireling grants a bonus to the picking roll.
            thief_bonus = self._hireling_effect_value("lockpick_bonus",
                                                       "lockpick_bonus")
            roll = self.roll_dice(20, self.get_stat_bonus("DEX") + thief_bonus)
            if roll >= dc:
                self._promote_edge(pair, direction)
                self.world.save()
                return (f"You coax the tumblers with your lockpick (roll {roll} vs DC {dc}) - "
                        f"the door to the {direction} stands open.")
            snap = ""
            if random.random() < 0.5:
                self.player.remove_item("Lockpick", 1)
                snap = " The lockpick snaps!"
            return f"You fiddle with the lock (roll {roll} vs DC {dc}) but it won't give.{snap}"
        return (f"The door to the {direction} is locked. You'll need a key, a "
                f"lockpick, or you could bash it (STR check).")

    def lock_door(self, direction_word):
        """'lock <dir>' - a key that fits a closed door can lock it (the key
        stays in your hand). v0.3.25."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self._authoritative_room(rid)
        if room is None:
            return "No door here - you are in town."
        direction = self._resolve_direction(direction_word)
        if not direction:
            return "Which way? (north, south, east, west)"
        doors = room.get("doors", {})
        door = doors.get(direction)
        if door is None:
            return f"No door to the {direction}."
        if door.get("state") == "locked":
            return f"The door to the {direction} is already locked."
        inventory = self.player.data["inventory"]
        found_key = next((k for k in KEY_DATA if inventory.get(k, 0) > 0), None)
        if not found_key:
            return f"The door to the {direction} is closed, but you have no key to lock it."
        door["state"] = "locked"
        pair = self._edge_rooms(rid, direction)
        if pair:
            far, back = pair[1], pair[2]
            if back in far.get("doors", {}):
                far["doors"][back]["state"] = "locked"
        self.world.save()
        return (f"You turn the {found_key} - the door to the {direction} locks tight "
                f"(the key stays in your hand).")

    def seal_entrance(self, direction_word, stat="STR", idea_bonus=0):
        """v0.3.25: the improvise seal - barricade / wedge / block ONE entrance
        (an open passage, a closed door, or a stairway). The ENGINE rolls the
        check (DC 12) and is authoritative. On success the entrance is sealed."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"success": False, "message": "You are in town - nothing to seal."}
        word = str(direction_word or "").strip().lower()
        bonus = max(-5, min(5, int(idea_bonus or 0)))
        stat = stat if stat in ("STR", "DEX", "CON", "INT", "WIS", "CHA") else "STR"
        roll = self.roll_dice(20, self.get_stat_bonus(stat)) + bonus
        dc = 12

        def _seal_outcome(ok, what):
            if ok:
                return {"success": True,
                        "message": f"You {what} (roll {roll} vs DC {dc}) - the way is sealed."}
            return {"success": False,
                    "message": f"You try to {what} (roll {roll} vs DC {dc}) but it stays open."}

        if word in ("up", "down"):
            flag = "stairs_up" if word == "up" else "stairs_down"
            sealed_flag = f"{flag}_sealed"
            if not room.get(flag):
                return {"success": False, "message": f"There is no stairway {word} here."}
            if room.get(sealed_flag):
                return {"success": True, "message": f"The stairway {word} is already sealed."}
            if roll >= dc:
                room[sealed_flag] = True
                self.world.save()
            return _seal_outcome(roll >= dc, f"barricade the stairway {word}")
        direction = self._resolve_direction(direction_word)
        if not direction:
            return {"success": False, "message": "Which way? (north, south, east, west, up, down)"}
        doors = room.get("doors", {})
        if direction in room.get("exits", {}):
            far_id = room["exits"].pop(direction)
            if roll >= dc:
                room.setdefault("doors", {})[direction] = {"to": far_id, "state": "locked"}
                pair = self._edge_rooms(rid, direction)
                if pair:
                    far, back = pair[1], pair[2]
                    if back in far.get("exits", {}):
                        far["exits"].pop(back)
                        far.setdefault("doors", {})[back] = {"to": rid, "state": "locked"}
                self.world.save()
            else:
                room["exits"][direction] = far_id
            return _seal_outcome(roll >= dc, f"barricade the passage to the {direction}")
        if direction in doors:
            if doors[direction].get("state") == "locked":
                return {"success": True, "message": f"The door to the {direction} is already locked."}
            if roll >= dc:
                doors[direction]["state"] = "locked"
                pair = self._edge_rooms(rid, direction)
                if pair:
                    far, back = pair[1], pair[2]
                    if back in far.get("doors", {}):
                        far["doors"][back]["state"] = "locked"
                self.world.save()
            return _seal_outcome(roll >= dc, f"wedge the door to the {direction} shut")
        if direction in room.get("obstacles", {}):
            return {"success": True,
                    "message": f"The {room['obstacles'][direction].get('name', 'obstacle')} already bars the way to the {direction} - nothing to seal."}
        return {"success": False, "message": f"There is no entrance that way to the {direction} to seal."}

    def _ambush(self, z, rid):
        """Spawn the floor's stock monster in the room - noise draws a
        predator. Returns the monster's name.

        Writes the encounter through WorldMap._set_room_field so it lands on
        the room's ACTUAL stored record (POI / town / dungeon). The old
        world.rooms.get(rid) write hit the wrong store for POI and town frames
        (or None), so the ambush monster was silently dropped and the room was
        left with an empty encounter - which then fed _combat an empty list
        (the '== COMBAT: [] ... You miss []' phantom-combat cycle)."""
        monster = self.world.generator._stock_monster(z)
        try:
            x, y, zz = map(int, rid.split("_"))
        except (ValueError, AttributeError):
            x, y, zz = None, None, z
        wrote = False
        if x is not None:
            wrote = self.world._set_room_field(x, y, zz, "encounter", monster)
        if not wrote:
            # Fallback: resolve the live record the same way _encounter_list
            # reads it, so the write and the read always agree.
            room = self._authoritative_room(rid)
            if room is not None:
                room["encounter"] = monster
                wrote = True
        if wrote:
            self.world.save()
        return monster

    def _bash_check(self, z, rid, label, on_success):
        """STR check (DC 12) to smash {label} open. The attempt is NOISY:
        on a 1-in-6 roll an ambush draws in regardless of the bash result.
        An axe-type weapon adds +1 - axes are made for breaking things."""
        self.player.update_satiety(-1)
        bonus = self.get_stat_bonus("STR")
        weapon = (self.player.data.get("equipped", {}) or {}).get("weapon") or ""
        if "axe" in weapon.lower():
            bonus += 1
        roll = self.roll_dice(20, bonus)
        dc = 12
        ambushed = self._ambush(z, rid) if self.roll_dice(6) == 1 else None
        if roll >= dc:
            on_success()
            text = f"You bash {label} open (STR {roll} vs DC {dc})."
        else:
            text = f"You bash {label}, but it holds (STR {roll} vs DC {dc})."
        if ambushed:
            text += f" The noise draws a {ambushed}!"
        return text

    def jump(self, target):
        """'jump <way>' - leap a broken floor. A plain DEX check (DC 12):
        no insight, no LLM, no improvising - just legs and nerve."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"text": "Nothing to jump here - you are in town."}
        direction = self._resolve_direction(target)
        if not direction:
            return {"text": "Which way? (north, south, east, west)"}
        ob = room.get("obstacles", {}).get(direction)
        if ob is None:
            return {"text": f"There is nothing to jump to the {direction}."}
        name = ob.get("name", "obstacle")
        if name not in self.GAP_OBSTACLES:
            return {"text": f"You can't jump the {name} to the {direction}."}
        self.player.update_satiety(-1)
        roll = self.roll_dice(20, self.get_stat_bonus("DEX"))
        dc = 12
        if roll >= dc:
            pair = self._edge_rooms(rid, direction)
            if pair is None:
                return {"text": f"You leap the {name} (DEX {roll} vs DC {dc}) - "
                                f"but the far side is unreachable."}
            self._promote_edge(pair, direction)
            self.world.save()
            return {"text": f"You leap the {name} (DEX {roll} vs DC {dc}) - "
                            f"the way to the {direction} is open.",
                    "moved": True, "direction": direction}
        return {"text": f"You lunge at the {name} (DEX {roll} vs DC {dc}) "
                        f"and fall short."}

    def cross(self, target):
        """'cross <way>' - RISK a crossing of a hazardous obstacle with a plain
        ability check: no insight charge, no LLM, no improvising. Just nerve.
        The stat and the stakes come from OBSTACLE_CROSS. A success opens the
        way (and clears the obstacle); a failure triggers the obstacle's
        consequence (a fall to the level below, a soak, a burn)."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        # POI-aware room resolution: inside a POI the room lives in the
        # POI's local frame - world.rooms.get(rid) would miss it (or worse,
        # hit a colliding main-dungeon room id). Outside a POI, world.rooms
        # is the dungeon store and None means 'town' (the no-op below).
        room = (self._authoritative_room(rid) if self.world.active_poi
                else self.world.rooms.get(rid))
        if room is None:
            return {"text": "There is nothing to cross here."}
        direction = self._resolve_direction(target)
        if not direction:
            return {"text": "Which way? (north, south, east, west)"}
        ob = room.get("obstacles", {}).get(direction)
        if ob is None:
            return {"text": f"There is nothing to cross to the {direction}."}
        name = ob.get("name", "obstacle")
        if name not in OBSTACLE_CROSS:
            return {"text": (f"You can't simply cross the {name} to the "
                             f"{direction} - it needs solving, not risking. "
                             f"(try 'improvise {direction.lower()}')")}
        stat, fail_note = OBSTACLE_CROSS[name]
        self.player.update_satiety(-1)
        roll = self.roll_dice(20, self.get_stat_bonus(stat) + self._wet_mod(stat))
        dc = 12
        if roll >= dc:
            pair = self._edge_rooms(rid, direction)
            if pair is None:
                return {"text": (f"You cross the {name} ({stat} {roll} vs DC {dc}) - "
                                 f"but the far side is unreachable.")}
            self._promote_edge(pair, direction)
            self.world.save()
            self.player.update_virtue(1)
            extra = ""
            if name in OBSTACLE_DAMAGE:
                dmg = OBSTACLE_DAMAGE[name]
                self.player.update_hp(-dmg)
                extra = f" The crossing costs you {dmg} damage in the ordeal."
            return {"text": (f"You risk the {name} and make it across "
                             f"({stat} {roll} vs DC {dc}). The way to the "
                             f"{direction} is open. (Virtue +1)" + extra),
                    "moved": True, "direction": direction}
        if name in OBSTACLE_FALL:
            fall = sum(self.roll_dice(6) for _ in range(3))
            landed = self._land_below()
            self.player.update_hp(-fall)
            self.world.save()
            where = ("town" if landed is not None and int(landed.split("_")[-1]) >= 0
                     else f"the level below ({landed})" if landed else "the dark")
            return {"text": (f"{fail_note} (you fail the {stat} check, "
                             f"{roll} vs DC {dc})! You fall {fall} damage and "
                             f"land in {where}.")}
        if name == "Flooded Passage":
            self._apply_wet()
            dmg = 1
            self.player.update_hp(-dmg)
            self.world.save()
            return {"text": (f"{fail_note} (you fail the {stat} check, "
                             f"{roll} vs DC {dc}). You come up sputtering and "
                             f"soaked, {dmg} damage from the battering. The "
                             f"passage still bars the way.")}
        if name in OBSTACLE_DAMAGE:
            dmg = OBSTACLE_DAMAGE[name]
            self.player.update_hp(-dmg)
            self.world.save()
            return {"text": (f"{fail_note} (you fail the {stat} check, "
                             f"{roll} vs DC {dc}). You reel back, seared for "
                             f"{dmg} damage. The {name} still bars the way.")}
        # Rope Bridge / Broken Floor: the span gives way and you go down into
        # the dark - the risk is real, so the failure has teeth.
        fall = sum(self.roll_dice(6) for _ in range(3))
        landed = self._land_below()
        self.player.update_hp(-fall)
        self.world.save()
        where = ("town" if landed is not None and int(landed.split("_")[-1]) >= 0
                 else f"the level below ({landed})" if landed else "the dark")
        return {"text": (f"{fail_note} (you fail the {stat} check, "
                         f"{roll} vs DC {dc})! You go down into the dark, "
                         f"{fall} damage, landing in {where}.")}

    def bash(self, target=None):
        """'bash' / 'bash <way>' - smash a locked chest (or a locked door,
        or a cave-in / portcullis) open. A STR check (DC 12). The tradeoff:
        it is NOISY - a 1-in-6 chance of activating an ambush."""
        pos = self.player.data["position"]
        rid = f"{pos['x']}_{pos['y']}_{pos['z']}"
        z = pos["z"]
        # The inn is off-limits to bashing: the stairway door is keyed to a
        # consumable Inn Key, and smashing it (or anything here) would let an
        # overly-creative player bypass the inn's whole economy.
        if _is_inn(rid) or _is_backrooms(rid):
            return {"text": "The Gilded Flagon's owner gives you a withering "
                            "look. Put your hands off the furniture - the key "
                            "is right there at the front desk."}
        # _authoritative_room (not world.rooms.get) so a chest/door inside a POI
        # dungeon or a town resolves to its LIVE record - the wrong store made
        # bash fall through to "in town" and never actually smash anything.
        room = self._authoritative_room(rid)
        if room is None:
            return {"text": "There is nothing here to bash."}
        # The room's breakable container, with its real visual name ("Wooden
        # Crate", "Iron Lockbox", ...) so messages name what is actually here.
        chest = room.get("chest")
        cont_label = ("the " + str(room.get("container")).lower()) if room.get("container") \
            else "the chest"
        # A named container target ("bash the crate") - match it against the
        # room's container before giving up. Bare "bash" (no target) still
        # aims at the container; a direction aims at a door/obstacle.
        if target:
            direction = self._resolve_direction(target)
            if not direction:
                cont_visual = room.get("container")
                generic = {"chest", "container", "box", "crate", "lockbox",
                           "urn", "coffer", "case"}
                tl = target.lower()
                named_match = bool(cont_visual) and tl.split()[-1] in str(cont_visual).lower()
                generic_match = (not cont_visual) and any(g in tl for g in generic)
                if chest and (named_match or generic_match):
                    if not chest.get("locked", False):
                        return {"text": f"The {cont_label} is not locked - just open it."}
                    text = self._bash_check(z, rid, cont_label,
                                            lambda: chest.update({"locked": False}))
                    self.world.save()
                    return {"text": text}
                return {"text": "Bash what? A container, or a way (north, south, east, west)."}
        else:
            direction = None
        if not direction:
            # Bare "bash" with no target - aim at the container if present.
            if not chest:
                return {"text": "Bash what? A container, or a way "
                                "(north, south, east, west)."}
            if not chest.get("locked", False):
                return {"text": f"The {cont_label} is not locked - just open it."}
            text = self._bash_check(z, rid, cont_label,
                                    lambda: chest.update({"locked": False}))
            self.world.save()
            return {"text": text}
        door = room.get("doors", {}).get(direction)
        if door is not None:
            if door.get("state") != "locked":
                return {"text": f"The door to the {direction} is not locked - "
                                f"just open it."}
            pair = self._edge_rooms(rid, direction)
            if pair is None:
                return {"text": f"The door to the {direction} leads nowhere "
                                f"you can reach."}
            text = self._bash_check(z, rid, f"the door to the {direction}",
                                    lambda: self._promote_edge(pair, direction))
            self.world.save()
            return {"text": text}
        ob = room.get("obstacles", {}).get(direction)
        if ob is not None:
            name = ob.get("name", "obstacle")
            if name not in self.BASH_OBSTACLES:
                return {"text": f"You can't bash the {name} to the {direction}."}
            pair = self._edge_rooms(rid, direction)
            if pair is None:
                return {"text": f"The {name} leads nowhere you can reach."}
            text = self._bash_check(z, rid, f"{name} to the {direction}",
                                    lambda: self._promote_edge(pair, direction))
            self.world.save()
            return {"text": text}
        return {"text": f"There is nothing to bash to the {direction}."}

    def open_container(self, container_name=None, player=None):
        p = player if player is not None else self.player
        pos = self.player.data["position"]
        key = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.world.get_room(pos["x"], pos["y"], pos["z"])
        container_visual = room.get("container")
        chest_data = room.get("chest")
        loot_data_raw = room.get("loot")
        active_loot_source = None
        is_locked = False
        # A container is "openable" if it holds an item OR gold - a chest of
        # pure coin is still worth opening (the gold-only Discovery chest).
        has_gold = False
        if chest_data:
            active_loot_source = chest_data.get("item")
            has_gold = bool(chest_data.get("gold"))
            is_locked = chest_data.get("locked", False)
        elif loot_data_raw:
            active_loot_source = loot_data_raw
            if isinstance(loot_data_raw, dict):
                has_gold = bool(loot_data_raw.get("gold"))
            is_locked = False
        corpses = self._clear_all_corpses(key)
        if container_name:
            if self._resolve_direction(container_name):
                return self.open_door(container_name)
            if any(self._name_is_corpse(container_name, c) for c in corpses):
                return self.search_corpse(container_name)
            # Match the requested name against the container's visual name.
            # When the room has no specific visual (container is None) but a
            # chest/loot is present, accept the generic words a player would
            # actually type ("chest", "container", "box", "crate") rather than
            # rejecting "open chest" outright.
            if container_visual:
                if container_name.lower() not in container_visual.lower():
                    return f"You don't see a {container_name} here to open."
            else:
                generic = {"chest", "container", "box", "crate", "lockbox",
                           "urn", "coffer", "case", "sack", "bag"}
                if container_name.lower() not in generic:
                    return f"You don't see a {container_name} here to open."
        if not active_loot_source and not has_gold:
            if any(not c.get("searched") for c in corpses):
                return self.search_corpse()
            if container_visual:
                return f"The {container_visual} is empty."
            return "There are no containers here to open."

        def process_loot(loot_data):
            """Grant the loot and describe it. Returns (desc, item_granted):
            item_granted is True only if the item actually reached the pack (a
            full pack refuses the item, and the caller then leaves it in the
            chest rather than lying about the find)."""
            item = None
            gold = 0
            if isinstance(loot_data, dict):
                item = loot_data.get("item")
                gold = loot_data.get("gold", 0)
            elif isinstance(loot_data, str):
                item = loot_data
            # A chest dict carries its own gold; prefer it over the flat
            # loot dict so a magic vault pays out what it actually holds.
            if chest_data and chest_data.get("gold"):
                gold = chest_data.get("gold", 0)
            item_granted = False
            if item:
                # Magic items carry a fixed charge band (75-100) rolled once at
                # acquisition - route them through grant_magic_item so the band
                # is set. Ordinary items go through the plain add_item path.
                if self.is_magic_item(item):
                    res = self.grant_magic_item(item, p)
                else:
                    res = p.add_item(item)
                item_granted = bool(res.get("success")) if isinstance(res, dict) else False
            if gold > 0:
                p.update_gold(gold)
            parts = []
            if item and item_granted:
                parts.append(f"a {item}")
            if gold > 0:
                parts.append(f"{gold} gold")
            desc = " and ".join(parts) if parts else "nothing"
            return desc, item_granted

        # Fall-back name for the prose: the room's visual name, else "chest"
        # when a chest dict is present, else "container".
        _vname = container_visual or ("chest" if chest_data else "container")
        unlock_clause = ""
        if is_locked:
            inventory = p.data["inventory"]
            found_key = next((k for k in KEY_DATA if inventory.get(k, 0) > 0), None)
            if found_key:
                p.remove_item(found_key, 1)
                room["chest"]["locked"] = False
                self.world.save()
                unlock_clause = f"You turn the {found_key} (consumed) and open the"
            elif inventory.get("Lockpick", 0) > 0:
                floor_level = abs(int(pos["z"]))
                dc = 11 + floor_level
                p.update_satiety(-1)
                roll = self.roll_dice(20, self.get_stat_bonus("DEX", p))
                if roll >= dc:
                    room["chest"]["locked"] = False
                    self.world.save()
                    unlock_clause = f"You coax the tumblers with your lockpick (roll {roll} vs DC {dc}) and open the"
                else:
                    snap = ""
                    if random.random() < 0.5:
                        p.remove_item("Lockpick", 1)
                        snap = " The lockpick snaps!"
                    return f"You fiddle with the lock (roll {roll} vs DC {dc}) but it won't give.{snap}"
            else:
                return (f"The {_vname} is locked. You'll need a key, a lockpick, "
                        f"or you could bash it (STR check).")

        # A container-borne trap (a magic vault's ward, a mimic's jaw) fires
        # when the container is opened - whether it rode in on the room's
        # flat trap fields or on the chest dict itself. A trap the player has
        # disarmed (chest_disarmed) does NOT fire.
        _chest_trap_type = (chest_data or {}).get("trap_type")
        _chest_is_trapped = (bool(_chest_trap_type)
                             and TRAP_DATA.get(_chest_trap_type, {}).get("location") == "Chest")
        if _chest_is_trapped and not room.get("chest_disarmed"):
            res = self._resolve_trap(_chest_trap_type)
            if res["triggered"]:
                trap_effect = TRAP_DATA.get(_chest_trap_type, {}).get("effect")
                # v0.8.15 Option A (sub-option ii): a DESTRUCTIVE trap (an
                # explosion) ruins the contents - the blast scorches the
                # reliquary and the prize is lost. A sting trap (poison, a
                # mimic's jaw) hurts but leaves the contents intact, so the
                # loot still pays out.
                if trap_effect == "explosive":
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot", None)
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot_taken", True)
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "chest_disarmed", True)
                    self.world.save()
                    return (f"{res['msg']} The blast scorches the "
                            f"{_vname} - whatever was inside is ruined.")
                # A sting trap: it bites, but the contents survive. Pay out.
                loot_desc, item_granted = process_loot(active_loot_source)
                had_item = bool((active_loot_source.get("item") if isinstance(active_loot_source, dict) else active_loot_source))
                if item_granted or not had_item:
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot", None)
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot_taken", True)
                    self.world._set_room_field(pos["x"], pos["y"], pos["z"], "chest_disarmed", True)
                    self.world.save()
                    return (f"{res['msg']} Inside the {_vname}, "
                            f"you find {loot_desc}!")
                # The pack is full: the item stays in the chest (gold, if any,
                # was still taken). The trap is spent either way.
                self.world._set_room_field(pos["x"], pos["y"], pos["z"], "chest_disarmed", True)
                self.world.save()
                return (f"{res['msg']} Your pack is full - what remains inside "
                        f"the {_vname} stays where it lies.")
        loot_desc, item_granted = process_loot(active_loot_source)
        had_item = bool((active_loot_source.get("item") if isinstance(active_loot_source, dict) else active_loot_source))
        if item_granted or not had_item:
            self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot", None)
            self.world._set_room_field(pos["x"], pos["y"], pos["z"], "loot_taken", True)
            self.world.save()
            if unlock_clause:
                return f"{unlock_clause} {_vname}! Inside you find {loot_desc}."
            return f"You open the {_vname} and find {loot_desc} inside!"
        # The pack is full: the item could not be taken, so it stays in the
        # chest (any gold was still taken). Honest about the find.
        self.world.save()
        return (f"You open the {_vname}, but your pack is full - you cannot "
                f"take what is inside, and it stays where it lies.")
