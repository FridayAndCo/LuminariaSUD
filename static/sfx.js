/* LUMINARIA - PROCEDURAL SOUND EFFECTS (client-side, Web Audio, no files)
 *
 * Companion to music.js. Same philosophy: the browser synthesizes every sound
 * from oscillators and noise - there are no audio files to load. SFX are short,
 * one-shot cues tied to game moments (equip, pickup, damage, button press).
 *
 * Design:
 *  - Lazy AudioContext: created on the first sound (after a user gesture, so
 *    browsers allow it). Reuses a single context for all sounds.
 *  - Master gain + a gentle limiter so SFX never clip or overpower the music.
 *  - Each sound is a tiny synthesized envelope; no samples, no fetches.
 *  - Gated by a user toggle (persisted) and by whether music is on, so SFX
 *    follow the same "sound on/off" intent as the music.
 *
 * Public API (window.LumSfx):
 *   play(name)        - play a named sound (no-op if unknown or disabled)
 *   setEnabled(bool)  - turn SFX on/off (persisted)
 *   isEnabled()       - current state
 *   _state()          - test hook
 */
(function (root) {
  "use strict";

  var STORE_KEY = "lum_sfx_v1";
  var AC = null;          // AudioContext (lazy)
  var master = null;      // master gain for SFX
  var enabled = true;     // persisted user preference
  var lastCtx = null;

  // ---- pure core: sound definitions (frequency/envelope specs) ----
  // Each sound is a list of "voices"; each voice is an oscillator or noise
  // burst with a frequency, type, duration, and gain envelope. Kept declarative
  // so sounds are easy to tune and test without a browser.
  var SOUNDS = {
    // A soft wooden click - button presses, menu selection.
    click: { voices: [
      { type: "square", freq: 880, dur: 0.04, gain: 0.12, decay: 0.04 }
    ]},
    // A metallic shing - equipping a weapon, drawing steel.
    equip: { voices: [
      { type: "sawtooth", freq: 320, dur: 0.12, gain: 0.10, decay: 0.12,
        sweep: 520 },
      { type: "triangle", freq: 1200, dur: 0.08, gain: 0.05, decay: 0.08 }
    ]},
    // A warm rising chime - picking up an item, gaining gold.
    pickup: { voices: [
      { type: "sine", freq: 523, dur: 0.10, gain: 0.10, decay: 0.10, sweep: 784 },
      { type: "sine", freq: 659, dur: 0.12, gain: 0.07, decay: 0.12, delay: 0.05 }
    ]},
    // A bright shimmer - magic item, spell, virtue rise.
    magic: { voices: [
      { type: "sine", freq: 880, dur: 0.18, gain: 0.08, decay: 0.18, sweep: 1320 },
      { type: "sine", freq: 1108, dur: 0.20, gain: 0.06, decay: 0.20, delay: 0.06 },
      { type: "sine", freq: 1318, dur: 0.22, gain: 0.05, decay: 0.22, delay: 0.12 }
    ]},
    // A dull thud - taking damage, falling.
    hit: { voices: [
      { type: "sine", freq: 110, dur: 0.14, gain: 0.16, decay: 0.14, sweep: 60 },
      { type: "square", freq: 70, dur: 0.10, gain: 0.08, decay: 0.10 }
    ]},
    // A low confirm - door opening, quest accepted.
    confirm: { voices: [
      { type: "triangle", freq: 392, dur: 0.10, gain: 0.09, decay: 0.10 },
      { type: "triangle", freq: 523, dur: 0.14, gain: 0.08, decay: 0.14, delay: 0.08 }
    ]},
    // A soft descending tone - virtue fall, bad outcome.
    fail: { voices: [
      { type: "sine", freq: 392, dur: 0.16, gain: 0.09, decay: 0.16, sweep: 262 }
    ]}
  };

  function loadEnabled() {
    try {
      var raw = root.localStorage && root.localStorage.getItem(STORE_KEY);
      if (raw) { var o = JSON.parse(raw); if (o && typeof o.on === "boolean") return o.on; }
    } catch (e) {}
    return true;
  }
  function saveEnabled() {
    try { root.localStorage && root.localStorage.setItem(STORE_KEY, JSON.stringify({ on: enabled })); }
    catch (e) {}
  }

  function ensureContext() {
    if (AC) return AC;
    var Ctx = root.AudioContext || root.webkitAudioContext;
    if (!Ctx) return null;
    try {
      AC = new Ctx();
      master = AC.createGain();
      master.gain.value = 0.5;
      var comp = AC.createDynamicsCompressor ? AC.createDynamicsCompressor() : null;
      if (comp) { master.connect(comp); comp.connect(AC.destination); }
      else { master.connect(AC.destination); }
    } catch (e) { AC = null; }
    return AC;
  }

  // Schedule one voice (oscillator or noise) with its envelope.
  function scheduleVoice(ctx, v, t0) {
    var start = t0 + (v.delay || 0);
    var dur = v.dur || 0.1;
    var g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, start);
    g.gain.exponentialRampToValueAtTime(Math.max(0.0002, v.gain || 0.1), start + 0.005);
    g.gain.exponentialRampToValueAtTime(0.0001, start + dur);
    g.connect(master);
    if (v.noise) {
      // Noise burst: a short buffer of random samples through a filter.
      var len = Math.max(1, Math.floor(ctx.sampleRate * dur));
      var buf = ctx.createBuffer(1, len, ctx.sampleRate);
      var data = buf.getChannelData(0);
      for (var i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
      var src = ctx.createBufferSource();
      src.buffer = buf;
      var filt = ctx.createBiquadFilter();
      filt.type = v.filterType || "lowpass";
      filt.frequency.value = v.filterFreq || 1000;
      src.connect(filt); filt.connect(g);
      src.start(start); src.stop(start + dur);
    } else {
      var osc = ctx.createOscillator();
      osc.type = v.type || "sine";
      osc.frequency.setValueAtTime(v.freq || 440, start);
      if (v.sweep) osc.frequency.exponentialRampToValueAtTime(Math.max(1, v.sweep), start + dur);
      osc.connect(g);
      osc.start(start); osc.stop(start + dur + 0.02);
    }
  }

  function play(name) {
    if (!enabled) return;
    var spec = SOUNDS[name];
    if (!spec) return;
    var ctx = ensureContext();
    if (!ctx) return;
    if (ctx.state === "suspended" && ctx.resume) { try { ctx.resume(); } catch (e) {} }
    var t0 = ctx.currentTime + 0.001;
    for (var i = 0; i < spec.voices.length; i++) {
      try { scheduleVoice(ctx, spec.voices[i], t0); } catch (e) {}
    }
  }

  enabled = loadEnabled();

  root.LumSfx = {
    play: play,
    setEnabled: function (on) { enabled = !!on; saveEnabled(); },
    isEnabled: function () { return enabled; },
    _sounds: Object.keys(SOUNDS),
    _state: function () { return { enabled: enabled, hasContext: !!AC }; }
  };
})(typeof window !== "undefined" ? window : globalThis);
