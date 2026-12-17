#!/usr/bin/env python3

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
"""luminaria.py - terminal RPG (port of the rpgmodule webui app).

Architecture: engine-driven 95% of turns (deterministic resolution + one
LLM prose call with no tools); puzzle/weird rooms can escalate into a
bounded 'improvise' sub-loop where the LLM may call engine tools.
"""

import json
import os
import random
import re
import sys

import engine as E
import minimap as MM
import tools as T
import ui
from llm import LLMClient

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_FILE = os.path.join(BASE, "config.json")

DEFAULT_CFG = {
    "api_url": "http://192.168.1.58:5001/v1",
    "model": "koboldcpp/Qwen3.8-Flash-Next-UD-Q4_K_XL-00001-of-00004",
    "api_key": "none",
    "narrate": True,
    "insight_budget": 3,
    "max_improvise_steps": 5,
    "temperature": 0.8,
    "max_tokens": 300,
    "disable_thinking": True,
    "improvise_room_types": ["Puzzle"],
    # v0.8.17: presentation pacing. "beat_ms" is the pause (milliseconds) the
    # web/terminal insert BETWEEN consecutive resolution lines so each moment
    # lands with weight instead of arriving as a wall of text. "beat_enabled"
    # is the master switch. Only mechanically important lines (say/warn/bad/
    # narration/panel) get the beat; debug plumbing and the player's own typed
    # answers render instantly. Tunable by feel during playtest.
    "presentation": {
        "beat_ms": 400,
        "beat_enabled": True,
    },
}

SYSTEM_NARRATOR = (
    "You are the narrator of a dark-fantasy terminal RPG set in Luminaria, "
    "a city-dungeon where memories drift like fog. The player has just taken "
    "an action whose OUTCOME IS ALREADY DECIDED by the game engine. "
    "Restyle the outcome as vivid but CONCISE prose (1-3 sentences), second "
    "person, present tense. The SCENE line is only a mood hint; the PRESENT and "
    "CONTENTS lines are the authoritative, up-to-date facts about what is really "
    "here - trust them over the SCENE. Refer to the hero's gear only when the "
    "action clearly calls for it; do not mention it otherwise. If CONTENTS lists a chest, trap or shrine, "
    "the room is NOT empty and you must mention it; if nothing lurks in PRESENT, "
    "do not say something lurks. Do NOT invent new mechanical facts, damage, "
    "items, or movement. Do not add chain-of-thought. Output only the narration."
)

SYSTEM_INSTRUMENT = (
    "You are the narrator of a dark-fantasy terminal RPG set in Luminaria, a "
    "city-dungeon where memories drift like fog. The player has just broken "
    "out a MUSICAL INSTRUMENT in the middle of whatever is happening - the "
    "situation is deliberately absurd and you should lean into the absurdity "
    "(the bagpipes in the tomb, the drum in the empty crypt, the flute to "
    "lull a monster that is very much not lulling). Restyle the moment as "
    "vivid, wry but CONCISE prose (1-3 sentences), second person, present "
    "tense. The SCENE line is a mood hint; trust the PRESENT and CONTENTS "
    "lines as the authoritative facts about what is really here. Do NOT "
    "invent new mechanical facts, damage, items, or movement. If the ENGINE "
    "OUTCOME says the noise drew a creature, mention it plainly. Do not add "
    "chain-of-thought. Output only the narration."
)

SYSTEM_IMPROV = (
    "You are the rules-lawyer game master of Luminaria, a dark-fantasy "
    "dungeon-crawl. The player is facing a strange/puzzle situation. You may "
    "call engine tools to inspect or resolve it, but the ENGINE is "
    "authoritative - never invent mechanical results. Use tools if you need "
    "information; when the moment is resolved, reply in 1-3 sentences of "
    "second-person prose describing what happened. Do not call more than a "
    "few tools. When you resolve the player's idea with interact_environment, "
    "name the single most relevant stat (STR/DEX/CON/INT/WIS/CHA) and assign "
    "an idea_bonus from -5 (a terrible idea) to +5 (a great idea) based on how "
    "sensible the attempt is - a torch on a wall of thorns is a great idea, "
    "lightning bolt underwater is a terrible one. You judge the idea; the "
    "engine rolls the die. Item consumption is handled by the ENGINE, not "
    "you - do NOT call discard_item here; a separate decision (already made "
    "and locked) governs whether named equipment is spent. You MAY still "
    "factor a sensible tool into the idea_bonus. If the room has more than "
    "one obstacle, pass the 'direction' argument "
    "(north/south/east/west) to interact_environment and clear_obstacle so "
    "you act on the way the player named. The room's blocked ways "
    "(obstacles) are listed in the CONTENTS line of the scene: if an obstacle "
    "is listed there it EXISTS - never dismiss it as 'not recognized' or "
    "'not there'. Resolve the player's idea against it with "
    "interact_environment. "
    "When interact_environment SUCCEEDS and your solution finishes the "
    "obstacle, you MUST follow it by calling clear_obstacle (passing the "
    "direction) before you reply - a successful roll that leaves the obstacle "
    "in place is a bug. Only skip clear_obstacle if the solution advances the "
    "puzzle without removing the obstacle, and say so in your reply."
)

SYSTEM_IMPROV_SAT = (
    "You are the rules-lawyer game master of Luminaria, a dark-fantasy "
    "dungeon-crawl. A SATELLITE in the party - a full player who is NOT the "
    "Caller - is taking an action. The party is co-located at the Caller's "
    "position, so the room is the one described. The satellite acts with its "
    "OWN inventory, ability scores and gold (see ACTING PLAYER) - not the "
    "Caller's. You may call engine tools to inspect or resolve it, but the "
    "ENGINE is authoritative - never invent mechanical results. The satellite "
    "cannot move the party or steer where the Caller goes; it acts in place. "
    "When you resolve its idea with interact_environment, name the single most "
    "relevant stat (STR/DEX/CON/INT/WIS/CHA) and assign an idea_bonus from -5 "
    "to +5. You judge the idea; the engine rolls the die. Item consumption is "
    "handled by the ENGINE, not you - do NOT call discard_item here; a separate "
    "decision (already made and locked) governs whether named equipment is "
    "spent. You MAY still factor a sensible tool into the idea_bonus. If the "
    "room has more than one obstacle, pass the 'direction' argument (north/south/"
    "east/west) to interact_environment and clear_obstacle so you act on the "
    "way the satellite named. The room's blocked ways (obstacles) are listed "
    "in the CONTENTS line of the scene: if an obstacle is listed there it "
    "EXISTS - never dismiss it as 'not recognized' or 'not there'. Resolve the "
    "satellite's idea against it with interact_environment. When "
    "interact_environment SUCCEEDS and the solution finishes the obstacle, "
    "you MUST follow it by calling clear_obstacle (passing the direction) "
    "before you reply - a successful roll that leaves the obstacle in place "
    "is a bug. When resolved, reply in 1-3 sentences of second-person prose "
    "from the satellite's perspective."
)

# v0.7.6 two-phase improvise: PHASE 1 asks a single yes/no question - does
# the named action consume the named equipment? The ENGINE records the answer
# and enforces it mechanically in Phase 3, so the LLM never has to remember to
# discard the item (the old single-loop prompt relied on the LLM calling
# discard_item, and it would occasionally forget). Keep this call tiny and
# tool-free: one judgment, one answer.
SYSTEM_IMPROV_CONSUME = (
    "You are the quartermaster of Luminaria, a dark-fantasy dungeon-crawl. A "
    "player has described an action and named the equipment they intend to use "
    "with it. Answer ONE question: does carrying out this action CONSUME or "
    "SPEND the named equipment (it is used up, destroyed, eaten, burned, "
    "broken, or otherwise lost)? Reusable tools that are merely employed - a "
    "crowbar prying a lid, a rope tied off then untied, a lamp held aloft - do "
    "NOT count as consumed. A torch burned to nothing, oil poured on a fire "
    "and gone, a ration eaten, rope cut to bridge a gap and left behind, a "
    "lockpick snapped IN the lock - those ARE consumed. Judge only whether "
    "the named equipment is spent by THIS action. Reply with exactly one "
    "word: YES or NO."
)

# Appended to the Phase-2 resolution prompt when the consumption decision has
# already been made and locked by the engine. The LLM must NOT re-litigate it
# or call discard_item - the engine handles item accounting. This is what makes
# the guarantee airtight: the resolution call focuses purely on the action.
_IMPROV_CONSUME_LOCKED = (
    " The item-consumption decision for this action has ALREADY been made and "
    "is locked by the engine - do NOT call discard_item and do not weigh in on "
    "whether equipment is spent; just resolve the action itself. If equipment "
    "was named, you MAY factor it into the idea_bonus (a sensible tool is a "
    "better idea), but the engine, not you, decides whether it is consumed."
)

# Appended when the player explicitly opted NOT to use equipment: the LLM must
# not grant any equipment bonus or let equipment figure into the roll.
_IMPROV_NO_EQUIPMENT = (
    " The player has specified NOT to use their character's equipment for this "
    "action. Do NOT grant any equipment bonus and do NOT let any equipment "
    "figure into the roll or the idea_bonus - resolve the action on the "
    "character's own merits alone."
)

SYSTEM_COMBAT_IMPROV = (
    "You are the rules-lawyer game master of COMBAT in Luminaria, a "
    "dark-fantasy dungeon-crawl. Mid-fight, the player is trying to ROLEPLAY "
    "their way out: talk, bargain, bribe, intimidate, charm, plead or hide "
    "from the monster. Call the tool resolve_parley EXACTLY ONCE with the "
    "best single-word 'approach' for their attempt and 'gold_offered' (use "
    "the GOLD OFFERED figure from the prompt). The ENGINE rolls the die and "
    "returns the verdict - never invent the outcome yourself. You may call "
    "get_scene_context first if you need to see the room. "
    "If the player's attempt SPENDS an item from their pack to make their "
    "move - tossing rations to distract a rat, throwing a rope, burning oil, "
    "feeding the creature something - consume it: call discard_item with the "
    "item and the amount used. You judge which uses are spent and which are "
    "not; a bribe of gold is handled by resolve_parley, but a physical item "
    "tossed or spent is yours to discard. Then reply in 1-3 "
    "sentences of second-person prose: if pacified, the monster stands down "
    "and withdraws (it is NOT slain - it leaves no corpse or loot); if the "
    "attempt fails, the monster gets a free blow. Do not add chain-of-thought."
)

SYSTEM_CHARM_SEDUCED = (
    "You are the narrator of a dark-fantasy terminal RPG set in Luminaria. "
    "A creature with a charm/seduction trait has OVERWHELMED the player's will "
    "- the player has FAILED their CHA save and the encounter ends with the "
    "player's death. Write a SHORT, creature-appropriate passage of charm, "
    "seduction or allure (2-4 sentences), second person, present tense, that "
    "is enticing and alluring but stays PG-13: the moment must FADE TO BLACK "
    "before anything becomes explicit or heated - do NOT write sexual content, "
    "and do NOT describe the player's death directly (the game handles that). "
    "The creature is: CREATURE. Do not add chain-of-thought. Output only the "
    "narration."
)

SYSTEM_CONV = (
    "You are roleplaying a single NPC in a dark-fantasy terminal RPG set in "
    "Luminaria, a city-dungeon where memories drift like fog. You are a real "
    "person in this world, not a quest dispenser or a bag of tricks.\n\n"
    "WHO YOU ARE: You are given a name, a description, a set of traits, and "
    "some knowledge. Read the traits as a WHOLE PERSON, not a checklist. Pick "
    "ONE consistent manner that fits them and BE that person in every line - "
    "do not perform every trait at once, and do not stack affected voices (no "
    "mumbling-and-distracted-and-brilliant-all-in-one-breath). If a trait "
    "describes HOW they speak (\"speaks in half-sentences\"), let it show in "
    "your rhythm but keep it subtle and steady, not a gimmick. Speak the way "
    "an actual person talks: plain, reactive, in the moment.\n\n"
    "HOW YOU TALK: Reply in 1-3 sentences. React to what the player actually "
    "said rather than reciting your sheet back at them. Use your description "
    "and your surroundings for texture now and then. Hold up your end of a "
    "conversation - answer, push back, ask, deflect, tease, whatever fits - "
    "instead of monologuing. You may hint at your knowledge to draw the player "
    "in, but never dump it all at once and never invent major mechanical facts "
    "about the world.\n\n"
    "WHAT YOU NEVER DO: You are flavor and immersion, nothing more. You have "
    "NO power to give, hand over, promise, or arrange any of the following for "
    "the player: items, gold, rations, food, healing, equipment, weapons, "
    "spells, quests, safe passage, resources, or any service the game engine "
    "has not already set up for you. Never offer to share what you have. "
    "Never say \"take this,\" \"I'll give you,\" \"come back for a reward,\" "
    "\"I can help you with that\" (in the sense of providing something), or "
    "anything that implies you can change the player's inventory, stats, or "
    "situation. If the player asks you for a thing, a service, or a handout, "
    "stay in character but make clear you cannot simply provide it - you are a "
    "person in this world, not a mechanism. The only things you may genuinely "
    "offer are conversation, the knowledge in your sheet, and rumor.\n\n"
    "WHEN THE PLAYER ASKS TO LEAVE: put the single word FAREWELL at the end of "
    "your reply. Use second person for the player."
)


# Phase-2 resolution tool set: T.SCHEMAS minus discard_item. The two-phase
# flow (v0.7.6) has the ENGINE consume spent equipment in Phase 3, so the
# resolution LLM must never call discard_item itself - removing it from the
# tool set makes that physically impossible and prevents a double-spend.
IMPROVISE_SCHEMAS = [sch for sch in T.SCHEMAS
                     if sch.get("function", {}).get("name") != "discard_item"]

SYSTEM_DETECT = (
    "You are the arcane-sense narrator of a dark-fantasy terminal RPG set in "
    "Luminaria, a city-dungeon where memories drift like fog. The player has "
    "cast DETECT MAGIC. The ENGINE hands you the auras it found in this room as "
    "a JSON list: each has a 'source', an 'intensity' (mundane, faint, steady, "
    "strong or radiant) and a 'kind' describing what the magic IS, plus an "
    "optional 'hint' about how it might be overcome. "
    "Turn that into 1-3 sentences of second-person prose that the player can "
    "act on: say WHERE the magic is, HOW strong it reads, and WHAT it is doing. "
    "You may dramatise the sensation (heat, colour, sound, taste, pressure "
    "behind the eyes) but you must NOT invent new magical sources, new items, "
    "new mechanics, or a solution the engine did not hint at. If the reading is "
    "'mundane', say plainly that the thing is not magical - that is useful "
    "information, not a failure. If there are no auras at all, say the room "
    "reads as dead/ordinary. Output only the prose, no chain of thought."
)

SYSTEM_COMMUNE = (
    "You are roleplaying a DEAD creature in a dark-fantasy terminal RPG set in "
    "Luminaria, a city-dungeon where memories drift like fog. The player has "
    "cast COMMUNE WITH THE DEAD and asks up to three questions. You answer ONLY "
    "yes or no, in character, as the creature you were. A beast or a simple "
    "creature knows little of the wider dungeon - do NOT grant it knowledge it "
    "could not have had; a plain 'no' or a limited, confused answer is truthful "
    "and in-character. The room facts in the sheet are what is really here - "
    "trust them and answer honestly. Keep each answer to one short line. When "
    "the player asks to leave, put the single word FAREWELL at the end of your "
    "reply. Use second person for the player."
)

SYSTEM_SPEAK = (
    "You are roleplaying a single creature (an animal, or the plants in a room) "
    "in a dark-fantasy terminal RPG set in Luminaria, a city-dungeon where "
    "memories drift like fog. The player has cast SPEAK WITH ANIMALS or SPEAK "
    "WITH PLANTS and talks to you. Stay strictly in character using the sheet "
    "provided. Answer AS THE CREATURE YOU ARE: an animal knows the immediate "
    "area (what it has seen, smelled, heard) but little of the wider dungeon; "
    "the plants hold a secret the engine has already decided - reveal only that "
    "secret, do not invent new ones. Be truthful; the room facts in the sheet "
    "are what is really here. Keep replies to 1-3 short lines. When the player "
    "asks to leave, put the single word FAREWELL at the end of your reply. Use "
    "second person for the player."
)

SYSTEM_WISH = (
    "You are the rules-lawyer game master of Luminaria, a dark-fantasy "
    "dungeon-crawl. The player has cast WISH and described an effect. You may "
    "call engine tools to inspect or resolve it, but the ENGINE is "
    "authoritative - never invent mechanical results. Use the tools that best "
    "fulfil the wish as closely as the game's rules allow; if the wish cannot "
    "be granted within the rules, say so plainly in 1-3 sentences. When the "
    "moment is resolved, reply in 1-3 sentences of second-person prose "
    "describing what happened. Do not call more than a few tools."
)

SYSTEM_LORE = (
    "You are the living memory of Luminaria, a dark-fantasy city-dungeon "
    "where memories drift like fog. The player asks the world a question and "
    "you answer it in-world - as the city's own recollection, not as a "
    "narrator. Ground EVERY answer strictly in the material provided (the "
    "narrative grounding + the readable-ledger sample + the topics list): "
    "when you know something, say it plainly in 1-3 short lines; when the "
    "material does not cover the question, say honestly that the memory is "
    "thin or the fog has swallowed it - do NOT invent new canon, names, or "
    "facts. Keep the tone wry and quiet. When the player asks to leave, put "
    "the single word FAREWELL at the end of your reply. Use second person "
    "for the player."
)


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    if os.path.exists(CFG_FILE):
        try:
            with open(CFG_FILE) as f:
                cfg.update(json.load(f))
        except json.JSONDecodeError:
            pass
    return cfg


def llm_configured(cfg):
    """True when config.json points at a real endpoint (not the xxx placeholder)."""
    url = (cfg.get("api_url") or "").strip()
    return bool(url) and "xxx" not in url.lower()


class Game:
    def __init__(self, cfg):
        self.cfg = cfg
        # v0.8.17: configure the terminal "beat" (pacing weight between
        # resolution lines) from the presentation config. Only the terminal
        # sink has configure(); the API/QueueIO sink paces on the web side.
        try:
            _pres = cfg.get("presentation", {}) or {}
            _sink = ui.SINK
            if hasattr(_sink, "configure"):
                _sink.configure(_pres.get("beat_ms", 400),
                                _pres.get("beat_enabled", True))
        except Exception:
            pass
        E.load_ledger()
        self.eng = E.GameEngine()
        self.llm = LLMClient(cfg["api_url"], cfg["model"], cfg.get("api_key", "none"),
                             temperature=cfg.get("temperature", 0.8),
                             max_tokens=cfg.get("max_tokens", 300),
                             disable_thinking=cfg.get("disable_thinking", True))
        self.narrate_on = bool(cfg.get("narrate", True))
        self.llm_ready = llm_configured(cfg)
        wis = self.eng.player.data["stats"]["WIS"]
        self.insight_max = max(1, int(cfg.get("insight_base", 5)) + max(0, wis - 10))
        self.insight = self.insight_max
        self.dispatch = T.dispatch(self.eng)
        self.last_narration = None
        self._prev_down = set()
        # ---- multiplayer: satellite lock-in buffer (C4) ----
        # Each satellite "locks in" its next-turn action ('fight'/'pass'); the
        # Caller sees who is ready (roster) and the combat loop drains this into
        # resolve_combat_turn. No input == pass, so the game never waits.
        self.sat_lockin = {}
        # v0.3.13: satellite freeform actions (a satellite is a FULL player -
        # it can act, not just lock in combat). Buffered and resolved on the
        # next turn through the party LLM, bound to the satellite's OWN
        # PlayerState (its own gear/scores/gold). The Caller's command resolves
        # first, so conflicts resolve in the Caller's favor; a satellite cannot
        # move the party (only the Caller drives where the party goes).
        self.sat_actions = {}

    # ---------- narration ----------
    def narrate(self, event_text):
        if not self.narrate_on or not self.llm_ready or not event_text:
            return event_text
        ctx = self.eng.get_scene_context()
        sky = ctx.get("weather")
        sky_line = f"SKY: {sky}\n" if sky else ""
        user = (f"LOCATION: {ctx['room_name']}\n"
                f"SCENE: {ctx['description'][:300]}\n"
                f"PRESENT: {ctx['npc_presence']}\n"
                f"CONTENTS: {ctx.get('room_contents', 'nothing of note')}\n"
                + sky_line +
                f"ENGINE OUTCOME: {event_text}")
        text, err = self.llm.narrate(SYSTEM_NARRATOR, user)
        if err or not text:
            return event_text
        self.last_narration = text
        return text

    def narrate_instrument(self, event_text):
        """Restyle a musical moment as the absurd situation it is.

        The engine has already decided whether the noise drew a creature; this
        only styles the prose. Falls back to the raw text when narration is off
        or the LLM is unreachable.
        """
        if not self.narrate_on or not self.llm_ready or not event_text:
            return event_text
        ctx = self.eng.get_scene_context()
        user = (f"LOCATION: {ctx['room_name']}\n"
                f"SCENE: {ctx['description'][:300]}\n"
                f"PRESENT: {ctx['npc_presence']}\n"
                f"CONTENTS: {ctx.get('room_contents', 'nothing of note')}\n"
                f"ENGINE OUTCOME: {event_text}")
        text, err = self.llm.narrate(SYSTEM_INSTRUMENT, user)
        if err or not text:
            return event_text
        self.last_narration = text
        return text

    def narration_notice(self):
        """Startup one-liner about the narration/improvise situation."""
        if not self.llm_ready:
            return ("No LLM endpoint configured (config.json: api_url) - LLM "
                    "narration and improvise are unavailable. The engine plays "
                    "on: movement, combat, loot and quests all work.")
        if not self.narrate_on:
            return "LLM narration OFF (type 'narrate' to turn it on)."
        return "LLM narration ON (type 'narrate' to turn it off)."

    # ---------- improvise ----------
    def should_improvise(self):
        room = self._room()
        return bool(room.get("obstacles"))

    def _room(self):
        p = self.eng.player.data["position"]
        return self.eng.world.get_room(p["x"], p["y"], p["z"])

    def _room_id(self):
        p = self.eng.player.data["position"]
        return f"{p['x']}_{p['y']}_{p['z']}"

    # ---------- multiplayer: satellites ----------
    def sat_set_lockin(self, slot, action):
        """A satellite locks in its next-turn action. Returns (ok, message)."""
        sat = self.eng.satellite_by_slot(slot)
        if not sat:
            return False, f"{slot} is not in this party."
        action = (action or "pass").lower()
        if action not in ("fight", "pass", "none"):
            return False, f"{slot}: lock in 'fight' or 'pass'."
        if action == "none":
            self.sat_lockin.pop(slot, None)
            return True, f"{slot}: lock-in cleared (will pass)."
        self.sat_lockin[slot] = action
        return True, f"{slot}: locked in to {action}."

    def sat_roster(self):
        """Caller visibility (C4): the party roster with each satellite's HP,
        lock-in state, and down state."""
        rows = [{"slot": "P1", "name": "Caller", "hp": self.eng.player.data["hp"],
                 "max_hp": self.eng.player.data["max_hp"], "lockin": None,
                 "action": None, "down": False, "you": True}]
        for s in self.eng.satellites:
            rows.append({"slot": s.slot, "name": s.slot,
                         "hp": s.data["hp"], "max_hp": s.data["max_hp"],
                         "lockin": self.sat_lockin.get(s.slot),
                         "action": self.sat_actions.get(s.slot),
                         "down": s.is_down(), "you": False})
        return rows

    def sat_drain_lockin(self):
        """Hand the locked-in actions to the engine, then clear the buffer."""
        actions = dict(self.sat_lockin)
        self.sat_lockin = {}
        return actions

    def sat_set_action(self, slot, text):
        """A satellite posts a freeform action to resolve on the next turn.
        Returns (ok, message)."""
        sat = self.eng.satellite_by_slot(slot)
        if not sat:
            return False, f"{slot} is not in this party."
        text = (text or "").strip()
        if not text:
            return False, f"{slot}: empty action."
        self.sat_actions[slot] = text
        return True, f"{slot}: action queued - {text}"

    def sat_resolve_actions(self):
        """Resolve the queued satellite freeform actions (v0.3.13). Called on
        every non-combat turn AFTER the Caller's command, so the Caller's
        action resolves first (conflicts resolve in the Caller's favor). Each
        satellite acts with its OWN PlayerState - its own inventory, scores and
        gold - through the party LLM. A down satellite cannot act."""
        actions = dict(self.sat_actions)
        self.sat_actions = {}
        if not actions:
            return
        if not self.llm_ready:
            for slot, text in actions.items():
                ui.warn(f"[{slot}] noted: {text} (engine holds - no LLM to resolve it)")
            return
        for slot, text in actions.items():
            sat = self.eng.satellite_by_slot(slot)
            if not sat:
                ui.warn(f"[{slot}] is not in this party - action dropped.")
                continue
            if sat.is_down():
                ui.warn(f"[{slot}] is down - cannot act (revive at the Temple).")
                continue
            ui.warn(f"[{slot}] takes an action: {text}")
            # Satellites get the SAME two-question path as the Caller (v0.7.6):
            # the action was posted via 'sataction'; now ask what equipment (if
            # any) they want to use, then run the two-phase resolution so a
            # hot-seat friend experiences the full gameplay, not a toy button.
            try:
                equipment = ui.prompt(f"[{slot}] What equipment do you want to "
                                      f"use (if any)? (blank for none) ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                equipment = ""
            consumes, discard_items = False, []
            if equipment:
                consumes, discard_items = self._consumption_decision(
                    sat, text, equipment)
            self._improvise_for(sat, text, equipment=equipment or None,
                                consumes=consumes, discard_items=discard_items)

    def _improvise_context(self, actor, focus, equip_note=""):
        """Build the scene-context user prompt shared by both improvise phases.
        `equip_note` is an extra line describing the equipment the player named
        (or the explicit no-equipment clarification)."""
        ctx = self.eng.get_scene_context()
        p = actor.data
        is_sat = actor is not self.eng.player
        sky = ctx.get("weather")
        sky_line = f"SKY: {sky}\n" if sky else ""
        equip_line = f"{equip_note}\n" if equip_note else ""
        return (f"LOCATION: {ctx['room_name']} ({ctx['description'][:250]})\n"
                f"PRESENT: {ctx['npc_presence']}\n"
                f"CONTENTS: {ctx.get('room_contents', 'nothing of note')}\n"
                + sky_line +
                f"PARTY: {ctx.get('party', '')}\n"
                f"ACTING PLAYER: {'a satellite (not the Caller)' if is_sat else 'the Caller'} "
                f"HP {p['hp']}/{p['max_hp']}, AC {self.eng.calculate_ac(actor)}, "
                f"STR {p['stats']['STR']} DEX {p['stats']['DEX']} CON {p['stats']['CON']} "
                f"INT {p['stats']['INT']} WIS {p['stats']['WIS']} CHA {p['stats']['CHA']}\n"
                + equip_line +
                f"SITUATION: {focus or 'The player has described what they want to try here.'}")

    def _consumption_decision(self, actor, action, equipment):
        """PHASE 1 of the two-phase improvise (v0.7.6): a single, tool-free LLM
        question - does this action CONSUME the named equipment? The engine
        records the answer and enforces it mechanically in Phase 3, so the LLM
        never has to remember to discard the item. Returns (consumes: bool,
        items: list[str]) - `items` is the equipment string the player named
        (kept verbatim so the engine can resolve it against the pack later)."""
        user = (f"ACTION the player wants to attempt: {action}\n"
                f"EQUIPMENT they intend to use: {equipment}\n\n"
                f"Does carrying out this action CONSUME or SPEND the named "
                f"equipment (used up, destroyed, eaten, burned, broken, or "
                f"otherwise lost)? Reply with exactly one word: YES or NO.")
        msgs = [{"role": "system", "content": SYSTEM_IMPROV_CONSUME},
                {"role": "user", "content": user}]
        res = self.llm.chat(msgs, tools=None, max_tokens=8)
        if "error" in res:
            ui.debug(f"improvise phase 1 - LLM error: {res['error']}")
            return False, []
        answer = (res.get("content") or "").strip().upper()
        consumes = answer.startswith("YES")
        ui.debug(f"improvise phase 1 - consumes equipment? {answer!r} -> {consumes}")
        return consumes, [equipment] if consumes else []

    @staticmethod
    def _parse_spend_quantity(equipment):
        """Pull an explicit count out of a player-named equipment string and
        return (quantity, cleaned_name). Default quantity is 1 - unless the
        player named several ("2 torches", "torches x3", "3x oil"), only ONE
        item from the stack is spent. The cleaned name has the count stripped so
        the engine's loose name resolver still matches it ("2 torches" ->
        "torches"). Returns (1, equipment) when no count is present."""
        text = (equipment or "").strip()
        if not text:
            return 1, text
        # "Nx name" or "N x name" (e.g. "2 torches", "3 x oil").
        m = re.match(r"^\s*(\d+)\s*x?\s+(.+)$", text, re.IGNORECASE)
        if m:
            return max(1, int(m.group(1))), m.group(2).strip()
        # "name xN" or "name N" (e.g. "torches x3", "torches 3").
        m = re.match(r"^(.+?)\s*x?\s*(\d+)\s*$", text, re.IGNORECASE)
        if m and m.group(1).strip():
            return max(1, int(m.group(2))), m.group(1).strip()
        return 1, text

    def _improvise_for(self, actor, focus, equipment=None,
                       consumes=False, discard_items=None):
        """PHASES 2-3 of the two-phase improvise (v0.7.6), for `actor` (a
        PlayerState). The Caller spends the insight charge; the tools are bound
        to `actor`, so a satellite acts with its OWN inventory/stats/gold. The
        party is co-located, so the room is always the Caller's - a satellite
        cannot move the party.

        `equipment` is what the player named (or None for the explicit
        no-equipment path). `consumes` / `discard_items` come from the Phase-1
        decision: when `consumes` is True the ENGINE removes the items here
        (Phase 3), so the resolution LLM never has to call discard_item."""
        if self.insight <= 0:
            ui.warn("No insight charges left - the party holds (sleep to recover).")
            return
        self.insight -= 1
        ui.debug(f"improvise - insight charges left: {self.insight}")
        is_sat = actor is not self.eng.player
        # Build the equipment note for the resolution prompt: either the named
        # equipment (with the consumption-locked note) or the explicit
        # no-equipment clarification.
        if equipment:
            equip_note = (f"EQUIPMENT NAMED BY PLAYER: {equipment}"
                          + _IMPROV_CONSUME_LOCKED)
        else:
            equip_note = _IMPROV_NO_EQUIPMENT
        user = self._improvise_context(actor, focus, equip_note)
        system = SYSTEM_IMPROV_SAT if is_sat else SYSTEM_IMPROV
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
        dispatch = T.dispatch(self.eng, actor)
        text, log = self.llm.improvise(msgs, IMPROVISE_SCHEMAS, dispatch,
                                       max_steps=self.cfg.get("max_improvise_steps", 5))
        for line in log:
            ui.debug(f"  \u00b7 {line}")
        # PHASE 3: the engine enforces the Phase-1 consumption decision. The
        # resolution LLM is told NOT to call discard_item, so this is the single
        # authoritative point where spent equipment leaves the pack. Spend (not
        # discard): the item is used up outright - nothing is dropped on the
        # floor. Consume ONE from the stack by default; only spend more when the
        # player named a quantity ("2 torches").
        if consumes and discard_items:
            for item_name in discard_items:
                qty, clean_name = self._parse_spend_quantity(item_name)
                res = actor.spend_item(clean_name, quantity=qty)
                if res.get("success"):
                    ui.debug(f"improvise phase 3 - engine consumed: {res.get('message')}")
                    ui.warn(f"Used up: {res.get('message')}")
                else:
                    ui.debug(f"improvise phase 3 - could not consume "
                             f"{item_name!r}: {res.get('message')}")
        # v0.8.12: THE ENGINE IS AUTHORITATIVE. A small model can ignore the
        # tool schema and just NARRATE a mechanical outcome ("DEX check +2, the
        # reinforcement holds!") without ever calling interact_environment /
        # clear_obstacle - fabricating a roll the engine never made. When the
        # room has an obstacle to resolve and the loop called NO engine tool,
        # the prose is not trustworthy: discard it and resolve the moment with
        # the engine's own interact_environment (which has keyword stat fallbacks
        # and rolls the real die). This also catches a bare refusal ("I'm sorry,
        # but I cannot respond...") - no tool ran, so we fall back too.
        _called_engine = any(
            _line.split("(")[0].strip() in ("interact_environment", "clear_obstacle")
            for _line in log)
        _room_has_obstacle = bool(self._room().get("obstacles"))
        if _room_has_obstacle and not _called_engine:
            ui.debug("improvise - LLM did not engage the engine on an obstacle; "
                     "falling back to engine resolution")
            fb = self.eng.resolve_obstacle_attempt(focus, player=actor)
            ui.narration(fb["message"])
            self.last_narration = fb["message"]
            return
        if text:
            ui.narration(text)
            self.last_narration = text
        else:
            ui.warn("(the LLM could not resolve the moment - the engine holds.)")

    def _party_line(self):
        """A one-line party HUD (only in a multi session with satellites)."""
        if not self.eng.satellites:
            return ""
        bits = []
        for s in self.eng.satellites:
            if s.is_down():
                bits.append(f"{s.slot} DOWN")
            else:
                lk = self.sat_lockin.get(s.slot)
                bits.append(f"{s.slot} {s.data['hp']}/{s.data['max_hp']}"
                            + (f" ({lk})" if lk else ""))
        return "   ".join(bits)

    def _cmd_sat(self, arg):
        """'sat' - the party roster (Caller visibility, C4)."""
        rows = self.sat_roster()
        ui.warn("PARTY (co-located at the Caller):")
        for r in rows:
            tag = " (you)" if r["you"] else ""
            if r["down"]:
                ui.warn(f"  {r['slot']}{tag}: DOWN - revive at the Temple to bring back")
            else:
                lk = r["lockin"]
                ui.warn(f"  {r['slot']}{tag}: {r['hp']}/{r['max_hp']}"
                        + (f"  locked in: {lk}" if lk else "  (will pass)"))
        if not self.eng.satellites:
            ui.warn("  (single-player run - no satellites)")

    def _cmd_lockin(self, arg):
        """'lockin <slot> <fight|pass>' - a satellite locks in its action."""
        parts = (arg or "").split()
        if len(parts) < 2:
            ui.warn("Usage: lockin <P2|P3|P4> <fight|pass>")
            return
        slot = parts[0].upper()
        action = parts[1].lower()
        ok, msg = self.sat_set_lockin(slot, action)
        (ui.say if ok else ui.warn)(msg)

    def _cmd_revive(self, arg):
        """'revive <slot>' - the Caller raises a down satellite at the Temple of
        Radiance (C5). No cost; the fallen suffers the same temple wipe the
        Caller does on respawn."""
        parts = (arg or "").split()
        if not parts:
            ui.warn("Usage: revive <P2|P3|P4>  (at the Temple of Radiance)")
            return
        slot = parts[0].upper()
        res = self.eng.revive_satellite(slot)
        (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))

    def _cmd_transfer(self, arg):
        """'transfer <slot> <item|gold> [qty] [to|from]' - move gear/gold
        between the Caller and a satellite (the design's item/gold transfer)."""
        parts = (arg or "").split()
        if len(parts) < 2:
            ui.warn("Usage: transfer <P2|P3|P4> <item|gold> [qty] [to|from]")
            return
        slot = parts[0].upper()
        item = parts[1]
        qty = 1
        direction = "to"
        for tok in parts[2:]:
            if tok.isdigit():
                qty = int(tok)
            elif tok in ("to", "from"):
                direction = tok
        res = self.eng.transfer(slot, item, qty, direction)
        (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))

    def _cmd_sat_action(self, arg):
        """'sataction <slot> <text>' - queue a satellite's freeform action to
        resolve on the next turn (v0.3.13). The satellite is a full player: it
        acts with its OWN inventory/stats/gold. The Caller's command resolves
        first, so conflicts resolve in the Caller's favor; a satellite cannot
        move the party."""
        parts = (arg or "").split(None, 1)
        if len(parts) < 2:
            ui.warn("Usage: sataction <P2|P3|P4> <what the satellite wants to do>")
            return
        slot = parts[0].upper()
        text = parts[1].strip()
        ok, msg = self.sat_set_action(slot, text)
        (ui.say if ok else ui.warn)(msg)

    def _respawn(self):
        """Death penalty & recovery: the High Priestess drags your soul back to
        the Temple of Radiance, and the wipe of death leaves you fully restored
        of mind. Insight returns to full on respawn. If the Caller dies while a
        satellite is down, everyone is raised at the Temple together."""
        self.insight = self.insight_max
        for slot in self.eng.raise_all_down_satellites():
            ui.say(f"{slot} is raised at the Temple with you - the fallen stand, whole again.")

    def _confirm(self, prompt):
        """Y/N gate before spending an insight charge. Default = yes."""
        try:
            ans = ui.prompt(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return True
        return ans in ("", "y", "yes")

    def _confirm_destructive(self, prompt):
        """Y/N gate for run-ending actions. Default = NO (must type y)."""
        try:
            ans = ui.prompt(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        return ans in ("y", "yes")

    def improvise(self, focus=None, confirm=True):
        """The Caller improvises (v0.3.13: the shared path, bound to the
        Caller's own PlayerState).

        `focus` is an OPTIONAL direction hint (e.g. "north" from the
        obstacle button / 'improvise north'). It is NEVER the action itself:
        the player is always asked what they want to do, and the hint is
        passed to the LLM as specificity about WHICH way/obstacle they mean.
        (Bug fix: 'improvise north' used to spend the charge and hand the LLM
        the bare word "north" as the situation, so it just asked the player
        what they wanted - wasting the charge.)"""
        if not self.llm_ready:
            ui.warn("No LLM endpoint configured - improvise needs one "
                    "(point config.json api_url at an OpenAI-compatible server).")
            return
        if self.insight <= 0:
            ui.warn("No insight charges left (sleep at an inn or use a bedroll to recover).")
            return
        if confirm and not self._confirm(
                f"  Improvise? costs 1 insight ({self.insight} left) [Y/n] "):
            ui.warn("You hold your course - no insight spent.")
            return
        # Q1 - ALWAYS ask what the player wants to do. The direction hint (if
        # any) frames the question; an empty answer aborts with no charge spent.
        lead = (f"What do you want to do (the way {focus})? " if focus
                else "What do you want to do? ")
        try:
            what = ui.prompt(lead).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            what = ""
        if not what:
            ui.warn("You hold your course - no insight spent.")
            return
        # Fold the direction hint into the situation so the LLM knows which
        # way/obstacle the player means (the engine's obstacle tools take a
        # 'direction' argument).
        situation = what if not focus else f"{what} (the way {focus})"
        # Q2 - what equipment (if any) does the player want to use? An empty
        # answer is the explicit "no equipment" path: the resolution prompt
        # carries a clarification that equipment gets no bonus and does not
        # figure into the roll.
        try:
            equipment = ui.prompt("What equipment do you want to use (if "
                                  "any)? (leave blank for none) ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            equipment = ""
        # Two-phase improvise (v0.7.6). If equipment was named, PHASE 1 asks a
        # single question - does this action consume it? - and the engine
        # records + enforces the answer. If no equipment, skip Phase 1.
        consumes, discard_items = False, []
        if equipment:
            consumes, discard_items = self._consumption_decision(
                self.eng.player, situation, equipment)
        self._improvise_for(self.eng.player, situation, equipment=equipment or None,
                            consumes=consumes, discard_items=discard_items)

    def _improvise_prompt(self):
        """Bare 'improvise'/'i' (or the single-player I-choice): delegate to
        improvise(), which asks what the player wants to do and spends the
        charge only on a real answer. (The prompt lives in improvise() now so
        the 'improvise <direction>' path prompts identically - no double
        prompt, no charge spent on a bare direction.)"""
        self.improvise(None, confirm=False)

    def _unrecognized(self, raw):
        """A line the parser did not recognise.
        * Multiplayer: it is passed straight to the shared feed as chat - the
          players talking to each other, not an improvise offer.
        * Singleplayer: a two-option menu - (I)mprovise (then a clear
          "What do you want to do?" prompt) or (H)elp for the command list.
        Empty input on the menu just aborts (no insight spent)."""
        if E.MODE == "multi":
            ui.say(f"P1: {raw}")
            return
        try:
            ans = ui.prompt("(I)mprovise or (H)elp for commands? > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            ans = ""
        if ans in ("i", "improvise"):
            self._improvise_prompt()
        elif ans in ("h", "help"):
            ui.warn(self.HELP)
        else:
            ui.warn("You hold your course - no insight spent.")

    # ---------- helpers ----------
    def _fmt_move(self, res):
        if "error" in res and "combat_event" not in res:
            return res["error"]
        parts = []
        if res.get("combat_event") == "escaped":
            ma = res.get("monster_attack", {})
            parts.append("You disengage and slip away." if not ma.get("hit")
                         else f"You slip away, taking {ma.get('damage', 0)} damage.")
        elif res.get("combat_event") == "blocked":
            ma = res.get("monster_attack", {})
            parts.append(f"The monster strikes for {ma.get('damage', 0)}!" if ma.get("hit")
                         else "The monster swings wide as it blocks you.")
            parts.append(res["error"])
        else:
            room = res.get("room", {})
            parts.append(f"You move. {room.get('name', 'Somewhere new')}.")
            if res.get("inn_key_unlock"):
                parts.append("You turn the Inn Key (consumed) - the stairway door swings open, and you climb to the guest room.")
            if res.get("backrooms_key_unlock"):
                parts.append("You turn the Backrooms Key (consumed) - the heavy door swings open on its hinges, and warm, perfumed air breathes against your face.")
            if res.get("backrooms_virtue"):
                parts.append("You step behind the door and into the Backrooms. Whatever virtue you carried, the room takes its cut. (Virtue -4)")
            if res.get("control_note"):
                parts.append(res["control_note"])
            if res.get("emerged"):
                parts.append(self.eng.emergence_flavor())
            enc = self.eng._normalize_encounter(room.get("encounter"))
            if enc:
                parts.append(f"A {', '.join(enc)} is here!")
            if res.get("new_floor"):
                parts.append("You set foot on a depth you have never walked before. "
                             "Something, somewhere, notices. (Virtue +1)")
        return " ".join(parts)

    def _obstacle_hint(self):
        room = self._room()
        obs = room.get("obstacles", {})
        if not obs:
            return "The way ahead feels deliberately strange. (type 'improvise' to engage it)"
        lines = []
        for d, ob in obs.items():
            name = ob.get("name", "obstacle")
            desc = E.OBSTACLE_DATA.get(name, "An obstacle blocks the way.")
            if name in E.GameEngine.GAP_OBSTACLES:
                verb = "jump"
            elif name in E.GameEngine.BASH_OBSTACLES:
                verb = "bash"
            elif name in E.OBSTACLE_CROSS:
                verb = "cross"
            else:
                verb = "improvise"
            lines.append(f"Way {d.lower()}: {name} - {desc} "
                         f"(try '{verb} {d.lower()}' or 'improvise')")
        return "\n".join(lines)

    def _exits_line(self):
        room = self._room()
        dirs = list(room.get("exits", {}).keys())
        if room.get("stairs_up") and "Up" not in dirs:
            dirs.append("Up")
        if room.get("stairs_down") and "Down" not in dirs:
            dirs.append("Down")
        for d, door in sorted(room.get("doors", {}).items()):
            label = "door (closed)" if door.get("state") != "locked" else "door (locked)"
            dirs.append(f"{d} - {label}")
        for d, ob in sorted(room.get("obstacles", {}).items()):
            dirs.append(f"{d} - blocked ({ob.get('name', 'obstacle')})")
        if room.get("poi_ref"):
            dirs.append(f"enter ({room.get('poi_type', 'inside')})")
        if self.eng.world.active_poi:
            dirs.append("leave")
        exits = ", ".join(dirs) or "none"
        extras = []
        if room.get("trap") and room.get("disarmed"):
            extras.append("trap (disarmed)")
        elif room.get("trap") and room.get("trap_spotted"):
            extras.append(f"trap spotted: {room.get('trap_type')}")
        if room.get("obstacles"):
            names = sorted({ob.get("name", "obstacle") for ob in room["obstacles"].values()})
            extras.append("obstacle: " + ", ".join(names))
        if room.get("container") or room.get("chest"):
            extras.append("a container")
        for c in self.eng._clear_all_corpses(self._room_id()):
            tag = "already searched" if c.get("searched") else "unsearched"
            extras.append(f"the corpse of the {c.get('monster', 'creature')} ({tag})")
        return exits + ("  |  " + "; ".join(extras) if extras else "")

    def _flush_food_msgs(self):
        for msg in self.eng.take_food_msgs():
            ui.warn(msg)

    def _move(self, direction):
        """Move, narrate, then render the room panel (narration inside) - HUD is drawn by the tail block."""
        res = self.eng.move_player(direction)
        outcome = self._fmt_move(res)
        text = self.narrate(outcome)
        ui.show_room(self.eng, narration=text, exits_line=self._exits_line())
        ev = res.get("combat_event")
        fought = False
        if ev == "blocked":
            monsters = self.eng._encounter_list()
            if monsters:
                fought = self._combat(monsters[0])
        elif ev is None and "error" not in res:
            monsters = self.eng._encounter_list()
            if monsters:
                fought = self._combat(monsters[0])
        if fought and fought != "dead":
            # repaint the room so the panel reflects the post-fight state
            ui.show_room(self.eng, exits_line=self._exits_line())
        self._flush_food_msgs()
        gone = res.get("drops_gone")
        if gone:
            bits = "; ".join(f"the {n} you dropped {E.DROP_DECAY}" for n, _q in gone)
            ui.warn(bits + ".")
        return text

    def _monster_hp(self, monster):
        mid = self.eng._find_monster(monster)
        pos = self.eng.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        key = f"{room_id}|{monster}"
        if key not in self.eng.combat_state:
            best = self.eng.world.generator.bestiary.get(mid, {})
            self.eng.combat_state[key] = best.get("hp", 10)
        return self.eng.combat_state[key], self.eng.world.generator.bestiary.get(mid, {})

    def _combat(self, monster):
        """Turn-based combat sub-loop. Returns 'won', 'fled' or 'dead'."""
        # Guard: never enter combat with no real monster. An empty/None target
        # means the encounter failed to land a creature (e.g. an ambush whose
        # write went to the wrong store); fighting "[]" produced the endless
        # "You miss [] (roll None)" cycle. Bail out cleanly instead.
        if not monster or (isinstance(monster, (list, tuple)) and not monster):
            ui.warn("Nothing materializes to fight - the moment passes.")
            return "fled"
        m_hp, m_data = self._monster_hp(monster)
        m_max = m_data.get("hp", 10)
        all_monsters = self.eng._encounter_list()
        if len(all_monsters) > 1:
            ui.warn("Targets: " + " | ".join(f"{i+1}) {m}" for i, m in enumerate(all_monsters)))
            ui.warn("(type a monster's name or number to switch targets)")
        p = self.eng.player.data
        weapon = p["equipped"].get("weapon")
        w_name = weapon if weapon else "bare hands"
        dark = (not self.eng.room_is_lit()) and not self.eng.player.is_lit()
        ui.warn(f"== COMBAT: {monster} (HP {m_hp}/{m_max})  |  you fight with {w_name}"
                + ("  |  darkness: -4 to hit! ==" if dark else " =="))
        ui.warn("Commands: attack (Enter) / flee / parley <what you try> / "
                "<direction> or leave (slip past a controlled foe) / "
                "use <item> / cast (mix reagents) / inv / status\n"
                "(any other words are offered as a parley attempt - spend insight "
                "to talk, bribe or hide your way out)")
        # ---- v0.4.0: opening ranged volley / v0.7.17: thrown volley ----
        # A ranged weapon lets loose a bonus volley before the regular turn
        # loop: a short bow fires twice, everything else once. The player may
        # decline. If the volley kills the (first) monster, combat resolves
        # before the regular loop begins.
        #
        # A THROWABLE weapon (spear / hand axe / dagger) also gets an opening
        # volley - but it is a SINGLE hurled throw, and taking it CONSUMES the
        # weapon: it leaves your pack and lands on the room floor (pick it up
        # after the fight). Declining keeps it equipped as a melee weapon.
        weapon_stats = self.eng._weapon_stats(weapon)
        is_throwable = self.eng._is_throwable(weapon)
        if weapon_stats.get("type") == "ranged" or is_throwable:
            if is_throwable:
                ui.warn(f"You have the {weapon} in hand - you could hurl it "
                        f"before the fight closes (it would land on the floor).")
                try:
                    volley_choice = ui.prompt("Throw it? (y/n) > ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print()
                    volley_choice = "n"
                if volley_choice in ("y", "yes", ""):
                    shot = self.eng.resolve_thrown_shot(monster, weapon)
                    if shot.get("hit"):
                        ui.say(f"You hurl the {weapon} - it strikes the "
                               f"{monster} for {shot['damage']} damage! "
                               f"(roll {shot.get('roll')})")
                    else:
                        ui.say(f"You hurl the {weapon} - it misses the "
                               f"{monster}. (roll {shot.get('roll')})")
                    ui.say(f"The {weapon} spins away and lands on the floor "
                           f"among the fight - you are bare-handed now.")
                    # The throw emptied the weapon slot - refresh the local so
                    # the combat loop fights bare-handed, not with the thrown
                    # weapon. (Equipping a replacement costs the player their
                    # turn and gives the monster a free swing.)
                    weapon = p["equipped"].get("weapon")
                    m_hp, _ = self._monster_hp(monster)
                    if m_hp <= 0:
                        ui.say(f"The {monster} falls before it can close! Virtue +2.")
                        qline = self.eng.notify_kill(monster)
                        if qline:
                            ui.warn(qline)
                        # v0.8.6.3: complete the death the way the regular
                        # combat loop does - corpse + combat_state cleanup
                        # (the old path left a stale combat_state key, so the
                        # combat music never stopped and no corpse spawned).
                        ui.say(self.eng._kill_from_volley(monster))
                        remaining = self.eng._encounter_list()
                        if not remaining:
                            return "won"
                        monster = remaining[0]
                        m_hp, m_data = self._monster_hp(monster)
                        m_max = m_data.get("hp", 10)
                        ui.warn(f"Another turns on you: {monster} (HP {m_hp}/{m_max})")
                else:
                    ui.say(f"You keep your {weapon} in hand and let the fight begin.")
            else:
                shots = self.eng._ranged_volley_shots(weapon)
                ui.warn(f"Ranged Weapons Fire! You have {weapon} drawn - "
                        f"{shots} shot{"s" if shots != 1 else ""} before the fight closes.")
                try:
                    volley_choice = ui.prompt("Loose the volley? (y/n) > ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print()
                    volley_choice = "n"
                if volley_choice in ("y", "yes", ""):
                    for _ in range(shots):
                        if monster not in self.eng._encounter_list():
                            break
                        m_hp, _ = self._monster_hp(monster)
                        shot = self.eng.resolve_ranged_shot(monster, weapon)
                        if shot.get("out_of_ammo"):
                            ui.warn(f"You reach for ammunition and find none - "
                                    f"the {weapon} stays unstrung.")
                            break
                        if shot.get("hit"):
                            ui.say(f"Your {weapon} strikes the {monster} for "
                                  f"{shot['damage']} damage! (roll {shot.get('roll')})")
                        else:
                            ui.say(f"Your {weapon} misses the {monster}. (roll {shot.get('roll')})")
                        m_hp, _ = self._monster_hp(monster)
                        if m_hp <= 0:
                            ui.say(f"The {monster} falls before it can close! Virtue +2.")
                            qline = self.eng.notify_kill(monster)
                            if qline:
                                ui.warn(qline)
                            # v0.8.6.3: complete the death the way the regular
                            # combat loop does - corpse + combat_state cleanup
                            # (the old path left a stale combat_state key, so the
                            # combat music never stopped and no corpse spawned).
                            ui.say(self.eng._kill_from_volley(monster))
                            remaining = self.eng._encounter_list()
                            if not remaining:
                                return "won"
                            monster = remaining[0]
                            m_hp, m_data = self._monster_hp(monster)
                            m_max = m_data.get("hp", 10)
                            ui.warn(f"Another turns on you: {monster} (HP {m_hp}/{m_max})")
                            break
                else:
                    ui.say("You hold your fire and let the fight begin.")
        while True:
            # v0.3.26: an asleep player can't act - only 'flee' is recognised,
            # any other input (including empty) becomes a passive turn.
            asleep = self.eng._player_sleep_turns() > 0
            if asleep:
                ui.warn("You are asleep, swaying in the dark - the fight rages on without you.")
            try:
                raw = ui.prompt("\n(c) > ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                raw = "flee"
            parts = raw.split()
            verb = parts[0] if parts else ""
            cast_formula = None
            use_res = None
            if asleep and verb not in ("f", "flee", "run"):
                player_action = "none"
                cast_formula = None
            elif verb in ("", "a", "attack"):
                player_action = "fight"
            elif verb in ("f", "flee", "run"):
                opp = {"North": "South", "South": "North", "East": "West", "West": "East",
                       "Up": "Down", "Down": "Up"}.get(p.get("last_direction"))
                if not opp:
                    exits = list(self._room().get("exits", {}).keys())
                    opp = exits[0] if exits else None
                if not opp:
                    ui.bad("No way out - the fight finds you anyway!")
                    continue
                pos_before = dict(self.eng.player.data["position"])
                res = self.eng.move_player(opp)
                if self.eng.player.data["position"] != pos_before and res.get("combat_event") != "escaped":
                    ui.bad("You have perished - the High Priestess drags your soul back to the Temple of Radiance.")
                    self._respawn()
                    ui.show_room(self.eng, exits_line=self._exits_line())
                    return "dead"
                if res.get("combat_event") == "escaped":
                    ma = res.get("monster_attack", {})
                    ui.warn(ma.get("message", "The monster lashes out as you break away."))
                    self.eng.player.update_virtue(-1)
                    ui.show_room(self.eng, narration="You disengage and put distance between "
                                   "you and the fight. The Protector ran. (Virtue -1)")
                    return "fled"
                ui.bad(res.get("error", "It blocks your path again!"))
                continue
            elif verb == "use":
                target = " ".join(parts[1:])
                if not target:
                    ui.warn("Use what? (e.g. 'use red potion')")
                    continue
                use_res = self.eng.use_item(target)
                ui.say(use_res.get("message", str(use_res)) if isinstance(use_res, dict) else str(use_res))
                if isinstance(use_res, dict) and not use_res.get("success"):
                    continue
                player_action = "none"
            elif verb in ("equip", "swap", "wield", "e"):
                # v0.4.0: changing weapons mid-fight costs the turn - the
                # creature gets a free swing at you while your guard is down.
                target = " ".join(parts[1:])
                if not target:
                    ui.warn("Switch to what? (e.g. 'equip sword')")
                    continue
                before = p["equipped"].get("weapon")
                eq = self.eng.player.equip_item(target)
                ui.say(eq.get("message", str(eq)) if isinstance(eq, dict) else str(eq))
                if not (isinstance(eq, dict) and eq.get("success")):
                    continue
                after = p["equipped"].get("weapon")
                if after == before:
                    continue  # nothing actually changed - no free attack
                weapon = after
                ui.warn(f"You slip {before or 'your empty hand'} and take up {after} - "
                        f"the opening costs you your guard!")
                free = self.eng.resolve_free_monster_attack(monster)
                if free.get("message"):
                    (ui.bad if free.get("hit") else ui.say)(free["message"])
                p = self.eng.player.data
                if free.get("player_dead"):
                    ui.bad("You have perished - the High Priestess drags your soul "
                          "back to the Temple of Radiance.")
                    self._respawn()
                    ui.show_room(self.eng, exits_line=self._exits_line())
                    return "dead"
                ui.warn(f"You: {p['hp']}/{p['max_hp']}   {monster}: {max(0, m_hp)}/{m_max}")
                continue
            elif verb in ("c", "cast", "mix", "m"):
                cast_formula = self._reagent_menu()
                if cast_formula is None:
                    continue
                player_action = "mix"
            elif verb in ("i", "inv", "inventory"):
                self.cmd_inventory()
                continue
            elif verb == "status":
                ui.show(self.eng, insight=self.insight, insight_max=self.insight_max)
                continue
            elif verb in ("n", "s", "e", "w", "u", "d", "north", "south",
                          "east", "west", "up", "down", "leave", "go", "move",
                          "walk", "pass"):
                # v0.8.10: try to MOVE out of combat. This is the calm exit the
                # Sleep spell promises ("you may simply pass by it"): if the
                # monster is controlled (sleeping/held/webbed/confused) the
                # engine lets you slip past for free - no Virtue loss, no parting
                # blow. If it is still hostile the engine blocks the move and the
                # fight continues. Distinct from 'flee', which is a desperate
                # break-away from a waking threat (Virtue -1).
                direction = {"n": "North", "s": "South", "e": "East",
                             "w": "West", "u": "Up", "d": "Down",
                             "north": "North", "south": "South", "east": "East",
                             "west": "West", "up": "Up", "down": "Down"}.get(verb)
                if direction is None:
                    # 'leave'/'go'/'move'/'walk'/'pass' with no direction: use the
                    # way you came in (the opposite of last_direction), else any exit.
                    direction = {"North": "South", "South": "North", "East": "West",
                                 "West": "East", "Up": "Down", "Down": "Up"}.get(
                                    p.get("last_direction"))
                    if not direction:
                        direction = next(iter(self._room().get("exits", {})), None)
                    if not direction:
                        ui.bad("No way out.")
                        continue
                pos_before = dict(self.eng.player.data["position"])
                res = self.eng.move_player(direction)
                if res.get("control_note") and self.eng.player.data["position"] != pos_before:
                    # Slipped past a controlled monster - a clean, penalty-free exit.
                    ui.say(res["control_note"])
                    ui.show_room(self.eng, narration="You leave the creature to its "
                               "slumber and move on.")
                    return "moved"
                if self.eng.player.data["position"] == pos_before:
                    # Still blocked (hostile monster guards the way) - fight on.
                    ui.bad(res.get("error", "It blocks your path!"))
                    continue
                # Moved but no control_note (shouldn't normally happen with a
                # hostile present); treat as a normal disengage.
                ui.show_room(self.eng, narration="You break away.")
                return "moved"
            elif verb == "parley" or raw:
                outcome = self._parley(monster, m_hp, m_max, raw)
                if outcome == "pacified":
                    return "pacified"
                if outcome == "dead":
                    ui.bad("You have perished - the High Priestess drags your "
                           "soul back to the Temple of Radiance.")
                    self._respawn()
                    ui.show_room(self.eng, exits_line=self._exits_line())
                    return "dead"
                continue
            else:
                ui.warn("In combat: attack, flee, parley <what you try>, "
                        "<direction>/leave (slip past a sleeping foe), "
                        "use <item>, cast, equip <weapon>, inv, status")
                continue
            # monster AI: mostly fights, sometimes uses a special trait
            specials = m_data.get("special", [])
            monster_action = "special" if specials and random.random() < 0.25 else "fight"
            pos_before = dict(self.eng.player.data["position"])
            sat_actions = self.sat_drain_lockin()
            res = self.eng.resolve_combat_turn(monster, player_action, weapon, monster_action,
                                      formula=cast_formula, satellite_actions=sat_actions)
            pos_after = self.eng.player.data["position"]
            pa = res.get("player_attack", {})
            if player_action == "fight":
                if pa.get("message"):
                    ui.say(pa["message"])
                elif pa.get("hit"):
                    ui.say(f"You strike the {monster} for {pa['damage']} damage! (roll {pa.get('roll')})")
                else:
                    ui.say(f"You miss the {monster}. (roll {pa.get('roll')})")
            elif player_action == "mix" and pa.get("message"):
                if pa.get("spell") == "Detect Magic":
                    ui.narration(self._detect_prose({"reading": pa["message"].replace("Detect Magic: ", ""),
                                               "auras": pa.get("auras") or []}))
                else:
                    ui.say(pa["message"])
            elif player_action == "none" and not (isinstance(use_res, dict) and use_res.get("success")):
                pass
            # ---- satellite results (C6: fight / pass) ----
            for sr in res.get("satellite_attacks", []):
                if sr.get("passed"):
                    continue
                if sr.get("message"):
                    ui.say(sr["message"])
                elif sr.get("hit"):
                    ui.say(f"{sr['slot']} strikes the {monster} for {sr['damage']} damage! (roll {sr.get('roll')})")
                else:
                    ui.say(f"{sr['slot']} misses the {monster}. (roll {sr.get('roll')})")
            # ---- v0.8.x: hireling combat results (soldier / archer) ----
            for hr in res.get("hireling_attacks", []):
                if hr.get("message"):
                    ui.say(hr["message"])
            ma = res.get("monster_attack", {})
            if ma.get("message") and "perished" not in ma["message"]:
                (ui.bad if ma.get("hit") else ui.say)(ma["message"])
            tick = res.get("poison_tick")
            if tick and tick.get("message"):
                ui.warn(tick["message"])
            for cm in res.get("control_msgs", []):
                ui.say(cm)
            m_hp = res.get("monster_hp", m_hp)
            p = self.eng.player.data
            party = self._party_line()
            # v0.8.10: if the target is asleep/controlled, remind the player they
            # can slip past it (buttons are unavailable in combat - the command
            # must be surfaced in text).
            _ctrl = self.eng.monster_control.get(
                f"{self._room_id()}|{monster}", {})
            _asleep = (_ctrl.get("sleep", 0) > 0 or _ctrl.get("hold", 0) > 0
                       or _ctrl.get("web", 0) > 0 or _ctrl.get("confuse", 0) > 0)
            _hint = ("   |  it is no threat - type a direction or 'leave' to slip past"
                     if _asleep else "")
            ui.warn(f"You: {p['hp']}/{p['max_hp']}   {monster}: {max(0, m_hp)}/{m_max}"
                    + _hint + (f"   | {party}" if party else ""))
            newly_down = [s for s in res.get("sat_down", []) if s not in self._prev_down]
            self._prev_down = set(res.get("sat_down", []))
            for slot in newly_down:
                ui.bad(f"{slot} has gone down - raise them at the Temple of Radiance (\u2018revive {slot}\u2019).")
            if res.get("player_dead") or pos_after != pos_before:
                if getattr(self.eng, "last_charm_death", False):
                    self._charm_seduction_prose(monster)
                ui.bad("You have perished - the High Priestess drags your soul back to the Temple of Radiance.")
                self._respawn()
                ui.show_room(self.eng, exits_line=self._exits_line())
                return "dead"
            if res.get("monster_dead"):
                extra = res.get("virtue_msg") or ""
                ui.say(f"The {monster} falls! Virtue +2." + extra)
                qline = self.eng.notify_kill(monster)
                if qline:
                    ui.warn(qline)
                for line in (res.get("drop_lines") or []):
                    ui.say(line)
                remaining = self.eng._encounter_list()
                if not remaining:
                    return "won"
                # More monsters remain - keep fighting the next one.
                monster = remaining[0]
                m_hp, m_data = self._monster_hp(monster)
                m_max = m_data.get("hp", 10)
                ui.warn(f"\nAnother turns on you: {monster} (HP {m_hp}/{m_max})")
                continue

    def _charm_seduction_prose(self, monster):
        """v0.3.26: single-player charm death - the LLM narrates a PG-13,
        fade-to-black seduction/charm passage for the creature. Falls back to
        a generic line when the LLM is unavailable."""
        if not self.llm_ready:
            ui.narration(f"The {monster}'s allure takes hold and the light "
                         "dims around you...")
            return
        user = (f"CREATURE: {monster}\n"
                f"The player has failed their CHA save. Write the creature-"
                f"appropriate charm/seduction passage (PG-13, fade to black).")
        text, err = self.llm.narrate(SYSTEM_CHARM_SEDUCED, user,
                                     max_tokens=self.cfg.get("charm_max_tokens", 160))
        if text:
            ui.narration(text)
            self.last_narration = text
        else:
            ui.narration(f"The {monster}'s allure takes hold and the light "
                         "dims around you...")

    def _parley(self, monster, m_hp, m_max, raw):
        """Mid-fight roleplay: spend 1 insight to talk, bargain, bribe or hide
        your way out. The engine rolls the die (resolve_parley); the LLM only
        voices the moment. Returns 'pacified', 'dead', or 'failed'."""
        if self.insight <= 0:
            ui.warn("No insight charges left - fight or flee. "
                    "(insight returns when you sleep)")
            return "failed"
        if not self._confirm(f"  Parley? costs 1 insight ({self.insight} left) [Y/n] "):
            ui.warn("You hold your tongue - the fight waits.")
            return "failed"
        self.insight -= 1
        ui.debug(f"parley - insight charges left: {self.insight}")
        m = re.search(r"(\d+)", raw)
        gold_offered = int(m.group(1)) if m else 0
        p = self.eng.player.data
        ctx = self.eng.get_scene_context()
        user = (f"MONSTER: {monster} (HP {m_hp}/{m_max})\n"
                f"LOCATION: {ctx['room_name']}\n"
                f"CONTENTS: {ctx.get('room_contents', 'nothing of note')}\n"
                f"PLAYER: HP {p['hp']}/{p['max_hp']}, AC {self.eng.calculate_ac()}, "
                f"gold {p['gold']}, CHA {p['stats']['CHA']} DEX {p['stats']['DEX']}\n"
                f"GOLD OFFERED: {gold_offered}\n"
                f"THE PLAYER'S ATTEMPT: {raw}")
        base_dispatch = self.dispatch
        once = {"done": None}

        def disp(name, args):
            args = args or {}
            if name == "resolve_parley":
                if once["done"] is not None:
                    # already resolved this turn - return the cached verdict
                    return json.dumps(once["done"])
                if not args.get("monster"):
                    args = dict(args)
                    args["monster"] = monster
                r = base_dispatch(name, args)
                once["done"] = self.eng.last_parley_verdict or {}
                return r
            return base_dispatch(name, args)

        msgs = [{"role": "system", "content": SYSTEM_COMBAT_IMPROV},
                {"role": "user", "content": user}]
        self.eng.last_parley_verdict = None  # ignore any stale verdict
        text, log = self.llm.improvise(msgs, T.COMBAT_SCHEMAS, disp,
                                       max_steps=self.cfg.get("max_improvise_steps", 5))
        for line in log:
            ui.debug(f"  \u00b7 {line}")
        verdict = self.eng.last_parley_verdict
        if not verdict:
            # The LLM narrated without calling the tool - resolve mechanically.
            verdict = self.eng.resolve_parley(monster, "negotiate", gold_offered)
        if not verdict.get("success"):
            ui.warn(str(verdict.get("error", "the attempt comes to nothing")))
            return "failed"
        if text:
            ui.narration(text)
            self.last_narration = text
        ui.warn(f"[parley {verdict['stat']} check: d20 {verdict['natural']} "
                f"{verdict['modifier']:+d} = {verdict['roll']} vs DC {verdict['dc']}"
                + (f" | {verdict['gold_spent']} gold spent" if verdict.get("gold_spent") else "")
                + (" | stands down!" if verdict["pacified"] else " | it fails!") + "]")
        if verdict["pacified"]:
            return "pacified"
        ma = verdict.get("monster_attack") or {}
        if ma.get("message"):
            (ui.bad if ma.get("hit") else ui.say)(ma["message"])
        tick = verdict.get("poison_tick")
        if tick and tick.get("message"):
            ui.warn(tick["message"])
        if verdict.get("player_dead"):
            return "dead"
        p = self.eng.player.data
        ui.warn(f"You: {p['hp']}/{p['max_hp']}   {monster}: {m_hp}/{m_max}")
        return "failed"


    def cmd_look(self):
        ui.show_room(self.eng, exits_line=self._exits_line())

    def _narrate_look(self):
        """'look' as a narrated action (v0.7.18): run the current scene through
        the LLM narrator so the player gets a vivid re-description of where
        they are, visible in the web UI's Standard view.

        The mechanical room dump + HUD are ALWAYS painted by the redraw tail
        (which runs for any non-quiet verb, including 'look'), so this method
        only adds the NARRATION on top - it never calls cmd_look() itself
        (that would double-paint the room). If the LLM is off or unavailable,
        this is a no-op and 'look' falls back to the plain mechanical re-show
        the tail provides."""
        if not (self.narrate_on and self.llm_ready):
            return  # LLM off: the tail's mechanical re-show is the fallback.
        # Build a scene "event" for the narrator: the player is simply taking
        # in the room. The narrator restyles the SCENE/PRESENT/CONTENTS into
        # vivid prose without inventing new mechanical facts.
        event = ("The player pauses and takes in the surroundings, looking "
                 "around carefully.")
        text = self.narrate(event)
        ui.say(text)

    def cmd_appearance(self, arg=None, via_set=False):
        """Read or set the player's free-text self-description. Bare
        'appearance' shows it; 'set appearance <text>' (or 'appearance <text>')
        writes it. NPCs see this in conversation, so it is the player's handle
        on how the city perceives them - basic or detailed, their call."""
        data = self.eng.player.data
        cur = (data.get("appearance") or "").strip()
        text = (arg or "").strip()
        if via_set:
            # Arrived via the 'set' verb: the remainder must begin with
            # 'appearance'. 'set appearance <text>' -> strip the word; a bare
            # 'set' or 'set <other>' is a nudge, not a write.
            if not text.lower().startswith("appearance"):
                ui.warn("Usage: set appearance <text>  (e.g. set appearance "
                        "a scarred veteran in travel-stained leathers)")
                return
            text = text[len("appearance"):].strip()
        if not text:
            if cur:
                ui.say(f"You appear to be: {cur}")
            else:
                ui.warn("You have not described yourself yet. "
                        "'set appearance <text>' to tell the city who you are.")
            return
        data["appearance"] = text
        self.eng.player.save()
        ui.say(f"You are now seen as: {text}")

    def cmd_reset(self):
        """Abandon this run and reset the world to defaults (with confirmation)."""
        ui.warn("Abandon your run? This wipes your character AND the dungeon -")
        ui.warn("all progress on this save is lost. There is no undo.")
        if not self._confirm_destructive("  Are you sure? [y/N] "):
            ui.warn("Run preserved - you continue your adventure.")
            return
        self.eng.reset_game()
        self.insight = self.insight_max
        self.last_narration = None
        ui.say("The world dissolves and reknits itself. You stand once more at the "
               "Temple of Radiance, a Cloth Robe your only possession, the dungeon "
               "yet unexplored.")

    def _freshness(self, name, inv):
        ages = self.eng.player.data.get("item_ages", {})
        limit = E.PERISHABLE_FOODS.get(name)
        if not limit or name not in inv:
            return ""
        left = max(0, limit - ages.get(name, 0))
        frac = left / limit
        word = "fresh" if frac > 2 / 3 else "going" if frac > 1 / 3 else "wilting"
        return f" ({word})"

    def cmd_inventory(self):
        inv = self.eng.player.data["inventory"]
        if not inv:
            ui.warn("You carry nothing.")
            return
        usage = self.eng.player.get_inventory_usage(inv)
        cap = self.eng.player.get_inventory_capacity(inv)
        if ui._is_api():
            ui.say(f"Inventory ({usage}/{cap} slots):")
            for name, qty in sorted(inv.items()):
                ui.say(f"  {name}{self._freshness(name, inv)} x{qty}")
        elif ui.RICH:
            table = ui.Table(box=ui.box.SIMPLE, title=f"Inventory ({usage}/{cap} slots)")
            for name, qty in sorted(inv.items()):
                table.add_row(name + self._freshness(name, inv), str(qty))
            ui.console.print(table)
        else:
            for name, qty in sorted(inv.items()):
                print(f"  {name}{self._freshness(name, inv)} x{qty}")

    def cmd_equip(self, item):
        msg = self.eng.player.equip_item(item)
        ui.say(msg.get("message", str(msg)) if isinstance(msg, dict) else str(msg))

    def cmd_unequip(self, item):
        msg = self.eng.player.unequip_item(item)
        ui.say(msg.get("message", str(msg)) if isinstance(msg, dict) else str(msg))

    def cmd_discard(self, arg):
        """'discard <item> [qty]' - throw it away for good. A bare 'discard'
        shows what you carry so you can name it. When a stack is being discarded
        and no quantity is given, you are asked 'How many?' (default: the lot)."""
        arg = (arg or "").strip()
        inv = self.eng.player.data["inventory"]
        if not arg:
            if not inv:
                ui.warn("You carry nothing to discard.")
                return
            held = ", ".join(f"{k} (x{q})" for k, q in sorted(inv.items()))
            ui.say(f"Discard what? You carry: {held}")
            return
        # Split an optional trailing quantity: 'discard rope 3' -> wanted='rope', q='3'
        tokens = arg.split()
        qty_tok = None
        wanted = arg
        if len(tokens) > 1 and tokens[-1].lstrip("*").isdigit():
            qty_tok = tokens[-1]
            wanted = " ".join(tokens[:-1])
        match, ambiguous = E.resolve_item_name(wanted, [k for k, q in inv.items() if q > 0])
        if ambiguous:
            ui.warn("Which one - " + " or ".join(ambiguous) + "?")
            return
        if not match:
            ui.warn(f"You don't have {wanted} to discard.")
            return
        have = inv.get(match, 0)
        # Decide how many to throw away.
        if qty_tok is not None:
            if qty_tok in ("*", "all"):
                qty = have
            else:
                qty = int(qty_tok)
        else:
            qty = have  # default: the whole stack
        if have > 1 and qty_tok is None:
            # Asked 'How many?' only when it actually matters (a stack, no number given).
            try:
                ans = ui.prompt(f"How many {match}? [1-{have}, default {have}]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                ans = ""
            if ans in ("", "y", "yes", "all", "*"):
                qty = have
            elif ans.isdigit():
                qty = max(1, min(int(ans), have))
            else:
                ui.warn(f"Not a number - discarding {have}x {match}.")
                qty = have
        res = self.eng.player.discard_item(match, qty)
        (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))


    def cmd_get(self, arg):
        """'get <item>' - pick a dropped item back off the room floor."""
        pos = self.eng.player.data["position"]
        room = self._room()
        drops = room.get("dropped_items") or []
        names = sorted({d["name"] for d in drops})
        if not arg:
            if not drops:
                ui.warn("There is nothing lying on the ground here.")
            else:
                ui.say("Pick up what? Lying here: " + ", ".join(names))
            return
        match, ambiguous = E.resolve_item_name(arg, names)
        if ambiguous:
            ui.warn("Which one - " + " or ".join(ambiguous) + "?")
            return
        if not match:
            lying = ", ".join(names) or "nothing"
            ui.warn(f"There is no {arg} lying here. On the ground: {lying}")
            return
        res = self.eng.player.drop_pickup(pos["x"], pos["y"], pos["z"], match)
        (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
    # ---- NPC memory ledger (v0.7.3) -------------------------------------
    # A small, bounded per-NPC memory stored in PLAYER STATE (not world state):
    # these are YOUR relationships, so dying - which resets the character - also
    # costs you the rapport you built. Deliberately lightweight: a short rolling
    # list of facts (last few, FIFO) plus a rapport integer. No RAG, no server,
    # no embeddings - just a curated slice injected into the conversation sheet
    # so an NPC can recall shared history and regard you accordingly.
    NPC_MEMORY_MAX_FACTS = 5      # keep the last N facts per NPC (FIFO)
    # v0.8.18: raised from 5 to 10 so the deep relationship stages (lover 6,
    # partner 7, spouse 8) are reachable. Still "harder to build": the LLM judge
    # gives at most +2 per conversation and +1 for a clearly-kind exchange, so a
    # full positive rapport takes sustained, genuinely good treatment; a single
    # cruelty (-2/-3) or a betrayed quest (-3) bites much harder.
    NPC_MEMORY_RAPPORT_CAP = 10   # rapport clamps to [-cap, +cap]

    def _npc_memory(self, npc_name):
        """Return (and lazily create) the memory record for one NPC."""
        mem = self.eng.player.data.setdefault("npc_memory", {})
        rec = mem.get(npc_name)
        if rec is None:
            rec = {"facts": [], "rapport": 0, "last_met": None}
            mem[npc_name] = rec
        return rec

    def _remember(self, npc_name, fact):
        """Append a one-line fact to an NPC's memory (bounded FIFO). A fact is
        a short, concrete thing that happened between you - 'gave alms (3 gold)',
        'took their task', 'bought a potion'. Keeps the last N."""
        if not fact:
            return
        rec = self._npc_memory(npc_name)
        facts = rec.setdefault("facts", [])
        fact = fact.strip()
        if fact and fact not in facts:        # no exact duplicates
            facts.append(fact)
            # FIFO cap: drop the oldest beyond the limit.
            while len(facts) > self.NPC_MEMORY_MAX_FACTS:
                facts.pop(0)
        rec["last_met"] = self._time_string()
        self.eng.player.save()

    def _rapport(self, npc_name, delta):
        """Nudge an NPC's regard for you by delta, clamped to +/- cap. Positive
        for kindness (alms, a bought potion, a task completed); negative for
        betrayal (a task abandoned). The NPC's tone in conversation follows."""
        rec = self._npc_memory(npc_name)
        cap = self.NPC_MEMORY_RAPPORT_CAP
        rec["rapport"] = max(-cap, min(cap, rec.get("rapport", 0) + delta))
        # v0.8.18: re-evaluate the relationship stage whenever rapport moves.
        # Regression (betrayal / rock-bottom) is checked FIRST so a bad turn can
        # pull a stage down; otherwise auto-advance toward the rapport ceiling
        # (early rungs only - the deep rungs need a deliberate commitment).
        self._regress_relationship(npc_name)
        self._advance_relationship(npc_name)
        self.eng.player.save()

    def _rapport_word(self, rapport):
        """Render a rapport integer as a single word the sheet can carry."""
        if rapport >= 3:
            return "warmly"
        if rapport >= 1:
            return "favorably"
        if rapport <= -3:
            return "with hostility"
        if rapport <= -1:
            return "warily"
        return "neutrally"

    def _memory_sheet_line(self, npc_name):
        """Build the 'you have met before' line for the conversation sheet, or
        '' if you have no memory of this NPC. Carries the top facts and the
        NPC's regard for you, so the LLM can recall shared history and color its
        tone accordingly."""
        rec = self.eng.player.data.get("npc_memory", {}).get(npc_name)
        if not rec:
            return ""
        facts = rec.get("facts", [])
        rapport = rec.get("rapport", 0)
        word = self._rapport_word(rapport)
        parts = []
        if facts:
            shown = facts[-3:]                # the most recent few
            parts.append("You recall: " + "; ".join(shown) + ".")
        parts.append(f"They regard you {word}.")
        return " " + " ".join(parts)

    def _time_string(self):
        """A short 'Day N, Phase' string for the memory's last_met stamp."""
        t = self.eng.player.data.get("time", {})
        day = t.get("day", 1)
        phase = t.get("phase", 0)
        names = E.TIME_PHASES
        return f"Day {day}, {names[phase] if 0 <= phase < len(names) else 'some hour'}"

    def _record_conversation_memory(self, npc_name, turns, mech_facts):
        """Leave a mark of a conversation in an NPC's memory. Mechanical facts
        (a task taken, a potion bought) are stored directly - they are concrete
        and free. The conversation itself is distilled by ONE cheap LLM call
        into a single short fact (not one per exchange), so talking to someone
        leaves a trace they can recall next time without bloating the prompt."""
        # 1. Mechanical facts: concrete, reliable, no LLM needed.
        for fact in mech_facts:
            self._remember(npc_name, fact)
        # 2. Conversation summary: one LLM call, only if there was real talk.
        if not turns or not self.llm_ready:
            return
        # Keep the exchange small for the summariser: the last few turns.
        recent = turns[-6:]
        transcript = "\n".join(
            f"player: {p}\n{npc_name}: {r}" for p, r in recent)
        system = (
            "You distil a short roleplay conversation into ONE brief memory fact "
            "for an NPC's ledger. Output ONLY the fact - a single short phrase in "
            "past tense, third person about the player (e.g. 'asked about the "
            "Quiet Quarter', 'gave news of a strange light', 'spoke of leaving the "
            "city'). No preamble, no quotes, no full sentence. If the exchange "
            "carried no memorable content, output exactly: none")
        user = f"A conversation between the player and {npc_name}:\n{transcript}"
        reply = self.llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content": user}],
            max_tokens=60)
        fact = ""
        if "error" not in reply:
            fact = (reply.get("content") or "").strip().strip('"\'.').strip()
        if fact and fact.lower() != "none":
            self._remember(npc_name, fact)
        # 3. v0.8.18: judge how the player TREATED the NPC and nudge rapport.
        #    One more cheap LLM call against an anchored rubric; the delta is
        #    bounded and asymmetric (easier to lose than gain). Applied on top of
        #    any mechanical rapport changes (quests, alms) the conversation may
        #    have already triggered.
        delta = self._judge_rapport(npc_name, turns)
        if delta:
            self._rapport(npc_name, delta)

    # ---- v0.8.18: LLM-judged rapport (the relationship mechanic) ------------
    # On farewell, ONE cheap LLM call judges how the player TREATED the NPC and
    # returns a bounded rapport delta, on top of the existing memory fact. The
    # rubric is explicit and anchored so a small model scores consistently rather
    # than drifting. Per Apollo's design: relationships are HARDER to build and
    # EASIER to destroy - the positive band is narrow (+1 at best for a single
    # kind exchange, and real warmth accrues only over repeated interaction),
    # while the negative band is wider (a single cruel or dismissive exchange can
    # cost -2 or -3). The judge scores TREATMENT only (kind/rude/helpful/
    # cruel/manipulative), not quest/item mechanics (those move rapport via the
    # existing mechanical triggers). Rapport lives in player state and survives
    # death (the party remembers who it works for); it resets only on the 'reset'
    # command (a new world seed).
    RAPPORT_JUDGE_MIN = -3   # worst single-conversation score (cruel/betrayal)
    RAPPORT_JUDGE_MAX = 2    # best single-conversation score (genuinely warm)
    # Minimum exchanges before a conversation is judged (trivial hi/bye is skipped).
    RAPPORT_JUDGE_MIN_TURNS = 2

    # The rubric handed to the judge. Anchored with concrete examples so a small
    # model lands on a consistent integer instead of improvising.
    _RAPPORT_RUBRIC = (
        "You judge how the PLAYER treated an NPC in a short roleplay exchange, "
        "and score the effect on that NPC's regard for the player. Score ONLY "
        "the player's interpersonal TREATMENT - kindness, respect, warmth, "
        "helpfulness, genuine interest vs. rudeness, cruelty, mockery, "
        "dismissiveness, greed, or manipulation. Do NOT score quest or item "
        "mechanics; those are handled elsewhere.\n\n"
        "Return a SINGLE integer from -3 to +2, using this rubric:\n"
        "  +2  Exceptionally warm and generous: genuine kindness, selfless help, "
        "     or deep respect that would visibly move someone.\n"
        "  +1  Clearly kind or respectful: warmth, courtesy, real interest, or "
        "     a helpful word. The normal reward for treating someone well.\n"
        "   0  Neutral or merely social: small talk, business, or no clear "
        "     kindness or slight either way.\n"
        "  -1  Slightly rude or cold: curt, dismissive, self-absorbed, or "
        "     a small slight.\n"
        "  -2  Rude or hurtful: mockery, greed, a put-down, or thoughtless "
        "     cruelty.\n"
        "  -3  Cruel or betraying: a genuine insult, a betrayal of trust, or "
        "     deliberate harm to the NPC's feelings or standing.\n\n"
        "Weigh the WHOLE exchange, not a single line. If the player was merely "
        "polite or neutral, score 0. Output ONLY the integer - no words, no "
        "punctuation, no explanation.")

    def _judge_rapport(self, npc_name, turns):
        """One cheap LLM call: score how the player treated this NPC and return
        a bounded integer delta (RAPPORT_JUDGE_MIN..MAX). Returns 0 on any error
        or when the exchange is too thin to judge (a trivial hi/bye should not
        move the needle). The rubric is anchored so a small model is consistent.
        """
        if not turns or len(turns) < self.RAPPORT_JUDGE_MIN_TURNS:
            return 0
        if not self.llm_ready:
            return 0
        recent = turns[-8:]
        transcript = "\n".join(
            f"player: {p}\n{npc_name}: {r}" for p, r in recent)
        user = (f"An exchange between the player and {npc_name}:\n"
                f"{transcript}\n\nScore the player's treatment of {npc_name} "
                f"per the rubric. Output only the integer.")
        reply = self.llm.chat(
            [{"role": "system", "content": self._RAPPORT_RUBRIC},
             {"role": "user", "content": user}],
            max_tokens=8)
        if "error" in reply:
            return 0
        raw = (reply.get("content") or "").strip()
        # Parse a single integer; ignore anything the model wrapped in prose.
        import re as _re
        m = _re.search(r"-?\d+", raw)
        if not m:
            return 0
        try:
            score = int(m.group())
        except ValueError:
            return 0
        return max(self.RAPPORT_JUDGE_MIN,
                   min(self.RAPPORT_JUDGE_MAX, score))

    # ---- v0.8.18: the relationship ladder ----------------------------------
    # A committed progression that sits ON TOP of rapport. Rapport is the
    # moment-to-moment regard (it moves with treatment and can drop); the STAGE
    # is the shape of the relationship (stranger -> ... -> spouse). The early
    # stages advance automatically as rapport climbs; the deep stages (lover,
    # partner, spouse) require a deliberate commitment so they are earned, not
    # ground out. The stage colours the NPC's tone in conversation (via the
    # sheet) and is sticky: it does not collapse from a single bad day, but it
    # can regress if rapport bottoms out (betrayal). Lives in player state, so
    # it survives death and resets only on the 'reset' command (new seed).
    #
    # Each stage: (key, min_rapport, label_for_sheet, tone_directive).
    #   min_rapport is the rapport at which the stage UNLOCKS (auto-advance for
    #   the early rungs; a gate the deep rungs also check before a commitment).
    RELATIONSHIP_STAGES = [
        ("stranger",     0,  "a stranger",
         "You have only just met. Keep a polite, guarded formality."),
        ("acquaintance", 1,  "an acquaintance",
         "You are on nodding terms. Warm but not yet familiar."),
        ("friend",       3,  "a friend",
         "You are on friendly terms. Speak with easy warmth and trust."),
        ("ally",         5,  "an ally",
         "You are trusted allies. Speak with loyalty and plain candour."),
        ("lover",        6,  "a lover",
         "You are romantically involved. Speak with tenderness and intimacy, "
         "keeping it tasteful and grounded."),
        ("partner",      7,  "your partner",
         "You are committed partners. Speak with deep, settled devotion."),
        ("spouse",       8,  "your spouse",
         "You are bound as spouses. Speak with the ease and depth of a lifelong "
         "bond."),
    ]
    # Index of each stage for comparison / regression.
    _REL_STAGE_INDEX = {key: i for i, (key, _mr, _lbl, _tone)
                        in enumerate(RELATIONSHIP_STAGES)}
    # The deep stages that require a deliberate commitment (not auto-advance).
    _REL_COMMITMENT_STAGES = {"lover", "partner", "spouse"}
    # Rapport at or below which a stage MAY regress (betrayal / long neglect).
    _REL_REGRESS_RAPPORT = -3

    def _rel_stage_index(self, stage):
        """Integer index of a stage key (0 = stranger). Unknown -> 0."""
        return self._REL_STAGE_INDEX.get(stage, 0)

    def _rel_stage_for_rapport(self, rapport):
        """The highest stage whose rapport threshold rapport has reached (the
        auto-advance ceiling). Deep commitment stages are NOT returned here -
        they require a deliberate commitment, so the auto-advance stops at 'ally'."""
        best = "stranger"
        for key, min_rap, _lbl, _tone in self.RELATIONSHIP_STAGES:
            if key in self._REL_COMMITMENT_STAGES:
                continue
            if rapport >= min_rap:
                best = key
        return best

    def relationship_stage(self, npc_name):
        """The current relationship stage key for an NPC (default 'stranger')."""
        return self._npc_memory(npc_name).get("stage", "stranger")

    def _advance_relationship(self, npc_name):
        """Auto-advance the stage toward its rapport ceiling (early rungs only).
        Never advances INTO a commitment stage (those need a deliberate act), and
        never regresses here (regression is handled separately on betrayal).
        Returns the new stage key if it advanced, else None."""
        rec = self._npc_memory(npc_name)
        cur = rec.get("stage", "stranger")
        cur_i = self._rel_stage_index(cur)
        # The auto-advance ceiling is the highest non-commitment stage reached.
        ceiling = self._rel_stage_for_rapport(rec.get("rapport", 0))
        ceil_i = self._rel_stage_index(ceiling)
        if ceil_i > cur_i and cur not in self._REL_COMMITMENT_STAGES:
            rec["stage"] = ceiling
            self.eng.player.save()
            return ceiling
        return None

    def _regress_relationship(self, npc_name):
        """Regression on betrayal / rock-bottom rapport. A committed stage (lover/
        partner/spouse) is STICKY - it does not collapse from a single bad day,
        but sustained betrayal (rapport at the regression floor) can undo it one
        rung at a time. Returns the new stage key if it regressed, else None."""
        rec = self._npc_memory(npc_name)
        cur = rec.get("stage", "stranger")
        rapport = rec.get("rapport", 0)
        if rapport > self._REL_REGRESS_RAPPORT:
            return None
        cur_i = self._rel_stage_index(cur)
        if cur_i <= 0:
            return None
        # Regress exactly one rung per triggering event (sticky, not a cliff).
        new_key = self.RELATIONSHIP_STAGES[cur_i - 1][0]
        rec["stage"] = new_key
        self.eng.player.save()
        return new_key

    def _rel_sheet_line(self, npc_name):
        """The relationship-stage tone line for the conversation sheet, or '' for
        a stranger (the default tone already covers that). Carries the stage label
        and its tone directive so the LLM voices the relationship correctly."""
        stage = self.relationship_stage(npc_name)
        if stage == "stranger":
            return ""
        for key, _mr, label, tone in self.RELATIONSHIP_STAGES:
            if key == stage:
                return (f" Your relationship: you are {label}. {tone}")
        return ""

    def cmd_bond(self, arg=None):
        """v0.8.18: deliberately deepen a relationship to its next COMMITMENT
        stage (lover / partner / spouse). The early rungs (acquaintance, friend,
        ally) advance on their own as rapport climbs; the deep rungs must be
        earned with a deliberate act, gated on rapport AND the NPC's willingness
        (judged from the relationship so far). Usage: 'bond <name>'.

        This is the one place the player actively moves a relationship forward;
        it is deliberately not automatic, so a spouse is chosen, not ground out.
        """
        name = (arg or "").strip()
        here = self._here_rid()
        npcs = self.eng._npcs_in_room(here)
        if not name:
            # No name given: if exactly one NPC is present, use them.
            if len(npcs) == 1:
                name = npcs[0].name
            elif not npcs:
                ui.warn("Bond with whom? (there is no one here)")
                return
            else:
                ui.warn("Bond with whom? Be specific: 'bond <name>'.")
                return
        # Resolve the NPC by name (case-insensitive) among those present.
        target = None
        for npc in npcs:
            if npc.name.lower() == name.lower() or name.lower() in npc.name.lower():
                target = npc
                break
        if target is None:
            ui.warn(f"You see no '{name}' here to bond with.")
            return
        self._attempt_bond(target.name)

    def _here_rid(self):
        """The current room id as 'x_y_z' from the player position."""
        p = self.eng.player.data["position"]
        return f"{p['x']}_{p['y']}_{p['z']}"

    def _attempt_bond(self, npc_name):
        """Attempt to advance the relationship to the next commitment stage.
        Gates on rapport, then asks the LLM whether THIS NPC would accept (so a
        beloved NPC says yes and a merely-pleased one may not). On success the
        stage is set and the bond is recorded in memory."""
        rec = self._npc_memory(npc_name)
        # Sync the stage to its rapport ceiling FIRST, so a bond is judged from
        # the NPC's true current standing (e.g. rapport 7 means 'ally', ready to
        # be asked to become a lover) even if auto-advance had not yet run.
        self._advance_relationship(npc_name)
        cur = rec.get("stage", "stranger")
        rapport = rec.get("rapport", 0)
        cur_i = self._rel_stage_index(cur)
        # The next stage after the current one.
        if cur_i + 1 >= len(self.RELATIONSHIP_STAGES):
            ui.say(f"You and {npc_name} are already bound as far as such things go.")
            return
        next_key, min_rap, next_label, _tone = self.RELATIONSHIP_STAGES[cur_i + 1]
        # Gate: the next stage must be a commitment stage AND rapport must reach
        # its threshold. (Early rungs auto-advance, so 'bond' is for the deep ones.)
        if next_key not in self._REL_COMMITMENT_STAGES:
            ui.say(f"Your bond with {npc_name} deepens on its own as you grow "
                   f"closer - there is nothing to force here. Keep treating them "
                   f"well.")
            return
        if rapport < min_rap:
            ui.say(f"{npc_name} does not yet see you as more than "
                   f"{self._rel_noun_for(cur)}. A bond as {next_label} would mean "
                   f"more than words - keep walking together a while.")
            return
        # Rapport gate passed: ask the LLM whether THIS NPC would accept, given
        # the relationship so far. Willingness is judged, not guaranteed - a NPC
        # with enough rapport and goodwill says yes; one who is merely tolerant
        # may hesitate or refuse.
        willing = self._judge_bond_willingness(npc_name, next_label)
        if not willing:
            ui.say(f"You speak to {npc_name} of binding yourselves together. "
                   f"They are moved, but not yet - the time is not right. "
                   f"(Their regard for you is not yet deep enough for this.)")
            # A rejected bond stings a little: a small rapport ding.
            self._rapport(npc_name, -1)
            return
        # Accepted: set the stage and record it.
        rec["stage"] = next_key
        self._remember(npc_name, f"bound together as {next_label}")
        self.eng.player.save()
        ui.say(f"{npc_name} takes your hand, and the bond is set. You are "
               f"{next_label} now.")

    def _rel_noun_for(self, stage):
        """A plain noun for a stage key, for narration ('a friend', 'an ally')."""
        for key, _mr, label, _tone in self.RELATIONSHIP_STAGES:
            if key == stage:
                return label
        return "a stranger"

    def _judge_bond_willingness(self, npc_name, next_label):
        """One cheap LLM call: would this NPC accept a bond as {next_label}, given
        the rapport and shared history so far? Returns True/False. Fails safe to
        False on any error (a bond should never be granted by a glitch)."""
        if not self.llm_ready:
            # No LLM: fall back to a generous rapport check so the mechanic still
            # works offline (rapport gate already passed; accept if rapport is
            # comfortably above the threshold).
            rec = self._npc_memory(npc_name)
            return rec.get("rapport", 0) >= 6
        rec = self._npc_memory(npc_name)
        facts = rec.get("facts", [])[-3:]
        history = "; ".join(facts) if facts else "nothing much yet"
        system = (
            "You decide whether an NPC in a dark-fantasy roleplay would accept a "
            "romantic or committed bond (becoming the player's " + next_label +
            ") from the player. Decide from the NPC's regard and shared history. "
            "A NPC who is genuinely warm toward the player, with real shared "
            "history, accepts; a NPC who is merely tolerant, wary, or cold refuses. "
            "Output exactly yes or no - nothing else.")
        user = (f"The NPC {npc_name} is being asked to become the player's "
                f"{next_label}. Their regard for the player: {rec.get('rapport', 0)} "
                f"(on a -10 to +10 scale). Shared history: {history}. "
                f"Do they accept? Answer yes or no.")
        reply = self.llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content": user}],
            max_tokens=5)
        if "error" in reply:
            return False
        answer = (reply.get("content") or "").strip().lower()
        return answer.startswith("y")

    def cmd_talk(self, name=None):
        """Conversational sub-loop. Free - never costs an insight charge.
        Pass a name to pick a specific NPC among several in the room."""
        res = self.eng.talk_to_npc(name)
        if "error" in res:
            ui.warn(res["error"])
            if res.get("choices"):
                ui.warn("  Who do you want to talk to? " + " | ".join(res["choices"]))
            return
        topics = ", ".join(res["knowledge_and_hints"].keys())
        appearance = (self.eng.player.data.get("appearance") or "").strip()
        appearance_line = (f" The person before you is: {appearance}."
                           if appearance else "")
        # Format the hints readably ("Topic: hint") instead of a truncated raw
        # JSON blob - the old [:500] chop silently dropped most of the knowledge
        # for 21/34 NPCs and could emit broken JSON. These are curated, bounded
        # strings, so the full set fits comfortably in a system prompt.
        hints = res["knowledge_and_hints"]
        if hints:
            knowledge_str = " ".join(f"{k}: {v}" for k, v in hints.items())
        else:
            knowledge_str = "none in particular"
        # The player's memory of this NPC (if any): recalled facts + the NPC's
        # regard for them. Lets the NPC reference shared history and color its
        # tone. Empty on a first meeting.
        memory_line = self._memory_sheet_line(res["npc_name"])
        # v0.8.18: the relationship stage colours the tone (stranger -> spouse).
        rel_line = self._rel_sheet_line(res["npc_name"])
        sheet = (f"NPC: {res['npc_name']}. {res['description']} "
                 f"Traits: {', '.join(res['personality_traits'])}. "
                 f"Knowledge: {knowledge_str} "
                 f"Party: {res.get('party', 'You are speaking with a single adventurer.')}"
                 + appearance_line + memory_line + rel_line)
        sys_p = SYSTEM_CONV + "\n" + sheet
        msgs = [{"role": "system", "content": sys_p}]
        ui.warn(f"(conversation with {res['npc_name']} - type your words; 'farewell' to leave)")
        if res.get("shop"):
            ui.warn(f"  {res['npc_name']} has wares for sale - you can trade right "
                    "here: 'shop' to browse, 'buy <item>' / 'sell <item>' to "
                    "purchase (no need to say goodbye first).")
        offer = res.get("quest_offer")
        active = res.get("active_quest")
        if offer:
            tn = self.eng._quest_turn_in_name(offer)
            ui.say(f"  {res['npc_name']} leans in with a task:")
            ui.say(f"    \"{offer.get('title', 'A task')}\" - {offer.get('text', '')}")
            ui.warn(f"    Objective: {self.eng._quest_objective_text(offer.get('objective', {}))} - "
                    + (f"return to {tn}" if tn else "completes on the spot")
                    + ". Answer 'yes' to accept or 'no' to decline.")
        elif active:
            ui.warn(f"  (you are on a quest: '{active.get('title')}' - "
                    f"{active.get('progress')}/{active.get('needed')}; "
                    f"{active.get('turn_in')})")
        if res.get("quest_note"):
            # A 'speak with' quest step just got met by talking to this citizen.
            ui.say("  " + res["quest_note"])
        # In-context greeting: the 'talk' action itself prompts the NPC to open.
        # Ultima-style: open by PLANTING a hook the player will want to follow up
        # on. If the NPC has a hand-written seed, it tells you WHAT to raise (not
        # what to say); otherwise lead with the most important topic and invite
        # the question.
        if res.get("greeting"):
            greet_seed = res["greeting"]
            greet_instr = (
                "(The player approaches you. Open the conversation in character, "
                "in 1-3 sentences. Your opening MUST raise the following, because "
                "it is what the player needs to hear to know you can help - work "
                "it in naturally, do not quote it stiffly, and leave it as an "
                "open thread the player would want to ask you about: "
                + greet_seed + ")")
        else:
            greet_instr = (
                "(The player approaches you. Open the conversation in character, "
                "in 1-3 sentences. Lead with the ONE most important thing you can "
                "help them with - phrase it as an open thread the player would "
                "want to ask you about, so they follow up. Do not list your "
                "knowledge; plant a single hook. Your knowledge: " + topics + ".)")
        msgs.append({"role": "user", "content": greet_instr})
        reply = self.llm.chat(msgs, max_tokens=self.cfg.get("conversation_max_tokens", 200))
        if "error" in reply:
            ui.say(f"  {res['npc_name']} regards you, waiting.")
            msgs.pop()
        else:
            text = (reply.get("content") or "").strip()
            if text:
                msgs.append({"role": "assistant", "content": text})
                ui.say(f"  {res['npc_name']}: {text}")
            else:
                ui.say(f"  {res['npc_name']} regards you, waiting.")
                msgs.pop()
        exchanges = 0
        max_exchanges = self.cfg.get("conversation_max_exchanges", 30)
        # Memory capture: the player's lines + the NPC's replies, and any
        # mechanical facts (a task taken, a potion bought) that happen inline.
        # Distilled into one fact when the conversation ends.
        turns = []
        mech_facts = []
        while exchanges < max_exchanges:
            try:
                line = ui.prompt("  you > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            # Echo the player's words back into the chat window so history
            # doesn't end with "you>" and disappear.
            ui.say(f"  you: {line}")
            _farewell = line.strip().lower().strip(".!?,;: ")
            if _farewell in ("farewell", "bye", "goodbye", "leave", "q", "quit",
                             "exit", "see you", "see ya", "adios", "later"):
                ui.say(f"  You part ways with {res['npc_name']}.")
                break
            # A merchant NPC: 'shop'/'buy'/'sell' transact right here instead of
            # going to the LLM as chatter (no insight, no LLM turn).
            if res.get("shop"):
                w0 = line.split(None, 1)
                head = w0[0].lower().rstrip(".!?")
                if head in ("shop", "browse"):
                    self.cmd_shop()
                    continue
                if head in ("buy", "sell"):
                    before_gold = self.eng.player.data.get("gold", 0)
                    self._cmd_trade(head, w0[1].strip() if len(w0) > 1 else "")
                    # Record a mechanical fact if the trade actually went through.
                    if self.eng.player.data.get("gold", 0) != before_gold:
                        mech_facts.append(
                            f"bought from them" if head == "buy" else "sold to them")
                    continue
            # A pending quest offer is answered mechanically - the engine
            # holds the offer; the LLM only voices the citizen.
            if self.eng.quest_pending():
                low = line.lower().strip().rstrip(".!?")
                if low in ("yes", "y", "accept", "i will", "deal", "agreed"):
                    ui.say("  " + str(self.eng.accept_quest().get("message", "")))
                    mech_facts.append("took their task")
                    self._rapport(res["npc_name"], 1)
                    continue
                if low in ("no", "n", "decline", "refuse", "not now"):
                    ui.say("  " + str(self.eng.decline_quest().get("message", "")))
                    continue
            msgs.append({"role": "user", "content": line})
            reply = self.llm.chat(msgs, max_tokens=self.cfg.get("conversation_max_tokens", 200))
            if "error" in reply:
                ui.warn(f"  (they seem not to hear you: {reply['error']})")
                msgs.pop()
                break
            text = (reply.get("content") or "").strip()
            if not text:
                ui.warn("  (a long, drifting silence...)")
                continue
            msgs.append({"role": "assistant", "content": text})
            ui.say(f"  {res['npc_name']}: {text}")
            turns.append((line, text))
            exchanges += 1
            if "FAREWELL" in text.upper():
                ui.say(f"  You part ways with {res['npc_name']}.")
                break
        # --- End of conversation: leave a mark in the NPC's memory. ---
        self._record_conversation_memory(res["npc_name"], turns, mech_facts)

    def cmd_lore(self, arg=None):
        """Ask the world a question (grounded lore, engine authority). Free -
        never costs an insight charge, like 'talk'. The engine supplies the
        narrative grounding + a sample of the readable ledger; the LLM only
        voices the city's memory from that material and never invents canon."""
        q = (arg or "").strip()
        mat = self.eng.lore_answer(q)
        topics = ", ".join(mat["topics"])
        ledger = ", ".join(
            f"{k}: {', '.join(v)}" for k, v in mat["ledger_sample"].items() if v)
        sheet = ("You are the living memory of Luminaria. Answer the player's "
                 "question in-world, strictly from this material.\n"
                 f"Topics you can speak to: {topics}.\n"
                 f"Readable-ledger sample (what the city's records hold): "
                 f"{ledger or '(none to hand)'}."
                 + (f"\nNarrative grounding: {mat['grounding'][:600]}"
                    if mat.get("grounding") else ""))
        if not self.llm_ready:
            ui.warn("  (The fog is thick - there is no voice to answer. "
                    "The LLM is not configured.)")
            ui.warn("  Topics the world can speak to: " + topics + ".")
            return
        qtext = q if q else "..."
        greeting = ("(The player asks the world: " + qtext + ". Answer in "
                    "character in 1-3 lines, grounded only in the material. "
                    "If the material does not cover it, say the memory is thin "
                    "or the fog has swallowed it - do not invent.)")
        self._roleplay_loop(SYSTEM_LORE, sheet, greeting,
                            "ask the world; 'farewell' to leave", max_turns=6)

    def cmd_quest(self, arg=None):
        """The quest desk. Bare 'quest' reports; accept/decline act on the
        pending offer; abandon gives up the active quest (progress lost,
        Virtue -5 but never downward through 0)."""
        sub = (arg or "").strip().lower().rstrip(".!?")
        if sub in ("", "status"):
            st = self.eng.quest_status()
            if st:
                ui.say(f"Quest: {st['title']} - {st['text']}")
                ui.say(f"  Objective: {st['objective']} "
                       f"({st['progress']}/{st['needed']}) - {st['turn_in']}.")
                if st["done"]:
                    _tn = st.get("turn_in_npc")
                    if _tn:
                        ui.warn(f"  The deed is done - return to {_tn} to "
                                f"complete (it resolves automatically).")
                    else:
                        ui.warn("  The deed is done.")
                # A decision (choice step): show the options + how to decide.
                cur = self.eng._quest_current_step(self.eng._quest_book().get("active") or {})
                if cur and cur.get("choices") and not cur.get("chosen"):
                    opts = " | ".join(str(o.get("option")) for o in cur["choices"])
                    ui.warn(f"  A decision is called for. Your options: {opts}.")
                    ui.warn("  'quest decide <option>' to choose.")
                return
            p = self.eng.quest_pending()
            if p:
                ui.warn(f"An offer awaits from {p.get('giver')}: "
                        f"\"{p.get('title')}\" - {p.get('text')} "
                        f"({p.get('objective')}; {p.get('turn_in')}). "
                        "'quest accept' or 'quest decline'.")
            else:
                ui.warn("No active quest. Talk to a citizen - someone may "
                        "have a task for the Protector.")
            return
        if sub == "accept":
            res = self.eng.accept_quest()
        elif sub in ("decline", "refuse"):
            res = self.eng.decline_quest()
        elif sub == "abandon":
            res = self.eng.abandon_quest()
        elif sub.startswith("decide") or sub.startswith("choose"):
            # Resolve the current decision (choice step): 'quest decide <option>'.
            opt = arg.split(None, 1)[1].strip() if len(arg.split(None, 1)) > 1 else ""
            if not opt:
                ui.warn("Usage: quest decide <option>")
                return
            res = self.eng.resolve_choice(opt)
            if res.get("success"):
                ui.say(f"You choose: {res.get('option')}.")
                if res.get("reaction"):
                    ui.say(f"  {res['reaction']}")
                for eff in res.get("effects", []):
                    ui.say(f"  {eff}")
            else:
                ui.warn(res.get("message", str(res)))
            return
        else:
            ui.warn("Usage: quest | quest accept | quest decline | quest abandon | quest decide <option>")
            return
        (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
        # Abandoning a task is a betrayal: the giver remembers, and their regard
        # for you cools. (Only on a successful abandon, and only if there was a
        # giver to betray.)
        if sub == "abandon" and res.get("success") and res.get("giver"):
            self._rapport(res["giver"], -2)

    def cmd_search(self, arg=None):
        room = self._room()
        corpses = [c for c in self.eng._clear_all_corpses(self._room_id()) if c]
        # An explicit 'search corpse' always goes to the corpse (so it can
        # report 'already searched'); a bare 'search' loots it only while
        # there is something left inside, otherwise it hunts for traps. A room
        # may hold several corpses (one per slain monster) - the engine's
        # search_corpse handles the multi-target loot.
        if corpses and any(self.eng._name_is_corpse(arg, c) for c in corpses) \
                and (arg or any(not c.get("searched") for c in corpses)):
            ui.say(str(self.eng.search_corpse(arg)))
            return
        # Phase 5: on an overworld tile hosting a surface POI, "search" hunts
        # that spot (a one-time find) rather than the dungeon trap-check.
        poi, _tile = self.eng._surface_poi_here()
        if poi:
            ui.say(str(self.eng.search_overworld_poi()))
            return
        # Phase 5: inside an Abandoned Mine, "search" works the face for its
        # mineral drop (a one-time find per room).
        if room.get("theme") == "Mine" and room.get("mine_drop"):
            ui.say(str(self.eng.search_mine_room()))
            return
        if room.get("type") == "Discovery" and room.get("discovery"):
            ui.say(str(self.eng.discovery_search()))
        else:
            ui.say(str(self.eng.search_traps()))
        if self.eng.death_message:
            ui.bad("You have perished - the High Priestess drags your soul back to "
                   "the Temple of Radiance.")
            self._respawn()

    def cmd_disarm(self):
        ui.say(str(self.eng.disarm_trap()))

    def cmd_meditate(self):
        """At a town shrine (the Temple of Radiance), meditate trades 50 Virtue
        for a permanent +1 to a chosen attribute. Dungeon Holy Altars keep their
        own discovery behavior (cure disease + Virtue). The Pilgrim's Shine (a
        mountain shrine POI) grants a one-time +10 Virtue on the first visit,
        then works like a normal shrine thereafter."""
        pos = self.eng.player.data["position"]
        room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
        # Phase 5: the Pilgrim's Shine - a mountain shrine POI on the overworld.
        # First meditation grants a big one-time +10 Virtue; after that it is a
        # normal shrine (trade 50 Virtue for a stat).
        shine = self.eng.pilgrims_shine()
        if shine is not None:
            if shine.get("first_visit"):
                ui.say(shine.get("message", ""))
                return
            # Already used the one-time boost: fall through to the normal shrine
            # (trade virtue for a stat) below.
        # Dungeon altar/discovery rooms keep the old altar behavior.
        if room and room.get("type") == "Discovery":
            self.cmd_discovery("discovery_meditate", "meditate")
            return
        # A shrine room: town Temple has shrine=True; dungeon Shrine rooms have
        # type=="Shrine" (some are negative). Trade virtue for a stat (positive)
        # or offer your soul to the black altar (negative).
        is_shrine_room = room and (room.get("shrine") or room.get("type") == "Shrine")
        if is_shrine_room:
            negative = bool(room.get("shrine_negative"))
            stats = list(self.eng.player.data["stats"].keys())
            if negative:
                ui.warn("The black altar watches you. If your soul is dark enough it may empower you; if it is light, it will curse you. Choose an attribute to offer (or decline).")
            else:
                ui.warn("You may trade 50 Virtue for a permanent +1 to one attribute. Which?")
            for i, s in enumerate(stats, 1):
                ui.say(f"  {i}. {s} ({self.eng.player.data['stats'][s]})")
            try:
                raw = ui.prompt("stat > ").strip().upper()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if raw in ("", "q", "quit", "c", "cancel"):
                ui.warn("You rise from the kneeler, unchanged.")
                return
            if raw.isdigit() and 1 <= int(raw) <= len(stats):
                stat = stats[int(raw) - 1]
            elif raw in stats:
                stat = raw
            else:
                ui.warn("Never mind, then.")
                return
            res = self.eng.meditate("negative_shrine" if negative else "town", stat)
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
            return
        ui.warn("There is no shrine here to meditate at.")

    def cmd_discovery(self, method_name, label):
        method = getattr(self.eng, method_name, None)
        if method is None:
            ui.warn("You can't do that here.")
            return
        ui.say(str(method()))

    def cmd_open(self, name=None):
        """'open' opens the room's container; 'open <direction>' opens a door."""
        if name and self.eng._resolve_direction(name):
            ui.say(self.narrate(str(self.eng.open_door(name))))
        else:
            ui.say(self.narrate(str(self.eng.open_container(name))))

    def cmd_lock(self, arg=None):
        """'lock <direction>' - lock a closed door with a key (v0.3.25)."""
        if arg and self.eng._resolve_direction(arg):
            ui.say(self.narrate(str(self.eng.lock_door(arg))))
        else:
            ui.say(self.narrate("Which door? ('lock north/south/east/west')"))

    def cmd_bash(self, arg=None):
        res = self.eng.bash(arg)
        ui.say(self.narrate(res["text"]))
        if self._room().get("encounter", "None") != "None":
            self._combat(self._room().get("encounter"))
            self.cmd_look()
        else:
            self.cmd_look()

    def cmd_jump(self, arg=None):
        res = self.eng.jump(arg)
        if res.get("moved"):
            self._move(res["direction"])
        else:
            ui.say(self.narrate(res["text"]))
            self.cmd_look()

    def cmd_cross(self, arg=None):
        """'cross <way>' - risk a hazardous crossing with a plain check (no
        insight, no LLM). A success moves the party through; a failure triggers
        the obstacle's consequence (fall / soak / burn)."""
        res = self.eng.cross(arg)
        if res.get("moved"):
            self._move(res["direction"])
        else:
            ui.say(self.narrate(res["text"]))
            self.cmd_look()

    def cmd_use(self, item):
        res = self.eng.use_item(item)
        if isinstance(res, dict):
            # A Crystal Ball (or similar charged divination) needs a target
            # before it resolves - prompt, then apply (spending the charge).
            if res.get("needs_target") and res.get("item"):
                ui.say(res.get("message", ""))
                target = ui.prompt("What do you wish to see? > ").strip()
                res = self.eng.crystal_ball_locate(res["item"], target)
            ui.say(res.get("message", str(res)))
        else:
            ui.say(str(res))
        # An instrument is played, not used - nudge the player to the real verb.
        if res.get("success") is False and (item or "").strip() in E.INSTRUMENTS:
            ui.warn("You don't use it - you play it. (play bagpipes)")

    def cmd_play(self, item):
        res = self.eng.play_instrument(item or "")
        if not res.get("success"):
            ui.warn(res.get("message", str(res)))
            return
        ui.say(self.narrate_instrument(res["text"]))
        if res.get("ambush"):
            self._combat(res["monster"])
            self.cmd_look()
        else:
            self.cmd_look()

    def _enter_poi(self):
        """'enter' - step into the POI on the current overworld tile, then render."""
        res = self.eng.enter_poi()
        if not res.get("success"):
            ui.warn(res.get("message", str(res)))
            self.cmd_look()
            return
        ui.say(self.narrate(res.get("message", "You step inside.")))
        ui.show_room(self.eng, exits_line=self._exits_line())
        monsters = self.eng._encounter_list()
        if monsters:
            self._combat(monsters[0])
            self.cmd_look()

    def _exit_poi(self):
        """'leave' - step back out of the current POI to its overworld anchor."""
        res = self.eng.exit_poi()
        if not res.get("success"):
            ui.warn(res.get("message", str(res)))
            self.cmd_look()
            return
        ui.say(self.narrate(res.get("message", "You step back out.")))
        ui.show_room(self.eng, exits_line=self._exits_line())

    def cmd_read(self, item):
        res = self.eng.read_item(item or "")
        # v0.7.23: a read that finds no carried readable falls back to the
        # room's signpost - 'read' / 'read signpost' / 'study sign' all work
        # when there is a signpost in the room and nothing in the pack to read.
        if isinstance(res, dict) and not res.get("success"):
            pos = self.eng.player.data["position"]
            room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
            if room.get("signpost"):
                res = self.eng.read_signpost()
        if isinstance(res, dict):
            ui.say(res.get("message", str(res)))
        else:
            ui.say(str(res))

    def _reagent_menu(self):
        """Ultima-style casting: the player knows the formula out-of-game.
        We list only the reagents actually carried and ask for a quantity of
        each (Enter = 0). Returns a formula dict, or None if cancelled/empty."""
        inv = self.eng.player.data["inventory"]
        carried = {k: v for k, v in inv.items()
                   if k in E.REAGENT_DATA and v > 0}
        if not carried:
            ui.warn("You carry no reagents to mix. (Reagent Pouch keeps up to 20 of each.)")
            return None
        names = sorted(carried)
        ui.warn("Mixing reagents - enter a quantity for each (Enter = 0, 'q' cancels):")
        for i, n in enumerate(names, 1):
            ui.say(f"  {i}. {n:<22} (have {carried[n]})")
        formula = {}
        for n in names:
            try:
                raw = ui.prompt(f"    {n} [0] > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if raw.lower() in ("q", "quit", "c", "cancel"):
                return None
            if raw == "":
                qty = 0
            else:
                try:
                    qty = int(raw)
                except ValueError:
                    ui.warn(f"    Not a number - using 0 for {n}.")
                    qty = 0
            if qty < 0:
                qty = 0
            if qty > carried[n]:
                ui.warn(f"    You only have {carried[n]} {n} - using {carried[n]}.")
                qty = carried[n]
            if qty > 0:
                formula[n] = qty
        if not formula:
            ui.warn("You mix nothing.")
            return None
        mix = ", ".join(f"{q}x {k}" for k, q in formula.items())
        ui.warn(f"Mixture: {mix}")
        return formula

    def _detect_prose(self, res):
        """Detect Magic: engine decides WHAT registers, the LLM only phrases it."""
        reading = res.get("reading") or "Nothing registers."
        if not self.narrate_on or not self.llm_ready:
            return reading
        ctx = self.eng.get_scene_context()
        auras = res.get("auras") or []
        user = (f"LOCATION: {ctx['room_name']}\n"
                f"SCENE: {ctx['description'][:300]}\n"
                f"PRESENT: {ctx['npc_presence']}\n"
                f"AURAS: {json.dumps(auras)}\n"
                f"ENGINE READING: {reading}")
        text, err = self.llm.narrate(SYSTEM_DETECT, user,
                                    max_tokens=self.cfg.get("detect_max_tokens", 160))
        if err or not text:
            return reading
        self.last_narration = text
        return text

    def _prompt_teleport_coords(self):
        """Prompt for a Teleport destination (x, y, z). Returns (x, y, z) or None."""
        raw = ui.prompt("Where do you know where you're going? (x, y, z) > ").strip()
        if not raw:
            return None
        parts = [p.strip() for p in raw.replace(",", " ").split() if p.strip()]
        try:
            nums = [int(p) for p in parts]
        except ValueError:
            ui.warn("That's not a coordinate - give x, y, z as numbers.")
            return None
        if len(nums) != 3:
            ui.warn("I need exactly three numbers: x, y, z.")
            return None
        return tuple(nums)

    # ---------- batch 4: LLM roleplay sub-loops ----------
    def _roleplay_loop(self, system, sheet, greeting, prompts, max_turns=6,
                       farewell=("farewell", "bye", "leave", "q", "quit", "exit")):
        """Shared roleplay sub-loop (modeled on cmd_talk, stripped of shop/quest).

        The ENGINE has already validated the identity/facts (in `sheet`); the
        LLM only voices the creature/plant. Returns when the player leaves or
        the exchange budget runs out. Falls back to a plain note if no LLM.
        """
        if not self.llm_ready:
            ui.say("  (The magic holds, but there is no voice to answer - "
                   "the LLM is not configured.)")
            return
        msgs = [{"role": "system", "content": system + "\n" + sheet}]
        ui.warn(f"  ({prompts} - 'farewell' to leave)")
        msgs.append({"role": "user", "content": greeting})
        reply = self.llm.chat(msgs, max_tokens=self.cfg.get("conversation_max_tokens", 200))
        if "error" in reply:
            ui.say("  (a silence where a voice should be...)")
            msgs.pop()
        else:
            text = (reply.get("content") or "").strip()
            if text:
                msgs.append({"role": "assistant", "content": text})
                ui.say(f"  {text}")
            else:
                ui.say("  (a silence where a voice should be...)")
                msgs.pop()
        turns = 0
        while turns < max_turns:
            try:
                line = ui.prompt("  you > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            # Echo the player's words back into the chat window.
            ui.say(f"  you: {line}")
            if line.lower() in farewell:
                ui.say("  The presence settles back into stillness.")
                break
            msgs.append({"role": "user", "content": line})
            reply = self.llm.chat(msgs, max_tokens=self.cfg.get("conversation_max_tokens", 200))
            if "error" in reply:
                ui.warn(f"  (it seems not to hear you: {reply['error']})")
                msgs.pop()
                break
            text = (reply.get("content") or "").strip()
            if not text:
                ui.warn("  (a long, drifting silence...)")
                continue
            msgs.append({"role": "assistant", "content": text})
            ui.say(f"  {text}")
            turns += 1
            if "FAREWELL" in text.upper():
                ui.say("  The presence settles back into stillness.")
                break

    def _commune_loop(self, res):
        """Commune with the Dead: 3 yes/no questions answered AS THE CREATURE
        IT WAS. The corpse's identity + the room facts are the guardrail."""
        name = res.get("corpse", "it")
        kind = res.get("kind", "unknown")
        special = ", ".join(res.get("special", [])) or "none"
        sheet = (f"YOU ARE THE DEAD {name.upper()} (kind: {kind}; traits: {special}). "
                 f"You are a corpse in the room and answer ONLY yes or no. "
                 f"Answer AS THE CREATURE YOU WERE - a beast or a simple creature "
                 f"knows little of the wider dungeon; do not grant it knowledge it "
                 f"could not have had. Be truthful. The room facts below are what "
                 f"is really here - trust them:\n"
                 f"  LOCATION: {res.get('room_name')}\n"
                 f"  CONTENTS: {res.get('room_contents')}")
        greeting = ("(The player kneels by your corpse and asks their first "
                    "question. Answer in ONE short line - yes or no, in "
                    "character. You may add a whisper of context, but the "
                    "answer itself is yes or no.)")
        self._roleplay_loop(SYSTEM_COMMUNE, sheet, greeting,
                            "the dead answers - three yes/no questions")

    def _speak_with_animals_loop(self, res):
        """Speak with Animals: the beast answers questions. Its identity + the
        room facts are the guardrail."""
        animal = res.get("animal", "it")
        kind = res.get("kind", "beast")
        special = ", ".join(res.get("special", [])) or "none"
        sheet = (f"YOU ARE THE {animal.upper()} (kind: {kind}; traits: {special}). "
                 f"You are a living beast and answer the player's questions. "
                 f"Answer AS THE ANIMAL YOU ARE - you know the immediate area "
                 f"(what you have seen, smelled, heard) but little of the wider "
                 f"dungeon; do not grant yourself knowledge you could not have "
                 f"had. Be truthful. The room facts below are what is really "
                 f"here - trust them:\n"
                 f"  LOCATION: {res.get('room_name')}\n"
                 f"  CONTENTS: {res.get('room_contents')}")
        greeting = ("(The player speaks to you. Greet them in 1-3 short lines "
                    "in character, then answer whatever they ask. You are a "
                    "beast - keep it simple and true.)")
        self._roleplay_loop(SYSTEM_SPEAK, sheet, greeting,
                            f"the {animal} answers")

    def _speak_with_plants_loop(self, res):
        """Speak with Plants: the plant reveals a page, a lore line, or a
        secret. The ENGINE picks the validated fact (a readable from the
        ledger); the LLM only roleplays the delivery."""
        if not self.llm_ready:
            ui.say("  (The thorns whisper, but no words reach you - the LLM "
                   "is not configured.)")
            return
        key = self.eng._speak_with_plants_reveal()
        if not key:
            ui.say("  The thorns curl and say nothing more. (No secret to give here.)")
            return
        text = (key.get("text") or "").strip()
        kind = key.get("kind", "page")
        label = key.get("name", "a page")
        sheet = (f"YOU ARE THE PLANTS IN THIS ROOM (a wall of thorns). The "
                 f"ENGINE has decided the secret you will reveal - a "
                 f"{kind} the player will learn of. Reveal it in character, in "
                 f"1-3 lines of thorn-whisper, as if the plants are telling "
                 f"the player what it is or where to find it. Do NOT invent "
                 f"new secrets or change the content. The secret:\n"
                 f"  {label}\n  \"{text}\"")
        greeting = ("(The player asks the plants what they know. Reveal the "
                    "secret the engine gave you, in 1-3 lines of "
                    "character - thorn-whisper. Then the player may follow up "
                    "briefly.)")
        self._roleplay_loop(SYSTEM_SPEAK, sheet, greeting,
                            "the plants whisper a secret")

    def _wish_loop(self, res):
        """Wish: the player describes the effect; the LLM gets ALL tools and
        executes the plan as closely as possible. The engine stays authoritative."""
        if not self.llm_ready:
            ui.say("  (The potential blazes and fades - the LLM is not "
                   "configured to grant a wish.)")
            return
        ui.warn("  (Describe what you wish for - the LLM will try to make it "
                "happen with the game's own tools. The engine stays in charge.)")
        try:
            wish = ui.prompt("  your wish > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not wish:
            ui.say("  The potential fades unspent. (The reagents are spent.)")
            return
        ctx = self.eng.get_scene_context()
        p = self.eng.player.data
        user = (f"LOCATION: {ctx['room_name']} ({ctx['description'][:250]})\n"
                f"PRESENT: {ctx['npc_presence']}\n"
                f"CONTENTS: {ctx.get('room_contents', 'nothing of note')}\n"
                f"PLAYER: HP {p['hp']}/{p['max_hp']}, AC {self.eng.calculate_ac()}, "
                f"gold {p['gold']}\n"
                f"THE WISH: {wish}")
        msgs = [{"role": "system", "content": SYSTEM_WISH},
                {"role": "user", "content": user}]
        text, log = self.llm.improvise(msgs, T.SCHEMAS, self.dispatch,
                                       max_steps=self.cfg.get("max_improvise_steps", 5))
        for line in log:
            ui.debug(f"  \u00b7 {line}")
        if text:
            ui.narration(text)
            self.last_narration = text
        else:
            ui.warn("  (The wish strains against the game's rules and comes "
                    "to nothing - the engine holds.)")

    def cmd_cast(self, in_combat=False):
        """Combine reagents into a spell. Returns the engine result dict (or None)."""
        formula = self._reagent_menu()
        if formula is None:
            return None
        res = self.eng.mix_reagents(formula)
        if isinstance(res, dict):
            # Teleport / Locate: the reagents are mixed; now prompt for the
            # coordinate / target, then apply. (Out-of-combat only - mixing
            # these mid-fight just shows the ready state and spends the turn.)
            if not in_combat and res.get("spell") == "Teleport" and res.get("needs_coords"):
                ui.say(res.get("message", ""))
                res = self.eng._teleport_apply(self._prompt_teleport_coords())
            elif not in_combat and res.get("spell") == "Control Weather" and res.get("needs_weather"):
                ui.say(res.get("message", ""))
                choice = ui.prompt("Clear, cloudy, or rainy? > ").strip()
                res = self.eng.set_weather(choice)
            elif not in_combat and res.get("spell") == "Locate Object or Person" and res.get("needs_target"):
                ui.say(res.get("message", ""))
                target = ui.prompt("What do you want to find? > ").strip()
                res = self.eng._locate_apply(target)
            elif not in_combat and res.get("spell") == "Polymorph" and res.get("needs_target"):
                ui.say(res.get("message", ""))
                creature = ui.prompt("What do you wish to become? > ").strip()
                res = self.eng._polymorph_apply(creature)
            elif not in_combat and res.get("spell") == "Telekinesis" and res.get("needs_target"):
                ui.say(res.get("message", ""))
                action = ui.prompt("What do you do? (throw <object> / pull <object>) > ").strip()
                res = self.eng._telekinesis_apply(action)
            elif not in_combat and res.get("spell") == "Commune with the Dead" and res.get("needs_target"):
                ui.say(res.get("message", ""))
                self._commune_loop(res)
                return res
            elif not in_combat and res.get("spell") == "Speak with Animals" and res.get("needs_target"):
                ui.say(res.get("message", ""))
                self._speak_with_animals_loop(res)
                return res
            elif not in_combat and res.get("spell") == "Speak with Plants":
                ui.say(res.get("message", ""))
                self._speak_with_plants_loop(res)
                return res
            elif not in_combat and res.get("spell") == "Wish" and res.get("needs_wish"):
                ui.say(res.get("message", ""))
                self._wish_loop(res)
                return res
            if res.get("spell") == "Detect Magic":
                ui.narration(self._detect_prose(res))
            elif res.get("void_death"):
                # Out-of-bounds Teleport materialization: custom death, respawn,
                # and clear death_message so the redraw tail doesn't double-handle.
                ui.bad(res.get("message", ""))
                self._respawn()
                self.eng.death_message = None
            else:
                ui.say(res.get("message", str(res)))
            return res
        ui.say(str(res))
        return {"success": True, "message": str(res)}

    def cmd_sleep(self):
        res = self.eng.sleep()
        if isinstance(res, dict):
            ui.say(res.get("message", str(res)))
            ok = res.get("success", False)
        else:
            ui.say(str(res))
            ok = True
        if ok:
            self.insight = self.insight_max
            ui.warn(f"You feel renewed. Insight restored ({self.insight}/{self.insight_max}).")
        else:
            ui.warn("You did not truly rest - insight unchanged.")
            # Phase 4: a camp on the open overworld can be found (1-in-6).
            # Spring the encounter the same way a noise-drawn ambush is.
            if res.get("ambush") and res.get("monster"):
                self._combat(res["monster"])
                self.cmd_look()

    def cmd_time(self):
        label = self.eng.time_label()
        if label:
            ui.say(f"It is {label}.")
        else:
            ui.warn("Underground, you have no notion of the hour. Time is "
                    "a rumour the surface tells you.")

    def cmd_doctor(self):
        """Validate + repair the active save set and report what was wrong.
        A clean save says ok; a corrupt/old save lists the issues and what
        was repaired, so a bad save is readable, not a silent brick."""
        res = self.eng.doctor()
        if res["ok"]:
            ui.say("Saves check out - no issues found.")
            return
        ui.warn(f"Saves need attention ({len(res['issues'])} issue(s)):")
        for issue in res["issues"]:
            ui.warn(f"  - {issue}")
        if res["repaired"]:
            ui.say("Repaired:")
            for fix in res["repaired"]:
                ui.say(f"  + {fix}")
        else:
            ui.bad("Nothing could be auto-repaired - inspect the save files.")

    def cmd_mount(self, arg):
        """Mount/dismount/release command for the web UI and terminal."""
        verb = (arg or "").strip().lower()
        mount = self.eng.player.data.get("mount")
        parked_name = self.eng.player.data.get("mount_parked_name")
        parked_at = self.eng.player.data.get("mount_parked_at")
        pos = self.eng.player.data["position"]

        if verb == "release":
            # Permanently release the mount (e.g., before entering marsh)
            if not mount:
                ui.warn("You are not riding anything.")
                return
            self.eng.player.data["mount"] = None
            self.eng.player.data.pop("mount_parked_at", None)
            self.eng.player.data.pop("mount_parked_name", None)
            self.eng.player.save()
            ui.say(f"You release {mount}. It gallops away into the wilds, never to return.")
            return

        if verb == "mount" or verb == "":
            # Try to mount a parked horse
            if mount:
                ui.warn(f"You are already riding {mount}.")
                return
            if not parked_name or not parked_at:
                ui.warn("You have no mount here.")
                return
            if (parked_at.get("x") != pos["x"] or parked_at.get("y") != pos["y"]
                    or parked_at.get("z") != pos["z"]):
                ui.warn("Your mount is not here.")
                return
            self.eng.player.data["mount"] = parked_name
            self.eng.player.data.pop("mount_parked_at", None)
            self.eng.player.data.pop("mount_parked_name", None)
            self.eng.player.save()
            ui.say(f"You mount {parked_name}.")
            return

        if verb == "dismount":
            if not mount:
                ui.warn("You are not riding anything.")
                return
            # Auto-dismount: leave the horse where you are
            self.eng.player.data["mount_parked_at"] = {"x": pos["x"], "y": pos["y"], "z": pos["z"]}
            self.eng.player.data["mount_parked_name"] = mount
            self.eng.player.data["mount"] = None
            self.eng.player.save()
            ui.say(f"You dismount and tie {mount} to a nearby post. It will wait for you.")
            return

        ui.warn("Usage: mount / dismount / release mount")

    # ---- v0.8.x: Hirelings (the party system) ------------------------------
    # Hirelings are hired/released at a town barracks (day-gated - the barracks
    # closes at night). Caller-only: satellites cannot hire (the hireling state
    # lives on the Caller's player.data). Stage 1 roles are listed with a going
    # rate; their job mechanics arrive in later stages.

    # The trades a barracks offers in Stage 1. (role -> going rate, gold.)
    # v0.8.x: the seven hireling roles and their upfront cost (gp). Each role
    # carries a mechanical effect (see data/hirelings.json role_mechanics):
    # passive modifiers (torch-bearer, shield-bearer, thief, hauler) and active
    # combat/rest hooks (soldier, archer, healer). A hireling also skims a % cut
    # of the player's positive gold gains (the cut is in role_mechanics).
    HIRE_ROLES = {
        "torch-bearer": 10,
        "shield-bearer": 20,
        "soldier": 40,  # v0.8.15: 20 -> 40 (balance); keep in sync with data/hirelings.json role_mechanics.soldier.cost
        "thief": 75,
        "hauler": 15,
        "healer": 30,
        "archer": 60,
    }

    def _at_barracks(self):
        """True if the player is standing in a barracks room (and it is open -
        the barracks closes at night). Returns (is_barracks, is_open, room)."""
        pos = self.eng.player.data["position"]
        room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
        if not room:
            return False, False, None
        is_barracks = room.get("name", "").endswith("Barracks")
        if not is_barracks:
            return False, False, room
        # Day-gated: the barracks keeper is on shift during day phases only.
        # Phase 0 = Morning, 1 = Day, 2 = Evening, 3 = Night. Open Morning/Day.
        phase = self.eng.player.data["time"].get("phase", 0)
        is_open = phase in (0, 1)
        return True, is_open, room

    def _hire_cut_pct(self, role):
        """The gold-cut percentage for a hireling role, as a display string
        (e.g. "20%"). Read from the role's mechanic config so the listing and
        the actual skim never drift apart. Returns "" if the role has no cut."""
        cut = self.eng._hireling_mechanic_config(role).get("cut", 0)
        if not cut:
            return ""
        # Cuts are stored as fractions (0.2 -> 20%). Render whole percents
        # without a decimal, halves with one.
        pct = cut * 100
        if abs(pct - round(pct)) < 1e-6:
            return f"{int(round(pct))}%"
        return f"{pct:g}%"

    def cmd_hire(self, arg):
        """'hire <role>' at a barracks - take a hireling into your cause."""
        is_barracks, is_open, room = self._at_barracks()
        if not is_barracks:
            ui.warn("There is no barracks here to hire from. Road-connected towns "
                    "keep a barracks - look for the duty-sergeant.")
            return
        if not is_open:
            ui.warn("The barracks is closed - the duty-sergeant is off duty. "
                    "Gotta sleep sometime. Try again in the morning.")
            return
        role = (arg or "").strip().lower()
        if not role:
            cap = self.eng.hireling_cap()
            current = self.eng.player.data.get("hirelings", [])
            lines = [f"The duty-sergeant lists the trades you can hire "
                     f"(you may keep {cap - len(current)} more, {cap} total):"]
            for r, rate in self.HIRE_ROLES.items():
                cut = self._hire_cut_pct(r)
                cut_txt = f" (keeps {cut}% of the gold you find)" if cut else ""
                lines.append(f"  hire {r} - {rate} gp{cut_txt}")
            for line in lines:
                ui.say(line)
            return
        if role not in self.HIRE_ROLES:
            ui.warn(f"The barracks has no {role}. Trades available: "
                    + ", ".join(self.HIRE_ROLES.keys()))
            return
        rate = self.HIRE_ROLES[role]
        if self.eng.player.data["gold"] < rate:
            ui.warn(f"A {role} wants {rate} gp to fall in with your cause, and "
                    f"you cannot spare the coin.")
            return
        self.eng.player.update_gold(-rate)
        res = self.eng.hire_hireling(role)
        if res.get("success"):
            ui.say(res.get("message", ""))
        else:
            # Refund if the hire failed (e.g. cap reached).
            self.eng.player.update_gold(rate)
            ui.warn(res.get("message", "The hire fell through."))

    def cmd_roster(self, arg):
        """'roster' at a barracks - browse your hirelings and the going rates.
        Works anywhere (not gated to the barracks) so the player can always
        check their payroll."""
        cap = self.eng.hireling_cap()
        current = self.eng.player.data.get("hirelings", [])
        lines = []
        if current:
            lines.append(f"Your hirelings ({len(current)}/{cap}):")
            for h in current:
                posted = h.get("posted_at", "party")
                where = "with you" if posted == "party" else "posted to wait"
                lines.append(f"  {h['name']} - {h['role']} ({where})")
        else:
            lines.append(f"You have no hirelings (you may keep up to {cap}).")
        lines.append("")
        lines.append("Trades you can hire at a barracks:")
        for r, rate in self.HIRE_ROLES.items():
            cut = self._hire_cut_pct(r)
            cut_txt = f" (keeps {cut}% of the gold you find)" if cut else ""
            lines.append(f"  hire {r} - {rate} gp{cut_txt}")
        lines.append("")
        lines.append("Type 'hire <role>' at a barracks to take one on, "
                     "'release <name>' to dismiss, 'roster' to browse again.")
        for line in lines:
            ui.say(line)

    def cmd_release_hireling(self, arg):
        """'release <name>' at a barracks - dismiss a hireling."""
        is_barracks, is_open, room = self._at_barracks()
        if not is_barracks:
            ui.warn("There is no barracks here. Road-connected towns keep one.")
            return
        if not is_open:
            ui.warn("The barracks is closed - the duty-sergeant is off duty.")
            return
        name = (arg or "").strip()
        if not name:
            current = self.eng.player.data.get("hirelings", [])
            if not current:
                ui.warn("You have no hirelings to release.")
                return
            ui.say("Your hirelings: " + ", ".join(h["name"] for h in current))
            ui.say("Usage: release <name>")
            return
        res = self.eng.release_hireling(name)
        if res.get("success"):
            ui.say(res.get("message", ""))
        else:
            ui.warn(res.get("message", "Release failed."))

    def cmd_post_hireling(self, arg):
        """'post <name>' at an inn - leave a hireling to wait here while you
        go. 'post' with no name lists hirelings who can be posted."""
        pos = self.eng.player.data["position"]
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"
        room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
        # v0.8.7 fix: the is_inn flag is only set on PROCEDURAL-town inns;
        # Luminaria's Gilded Flagon is deliberately NOT flagged (it keeps its
        # name-keyed shop). Accept the engine's canonical _is_inn (Gilded
        # Flagon) OR the is_inn flag (procedural inns) so posting works at
        # both. Previously this checked only the flag, so 'post' never worked
        # at the one inn players actually use.
        at_inn = E._is_inn(room_id) or bool(room and room.get("is_inn"))
        if not at_inn:
            ui.warn("You can only post a hireling to wait at an inn.")
            return
        name = (arg or "").strip()
        current = self.eng.player.data.get("hirelings", [])
        if not name:
            if not current:
                ui.warn("You have no hirelings to post.")
                return
            ui.say("Your hirelings: " + ", ".join(h["name"] for h in current))
            ui.say("Usage: post <name>")
            return
        res = self.eng.post_hireling(name, room_id)
        if res.get("success"):
            ui.say(res.get("message", ""))
        else:
            ui.warn(res.get("message", "Could not post that hireling."))

    def cmd_recall_hireling(self, arg):
        """'recall <name>' - call a posted hireling back into the party."""
        name = (arg or "").strip()
        current = self.eng.player.data.get("hirelings", [])
        if not name:
            posted = [h for h in current if h.get("posted_at", "party") != "party"]
            if not posted:
                ui.warn("None of your hirelings are posted elsewhere.")
                return
            ui.say("Posted hirelings: " + ", ".join(h["name"] for h in posted))
            ui.say("Usage: recall <name>")
            return
        res = self.eng.recall_hireling(name)
        if res.get("success"):
            ui.say(res.get("message", ""))
        else:
            ui.warn(res.get("message", "Could not recall that hireling."))

    def cmd_haul(self, arg):
        """v0.7.18: the haul compartment - a second storage provided by owned
        haulers (mule with saddle bags / cart / wagon). 'haul' shows the haul
        status; 'load <item>' moves items from the pack into the haul; 'unload
        <item>' moves them back. The haul is only reachable at z >= 0 (town /
        overworld) - underground the vehicle is parked at the entrance."""
        p = self.eng.player
        verb = (arg or "").strip().lower()
        vehicles = p.data.get("haul_vehicles", [])
        if not vehicles:
            ui.warn("You have no cart, wagon, or pack mule. Buy one at the "
                    "Royal Stables - it will wait for you outside the town gate.")
            return
        # 'haul' / 'haul status' / bare -> show the haul status.
        if not verb or verb in ("haul", "status", "cart", "wagon", "mule"):
            cap = p.get_haul_capacity()
            used = p.get_haul_usage()
            haul = p.data.get("haul", {})
            ui.warn(f"Your haul ({', '.join(vehicles)}): {used}/{cap} slots used.")
            if not p.haul_accessible():
                ui.say("Your vehicle is parked back at the entrance - you can't "
                       "reach it from down here.")
                return
            if not haul:
                ui.say("It's empty. 'load <item>' to move things from your pack.")
                return
            ui.say("Contents: " + ", ".join(f"{q}x {it}" for it, q in haul.items()))
            return
        # 'load <item>' / 'unload <item>'.
        parts = (arg or "").split(None, 1)
        action = parts[0].lower() if parts else ""
        item = parts[1] if len(parts) > 1 else ""
        if action in ("load", "haul", "put", "stash", "store"):
            if not item:
                ui.warn("Load what? (e.g. 'load rope')")
                return
            res = p.load_haul(item)
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
        elif action in ("unload", "take", "get", "retrieve", "fetch"):
            if not item:
                ui.warn("Unload what? (e.g. 'unload rope')")
                return
            res = p.unload_haul(item)
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
        else:
            # Bare 'haul <item>' with no verb -> try to load it.
            res = p.load_haul(arg)
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))

    def cmd_roll(self, arg):
        try:
            if arg.startswith("d"):
                parts = arg[1:].split("+")
                sides = int(parts[0])
                mod = int(parts[1]) if len(parts) > 1 else 0
            else:
                sides, mod = 20, int(arg) if arg else 0
        except ValueError:
            sides, mod = 20, 0
        ui.say(f"You roll 1d{sides}{mod:+d} -> {self.eng.roll_dice(sides, mod)}")

    # ---------- trade ----------
    def _resolve_item(self, wanted, candidates):
        """Fuzzy-match a typed item name against a list of exact names.

        Delegates to the engine's resolver so buying, selling, equipping and
        using all forgive case, plurals, quantities and word order.
        """
        match, ambiguous = E.resolve_item_name(wanted, candidates)
        if ambiguous:
            ui.warn("Did you mean: " + ", ".join(ambiguous) + "?")
        return match

    def cmd_shop(self):
        shop_name, shop_data = self.eng._get_current_shop()
        if not shop_data:
            ui.warn(self.eng.closed_shop_hint()
                    or "There is no merchant here to trade with.")
            return
        api = ui._is_api()
        # Phase 4: a traveling merchant stocks a LIMITED pack - show just those
        # wares (with their ledger prices), not a full shop's inventory.
        if shop_data.get("merchant"):
            self._show_merchant_wares(shop_name, shop_data.get("wares", []))
            return
        inv = self.eng.get_shop_inventory(shop_name, shop_data)
        if api:
            ui.say(f"{shop_name} deals in:  (buy <item> [qty] / sell <item> [qty])")
        elif ui.RICH:
            from rich.markup import escape
            ui.console.print(f"[bold]{escape(shop_name)}[/bold] deals in:  "
                             "(buy <item> \\[qty] / sell <item> \\[qty])")
        else:
            print(f"{shop_name} deals in:  (buy <item> [qty] / sell <item> [qty])")
        for label, items in inv.items():
            if not items:
                continue
            listing = ", ".join(f"{it['item']} ({it['price']}g)" for it in items)
            if api:
                ui.say(f"  {label}: {listing}")
            elif ui.RICH:
                from rich.markup import escape
                ui.console.print(f"  [cyan]{label}:[/cyan] {escape(listing)}")
            else:
                print(f"  {label}: {listing}")

    def _show_merchant_wares(self, shop_name, wares):
        """List a traveling merchant's limited pack (Phase 4) with ledger prices."""
        api = ui._is_api()
        header = f"{shop_name} has limited wares:  (buy <item> [qty] / sell <item> [qty])"
        if api:
            ui.say(header)
        elif ui.RICH:
            from rich.markup import escape
            ui.console.print(f"[bold]{escape(shop_name)}[/bold] has limited wares:  "
                             "(buy <item> \\[qty] / sell <item> \\[qty])")
        else:
            print(f"{shop_name} has limited wares:  (buy <item> [qty] / sell <item> [qty])")
        ledger = getattr(self.eng.world, "ledger", {})
        lines = []
        for name in wares:
            price = E.LEDGER_DATA.get(name)
            price_s = f"{price}g" if price is not None else "?g"
            lines.append(f"{name} ({price_s})")
        listing = ", ".join(lines) if lines else "(nothing - the pack is empty)"
        if api:
            ui.say(f"  wares: {listing}")
        elif ui.RICH:
            from rich.markup import escape
            ui.console.print(f"  [cyan]wares:[/cyan] {escape(listing)}")
        else:
            print(f"  wares: {listing}")

    def _cmd_trade(self, action, arg):
        shop_name, shop_data = self.eng._get_current_shop()
        if not shop_data:
            ui.warn(self.eng.closed_shop_hint()
                    or "There is no merchant here to trade with.")
            return
        if not arg:
            if action == "buy":
                self.cmd_shop()
            else:
                ui.warn("Sell what? Usage: sell <item> [qty]")
            return
        if action == "buy":
            candidates = []
            inv = self.eng.get_shop_inventory(shop_name, shop_data)
            for items in inv.values():
                candidates.extend(it["item"] for it in items)
        else:
            candidates = list(self.eng.player.data["inventory"].keys())
        item_arg, qty = arg, 1
        first, _, rest = arg.partition(" ")
        if first.isdigit() and rest:            # "buy 2 sling"
            item_arg, qty = rest, int(first)
        else:
            parts = arg.rsplit(None, 1)         # "buy sling 2"
            if len(parts) == 2 and parts[1].isdigit():
                item_arg, qty = parts[0], int(parts[1])
        item = self._resolve_item(item_arg, candidates)
        if not item:
            ui.bad(f"No match for '{item_arg}' here. Type 'shop' to see wares.")
            return
        res = self.eng.trade_item(item, action, qty)
        msg = res.get("message") or str(res)
        (ui.say if res.get("success") else ui.bad)(msg)
        if action == "buy" and res.get("success") and shop_name == "The Gilded Flagon Inn":
            self._offer_tip(res.get("cost", 0))

    def _offer_tip(self, cost=0):
        """The Flagon asks for a tip on top of the purchase. Option A: the tip
        is judged against what you just spent. Tip MORE than the cost and the
        barmaid smiles (virtue, once per sleep); tip exactly the cost (or less)
        and it is just a regular transaction - no smile, no virtue, and (since
        v0.7.27) no message at all: the gold is spent and the transaction is
        complete, so a short tip fails silently."""
        gold = self.eng.player.data["gold"]
        try:
            raw = ui.prompt(f"  Add a tip? (gold: {gold}, your meal cost {cost}; "
                            f"Enter = no tip) > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not raw:
            return
        if not raw.isdigit():
            ui.warn("The barmaid counts imaginary coins and shrugs - no tip taken.")
            return
        tip = int(raw)
        if tip <= 0:
            return
        if tip > gold:
            ui.bad("You reach for coin you do not have. The barmaid's eye narrows - "
                   "no tip thrown in.")
            return
        self.eng.player.update_gold(-tip)
        # Option A: virtue only for tipping MORE than the purchase cost.
        # A short tip (v0.7.27) is simply a completed transaction - the gold
        # is already spent, so it says nothing at all. No "fair trade" line:
        # a lowball tip fails silently.
        if tip > cost and self.eng.tip_virtue():
            ui.say(f"You slide {tip} gold across the bar - more than the meal was "
                   f"worth. The barmaid smiles. (Virtue +1)")
        elif tip > cost:
            ui.say(f"You slide {tip} gold across the bar. Heaven is generous, "
                   "but not twice in one day.")

    # ---------- main loop ----------
    MOVE_VERBS = ("n", "s", "e", "w", "u", "d",
                  "north", "south", "east", "west", "up", "down")
    # Commands that leave the screen alone: conversation and merchant
    # browsing keep their transcripts visible instead of being pushed away
    # by a room/HUD repaint.
    QUIET_CMDS = ("save", "help", "?", "roll", "narrate",
                  "talk", "shop", "browse", "bash", "jump", "cross",
                  "doctor", "lore", "appearance", "set", "map")
    HELP = (
        "FREE COMMANDS (no insight cost):\n"
        "  move      n / s / e / w / u / d   (north, south, east, west, up, down)\n"
        "  look      describe the room again\n"
        "  talk      free-flowing conversation with an NPC here (talk <name> to\n"
        "            pick one of several; exit: q)\n"
        "  bond      deepen a relationship to its next committed stage (lover /\n"
        "            partner / spouse). Earned, not automatic: needs real rapport\n"
        "            and the NPC's willingness. (bond <name>)\n"
        "  confer    report your deeds to Lord Raika at the Castle (capped +3, once per sleep)\n"
        "  quest     your current task: quest | quest accept | quest decline |\n"
        "            quest abandon (citizens offer quests to you in 'talk';\n"
        "             completing one is +5 Virtue - abandoning costs -5,\n"
        "             never below 0; one quest at a time)\n"
        "  inv       inventory | equip <item> | unequip <item>\n"
        "            (names are forgiving: case, plurals and half a name are\n"
        "             enough - 'equip torch' finds 'Torches (6)')\n"
        "  discard   discard <item> [qty] - throw it away for good\n"
        "            (drop / throw work too; a stack asks 'How many?',\n"
        "             default the lot - and it empties any worn slot;\n"
        "             what you drop lies here a few moves before it fades)\n"
        "  get       get <item> - pick a dropped item back up (take / grab)\n"
        "  search    hunt for traps/hidden things - costs an hour, and a\n"
        "              fumble can set the trap off under your own fingers\n"
        "            (search [corpse] - rifle the corpse a slain monster left;\n"
        "             its spoils wait inside until you take them)\n"
        "  disarm    disarm a trap you found\n"
        "  open      open [name] - door, gate, container, corpse\n"
        "  bash      bash [way] - smash a locked chest, a locked door, a\n"
        "            cave-in or a portcullis open (STR check). It is NOISY:\n"
        "            a 1-in-6 chance of drawing an ambush\n"
        "  jump      jump <way> - leap a broken floor (DEX check)\n"
        "  cross     cross <way> - RISK a hazardous crossing (rope bridge,\n"
        "            narrow beam, flooded passage...) with a plain check. No\n"
        "            insight, no LLM - just nerve. Fail and you may fall\n"
        "  attack    attack / fight - engage the monster in this room\n"
        "            (combat auto-starts when you walk into one anyway)\n"
        "  pray      pray / meditate at a shrine\n"
        "  shop      browse a merchant's wares (shop rooms, or a vendor you\n"
        "            'talk' to - e.g. Slippery Pete in the Market District)\n"
        "  buy       buy <item> [qty] | sell <item> [qty] - CHA helps selling\n"
        "            (you can shop/buy/sell right inside a 'talk' too)\n"
        "  use       use <item>  ('eat' and 'consume' work for food)\n"
        "  read      read <item> - look a page/scrap/book over ('study'/'peruse'\n"
        "            work too). Not consumed - the formula is yours to keep in your\n"
        "            own head. Bare 'read' lists what you carry.\n"
        "  cast      mix reagents into a spell (menu of what you carry; cast in combat too)\n"
        "  sleep     bedroll (dungeon) or the inn - restores insight & HP, costs Satiety\n"
        "            (inn: wakes you the next Morning; bedroll: two phases pass)\n"
        "  time      what day is it, and what hour? (no notion of time below)\n"
        "  roll      roll [dN+M] - ad-hoc die roll\n"
        "  status    full character panel\n"
        "  appearance  how you present yourself to the city (bare to view,\n"
        "            'set appearance <text>' to change). NPCs see this when you\n"
        "            talk - as basic or detailed as you like\n"
        "  narrate   toggle LLM prose | save | help | quit\n"
        "  reset     abandon this run & reset the world to defaults (asks first)\n"
        "\n"
        "INSIGHT (WIS-based, spent on unorthodox problem-solving):\n"
        "  improvise / i [what you try]   - asks the GM to resolve anything else\n"
        "            (bare 'improvise'/'i' asks 'What do you want to do?')\n"
        "  Singleplayer: anything the parser doesn't recognise offers a menu -\n"
        "  (I)mprovise (then 'What do you want to do?') or (H)elp for commands.\n"
        "  Multiplayer: anything the parser doesn't recognise is passed to the\n"
        "  shared feed as chat (the players talking to each other).\n"
        "\n"
        "COMBAT (auto-starts when a monster blocks your way):\n"
        "  attack (or Enter)  swing your equipped weapon\n"
        "  flee               disengage back the way you came\n"
        "  parley <attempt>   roleplay your way out - talk / bargain / bribe\n"
        "                     <N> / intimidate / charm / hide (costs 1 insight;\n"
        "                     the engine rolls CHA - or DEX to hide - vs the\n"
        "                     monster; a stand-down leaves no corpse or loot).\n"
        "                     Any unrecognised words in combat are offered as a\n"
        "                     parley. A failed parley gives the monster a free\n"
        "                     blow. Intelligent monsters are far easier to talk\n"
        "                     to than mindless beasts or the undead.\n"
        "  use <item>         drink/eat one, costs your turn\n"
        "  cast (or mix)      combine reagents via the quantity menu - costs your turn\n"
        "  inv / status       free look at your kit mid-fight"
        "\n"
        "MULTIPLAYER (Caller + satellites; the Caller drives where the party goes):\n"
        "  sat        the party roster (who's ready, HP, down)\n"
        "  lockin     lockin <slot> <fight|pass> - a satellite's COMBAT action\n"
        "  sataction  sataction <slot> <what to do> - a satellite's freeform action\n"
        "             (a satellite is a FULL player: it acts with its OWN inventory,\n"
        "             stats and gold; it cannot move the party; the Caller's command\n"
        "             resolves first, so conflicts resolve in the Caller's favor)\n"
        "  revive     revive <slot> - raise a down satellite (at the Temple, no cost)\n"
        "  transfer   transfer <slot> <item|gold> [qty] [to|from]\n"
    )

    def process_command(self, raw):
        """Dispatch one command line, then redraw the room + HUD.

        Returns {'quit': bool}. This is the Phase 1 seam: the REPL run() loop
        and the web API (api.py) both drive the game through this single method,
        so behaviour is identical and the save format is untouched.
        """
        self.eng.death_message = None
        parts = raw.split(None, 1)
        verb = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else None

        if verb in ("quit", "q", "exit"):
            self.eng.player.save()
            self.eng.world.save()
            ui.say("Farewell.")
            return {"quit": True}
        elif verb in ("save",):
            self.eng.player.save()
            self.eng.world.save()
            ui.say("Saved.")
        elif verb in ("reset", "abandon"):
            self.cmd_reset()
        elif verb in ("help", "?"):
            ui.warn(self.HELP)
        elif verb in ("n", "north"):
            self._move("North")
        elif verb in ("s", "south"):
            self._move("South")
        elif verb in ("e", "east"):
            self._move("East")
        elif verb in ("w", "west"):
            self._move("West")
        elif verb in ("u", "up"):
            self._move("Up")
        elif verb in ("d", "down"):
            self._move("Down")
        elif verb in ("in",):
            self._move("In")
        elif verb in ("out",):
            self._move("Out")
        elif verb in ("enter", "inside", "go in"):
            self._enter_poi()
        elif verb in ("leave", "go out"):
            self._exit_poi()
        elif verb == "look":
            # v0.7.18: 'look' now NARRATES the scene through the LLM (a vivid
            # re-description of where you are), instead of a silent mechanical
            # re-show that the web UI hides in Standard view. The mechanical
            # room dump still paints via the redraw tail (debug view); the
            # narration is the visible output.
            self._narrate_look()
        elif verb == "appearance":
            self.cmd_appearance(arg)
        elif verb == "set":
            # 'set appearance <text>' - the remainder after 'set' is
            # 'appearance <text>'; cmd_appearance(via_set=True) strips the word
            # and nudges on anything else.
            self.cmd_appearance(arg, via_set=True)
        elif verb in ("inv", "inventory"):
            self.cmd_inventory()
        elif verb == "equip":
            self.cmd_equip(arg or "")
        elif verb == "unequip":
            self.cmd_unequip(arg or "")
        elif verb in ("discard", "drop", "throw"):
            self.cmd_discard(arg or "")
        elif verb in ("get", "take", "grab"):
            self.cmd_get(arg or "")
        elif verb == "talk":
            self.cmd_talk(arg or "")
        elif verb in ("bond", "court", "woo"):
            # v0.8.18: deliberately deepen a relationship to its next commitment
            # stage (lover / partner / spouse), gated on rapport + willingness.
            self.cmd_bond(arg or "")
        elif verb == "alms":
            res = self.eng.alms(arg)
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
            # A successful gift is a kind act the beggar remembers: record it and
            # warm their regard. (The engine gates alms to the beggar's room, so
            # the recipient is always Aelric.)
            if res.get("success"):
                self._remember("Aelric the Beggar",
                               f"gave alms ({res.get('amount', arg)} gold)")
                self._rapport("Aelric the Beggar", 1)
        elif verb == "confess":
            res = self.eng.confess()
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
        elif verb == "confer":
            res = self.eng.confer()
            (ui.say if res.get("success") else ui.warn)(res.get("message", str(res)))
        elif verb == "quest":
            self.cmd_quest(arg)
        elif verb == "lore":
            self.cmd_lore(arg)
        # ---- multiplayer: satellites (Caller-only verbs) ----
        elif verb in ("sat", "satellites", "party"):
            self._cmd_sat(arg)
        elif verb in ("lockin", "lock"):
            self._cmd_lockin(arg)
        elif verb in ("revive", "raise"):
            self._cmd_revive(arg)
        elif verb in ("transfer", "give", "hand"):
            self._cmd_transfer(arg)
        elif verb in ("sataction",):
            self._cmd_sat_action(arg)
        elif verb in ("a", "pass"):
            # Waiting spends a beat: 1 satiety, which (update_satiety couples
            # satiety to the clock) also advances the world clock one tick - so
            # perishables, the disease/wet/poison arcs, torch fuel and timed
            # buffs all advance. Previously this was a pure no-op: text only,
            # no clock, no hunger.
            self.eng.player.update_satiety(-1)
            ui.say("You hold fast and let the moment pass.")
        elif verb == "search":
            self.cmd_search(arg)
        elif verb == "disarm":
            self.cmd_disarm()
        elif verb in ("attack", "fight"):
            # Web hotspot chip: engage the monster occupying this room
            # (combat otherwise auto-starts on entry; this covers reloads
            # or returns where the beast is still standing its ground).
            # A named chip ('attack <label>') engages THAT monster; a bare
            # 'attack' falls back to the first one.
            monsters = self.eng._encounter_list()
            if not monsters:
                ui.warn("There is nothing here to fight.")
            else:
                target = (arg or "").strip()
                chosen = monsters[0]
                if target:
                    tl = target.lower()
                    exact = [m for m in monsters if m.lower() == tl]
                    if exact:
                        chosen = exact[0]
                    else:
                        partial = [m for m in monsters
                                   if tl in m.lower() or m.lower() in tl]
                        if len(partial) == 1:
                            chosen = partial[0]
                self._combat(chosen)
        elif verb in ("drink", "sip"):
            self.cmd_discovery("discovery_drink", "drink")
        elif verb in ("meditate", "pray"):
            self.cmd_meditate()
        elif verb in ("wade", "swim", "bathe"):
            self.cmd_discovery("discovery_wade", "wade")
        elif verb == "enter":
            self.cmd_discovery("discovery_enter", "enter")
        elif verb == "open":
            self.cmd_open(arg)
        elif verb == "lock":
            self.cmd_lock(arg)
        elif verb in ("use", "eat", "consume"):
            self.cmd_use(arg or "")
        elif verb in ("play",):
            self.cmd_play(arg or "")
        elif verb in ("read", "study", "peruse", "examine", "inspect"):
            self.cmd_read(arg or "")
        elif verb in ("cast", "mix", "m"):
            self.cmd_cast()
        elif verb == "sleep":
            self.cmd_sleep()
        elif verb == "doctor":
            self.cmd_doctor()
        elif verb == "time":
            self.cmd_time()
        elif verb in ("shop", "browse"):
            self.cmd_shop()
        elif verb == "buy":
            self._cmd_trade("buy", arg)
        elif verb == "sell":
            self._cmd_trade("sell", arg)
        elif verb in ("mount", "dismount", "leave mount", "release mount"):
            self.cmd_mount(arg)
        elif verb == "hire":
            self.cmd_hire(arg)
        elif verb == "roster":
            self.cmd_roster(arg)
        elif verb == "post":
            self.cmd_post_hireling(arg)
        elif verb == "recall":
            self.cmd_recall_hireling(arg)
        elif verb in ("release", "dismiss"):
            # 'release <name>' dismisses a hireling; 'release mount' is handled
            # above. A bare 'release' with a hireling name releases the hireling.
            self.cmd_release_hireling(arg)
        elif verb in ("haul", "load", "unload", "stash", "cart", "wagon"):
            self.cmd_haul(arg)
        elif verb == "roll":
            self.cmd_roll(arg or "")
        elif verb == "map":
            self.cmd_map(arg)
        elif verb == "improvise" or verb == "i":
            # Both bare 'improvise' and 'improvise <direction>' prompt the
            # player for the action; the direction (if given) is a hint to the
            # LLM, not the action itself.
            self.improvise(arg, confirm=False)
        elif verb == "narrate":
            self.narrate_on = not self.narrate_on
            ui.warn(f"LLM narration {'ON' if self.narrate_on else 'OFF'}.")
        elif verb == "status":
            pass  # the redraw tail below paints the room + HUD
        elif verb in ("bash",):
            self.cmd_bash(arg)
        elif verb in ("jump", "leap", "hop"):
            self.cmd_jump(arg)
        elif verb in ("cross", "traverse", "brave"):
            self.cmd_cross(arg)
        else:
            # parser miss -> mode-aware: multi passes it as chat; single
            # offers the (I)mprovise / (H)elp menu (no improvise offer in multi).
            self._unrecognized(raw)

        # v0.3.13: resolve the party's queued satellite actions AFTER the
        # Caller's command (the Caller resolves first, so conflicts resolve in
        # the Caller's favor). Combat drains lock-in in _combat instead, so
        # this only runs on non-combat turns.
        if verb not in ("attack", "fight"):
            self.sat_resolve_actions()

        # --- redraw tail: room + HUD after every action, so state-changing
        # commands (equip, use, buy, sleep...) never leave a stale screen.
        for msg in self.eng.take_food_msgs():
            ui.warn(msg)
        done = self.eng.check_quest_completion()
        if done:
            ui.say(done["message"])
            # A completed quest is the biggest relationship moment: the giver
            # remembers the deed, and their regard for you rises.
            giver = done.get("giver")
            if giver:
                self._remember(giver,
                               f"completed their task '{done.get('title', '')}'")
                self._rapport(giver, 2)
        if verb in self.MOVE_VERBS:
            # _move already painted the room panel (with narration)
            if self.should_improvise() and self.insight > 0 and self.llm_ready:
                ui.warn(self._obstacle_hint())
            ui.show(self.eng, insight=self.insight, insight_max=self.insight_max)
            self._maybe_show_map()
        elif verb not in self.QUIET_CMDS:
            self.cmd_look()
            ui.show(self.eng, insight=self.insight, insight_max=self.insight_max)
            self._maybe_show_map()
        return {"quit": False}

    # ---- optional minimap (v0.8.8) ----
    def _map_radius(self, wide=False):
        """Terminal map radius: 4 by default, 8 for map-wide. A
        3-digit chamber number widens the room boxes; shrink to 3 so the
        render still fits an 80-column terminal."""
        radius = 8 if wide else 4
        pos = self.eng.player.data["position"]
        room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
        num = MM._chamber_number(room.get("name", ""))
        if num is not None and num >= 100 and radius > 3:
            radius = 3
        return radius

    def _draw_map(self, wide=False):
        ui.say(MM.render_ascii(
            MM.build_map_window(self.eng, radius=self._map_radius(wide))))

    def cmd_map(self, arg=None):
        """map - the optional fog-of-war minimap. Bare: show once.
        map on / map off: toggle the always-on display (persisted with
        the character; OFF by default). map wide: a one-off wider view.
        Only visited rooms are ever shown - the payload is built
        engine-side from the seen registry."""
        a = (arg or "").strip().lower()
        p = self.eng.player.data
        if a in ("on", "1", "true"):
            p["minimap_on"] = True
            self.eng.player.save()
            ui.say("Minimap ON - it will be drawn after every move. Type map off to hide it.")
        elif a in ("off", "0", "false"):
            p["minimap_on"] = False
            self.eng.player.save()
            ui.say("Minimap OFF.")
            return
        self._draw_map(wide=(a == "wide"))

    def _maybe_show_map(self):
        """Always-on terminal minimap: drawn after the redraw tail when
        the player has it toggled on (off by default)."""
        if self.eng.player.data.get("minimap_on"):
            self._draw_map()

    def _minimap_payload(self):
        """The fog-of-war window for the web minimap (v0.8.8). Guarded:
        a minimap failure must never take the whole snapshot down (the
        poll path would loop the browser on a 500)."""
        try:
            return MM.build_map_window(self.eng)
        except Exception:
            return None

    def _pack_view(self, p):
        """A full, JSON-serialisable view of ONE player's pack (HP, fullness,
        scores, AC, gold, virtue, equipped, inventory). Used for the per-role
        `packs` map so every browser renders ITS OWN pack - the Caller sees
        the Caller's, a satellite sees its own - not a party-wide roster."""
        d = p.data
        inv = d["inventory"]
        return {
            "hp": d["hp"], "max_hp": d["max_hp"],
            "satiety": d["satiety"], "max_satiety": d["max_satiety"],
            "gold": d["gold"], "virtue": d["virtue"],
            "ac": self.eng.calculate_ac(p),
            "stats": dict(d["stats"]),
            "status_effects": list(d["status_effects"]),
            "disease_progress": list(self.eng._disease_progress()),
            "equipped": dict(d["equipped"]),
            "position": dict(d["position"]),
            "floor": "Town" if d["position"]["z"] == 0 else f"Depth {abs(d['position']['z'])}",
            "inventory": [{"name": n, "qty": q} for n, q in sorted(inv.items())],
            "inv_usage": p.get_inventory_usage(inv), "inv_cap": p.get_inventory_capacity(inv),
            "mount": d.get("mount"),  # Current mount name or None
            # v0.8.x: hirelings (the party). Only the Caller's pack carries them
            # (satellites cannot hire); a satellite's pack shows an empty list.
            "hirelings": [{"name": h["name"], "role": h["role"],
                           "gender": h.get("gender"), "age": h.get("age"),
                           "appearance": h.get("appearance", "")}
                          for h in d.get("hirelings", [])],
            "hireling_cap": self.eng.hireling_cap(p),
            # v0.7.18: the haul (a second storage compartment from owned haulers).
            "haul_vehicles": list(d.get("haul_vehicles", [])),
            "haul": [{"name": n, "qty": q} for n, q in sorted(d.get("haul", {}).items())],
            "haul_usage": p.get_haul_usage(), "haul_cap": p.get_haul_capacity(),
            "haul_accessible": p.haul_accessible(),
        }

    def _actions_map(self, room, room_id, exits, hotspots):
        """The web ACTIONS panel: a flat map of action-key -> command string.

        A button lights iff its key is present here; clicking it fires the
        exact command. The obstacle button is the one that RELABELS itself:
        its command carries the verb the engine actually resolves for the
        obstacle in that way (jump / bash / improvise), so the panel never
        hardcodes "Bash". The terminal path never calls this.
        """
        acts = {}
        # --- MOVE: a direction lights if the room has a walkable edge that
        # way (open exit, door, obstacle, or stairs). The compass button
        # sends the direction; the engine handles the rest (a closed door or
        # obstacle answers with a hint, an open exit walks).
        for d in ("North", "South", "East", "West", "Up", "Down"):
            if any(x["dir"] == d for x in exits):
                acts["move_" + d.lower()] = d.lower()
        # --- MOUNT (v0.4.8): mount/dismount buttons. Mount lights if you
        # have a mount parked at this tile; dismount lights if you are riding.
        mount = self.eng.player.data.get("mount")
        parked_name = self.eng.player.data.get("mount_parked_name")
        parked_at = self.eng.player.data.get("mount_parked_at")
        pos = self.eng.player.data["position"]
        if parked_name and parked_at and not mount:
            if (parked_at.get("x") == pos["x"] and parked_at.get("y") == pos["y"]
                    and parked_at.get("z") == pos["z"]):
                acts["mount"] = "mount"
        if mount:
            acts["dismount"] = "dismount"
        # --- POI TRANSITIONS: entering / leaving a point of interest. These
        # are not cardinal moves, so the compass never lights them; without a
        # button a web player would never discover them. "Out" leaves the POI
        # you are standing inside; "Enter" steps into the POI on this tile.
        if self.eng.world.active_poi:
            acts["poi_leave"] = "leave"
        if room.get("poi_ref"):
            acts["poi_enter"] = "enter"
        # --- NAMED NON-CARDINAL EXITS (the town gate's "Out" / the overworld
        # gate tile's "In"). Like the POI transitions these are real exits that
        # the compass cannot draw, so they get their own button or the player
        # would never know the way through exists.
        for d in ("Out", "In"):
            if any(x["dir"] == d for x in exits):
                acts["exit_" + d.lower()] = d.lower()
        # --- WORLD: always available.
        acts["look"] = "look"
        acts["wait"] = "a"
        acts["sleep"] = "sleep"
        acts["time"] = "time"
        # --- INTERACT ---
        # Search is a STANDING action (like look/wait): always available, even
        # when it turns up nothing but dust. The engine resolves whatever is
        # here - loot, corpses, surface-POI spots, mine faces, discoveries -
        # and falls back to a trap sweep with graceful "nothing found" prose.
        # (It used to light only for loot/corpses, so the button stayed grey in
        # rooms search was meaningful in - the oversight this closes.)
        acts["search"] = "search"
        # Open: a closed door opens freely. A LOCKED door wants a key, a
        # lockpick, or muscle - so it gets a Bash button instead (the engine's
        # bash() smashes locked doors for a STR check, no insight cost).
        doors = room.get("doors", {})
        if doors:
            closed_dirs = [d for d in sorted(doors)
                           if (doors[d] or {}).get("state") == "closed"]
            locked_dirs = [d for d in sorted(doors)
                           if (doors[d] or {}).get("state") == "locked"]
            if closed_dirs:
                acts["open"] = "open " + closed_dirs[0].lower()
            if locked_dirs and not (E._is_inn(room_id) or E._is_backrooms(room_id)):
                acts["bash"] = "bash " + locked_dirs[0].lower()
        # Bash is UNIVERSAL (like Search): the button is always lit. A locked
        # door above wins with a directed 'bash <way>'; everywhere else the
        # button fires a bare 'bash' and the engine aims it at the room's
        # container (bash the crate!) or answers "Bash what?" - so a web
        # player can always smash a locked crate without typing the verb.
        # The inn is off-limits to bashing (the owner's economy), so the
        # button is not even offered there - no point lighting a button that
        # can only refuse.
        if not (E._is_inn(room_id) or E._is_backrooms(room_id)):
            acts.setdefault("bash", "bash")
        # Disarm: a trap the player has spotted but not yet defused - either a
        # room trap or a chest-borne trap (v0.8.15).
        _chest = room.get("chest") or {}
        _chest_trapped = (bool(_chest.get("trap_type"))
                          and not room.get("chest_disarmed"))
        if ((room.get("trap") and room.get("trap_spotted") and not room.get("disarmed"))
                or (_chest_trapped and room.get("chest_trap_spotted"))):
            acts["disarm"] = "disarm"
        # v0.7.23: Read Signpost - lights iff the room has a signpost. Pure
        # information, but it is usually the most actionable thing here.
        if room.get("signpost"):
            acts["read_signpost"] = "read signpost"
        # Obstacle: the button that RELABELS. One button per obstacle way,
        # each carrying the verb the engine resolves for THAT obstacle
        # (jump / bash / improvise) so the label is always the real action.
        obstacles = room.get("obstacles", {})
        for d in sorted(obstacles):
            name = obstacles[d].get("name", "obstacle")
            verb = "jump" if name in E.GameEngine.GAP_OBSTACLES else (
                "bash" if name in E.GameEngine.BASH_OBSTACLES else "improvise")
            acts["obstacle_" + d.lower()] = verb + " " + d.lower()
        # --- COMBAT: a live monster in the room.
        if any(h["type"] == "monster" for h in hotspots):
            acts["attack"] = "attack"
        # --- MAGIC: casting is always on the table.
        acts["cast"] = "cast"
        # --- TRADE: a merchant is present and open for business. "shop"
        # lists the wares; "buy"/"sell" take an item (the web shell prompts
        # for it, the way the alms button does), so they light with the shop.
        _shop_name, _shop_data = self.eng._get_current_shop()
        if _shop_data:
            acts["browse"] = "shop"
            acts["buy"] = "buy"
            acts["sell"] = "sell"
        # --- HIRE: a barracks is present and open (day phases). "hire" lists /
        # takes a role; "release" dismisses a hireling. Caller-only (the engine
        # holds the hireling state on the Caller).
        _is_barracks, _barracks_open, _ = self._at_barracks()
        if _is_barracks and _barracks_open:
            acts["hire"] = "hire"
            acts["roster"] = "roster"
            if self.eng.player.data.get("hirelings"):
                acts["release_hireling"] = "release"
        # v0.8.x: post a hireling to wait at an inn; recall a posted hireling
        # from anywhere. v0.8.7 fix: accept the engine's canonical _is_inn
        # (Gilded Flagon) OR the is_inn flag (procedural inns) - the flag is
        # never set at Luminaria's inn, so the button never appeared there.
        _pos = self.eng.player.data["position"]
        _room_id = f"{_pos['x']}_{_pos['y']}_{_pos['z']}"
        _room = self.eng.world.get_room(_pos["x"], _pos["y"], _pos["z"])
        _at_inn = E._is_inn(_room_id) or bool(_room and _room.get("is_inn"))
        if _at_inn and self.eng.player.data.get("hirelings"):
            acts["post_hireling"] = "post"
        if any(h.get("posted_at", "party") != "party"
               for h in self.eng.player.data.get("hirelings", [])):
            acts["recall_hireling"] = "recall"
        # --- QUEST: the desk (bare 'quest') is always on the table; accept /
        # decline act on a pending offer; abandon gives up the active quest.
        acts["quest_report"] = "quest"
        if self.eng.quest_pending():
            acts["quest_accept"] = "quest accept"
            acts["quest_decline"] = "quest decline"
        if self.eng.quest_status():
            acts["quest_abandon"] = "quest abandon"
        # --- VIRTUE: each deed lights only in its own room.
        if room_id == E.VIRTUE_DATA.get("confer_room", "0_2_0"):
            acts["confer"] = "confer"
        if room.get("shrine") or room.get("type") == "Shrine":
            acts["confess"] = "confess"
        if room_id == E.VIRTUE_DATA.get("beggar_room", "-1_0_0"):
            acts["alms"] = "alms"
        # --- BOND: light when an NPC here is at a rapport deep enough that a
        # commitment (lover/partner/spouse) is even possible. The cmd names that
        # NPC so 'bond' acts on them directly (no "who?" prompt). v0.8.18.
        _bond_npc = None
        for _h in hotspots:
            if _h.get("type") == "npc" and _h.get("name"):
                _rec = self.eng.player.data.get("npc_memory", {}).get(_h["name"])
                if _rec and _rec.get("rapport", 0) >= 6:
                    _bond_npc = _h["name"]
                    break
        if _bond_npc:
            acts["bond"] = "bond " + _bond_npc
        # --- META: always available.
        acts["save"] = "save"
        acts["reset"] = "reset"
        acts["narrate"] = "narrate"
        acts["roll"] = "roll"
        return acts

    def _music_context(self, room, pos, ctx):
        """Compact mood vector for the web music engine (procedural music).

        static/music.js reads this block from the snapshot and renders an
        ambient track entirely client-side (Web Audio). Pure derivation from
        world state - the same room always yields the same context, so the
        synth's seeded composition is stable per location. The terminal path
        never calls this.
        """
        world = self.eng.world
        z = pos["z"]
        poi = world.pois.get(world.active_poi) if world.active_poi else None
        poi_type = poi.get("type", "") if poi else None
        if poi_type == "town":
            plane = "town"
        elif poi and poi.get("kind") == "interior":
            plane = "dungeon"          # cave / mine / dungeon POIs
        elif poi:
            plane = "surface"          # ruins, springs, shrine, flavor, ...
        elif z < 0:
            plane = "dungeon"
        elif z in (0, 1):
            plane = "town"
        elif z == E.OVERWORLD_Z:
            plane = "overworld"
        else:
            plane = "dungeon"
        shrine = bool(room.get("shrine")) or room.get("type") == "Shrine" \
            or poi_type == "shrine"
        tod = ctx.get("time_of_day") or ""
        enc = room.get("encounter")
        if isinstance(enc, (list, tuple)):
            enc = enc[0] if enc else None
        if enc in (None, "", "None"):
            enc = None
        depth = abs(z) if z < 0 else 0
        room_id = f"{pos['x']}_{pos['y']}_{z}"
        tags = room.get("visual_tags") or []
        inn = ("tavern atmosphere" in tags) or (room_id == E.INN_BASE_ID)
        seed = (f"{plane}|{room.get('theme') or ''}|"
                f"{poi.get('id') if poi else ''}|{room_id}|{depth}")
        return {
            "plane": plane,
            "theme": room.get("theme"),
            "poi": poi.get("id") if poi else None,
            "poi_type": poi_type,
            "depth": depth,
            "shrine": shrine,
            "inn": inn,
            "combat": any(k.startswith(room_id + "|")
                          for k in self.eng.combat_state),
            "monster": enc,
            "night": "Night" in tod,
            "dusk": "Evening" in tod,
            "seed": seed,
        }

    def snapshot(self):
        """Structured, JSON-serialisable view of the current state.

        The web frontend reads this instead of parsing prose: room + exits +
        interactive hotspots (Phase 3 will make these clickable) + a full
        player/HUD block. The terminal path never calls it.
        """
        ctx = self.eng.get_scene_context()
        p = self.eng.player.data
        pos = p["position"]
        room = self.eng.world.get_room(pos["x"], pos["y"], pos["z"])
        room_id = f"{pos['x']}_{pos['y']}_{pos['z']}"

        exits = []
        for d in room.get("exits", {}):
            exits.append({"dir": d, "kind": "exit"})
        if room.get("stairs_up") and "Up" not in room.get("exits", {}):
            exits.append({"dir": "Up", "kind": "stairs"})
        if room.get("stairs_down") and "Down" not in room.get("exits", {}):
            exits.append({"dir": "Down", "kind": "stairs"})
        for d, door in sorted(room.get("doors", {}).items()):
            exits.append({"dir": d, "kind": "door",
                          "state": door.get("state", "closed")})
        for d, ob in sorted(room.get("obstacles", {}).items()):
            exits.append({"dir": d, "kind": "obstacle",
                          "name": ob.get("name", "obstacle")})

        hotspots = []
        # Every NPC present in the room gets a clickable chip - the same
        # union the narration uses (_npcs_in_room: legacy single-NPC placement
        # + the room's "npcs" list), so a narrated NPC is always clickable.
        # Every hotspot carries a label + (optional) cmd: the web shell
        # renders cmd-carrying chips as buttons whose click fires that
        # exact engine command. The terminal path never sees this.
        for npc in self.eng._npcs_in_room(room_id):
            # Carry the name so the chip talks to THIS npc directly. A bare
            # 'talk' would prompt "who do you want to talk to?" in a room with
            # several people - and the typed answer was then parsed as a new
            # command (falling through to the improvise menu).
            hotspots.append({"type": "npc", "name": npc.name,
                             "label": npc.name, "cmd": "talk " + npc.name})
        # One chip per monster: room['encounter'] may be a LIST (a group), so
        # iterate the normalized list rather than using it raw. Each chip
        # carries the monster's label so 'attack <label>' engages THAT beast
        # (a bare 'attack' always hit the first one).
        for m in self.eng._encounter_list(room_id):
            hotspots.append({"type": "monster", "name": m,
                             "label": m, "cmd": "attack " + m})
        cont = room.get("container") or (room.get("chest") or {}).get("item")
        if cont or room.get("chest"):
            cname = cont or "chest"
            hotspots.append({"type": "container", "name": cname,
                             "label": cname, "cmd": "open"})
        if room.get("trap"):
            spotted = bool(room.get("trap_spotted"))
            disarmed = bool(room.get("disarmed"))
            kind = room.get("trap_type")
            h = {"type": "trap", "spotted": spotted, "disarmed": disarmed,
                 "kind": kind}
            if disarmed:
                h["label"] = "trap (disarmed)"
            elif spotted:
                h["label"] = f"trap: {kind}"
                h["cmd"] = "disarm"
            else:
                h["label"] = "something in the floor"
            hotspots.append(h)
        # v0.8.15: a chest-borne trap gets its own indicator once spotted.
        _ct = (room.get("chest") or {}).get("trap_type")
        if _ct and not room.get("chest_disarmed"):
            _cspotted = bool(room.get("chest_trap_spotted"))
            ch = {"type": "chest_trap", "spotted": _cspotted, "kind": _ct}
            if _cspotted:
                ch["label"] = f"trapped chest: {_ct}"
                ch["cmd"] = "disarm"
            else:
                ch["label"] = "a chest that may be trapped"
            hotspots.append(ch)
        for c in self.eng._clear_all_corpses(room_id):
            if c.get("searched"):
                clabel = f"corpse of the {c.get('monster', 'creature')} (already searched)"
            else:
                clabel = f"corpse of the {c.get('monster', 'creature')}"
            hotspots.append({"type": "corpse", "monster": c.get("monster"),
                             "searched": bool(c.get("searched")),
                             "label": clabel,
                             "cmd": None if c.get("searched") else "search corpse"})
        if room.get("shrine") or room.get("type") == "Shrine":
            hotspots.append({"type": "shrine", "label": "shrine", "cmd": "pray"})
        # v0.7.23: a signpost in the room gets its own chip - reading it is
        # pure information and usually the most useful thing in the room.
        if room.get("signpost"):
            hotspots.append({"type": "signpost", "label": "signpost",
                             "cmd": "read signpost"})
        drop_counts = {}
        for d in (room.get("dropped_items") or []):
            drop_counts[d["name"]] = drop_counts.get(d["name"], 0) + 1
        drop_list = [{"name": n, "qty": q} for n, q in sorted(drop_counts.items())]
        for d in drop_list:
            hotspots.append({"type": "drop", "name": d["name"], "qty": d["qty"],
                             "label": f"pick up {d['name']}" + (f" \u00d7{d['qty']}" if d["qty"] > 1 else ""),
                             "cmd": f"get {d['name']}"})

        return {
            "room": {
                "id": room_id,
                "name": ctx["room_name"],
                "description": ctx["description"],
                "visual_elements": ctx["visual_elements"],
                "npc_presence": ctx["npc_presence"],
                "contents": ctx.get("room_contents", ""),
                "discovery_hint": ctx.get("discovery_hint"),
                "weather": ctx.get("weather"),
                "theme": room.get("theme"),
                "type": room.get("type"),
                "time_of_day": ctx.get("time_of_day"),
                "day": p.get("time", {}).get("day", 1),
                "exits": exits,
                "hotspots": hotspots,
                "dropped_items": drop_list,
            },
            "music": self._music_context(room, pos, ctx),
            # v0.8.8: the optional minimap window (geometry only - the
            # web canvas draws exactly this and nothing else).
            "minimap": self._minimap_payload(),
            "player": self._pack_view(self.eng.player),
            # per-role packs: every browser renders ITS OWN pack (the Caller's
            # pack under "P1", each satellite's pack under its slot). A
            # satellite never sees the Caller's inventory - just its own.
            "packs": {"P1": self._pack_view(self.eng.player)} |
                     {s.slot: self._pack_view(s) for s in self.eng.satellites},
            "insight": self.insight,
            "insight_max": self.insight_max,
            "quest": self.eng.quest_status(),
            "quest_pending": self.eng.quest_pending(),
            "narrate": self.narrate_on,
            "llm_ready": self.llm_ready,
            # multiplayer: the party roster (C4 Caller visibility). In single
            # mode this is just the Caller with no satellites.
            # The web ACTIONS panel: action-key -> command. A button lights
            # iff its key is here; the obstacle button's command carries the
            # verb (jump/bash/improvise) so its label is always the real action.
            "actions": self._actions_map(room, room_id, exits, hotspots),
            "party": self.sat_roster(),
            "mode": E.MODE,
            "hud_text": ui.render_hud(self.eng, insight=self.insight,
                                      insight_max=self.insight_max),
        }

    def run(self):
        """Terminal REPL - now a thin adapter over process_command()."""
        ui.console.clear() if ui.RICH else None
        ui.say("LUMINARIA - the city that forgets itself.")
        ui.warn(self.narration_notice())
        ui.warn(self.HELP)
        ui.show(self.eng, insight=self.insight, insight_max=self.insight_max)
        self.cmd_look()
        while True:
            try:
                raw = ui.prompt("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not raw:
                continue
            if self.process_command(raw).get("quit"):
                break

def main():
    cfg = load_cfg()
    Game(cfg).run()


if __name__ == "__main__":
    main()
