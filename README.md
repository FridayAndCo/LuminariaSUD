# LuminariaSUD

A small, data-driven fantasy RPG you can play in a terminal or a browser —
and fork without fear. The rules run on a **deterministic engine**; a local
LLM provides the voice: narration, NPC conversation, and improvised solutions.

You are the Protector of Luminaria, a city of drifting memories and a dimming
lamp. A town hub (temple, shops, tavern, eccentric citizens with errands for
you) sits beside a dungeon of procedural floors. Explore, fight, trade, take
quests, and report your deeds.

---

## Gameplay features (what you can do)

A quick tour of what's built in, by area. Everything below is playable today.

**Exploration & town**

- A town hub (temple, shops, tavern, housing districts, eccentric citizens)
  beside a dungeon of procedural floors.
- `look` / `search` to re-read a room and hunt for traps and hidden things.
- Containers, floor drops, and obstacles to clear; the Great Beacon and the
  city's dimming lamp set the mood.

**Overworld & POIs**

- Beyond the town gate is the **overworld** (z=11) — a wide, procedurally
  generated expanse. Walk `Out` the Lantern Close and the open sky is on.
- **Caves** are scattered across it: `enter` to step into one (its own
  little room graph), `leave` or `up` to come back out where you found it.
  **Towns** are placed too — a gate for now, the real town behind it
  lands next.

**Combat**

- Combat auto-starts when something blocks your way: `attack`, `flee`, or
  `parley` your way out.
- Traps (poison and curse glyphs), cursed items, and negative shrines to
  mind.
- Corpses to loot after a fight.

**Magic & improvise**

- Mix reagents into spells from what you carry (`cast`) — damage, control,
  utility, and LLM-tool spells (Polymorph, Commune with the Dead,
  Telekinesis, Speak with Plants/Animals, Wish).
- `improvise` to try *anything else* — the GM resolves it (costs 1 insight).

**Quests & social**

- Citizens offer tasks in conversation — step-based: gather/bring, slay,
  speak-with, visit, and multi-step quests that advance one step at a time.
- Choice/decision quests with engine-validated consequences
  (`quest decide <option>`).
- Turn-in sometimes goes to a *different* NPC than the one who gave the task.
- `lore` for grounded world Q&A; `confer` to report deeds to Lord Raika.

**Time & virtue**

- Day phases, sleep, and inn stays — the town changes with the clock.
- Two virtue channels: the soft one (discrete events, may drag negative) and
  the hard quest-complete award; deeds are tallied for `confer`.

**Multiplayer (the "Caller" model)**

- Up to three satellites as *full players* (own pack, stats, and gold)
  co-located with the Caller.
- Satellites lock in their next-turn combat action, post freeform actions,
  shop freely on their own pack, and chat to the party.
- The Caller drives where the party goes and resolves first; revive a fallen
  satellite at the Temple.

**Web & terminal**

- Terminal mode (no third-party packages) and a web shell you can play
  almost entirely by **pointing and clicking**.
- The web shell's **ACTIONS panel** is a unified control surface: every
  action available in the current room is a clickable button — the compass
  (move), `look`/`search`, `open`, `attack`/`parley`/`flee`, `shop`, quest
  accept/decline/abandon/decide, `cast`, `sleep`, `improvise`, and more.
  A button lights only when its action is available, so the panel always
  mirrors the room. The obstacle button even relabels itself to the verb
  the engine resolves for the way (jump / bash / improvise).
- Clickable **hotspots** in the room panel (NPCs, monsters, containers,
  traps, corpses, shrines), a HUD, a paper-doll inventory, and per-role
  pack panels.
- A live shared feed for every browser in the party.

**Engine & LLM design**

- ~95% deterministic — same seed, same world; you can audit, mod, or diff it.
- The LLM is a bounded storyteller: it only calls existing engine tools, and
  each escalation costs an insight charge.
- Content without code — the whole world lives in `data/*.json`.

## The overworld (z=11): outline & goals

The town has always sat beside a dungeon. v0.3.30 opens a third realm
beyond the town gate: the **overworld**.

**How it's built**

- The overworld is a lazy, procedural grid at `z = 11`. Each tile is a
  pure function of its coordinates and the world seed, so the expanse can
  be "fairly huge" without living in memory — walk a tile and it
  materializes.
- Terrain is banded by a value-noise field: **Mountain Pass**, **Hills**,
  **Forest**, **Plains**, and **Marsh**, each with its own look and mood.
- **Points of interest (POIs)** — small **caves** and **towns** — are
  placed deterministically across the grid. Each POI is a self-contained
  room graph entered through a *coordinate-frame switch*: `enter` flips
  you into the POI's local space (a cave is a handful of rooms with an
  `Up` way back out; a town is a gate for now), and `leave` / `up` returns
  you to the overworld tile where you found it.
- The town and the overworld meet at the **gate**: the Lantern Close
  carries an `Out` exit to the gate tile, and the gate tile carries an
  `In` exit back into the town.
- **The open road is dangerous.** Moving across the overworld can spring
  a **wild encounter** (terrain-keyed, a "level 4 zone"); **roads are
  safer** - a lower chance, and a road table of lone bandits and small
  bands. **Camping** (sleep with a bedroll) on the open ground is a
  1-in-6 chance of drawing an encounter.
- **Traveling merchants** are rare: a sparse grid, each pitching a
  **limited pack** of assorted goods on the open ground. Find one and
  `shop` to trade.

**Where it's going (the goals)**

The overworld is the frame for a bigger map. It's built in phases:

- **Phase 1 (done)** — the foundation: the overworld grid, the POI
  registry, the coordinate-frame switch, a deterministic cave generator,
  and the town↔overworld gate.
- **Phase 2 (done)** — real procedural **towns** (a room graph + a shop
  roster, in size tiers — a town's size is its shop count).
- **Phase 3 (done)** — **roads** (A* paths weighted by terrain cost) and
  a movement rhythm that makes the overworld feel like distance, not a maze.
- **Phase 4 (done)** — **encounters** on the open road (random + a rest
  chance) and **merchants** who travel the overworld.
- **Phase 5** — a **second town** and **landmarks** — named places that
  give the expanse a shape and a reason to cross it.

The through-line: the overworld turns the game from "a town and a
dungeon" into "a world you can cross," with towns as the places to rest
and caves as the things to clear along the way.

## Just here to play it? Start here.

**You need:** Python 3.10+, and any OpenAI-compatible LLM endpoint running
somewhere reachable — koboldcpp, llama.cpp server, LM Studio, or a hosted API.
The LLM is part of the *intended* experience (it voices the citizens and
narrates your deeds), but the game still plays without one: movement, combat,
loot, quests and shops are all resolved by the engine — only prose and free
conversation go flat. If `config.json` still has the placeholder URL, the game
opens by telling you that narration and improvise are unavailable — everything
else plays as-is.

```bash
git clone https://github.com/FridayAndCo/LuminariaSUD.git
cd LuminariaSUD
```

Edit `config.json` — point it at your model:

```json
{
  "api_url": "http://192.168.1.50:5001/v1",
  "model": "koboldcpp/YourModelName"
}
```

Then run it. **Terminal mode needs no third-party packages at all** — plain
Python is enough:

```bash
python3 luminaria.py     # or `python luminaria.py`, depending on your OS/environment
```

(`rich` adds color and panels to the terminal if you already have it installed;
the game plays fine without it.)

Web mode needs `fastapi` + `uvicorn`. The easiest way to get those is
[uv](https://docs.astral.sh/uv/) — it creates its own virtualenv, installs the
dependencies, and launches, with no PEP 668 headache on modern Debian/Ubuntu:

```bash
uv run python api.py --port 8090    # -> browse http://127.0.0.1:8090
```

Running terminal mode *through* uv works too, and is how you opt in to the
optional color extra:

```bash
uv run python luminaria.py              # plain (no extras)
uv run --extra rich python luminaria.py # with rich color
```

Prefer plain pip? `python3 -m venv .venv && source .venv/bin/activate &&
pip install -r requirements.txt` (or `pip install -e ".[rich]"` for the
color extra).

Saves live in `state/` and start empty on a fresh clone — the game creates
your character on first run.

### The commands you actually need

| | |
|---|---|
| `n` `s` `e` `w` `u` `d` | move (north, south, …, up, down) |
| `look` / `search` | see the room again / hunt for traps and hidden things |
| `talk` | free-flowing conversation with an NPC present (the LLM voices them) |
| `quest` | your current task — `quest accept` / `quest decline` / `quest abandon` / `quest decide <option>` (a decision quest) |
| `inv` / `equip` / `use` | inventory is forgiving: *"equip torch"* finds *"Torches (6)"* |
| `shop` / `buy` / `sell` | merchants are in the town (and some talk to you while selling) |
| `cast` | mix reagents into spells from what you carry |
| `sleep` | bedroll in the dungeon, or the inn — restores HP and insight |
| `improvise` (or `i`) | try *anything else* — the GM resolves it (costs 1 insight). Bare `improvise`/`i` asks **"What do you want to do?"**; `improvise <what you try>` uses it directly |
| `status` / `time` / `roll` | character panel / day & hour / ad-hoc die roll |
| `lore` | ask the world grounded questions (the LLM voices the answer) |
| `doctor` | validate + repair your save (reports issues and repairs) |
| `narrate` | toggle LLM prose on/off (**on by default**) |
| `save` / `help` / `quit` / `reset` | exactly what they say |

**When the parser doesn't recognise a line** (this is mode-aware):

- **Singleplayer:** you get a menu — **(I)mprovise** or **(H)elp** for the
  command list. Pick **I** and you're asked *"What do you want to do?"*, so
  you can retype your idea into a clear improvise action (it costs 1 insight).
- **Multiplayer:** the line is passed straight to the shared feed as **chat** —
  the players talking to each other, not an improvise offer.

Combat auto-starts when something blocks your way: `attack`, `flee`, or
`parley` your way out.

---

## Multiplayer (the "Caller" model)

Multiplayer is one shared world driven by a single player — the **Caller** —
with up to three **satellites** standing at the Caller's side. There is no
separate server to run or configure beyond the normal web mode above: everyone
opens the same page and picks a role.

**The model, in one line:** the Caller drives the whole game (move, fight,
shop, quests, improvise) and is the one who decides *where the party goes*.
Satellites are **full players** co-located with the Caller: they have their
**own inventory, stats and gold**, they **lock in** their next-turn combat
action (Fight or Pass), they can post a freeform **action** to resolve on the
next turn (search, open, interact, scan — acting with *their own* gear), they
**shop freely** on their own pack (immediate — no waiting for the Caller), and
they **chat** to the party. A satellite cannot move the party — only the
Caller steers where it goes. When both act, the **Caller's command resolves
first, so conflicts resolve in the Caller's favor**. Loot and keys go to the
Caller; a satellite at 0 HP is *down* for the session; if the Caller dies
while a satellite is down, everyone respawns together, and the Caller revives
a fallen satellite at the Temple of Radiance. NPCs know a party is present.

### Starting a session

Open the web page — the mode picker appears on load (and again after a reset).

1. **How will you play?** → pick **Single-player** or **Multiplayer**.
2. If **Multiplayer**:
   - **how many players?** → 1 / 2 / 3 / 4 (the party size).
   - **Who are you in this session?** → **Caller (P1)**, **Player 2**,
     **Player 3**, or **Player 4**. (Your slot can't be larger than the party
     size.)
3. **Start.**

### Joining (the satellites)

Each satellite just opens the same page and picks **Multiplayer** → a party
size → their slot (**Player 2 / 3 / 4**) → **Start**. That's it — no invite,
no key, no config. The satellite lands at the Caller's side and gets a small
panel *instead of* the command box:

- **Lock in: Fight** / **Lock in: Pass** — set this satellite's next-turn
  combat action. (No input = Pass, so the game never waits on a satellite.)
- **what do you want to DO? …** + **Act** — post a freeform action to resolve
  on the next turn. The satellite is a full player: it acts with its *own*
  inventory, stats and gold (search, open a chest, interact with an obstacle,
  scan for magic, discard an item…). It cannot move the party.
- **shop (your own gold)** + **Buy** / **Sell** — trade with a merchant in the
  current room on the satellite's *own* pack. This is **immediate** (not
  buffered): a satellite shops freely with its own gold into its own
  inventory, without waiting for the Caller's next turn.
- **say something to the party…** — post a line to the shared feed (the big
  chat window).

Each satellite also sees its **own** Inventory and Character panels (HP,
fullness, scores, AC, gold, virtue, equipped, pack) — just its own, not a
party-wide roster. The Caller sees the Caller's; every browser renders its own
pack.

The **Caller (P1)** keeps the full command box and, on top of the normal
commands, the satellite verbs: `sat` (roster), `lockin` (see who's ready),
`sataction <slot> <what to do>` (queue a satellite's freeform action),
`revive` (raise a down satellite at the Temple), and `transfer` / `give` /
`hand` (move gear or gold between the Caller and a satellite).

> The shared feed is the one place everyone writes. In multiplayer, anything
> the Caller types that isn't a recognised command also lands there as chat —
> so the big window is a real party channel, not a command box.

---

## How the game works (a minute of theory)

- **95% deterministic.** The engine (`engine.py`) resolves movement, combat,
  traps, loot, time, and quests. Same seed, same world. You can audit it,
  mod it, or diff it — no mystery dice.
- **The LLM is a bounded storyteller, not the referee.** It restyles outcomes
  as prose, voices conversations, and inside weird rooms it may *escalate*
  into a small tool-calling loop — but it can only call existing engine
  tools, and each escalation costs an **insight charge** (restored by sleep).
  The engine stays authoritative.
- **Quests.** Citizens offer tasks in conversation — step-based: gather/bring,
  slay, speak-with, visit, and multi-step quests that advance one step at a
  time, plus choice/decision quests with engine-validated consequences. Some
  turn in to a *different* NPC than the one who gave them. Completing one is
  **+5 Virtue** and coin; one active quest at a time; abandoning costs −5
  (but never drags negative virtue lower — Anti-Shrine runs are safe).
- **Virtue & confer.** Deeds are tallied; report to Lord Raika at the castle
  (`confer`) for a capped virtue boost, once per sleep.
- **Time matters.** Day phases, sleep, inn stays, and quest offers keyed to
  the day — the town changes with the clock.

---

## Build on it: content without code

Almost everything about the world lives in `data/*.json`. Adding content is
usually *adding a key to a file*, not editing Python:

| Want to add… | Edit… | What it looks like |
|---|---|---|
| **A room / area** | `data/town_map.json` | Rooms keyed by `"x_y_z"` with a `name`, `description`, and `exits` pointing at other keys. Add a key, stitch two exits together, done. (Town rooms are hand-authored here; dungeon floors are generated and persisted in `state/world_map.json`.) |
| **An NPC** | `data/npcs.json` | Name, description, `traits` (voice), `hints` (what they know), optional `shop`. Keyed by the room they stand in. |
| **A monster** | `data/bestiary.json` + `data/encounter_tables.json` | `{"ac": 15, "hp": 30, "atk": 6, "special": ["petrify"]}`, then put its name on a floor's encounter table. |
| **An item** | `data/items_ledger.json` + `data/shop_inventory.json` | Category, price, rarity — then list it in whichever shop should stock it. |
| **A quest** | `data/quests.json` | A template: giver (NPC name or `"any"`), archetype (`fetch`/`gather`/`kill`/`hunt`), objective, turn-in, gold. Settings control virtue reward, abandon penalty, and re-offer cooldown. |
| **Flavor** | `discoveries.json`, `traps.json`, `obstacles.json`, `floor_themes.json`, `spells.json`, `narrative.json`, `virtue.json` | Weird rooms, hazards, dungeon atmospheres, spell recipes, prose fragments, virtue rules. |

Balance tweaks are JSON edits. The `state/` folder holds your save (gitignored)
— delete it for a clean slate.

## Architecture (go deeper)

The repo is deliberately shaped so the game can be lifted into other apps:

```
engine.py     deterministic rules engine (stdlib only; reads data/, owns state/ saves)
luminaria.py  CLI game layer: Game.process_command(raw) + Game.snapshot()
io_layer.py    the seam: TerminalIO (classic REPL) or QueueIO (API-served)
ui.py           all output routes through ui.SINK — swap the sink, keep the game
api.py        FastAPI actor server: one Game, one worker thread, HTTP endpoints
tools.py      the bounded tool list the LLM is allowed to call
llm.py        OpenAI-compatible client
data/*.json   the entire world
```

- **`Game.process_command(raw)`** — drive the whole game one command-line at
  a time from *anything*: a REPL, an HTTP request, a test harness, a Discord
  bot.
- **`Game.snapshot()`** — a JSON view of everything a UI needs:
  room (with exits tagged `exit/door/obstacle/stairs` and hotspots tagged
  `npc/monster/container/trap/corpse/shrine`), player stats, inventory,
  position, insight, quest state, and pre-rendered HUD text. Any frontend can
  paint this.
- **`api.py` endpoints** — `GET /api/state`, `GET /api/events?cursor=N`,
  `POST /api/command {text}` (409 if busy), `POST /api/answer {text}` for
  blocking prompts (combat, menus, conversation), `POST /api/reset`. Multiplayer
  adds `POST /api/mode` (launch single/multi), `POST /api/lockin` (a satellite's
  next-turn action), `POST /api/chat` (the shared feed), `POST /api/transfer`
  (gear/gold to or from a satellite), `POST /api/action` (a satellite's freeform
  action, resolved on the next turn with its own gear), `GET /api/roster`, and
  `POST /api/claim`
  / `POST /api/release` (which browser holds a slot). The blocking
  conversation/combat loops survive HTTP: a command can pause on a prompt,
  stream new lines to the client, then finish when answered.

## License

**GNU General Public License v3.0** (GPL-3.0) — see [LICENSE](LICENSE).
Free to use, study, share, and adapt, on copyleft terms.
