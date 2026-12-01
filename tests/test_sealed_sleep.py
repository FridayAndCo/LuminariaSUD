"""v0.3.25: sealed-room sleep - the sleep ambush is eliminated when every
entrance to the room is locked or blocked (no open exits, all doors locked,
no usable stairs up/down, no live monster). Sealed by the Lock spell (whole
room), a key, or an improvised barricade."""
import random
from unittest.mock import patch
import engine as E
from tests.base import LuminariaTestCase


def _room(eng, x=0, y=0, z=-1, exits=None, doors=None, stairs_up=False,
          stairs_down=False, encounter=None):
    """A dungeon room at the player's position with controlled entrances."""
    eng.world.generator.generate_floor(z)
    rid = f"{x}_{y}_{z}"
    room = {"name": "Test Chamber", "type": "Chamber",
            "exits": dict(exits or {}),
            "doors": {d: {"to": f"{x}_{y}_{z+1}", "state": s}
                      for d, s in (doors or {}).items()},
            "encounter": encounter,
            "visual_tags": ["stone"]}
    if stairs_up:
        room["stairs_up"] = True
    if stairs_down:
        room["stairs_down"] = True
    eng.world.rooms[rid] = room
    eng.world.save()
    eng.player.data["position"] = {"x": x, "y": y, "z": z}
    eng.player.save()
    return room


def _force_hit():
    """Context manager: the ambush check (random.random() < chance) always hits."""
    return patch.object(random, "random", lambda: 0.0)


class SealedSleepTest(LuminariaTestCase):
    def test_sealed_room_no_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "locked"})
        self.assertTrue(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res["success"])
        self.assertFalse(res.get("ambush"))

    def test_open_exit_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"})
        self.assertFalse(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertFalse(res["success"])
        self.assertTrue(res.get("ambush"))

    def test_stairs_down_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "locked"}, stairs_down=True)
        self.assertFalse(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res.get("ambush"))

    def test_stairs_up_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "locked"}, stairs_up=True)
        self.assertFalse(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res.get("ambush"))

    def test_closed_door_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "closed"})
        self.assertFalse(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res.get("ambush"))

    def test_encounter_ambush(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "locked"}, encounter="Goblin")
        self.assertFalse(eng._room_is_sealed(room))
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res.get("ambush"))


class LockSpellSealTest(LuminariaTestCase):
    def test_lock_seals_whole_room(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"},
                     doors={"East": "closed"}, stairs_down=True)
        self.assertFalse(eng._room_is_sealed(room))
        res = eng._spell_lock()
        self.assertTrue(res["success"])
        self.assertFalse(room.get("exits"))
        for d in room.get("doors", {}).values():
            self.assertEqual(d["state"], "locked")
        self.assertTrue(room.get("stairs_down_sealed"))
        self.assertTrue(eng._room_is_sealed(room))

    def test_knock_unseals_room(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"},
                     doors={"East": "closed"}, stairs_down=True)
        eng._spell_lock()
        self.assertTrue(eng._room_is_sealed(room))
        res = eng._spell_knock()
        self.assertTrue(res["success"])
        for d in room.get("doors", {}).values():
            self.assertNotEqual(d["state"], "locked")
        self.assertFalse(room.get("stairs_down_sealed"))
        self.assertFalse(eng._room_is_sealed(room))

    def test_lock_sealed_room_sleeps_safe(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"},
                     doors={"East": "closed"}, stairs_down=True)
        eng._spell_lock()
        with _force_hit():
            res = eng._bedroll_sleep()
        self.assertTrue(res["success"])
        self.assertFalse(res.get("ambush"))


class KeyLockTest(LuminariaTestCase):
    def test_key_locks_closed_door(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "closed"})
        key = next(iter(E.KEY_DATA))
        eng.player.data["inventory"][key] = 1
        eng.player.save()
        self.assertFalse(eng._room_is_sealed(room))
        msg = eng.lock_door("North")
        self.assertIn("lock", msg.lower())
        self.assertEqual(room["doors"]["North"]["state"], "locked")
        self.assertEqual(eng.player.data["inventory"].get(key, 0), 1)  # not consumed


class ImproviseSealTest(LuminariaTestCase):
    def test_seal_entrance_seals_open_passage(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"})
        eng.roll_dice = lambda *a, **k: 20
        res = eng.seal_entrance("North", stat="STR", idea_bonus=0)
        self.assertTrue(res["success"])
        self.assertFalse(room.get("exits"))
        self.assertEqual(room["doors"]["North"]["state"], "locked")
        self.assertTrue(eng._room_is_sealed(room))

    def test_seal_entrance_stairway(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, doors={"North": "locked"}, stairs_down=True)
        eng.roll_dice = lambda *a, **k: 20
        res = eng.seal_entrance("down", stat="STR", idea_bonus=0)
        self.assertTrue(res["success"])
        self.assertTrue(room.get("stairs_down_sealed"))
        self.assertTrue(eng._room_is_sealed(room))

    def test_seal_entrance_failure_leaves_open(self):
        game = self.fresh_game()
        eng = game.eng
        room = _room(eng, exits={"North": "0_0_-2"})
        eng.roll_dice = lambda *a, **k: 1
        res = eng.seal_entrance("North", stat="STR", idea_bonus=0)
        self.assertFalse(res["success"])
        self.assertEqual(room["exits"].get("North"), "0_0_-2")
        self.assertFalse(eng._room_is_sealed(room))
