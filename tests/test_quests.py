"""Regression: v0.3.19 quest variety expansion + reduced offer frequency.

The quest system now supports a list of STEPS (gather/bring, slay, speak with,
visit) so multi-step + social + explore quests work; and offers are paced by
two knobs (offer_chance + a global offer_cooldown_days) so the overall flow of
quests stays slow even as the variety grows. The one-quest-at-a-time limit is
unchanged.
"""
import json

import engine as E
from tests.base import LuminariaTestCase


def _template(qid):
    for t in E.QUEST_TEMPLATES:
        if t.get("id") == qid:
            return t
    raise AssertionError(f"quest {qid} not in QUEST_TEMPLATES")


class QuestVarietyTest(LuminariaTestCase):
    def test_data_has_new_step_types(self):
        doc = json.load(open("data/quests.json"))
        speak = visit = multistep = 0
        for q in doc["quests"]:
            subs = q["objective"].get("subs") or ([q["objective"]]
                    if (q["objective"].get("npcs") or q["objective"].get("rooms")) else [])
            if any(s.get("npcs") for s in subs):
                speak += 1
            if any(s.get("rooms") for s in subs):
                visit += 1
            if q["objective"].get("subs"):
                multistep += 1
        self.assertGreaterEqual(speak, 3)
        self.assertGreaterEqual(visit, 3)
        self.assertGreaterEqual(multistep, 3)
        self.assertGreater(len(doc["quests"]), 17)

    def test_settings_carry_frequency_knobs(self):
        doc = json.load(open("data/quests.json"))
        self.assertIn("offer_chance", doc["settings"])
        self.assertIn("offer_cooldown_days", doc["settings"])
        self.assertIn("offer_chance", E.QUEST_SETTINGS)
        self.assertIn("offer_cooldown_days", E.QUEST_SETTINGS)


class OfferFrequencyTest(LuminariaTestCase):
    """Offers are paced: offer_chance gates the roll, and a global cooldown
    means at most one NEW offer per day (the one-quest-at-a-time limit is
    separate and unchanged). Bram + Wren both stand in the inn."""

    def _at_inn(self):
        game = self.fresh_game()
        game.eng.player.data["position"] = {"x": -1, "y": -1, "z": 0}
        game.eng.player.data["time"]["day"] = 1
        return game

    def test_zero_chance_no_offer(self):
        game = self._at_inn()
        E.QUEST_SETTINGS["offer_chance"] = 0.0
        res = game.eng.talk_hook_quest("Bram 'Nightowl' Ketch")
        self.assertIsNone(res.get("quest_offer"))
        self.assertIsNone(game.eng._quest_book().get("pending"))

    def test_full_chance_makes_offer(self):
        game = self._at_inn()
        E.QUEST_SETTINGS["offer_chance"] = 1.0
        res = game.eng.talk_hook_quest("Bram 'Nightowl' Ketch")
        self.assertIsNotNone(res.get("quest_offer"))
        self.assertEqual(game.eng._quest_book().get("last_offer", {}).get("npc"),
                         "Bram 'Nightowl' Ketch")

    def test_global_cooldown_paces_offers(self):
        game = self._at_inn()
        E.QUEST_SETTINGS["offer_chance"] = 1.0
        E.QUEST_SETTINGS["offer_cooldown_days"] = 1
        # First talk: Bram offers; the global cooldown is now set to today.
        self.assertIsNotNone(game.eng.talk_hook_quest("Bram 'Nightowl' Ketch").get("quest_offer"))
        # Same day, a DIFFERENT citizen (Wren) may not make a NEW offer.
        res = game.eng.talk_hook_quest("Wren")
        self.assertIsNone(res.get("quest_offer"))
        # Next day the cooldown has passed - Wren may offer.
        game.eng.player.data["time"]["day"] = 2
        self.assertIsNotNone(game.eng.talk_hook_quest("Wren").get("quest_offer"))


class QuestStepTest(LuminariaTestCase):
    """Steps: speak-with and visit get marked met; multi-step quests advance
    one step at a time; a single-step quest still completes as before."""

    def _make_active(self, game, qid, giver):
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

    def test_speak_step_met_by_talking(self):
        # dool_pip: speak with Sentry Pip, turn in to Dool (both at the gates).
        game = self.fresh_game()
        game.eng.player.data["position"] = {"x": 0, "y": -1, "z": 0}
        self._make_active(game, "dool_pip", "Sergeant Dool")
        res = game.eng.talk_to_npc("Sentry Pip")
        self.assertIn("quest_note", res)
        # The speak step is now met; standing at Dool (turn-in) completes it.
        done = game.eng.check_quest_completion()
        self.assertIsNotNone(done)
        self.assertTrue(done["success"])

    def test_visit_step_met_by_standing(self):
        # any_candles: visit the Temple + the Inn, turn_in auto.
        game = self.fresh_game()
        self._make_active(game, "any_candles", "any")
        game.eng.player.data["position"] = {"x": -1, "y": 1, "z": 0}  # Temple
        self.assertIsNone(game.eng.check_quest_completion())  # only 1 of 2 rooms
        game.eng.player.data["position"] = {"x": -1, "y": -1, "z": 0}  # Inn
        done = game.eng.check_quest_completion()  # both rooms -> completes
        self.assertIsNotNone(done)
        self.assertTrue(done["success"])

    def test_multistep_advances_then_completes(self):
        # dool_vow: visit the Temple, then slay 2 skeletons, turn in to Dool.
        game = self.fresh_game()
        self._make_active(game, "dool_vow", "Sergeant Dool")
        game.eng.player.data["position"] = {"x": -1, "y": 1, "z": 0}  # Temple
        self.assertIsNone(game.eng.check_quest_completion())  # step 1 met, step 2 not
        self.assertIsNotNone(game.eng.notify_kill("Skeleton"))
        self.assertIsNotNone(game.eng.notify_kill("Skeleton"))
        self.assertIsNone(game.eng.check_quest_completion())  # all met, not at turn-in
        game.eng.player.data["position"] = {"x": 0, "y": -1, "z": 0}  # Dool's room
        done = game.eng.check_quest_completion()
        self.assertIsNotNone(done)
        self.assertTrue(done["success"])

    def test_single_step_kill_still_completes(self):
        # any_skeletons: slay 2 skeletons, turn_in auto (backward compat).
        game = self.fresh_game()
        self._make_active(game, "any_skeletons", "any")
        self.assertIsNotNone(game.eng.notify_kill("Skeleton"))
        self.assertIsNotNone(game.eng.notify_kill("Skeleton"))
        done = game.eng.check_quest_completion()
        self.assertIsNotNone(done)
        self.assertTrue(done["success"])

    def test_placed_giver_turn_in_resolves_to_room(self):
        # bram_wolf: turn in to Bram (placed at the inn, registry key 99_99_0).
        game = self.fresh_game()
        self.assertEqual(game.eng._npc_present_room("Bram 'Nightowl' Ketch"), "-1_-1_0")
        self._make_active(game, "bram_wolf", "Bram 'Nightowl' Ketch")
        self.assertIsNotNone(game.eng.notify_kill("Werewolf"))
        game.eng.player.data["position"] = {"x": -1, "y": -1, "z": 0}  # the inn
        done = game.eng.check_quest_completion()
        self.assertIsNotNone(done)
        self.assertTrue(done["success"])


class QuestLimitTest(LuminariaTestCase):
    def test_one_quest_at_a_time_preserved(self):
        game = self.fresh_game()
        t = _template("wren_crier")
        qb = game.eng._quest_book()
        qb["active"] = {"id": t["id"], "title": t["title"], "objective": t["objective"],
                        "steps": game.eng._quest_steps_from_objective(t["objective"]),
                        "turn_in": "giver", "giver": "Wren", "gold": 0, "progress": 0}
        qb["pending"] = dict(t)  # a second offer waiting
        res = game.eng.accept_quest()
        self.assertFalse(res["success"])
        self.assertIn("already on a quest", res["message"])
