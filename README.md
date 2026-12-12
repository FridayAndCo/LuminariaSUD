# LuminariaSUD

**A procedurally generated fantasy RPG you play in a terminal or browser —
narrated live by a local LLM, refereed by a deterministic engine.**

You are the Protector of Luminaria, a city of drifting memories and a
dimming lamp. Beyond the town gate lies a wide overworld of roads, wilds,
caves, mines, and towns — and beneath them all, the dungeon floors where
the world's shattered memories lie. Explore, fight, trade, take quests,
hire a company of companions, and chip away at an overarching quest that
takes months to finish.

**The pitch, in one breath:** classic dungeon-crawler bones — town hub,
open overworld, eight-level dungeons, loot, quests, virtue — with prose
that is *alive*. A local LLM narrates your deeds, voices a city that
forgets itself, and adjudicates any scheme you can describe. But the rules
are 95% deterministic code you can audit, mod, and fork; the LLM is a
bounded storyteller that can describe the world, never bend it.

What's in the box:

- **A world that generates itself** — towns with inns, barracks, and
  temples; an overworld of roads, terrain, and points of interest; caves,
  mines, and wild dungeons; the same seed always rebuilds the same world.
- **A party of hirelings** — take on a soldier, an archer, a thief, a
  healer, and more at the barracks. They fight beside you, carry your
  gear, pick your locks — and take a cut of your coin.
- **Click or speak** — every action is a button in the web shell *and* a
  typed command. The parser is forgiving; the improvise command is not.
- **Solo or co-op** — one shared world, up to four players. The Caller
  leads; satellites are full players with their own packs, combat turns,
  and shops.
- **An atmosphere layer** — dynamic weather, procedurally generated
  music, optional AI-generated portraits and scenery.
- **Content is just JSON** — rooms, NPCs, monsters, items, quests, spells,
  and shops all live in `data/*.json`. Mod the world without touching code.

**New to the game?** Read [`MANUAL.md`](MANUAL.md) first — an orientation
to the goal, the world, the controls, and your first steps.

---

## Gameplay features (what you can do)

**Exploration & town**

- A town hub (temple, shops, tavern, housing districts, eccentric citizens)
  beside a dungeon of procedural floors. Every town has an **inn** (a paid
  rest that heals and carries you to morning); road-connected towns also
  keep a **barracks** and may have a **temple**.
- `look` / `search` to re-read a room and hunt for traps and hidden things.
- Containers, floor drops, obstacles, traps, and corpses to loot.

**The overworld (z=11)**

- Beyond the town gate is a wide, procedurally generated expanse: banded
  terrain (Mountain Pass, Hills, Forest, Plains, Marsh), a deterministic
  **road network** with signposts, and terrain-aware travel.
- **Points of interest** are scattered across it: surface spots (ruins,
  sulfur springs, standing stones, shrines, abandoned wagons) and interiors
  you can enter — **caves**, **towns** (procedural, with shopkeepers),
  **abandoned mines** (3 levels of mineral wealth), and full **dungeons**
  (8 levels each).
- **The open road is dangerous**: wild encounters by terrain, safer on
  roads. Camping on the open ground risks an ambush. **Traveling merchants**
  pitch limited packs of goods on the wilds.

**The overarching quest: the Memory Stone**

- The artifact that held the world's memory was shattered; its fragments sank
  beneath every town when the rifts opened, and the underworld guards them.
- Every town has a **dungeon entrance**. Descend to the **8th level**, find
  the fragment in its ancient urn, and carry it back to the High Priestess —
  a hefty **50 Virtue** awaits each one.
- Die with a fragment and it returns to the dark where it belongs. There is
  always another dungeon on the horizon: the quest is a marathon by design.

**Combat**

- Combat auto-starts when something blocks your way: `attack`, `flee`, or
  `parley` your way out. Multi-monster groups, monster specials, and
  target-switching are all supported.
- **Ranged combat**: bows, crossbows, and slings with DEX to-hit,
  indoor/outdoor modifiers, opening volleys, and **ammo consumption**
  (arrows, bolts, and stones are real supplies — the Bowyer's Loft sells them).
- Traps, cursed items, and negative shrines to mind.
- **Two-handed weapons** commit both hands; **throwables** (spear, hand
  axe, dagger) fly on Strength and land where they stick.

**Party & hirelings**

- Hire a company at the **barracks** — up to your Charisma bonus in
  followers. Seven trades: torch-bearer, shield-bearer, soldier, thief,
  hauler, healer, and archer.
- Each does a real job: extra attacks in combat, +1 AC, lockpicking
  bonuses, +20 carry capacity, herbs gathered while you rest, free
  volleys with unlimited ammo, and a light in your hand that costs you
  no hand slot.
- They cost upfront coin **and a percentage cut** of everything you find.
  They are mortal: a struck blow can kill outright, and there is no
  revival. `roster` to browse the trades; `hire` / `release` to manage
  your payroll; `post` / `recall` to leave one waiting at an inn.

**Magic & items**

- Mix reagents into spells from what you carry (`cast`) — damage, control,
  utility, and LLM-tool spells (Polymorph, Commune with the Dead,
  Telekinesis, Speak with Plants/Animals, Wish).
- **Magic item vaults**: deep dungeon floors hold locked vaults with items
  of power — enchanted weapons and armor (+N to hit, damage, and AC),
  scrolls, staves, and curiosities. Charge bands are fixed at acquisition;
  what you find is what you get.
- `improvise` to try *anything else* — the GM resolves it (costs 1 insight).

**Quests & social**

- Citizens offer tasks in conversation — gather/bring, slay, speak-with,
  visit, choice/decision quests (`quest decide <option>`), and multi-step
  quests that advance one at a time.
- `lore` for grounded world Q&A; `confer` to report deeds to Lord Raika.

**Time, weather & virtue**

- Day phases, sleep, inn stays, and shop hours — the town changes with the
  clock (day shops close at night; the inn never does). Tip your server and
  heaven may take notice.
- **Dynamic weather** rolls across the overworld and shows on the room panel.
- **Procedural music** — a client-side Web Audio engine composes mood,
  scale, and combat percussion on the fly. No audio files, no streaming.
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
  A button lights only when its action is available.
- Clickable **hotspots** in the room panel (NPCs, monsters, containers,
  traps, corpses, shrines), a HUD, inventory, and per-role pack panels.
- A live shared feed for every browser in the party.
- A **Debug toggle** in the header reveals engine-level event detail when
  you want to see the machinery.

**Engine & LLM design**

- ~95% deterministic — same seed, same world; you can audit, mod, or diff it.
- The LLM is a bounded storyteller: it only calls existing engine tools, and
  each escalation costs an insight charge.
- Content without code — the whole world lives in `data/*.json`.

---

## Just here to play it? Start here.

**You need:** Python 3.10+, and any OpenAI-compatible LLM endpoint running
somewhere reachable — koboldcpp, llama.cpp server, LM Studio, or a hosted API.
The LLM is part of the *intended* experience (it voices the citizens and
narrates your deeds), but the game still plays without one: movement, combat,
loot, quests and shops are all resolved by the engine — only prose and free
conversation go flat.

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

Then run it. **Terminal mode needs no third-party packages at all**:

```bash
python3 luminaria.py     # or `python luminaria.py`, depending on your OS
```

(`rich` adds color and panels to the terminal if you already have it.)

Web mode needs `fastapi` + `uvicorn`. The easiest way is [uv](https://docs.astral.sh/uv/):

```bash
uv run python api.py --port 8090    # -> browse http://127.0.0.1:8090
```

Prefer plain pip? `python3 -m venv .venv && source .venv/bin/activate &&
pip install -r requirements.txt`.

Saves live in `state/` and start empty on a fresh clone.

### The commands you actually need

| | |
|---|---|
| `n` `s` `e` `w` `u` `d` | move (north, south, …, up, down) |
| `in` / `out` | town gate ↔ overworld |
| `enter` / `leave` | step into / out of a cave, town, mine, or dungeon |
| `look` / `search` | see the room again / hunt for traps and hidden things |
| `talk` | free-flowing conversation with an NPC present |
| `quest` | your current task — `accept` / `decline` / `abandon` / `decide <option>` |
| `inv` / `equip` / `use` | inventory is forgiving: *"equip torch"* finds *"Torches (6)"* |
| `shop` / `buy` / `sell` | merchants (town shops, traveling merchants) |
| `roster` / `hire` / `release` | your hirelings — browse the trades, take one on, dismiss one |
| `post` / `recall` | leave a hireling waiting at an inn / call them back to the party |
| `cast` | mix reagents into spells from what you carry |
| `sleep` | bedroll in the dungeon or on the wilds, or the inn |
| `improvise` (or `i`) | try *anything else* — the GM resolves it (costs 1 insight) |
| `status` / `time` / `roll` | character panel / day & hour / ad-hoc die roll |
| `lore` | ask the world grounded questions |
| `meditate` | at a shrine: virtue, and sometimes more |
| `narrate` | toggle LLM prose on/off (**on by default**) |
| `doctor` | validate + repair your save |
| `save` / `help` / `quit` / `reset` | exactly what they say |

**When the parser doesn't recognise a line** (mode-aware): in singleplayer
you get a menu — **(I)mprovise** or **(H)elp**. In multiplayer the line goes
to the shared feed as **chat**.

Combat auto-starts when something blocks your way: `attack`, `flee`, or
`parley` your way out.

---

## Multiplayer (the "Caller" model)

One shared world driven by a single player — the **Caller** — with up to
three **satellites** at the Caller's side. No separate server: everyone opens
the same page and picks a role.

The Caller drives the whole game and decides *where the party goes*.
Satellites are **full players**: own inventory, stats and gold; they **lock
in** their next-turn combat action, post freeform **actions** (search, open,
interact, scan — with *their own* gear), **shop freely** on their own pack
(immediate, no waiting), and **chat** to the party. A satellite cannot move
the party. When both act, the **Caller resolves first**. Loot goes to the
Caller; a satellite at 0 HP is *down* for the session; `revive` raises them
at the Temple.

**Starting:** open the web page → pick Single-player or Multiplayer → party
size → your slot → Start. Each satellite just opens the same page and picks
their slot — no invite, no key, no config. Satellites get a compact panel:
Fight/Pass lock-in, a freeform action box, their own shop row, and party
chat — plus their **own** Inventory and Character panels.

The Caller keeps the command box plus satellite verbs: `sat` (roster),
`lockin`, `sataction <slot> <what>`, `revive`, and `transfer` / `give` /
`hand`.

---

## How the game works (a minute of theory)

- **95% deterministic.** The engine (`engine.py`) resolves movement, combat,
  traps, loot, time, and quests. Same seed, same world.
- **The LLM is a bounded storyteller, not the referee.** It restyles outcomes
  as prose, voices conversations, and may *escalate* into a small
  tool-calling loop — but it can only call existing engine tools, and each
  escalation costs an **insight charge** (restored by sleep).
- **Death has teeth.** Dying in a dungeon resets that depth and deeper on
  *every* dungeon — shallower floors keep their state. The world seed
  persists; only a full `reset` reseeds.
- **Virtue & confer.** Deeds are tallied; report to Lord Raika at the castle
  (`confer`) for a capped virtue boost, once per sleep.

---

## Build on it: content without code

Almost everything about the world lives in `data/*.json`:

| Want to add… | Edit… |
|---|---|
| **A room / area** | `data/town_map.json` (hand-authored town rooms; dungeons generate) |
| **An NPC** | `data/npcs.json` — name, description, `traits`, `hints`, optional `shop` |
| **A monster** | `data/bestiary.json` + `data/encounter_tables.json` |
| **An item** | `data/items_ledger.json` + `data/shop_inventory.json` |
| **A magic item** | `data/magic_items.json` — name, kind, effect, charge band |
| **A quest** | `data/quests.json` — giver, objective, turn-in, reward |
| **A POI type** | `data/poi_types.json` — terrain weights, labels, search loot |
| **Flavor** | `discoveries.json`, `traps.json`, `obstacles.json`, `floor_themes.json`, `spells.json`, `narrative.json`, `virtue.json` |

Balance tweaks are JSON edits. The `state/` folder holds your save
(gitignored) — delete it for a clean slate.

## Image Generation (v0.5.0)

LuminariaSUD can generate AI-powered images for backgrounds, NPC portraits, monster portraits, and player characters using a local Stable Diffusion API (A1111-compatible).

### Setup

1. **Enable image generation** in `data/image_gen_config.json`:
   ```json
   {
     "enabled": true,
     "api_url": "http://xxx.xxx.xxx.xxx:7860",
     ...
   }
   ```
   Set `enabled` to `true` and update `api_url` to point to your A1111 WebUI instance (default port 7860).

2. **Configure the LLM for prompt generation** in `config.json`:
   The game uses your configured LLM to generate rich, detailed prompts from NPC data, monster names, and room descriptions. Make sure `api_url` and `model` are set correctly.

3. **Restart the API server** after making changes.

### Usage

In the web UI, click the image generation buttons:
- **Generate Background** — creates an atmospheric environment image for the current room
- **Generate NPC** — creates a portrait of an NPC in the current room (uses NPC description + traits from npcs.json)
- **Generate Monster** — creates a monster portrait (uses LLM's knowledge of common fantasy creatures)
- **Generate My Portrait** — creates a player character portrait (you provide the description)
- **Clear Background** — removes the current background image
- **Clear All Images** — wipes all cached images from the server

### How It Works

- **NPC portraits**: The game reads the NPC's `description` and `traits` from `data/npcs.json`, then uses the LLM to generate a detailed visual description optimized for image generation. Backrooms Providers and your own hirelings get portraits too — their rolled appearances feed the same pipeline.
- **Monster portraits**: The LLM generates a detailed description based on the monster name, leveraging its knowledge of common fantasy creatures.
- **Backgrounds**: The game sends the current room's name and description to the LLM, which generates an atmospheric environment description.
- **Caching**: Images are cached by prompt hash in `state/images/`. Use "Clear All Images" to force regeneration.

### Configuration Options

Edit `data/image_gen_config.json` to customize:
- `api_url`: Your A1111 WebUI endpoint
- `steps`, `cfg_scale`: Generation parameters
- `resolution`: Image dimensions for each type (background, npc, monster, player)
- `default_prompts`: Fallback prompts if LLM generation fails
- `negative_prompts`: What to exclude from generated images

---

## Architecture (go deeper)

```
engine.py     deterministic rules engine (stdlib only; reads data/, owns state/ saves)
luminaria.py  CLI game layer: Game.process_command(raw) + Game.snapshot()
io_layer.py   the seam: TerminalIO (classic REPL) or QueueIO (API-served)
ui.py         all output routes through ui.SINK — swap the sink, keep the game
api.py        FastAPI actor server: one Game, one worker thread, HTTP endpoints
tools.py      the bounded tool list the LLM is allowed to call
llm.py        OpenAI-compatible client
data/*.json   the entire world
```

- **`Game.process_command(raw)`** — drive the whole game one command at a
  time from *anything*: a REPL, an HTTP request, a test harness, a bot.
- **`Game.snapshot()`** — a JSON view of everything a UI needs: room (exits
  tagged, hotspots tagged), player stats, inventory, position, quest state,
  and pre-rendered HUD text. Any frontend can paint this.
- **`api.py` endpoints** — `GET /api/state`, `GET /api/events?cursor=N`,
  `POST /api/command` (409 if busy), `POST /api/answer` for blocking prompts,
  `POST /api/reset`. Multiplayer adds `/api/mode`, `/api/lockin`,
  `/api/chat`, `/api/transfer`, `/api/action`, `/api/roster`, and
  `/api/claim` / `/api/release`.

## License

**GNU General Public License v3.0** (GPL-3.0) — see [LICENSE](LICENSE).
Free to use, study, share, and adapt, on copyleft terms.
