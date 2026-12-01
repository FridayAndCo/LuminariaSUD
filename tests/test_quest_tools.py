"""Regression: v0.3.21 conversation + social quest tooling.

Three new LLM tools were added: apply_virtue_event (the soft virtue channel,
clamped to +/-10 and allowed to drag virtue negative - a free channel, unlike
the select floor-protected mechanics), resolve_choice (a decision with
engine-validated consequences), and lore_answer (grounded world lore). The
'choice' quest step is wired into the objective-text / need / progress helpers
so a decision marks its step met the moment the player chooses.
"""
import json

import engine as E
import tools as T
from tests.base import LuminariaTestCase


def _template(qid):
    for t in E.QUEST_TEMPLATES:
        if t.get("id") == qid:
            return t
    raise AssertionError(f"quest {qid} not in QUEST_TEMPLATES")


def _make_choice_active(game, qid, giver):
    t = _template(qid)
    qb = game.eng._quest_book()
    qb["active"] = {
        "id": t["id"], "title": t["title"],
        "archetype": t.get("archetype", "task"), "text": t.get("text", ""),
        "objective": t["objective"],
        "steps": game.eng._quest_steps_from_objective(t["objective"]),
        "turn_in": t.get("turn_in", "giver"), "giver": giver,
        "gold": int(t.get("gold", 0)), "progress": 0, "accepted_day": 1,
    }
    qb["pending"] = None
    game.eng.player.save()


class VirtueEventTest(LuminariaTestCase):
    """The soft virtue channel: clamped to +/-10 per event, may drag virtue
    negative (free channel), and reports the resulting virtue."""

    def test_clamps_positive(self):
        game = self.fresh_game()
        game.eng.player.data["virtue"] = 0
        res = game.eng.apply_virtue_event("spared a life", 50)
        self.assertEqual(res["amount"], 10)
        self.assertEqual(res["virtue"], 10)

    def test_clamps_negative(self):
        game = self.fresh_game()
        game.eng.player.data["virtue"] = 0
        res = game.eng.apply_virtue_event("kept a grudge", -50)
        self.assertEqual(res["amount"], -10)
        self.assertEqual(res["virtue"], -10)

    def test_negative_allowed(self):
        # A free channel: virtue may go below 0 and keep sinking.
        game = self.fresh_game()
        game.eng.player.data["virtue"] = 0
        self.assertEqual(game.eng.apply_virtue_event("kept a grudge", -3)["virtue"], -3)
        self.assertEqual(game.eng.apply_virtue_event("kept a grudge", -4)["virtue"], -7)

    def test_note_passes_through(self):
        game = self.fresh_game()
        res = game.eng.apply_virtue_event("spared a life", 2, note="a quiet nod")
        self.assertEqual(res["note"], "a quiet nod")


class ChoiceStepTest(LuminariaTestCase):
    """A choice step reports its options in the objective text, needs 1, and
    is unmet until the player makes a decision."""

    def test_objective_text_lists_options(self):
        game = self.fresh_game()
        step = {"choices": [{"option": "give the last dose"},
                            {"option": "keep it for the apothecary"}]}
        self.assertEqual(E.GameEngine._quest_objective_text(step),
                         "Make a decision: give the last dose | keep it for the apothecary")

    def test_need_is_one(self):
        game = self.fresh_game()
        step = {"choices": [{"option": "a"}, {"option": "b"}]}
        self.assertEqual(game.eng._quest_sub_need(step), 1)

    def test_progress_zero_before_choice(self):
        game = self.fresh_game()
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        q = game.eng._quest_book()["active"]
        cur = game.eng._quest_current_step(q)
        self.assertEqual(game.eng._quest_sub_progress(q, cur), 0)

    def test_step_met_after_choice(self):
        game = self.fresh_game()
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        game.eng.resolve_choice("give the last dose")
        q = game.eng._quest_book()["active"]
        cur = game.eng._quest_current_step(q)
        self.assertEqual(game.eng._quest_sub_progress(q, cur), 1)


class ResolveChoiceTest(LuminariaTestCase):
    """resolve_choice records the decision and applies its engine-validated
    consequences (virtue via the soft channel, gold); invalid options are
    rejected with the option list."""

    def test_virtue_consequence(self):
        game = self.fresh_game()
        game.eng.player.data["virtue"] = 0
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        res = game.eng.resolve_choice("give the last dose")
        self.assertTrue(res["success"])
        self.assertEqual(res["option"], "give the last dose")
        self.assertEqual(game.eng.player.data["virtue"], 3)
        self.assertTrue(any("Virtue +3" in e for e in res["effects"]))

    def test_gold_consequence(self):
        game = self.fresh_game()
        start_gold = game.eng.player.data.get("gold", 0)
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        res = game.eng.resolve_choice("keep it for the apothecary")
        self.assertTrue(res["success"])
        self.assertEqual(game.eng.player.data.get("gold", 0), start_gold + 5)

    def test_substring_match(self):
        game = self.fresh_game()
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        res = game.eng.resolve_choice("the last dose")  # substring
        self.assertTrue(res["success"])
        self.assertEqual(res["option"], "give the last dose")

    def test_invalid_rejected(self):
        game = self.fresh_game()
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        res = game.eng.resolve_choice("burn it all")
        self.assertFalse(res["success"])
        self.assertIn("give the last dose", res["message"])
        self.assertIn("keep it for the apothecary", res["message"])

    def test_no_active_quest(self):
        game = self.fresh_game()
        res = game.eng.resolve_choice("anything")
        self.assertFalse(res["success"])
        self.assertIn("no active quest", res["message"].lower())


class LoreAnswerTest(LuminariaTestCase):
    """lore_answer returns the topic list + grounded narrative + a ledger
    sample. Free - never costs an insight charge."""

    def test_topics_and_grounding(self):
        game = self.fresh_game()
        res = game.eng.lore_answer("why is the beacon dim?")
        self.assertTrue(res["success"])
        self.assertEqual(len(res["topics"]), 9)
        self.assertIn("why is the beacon dim?", res["question"])
        self.assertTrue(len(res["grounding"]) > 100)

    def test_ledger_sample(self):
        game = self.fresh_game()
        res = game.eng.lore_answer()
        self.assertIn("reagents", res["ledger_sample"])
        self.assertIn("potions", res["ledger_sample"])
        self.assertTrue(len(res["ledger_sample"]["reagents"]) > 0)


class ToolDispatchTest(LuminariaTestCase):
    """The three new tools are registered in SCHEMAS and dispatch to the
    engine (the LLM only voices the reaction)."""

    def test_schemas_registered(self):
        names = {s["function"]["name"] for s in T.SCHEMAS}
        self.assertIn("apply_virtue_event", names)
        self.assertIn("resolve_choice", names)
        self.assertIn("lore_answer", names)
        self.assertIn("seal_entrance", names)  # v0.3.25
        self.assertEqual(len(T.SCHEMAS), 22)

    def test_dispatch_apply_virtue(self):
        game = self.fresh_game()
        dispatch = T.dispatch(game.eng)
        out = json.loads(dispatch("apply_virtue_event",
                                  {"event": "spared a life", "amount": 2}))
        self.assertTrue(out["success"])
        self.assertEqual(out["virtue"], 2)

    def test_dispatch_lore(self):
        game = self.fresh_game()
        dispatch = T.dispatch(game.eng)
        out = json.loads(dispatch("lore_answer", {"question": "the dungeon?"}))
        self.assertTrue(out["success"])
        self.assertEqual(len(out["topics"]), 9)

    def test_dispatch_resolve_choice(self):
        game = self.fresh_game()
        _make_choice_active(game, "ysolde_tincture", "Ysolde the Herbalist")
        dispatch = T.dispatch(game.eng)
        out = json.loads(dispatch("resolve_choice",
                                  {"option": "give the last dose"}))
        self.assertTrue(out["success"])
        self.assertEqual(game.eng.player.data["virtue"], 3)
