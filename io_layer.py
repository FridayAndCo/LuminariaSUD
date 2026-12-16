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

"""io_layer.py - swappable output/input sink for LuminariaSUD.

The game code (luminaria.py) never calls print()/input() directly; it goes
through ui.py, which routes here. That single seam is what lets the exact same
engine + game logic run under:

  * TerminalIO - the classic REPL (print / input), and
  * QueueIO    - the API server: outputs are buffered into a per-command
                 message list; prompts block on a queue until the web client
                 answers (used by the combat sub-loop, conversations, menus).

This is Phase 1 of the graphical refactor: no behaviour changes, one seam.
"""

import queue
import threading
import time


# v0.8.17: levels that represent a resolution moment worth a beat of weight
# in the terminal. debug plumbing never gets one. Mirrors the web BEAT_LEVELS.
_BEAT_LEVELS = {"say", "warn", "bad", "narration", "panel"}


class TerminalIO:
    """Passthrough sink - reproduces the old print()/input() behaviour.

    v0.8.17: a configurable "beat" pause between consecutive resolution lines
    so each moment lands with weight instead of arriving as a wall of text -
    the terminal counterpart to the web reveal queue. The FIRST line of a
    command prints instantly (so an action feels responsive); the beat separates
    it from the lines AFTER it. debug lines and the prompt reset the beat so a
    new command always starts clean. beat_ms/beat_enabled are set via
    configure() by the driver from config.json (presentation section)."""

    def __init__(self):
        self._beat_ms = 0.0        # seconds between beats (0 = no beat)
        self._beat_on = True       # master switch
        self._last_was_beat = False

    def configure(self, beat_ms, beat_enabled):
        """Set the terminal beat from the merged presentation config.
        beat_ms is milliseconds; beat_enabled is the master switch."""
        try:
            self._beat_ms = max(0.0, float(beat_ms) / 1000.0)
        except (TypeError, ValueError):
            self._beat_ms = 0.0
        self._beat_on = bool(beat_enabled)

    def _beat(self, level, debug):
        """Sleep before printing a beat-worthy line IF the previous line was
        also beat-worthy (i.e. there is a gap to create). Returns True if this
        line counts as a beat (so the caller updates _last_was_beat)."""
        is_beat = (not debug) and (level in _BEAT_LEVELS)
        if is_beat and self._last_was_beat and self._beat_on and self._beat_ms > 0:
            time.sleep(self._beat_ms)
        return is_beat

    def emit(self, level, text, debug=False):
        # debug is ignored here - the terminal always shows everything.
        is_beat = self._beat(level, debug)
        print(text)
        self._last_was_beat = is_beat

    def panel(self, kind, text, title=None, debug=False):
        # ui.py has already rendered the panel (rich or plain) and just hands
        # us finished text for the terminal. debug is ignored (always shown).
        is_beat = self._beat("panel", debug)
        print(text)
        self._last_was_beat = is_beat

    def prompt(self, text):
        # A prompt ends the previous command's output; the next command's first
        # line should land instantly, so reset the beat state.
        self._last_was_beat = False
        try:
            return input(text)
        except (EOFError, KeyboardInterrupt):
            print()
            return ""

    # TerminalIO is never driven by an external caller.
    def begin_command(self):
        pass

    def end_command(self):
        return []

    @property
    def awaiting_prompt(self):
        return False


class QueueIO:
    """Buffered, cursor-pollable sink for the API/actor thread.

    Every emit/panel/prompt is appended to a shared log with a monotonically
    increasing id, so a web client can poll /events?cursor=N and receive only
    the new lines since its last poll while a command is still running.

    If the game blocks in prompt() (combat sub-loop, conversations, menus),
    the prompt line is logged and the worker thread blocks until the client
    answers via answer_prompt() - the actor model that lets one blocking
    command span many HTTP round-trips.
    """

    def __init__(self):
        self.log = []
        self._id = 0
        self._buf = []
        self._prompt_q = queue.Queue()
        self._awaiting = False
        self._prompt_text = None
        # Set by the API to publish a fresh snapshot just before the worker
        # blocks on a prompt (a stable point - see prompt()).
        self.pre_prompt_hook = None
        # The chat bus + satellite lock-in append from API threads while the
        # worker thread is also emitting, so the log is guarded by a lock.
        self._lock = threading.RLock()

    def _append(self, entry):
        with self._lock:
            self._id += 1
            entry["id"] = self._id
            self.log.append(entry)
            self._buf.append(entry)
        return entry

    def begin_command(self):
        self._buf = []

    def end_command(self):
        return list(self._buf)

    def emit(self, level, text, debug=False):
        self._append({"level": level, "text": text, "debug": debug})

    def panel(self, kind, text, title=None, debug=False):
        self._append({"level": "panel", "kind": kind, "title": title,
                      "text": text, "debug": debug})

    def prompt(self, text):
        self._prompt_text = text
        self._append({"level": "prompt", "text": text})
        # Publish a fresh snapshot at this stable point (the engine is about to
        # block waiting for input, so nothing is mutating). This is how the web
        # Room panel + HP bar stay live during a long command like combat, which
        # otherwise holds the game lock and freezes _snapshot_safe.
        if self.pre_prompt_hook:
            try:
                self.pre_prompt_hook()
            except Exception:
                pass
        self._awaiting = True
        try:
            answer = self._prompt_q.get()
        finally:
            self._awaiting = False
        return answer

    def answer_prompt(self, text):
        # Log the answer so the web UI shows what the player actually typed
        # at each prompt. prompt() already logged the prompt line; this is
        # the matching input line (TerminalIO echoes natively, so this is
        # web-only parity - the combat "(c) >" parley prompt especially).
        self._append({"level": "answer", "text": text})
        self._prompt_q.put(text)

    @property
    def awaiting_prompt(self):
        return self._awaiting

    def poll(self, cursor=0):
        """Return (events_after_cursor, new_cursor)."""
        with self._lock:
            events = [e for e in self.log if e["id"] > cursor]
            new_cursor = self.log[-1]["id"] if self.log else 0
        return events, new_cursor
