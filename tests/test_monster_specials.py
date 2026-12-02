"""v0.3.26: monster-special suite - the 7 previously-unresolved special
traits now have mechanical resolution:

  poison      -> CON save DC 10, on fail "Poisoned" (poison_duration=3)
  fireball    -> D&D-style DEX save (DC 15) for half damage
  regenerate  -> flat +5 HP at the start of the monster's turn
  charm       -> MULTI: target can't attack the monster; SINGLE: CHA save DC 12,
                 on fail the player dies (distinct charm death -> LLM prose)
  sleep       -> WIS save DC 15, on fail the player is unconscious N rounds
  flying      -> -2 to hit unless the player is also flying
  invisible   -> -4 to hit

Rolls are forced via eng.roll_dice (saves) and eng.resolve_attack (to-hit)."""
from tests.base import LuminariaTestCase


def _combat_room(eng, monster, x=0, y=0, z=-1):
    """A lit dungeon room at the player's position holding `monster`."""
    eng.world.generator.generate_floor(z)
    rid = f"{x}_{y}_{z}"
    eng.world.rooms[rid] = {"name": "Test Chamber", "type": "Chamber",
                            "exits": {}, "doors": {},
                            "encounter": [monster], "visual_tags": ["stone"]}
    eng.world.save()
    eng.player.data["position"] = {"x": x, "y": y, "z": z}
    eng.player.save()
    return rid


class MonsterSpecialsTest(LuminariaTestCase):
    # ---- flying / invisible / regenerate (resolve_combat_turn) ----
    def test_normal_monster_no_penalty(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Goblin")
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": False, "damage": 0, "roll": 10 + penalty}
        res = eng.resolve_combat_turn("Goblin", "fight", None, "fight")
        self.assertEqual(res["player_attack"]["roll"], 10)  # no penalty

    def test_flying_monster_penalty(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Gargoyle")
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": False, "damage": 0, "roll": 10 + penalty}
        res = eng.resolve_combat_turn("Gargoyle", "fight", None, "fight")
        self.assertEqual(res["player_attack"]["roll"], 8)  # -2 flying

    def test_flying_monster_no_penalty_if_player_flying(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Gargoyle")
        eng.player.data["buffs"] = [{"name": "Fly", "turns": 5}]
        eng.player.save()
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": False, "damage": 0, "roll": 10 + penalty}
        res = eng.resolve_combat_turn("Gargoyle", "fight", None, "fight")
        self.assertEqual(res["player_attack"]["roll"], 10)  # no penalty

    def test_invisible_monster_penalty(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Elemental, Air")
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": False, "damage": 0, "roll": 10 + penalty}
        res = eng.resolve_combat_turn("Elemental, Air", "fight", None, "fight")
        self.assertEqual(res["player_attack"]["roll"], 6)  # -4 invisible

    def test_regenerate_heals_monster(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Troll")
        rid = "0_0_-1"
        # Drop the Troll to a non-full HP so the +5 regen is visible.
        eng.combat_state[f"{rid}|Troll"] = 15
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": True, "damage": 10, "roll": 10}
        res = eng.resolve_combat_turn("Troll", "fight", None, "fight")
        # Troll 15 -> +5 regen -> 20 -> player hits 10 -> 10
        self.assertEqual(res["monster_hp"], 10)

    def test_regenerate_caps_at_max(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Troll")
        rid = "0_0_-1"
        eng.combat_state[f"{rid}|Troll"] = 25  # full HP
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": True, "damage": 3, "roll": 10}
        res = eng.resolve_combat_turn("Troll", "fight", None, "fight")
        # Troll 25 (full, regen capped) -> player hits 3 -> 22
        self.assertEqual(res["monster_hp"], 22)

    # ---- poison (apply_monster_special) ----
    def test_poison_special_fail_poisons(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Giant Centipede")
        eng.roll_dice = lambda sides=20, modifier=0: 1 + modifier  # fail DC 10
        msg = eng.apply_monster_special("Giant Centipede")
        self.assertIn("POISONED", msg)
        self.assertIn("Poisoned", eng.player.data.get("status_effects", []))
        self.assertEqual(eng.player.data.get("poison_duration"), 3)

    def test_poison_special_pass_no_poison(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Giant Centipede")
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier  # pass
        msg = eng.apply_monster_special("Giant Centipede")
        self.assertIn("pass your CON save", msg)
        self.assertNotIn("Poisoned", eng.player.data.get("status_effects", []))

    # ---- fireball (apply_monster_special) ----
    def test_fireball_save_halves(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Hell Hound")
        eng.player.data["hp"] = 10
        eng.player.save()
        eng.roll_dice = lambda sides=20, modifier=0: 20 + modifier  # pass DC 15
        msg = eng.apply_monster_special("Hell Hound")
        self.assertIn("pass your DEX save", msg)
        self.assertIn("sears you for", msg)
        self.assertGreater(eng.player.data["hp"], 0)

    def test_fireball_fail_full(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Hell Hound")
        eng.player.data["hp"] = 10
        eng.player.save()
        eng.roll_dice = lambda sides=20, modifier=0: 1 + modifier  # fail
        msg = eng.apply_monster_special("Hell Hound")
        self.assertIn("fail your DEX save", msg)
        self.assertIn("engulfs you for", msg)

    # ---- charm (apply_monster_special) ----
    def test_charm_single_pass(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Nymph")
        eng.player.data["hp"] = 10
        eng.player.save()
        eng.roll_dice = lambda sides=20, modifier=0: 12 + modifier  # pass DC 12
        msg = eng.apply_monster_special("Nymph")
        self.assertIn("pass your CHA save", msg)
        self.assertEqual(eng.player.data["hp"], 10)
        self.assertFalse(eng.last_charm_death)

    def test_charm_single_fail_kills(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Nymph")
        eng.player.data["hp"] = 10
        eng.player.save()
        eng.roll_dice = lambda sides=20, modifier=0: 1 + modifier  # fail
        msg = eng.apply_monster_special("Nymph")
        self.assertIn("fail your CHA save", msg)
        self.assertTrue(eng.last_charm_death)
        # die() resets the body to the Temple of Radiance (like any death).
        self.assertEqual(eng.player.data["position"]["z"], 0)
        self.assertEqual(eng.player.data["position"]["x"], -1)

    def test_charm_multi_target_cant_attack(self):
        game = self.fresh_game(mode="multi", party_size=4)
        eng = game.eng
        _combat_room(eng, "Demon, Succubus")
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        msg = eng.apply_monster_special("Demon, Succubus")
        self.assertIn("can't bring themselves to strike", msg)
        self.assertTrue(eng._player_charmed_by("Demon, Succubus"))
        # A charmed member's attack is blocked (no damage dealt).
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": True, "damage": 99, "roll": 20}
        res = eng.resolve_combat_turn("Demon, Succubus", "fight", None, "fight")
        self.assertIn("charmed", res["player_attack"]["message"])
        self.assertEqual(res["monster_hp"], 25)  # unchanged

    def test_charm_multi_charms_lowest_hp_satellite(self):
        game = self.fresh_game(mode="multi", party_size=4)
        eng = game.eng
        _combat_room(eng, "Demon, Succubus")
        sat = eng.satellite_by_slot("P2")
        sat.data["hp"] = 1  # make P2 the lowest-HP member -> the target
        sat.save()
        eng.roll_dice = lambda sides=20, modifier=0: 10 + modifier
        eng.apply_monster_special("Demon, Succubus")
        self.assertTrue(eng._player_charmed_by("Demon, Succubus", sat))
        self.assertFalse(eng._player_charmed_by("Demon, Succubus"))  # caller free
        # The caller (uncharmed) attacks fine; P2 (charmed) is blocked.
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": True, "damage": 99, "roll": 20}
        res = eng.resolve_combat_turn("Demon, Succubus", "fight", None, "fight",
                                      satellite_actions={"P2": "fight"})
        self.assertTrue(res["player_attack"]["hit"])  # caller can attack
        p2 = [s for s in res["satellite_attacks"] if s["slot"] == "P2"][0]
        self.assertIn("charmed", p2["message"])  # P2 blocked

    # ---- sleep (apply_monster_special) ----
    def test_sleep_fail_puts_to_sleep(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Lich")
        eng.roll_dice = lambda sides=20, modifier=0: 1 + modifier  # fail DC 15
        msg = eng.apply_monster_special("Lich")
        self.assertIn("sink into an irresistible sleep", msg)
        self.assertEqual(eng.player.data.get("sleep_turns"), 1)

    def test_sleep_pass_awake(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Lich")
        eng.roll_dice = lambda sides=20, modifier=0: 15 + modifier  # pass
        msg = eng.apply_monster_special("Lich")
        self.assertIn("pass your WIS save", msg)
        self.assertEqual(eng.player.data.get("sleep_turns", 0), 0)

    def test_sleep_blocks_player_attack(self):
        game = self.fresh_game()
        eng = game.eng
        _combat_room(eng, "Lich")
        eng.player.data["sleep_turns"] = 1
        eng.player.save()
        eng.resolve_attack = lambda weapon, ac, penalty=0, player=None: \
            {"hit": True, "damage": 99, "roll": 20}
        res = eng.resolve_combat_turn("Lich", "fight", None, "fight")
        self.assertIn("asleep", res["player_attack"]["message"])
        self.assertEqual(res["monster_hp"], 50)  # unchanged
        self.assertEqual(eng.player.data.get("sleep_turns"), 0)  # ticked


if __name__ == "__main__":
    import unittest
    unittest.main()
