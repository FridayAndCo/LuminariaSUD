"""v0.3.24: revised obstacle/trap plan - falls, force encounters, and the
new trap effects (sleep, disease, acid, alarm, displace, explosive)."""
import engine as E
from tests.base import LuminariaTestCase


def _dungeon_room(eng, x=0, y=0, z=-1):
    """A fresh dungeon room placed at the player's position."""
    eng.world.generator.generate_floor(z)
    rid = f"{x}_{y}_{z}"
    room = {"name": "Test Chamber", "type": "Chamber", "exits": {},
            "encounter": None, "visual_tags": ["stone"]}
    eng.world.rooms[rid] = room
    eng.world.save()
    eng.player.data["position"] = {"x": x, "y": y, "z": z}
    eng.player.save()
    return room


class ObstacleTest(LuminariaTestCase):
    def test_fall_obstacle_lands_below(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=0, y=0, z=-1)
        room["obstacles"] = {"North": {"to": "0_0_-2", "name": "Narrow Beam"}}
        eng.world.save()
        hp0 = eng.player.data["hp"]
        eng.roll_dice = lambda *a, **k: 1  # force the crossing check to fail
        res = eng.interact_environment("balance across the beam to the north",
                                       stat="DEX")
        self.assertIn("fall", res.lower())
        self.assertEqual(eng.player.data["position"]["z"], -2)
        self.assertLessEqual(eng.player.data["hp"], hp0)

    def test_land_below_goes_one_floor_deeper(self):
        game = self.fresh_game()
        eng = game.eng
        eng.player.data["position"] = {"x": 0, "y": 0, "z": -1}
        eng.player.save()
        landed = eng._land_below()
        self.assertIsNotNone(landed)
        self.assertEqual(eng.player.data["position"]["z"], -2)
        self.assertEqual(eng.player.data["last_direction"], None)
        # The destination room is real and on the generated floor.
        self.assertIn(landed, eng.world.rooms)

    def test_spider_web_force_encounter(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=1, y=1, z=-2)
        room["obstacles"] = {"East": {"to": "2_1_-2", "name": "Spider-Web Curtain"}}
        eng.world.save()
        eng.roll_dice = lambda *a, **k: 1  # force the 1-in-6
        eng._edge_rooms = lambda rid, direction: None
        eng.clear_obstacle(obstacle_name="web", direction="East")
        self.assertEqual(eng.world.rooms["1_1_-2"]["encounter"], "Spider, Giant")

    def test_scalding_steam_damage_on_clear(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=2, y=2, z=-3)
        room["obstacles"] = {"West": {"to": "1_2_-3", "name": "Scalding Steam"}}
        eng.world.save()
        eng._edge_rooms = lambda rid, direction: None
        hp0 = eng.player.data["hp"]
        eng.clear_obstacle(obstacle_name="steam", direction="West")
        self.assertEqual(eng.player.data["hp"], hp0 - 2)


class TrapEffectTest(LuminariaTestCase):
    def test_sleeping_gas_applies_bedroll_sleep(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=3, y=0, z=-2)
        room["trap"] = True
        room["trap_type"] = "Sleeping Gas Jet"
        eng.world.save()
        eng._buff_active = lambda *a: True  # no ambush
        eng.player.data["satiety"] = 50
        phase0 = eng.player.data["time"]["phase"]
        res = eng._resolve_trap("Sleeping Gas Jet")
        self.assertTrue(res["triggered"])
        self.assertEqual(eng.player.data["satiety"], 35)
        self.assertEqual(eng.player.data["light_fuel"]["torch"], 0)
        self.assertEqual(eng.player.data["time"]["phase"], (phase0 + 2) % 4)

    def test_displacement_moves_same_floor(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=0, y=0, z=-1)
        eng.world.rooms["5_5_-1"] = {"name": "Far Chamber", "type": "Chamber",
                                     "exits": {}, "encounter": None}
        eng.world.save()
        eng.roll_dice = lambda *a, **k: 1  # always trigger
        res = eng._resolve_trap("Displacement Trap")
        self.assertTrue(res["triggered"])
        self.assertEqual(eng.player.data["position"]["z"], -1)
        self.assertNotEqual(
            (eng.player.data["position"]["x"], eng.player.data["position"]["y"]),
            (0, 0))

    def test_alarm_bell_spawns_encounter(self):
        game = self.fresh_game()
        eng = game.eng
        room = _dungeon_room(eng, x=0, y=0, z=-2)
        eng.roll_dice = lambda *a, **k: 1
        res = eng._resolve_trap("Alarm Bell")
        self.assertTrue(res["triggered"])
        self.assertTrue(eng.world.rooms["0_0_-2"]["encounter"])

    def test_acid_splash_can_destroy_equipped(self):
        game = self.fresh_game()
        eng = game.eng
        _dungeon_room(eng, x=0, y=0, z=-2)
        eng.player.data["equipped"] = {"weapon": "Short Sword",
                                       "armor": None, "shield": None}
        eng.player.data["inventory"]["Short Sword"] = 1
        eng.player.save()
        eng.roll_dice = lambda *a, **k: 1  # force the 1-in-6
        msg = eng._acid_splash_destroy()
        self.assertIn("dissolves", msg)
        self.assertIsNone(eng.player.data["equipped"]["weapon"])
        self.assertNotIn("Short Sword", eng.player.data["inventory"])

    def test_diseased_trap_applies_status(self):
        game = self.fresh_game()
        eng = game.eng
        _dungeon_room(eng, x=0, y=0, z=-4)
        eng.roll_dice = lambda *a, **k: 1
        res = eng._resolve_trap("Diseased")
        self.assertTrue(res["triggered"])
        self.assertIn("Diseased", eng.player.data["status_effects"])
        self.assertEqual(eng.player.data["max_hp"], 4)

    def test_exploding_chest_halves_on_save(self):
        game = self.fresh_game()
        eng = game.eng
        _dungeon_room(eng, x=0, y=0, z=-7)
        eng.roll_dice = lambda *a, **k: 20  # DEX save succeeds
        res = eng._resolve_trap("Exploding Chest")
        self.assertTrue(res["triggered"])
        # depth 7: 8 + 3 = 11, halved to 5
        self.assertEqual(res["damage"], 5)
        self.assertIn("saves you", res["msg"])

    def test_always_trigger_traps_have_no_save(self):
        game = self.fresh_game()
        eng = game.eng
        _dungeon_room(eng, x=0, y=0, z=-2)
        eng.roll_dice = lambda *a, **k: 20  # even a nat 20 can't avoid it
        for name in ("Alarm Bell", "Displacement Trap", "Sleeping Gas Jet"):
            eng._buff_active = lambda *a: True
            res = eng._resolve_trap(name)
            self.assertTrue(res["triggered"], name)

    def test_obstacle_depth_bands(self):
        def pool_at(depth):
            return ([k for k, band in E.OBSTACLE_DEPTH_BANDS.items()
                     if band[0] <= depth <= band[1]] +
                    [k for k in E.OBSTACLE_DATA
                     if k not in E.OBSTACLE_DEPTH_BANDS])
        # Shallow floors never get the deep-band obstacles.
        for name in ("Fragile Passage", "Scalding Steam"):
            self.assertNotIn(name, pool_at(1))
        # Deep floors never get the shallow-only ones.
        for name in ("Flooded Passage", "Caved-In Arch"):
            self.assertNotIn(name, pool_at(7))
        # Every banded obstacle is reachable at some depth, and the unbanded
        # originals are always in the pool.
        for name, (lo, hi) in E.OBSTACLE_DEPTH_BANDS.items():
            self.assertIn(name, pool_at(lo))
            self.assertIn(name, pool_at(hi))
        for name in E.OBSTACLE_DATA:
            if name not in E.OBSTACLE_DEPTH_BANDS:
                self.assertIn(name, pool_at(1))
                self.assertIn(name, pool_at(8))
        # The pool is never empty at any depth.
        for depth in range(1, 9):
            self.assertTrue(pool_at(depth))
