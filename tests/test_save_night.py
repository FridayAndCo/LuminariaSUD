"""Regression: v0.3.18 save foundation + night shift.

Save foundation: every save carries a save_version; old saves (no field) load
and migrate; doctor() validates + repairs a corrupt save. Night shift: shops
close at night (24h necessities stay open) and NPCs are only present in their
room during their shift (day staff take the night off).
"""
import json

from tests.base import LuminariaTestCase


class SaveFoundationTest(LuminariaTestCase):
    def test_player_save_has_version(self):
        game = self.fresh_game()
        game.eng.player.save()
        with open(game.eng.player.file) as f:
            data = json.load(f)
        self.assertEqual(data.get("save_version"), 2)

    def test_world_save_new_format(self):
        import engine as E
        game = self.fresh_game()
        game.eng.world.save()
        with open(E.WORLD_FILE) as f:
            raw = json.load(f)
        self.assertIn("save_version", raw)
        self.assertIn("rooms", raw)

    def test_old_world_format_migrates(self):
        # An old world save is a PLAIN rooms dict (no version field). Loading
        # it must migrate to the new {save_version, rooms} format.
        import engine as E
        import os
        game = self.fresh_game()
        world_file = E.WORLD_FILE
        old_format = {"0_0_0": {"name": "Main Square", "type": "Town",
                                "exits": {}, "npcs": []}}
        with open(world_file, "w") as f:
            json.dump(old_format, f)
        fresh = E.WorldMap()
        fresh.load()
        self.assertEqual(fresh.save_version, 2)
        self.assertIn("0_0_0", fresh.rooms)

    def test_doctor_clean_save(self):
        game = self.fresh_game()
        game.eng.player.save()
        game.eng.world.save()
        res = game.eng.doctor()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["issues"], [])

    def test_doctor_repairs_corrupt_save(self):
        game = self.fresh_game()
        game.eng.player.save()
        # Corrupt it: strip the version + a required key.
        game.eng.player.data.pop("save_version", None)
        game.eng.player.data.pop("gold", None)
        res = game.eng.doctor()
        self.assertFalse(res["ok"])
        self.assertTrue(any("gold" in i for i in res["issues"]))
        self.assertTrue(any("gold" in r for r in res["repaired"]))
        # Repaired: gold is back to a sane int.
        self.assertIsInstance(game.eng.player.data["gold"], int)


class NightShiftTest(LuminariaTestCase):
    def _set_phase(self, game, name):
        idx = 0
        for i, p in enumerate(["Morning", "Day", "Evening", "Night"]):
            if p == name:
                idx = i
        game.eng.player.data["time"]["phase"] = idx
        game.eng.world.engine_phase = idx

    def test_shop_hours_close_at_night(self):
        game = self.fresh_game()
        for ph in ("Morning", "Day", "Evening"):
            self._set_phase(game, ph)
            self.assertTrue(game.eng.shop_is_open("The Gilded Flagon Inn"))
            self.assertTrue(game.eng.shop_is_open("The Hearth & Harvest"))
            self.assertTrue(game.eng.shop_is_open("The Black Candle"))
            self.assertTrue(game.eng.shop_is_open("The Mortar & Pestle"))
        self._set_phase(game, "Night")
        # 24h necessity stays open.
        self.assertTrue(game.eng.shop_is_open("The Gilded Flagon Inn"))
        # Day shops close.
        self.assertFalse(game.eng.shop_is_open("The Hearth & Harvest"))
        self.assertFalse(game.eng.shop_is_open("The Black Candle"))
        self.assertFalse(game.eng.shop_is_open("The Mortar & Pestle"))

    def test_closed_shop_has_no_merchant(self):
        game = self.fresh_game()
        # Put the party in the bakery.
        for s in [game.eng.player]:
            s.data["position"] = {"x": 2, "y": 0, "z": 0}
        self._set_phase(game, "Day")
        name, data = game.eng._get_current_shop()
        self.assertIsNotNone(data)  # open in the day
        self._set_phase(game, "Night")
        name, data = game.eng._get_current_shop()
        self.assertIsNone(data)  # closed at night -> no merchant

    def test_npc_shift_gating(self):
        game = self.fresh_game()
        # Inn room: Bram (night), Wren (evening), Corn (day), Valerica (all).
        for s in [game.eng.player]:
            s.data["position"] = {"x": -1, "y": -1, "z": 0}
        def present(ph):
            self._set_phase(game, ph)
            game.eng.player.data["position"] = {"x": -1, "y": -1, "z": 0}
            return {n.name for n in game.eng._npcs_in_room("-1_-1_0")}
        morning = present("Morning")
        night = present("Night")
        # 24h necessity always present.
        self.assertIn("Mistress Valerica", morning)
        self.assertIn("Mistress Valerica", night)
        # Day staff take the night off.
        self.assertIn("Cornelius 'Corn' Vane", morning)
        self.assertNotIn("Cornelius 'Corn' Vane", night)
        # Night staff are off in the morning.
        self.assertNotIn("Bram 'Nightowl' Ketch", morning)
        self.assertIn("Bram 'Nightowl' Ketch", night)
