# Luminaria — A Player's Orientation

*How to play, what you're doing here, and how the whole strange thing fits
together. The rules are never spoiled here — only explained. The world is
best discovered, but you shouldn't have to guess how to hold the map.*

---

## The Premise

You are the **Protector** — someone who came from *above*, from beyond the
sky the citizens of this city can't quite see. The artifact that held the
world's memory was shattered long ago, and when the rifts opened, its
fragments sank beneath every town and the underworld claimed them.

Your task is the one the citizens can only gesture at in fragments and
half-sentences: **descend, recover the Memory Stone fragments, and return
them to the High Priestess.** Do this town after town, dungeon after
dungeon. It is a long road — deliberately so. There is always another
entrance on the horizon, and the story does not intend to let you finish
before you've seen everything there is to see. (What waits at the very end
is a story for another day. Carry on.)

You will not be told this all at once. The people of Luminaria are a city
that forgets itself, and their hints arrive sideways, in conversation, if
you ask the right questions. This manual is here so you don't *have* to —
the goal is real, it is patient, and it is yours.

---

## The Shape of the World

Luminaria is built in three layers, stacked and connected:

```
        THE OVERWORLD  (the wide, open wilds)
   roads · terrain · points of interest · merchants · caves & ruins
        /            |             \
   [town]        [town]         [town]  ...
      |              |              |
   DUNGEON        DUNGEON        DUNGEON   (the quest dungeons; wild ones exist too)
```

- **Town** is your hub — shops, temples, tavern, eccentric citizens, and a
  dungeon entrance near the gate. You begin in the Temple of Radiance.
- **The Overworld** is the open country beyond the town gate: banded terrain
  (plains, hills, forest, marsh, mountain passes), a deterministic road
  network with signposts, and — scattered across it — **points of interest**.
- **Dungeon** is eight procedural levels of combat, traps, and treasure. The
  ones that matter to your quest lie **beneath each town** — but dungeons can
  also surface out in the wild (more on that below), so don't be surprised to
  find one off the beaten path.

But the three-layer stack is only the skeleton. The overworld is where the
*exploration* lives, and it is far more than "travel between towns."

### The Open World Is the Point

Step out of the gate (`out`) and the world opens in every direction. Out
there you'll find:

- **Roads** that connect towns, with signposts pointing to what lies ahead.
  Roads are safer than the wilds — but not safe.
- **Wild terrain** that changes how you travel and what hunts you. Marsh is
  slow, mountains are worse, and the open ground risks an ambush — especially
  if you camp without shelter.
- **Points of interest (POIs)** scattered across the land: ruins to search,
  sulfur springs, standing stones, shrines, abandoned wagons and houses,
  bioluminescent groves, and more. Some are quick stops; some hide interiors.
- **Interiors you can enter** — `enter` a **cave**, a procedural **town** with
  its own shopkeepers, an **abandoned mine** (three levels of mineral wealth),
  or even a full **dungeon** out in the wild. Yes, dungeons can appear away
  from town — treat those as the adventure they are. The fragments your quest
  demands, though, are guarded in the dungeons **beneath the towns**; the wild
  ones are for the brave and the well-equipped.
- **Traveling merchants** who pitch limited packs of goods on the wilds.

The overworld regenerates from a persistent world seed, so the same world
greets you every time you return — but it is *wide*, and there is a great
deal in it you have not seen. And more is coming. Wander.

---

## The Core Loop

The game breathes in a cycle:

> **Explore** the town and the wilds → **loot, fight, trade, and quest** →
> **grow stronger** (gear, spells, virtue, levels of courage) → **descend**
> into the dungeons → **recover fragments** → **return them to the
> High Priestess** → and then, the horizon opens again.

It is a marathon by design. Death is not a failure state — it is a setback.
You will be dragged back to the Temple of Radiance, and you will lose your
possessions — but you **keep your gold, your stats, and your progress**. The
fragment you were carrying returns to the dark where it belongs; there is
always another. The dungeon, and the road, will wait for you.

**A word on `reset`.** The world you explore is generated from a seed and
persists — the same roads, the same caves, the same towns greet you every
time you return, and *death does not change that*. But if you ever truly want
a **different world** — a fresh map, new towns, new points of interest — the
`reset` command will wipe your run and regenerate everything from a brand-new
seed. It is the one true "new game." Use it only if you mean it: it does not
just reshuffle the dungeon, it remakes the world.

---

## The Principles (How Luminaria Thinks)

A few ideas underlie everything, and knowing them will make the game make
sense:

**The engine is the referee; the LLM is the storyteller.** Roughly 95% of
this world is *deterministic* — the same seed produces the same world, and
the rules are resolved by code you could audit, mod, or argue with. A local
large language model provides the *voice*: it narrates your deeds, speaks
for the citizens, and resolves your improvised schemes. But it can only
*describe* and *call* the engine's existing rules — it cannot invent new
ones, bend the dice, or cheat you. When the prose and the rules seem to
disagree, trust the rules. (The prose is very good at lying to you with
confidence. That's its job.)

**You can click or you can speak.** Every action is available two ways:
click a button, or type the command. The game meets you wherever you are.

**Discovery is the reward.** This manual will not tell you what rooms hold,
which monsters lurk, or how to solve the puzzles. It teaches you *how to
think*, not *what to find*. The joy is in the not-knowing.

**Death is a setback, not an ending.** You will die — it is part of the
marathon, and the game expects it. What you lose is gear; what you keep is
everything that made you stronger. The world persists, the road waits, and
the next descent is already yours.

**Virtue is your compass.** Your deeds are tallied. Some earn virtue; some
cost it. The city is watching, even when it forgets.

---

## The Panels (Your Cockpit)

The web shell is arranged like a classic RPG interface. Here's what each
piece does:

- **Room** *(the big panel)* — where you are. Its description, the exits,
  the time-and-weather badge, and — most importantly — **clickable hotspots**.
  See below. (The weather is real: it rolls across the overworld, and it
  shows here.)
- **The header** — music button and volume (the game composes its own
  soundtrack in your browser — no files, no streaming), the Debug toggle,
  and the image-generation buttons.
- **Inventory** — what you carry, with **Use / Equip / Drop** buttons on each
  item. Capacity is limited by your Strength; containers and pouches help.
- **Character** — your HUD: health, fullness, insight, stats, armor class,
  gold, virtue, equipped gear, status effects, and your current quest.
- **Party** — your companions. In multiplayer, each satellite is a full
  player with their own pack. In singleplayer, this is where your
  **hirelings** live — the company you keep (see below).
- **The feed** *(the scrolling log)* — everything that happens, plus party
  chat. This is your story so far.
- **Actions** — the unified control surface. Every action available right
  now is a button here, grouped into clusters. **A button only lights when
  its action is actually available** — if it's dim, you can't do it yet.
- **Image Generation** — optional; generates portraits and scenery if your
  setup supports it. Ignore it if you like; it's garnish.

### The Actions Panel

- **Move** — a 3×3 compass (N/S/E/W/U/D). Exits are tinted by what they are:
  a door, a locked door, stairs, an obstacle. Below it, **Out / In / Enter /
  Leave** buttons appear when relevant — the way between town and overworld,
  or into and out of a cave, mine, or dungeon.
- **World** — Look, Wait, Sleep, Time.
- **Interact** — Search, Open, Bash, Disarm, and any obstacle-crossing moves
  (Jump, Cross, Improvise) when the room presents one.
- **Combat** — Attack (when something here wants fighting).
- **Magic** — Cast (mix reagents into a spell from what you carry).
- **Trade** — Browse, Buy, Sell (at a merchant).
- **Barracks** — Hire, Roster, Release (at a barracks, while the
  duty-sergeant is on duty).
- **Quest** — Report, Accept, Decline, Abandon, Decide — your current task
  lives here.

### Clicking the World

The Room panel's **hotspots** are clickable chips — the people, monsters,
containers, shrines, and corpses in the room:

- Click an **NPC's name** → you begin a **conversation** with them. This is
  how you talk, shop, accept quests, and pry loose hints. (In a room with
  several people, each has their own chip — click the one you mean.)
- Click a **monster** → you **attack** it.
- Click a **container / chest** → you **open** it.
- Click a **shrine** → you **pray**. Click a **corpse** → you **search** it.

Clicking is the friendly path; typing is the expressive one. Use both.

### Speaking the World

Below everything is a **command box**. Type anything — `look`, `talk`,
`north`, `equip torch`, `cast`, `improvise a rope bridge across the chasm` —
and press **Go** (or Enter). Press **↑** for your command history. The
parser is forgiving: case, plurals, and half a name are enough (`equip
torch` finds *Torches (6)*).

When the game needs an answer from you — a combat choice, a quest decision,
a spell target — a **prompt bar** appears above the command box. Answer
there.

And when you want to do something the game has no button or command for?
Type **`improvise`** (or `i`). Describe your scheme, pick the ability you
think fits, and let the engine judge it. It costs an insight charge, and it
is how you do the things no rulebook anticipated.

---

## Your Company (Hirelings)

You are not obliged to walk alone. Every road-connected town keeps a
**barracks** — look for the duty-sergeant (west of the Keep in Luminaria,
open through the day; the shutter is down after dark). There you can hire
a company of companions, up to **your Charisma bonus** in followers. Type
`roster` to see the trades and the going rates.

The seven trades, and what each does for you:

| Trade | Cost | What they do |
|---|---|---|
| **Torch-bearer** | 10 gp | Carries your light — equipping a torch or lantern costs you no hand slot |
| **Shield-bearer** | 20 gp | +1 armor class |
| **Soldier** | 20 gp | An extra attack every round of combat |
| **Thief** | 75 gp | Brings lockpicks, and a +2 bonus to your picking rolls |
| **Hauler** | 15 gp | +20 carry capacity — they haul the heavy finds |
| **Healer** | 30 gp | Brings medical herbs, and gathers more while you rest (once a day) |
| **Archer** | 60 gp | A free volley every round — with unlimited ammunition |

Two honest warnings about the company:

- **They cost coin, twice.** An upfront fee to hire, then a percentage cut
  skimmed from everything you find thereafter. A full company eats a real
  share of your earnings — hire for the work you need, not the size of the
  retinue.
- **They are mortal.** A struck blow can kill a hireling outright, and
  there is no revival. You will grow attached. That is the point.

You can `release` a hireling at the barracks if their services no longer
fit, and `post` one to wait at an inn while you travel (recall them when
you return). Your CHA is their leash: if your Charisma ever drops below
the size of your company, the excess will take their leave at the next
inn — with a farewell, and without your gold.

---

## A Few Honest Warnings

- **The overworld is dangerous.** Wild encounters, ambushes when you camp
  uncovered, and terrain that taxes your legs. Carry food, carry a bedroll,
  and respect the terrain.
- **Traps are real and `search` can fumble.** A failed search can set the
  trap off under your own fingers.
- **Shops close at night.** The inn, mercifully, does not.
- **The LLM will narrate with total confidence.** It is a storyteller, not an
  oracle. When in doubt, the engine's dice are the truth.
- **You will not be told the endgame.** That is intentional, and it is not
  an oversight. The journey is the content. Go slowly. There is no rush, and
  the city has forgotten worse than you.

---

## Your First Steps

*A gentle walk through the opening hour. Nothing here is a quest or a trap —
just the shape of the ground you'll stand on first. (And yes, the High
Priestess will talk. She has a lot to say, and most of it matters.)*

**1. Wake in the Temple of Radiance.**
You begin in the Temple, wearing a Cloth Robe and carrying 100 gold and very
else. The **High Priestess** is here — click her name (or type `talk`) and
*listen*. She is the closest thing the city has to a quest-giver and a
lore-keeper, and she will point you toward the Memory Stone, the dungeons,
and virtue if you ask. This is the single most important conversation of your
early game. Ask her about everything: the city, the dungeons, the stone,
virtue, magic. She'll tell you more than she means to.

**2. Meditate, if you like.**
The Temple is a shrine. `meditate` (or click the shrine hotspot) is how you
spend virtue for a permanent stat point — but virtue is earned, not given, so
don't expect much yet. It's here so you know the mechanic exists.

**3. Find your feet — and your gear.**
Step outside and walk. The town is small and walkable; the Main Square is the
crossroads. Two things to do before you go anywhere dangerous:
- **Arm yourself.** The **Iron Anvil Blacksmith** (northeast, near the Keep)
  sells weapons and armor. You start with no weapon — fix that. Gold is
  finite; spend it wisely.
- **Mind your pack.** Inventory space is *tight* — a handful of slots, grown
  only by Strength (and by backpacks, sacks, and pouches, which you'll buy or
  find). You cannot carry everything, so choose: a weapon, armor, some food,
  a few reagents. Dropping or selling is often the right call. A full pack
  that refuses your next find is a small, irritating kind of tragedy.
- **Learn to shop.** Click a merchant (or type `shop` / `talk` to them) to
  browse, `buy`, and `sell`. Your Charisma helps you sell. The **Market
  District** and **Hearth & Harvest** (provisions) are good first stops.
- **Consider help.** The **barracks** (west of the Keep) hires
  companions — a soldier or a hauler early is worth its coin. Type
  `roster` there to see the trades. (See *Your Company*, above.)

**4. Reach the gate — and step into the world.**
From the Main Square, head south to the **City Gates / Dungeon Entrance**,
then south again to **Lantern Close**. Here you'll find the way out: an
**Out** button (or type `out`) opens onto the **overworld** — the wide, open
wilds described above. This is the threshold. Everything beyond is yours to
explore. (Type `in` to come back.)

**5. Note the dungeon at the gate.**
The **City Gates / Dungeon Entrance** room has a **Down** exit — the mouth of
the **Infinite Dungeon**, the main dungeon beneath Luminaria. This is where
your first real descents happen. It is dangerous, it is rewarding, and it is
where you'll learn that death is a setback, not an ending. Go when you're
ready — armed, fed, and carrying a bedroll if you plan to stay down a while.

**6. Then — wander.**
With gear in hand and the gate behind you, the overworld is open. Follow the
roads, spot the signposts, peek into the caves and ruins and mines. Grow
stronger. And when you feel ready, descend — into the gate dungeon, or into
the wilds — and start chipping away at the Memory Stone.

Along the way, a citizen may offer you a **quest** — and it's entirely your
call whether to take it. Weigh it as risk and reward: finish it and you earn
**+5 Virtue**; abandon it and you lose **5 Virtue** (never below zero). You
can only carry **one quest at a time**, so choose the one you can actually
complete. Your current task — and its accept/decline/abandon buttons — lives
in the Quest cluster of the Actions panel (or the `quest` command).

*That's the whole opening. The rest is the game: explore, survive, descend,
and bring the fragments home. The city will forget a great deal. Try not to.*

---

*Now go. The lamp is dimming, the city keeps forgetting itself, and the
fragments are waiting in the dark beneath your feet. Bring them home.*
