/* ============================================================================
   LUMINARIA - PROCEDURAL MUSIC ENGINE  (client-side, Web Audio, no files)
   ============================================================================

   The browser composes and renders ALL music itself. There are no audio
   files and nothing to download: the server sends a tiny "music" context
   block in each snapshot (plane, theme, depth, combat, shrine, night, seed)
   and this engine turns it into an ambient soundscape.

   WHY IT SOUNDS THE SAME EVERY TIME
   ---------------------------------
   Every composition decision is drawn from a seeded PRNG keyed on the
   context's "seed" string (plane + floor theme + POI + room coords + depth).
   The same room always produces the same drone, chord motion, and melody -
   the same philosophy as the overworld ("a pure function of coords + seed").

   THE THREE LAYERS OF THIS FILE
   -----------------------------
   1. PURE CORE   - PRNG, scales, the MOODS table, motif + phrase planners.
                    No DOM, no Web Audio. Unit-testable in Node
                    (tests/music_js_test.js exercises all of it).
   2. AUDIO LAYER - builds a node graph per mood on one of two crossfade
                    buses. Mood changes ALWAYS fade out/in (never jarring).
   3. UI LAYER    - the header toggle + volume slider, persisted in
                    localStorage under "lum_music".

   TUNING GUIDE (for players, and for LLMs helping them)
   -----------------------------------------------------
   * Everything musical lives in CFG and MOODS below. Change a number,
     reload, hear the difference.
   * MIDI notes: 60 = middle C (C4). 38 = D2, 50 = D3, 62 = D4.
     Frequency = 440 * 2^((midi - 69) / 12).
   * SCALES are semitone patterns within an octave. "aeolian" = natural
     minor, "lydian" = major with a raised 4th (dreamy), "phrygian" =
     minor with a flat 2nd (ominous), "mixolydian" = major with a flat 7th
     (folk/bright-melancholy), "harmonic_minor" = minor with a raised 7th
     (dramatic).
   * Each MOOD has layers: drone (continuous bass bed), pad (slow chords),
     pluck (the melody voice), noise (wind/air bed), perc (combat only).
   * "gains" are relative 0..1 levels scaled by the master volume slider.
   * reverb.seconds/decay shape the convolution impulse (long + low decay =
     cavernous; short + fast = dry room).
   * The leitmotif: CFG.motifLen notes are seeded per location; the pluck
     layer states them, then wanders. Same place = same tune.

   BROWSER QUIET HOURS
   -------------------
   Browsers forbid audio before a user gesture, so the toggle button is the
   entry point. If music was saved "on", the context resumes on the first
   click/keypress anywhere on the page.
   ============================================================================ */
(function (root) {
"use strict";

/* ----------------------------------------------------------------------------
   1. PURE CORE - no DOM, no Web Audio. Safe to require() from Node tests.
   ---------------------------------------------------------------------------- */

/* --- seeded PRNG (xmur3 string hash + mulberry32) --- */
function hashString(str) {
  var h = 1779033703 ^ str.length;
  for (var i = 0; i < str.length; i++) {
    h = Math.imul(h ^ str.charCodeAt(i), 3432918353);
    h = (h << 13) | (h >>> 19);
  }
  return function () {
    h = Math.imul(h ^ (h >>> 16), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    h ^= h >>> 16;
    return h >>> 0;
  };
}

function mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeRng(seedStr) {
  var h = hashString(String(seedStr));
  return mulberry32(h());
}

/* --- scales: semitone offsets within an octave --- */
var SCALES = {
  aeolian:        [0, 2, 3, 5, 7, 8, 10],  // natural minor
  dorian:         [0, 2, 3, 5, 7, 9, 10],
  phrygian:       [0, 1, 3, 5, 7, 8, 10],  // flat 2nd - ominous
  mixolydian:     [0, 2, 4, 5, 7, 9, 10],  // flat 7th - folk-bright
  lydian:         [0, 2, 4, 6, 7, 9, 11],  // raised 4th - dreamy
  harmonic_minor: [0, 2, 3, 5, 7, 8, 11]   // raised 7th - dramatic
};

function mtof(midi) { return 440 * Math.pow(2, (midi - 69) / 12); }

/* Map a (possibly out-of-range) scale degree to a MIDI note.
   deg 0 = root; deg 7 = root + octave; deg -1 = scale step below root.
   "semis" is a raw semitone offset above root (the mood tables use 12 =
   one octave up for the melody voice, 24 for the shrine bells). */
function degToMidi(root, semis, scaleName, deg) {
  var sc = SCALES[scaleName] || SCALES.aeolian;
  var n = sc.length;
  var oct = Math.floor(deg / n);
  var idx = ((deg % n) + n) % n;
  return root + semis + 12 * oct + sc[idx];
}

/* --- the mood table: the heart of the tuning --- */
var MOODS = {
  dungeon: {
    label: "Dungeon",
    root: 38, scale: "aeolian", tempo: 48,           // D2, natural minor
    reverb: { seconds: 3.2, decay: 2.4, damp: 900 },
    drone: { on: true, intervals: [0, 7, 12], type: "sawtooth", cutoff: 220,
             gains: [0.06, 0.04, 0.03], detune: 7, lfoHz: 0.04, lfoDepth: 60 },
    pad: { on: true, gain: 0.026, chordSec: 16, type: "triangle", cutoff: 520,
           intervals: [0, 3, 7, 10], attack: 6 },
    pluck: { on: true, gain: 0.13, density: 0.30, decay: 2.4, type: "triangle",
             octave: 12, motif: true, cutoff: 2600,
             delay: { time: 0.5, feedback: 0.4, mix: 0.3 } },
    noise: { on: true, kind: "brown", gain: 0.022, cutoff: 380, lfoHz: 0.06, lfoDepth: 0.5 },
    perc: { on: false },
    night: { pluckDensity: 0.6 },
    duck: { depth: 0.5 }
  },
  dungeon_deep: {
    label: "Deep Dungeon",
    root: 36, scale: "phrygian", tempo: 42,          // C2, flat-2nd dread
    reverb: { seconds: 4.5, decay: 2.0, damp: 700 },
    drone: { on: true, intervals: [0, 1, 7], type: "sawtooth", cutoff: 180,
             gains: [0.06, 0.035, 0.04], detune: 9, lfoHz: 0.03, lfoDepth: 50 },
    pad: { on: true, gain: 0.024, chordSec: 20, type: "triangle", cutoff: 420,
           intervals: [0, 6, 10], attack: 7 },       // tritone - unease
    pluck: { on: true, gain: 0.12, density: 0.22, decay: 3.0, type: "sine",
             octave: 12, motif: true, cutoff: 2000,
             delay: { time: 0.6, feedback: 0.45, mix: 0.35 } },
    noise: { on: true, kind: "brown", gain: 0.03, cutoff: 300, lfoHz: 0.04, lfoDepth: 0.6 },
    perc: { on: false },
    night: { pluckDensity: 0.6 },
    duck: { depth: 0.55 }
  },
  town: {
    label: "Town",
    root: 50, scale: "mixolydian", tempo: 64,        // D3, folk-bright
    reverb: { seconds: 1.5, decay: 2.8, damp: 2300 },
    drone: { on: true, intervals: [0, 7], type: "triangle", cutoff: 420,
             gains: [0.032, 0.022], detune: 4, lfoHz: 0.05, lfoDepth: 30 },
    pad: { on: true, gain: 0.024, chordSec: 12, type: "triangle", cutoff: 950,
           intervals: [0, 4, 7, 11, 14], attack: 4 }, // maj9 - fuller, warmer
    pluck: { on: true, gain: 0.16, density: 0.46, decay: 1.4, type: "triangle",
             octave: 12, motif: true, cutoff: 3200,
             delay: { time: 0.35, feedback: 0.3, mix: 0.22 } },
    noise: { on: true, kind: "brown", gain: 0.014, cutoff: 520,
             lfoHz: 0.05, lfoDepth: 0.4 },            // hearth / street murmur
    perc: { on: false },
    night: { pluckDensity: 0.7, padGain: 0.7 },
    duck: { depth: 0.6 }
  },
  inn: {
    label: "Inn",
    root: 55, scale: "mixolydian", tempo: 112,       // G3, tavern jig
    reverb: { seconds: 1.1, decay: 2.2, damp: 2600 }, // small, warm common room
    drone: { on: true, intervals: [0, 7, 12], type: "triangle", cutoff: 460,
             gains: [0.036, 0.024, 0.016], detune: 4, lfoHz: 0.06, lfoDepth: 25 },
    pad: { on: true, gain: 0.02, chordSec: 8, type: "triangle", cutoff: 1000,
           intervals: [0, 4, 7, 10], attack: 2 },     // busier, propulsive chords
    pluck: { on: true, gain: 0.17, density: 0.62, decay: 0.8, type: "triangle",
             octave: 12, motif: true, cutoff: 3400,
             delay: { time: 0.28, feedback: 0.28, mix: 0.2 } }, // bouncy jig line
    noise: { on: true, kind: "brown", gain: 0.016, cutoff: 560,
             lfoHz: 0.07, lfoDepth: 0.45 },           // roaring hearth + crowd
    perc: { on: true, bpm: 112, kickGain: 0.14, snareGain: 0.05, hatGain: 0.09 },
    night: { pluckDensity: 0.45, padGain: 0.8 },      // the tavern winds down
    duck: { depth: 0.5 }
  },
  overworld: {
    label: "Overworld",
    root: 55, scale: "lydian", tempo: 56,            // G3, wide and airy
    reverb: { seconds: 2.0, decay: 2.4, damp: 3000 },
    drone: { on: true, intervals: [0, 7], type: "sine", cutoff: 500,
             gains: [0.032, 0.02], detune: 3, lfoHz: 0.06, lfoDepth: 20 },
    pad: { on: true, gain: 0.028, chordSec: 14, type: "sine", cutoff: 1200,
           intervals: [0, 4, 7, 14], attack: 4.5 },
    pluck: { on: true, gain: 0.12, density: 0.35, decay: 1.8, type: "sine",
             octave: 12, motif: true, cutoff: 3000,
             delay: { time: 0.4, feedback: 0.3, mix: 0.25 } },
    noise: { on: true, kind: "pink", gain: 0.02, cutoff: 900, lfoHz: 0.08, lfoDepth: 0.5 },
    perc: { on: false },
    night: { pluckDensity: 0.6 },
    duck: { depth: 0.55 }
  },
  shrine: {
    label: "Shrine",
    root: 62, scale: "lydian", tempo: 44,            // D4, weightless
    reverb: { seconds: 4.0, decay: 2.2, damp: 2000 },
    drone: { on: true, intervals: [0, 7, 12], type: "sine", cutoff: 700,
             gains: [0.028, 0.022, 0.016], detune: 2, lfoHz: 0.05, lfoDepth: 15 },
    pad: { on: true, gain: 0.03, chordSec: 18, type: "sine", cutoff: 1400,
           intervals: [0, 4, 7, 11], attack: 7 },    // maj7 - choir-like
    pluck: { on: true, gain: 0.12, density: 0.18, decay: 3.5, type: "sine",
             octave: 24, motif: true, cutoff: 4000,  // high bells
             delay: { time: 0.55, feedback: 0.4, mix: 0.3 } },
    noise: { on: false },
    perc: { on: false },
    night: {},
    duck: { depth: 0.5 }
  },
  combat: {
    label: "Combat",
    root: 38, scale: "harmonic_minor", tempo: 88,    // D2, dramatic
    reverb: { seconds: 1.8, decay: 2.6, damp: 1600 },
    drone: { on: true, intervals: [0, 7], type: "sawtooth", cutoff: 300,
             gains: [0.05, 0.032], detune: 8, lfoHz: 0.08, lfoDepth: 40 },
    pad: { on: true, gain: 0.02, chordSec: 8, type: "sawtooth", cutoff: 700,
           intervals: [0, 3, 7], attack: 2.5 },
    pluck: { on: true, gain: 0.13, density: 0.55, decay: 0.9, type: "sawtooth",
             octave: 12, ostinato: true, cutoff: 2800,
             delay: { time: 0.3, feedback: 0.25, mix: 0.18 } },
    noise: { on: true, kind: "pink", gain: 0.018, cutoff: 1200, lfoHz: 0.1, lfoDepth: 0.4 },
    perc: { on: true, bpm: 88, kickGain: 0.62, snareGain: 0.2, hatGain: 0.06 },
    night: {},
    duck: { depth: 0.45 }
  }
};

/* --- which mood fits a snapshot music context? --- */
function pickMood(ctx) {
  if (!ctx) return null;
  if (ctx.combat) return "combat";
  if (ctx.shrine) return "shrine";
  if (ctx.inn) return "inn";
  switch (ctx.plane) {
    case "dungeon":   return (ctx.depth >= 5) ? "dungeon_deep" : "dungeon";
    case "town":      return "town";
    case "overworld":
    case "surface":   return "overworld";
    default:          return "dungeon";
  }
}

/* Fallback seed if the server block lacks one. */
function defaultSeed(ctx) {
  return [ctx.plane, ctx.theme || "", ctx.poi || "", ctx.roomId || "",
          ctx.depth || 0].join("|");
}

/* --- the leitmotif: CFG.motifLen seeded scale degrees --- */
function makeMotif(rng, scaleName, len) {
  var sc = SCALES[scaleName] || SCALES.aeolian;
  var motif = [];
  var deg = Math.floor(sc.length / 2);           // start mid-scale
  for (var i = 0; i < len; i++) {
    if (i > 0) {
      var r = rng();
      deg += (r < 0.4) ? 1 : (r < 0.8) ? -1 : 2; // mostly steps, one leap
    }
    motif.push(deg);
  }
  return motif;
}

/* --- melody phrase planner (pure) ---
   Returns {notes: [{t, midi, dur, vel}], length} in seconds.
   States the motif when available, then wanders by seeded random walk. */
function planPhrase(rng, mood, motif, phraseBeats) {
  var beat = 60 / mood.tempo;
  var density = mood.pluck.density;
  var notes = [];
  var length = phraseBeats * beat;
  var t = 0, step = 0, mi = 0;
  var lastDeg = (motif && motif.length) ? motif[0] : 3;
  while (step < phraseBeats) {
    var roll = rng();
    if (roll < density) {
      var deg;
      if (motif && mi < motif.length && rng() < 0.6) {
        deg = motif[mi]; mi++;                   // state the tune
      } else if (rng() < 0.35) {
        deg = lastDeg + (rng() < 0.5 ? 2 : -2);  // leap
      } else {
        deg = lastDeg + (rng() < 0.5 ? 1 : -1);  // step
      }
      lastDeg = deg;
      var midi = degToMidi(mood.root, mood.pluck.octave, mood.scale, deg);
      var dur = beat * (rng() < 0.25 ? 2 : 1);
      notes.push({ t: t, midi: midi, dur: dur, vel: 0.4 + rng() * 0.5 });
      t += (rng() < 0.2) ? beat * 2 : beat;      // occasional breath
    } else {
      t += beat;                                  // rest
    }
    step += 1;
  }
  return { notes: notes, length: length };
}

/* --- combat ostinato planner (pure): driving eighth-note pulse --- */
function planOstinato(rng, mood, phraseBeats) {
  var beat = 60 / mood.tempo;
  var pat = [0, 0, 7, 0, 3, 0, 7, 10];           // root-fifth motif in semitones
  var notes = [];
  var eighth = beat / 2;
  var count = phraseBeats * 2;
  for (var b = 0; b < count; b++) {
    var semi = pat[b % pat.length];
    if (rng() < 0.12) continue;                   // occasional ghost note
    notes.push({
      t: b * eighth,
      midi: mood.root + mood.pluck.octave + semi,
      dur: eighth * 0.9,
      vel: (b % 2 === 0) ? 0.75 : 0.5
    });
  }
  return { notes: notes, length: phraseBeats * beat };
}

/* --- percussion bar planner (pure): kick/snare/hat grid with fills --- */
function planPercBar(rng, mood, barIdx) {
  var bpm = (mood.perc && mood.perc.bpm) || mood.tempo;
  var beat = 60 / bpm;
  var ev = [];
  ev.push({ t: 0, kind: "kick", vel: 0.9 });
  if (rng() < 0.5) ev.push({ t: beat * 1.5, kind: "kick", vel: 0.55 });
  ev.push({ t: beat * 2, kind: "kick", vel: 0.85 });
  ev.push({ t: beat, kind: "snare", vel: 0.7 });
  ev.push({ t: beat * 3, kind: "snare", vel: 0.75 });
  if (barIdx % 4 === 3 && rng() < 0.6) {          // fill every 4th bar
    ev.push({ t: beat * 3.5, kind: "snare", vel: 0.6 });
    ev.push({ t: beat * 3.75, kind: "snare", vel: 0.8 });
  }
  for (var i = 0; i < 8; i++) {
    ev.push({ t: i * beat / 2, kind: "hat", vel: 0.25 + rng() * 0.3 });
  }
  return { events: ev, length: beat * 4 };
}

/* Global tunables (scheduler + mixing; musical params live in MOODS). */
var CFG = {
  masterVolume: 0.5,     // default slider position 0..1
  fadeInSec: 4,          // first track fade-in
  crossfadeSec: 3.5,     // mood-to-mood transition - ALWAYS smooth
  lookaheadSec: 1.2,     // scheduler horizon
  tickMs: 200,           // scheduler wake-up interval
  motifLen: 4,           // leitmotif length (scale degrees)
  phraseBeats: 16,       // melody phrase length (beats)
  queueHorizonSec: 24,   // how far ahead to queue melody phrases
  reverbOutput: 0.9,     // wet bus level
  // Dynamics: sustained beds (drone/pad) duck under melodic hits so the
  // melody always sits on top. Apollo's rule: sustained notes sit UNDER
  // everything else; transients carry the foreground.
  duck: { on: true, depth: 0.55, attackSec: 0.03, releaseSec: 1.4 }
};

/* ----------------------------------------------------------------------------
   2. AUDIO LAYER - Web Audio node graphs. Only runs in a real browser
      (or against the fake context in the Node tests).
   ---------------------------------------------------------------------------- */

var AC = null;            // AudioContext
var master = null;        // user volume
var comp = null;          // safety limiter
var buses = [null, null]; // crossfade buses A/B
var activeBus = 0;
var track = null;         // current track object
var currentMood = null;
var currentSeed = null;
var enabled = false;
var volume = CFG.masterVolume;
var pending = null;       // context that arrived while music was off
var lastCtx = null;
var gestureBound = false;

function initAudio(ctx) {
  AC = ctx || AC || new (root.AudioContext || root.webkitAudioContext)();
  master = AC.createGain();
  master.gain.value = 0.0001;
  comp = AC.createDynamicsCompressor ? AC.createDynamicsCompressor() : null;
  if (comp) { master.connect(comp); comp.connect(AC.destination); }
  else { master.connect(AC.destination); }
  buses[0] = AC.createGain(); buses[0].connect(master);
  buses[1] = AC.createGain(); buses[1].connect(master);
}

/* --- procedural reverb impulse (damped noise, exponential decay) --- */
function makeImpulse(seconds, decay, damp) {
  var rate = AC.sampleRate;
  var len = Math.max(1, Math.floor(rate * seconds));
  var buf = AC.createBuffer(2, len, rate);
  var alpha = Math.min(1, Math.max(0.05, damp / 8000)); // one-pole damping
  for (var ch = 0; ch < 2; ch++) {
    var d = buf.getChannelData(ch);
    var lp = 0;
    for (var i = 0; i < len; i++) {
      var white = Math.random() * 2 - 1;
      lp += alpha * (white - lp);
      var env = Math.pow(1 - i / len, decay);
      d[i] = (0.35 * white + 0.65 * lp) * env * 0.6;
    }
  }
  return buf;
}

/* --- noise beds (cached per kind) --- */
var _noiseCache = {};
function noiseBuffer(kind) {
  if (_noiseCache[kind]) return _noiseCache[kind];
  var rate = AC.sampleRate;
  var len = rate * 3; // 3 seconds, looped
  var buf = AC.createBuffer(1, len, rate);
  var d = buf.getChannelData(0);
  if (kind === "brown") {
    var last = 0;
    for (var i = 0; i < len; i++) {
      var w = Math.random() * 2 - 1;
      last = (last + 0.02 * w) / 1.02;
      d[i] = last * 3.5;
    }
  } else { // pink (Paul Kellet approximation)
    var b0 = 0, b1 = 0, b2 = 0;
    for (var j = 0; j < len; j++) {
      var wn = Math.random() * 2 - 1;
      b0 = 0.99765 * b0 + wn * 0.0990460;
      b1 = 0.96300 * b1 + wn * 0.2965164;
      b2 = 0.57000 * b2 + wn * 1.0526913;
      d[j] = (b0 + b1 + b2 + wn * 0.1848) * 0.25;
    }
  }
  _noiseCache[kind] = buf;
  return buf;
}

function trackStopAll(tr) {
  if (tr.timer) { clearInterval(tr.timer); tr.timer = null; }
  for (var i = 0; i < tr.sources.length; i++) {
    try { tr.sources[i].stop(); } catch (e) { /* not started / already stopped */ }
  }
  for (var j = 0; j < tr.nodes.length; j++) {
    try { tr.nodes[j].disconnect(); } catch (e) { /* already gone */ }
  }
}

function retireTrack(tr, delaySec) {
  setTimeout(function () { trackStopAll(tr); }, Math.max(0, delaySec) * 1000);
}

/* --- voices ----------------------------------------------------------- */

/* Sidechain-style duck: every melodic hit dips the sustained bed, then it
   breathes back up. Scheduled at note time (may be in the future). */
function duckHit(tr, when, vel) {
  var g = tr.duckGain.gain;
  var depth = CFG.duck.depth * Math.min(1, Math.max(0.2, vel));
  var target = Math.max(0.05, 1 - depth);
  var hold = 0.12;
  g.cancelScheduledValues(when);
  // Re-anchor at the current value so ramps chain cleanly from "now".
  var now = AC.currentTime;
  if (when > now) {
    g.setValueAtTime(g.value, now);
    g.linearRampToValueAtTime(target, when + CFG.duck.attackSec);
  } else {
    g.setValueAtTime(Math.max(g.value, 0.05), now);
    g.linearRampToValueAtTime(target, now + CFG.duck.attackSec);
  }
  g.linearRampToValueAtTime(1, when + hold + CFG.duck.releaseSec);
}

function voiceDrone(tr, mood, rng) {
  var d = mood.drone;
  var filt = AC.createBiquadFilter();
  filt.type = "lowpass"; filt.frequency.value = d.cutoff; filt.Q.value = 0.7;
  filt.connect(tr.duckGain);   // sustained bed -> duck bus
  var send = AC.createGain(); send.gain.value = 0.25;
  filt.connect(send); send.connect(tr.verbIn);
  tr.nodes.push(filt, send);
  for (var i = 0; i < d.intervals.length; i++) {
    var o = AC.createOscillator();
    o.type = d.type;
    o.frequency.value = mtof(mood.root + d.intervals[i]);
    o.detune.value = (rng() * 2 - 1) * d.detune;
    var g = AC.createGain();
    g.gain.value = d.gains[i % d.gains.length];
    o.connect(g); g.connect(filt);
    o.start();
    tr.sources.push(o); tr.nodes.push(o, g);
  }
  // slow filter shimmer
  var lfo = AC.createOscillator(); lfo.frequency.value = d.lfoHz;
  var lg = AC.createGain(); lg.gain.value = d.lfoDepth;
  lfo.connect(lg); lg.connect(filt.frequency);
  lfo.start();
  tr.sources.push(lfo); tr.nodes.push(lg);
}

function voicePad(tr, mood, rng, nightMult) {
  var p = mood.pad;
  var gainScale = (nightMult && nightMult.padGain) ? nightMult.padGain : 1;
  var nextChord = AC.currentTime + 0.3;
  function scheduleChord(when) {
    var base = mood.root + 12;
    for (var i = 0; i < p.intervals.length; i++) {
      var o = AC.createOscillator();
      o.type = p.type;
      o.frequency.value = mtof(base + p.intervals[i]);
      o.detune.value = (rng() * 2 - 1) * 5;
      var f = AC.createBiquadFilter();
      f.type = "lowpass"; f.frequency.value = p.cutoff;
      var g = AC.createGain();
      var peak = p.gain * gainScale;
      var stopAt = when + p.chordSec * 1.1;
      g.gain.setValueAtTime(0.0001, when);
      g.gain.linearRampToValueAtTime(peak, when + p.attack);
      g.gain.setValueAtTime(peak, Math.max(when + p.attack, stopAt - 2));
      g.gain.linearRampToValueAtTime(0.0001, stopAt);
      o.connect(f); f.connect(g); g.connect(tr.duckGain); // sustained -> duck bus
      var send = AC.createGain(); send.gain.value = 0.5;
      g.connect(send); send.connect(tr.verbIn);
      o.start(when); o.stop(stopAt + 0.1);
      o.onended = function () {
        try { o.disconnect(); f.disconnect(); g.disconnect(); send.disconnect(); }
        catch (e) { /* already torn down */ }
      };
      tr.sources.push(o); tr.nodes.push(o, f, g, send);
    }
  }
  tr.tickPad = function (now) {
    while (nextChord < now + CFG.lookaheadSec + p.chordSec) {
      scheduleChord(nextChord);
      nextChord += p.chordSec;
    }
  };
}

function voicePluck(tr, mood, rng, nightMult) {
  var pl = mood.pluck;
  var density = pl.density * ((nightMult && nightMult.pluckDensity) ? nightMult.pluckDensity : 1);
  var effMood = { tempo: mood.tempo, scale: mood.scale, root: mood.root,
                  pluck: { density: density, decay: pl.decay, type: pl.type,
                           octave: pl.octave, ostinato: pl.ostinato,
                           cutoff: pl.cutoff || 2600 } };
  var motif = pl.motif ? makeMotif(rng, mood.scale, CFG.motifLen) : null;
  var nextPhrase = AC.currentTime + 0.5;

  // per-track delay network (the "cave echo")
  var delayIn = null, delayOut = null;
  if (pl.delay) {
    delayIn = AC.createGain(); delayIn.gain.value = pl.delay.mix;
    var dl = AC.createDelay(2); dl.delayTime.value = pl.delay.time;
    var fb = AC.createGain(); fb.gain.value = pl.delay.feedback;
    delayOut = AC.createGain(); delayOut.gain.value = 1;
    delayIn.connect(dl); dl.connect(fb); fb.connect(dl);
    dl.connect(delayOut); delayOut.connect(tr.out);
    var ds = AC.createGain(); ds.gain.value = 0.4;
    delayOut.connect(ds); ds.connect(tr.verbIn);
    tr.nodes.push(delayIn, dl, fb, delayOut, ds);
  }

  function note(when, midi, dur, vel) {
    var o = AC.createOscillator();
    o.type = effMood.pluck.type;
    o.frequency.value = mtof(midi);
    var f = AC.createBiquadFilter();
    f.type = "lowpass";
    f.frequency.setValueAtTime(effMood.pluck.cutoff * 1.6, when);
    f.frequency.exponentialRampToValueAtTime(effMood.pluck.cutoff * 0.5,
                                             when + effMood.pluck.decay);
    var g = AC.createGain();
    var v = Math.max(0.0002, vel * pl.gain);
    var end = when + dur + effMood.pluck.decay;
    g.gain.setValueAtTime(0.0001, when);
    g.gain.linearRampToValueAtTime(v, when + 0.008);
    g.gain.exponentialRampToValueAtTime(0.0001, end);
    o.connect(f); f.connect(g); g.connect(tr.out);
    if (delayIn) g.connect(delayIn);
    var send = AC.createGain(); send.gain.value = 0.4;
    g.connect(send); send.connect(tr.verbIn);
    o.start(when); o.stop(end + 0.1);
    if (CFG.duck.on && tr.duckGain) duckHit(tr, when, vel);
    o.onended = function () {
      try { o.disconnect(); f.disconnect(); g.disconnect(); send.disconnect(); }
      catch (e) { /* already torn down */ }
    };
    tr.sources.push(o); tr.nodes.push(o, f, g, send);
  }

  tr.tickPluck = function (now) {
    while (nextPhrase < now + CFG.lookaheadSec + CFG.queueHorizonSec) {
      var phrase = pl.ostinato
        ? planOstinato(rng, effMood, CFG.phraseBeats)
        : planPhrase(rng, effMood, motif, CFG.phraseBeats);
      for (var i = 0; i < phrase.notes.length; i++) {
        var n = phrase.notes[i];
        var when = nextPhrase + n.t;
        if (when >= now - 0.02) note(when, n.midi, n.dur, n.vel);
      }
      nextPhrase += phrase.length;
    }
  };
}

function voiceNoise(tr, mood) {
  var n = mood.noise;
  var src = AC.createBufferSource();
  src.buffer = noiseBuffer(n.kind);
  src.loop = true;
  var f = AC.createBiquadFilter();
  f.type = "lowpass"; f.frequency.value = n.cutoff;
  var g = AC.createGain(); g.gain.value = n.gain;
  src.connect(f); f.connect(g); g.connect(tr.out);
  var lfo = AC.createOscillator(); lfo.frequency.value = n.lfoHz;
  var lg = AC.createGain(); lg.gain.value = n.gain * (n.lfoDepth || 0.5);
  lfo.connect(lg); lg.connect(g.gain);
  lfo.start(); src.start();
  tr.sources.push(src, lfo); tr.nodes.push(f, g, lg);
}

function voicePerc(tr, mood, rng) {
  var pc = mood.perc;
  var whiteBuf = noiseBuffer("white");
  var nextBar = AC.currentTime + 0.2;
  var barIdx = 0;

  function kick(when, vel) {
    var o = AC.createOscillator(); o.type = "sine";
    o.frequency.setValueAtTime(110, when);
    o.frequency.exponentialRampToValueAtTime(42, when + 0.12);
    var g = AC.createGain();
    g.gain.setValueAtTime(Math.max(0.0002, vel * pc.kickGain), when);
    g.gain.exponentialRampToValueAtTime(0.0001, when + 0.25);
    o.connect(g); g.connect(tr.out);
    o.start(when); o.stop(when + 0.3);
    o.onended = function () { try { o.disconnect(); g.disconnect(); } catch (e) {} };
    tr.sources.push(o); tr.nodes.push(o, g);
  }
  function noiseHit(when, vel, kind) {
    var src = AC.createBufferSource(); src.buffer = whiteBuf;
    src.playbackRate.value = 1;
    var f = AC.createBiquadFilter();
    if (kind === "snare") { f.type = "bandpass"; f.frequency.value = 1800; f.Q.value = 0.8; }
    else { f.type = "highpass"; f.frequency.value = 7000; }
    var g = AC.createGain();
    var dur = (kind === "snare") ? 0.18 : 0.05;
    g.gain.setValueAtTime(Math.max(0.0002, vel * (kind === "snare" ? pc.snareGain : pc.hatGain)), when);
    g.gain.exponentialRampToValueAtTime(0.0001, when + dur);
    src.connect(f); f.connect(g); g.connect(tr.out);
    src.start(when); src.stop(when + dur + 0.05);
    src.onended = function () { try { src.disconnect(); f.disconnect(); g.disconnect(); } catch (e) {} };
    tr.sources.push(src); tr.nodes.push(src, f, g);
  }

  tr.tickPerc = function (now) {
    while (nextBar < now + CFG.lookaheadSec + 8) {
      var bar = planPercBar(rng, mood, barIdx);
      for (var i = 0; i < bar.events.length; i++) {
        var ev = bar.events[i];
        var when = nextBar + ev.t;
        if (when < now - 0.02) continue;
        if (ev.kind === "kick") kick(when, ev.vel);
        else noiseHit(when, ev.vel, ev.kind);
      }
      nextBar += bar.length;
      barIdx++;
    }
  };
}

/* --- track builder: one mood, one bus --- */
function buildTrack(moodKey, seedKey, busIdx) {
  var mood = MOODS[moodKey];
  var rng = makeRng(seedKey + "|" + moodKey);
  var rngPerc = makeRng(seedKey + "|perc|" + moodKey);
  var nightMult = (lastCtx && lastCtx.night && mood.night) ? mood.night : null;

  var tr = { moodKey: moodKey, sources: [], nodes: [], timer: null };
  tr.out = AC.createGain();
  tr.out.gain.value = 0.0001;
  tr.out.connect(buses[busIdx]);
  tr.nodes.push(tr.out);

  // reverb send chain
  tr.verbIn = AC.createGain(); tr.verbIn.gain.value = 1;
  var conv = AC.createConvolver();
  conv.buffer = makeImpulse(mood.reverb.seconds, mood.reverb.decay, mood.reverb.damp);
  var wet = AC.createGain(); wet.gain.value = CFG.reverbOutput;
  tr.verbIn.connect(conv); conv.connect(wet); wet.connect(tr.out);
  tr.nodes.push(tr.verbIn, conv, wet);

  // Duck bus: sustained beds (drone + pad) live here and dip whenever a
  // melodic note fires, so the foreground always sits on top (Apollo's
  // dynamics rule). Trains with a fast attack, releases slowly.
  var duckDepth = (mood.duck && mood.duck.depth !== undefined)
    ? mood.duck.depth : CFG.duck.depth;
  tr.duckGain = AC.createGain();
  tr.duckGain.gain.value = CFG.duck.on ? (1 - duckDepth * 0.35) : 1;
  tr.duckGain.connect(tr.out);
  tr.nodes.push(tr.duckGain);

  if (mood.drone && mood.drone.on) voiceDrone(tr, mood, rng);
  if (mood.pad && mood.pad.on) voicePad(tr, mood, rng, nightMult);
  if (mood.pluck && mood.pluck.on) voicePluck(tr, mood, rng, nightMult);
  if (mood.noise && mood.noise.on) voiceNoise(tr, mood);
  if (mood.perc && mood.perc.on) voicePerc(tr, mood, rngPerc);

  tr.tick = function (now) {
    if (tr.tickPad) tr.tickPad(now);
    if (tr.tickPluck) tr.tickPluck(now);
    if (tr.tickPerc) tr.tickPerc(now);
  };
  tr.timer = setInterval(function () {
    if (!AC) return;
    try { tr.tick(AC.currentTime); } catch (e) { /* torn down mid-tick */ }
  }, CFG.tickMs);
  if (tr.timer && typeof tr.timer.unref === "function") tr.timer.unref();
  return tr;
}

/* --- mood change: ALWAYS a smooth crossfade --- */
function playMood(moodKey, seedKey) {
  if (!AC || !enabled) return;
  var mood = MOODS[moodKey];
  if (!mood) return;
  var now = AC.currentTime;
  var old = track;
  var idx = 1 - activeBus;
  var nt = buildTrack(moodKey, seedKey, idx);
  nt.out.gain.setValueAtTime(0.0001, now);
  nt.out.gain.linearRampToValueAtTime(1, now + (old ? CFG.crossfadeSec : CFG.fadeInSec));
  if (old) {
    old.out.gain.cancelScheduledValues(now);
    var cur = old.out.gain.value;
    old.out.gain.setValueAtTime(Math.max(cur, 0.0001), now);
    old.out.gain.linearRampToValueAtTime(0.0001, now + CFG.crossfadeSec);
    retireTrack(old, CFG.crossfadeSec + 0.3);
  }
  track = nt;
  activeBus = idx;
  currentMood = moodKey;
  currentSeed = seedKey;
  syncBtn();
}

/* --- context in: snapshot "music" block -> mood --- */
function setContext(ctx) {
  if (!ctx) return;
  lastCtx = ctx;
  var moodKey = pickMood(ctx);
  if (!moodKey) return;
  var seedKey = ctx.seed || defaultSeed(ctx);
  if (enabled && AC && moodKey === currentMood && seedKey === currentSeed) return;
  pending = { moodKey: moodKey, seedKey: seedKey };
  if (enabled && AC) playMood(moodKey, seedKey);
}

function applyVolume() {
  if (!AC || !master) return;
  var now = AC.currentTime;
  master.gain.cancelScheduledValues(now);
  master.gain.setValueAtTime(Math.max(master.gain.value, 0.0001), now);
  master.gain.linearRampToValueAtTime(Math.max(enabled ? volume : 0.0001, 0.0001),
                                      now + 0.15);
}

function enable() {
  enabled = true;
  if (!AC) { try { initAudio(); } catch (e) { enabled = false; return; } }
  if (AC.state === "suspended" && AC.resume) {
    AC.resume();
    if (!gestureBound && typeof document !== "undefined") {
      // saved-"on" reload: audio stays suspended until the first gesture
      gestureBound = true;
      var resumeOnce = function () {
        if (AC && AC.state === "suspended") AC.resume();
        applyVolume();
      };
      document.addEventListener("pointerdown", resumeOnce, { once: true });
      document.addEventListener("keydown", resumeOnce, { once: true });
    }
  }
  applyVolume();
  if (pending) playMood(pending.moodKey, pending.seedKey);
  else if (lastCtx) {
    var m = pickMood(lastCtx);
    if (m) playMood(m, lastCtx.seed || defaultSeed(lastCtx));
  }
}

function disable() {
  enabled = false;
  if (AC && master) {
    var now = AC.currentTime;
    master.gain.cancelScheduledValues(now);
    master.gain.setValueAtTime(Math.max(master.gain.value, 0.0001), now);
    master.gain.linearRampToValueAtTime(0.0001, now + 1.2);
    setTimeout(function () {
      if (!enabled && AC && AC.suspend) AC.suspend();
    }, 1400);
  }
  syncBtn();
}

/* ----------------------------------------------------------------------------
   3. UI LAYER - header toggle + volume, localStorage persistence.
   ---------------------------------------------------------------------------- */

var STORE_KEY = "lum_music";

function savePrefs() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({ on: enabled, vol: volume }));
  } catch (e) { /* private mode etc. */ }
}

function syncBtn() {
  if (typeof document === "undefined") return; // Node tests: no DOM
  var btn = document.getElementById("musicbtn");
  if (!btn) return;
  var label = "off";
  if (enabled && currentMood && MOODS[currentMood]) {
    label = MOODS[currentMood].label.toLowerCase();
  } else if (enabled) {
    label = "on";
  }
  btn.textContent = "\u266a " + label;
  if (enabled) btn.classList.add("on"); else btn.classList.remove("on");
  btn.setAttribute("aria-pressed", enabled ? "true" : "false");
  btn.title = "procedural music" +
    (enabled && currentMood && MOODS[currentMood]
      ? " - now playing: " + MOODS[currentMood].label : "");
}

function initUI() {
  var btn = document.getElementById("musicbtn");
  var vol = document.getElementById("musicvol");
  if (!btn) return;
  try {
    var s = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    if (typeof s.vol === "number" && s.vol >= 0 && s.vol <= 1) volume = s.vol;
    if (s.on) { enabled = true; }
  } catch (e) { /* fresh prefs */ }
  if (vol) {
    vol.value = String(Math.round(volume * 100));
    vol.addEventListener("input", function () {
      volume = vol.value / 100;
      applyVolume();
      savePrefs();
    });
  }
  btn.addEventListener("click", function () {
    if (enabled) disable(); else enable();
    syncBtn();
    savePrefs();
  });
  syncBtn();
  if (enabled) enable(); // resumes on first gesture if the browser blocks it
  // Hook the snapshot pipeline: every render carries s.music.
  var orig = root.renderSnapshot;
  if (typeof orig === "function" && !orig.__musicHooked) {
    var hooked = function (s) {
      orig(s);
      if (s && s.music) setContext(s.music);
    };
    hooked.__musicHooked = true;
    root.renderSnapshot = hooked;
  }
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initUI);
  } else {
    initUI();
  }
}

/* ----------------------------------------------------------------------------
   Exports: browser global + Node module (for the unit tests).
   ---------------------------------------------------------------------------- */
var LuminaMusic = {
  CFG: CFG,
  MOODS: MOODS,
  SCALES: SCALES,
  hashString: hashString,
  mulberry32: mulberry32,
  makeRng: makeRng,
  mtof: mtof,
  degToMidi: degToMidi,
  pickMood: pickMood,
  defaultSeed: defaultSeed,
  makeMotif: makeMotif,
  planPhrase: planPhrase,
  planOstinato: planOstinato,
  planPercBar: planPercBar,
  // tuning / test hooks
  _inject: function (ctx) { initAudio(ctx); },
  _setContext: setContext,
  _enable: enable,
  _disable: disable,
  _playMood: playMood,
  _state: function () {
    return {
      enabled: enabled, volume: volume, currentMood: currentMood,
      currentSeed: currentSeed, activeBus: activeBus, hasTrack: !!track,
      track: track
    };
  }
};

if (typeof module !== "undefined" && module.exports) {
  module.exports = LuminaMusic;
} else {
  root.LuminaMusic = LuminaMusic;
}

})(typeof window !== "undefined" ? window : globalThis);
