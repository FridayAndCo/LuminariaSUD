"""v0.3.27: town entrance - the east link from The Lantern Close to The
Mortar & Pestle is severed (city walls to the east; this close will become
the town's initial entrance). A signpost at the close points north, to the
Luminaria City Gates."""
from tests.base import LuminariaTestCase


class TownEntranceTest(LuminariaTestCase):
    def _at_lantern_close(self):
        game = self.fresh_game()
        eng = game.eng
        eng.player.data["position"] = {"x": 0, "y": -2, "z": 0}
        eng.player.save()
        return game

    def test_east_link_severed(self):
        game = self._at_lantern_close()
        eng = game.eng
        res = eng.move_player("East")
        # No exit to the east -> blocked, position unchanged.
        self.assertIn("error", res)
        self.assertEqual(eng.player.data["position"], {"x": 0, "y": -2, "z": 0})

    def test_north_link_intact(self):
        game = self._at_lantern_close()
        eng = game.eng
        res = eng.move_player("North")
        self.assertNotIn("error", res)
        # North leads to the City Gates / Dungeon Entrance.
        self.assertEqual(eng.player.data["position"], {"x": 0, "y": -1, "z": 0})

    def test_mortar_has_no_west_to_close(self):
        game = self._at_lantern_close()
        eng = game.eng
        mortar = eng.world.town_rooms["1_-2_0"]
        self.assertNotIn("West", mortar.get("exits", {}))

    def test_signpost_points_north(self):
        game = self._at_lantern_close()
        eng = game.eng
        ctx = eng.get_scene_context()
        self.assertTrue(ctx.get("signpost"))
        self.assertIn("north", ctx["signpost"].lower())
        self.assertIn("Luminaria City Gates", ctx["signpost"])

    def test_signpost_in_room_view(self):
        import io as _io
        import contextlib as _ctx
        import ui
        game = self._at_lantern_close()
        eng = game.eng
        # Force the plain-text render path so we can capture stdout.
        prev_rich = ui.RICH
        ui.RICH = False
        buf = _io.StringIO()
        try:
            with _ctx.redirect_stdout(buf):
                ui.show_room(eng, exits_line="North")
        finally:
            ui.RICH = prev_rich
        rendered = buf.getvalue()
        self.assertIn("To Luminaria City Gates", rendered)
        self.assertIn("signpost", rendered)


if __name__ == "__main__":
    import unittest
    unittest.main()
