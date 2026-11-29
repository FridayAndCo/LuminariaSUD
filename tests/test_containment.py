"""Regression: server error containment (v0.3.17).

A snapshot() crash must NOT 500 the poll path (the browser would loop on a
dead endpoint - the "looping too fast" symptom). And an unhandled endpoint
error (trade/lockin/action/transfer/chat/...) must return a READABLE 500,
not a raw traceback. Both are tested by calling the functions directly
(FastAPI TestClient needs httpx2, which is not installed).
"""
import asyncio
import json

from tests.base import LuminariaTestCase


class ContainmentTest(LuminariaTestCase):
    def test_snapshot_safe_returns_last_good_on_crash(self):
        import api
        game = self.fresh_game(mode="single", party_size=1)
        api._GAME["game"] = game
        good = api._snapshot_safe()
        self.assertIsNotNone(good)
        # Break snapshot(): it must raise.
        def boom():
            raise RuntimeError("boom")
        game.snapshot = boom
        # _snapshot_safe must NOT propagate - it returns the last-good snapshot.
        res = api._snapshot_safe()
        self.assertEqual(res, good)

    def test_unhandled_handler_returns_readable_500(self):
        import api
        exc = RuntimeError("trade blew up")
        resp = asyncio.run(api._unhandled_exception_handler(None, exc))
        self.assertEqual(resp.status_code, 500)
        body = json.loads(resp.body.decode())
        self.assertIn("trade blew up", body["detail"])
