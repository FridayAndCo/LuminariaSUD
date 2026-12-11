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

"""tools.py - tool schemas + dispatch for the improvise sub-loop.

The LLM may only call these; every one maps to an existing GameEngine method,
so the engine stays authoritative over game state.
"""

import json

SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_scene_context",
        "description": "Return the current room name, description, visual tags, and who/what is present.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "talk_to_npc",
        "description": "Interview the NPC present in the room; returns name, description, traits and knowledge hints.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "search_traps",
        "description": "Roll to notice a hidden trap in the current room.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "disarm_trap",
        "description": "Attempt to disarm the trap in the current room (DEX check; fumble deals damage).",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "interact_environment",
        "description": "Try a freeform interaction with the puzzle obstacle (e.g. 'push the rubble', 'chant the ward'). You pick which stat to test and judge the idea; the ENGINE rolls the die and is authoritative.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "description": "The physical or magical thing attempted."},
            "stat": {"type": "string", "description": "The single most relevant ability score for this attempt: STR, DEX, CON, INT, WIS, or CHA."},
            "idea_bonus": {"type": "integer", "description": "Your qualitative judgment of the idea, from -5 (a terrible idea) to +5 (a great idea); 0 if average. The engine clamps it and rolls."},
            "direction": {"type": "string", "description": "Optional: which way (north/south/east/west) the obstacle is on - required when the room has more than one obstacle, otherwise the engine asks."}},
            "required": ["action", "stat", "idea_bonus"]}}},
    {"type": "function", "function": {
        "name": "clear_obstacle",
        "description": "Declare the puzzle obstacle solved and remove it (only after a successful interact_environment).",
        "parameters": {"type": "object", "properties": {
            "obstacle_name": {"type": "string", "description": "Optional name to verify."},
            "direction": {"type": "string", "description": "Optional: which way (north/south/east/west) the obstacle is on - required when the room has more than one obstacle, otherwise the engine asks."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "seal_entrance",
        "description": "Barricade / wedge / block ONE entrance in the current room so it cannot be ambushed through - an open passage, a closed door, or a stairway (up/down). v0.3.25. You pick the stat and judge the idea; the ENGINE rolls (DC 12) and is authoritative. A sealed room (every entrance locked/blocked, no stairs, no monster) lets the player sleep with no ambush.",
        "parameters": {"type": "object", "properties": {
            "direction": {"type": "string", "description": "Which way to seal: north/south/east/west, or up/down for a stairway."},
            "stat": {"type": "string", "description": "The single most relevant ability score: STR, DEX, CON, INT, WIS, or CHA."},
            "idea_bonus": {"type": "integer", "description": "Your qualitative judgment of the idea, -5 (terrible) to +5 (great); 0 if average."}},
            "required": ["direction", "stat", "idea_bonus"]}}},
    {"type": "function", "function": {
        "name": "open_container",
        "description": "Open the chest/container in the current room and roll its loot. A slain monster's corpse can be opened this way too.",
        "parameters": {"type": "object", "properties": {
            "container_name": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "search_corpse",
        "description": "Search the corpse left by a slain monster in the current room and take the gold and items inside it (the corpse is the loot container - nothing is granted until you search it).",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Optional: 'corpse', 'body', or the monster's name."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "discard_item",
        "description": "Throw an item (or some of a stack) out of the pack for good. Omit quantity to discard the whole stack. A discarded stack that empties also clears any equipped slot wearing that item.",
        "parameters": {"type": "object", "properties": {
            "item": {"type": "string", "description": "The item to discard (forgiving name)."},
            "quantity": {"type": "integer", "description": "Optional: how many to discard (default: the whole stack)."}},
            "required": ["item"]}}},
    {"type": "function", "function": {
        "name": "scan_magic",
        "description": "Read the room as if Detect Magic were cast: returns the list of magical auras (source, intensity, kind, optional hint). Free to call - no reagents consumed.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "browse_shop",
        "description": "List the merchant's wares in the current room (a dedicated shop room, or a street vendor you can 'talk' to) with prices, grouped by category. Use this to see what you can buy before buying.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "buy_item",
        "description": "Buy an item from the merchant in the current room. Spends the ACTING player's OWN gold and adds the item to the ACTING player's OWN pack (a satellite shops into its own inventory, never the Caller's). Omit quantity to buy one.",
        "parameters": {"type": "object", "properties": {
            "item": {"type": "string", "description": "The item to buy (use the exact name from browse_shop)."},
            "quantity": {"type": "integer", "description": "Optional: how many to buy (default 1)."}},
            "required": ["item"]}}},
    {"type": "function", "function": {
        "name": "sell_item",
        "description": "Sell an item from the ACTING player's OWN pack to the merchant in the current room for gold (half price, CHA helps). The item must be in the acting player's inventory and not equipped. Omit quantity to sell one.",
        "parameters": {"type": "object", "properties": {
            "item": {"type": "string", "description": "The item to sell (exact name)."},
            "quantity": {"type": "integer", "description": "Optional: how many to sell (default 1)."}},
            "required": ["item"]}}},
    {"type": "function", "function": {
        "name": "roll_dice",
        "description": "Roll arbitrary dice for flavour checks, e.g. sides=20 modifier=3.",
        "parameters": {"type": "object", "properties": {
            "sides": {"type": "integer"}, "modifier": {"type": "integer"}},
            "required": ["sides"]}}},
    {"type": "function", "function": {
        "name": "quest_status",
        "description": "Report the active quest (title, objective, progress, turn-in point), or the pending offer if the quest slot is free.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "accept_quest",
        "description": "Take the pending quest offer (only one quest at a time).",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "decline_quest",
        "description": "Politely refuse the pending quest offer (the same citizen will not re-offer it today).",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "abandon_quest",
        "description": "Give up the active quest: progress is lost and Virtue -5 (never below 0).",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "apply_virtue_event",
        "description": "Record a discrete virtue event (the soft virtue channel). "
                       "Use for a small, bounded consequence of an action or choice. "
                       "amount is clamped to +/-10 and never drags virtue below 0.",
        "parameters": {"type": "object", "properties": {
            "event": {"type": "string", "description": "Short name of the event."},
            "amount": {"type": "integer", "description": "Virtue delta (clamped to +/-10)."},
            "note": {"type": "string", "description": "Optional one-line consequence."}},
            "required": ["event"]}}},
    {"type": "function", "function": {
        "name": "resolve_choice",
        "description": "Resolve the CURRENT decision (choice step) of the active quest. "
                       "Pass the player's chosen option; the engine applies its "
                       "engine-validated consequences (virtue/item/gold) and returns "
                       "the reaction to voice.",
        "parameters": {"type": "object", "properties": {
            "option": {"type": "string", "description": "The option the player chose."}},
            "required": ["option"]}}},
    {"type": "function", "function": {
        "name": "lore_answer",
        "description": "Grounded world lore (engine authority, you voice it). Returns "
                       "the narrative grounding + a sample of the readable ledger + "
                       "the available topics. Answer the player's question in-world "
                       "from this material only; never invent new canon.",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "The player's question (optional)."}},
            "required": []}}},
]

SCHEMA_NAMES = {s["function"]["name"] for s in SCHEMAS}

# --- combat-scoped schemas (parley sub-loop) --------------------------------
# Only the tools a mid-fight roleplay attempt needs; the engine still decides
# every mechanical outcome.
COMBAT_SCHEMAS = [
    s for s in SCHEMAS if s["function"]["name"] in ("get_scene_context", "roll_dice",
                                                     "discard_item")
] + [
    {"type": "function", "function": {
        "name": "resolve_parley",
        "description": ("Attempt to end the fight without a blow: talk, bargain, "
                        "bribe, intimidate, charm or hide from the monster. Call "
                        "this EXACTLY ONCE. The engine rolls the die and returns "
                        "the verdict as JSON (pacified true/false, roll, dc, "
                        "gold_spent, monster_attack)."),
        "parameters": {"type": "object", "properties": {
            "approach": {"type": "string", "description":
                "What the player is trying: negotiate / bargain / bribe / "
                "intimidate / charm / plead / hide / sneak ..."},
            "gold_offered": {"type": "integer", "description":
                "Gold coins offered as a bribe or payment (0 if none)."}},
            "required": ["approach"]}}},
]


def dispatch(engine, player=None):
    """Return a callable(name, args) -> str bound to a live GameEngine.

    player (optional) is the acting PlayerState: the Caller by default, or a
    satellite when the party LLM resolves one of its actions. Room/position is
    always the Caller's (the party is co-located); stats/inventory/gold/virtue
    are the acting player's, so a satellite acts with its OWN gear and scores.
    """
    def run(name, args):
        args = args or {}
        try:
            p = player if player is not None else engine.player
            if name == "get_scene_context":
                ctx = engine.get_scene_context()
                return json.dumps({k: v for k, v in ctx.items() if k != "lore_grounding"})
            if name == "talk_to_npc":
                return json.dumps(engine.talk_to_npc())
            if name == "search_traps":
                return str(engine.search_traps(p))
            if name == "disarm_trap":
                return str(engine.disarm_trap(p))
            if name == "interact_environment":
                return str(engine.interact_environment(args.get("action", "examine"),
                                                       args.get("stat"),
                                                       args.get("idea_bonus"),
                                                       p,
                                                       args.get("direction")))
            if name == "clear_obstacle":
                return str(engine.clear_obstacle(args.get("obstacle_name"), p,
                                                 args.get("direction")))
            if name == "seal_entrance":
                res = engine.seal_entrance(args.get("direction"),
                                           args.get("stat", "STR"),
                                           args.get("idea_bonus", 0))
                return json.dumps(res)
            if name == "open_container":
                return str(engine.open_container(args.get("container_name"), p))
            if name == "search_corpse":
                return str(engine.search_corpse(args.get("name"), p))
            if name == "discard_item":
                qty = args.get("quantity")
                res = p.discard_item(args.get("item"), qty)
                return json.dumps({k: res.get(k) for k in ("success", "item", "discarded", "have", "message") if k in res})
            if name == "scan_magic":
                res = engine.scan_magic(p)
                return json.dumps({"room": res["room"], "in_town": res["in_town"],
                                   "auras": res["auras"], "reading": res["reading"]})
            if name == "browse_shop":
                shop_name, shop_data = engine._get_current_shop()
                if not shop_data:
                    return json.dumps({"success": False,
                                       "message": engine.closed_shop_hint()
                                       or "There is no merchant here to browse."})
                inv = engine.get_shop_inventory(shop_name)
                return json.dumps({"success": True, "shop": shop_name, "wares": inv})
            if name == "buy_item":
                res = engine.trade_item(args.get("item"), "buy", args.get("quantity", 1), p)
                return json.dumps(res)
            if name == "sell_item":
                res = engine.trade_item(args.get("item"), "sell", args.get("quantity", 1), p)
                return json.dumps(res)
            if name == "roll_dice":
                return str(engine.roll_dice(args.get("sides", 20), args.get("modifier", 0)))
            if name == "quest_status":
                st = engine.quest_status() or engine.quest_pending()
                return json.dumps(st or {"message": "No active quest, no pending offer."})
            if name in ("accept_quest", "decline_quest", "abandon_quest"):
                return json.dumps(getattr(engine, name)())
            if name == "apply_virtue_event":
                return json.dumps(engine.apply_virtue_event(
                    args.get("event"), args.get("amount", 0), args.get("note", "")))
            if name == "resolve_choice":
                return json.dumps(engine.resolve_choice(args.get("option")))
            if name == "lore_answer":
                return json.dumps(engine.lore_answer(args.get("question")))
            if name == "resolve_parley":
                res = engine.resolve_parley(args.get("monster"),
                                            args.get("approach", "negotiate"),
                                            args.get("gold_offered", 0))
                return json.dumps(res)
            return f"Unknown tool '{name}'. Available: {', '.join(sorted(SCHEMA_NAMES))}"
        except Exception as exc:  # engine errors must never crash the loop
            return f"Engine error in {name}: {exc}"
    return run
