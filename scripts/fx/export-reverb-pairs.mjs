#!/usr/bin/env node
/**
 * Export blind A/B pairs for the reverb voicing (issue #9823, FXVERB).
 *
 * Spec: private-path-redacted section 6. Renders ONLY through the shipped
 * SPACE convolver (#9819) and the FDN (#9817) with option overrides, via the #9774 harness adapter, so
 * what the maintainer rates is what ships. Until that adapter and the #9776 page schema exist the CLI prints
 * [UNAVAILABLE], exits 2 and writes nothing. This script holds no reverb DSP: it synthesizes the
 * fixtures, measures RT60 and LUFS, blinds and writes.
 *
 * Usage:
 *   node scripts/fx/export-reverb-pairs.mjs --out <dir> [--seed <uint32>] [--sample-rate <hz>]
 *
 * Mini-PRD:
 *   ✔︎ ✅ 🎯 R1 3 fixtures x (RT60 ladder 1.2/2.6/4/6 s, wet ladder -12/-9/-6/-3 dB, convolver vs FDN at 2.6 s)
 *              = 24 pairs; the engine axis is compared at two wet points so no ladder pair is non-adjacent
 *   ✔︎ ✅ 🎯 R2 pair sides matched within 0.5 LU, per-clip measured Schroeder T30 RT60 and short-term LUFS
 *   ✔︎ ✅ 🎯 R3 seeded order and side flips, blind_key.json written apart from pairs.json
 *   ✔︎ ✅ 🎯 R4 finite, subnormal and peak vetoes on every render and matched side before anything is written
 *   ✔︎ ✅ 🎯 R5 manifest shape checked (ManifestSchemaError), listening time printed and under 5 minutes
 */
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  ManifestSchemaError,
  UnavailableError,
  _rng,
  levelMatchPair,
  shortTermLufs,
} from "../export-time-fx-rating-pairs.mjs";

export { ManifestSchemaError, UnavailableError };

//----------------------------------------------------------------------------- CFG
export const DEFAULT_SEED = 0x5eed9823;
export const SAMPLE_RATE = 48000;
export const CLIP_SEC = 8;
export const FAMILY = "reverb";
export const QUESTION = "Which reverb sounds better?";
export const EXIT_UNAVAILABLE = 2;
export const LUFS_MATCH_MAX_DB = 0.5;
export const LISTENING_MAX_SEC = 300;
export const FIXTURE_PEAK_DBFS = -1;
export const BURST_SEC = 0.01;
export const RT60_IR_SEC = 8;
export const FLT_MIN_NORMAL = 1.1754943508222875e-38;
export const RT60_LADDER_SEC = Object.freeze([1.2, 2.6, 4, 6]);
export const WET_LADDER_DB = Object.freeze([-12, -9, -6, -3]);
export const ENGINE_RT60_SEC = 2.6;
export const ENGINES = Object.freeze(["convolver", "fdn"]);
export const ENGINE_WET_DB = Object.freeze([-9, -3]);
export const FIXTURES = Object.freeze(["vocal-break", "techno-loop", "piano"]);
/**
 * Shipped SPACE voicing: spaceSeconds is SPACE_RT60_SEC in apps/webui/frontend/src/lib/rb/color-fx-graph.ts.
 * The #9774 adapter maps wetDb onto ColorFxGraphOptions.spaceWet (convolver) or the #9817 FDN wet param;
 * the exporter only names the target and then measures the actual wet re dry per clip.
 */
export const BASE_OPTIONS = Object.freeze({
  engine: "convolver",
  spaceSeconds: ENGINE_RT60_SEC,
  wetDb: -6,
});
export const REAL_PATH_DEPENDENCIES = Object.freeze([
  {
    issue: "#9774",
    what: "fx render harness",
    path: "apps/webui/frontend/tests/e2e/support/fx-render-harness.ts",
  },
  {
    issue: "#9819",
    what: "SPACE convolver impulse",
    path: "apps/webui/frontend/src/lib/rb/space-impulse.ts",
  },
  {
    issue: "#9817",
    what: "reverb FDN",
    path: "apps/webui/frontend/src/lib/rb/reverb-fdn.ts",
  },
  {
    issue: "#9776",
    what: "A/B page manifest schema",
    path: "tools/fx-ab/manifest.schema.json",
  },
]);
const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const GENERATED_BY = "scripts/fx/export-reverb-pairs.mjs";
const OPTION_KEYS = Object.freeze(["engine", "spaceSeconds", "wetDb"]);
const _rt60Label = (s) => `${s}s`;
const _wetLabel = (db) => `${db}dB`;
const _engineLabel = (engine, db) => `${engine}@${db}dB`;

export const VARIANTS = Object.freeze({
  rt60: Object.fromEntries(
    RT60_LADDER_SEC.map((s) => [_rt60Label(s), { spaceSeconds: s }]),
  ),
  wet: Object.fromEntries(
    WET_LADDER_DB.map((db) => [_wetLabel(db), { wetDb: db }]),
  ),
  engine: Object.fromEntries(
    ENGINE_WET_DB.flatMap((db) =>
      ENGINES.map((engine) => [
        _engineLabel(engine, db),
        { engine, wetDb: db },
      ]),
    ),
  ),
});
export const AXES = Object.keys(VARIANTS);

const _adjacent = (labels) => labels.slice(1).map((b, i) => [labels[i], b]);
/** Canonical pairs per fixture: adjacent RT60 rungs (3), adjacent wet rungs (3), convolver vs FDN at two wets (2). */
export function canonicalPairs(fixtures = FIXTURES) {
  const perFixture = [
    ..._adjacent(RT60_LADDER_SEC.map(_rt60Label)).map((ab) => ["rt60", ...ab]),
    ..._adjacent(WET_LADDER_DB.map(_wetLabel)).map((ab) => ["wet", ...ab]),
    ...ENGINE_WET_DB.map((db) => [
      "engine",
      ...ENGINES.map((e) => _engineLabel(e, db)),
    ]),
  ];
  return fixtures.flatMap((fixture) =>
    perFixture.map(([axis, a, b]) =>
      Object.freeze({
        key: `${fixture}:${axis}:${a}|${b}`,
        fixture,
        axis,
        a,
        b,
      }),
    ),
  );
}
export const CANONICAL_PAIRS = Object.freeze(canonicalPairs());
export const PAIR_COUNT = CANONICAL_PAIRS.length;

export class MissingVariantError extends Error {
  /** @param {string} axis @param {string} variant @param {string[]} supported */
  constructor(axis, variant, supported) {
    super(
      `MissingVariantError: reverb renderer lacks an option of ${axis} variant ${variant}; supported ${supported.join(",")}`,
    );
    Object.assign(this, { axis, variant, supported });
    this.name = "MissingVariantError";
  }
}
export class VetoError extends Error {
  /** @param {{veto:string,file:string,fixture:string,variant:string,measured:number,limit:number|string}} f */
  constructor(f) {
    super(
      `veto ${f.veto} failed: file=${f.file} fixture=${f.fixture} variant=${f.variant} measured=${f.measured} limit=${f.limit}`,
    );
    Object.assign(this, f);
    this.name = "VetoError";
  }
}
export class Rt60MeasureError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "Rt60MeasureError";
  }
}

//----------------------------------------------------------------------------- real render path
/** Return the #9774 real-path reverb renderer, or throw UnavailableError naming each missing dependency. */
export function resolveRealRenderer(repoRoot = REPO_ROOT) {
  const missing = REAL_PATH_DEPENDENCIES.filter(
    (d) => !existsSync(join(repoRoot, d.path)),
  );
  if (missing.length > 0) {
    const names = missing
      .map((d) => `${d.issue} ${d.what} (${d.path})`)
      .join(", ");
    throw new UnavailableError(
      `UNAVAILABLE: reverb calibration renders only through the shipped engines; missing ${names}`,
      missing,
    );
  }
  throw new UnavailableError(
    "UNAVAILABLE: dependencies are present but this script has no harness adapter yet; wire resolveRealRenderer",
    [],
  );
}

//----------------------------------------------------------------------------- helpers
const _round = (x, dp = 2) => Math.round(x * 10 ** dp) / 10 ** dp + 0;

/** Session listening time, one clip length per pair (the sibling exporters' measure). */
export function listeningSeconds(pairCount = PAIR_COUNT, clipSec = CLIP_SEC) {
  return _round(pairCount * clipSec, 2);
}
/** Engine options for one variant: the shipped base voicing plus that variant's overrides. */
export function variantOptions(axis, variant) {
  const table = VARIANTS[axis];
  if (!table || !Object.hasOwn(table, variant))
    throw new MissingVariantError(axis, variant, Object.keys(table ?? {}));
  return { ...BASE_OPTIONS, ...table[variant] };
}
function _assertVariantSupported(axis, variant, renderer) {
  const supported = renderer.supportedOptions("reverb");
  if (OPTION_KEYS.some((k) => !supported.has(k)))
    throw new MissingVariantError(axis, variant, [...supported]);
}
function _peak(channels) {
  let peak = 0;
  for (const ch of channels)
    for (const x of ch) peak = Math.max(peak, Math.abs(x));
  return peak;
}

/** The shared no-clip and no-NaN checks, plus the spec's subnormal veto. */
function _veto(channels, file, fixture, variant) {
  const fail = (veto, measured, limit) => {
    throw new VetoError({ veto, file, fixture, variant, measured, limit });
  };
  for (const ch of channels)
    for (const x of ch) {
      if (!Number.isFinite(x)) fail("finite", x, "finite");
      if (x !== 0 && Math.abs(x) < FLT_MIN_NORMAL)
        fail("subnormal", x, FLT_MIN_NORMAL);
    }
  const peak = _peak(channels);
  if (peak > 1) fail("peak", peak, 1);
}

//----------------------------------------------------------------------------- fixtures (synthesized, never the library)
/** RBJ constant-peak bandpass. */
function _bandpass(x, f0, q, sr) {
  const w = (2 * Math.PI * f0) / sr;
  const alpha = Math.sin(w) / (2 * q);
  const a0 = 1 + alpha;
  const [b0, b2, a1, a2] = [
    alpha / a0,
    -alpha / a0,
    (-2 * Math.cos(w)) / a0,
    (1 - alpha) / a0,
  ];
  const y = new Float64Array(x.length);
  let [x1, x2, y1, y2] = [0, 0, 0, 0];
  for (let i = 0; i < x.length; i++) {
    y[i] = b0 * x[i] + b2 * x2 - a1 * y1 - a2 * y2;
    [x2, x1, y2, y1] = [x1, x[i], y1, y[i]];
  }
  return y;
}
const _decay = (t, tau) => (t < 0 ? 0 : Math.exp(-t / tau));

/** Sawtooth vowel through three formants, sung in phrases with silent gaps so the tail is heard. */
function _vocalBreak(n, sr) {
  const src = new Float64Array(n);
  let phase = 0;
  for (let i = 0; i < n; i++) {
    const t = i / sr;
    const cyc = t % 1.6;
    const gate = cyc < 0.9 ? Math.min(1, cyc / 0.02, (0.9 - cyc) / 0.05) : 0;
    phase =
      (phase + (220 * (1 + 0.01 * Math.sin(2 * Math.PI * 5 * t))) / sr) % 1;
    src[i] = (2 * phase - 1) * gate;
  }
  const out = new Float64Array(n);
  for (const [f, g] of [
    [700, 1],
    [1200, 0.6],
    [2600, 0.3],
  ]) {
    const band = _bandpass(src, f, 8, sr);
    for (let i = 0; i < n; i++) out[i] += g * band[i];
  }
  return [out, Float64Array.from(out)];
}
/** 128 BPM four-on-the-floor kick, offbeat noise hat and a short chord stab each bar. */
function _technoLoop(n, sr, next) {
  const beat = 60 / 128;
  const [l, r] = [new Float64Array(n), new Float64Array(n)];
  let prevNoise = 0;
  for (let i = 0; i < n; i++) {
    const t = i / sr;
    const tb = t % beat;
    const kick =
      Math.sin(2 * Math.PI * (50 * tb + 4 * (1 - Math.exp(-tb / 0.04)))) *
      _decay(tb, 0.15);
    const noise = next() * 2 - 1;
    const hat = (noise - prevNoise) * 0.3 * _decay(tb - beat / 2, 0.02);
    prevNoise = noise;
    const ts = (t % (4 * beat)) - 2.5 * beat;
    const stab =
      [220, 277.2, 329.6].reduce(
        (s, f) => s + Math.sin(2 * Math.PI * f * ts),
        0,
      ) *
      0.15 *
      _decay(ts, 0.12);
    l[i] = kick + hat * 0.8 + stab;
    r[i] = kick + hat + stab * 0.8;
  }
  return [l, r];
}
/** A chord then single notes, each a few slightly inharmonic decaying partials, with space between. */
function _piano(n, sr) {
  const notes = [
    [0, [261.6, 329.6, 392]],
    [1.2, [523.3]],
    [2.4, [392]],
    [3.6, [440]],
    [5, [261.6, 349.2, 440]],
    [6.6, [349.2]],
  ];
  const [l, r] = [new Float64Array(n), new Float64Array(n)];
  for (const [at, freqs] of notes)
    for (const [ni, f0] of freqs.entries())
      for (let k = 1; k <= 6; k++) {
        const fk = k * f0 * Math.sqrt(1 + 0.0004 * k * k);
        const pan = 0.5 + 0.15 * (ni - 1);
        for (let i = Math.round(at * sr); i < n; i++) {
          const t = i / sr - at;
          const x =
            (Math.sin(2 * Math.PI * fk * t) / k) *
            _decay(t, 0.8 / k) *
            Math.min(1, t / 0.003);
          l[i] += x * (1 - pan);
          r[i] += x * pan;
        }
      }
  return [l, r];
}

/** Deterministic stereo fixture `name`, n samples, peak normalised to exactly FIXTURE_PEAK_DBFS. */
export function synthFixture(name, n, sr, seed) {
  const next = _rng((seed ^ ((FIXTURES.indexOf(name) + 1) * 0x9e3779b1)) >>> 0);
  let channels;
  if (name === "vocal-break") channels = _vocalBreak(n, sr);
  else if (name === "techno-loop") channels = _technoLoop(n, sr, next);
  else if (name === "piano") channels = _piano(n, sr);
  else throw new Error(`unknown fixture ${name}; known ${FIXTURES.join(",")}`);
  const gain = 10 ** (FIXTURE_PEAK_DBFS / 20) / _peak(channels);
  const scaled = channels.map((ch) => Float64Array.from(ch, (x) => x * gain));
  return {
    channels: scaled,
    peak_dbfs: _round(20 * Math.log10(_peak(scaled)), 2),
  };
}

//----------------------------------------------------------------------------- measurement
/** 10 ms of Paul Kellet pink noise, stereo, zero-padded to RT60_IR_SEC. */
export function pinkBurst(sr, seed) {
  const next = _rng(seed ^ 0xb0257);
  const n = Math.round(RT60_IR_SEC * sr);
  const burst = Math.round(BURST_SEC * sr);
  return [0, 1].map(() => {
    const ch = new Float64Array(n);
    let [b0, b1, b2, b3, b4, b5, b6] = [0, 0, 0, 0, 0, 0, 0];
    for (let i = 0; i < burst; i++) {
      const w = next() * 2 - 1;
      b0 = 0.99886 * b0 + w * 0.0555179;
      b1 = 0.99332 * b1 + w * 0.0750759;
      b2 = 0.969 * b2 + w * 0.153852;
      b3 = 0.8665 * b3 + w * 0.3104856;
      b4 = 0.55 * b4 + w * 0.5329522;
      b5 = -0.7616 * b5 - w * 0.016898;
      ch[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362) * 0.11;
      b6 = w * 0.115926;
    }
    return ch;
  });
}

/**
 * T30 by Schroeder backward integration, least-squares line over -5..-35 dB, extrapolated to 60 dB.
 * Ported from apps/webui/frontend/tests/unit/space-impulse.test.mjs: the #9774 harness's schroederRt60
 * is TypeScript for the e2e path, so plain node cannot import it.
 */
export function schroederT30(h, sr) {
  const energy = new Float64Array(h.length + 1);
  for (let i = h.length - 1; i >= 0; i--)
    energy[i] = energy[i + 1] + h[i] * h[i];
  if (!(energy[0] > 0))
    throw new Rt60MeasureError("RT60: response holds no energy");
  let [n, sx, sy, sxx, sxy] = [0, 0, 0, 0, 0];
  const step = Math.max(1, Math.round(sr / 3000));
  for (let i = 0; i < h.length; i += step) {
    const db = 10 * Math.log10(energy[i] / energy[0]);
    if (db > -5 || db < -35) continue;
    const t = i / sr;
    [n, sx, sy, sxx, sxy] = [n + 1, sx + t, sy + db, sxx + t * t, sxy + t * db];
  }
  if (n < 2)
    throw new Rt60MeasureError(`RT60: only ${n} points fall in -5..-35 dB`);
  return -60 / ((n * sxy - sx * sy) / (n * sxx - sx * sx));
}

//----------------------------------------------------------------------------- manifest
/** Throw ManifestSchemaError naming the first field where `manifest` breaks the reverb pairs shape. */
export function validateManifestSchema(manifest, expectedPairs = PAIR_COUNT) {
  const fail = (field) => {
    throw new ManifestSchemaError(`reverb pairs manifest: ${field}`);
  };
  const finite = Number.isFinite;
  if (manifest?.family !== FAMILY) fail(`family must be ${FAMILY}`);
  if (!Number.isInteger(manifest.round) || manifest.round < 1)
    fail("round must be an integer >= 1");
  if (
    !Number.isInteger(manifest.seed) ||
    manifest.seed < 0 ||
    manifest.seed > 0xffffffff
  )
    fail("seed must be a uint32");
  if (
    typeof manifest.renderer?.id !== "string" ||
    typeof manifest.renderer.real_path !== "boolean"
  )
    fail("renderer must be {id, real_path}");
  if (!manifest.hidden_fields?.includes("meta"))
    fail("hidden_fields must include meta");
  if (!Array.isArray(manifest.pairs) || manifest.pairs.length !== expectedPairs)
    fail(`pairs must hold ${expectedPairs} items`);
  if (!(manifest.listening_seconds <= LISTENING_MAX_SEC))
    fail("listening_seconds over budget");
  const ids = new Set();
  for (const p of manifest.pairs) {
    for (const key of ["id", "a", "b", "question"])
      if (typeof p?.[key] !== "string" || !p[key])
        fail(`pair missing required string ${key}`);
    if (ids.has(p.id)) fail(`pair id ${p.id} must be unique`);
    ids.add(p.id);
    if (
      ![p.a, p.b].every((s) => s.startsWith("clips/") && s.endsWith(".wav")) ||
      p.a === p.b
    )
      fail(`pair ${p.id} sides must be two distinct clips/*.wav`);
    const m = p.meta;
    if (!AXES.includes(m?.axis)) fail(`pair ${p.id} meta.axis`);
    if (!FIXTURES.includes(m.fixture)) fail(`pair ${p.id} meta.fixture`);
    if (
      m.a_variant === m.b_variant ||
      ![m.a_variant, m.b_variant].every((v) =>
        Object.hasOwn(VARIANTS[m.axis], v),
      )
    )
      fail(`pair ${p.id} variants`);
    if (!(m.lufs_delta_db <= LUFS_MATCH_MAX_DB))
      fail(`pair ${p.id} lufs_delta_db`);
    if (![m.rt60_a_s, m.rt60_b_s].every((s) => finite(s) && s > 0))
      fail(`pair ${p.id} rt60_a_s/rt60_b_s`);
    if (![m.lufs_a, m.lufs_b].every(finite)) fail(`pair ${p.id} lufs_a/lufs_b`);
    if (![m.wet_re_dry_db?.a, m.wet_re_dry_db?.b].every(finite))
      fail(`pair ${p.id} wet_re_dry_db`);
  }
}

//----------------------------------------------------------------------------- export
/**
 * Render, measure, level-match, blind and write the reverb pairs to `outDir`; return the manifest.
 * @param {{outDir:string, renderer:{id:string, realPath:boolean, supportedOptions(kernel:string):Set<string>,
 *   render(req:object):Promise<Float64Array[]>}, allowTestDouble?:boolean, seed?:number, sampleRate?:number,
 *   fixtures?:string[], clipSec?:number}} opts
 */
export async function exportReverbPairs({
  outDir,
  renderer,
  allowTestDouble = false,
  seed = DEFAULT_SEED,
  sampleRate = SAMPLE_RATE,
  fixtures = FIXTURES,
  clipSec = CLIP_SEC,
}) {
  if (
    typeof renderer?.render !== "function" ||
    typeof renderer.supportedOptions !== "function"
  )
    throw new Error(
      "renderer {id, realPath, render, supportedOptions} is required",
    );
  if (renderer.realPath !== true && !allowTestDouble)
    throw new Error(
      `renderer ${renderer.id} is not a real-path renderer; pass allowTestDouble only from tests`,
    );
  if (!outDir) throw new Error("--out <dir> is required");
  if (existsSync(outDir) && readdirSync(outDir).length > 0)
    throw new Error(
      `--out ${outDir} is not empty; refusing to overwrite an earlier rating round`,
    );
  const unknown = fixtures.filter((f) => !FIXTURES.includes(f));
  if (fixtures.length === 0 || unknown.length > 0)
    throw new Error(
      `fixtures must be a non-empty subset of ${FIXTURES.join(",")}`,
    );
  seed >>>= 0;
  const sr = sampleRate;
  const n = Math.round(clipSec * sr);
  const dry = Object.fromEntries(
    fixtures.map((f) => [f, synthFixture(f, n, sr, seed)]),
  );
  const burst = pinkBurst(sr, seed);

  const render = async (input, fixture, axis, variant, output, file) => {
    const out = await renderer.render({
      kernel: "reverb",
      input,
      sampleRate: sr,
      seed,
      fixture,
      axis,
      variant,
      options: variantOptions(axis, variant),
      output,
    });
    if (
      !Array.isArray(out) ||
      out.length !== 2 ||
      out.some((ch) => ch.length !== input[0].length)
    )
      throw new Error(
        `renderer ${renderer.id} broke the contract for ${fixture}|${axis}|${variant}|${output}`,
      );
    _veto(out, file, fixture, variant);
    return out;
  };

  const order = canonicalPairs(fixtures).map((p) => ({ ...p }));
  const next = _rng(seed);
  for (let i = order.length - 1; i > 0; i--) {
    const j = Math.floor(next() * (i + 1));
    [order[i], order[j]] = [order[j], order[i]];
  }
  const mixCache = new Map();
  const rt60Cache = new Map();
  const clips = [];
  const pairs = [];
  const blindKey = { seed, pairs: [] };
  for (const [idx, spec] of order.entries()) {
    const id = `p${String(idx + 1).padStart(2, "0")}`;
    const [aVar, bVar] = next() < 0.5 ? [spec.b, spec.a] : [spec.a, spec.b];
    const sides = [];
    for (const variant of [aVar, bVar]) {
      _assertVariantSupported(spec.axis, variant, renderer);
      const raw = `clips/${id}-raw.wav`;
      const vKey = `${spec.axis}|${variant}`;
      if (!rt60Cache.has(vKey)) {
        const ir = await render(
          burst,
          "pink-burst",
          spec.axis,
          variant,
          "wet",
          raw,
        );
        rt60Cache.set(
          vKey,
          _round((schroederT30(ir[0], sr) + schroederT30(ir[1], sr)) / 2, 2),
        );
      }
      const fKey = `${spec.fixture}|${vKey}`;
      if (!mixCache.has(fKey)) {
        const input = dry[spec.fixture].channels;
        const mix = await render(
          input,
          spec.fixture,
          spec.axis,
          variant,
          "mix",
          raw,
        );
        const wet = await render(
          input,
          spec.fixture,
          spec.axis,
          variant,
          "wet",
          raw,
        );
        const wetReDry = _round(
          shortTermLufs(wet, sr) - shortTermLufs(input, sr),
          2,
        );
        mixCache.set(fKey, { mix, wetReDry });
      }
      sides.push({ ...mixCache.get(fKey), rt60: rt60Cache.get(vKey) });
    }
    const matched = levelMatchPair(sides[0].mix, sides[1].mix, sr);
    if (!(matched.lufs_delta_db <= LUFS_MATCH_MAX_DB))
      throw new Error(
        `pair ${id} sides differ by ${matched.lufs_delta_db} LU after matching`,
      );
    const a = `clips/${id}-a.wav`;
    const b = `clips/${id}-b.wav`;
    _veto(matched.a, a, spec.fixture, aVar);
    _veto(matched.b, b, spec.fixture, bVar);
    clips.push([a, matched.a], [b, matched.b]);
    pairs.push({
      id,
      a,
      b,
      question: QUESTION,
      meta: {
        key: spec.key,
        axis: spec.axis,
        fixture: spec.fixture,
        a_variant: aVar,
        b_variant: bVar,
        options: {
          a: variantOptions(spec.axis, aVar),
          b: variantOptions(spec.axis, bVar),
        },
        lufs_a: matched.lufs_a,
        lufs_b: matched.lufs_b,
        lufs_delta_db: matched.lufs_delta_db,
        match_gain_db: matched.match_gain_db,
        rt60_a_s: sides[0].rt60,
        rt60_b_s: sides[1].rt60,
        wet_re_dry_db: { a: sides[0].wetReDry, b: sides[1].wetReDry },
      },
    });
    blindKey.pairs.push({ id, a_variant: aVar, b_variant: bVar, a, b });
  }

  const manifest = {
    family: FAMILY,
    round: 1,
    seed,
    generated_by: GENERATED_BY,
    renderer: { id: renderer.id, real_path: renderer.realPath },
    sample_rate: sr,
    clip_seconds: clipSec,
    samples: n,
    lufs_match_max_db: LUFS_MATCH_MAX_DB,
    listening_seconds: listeningSeconds(pairs.length, clipSec),
    fixtures: fixtures.map((name) => ({
      name,
      source: "synthesized",
      peak_dbfs: dry[name].peak_dbfs,
    })),
    base_options: BASE_OPTIONS,
    variants: VARIANTS,
    ladders: {
      rt60_s: RT60_LADDER_SEC,
      wet_db: WET_LADDER_DB,
      engine_rt60_s: ENGINE_RT60_SEC,
    },
    rt60_method: "schroeder-t30, 10 ms pink burst, wet only",
    vetoes_applied: ["finite", "subnormal", "peak"],
    hidden_fields: ["meta"],
    pairs,
  };
  validateManifestSchema(manifest, order.length);

  mkdirSync(join(outDir, "clips"), { recursive: true });
  for (const [rel, channels] of clips)
    writeFileSync(join(outDir, rel), _encodeWav(channels, sr));
  writeFileSync(
    join(outDir, "pairs.json"),
    `${JSON.stringify(manifest, null, 2)}\n`,
  );
  writeFileSync(
    join(outDir, "blind_key.json"),
    `${JSON.stringify(blindKey, null, 2)}\n`,
  );
  return manifest;
}

function _encodeWav(channels, sr) {
  const n = channels[0].length;
  const buf = Buffer.alloc(44 + n * 4);
  buf.write("RIFF", 0);
  buf.writeUInt32LE(36 + n * 4, 4);
  buf.write("WAVEfmt ", 8);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(2, 22);
  buf.writeUInt32LE(sr, 24);
  buf.writeUInt32LE(sr * 4, 28);
  buf.writeUInt16LE(4, 32);
  buf.writeUInt16LE(16, 34);
  buf.write("data", 36);
  buf.writeUInt32LE(n * 4, 40);
  for (let i = 0; i < n; i++)
    for (let c = 0; c < 2; c++)
      buf.writeInt16LE(Math.round(channels[c][i] * 32767), 44 + i * 4 + c * 2);
  return buf;
}

//----------------------------------------------------------------------------- CLI
function _parseArgs(argv) {
  const opts = {};
  for (let i = 0; i < argv.length; i += 2) {
    const [flag, val] = [argv[i], argv[i + 1]];
    if (val === undefined) throw new Error(`${flag} needs a value`);
    if (flag === "--out") opts.outDir = val;
    else if (flag === "--seed") opts.seed = Number(val);
    else if (flag === "--sample-rate") opts.sampleRate = Number(val);
    else throw new Error(`unknown argument ${flag}`);
  }
  if (
    "seed" in opts &&
    !(Number.isInteger(opts.seed) && opts.seed >= 0 && opts.seed <= 0xffffffff)
  )
    throw new Error("invalid --seed");
  if (
    "sampleRate" in opts &&
    !(Number.isInteger(opts.sampleRate) && opts.sampleRate > 0)
  )
    throw new Error("invalid --sample-rate");
  if (!opts.outDir) throw new Error("--out <dir> is required");
  return opts;
}

/** CLI entry: 0 written, 1 bad arguments or a failed export, 2 UNAVAILABLE (no real render path). */
export async function main(argv) {
  let opts;
  try {
    opts = _parseArgs(argv);
  } catch (err) {
    console.error(`[ERROR] ${err.message}`);
    return 1;
  }
  console.log(
    `[INFO] listening time ${listeningSeconds()} s for ${PAIR_COUNT} pairs (budget ${LISTENING_MAX_SEC} s)`,
  );
  let renderer;
  try {
    renderer = resolveRealRenderer();
  } catch (err) {
    if (!(err instanceof UnavailableError)) throw err;
    console.error(`[UNAVAILABLE] ${err.message}`);
    return EXIT_UNAVAILABLE;
  }
  try {
    const m = await exportReverbPairs({ ...opts, renderer });
    console.log(
      `[OK] wrote ${m.pairs.length} pairs, listening ${m.listening_seconds} s, manifest ${join(opts.outDir, "pairs.json")}, seed ${m.seed}`,
    );
    return 0;
  } catch (err) {
    console.error(`[ERROR] ${err.message}`);
    return 1;
  }
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  process.exitCode = await main(process.argv.slice(2));
}
