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
"""api.py - web API for LuminariaSUD (single + multiplayer "Caller" model).

The game is a single-threaded "actor": one Game instance is driven by one
worker thread through Game.process_command(). A web (or any HTTP) client talks
JSON to FastAPI endpoints and never touches stdin.

Because the game's combat/conversation loops block on input(), the worker can
pause mid-command waiting on a prompt; the client streams new lines via
/events?cursor=N and answers the prompt via /answer - so one logical command
may span many HTTP round-trips without deadlocking.

Multiplayer ("Caller" / satellite model, Option B): the single-player
character does NOT carry over. There are two modes with separate saves:

  * single - the classic one-character run (state/player_state.json).
  * multi  - a fixed 4-roster (P1-P4) under state/mp/. P1 is the Caller (the
             actor). P2..P(N-1) are satellites: co-located at the Caller's
             position, engine-affecting combatants. The MP world persists
             across sessions (state/mp/world_map.json) and resumes.

Satellite actions do NOT go through the game worker (which is busy mid-turn):
they are small, thread-safe calls - lock-in (buffered, drained into the next
combat turn) and a chat bus (a thread-safe append to the event log). The host
browser is the Caller session; non-host browsers claim a satellite slot and
their lock-in/chat are tagged with it.

Run:  python3 api.py            (http://127.0.0.1:8090)
      python3 api.py --port 9000 --no-narrate
"""

import argparse
import json
import os
import sys
import threading

import engine as E
import io_layer
import ui
import luminaria as L
try:
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles
    from pydantic import BaseModel
except ImportError as _e:  # friendly hint instead of a raw traceback
    import sys
    sys.stderr.write(
        "\n[LuminariaSUD] The web server needs a few Python packages that\n"
        "aren't installed yet ({}).\n\n"
        "    pip install -r requirements.txt\n\n"
        "Tip: terminal mode needs none of these - just run\n"
        "    python3 luminaria.py\n\n".format(_e)
    )
    sys.exit(1)

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
STATE_DIR = os.path.join(BASE, "state")
LAUNCH_FILE = os.path.join(STATE_DIR, "launch.json")


# ---- launch mode persistence (so a restart resumes the same mode) ----
def _load_launch():
    cfg = {"mode": "single", "party_size": E.MP_MAX}
    if os.path.exists(LAUNCH_FILE):
        try:
            with open(LAUNCH_FILE) as f:
                cfg.update(json.load(f))
        except json.JSONDecodeError:
            pass
    cfg["mode"] = "multi" if cfg.get("mode") == "multi" else "single"
    cfg["party_size"] = max(1, min(E.MP_MAX, int(cfg.get("party_size", E.MP_MAX))))
    return cfg


def _save_launch(mode, party_size):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(LAUNCH_FILE, "w") as f:
        json.dump({"mode": mode, "party_size": party_size}, f, indent=4)


# ---- game builder (mode is fixed before the engine is constructed) ----
def _build_game(mode, party_size):
    E.set_mode(mode)
    cfg = L.load_cfg()
    game = L.Game(cfg)
    if mode == "multi":
        game.eng.load_satellites(party_size)
        E.save_mp_config({"mode": "multi", "party_size": party_size})
    return game


# ---- shared game state (the actor) ----
QIO = io_layer.QueueIO()
ui.set_sink(QIO)

_GAME = {"game": None, "mode": "single", "party_size": E.MP_MAX}
_launch = _load_launch()
_GAME["mode"] = _launch["mode"]
_GAME["party_size"] = _launch["party_size"]
_GAME["game"] = _build_game(_launch["mode"], _launch["party_size"])
_notice = _GAME["game"].narration_notice()
if _notice:
    QIO.emit("warn", _notice)


def _current_game():
    return _GAME["game"]


_lock = threading.RLock()        # guards GAME mutation + snapshot reads
_gate = threading.Lock()         # guards the busy flag only (never held during a prompt)
_busy = False
_last_snapshot = None
# cooperative slot registry: slot -> client id (host browser claims P1).
_claims = {}


def _set_busy(v):
    global _busy
    _busy = v


def _presentation_cfg():
    """v0.8.17: the presentation pacing knobs (beat_ms / beat_enabled) for the
    web reveal queue. Read from the merged config so a config.json override
    wins over DEFAULT_CFG. Returned on every /api/events poll so the browser
    always has a fresh value (no separate round-trip)."""
    try:
        cfg = L.load_cfg()
        pres = cfg.get("presentation", {}) or {}
        beat_ms = int(pres.get("beat_ms", 400))
        beat_enabled = bool(pres.get("beat_enabled", True))
    except Exception:
        beat_ms, beat_enabled = 400, True
    return {"beat_ms": beat_ms, "beat_enabled": beat_enabled}


def _snapshot_safe():
    """Snapshot only when the worker isn't mid-command (avoids torn reads).

    A snapshot() crash must NOT 500 the poll path (the browser would loop on a
    dead endpoint). On an exception we return the LAST GOOD snapshot and log a
    readable warning, so the UI keeps rendering and the crash is visible.
    """
    global _last_snapshot
    if _lock.acquire(blocking=False):
        try:
            _last_snapshot = _current_game().snapshot()
        except Exception as e:
            import traceback
            traceback.print_exc()
            QIO.emit("bad", f"(snapshot error: {e})")
            # fall through: return the previous last-good _last_snapshot
        finally:
            _lock.release()
    return _last_snapshot


def _publish_snapshot():
    """Read a fresh snapshot WITHOUT the exclusive lock and store it as the
    last-good snapshot.

    This is only safe at a point where the engine is NOT mutating - i.e. the
    worker is blocked in QIO.prompt() waiting for player input. At that moment
    the game state is stable, so a lock-free read is consistent. This is how the
    web Room panel + HP bar stay live during a long command (combat in
    particular): the worker holds _lock for the whole command, so _snapshot_safe
    would otherwise return a frozen pre-combat snapshot. Wired as
    QIO.pre_prompt_hook so it fires right before the worker blocks on a prompt.
    """
    global _last_snapshot
    try:
        _last_snapshot = _current_game().snapshot()
    except Exception as e:
        import traceback
        traceback.print_exc()
        # Keep the previous last-good snapshot on error; do not 500 the worker.


QIO.pre_prompt_hook = _publish_snapshot


# ---- worker thread ----
def _worker():
    global _busy
    while True:
        text = _jobs.get()
        _set_busy(True)
        game = _current_game()  # a command runs to completion on its own game
        try:
            with _lock:
                game.process_command(text)
        except Exception as e:  # never let the actor die on a bad command
            QIO.emit("bad", f"(api error: {e})")
        finally:
            _set_busy(False)
        _jobs.task_done()


import queue  # noqa: E402
_jobs = queue.Queue()
_thread = threading.Thread(target=_worker, daemon=True)
_thread.start()


def _log_thread_crash(args):
    """Background-thread crash hook: log the full traceback so a worker (or
    any daemon) death is readable on the server, not a silent too-fast loop."""
    import traceback
    sys.stderr.write(f"[api] thread crashed: {args.exc_value}\n")
    traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)
    sys.stderr.flush()


# threading.excepthook covers threading.Thread; sys.excepthook covers the main
# thread. Both funnel to the same readable logger.
threading.excepthook = _log_thread_crash
sys.excepthook = _log_thread_crash


# ---- models ----
class Cmd(BaseModel):
    text: str = ""


class Ans(BaseModel):
    text: str = ""


class ModeSel(BaseModel):
    mode: str = "single"          # "single" | "multi"
    party_size: int = E.MP_MAX    # 1..4 (multi only)


class LockinReq(BaseModel):
    slot: str = ""
    action: str = "pass"          # "fight" | "pass" | "none"


class ActionReq(BaseModel):
    slot: str = ""
    text: str = ""                # the satellite's freeform action


class ChatReq(BaseModel):
    slot: str = ""
    text: str = ""


class TransferReq(BaseModel):
    slot: str = ""
    item: str = "gold"
    qty: int = 1
    direction: str = "to"         # "to" (Caller -> sat) | "from" (sat -> Caller)


class HaulReq(BaseModel):
    item: str = ""
    qty: int = 1
    direction: str = "load"       # "load" (pack -> haul) | "unload" (haul -> pack)


class TradeReq(BaseModel):
    slot: str = "P1"
    item: str = ""
    action: str = "buy"           # "buy" | "sell"
    qty: int = 1


class ClaimReq(BaseModel):
    slot: str = ""
    client_id: str = ""


# ---- app ----
app = FastAPI(title="LuminariaSUD API", version="0.8.20")

# Serve generated images as static files (v0.4.9 image gen)
from pathlib import Path as _Path
_IMG_DIR = _Path("state/images")
_IMG_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(_IMG_DIR)), name="images")

# Serve static assets (procedural music engine, v0.5.1)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc):
    """Catch ALL unhandled endpoint errors (trade/lockin/action/transfer/etc)
    and return a 500 with a READABLE detail line instead of a raw traceback.
    The crash is logged with a full traceback so it is readable, not a too-fast
    loop, and the browser degrades to a warning rather than a dead 500."""
    import traceback
    traceback.print_exc()
    QIO.emit("bad", f"(api error: {exc})")
    return JSONResponse(status_code=500,
                        content={"detail": f"server error: {exc}"})


@app.get("/", response_class=HTMLResponse)
def index(legacy: bool = False):
    # The Phase 1 test harness stays reachable at /?legacy=1.
    fname = "legacy.html" if legacy and os.path.exists(os.path.join(STATIC, "legacy.html")) else "index.html"
    path = os.path.join(STATIC, fname)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    return "<h1>LuminariaSUD API</h1><p>See /docs. POST /api/command {text}.</p>"


@app.get("/api/state")
def state():
    # Check if image generation is enabled
    import image_gen
    img_cfg = image_gen.load_config()
    img_enabled = img_cfg is not None
    
    return JSONResponse({
        "snapshot": _snapshot_safe(),
        "busy": _busy,
        "awaiting_prompt": QIO.awaiting_prompt,
        "prompt": QIO._prompt_text if QIO.awaiting_prompt else None,
        "mode": _GAME["mode"],
        "party_size": _GAME["party_size"],
        "image_gen_enabled": img_enabled,
    })


@app.get("/api/events")
def events(cursor: int = 0):
    evs, new_cursor = QIO.poll(cursor)
    # Check if image generation is enabled
    import image_gen
    img_cfg = image_gen.load_config()
    img_enabled = img_cfg is not None
    
    return JSONResponse({
        "events": evs,
        "cursor": new_cursor,
        "busy": _busy,
        "awaiting_prompt": QIO.awaiting_prompt,
        "prompt": QIO._prompt_text if QIO.awaiting_prompt else None,
        "mode": _GAME["mode"],
        "party_size": _GAME["party_size"],
        "image_gen_enabled": img_enabled,
        "presentation": _presentation_cfg(),
        # Always send a snapshot so the panels stay live DURING a command -
        # combat in particular runs for many turns inside one _busy worker
        # call, and the player must see their HP bar move as blows land.
        # _snapshot_safe() is exception-guarded (returns the last-good
        # snapshot on error) and reads authoritative engine state, so a
        # mid-command snapshot is always a consistent view.
        "snapshot": _snapshot_safe(),
    })


@app.post("/api/command")
def command(cmd: Cmd):
    text = (cmd.text or "").strip()
    if not text:
        raise HTTPException(400, "empty command")
    with _gate:
        if _busy:
            raise HTTPException(409, "busy - a command is already running")
        _set_busy(True)
    _jobs.put(text)
    return JSONResponse({"started": True, "text": text})


@app.post("/api/answer")
def answer(ans: Ans):
    if not QIO.awaiting_prompt:
        raise HTTPException(409, "no prompt is waiting")
    QIO.answer_prompt((ans.text or "").strip())
    return JSONResponse({"answered": True})


@app.post("/api/reset")
def reset():
    """Abandon the run and reset to defaults (bypasses the CLI confirm prompt).
    In multi mode the satellites are reset to fresh characters too."""
    with _gate:
        if _busy:
            raise HTTPException(409, "busy")
        _set_busy(True)
    try:
        with _lock:
            game = _current_game()
            game.eng.reset_game()
            game.insight = game.insight_max
            game.last_narration = None
            QIO.emit("say", "The world dissolves and reknits itself at the Temple of Radiance.")
            snap = game.snapshot()
    finally:
        _set_busy(False)
    return JSONResponse({"reset": True, "snapshot": snap})


# ---- multiplayer: mode / party selection ----
@app.post("/api/mode")
def set_mode(m: ModeSel):
    """Launch a new session in the chosen mode. 'single' = the classic run;
    'multi' = the fixed 4-roster with a party of 1..4 (P1 always the Caller).
    Rebuilds the actor and persists the launch choice (MP world resumes)."""
    mode = "multi" if (m.mode or "").lower() == "multi" else "single"
    party_size = max(1, min(E.MP_MAX, int(m.party_size or E.MP_MAX)))
    with _gate:
        if _busy:
            raise HTTPException(409, "busy - wait for the current command")
        _set_busy(True)
    try:
        with _lock:
            game = _build_game(mode, party_size)
            _GAME["game"] = game
            _GAME["mode"] = mode
            _GAME["party_size"] = party_size
            _save_launch(mode, party_size)
            if mode == "multi":
                if party_size >= 2:
                    QIO.emit("say", f"Multiplayer session: party of {party_size} "
                                    f"(P1 is the Caller; P2..P{party_size-1} are satellites).")
                else:
                    QIO.emit("say", "Multiplayer session: you are the Caller alone "
                                    "(no satellites this run).")
            else:
                QIO.emit("say", "Single-player session: the classic one-character run.")
            snap = game.snapshot()
    finally:
        _set_busy(False)
    return JSONResponse({"mode": mode, "party_size": party_size, "snapshot": snap})


# ---- first-run setup wizard (v0.8.5) ----
# The game plays fine without an LLM (the engine resolves everything; only the
# prose goes flat). This wizard exists so a fresh player is never staring at a
# placeholder config.json: point it at a real endpoint, or explicitly choose to
# play without a narrator. Purely additive - if the config is already valid the
# wizard never appears (see /api/setup/status).

class SetupTest(BaseModel):
    api_url: str = ""
    model: str = ""
    api_key: str = "none"


class SetupSave(BaseModel):
    api_url: str = ""
    model: str = ""
    api_key: str = "none"
    narrate: bool = True


def _setup_status():
    """needs_setup = the player has never completed the wizard AND the LLM is
    not configured. A valid config (real URL) never triggers the wizard, even
    without the setup_complete flag - existing users are never pestered."""
    cfg = L.load_cfg()
    if cfg.get("setup_complete", False):
        return {"needs_setup": False, "configured": L.llm_configured(cfg), "config": cfg}
    return {"needs_setup": not L.llm_configured(cfg),
            "configured": L.llm_configured(cfg), "config": cfg}


@app.get("/api/setup/status")
def setup_status():
    return JSONResponse(_setup_status())


@app.post("/api/setup/test")
def setup_test(t: SetupTest):
    """Probe an endpoint: GET {api_url}/models first (fast, lists models);
    fall back to a 1-token chat completion for servers without /models."""
    url = (t.api_url or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "endpoint must start with http:// or https://")
    import urllib.request
    import urllib.error
    headers = {"Content-Type": "application/json"}
    key = (t.api_key or "").strip()
    if key and key.lower() != "none":
        headers["Authorization"] = f"Bearer {key}"
    # 1) /models probe
    try:
        req = urllib.request.Request(url + "/models", headers=headers)
        with urllib.request.urlopen(req, timeout=6) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        models = [m.get("id", "") for m in (data.get("data") or []) if m.get("id")]
        return JSONResponse({"ok": True, "models": models[:20]})
    except Exception:
        pass
    # 2) minimal chat completion fallback
    try:
        body = json.dumps({
            "model": (t.model or "default").strip(),
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1, "stream": False,
        }).encode("utf-8")
        req = urllib.request.Request(url + "/chat/completions", data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
        return JSONResponse({"ok": True, "models": []})
    except urllib.error.HTTPError as e:
        return JSONResponse({"ok": False, "error": f"server replied {e.code} - check the URL and model name"})
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"could not reach the endpoint ({type(e).__name__})"})


@app.post("/api/setup/save")
def setup_save(s: SetupSave):
    """Merge the wizard's choices into config.json (preserving every other
    key) and mark setup complete. The running actor keeps its old config
    until the next /api/mode launch, which reloads config.json fresh."""
    cfg = L.load_cfg()
    url = (s.api_url or "").strip()
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(400, "endpoint must start with http:// or https://")
    cfg["api_url"] = url
    cfg["model"] = (s.model or "").strip()
    cfg["api_key"] = (s.api_key or "none").strip() or "none"
    cfg["narrate"] = bool(s.narrate)
    cfg["setup_complete"] = True
    try:
        with open(L.CFG_FILE, "w") as f:
            json.dump(cfg, f, indent=2)
            f.write("\n")
    except OSError as e:
        raise HTTPException(500, f"could not write config.json: {e}")
    return JSONResponse({"ok": True, **_setup_status()})


# ---- multiplayer: satellite lock-in (thread-safe, NOT through the worker) ----
@app.post("/api/lockin")
def lockin(lk: LockinReq):
    """A satellite locks in its next-turn action ('fight'/'pass'). The action
    is buffered and drained into the next combat turn; no input == pass, so
    the game never waits. The Caller sees who is ready via /api/roster."""
    slot = (lk.slot or "").upper()
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    with _lock:
        ok, msg = _current_game().sat_set_lockin(slot, lk.action)
    QIO.emit("say" if ok else "warn", f"[{slot}] {msg}")
    return JSONResponse({"ok": ok, "message": msg})


# ---- multiplayer: satellite freeform action (thread-safe buffer, NOT the worker) ----
@app.post("/api/action")
def action(a: ActionReq):
    """A satellite (a FULL player) posts a freeform action to resolve on the
    next turn. It is buffered and resolved through the party LLM bound to the
    satellite's OWN PlayerState (its own inventory/stats/gold). The Caller's
    command resolves first, so conflicts resolve in the Caller's favor; a
    satellite cannot move the party."""
    slot = (a.slot or "").upper()
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    with _lock:
        ok, msg = _current_game().sat_set_action(slot, a.text)
    QIO.emit("say" if ok else "warn", f"[{slot}] {msg}")
    return JSONResponse({"ok": ok, "message": msg})


# ---- multiplayer: chat bus (thread-safe append, NOT through the worker) ----
@app.post("/api/chat")
def chat(c: ChatReq):
    """A satellite (or the Caller) posts a line to the shared feed. This is a
    plain append to the event log - the LLM/engine never reads it, it is the
    players talking to each other."""
    slot = (c.slot or "").upper()
    text = (c.text or "").strip()
    if not text:
        raise HTTPException(400, "empty message")
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    QIO.emit("say", f"{slot}: {text}")
    return JSONResponse({"ok": True})


# ---- multiplayer: transfer gear/gold (Caller-only op, thread-safe) ----
@app.post("/api/transfer")
def transfer(t: TransferReq):
    """Move an item or 'gold' between the Caller and a satellite. Only the
    Caller holds keys/inn-key; a satellite carries gear + gold."""
    slot = (t.slot or "").upper()
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    direction = "from" if (t.direction or "").lower() == "from" else "to"
    with _lock:
        res = _current_game().eng.transfer(slot, t.item, t.qty, direction)
    QIO.emit("say" if res.get("success") else "warn", res.get("message", str(res)))
    return JSONResponse(res)


# ---- v0.7.18: the haul compartment (a second storage from owned haulers) ----
@app.post("/api/haul")
def haul(t: HaulReq):
    """Move an item between the pack and the haul compartment. 'load' moves
    pack -> haul; 'unload' moves haul -> pack. The haul is only reachable at
    z >= 0 (town / overworld) - underground the vehicle is parked at the
    entrance. This is IMMEDIATE (thread-safe), like /api/trade."""
    direction = (t.direction or "load").lower()
    if direction not in ("load", "unload"):
        raise HTTPException(400, "direction must be 'load' or 'unload'")
    item = (t.item or "").strip()
    if not item:
        raise HTTPException(400, "empty item")
    with _lock:
        p = _current_game().eng.player
        res = (p.load_haul(item, t.qty) if direction == "load"
               else p.unload_haul(item, t.qty))
    QIO.emit("say" if res.get("success") else "warn", res.get("message", str(res)))
    return JSONResponse(res)


# ---- multiplayer: shop freely (IMMEDIATE, thread-safe - NOT buffered, NOT the worker) ----
@app.post("/api/trade")
def trade(t: TradeReq):
    """A satellite (or the Caller) trades with the merchant in the current room,
    on its OWN pack - its own gold in, its own inventory out. This is IMMEDIATE
    (thread-safe, not buffered): it does not wait for the Caller's next turn, so
    a satellite shops freely without blocking on the Caller. The acting player is
    the slot (P1 = the Caller, P2..P4 = a satellite acting on its own pack)."""
    slot = (t.slot or "P1").upper()
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    action = (t.action or "buy").lower()
    if action not in ("buy", "sell"):
        raise HTTPException(400, "action must be 'buy' or 'sell'")
    item = (t.item or "").strip()
    if not item:
        raise HTTPException(400, "empty item")
    with _lock:
        game = _current_game()
        # The acting PlayerState: the Caller for P1, the satellite otherwise.
        actor = game.eng.player if slot == "P1" else game.eng.satellite_by_slot(slot)
        if actor is None:
            raise HTTPException(400, f"{slot} is not in this party")
        res = game.eng.trade_item(item, action, t.qty, actor)
    QIO.emit("say" if res.get("success") else "warn", f"[{slot}] {res.get('message', str(res))}")
    return JSONResponse(res)


# ---- multiplayer: roster + cooperative slot claims ----
@app.get("/api/roster")
def roster():
    """The party roster (C4 Caller visibility) plus which slots a browser has
    claimed. The host browser is the Caller (P1); others claim P2..P4."""
    with _lock:
        rows = _current_game().sat_roster()
    return JSONResponse({"party": rows, "mode": _GAME["mode"],
                         "party_size": _GAME["party_size"], "claims": dict(_claims)})


@app.post("/api/claim")
def claim(req: ClaimReq):
    slot = (req.slot or "").upper()
    if slot not in E.MP_SLOTS:
        raise HTTPException(400, f"{slot} is not a valid slot")
    cid = (req.client_id or "").strip()
    if not cid:
        raise HTTPException(400, "client_id required")
    _claims[slot] = cid
    return JSONResponse({"claimed": True, "slot": slot, "client_id": cid})


@app.post("/api/release")
def release(req: ClaimReq):
    slot = (req.slot or "").upper()
    cid = (req.client_id or "").strip()
    if _claims.get(slot) == cid:
        _claims.pop(slot, None)
    return JSONResponse({"released": True, "slot": slot})


# --- Image generation endpoints (v0.4.9, optional) ---

class ImageGenReq(BaseModel):
    prompt: str
    type: str = "background"  # background, npc, monster, player, item
    npc_name: str = ""
    monster_name: str = ""
    room_context: str = ""
    # v0.8.7: on-demand inventory item icons. item_name drives the prompt;
    # seed makes each "new image" press a distinct re-roll (the cache key
    # includes it, so re-rolls don't return the same picture).
    item_name: str = ""
    seed: int = -1
    # v0.8.7: background caching by room/floor. bg_key is "room:<id>" (town /
    # overworld, one background per room) or "floor:<z>" (dungeon, one
    # background per level). When present, the generated background is stored
    # under that key and reused on every revisit - no per-visit regeneration.
    bg_key: str = ""


@app.get("/api/version")
def get_version():
    """Return API version for debugging. v0.7.25: derived from the app's
    own version - the old hardcoded literal went stale and lied."""
    import time as _time
    return {"version": app.version,
            "timestamp": _time.strftime("%Y-%m-%dT%H:%M:%S")}

def _find_npc_visual(name, npcs_data=None, world=None, player=None):
    """v0.7.25: (description, traits_str) for an NPC by name.

    Searches data/npcs.json first, then the world's Backrooms Provider
    roster (world.providers) - Providers are rolled per-world and live
    nowhere in npcs.json, so without this fallback their portraits fall
    through to the generic default prompt. v0.8.2: a third fallback
    searches the Caller's hirelings (player.data["hirelings"], whose
    rolled appearance + role would otherwise miss the same way).
    Returns ("", "") when the name matches nothing. npcs_data/world/player
    are injectable for tests.
    """
    import json as _json
    target = (name or "").lower().strip()
    if not target:
        return "", ""
    if npcs_data is None:
        try:
            npcs_data = _json.loads(_Path("data/npcs.json").read_text())
        except Exception:
            npcs_data = {}
    for npc in (npcs_data or {}).values():
        if npc.get("name", "").lower().strip() == target:
            traits = npc.get("traits", [])
            return npc.get("description", ""), (", ".join(traits) if traits else "")
    if world is None:
        try:
            world = _current_game().eng.world
        except Exception:
            world = None
    for prov in (getattr(world, "providers", None) or []):
        if prov.get("name", "").lower().strip() == target:
            traits = prov.get("traits", [])
            return prov.get("description", ""), (", ".join(traits) if traits else "")
    # v0.8.2: the Caller's hirelings live in player.data["hirelings"] (name +
    # rolled appearance + role) - nowhere in npcs.json or world.providers, so
    # without this fallback their portraits fall through to the generic default
    # prompt (the same bug class as the v0.7.25 Provider fix).
    if player is None:
        try:
            player = _current_game().eng.player
        except Exception:
            player = None
    if player is not None:
        try:
            hirelings = player.data.get("hirelings", []) or []
        except Exception:
            hirelings = []
        for h in hirelings:
            if h.get("name", "").lower().strip() == target:
                role = h.get("role", "")
                traits = [role] if role else []
                return h.get("appearance", ""), (", ".join(traits))
    # v0.8.18: procedural peasants (and any NPC placed in town rooms) live in
    # world.town_rooms[*]["_npc_keys"] as dicts - nowhere in npcs.json,
    # providers, or hirelings. Without this fallback their portraits fall
    # through to the generic default prompt (everyone looks the same).
    if world is None:
        try:
            world = _current_game().eng.world
        except Exception:
            world = None
    if world is not None:
        try:
            town_rooms = getattr(world, "town_rooms", None) or {}
        except Exception:
            town_rooms = {}
        for _rid, _room in town_rooms.items():
            npc_keys = _room.get("_npc_keys") or {}
            for _npc in npc_keys.values():
                # _npc_keys values are dicts with name/description/traits.
                if isinstance(_npc, dict):
                    npc_nm = (_npc.get("name") or "").lower().strip()
                else:
                    npc_nm = (getattr(_npc, "name", "") or "").lower().strip()
                if npc_nm == target:
                    if isinstance(_npc, dict):
                        desc = _npc.get("description", "") or ""
                        traits = _npc.get("traits", None) or []
                    else:
                        desc = getattr(_npc, "description", "") or ""
                        traits = getattr(_npc, "traits", None) or []
                    traits_str = ", ".join(traits) if isinstance(traits, (list, tuple)) else str(traits)
                    return desc, traits_str
    return "", ""


@app.post("/api/image/generate")
def image_generate(req: ImageGenReq):
    """Generate an image (background, NPC portrait, monster portrait, player portrait)."""
    import image_gen
    cfg = image_gen.load_config()
    if not cfg:
        return JSONResponse({"success": False, "error": "Image generation is disabled."})
    
    # Build the prompt based on type
    if req.type == "background":
        # Use LLM to generate a detailed environment description
        if not req.prompt:
            try:
                from llm import LLMClient
                import json as _json
                game_cfg = _json.loads(_Path("config.json").read_text())
                llm = LLMClient(api_url=game_cfg.get("api_url"), model=game_cfg.get("model"))
                # Try to get room context from the request
                room_context = getattr(req, "room_context", "") or ""
                system_msg = "You are a prompt engineer for image generation. Create a detailed, natural language description for an image generator. Focus on atmosphere, lighting, architecture, and environmental details. Be specific and vivid. Do not use tag-style prompts. Output only the description, no preamble."
                user_msg = f"Create a detailed visual description for a background environment. Context: {room_context or 'a medieval dark fantasy setting'}. Style: painterly, atmospheric, no characters or monsters."
                reply = llm.chat([{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}], max_tokens=200)
                if "error" not in reply and reply.get("content"):
                    prompt = reply["content"].strip()
                else:
                    prompt = cfg["default_prompts"]["background"]
            except Exception as e:
                print(f"[image_gen] LLM background prompt failed: {e}")
                prompt = cfg["default_prompts"]["background"]
        else:
            prompt = req.prompt
        
        neg = cfg["negative_prompts"]["background"]
        res = cfg["resolution"]["background"]
        # v0.8.7: room/floor-keyed background cache. If this room/floor
        # already has a background, return it instantly (no LLM, no generation).
        bg_key = (req.bg_key or "").strip()
        if bg_key:
            import image_gen as _ig
            cached = _ig.get_cached_background(bg_key)
            if cached:
                import time as _time
                fname = _Path(cached).name
                return JSONResponse({
                    "success": True,
                    "image_path": cached,
                    "image_url": f"/images/{fname}?t={int(_time.time())}",
                    "cached": True,
                })
    elif req.type == "npc":
        # Use LLM to generate a rich, detailed prompt from NPC data
        npc_name = req.npc_name
        # v0.7.25: npcs.json first, then the world's Provider roster, so
        # Backrooms Providers get their rolled description (body, wardrobe,
        # manner) instead of the generic fallback prompt. v0.8.2: then the
        # Caller's hirelings, so hired portraits get their rolled appearance.
        npc_desc, npc_traits = _find_npc_visual(npc_name)
        
        # Build a detailed prompt using LLM if we have description data
        if npc_desc and not req.prompt:
            try:
                from llm import LLMClient
                import json as _json
                game_cfg = _json.loads(_Path("config.json").read_text())
                llm = LLMClient(api_url=game_cfg.get("api_url"), model=game_cfg.get("model"))
                system_msg = "You are a prompt engineer for image generation. Create a detailed, natural language description for an image generator. Focus on physical appearance, clothing, expression, and atmosphere. Be specific and vivid. Do not use tag-style prompts. Output only the description, no preamble."
                user_msg = f"Create a detailed visual description for a character portrait: {npc_name}. Description: {npc_desc}. Personality traits: {npc_traits}. Style: dark fantasy, painterly, vertical portrait composition."
                reply = llm.chat([{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}], max_tokens=200)
                if "error" not in reply and reply.get("content"):
                    prompt = reply["content"].strip()
                else:
                    prompt = f"{npc_desc}. {npc_name}. Dark fantasy portrait, painterly style."
            except Exception as e:
                print(f"[image_gen] LLM prompt generation failed: {e}")
                prompt = f"{npc_desc}. {npc_name}. Dark fantasy portrait, painterly style."
        else:
            prompt = req.prompt or cfg["default_prompts"]["npc_portrait"]
        
        neg = cfg["negative_prompts"]["all"]
        res = cfg["resolution"]["npc_portrait"]
    elif req.type == "monster":
        # Use LLM to generate a detailed monster description
        if not req.prompt:
            try:
                from llm import LLMClient
                import json as _json
                game_cfg = _json.loads(_Path("config.json").read_text())
                llm = LLMClient(api_url=game_cfg.get("api_url"), model=game_cfg.get("model"))
                system_msg = "You are a prompt engineer for image generation. Create a detailed, natural language description for an image generator. Focus on physical appearance, anatomy, texture, and menacing atmosphere. Be specific and vivid. Do not use tag-style prompts. Output only the description, no preamble."
                user_msg = f"Create a detailed visual description for a monster portrait: {req.monster_name}. Style: dark fantasy, painterly, vertical portrait composition, threatening atmosphere."
                reply = llm.chat([{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}], max_tokens=200)
                if "error" not in reply and reply.get("content"):
                    prompt = reply["content"].strip()
                else:
                    prompt = f"A detailed depiction of a {req.monster_name}. Dark fantasy monster portrait, painterly style."
            except Exception as e:
                print(f"[image_gen] LLM monster prompt failed: {e}")
                prompt = f"A detailed depiction of a {req.monster_name}. Dark fantasy monster portrait, painterly style."
        else:
            prompt = req.prompt
        
        neg = cfg["negative_prompts"]["all"]
        res = cfg["resolution"]["monster_portrait"]
    elif req.type == "player":
        prompt = req.prompt or cfg["default_prompts"]["player_portrait"]
        neg = cfg["negative_prompts"]["all"]
        res = cfg["resolution"]["player_portrait"]
    elif req.type == "item":
        # v0.8.7: on-demand inventory item icon. The prompt is composed from a
        # SWAPPABLE style template (data/image_gen_config.json default_prompts.
        # item_icon, with {item} filled in) + the item name - so the art style
        # is a mod: change the template and every item re-renders in the new
        # style. The seed makes re-rolls distinct (it rides in the prompt, so
        # the md5 cache key changes per roll).
        item = (req.item_name or req.prompt or "").strip()
        if not item:
            return JSONResponse({"success": False, "error": "No item name given."})
        template = cfg["default_prompts"].get(
            "item_icon",
            "A single {item}, centered, painted fantasy illustration, "
            "dark fantasy item art, hand painted, clean dark background.")
        prompt = template.replace("{item}", item)
        if req.seed is not None and req.seed >= 0:
            prompt += f" [variant {req.seed}]"
        neg = cfg["negative_prompts"].get("item", cfg["negative_prompts"]["all"])
        res = cfg["resolution"].get("item_icon", [384, 384])
    else:
        return JSONResponse({"success": False, "error": f"Unknown image type: {req.type}"})
    
    # Log the prompt for debugging
    print(f"[image_gen] type={req.type} prompt={prompt[:100]}...")
    
    result = image_gen.generate_image(prompt, neg, res, cfg["steps"], cfg["cfg_scale"])
    if result.get("success") and result.get("image_path"):
        # Convert filesystem path to URL path for the browser
        fname = _Path(result["image_path"]).name
        # Add timestamp to bust browser cache
        import time
        result["image_url"] = f"/images/{fname}?t={int(time.time())}"
        # v0.8.7: store a generated background under its room/floor key so
        # revisits reuse it instantly instead of regenerating.
        bg_key = (req.bg_key or "").strip()
        if req.type == "background" and bg_key:
            try:
                stored = image_gen.set_cached_background(bg_key, result["image_path"])
                sname = _Path(stored).name
                result["image_url"] = f"/images/{sname}?t={int(time.time())}"
            except Exception as e:
                print(f"[image_gen] could not cache background under {bg_key}: {e}")
        # A successful player portrait doubles as a self-description: fold the
        # prompt into the appearance field so conversation NPCs sense who they
        # are talking to. (The image itself is for the player's eyes; the text
        # is what the LLM can actually use.)
        if req.type == "player":
            try:
                game = _current_game()
                game.eng.player.data["appearance"] = prompt.strip()
                game.eng.player.save()
            except Exception as e:
                print(f"[image_gen] could not save player appearance: {e}")
    return JSONResponse(result)


@app.get("/api/image/cached")
def image_cached(prompt: str):
    """Check if an image is cached for this prompt."""
    import image_gen
    path = image_gen.get_cached_image(prompt)
    return JSONResponse({"cached": path is not None, "path": path})


@app.post("/api/image/clear")
def image_clear():
    """Clear all cached images."""
    import image_gen
    image_gen.clear_cache()
    return JSONResponse({"success": True})


class ClearBgReq(BaseModel):
    bg_key: str = ""


@app.post("/api/image/clear_bg")
def image_clear_bg(req: ClearBgReq):
    """v0.8.7: drop a single room/floor background from the cache (index +
    file). Called when the player regenerates or clears a background, so the
    old image is not restored on the next room entry."""
    import image_gen
    key = (req.bg_key or "").strip()
    if not key:
        return JSONResponse({"success": False, "error": "no bg_key"})
    image_gen.clear_background(key)
    return JSONResponse({"success": True})


def main():
    ap = argparse.ArgumentParser(description="LuminariaSUD web API (single + multiplayer)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--narrate", dest="narrate", action="store_true", default=None,
                    help="force LLM prose ON (default: from config.json - ON)")
    ap.add_argument("--no-narrate", dest="narrate", action="store_false",
                    help="force LLM prose OFF")
    args = ap.parse_args()
    if args.narrate is not None:
        _current_game().narrate_on = args.narrate
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
