#!/usr/bin/env node
/**
 * Export blind A/B pairs for Color FX voicing (issue #15220, COLORFX).
 *
 * This module owns fixture synthesis, measurements, vetoes, pairing and WAV output.
 * It deliberately owns no effect DSP: production renders must arrive through the
 * #9774 adapter. Until that adapter is wired, the CLI reports [UNAVAILABLE].
 */
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  ManifestSchemaError,
  UnavailableError,
  _house124,
  _rng,
  clipSeconds,
  levelMatchPair,
} from "./export-time-fx-rating-pairs.mjs";

export { ManifestSchemaError, UnavailableError, _rng, clipSeconds, levelMatchPair };

export const DEFAULT_SEED = 0x5eed5220;
export const SAMPLE_RATE = 48000;
export const BPM = 124;
export const CLIP_BARS = 4;
export const BEATS_PER_BAR = 4;
export const CLIP_BEATS = CLIP_BARS * BEATS_PER_BAR;
export const TAIL_SECONDS = 13;
export const TAIL_LIMIT_SECONDS = 12;
export const PROXY_SECONDS = 2;
export const LUFS_MATCH_MAX_DB = 0.5;
export const LISTENING_MAX_SEC = 300;
export const DRY_RMS_DBFS = -23;
export const FIXTURE_PEAK_MAX_DBFS = -3;
export const FIXTURE_NAMES = Object.freeze(["house-124", "pad-124"]);
export const EFFECTS = Object.freeze(["ECHO", "SPACE"]);
export const AXES = Object.freeze(["wet-return", "send-tone-dark", "send-tone-bright"]);
export const QUESTION = "Which Color FX voicing sounds better?";
export const EXIT_UNAVAILABLE = 2;
export const FAMILY = "color-fx";

// Numeric tables mirror color-fx-variants.ts and color-fx-graph.ts (#15219/#10063);
// this Node exporter cannot import the frontend's $lib alias.
export const VARIANTS = Object.freeze({
  "wet-return": Object.freeze({
    "0.6": Object.freeze({ wet: 0.6 }),
    "0.8": Object.freeze({ wet: 0.8 }),
    "1.0": Object.freeze({ wet: 1.0 }),
  }),
  "send-tone-dark": Object.freeze({
    "500": Object.freeze({ darkHzFar: 500 }),
    "700": Object.freeze({ darkHzFar: 700 }),
    "1000": Object.freeze({ darkHzFar: 1000 }),
  }),
  "send-tone-bright": Object.freeze({
    "1600": Object.freeze({ brightHzFar: 1600 }),
    "2400": Object.freeze({ brightHzFar: 2400 }),
    "3600": Object.freeze({ brightHzFar: 3600 }),
  }),
});

// Reference voicing mirrors ColorFxVoicing's production defaults: 3/4-beat ECHO,
// 0.55 feedback and the reference tone/wet endpoints.
export const BASE_OPTIONS = Object.freeze({
  echoWet: 0.8,
  spaceWet: 0.8,
  darkHzFar: 700,
  brightHzFar: 2400,
  echoFeedback: 0.55,
  echoDefaultBeats: 0.75,
});

export const CANONICAL_PAIRS = Object.freeze([
  { key: "echo-wet-0.6-0.8", effect: "ECHO", axis: "wet-return", a: "0.6", b: "0.8" },
  { key: "echo-wet-0.8-1.0", effect: "ECHO", axis: "wet-return", a: "0.8", b: "1.0" },
  { key: "space-wet-0.6-0.8", effect: "SPACE", axis: "wet-return", a: "0.6", b: "0.8" },
  { key: "space-wet-0.8-1.0", effect: "SPACE", axis: "wet-return", a: "0.8", b: "1.0" },
  { key: "echo-dark-500-700", effect: "ECHO", axis: "send-tone-dark", a: "500", b: "700" },
  { key: "echo-dark-700-1000", effect: "ECHO", axis: "send-tone-dark", a: "700", b: "1000" },
  { key: "echo-bright-1600-2400", effect: "ECHO", axis: "send-tone-bright", a: "1600", b: "2400" },
  { key: "echo-bright-2400-3600", effect: "ECHO", axis: "send-tone-bright", a: "2400", b: "3600" },
].map(Object.freeze));

export const PAIR_COUNT = CANONICAL_PAIRS.length * FIXTURE_NAMES.length;
export const REAL_PATH_DEPENDENCIES = Object.freeze([
  {
    issue: "#9774",
    what: "fx render harness",
    path: "apps/webui/frontend/tests/e2e/support/fx-render-harness.ts",
  },
  {
    issue: "#15219",
    what: "Color FX graph",
    path: "apps/webui/frontend/src/lib/rb/color-fx-graph.ts",
  },
  {
    issue: "#9776",
    what: "A/B page manifest schema",
    path: "tools/fx-ab/manifest.schema.json",
  },
]);

const REPO_ROOT = fileURLToPath(new URL("..", import.meta.url));
const GENERATED_BY = "scripts/export-color-fx-pairs.mjs";
const FLT_MIN_NORMAL = 1.1754943508222875e-38;
const _round = (value, dp = 3) => Math.round(value * 10 ** dp) / 10 ** dp + 0;
const _dbToLin = (db) => 10 ** (db / 20);
const _beatToSample = (beats, bpm, sampleRate) =>
  Math.round(((beats * 60) / bpm) * sampleRate);

export class VetoError extends Error {
  /** @param {Record<string, unknown>} fields */
  constructor(fields) {
    super(
      `veto ${fields.veto} failed: file=${fields.file ?? "n/a"} fixture=${fields.fixture ?? "n/a"} effect=${fields.effect ?? "n/a"} variant=${fields.variant ?? "n/a"} position=${fields.position ?? "n/a"} measured=${fields.measured} limit=${fields.limit}`,
    );
    Object.assign(this, fields);
    this.name = "VetoError";
  }
}

/** Return the only supported production renderer, or explain why it is unavailable. */
export function resolveRealRenderer(repoRoot = REPO_ROOT) {
  const missing = REAL_PATH_DEPENDENCIES.filter((dependency) =>
    !existsSync(join(repoRoot, dependency.path)),
  );
  if (missing.length > 0) {
    const names = missing
      .map((dependency) => `${dependency.issue} ${dependency.what} (${dependency.path})`)
      .join(", ");
    throw new UnavailableError(
      `UNAVAILABLE: color-fx calibration renders only through the shipped graph; missing ${names}`,
      missing,
    );
  }
  throw new UnavailableError(
    "UNAVAILABLE: the #9774 harness and Color FX graph are present but this script has no voicing/wet-bus adapter yet; wire resolveRealRenderer",
    [],
  );
}

function _rms(channels, from = 0, to = channels[0].length) {
  let sum = 0;
  let count = 0;
  for (const channel of channels) {
    for (let index = from; index < to; index++) {
      sum += channel[index] ** 2;
      count++;
    }
  }
  return Math.sqrt(sum / count);
}

function _peak(channels) {
  let peak = 0;
  for (const channel of channels)
    for (const sample of channel) peak = Math.max(peak, Math.abs(sample));
  return peak;
}

function _normaliseFixture(name, source, channels) {
  const rms = _rms(channels);
  if (!(rms > 0) || !Number.isFinite(rms))
    throw new Error(`fixture ${name} has no finite non-zero RMS`);
  const gain = _dbToLin(DRY_RMS_DBFS) / rms;
  const scaled = channels.map((channel) =>
    Float64Array.from(channel, (sample) => sample * gain),
  );
  const peakDbfs = _round(20 * Math.log10(_peak(scaled)), 2);
  if (peakDbfs > FIXTURE_PEAK_MAX_DBFS)
    throw new Error(
      `fixture ${name} peaks at ${peakDbfs} dBFS after RMS normalisation to ${DRY_RMS_DBFS} dBFS, limit ${FIXTURE_PEAK_MAX_DBFS}`,
    );
  return {
    name,
    source,
    generator: name === "house-124" ? "_house124" : "_pad124",
    generator_version: 1,
    channels: scaled,
    dry_rms_dbfs: DRY_RMS_DBFS,
    peak_dbfs: peakDbfs,
    normalization_gain_db: _round(20 * Math.log10(gain), 6),
  };
}

function _pad124(length, sampleRate, bpm, seed) {
  const frequencies = [130.81, 164.81, 196, 246.94];
  const beat = (60 / bpm) * sampleRate;
  const out = [new Float64Array(length), new Float64Array(length)];
  out.forEach((channel, side) => {
    const detune = side === 0 ? 0.997 : 1.003;
    const phases = frequencies.map(() => 0);
    const random = _rng(seed ^ (0x2200 + side));
    for (let index = 0; index < length; index++) {
      const beatPosition = (index / beat) % 1;
      const envelope = Math.min(1, index / Math.max(1, sampleRate * 0.025)) *
        Math.min(1, (length - index) / Math.max(1, sampleRate * 0.06));
      let sample = 0;
      frequencies.forEach((frequency, tone) => {
        phases[tone] += (2 * Math.PI * frequency * detune) / sampleRate;
        sample += Math.sin(phases[tone]);
      });
      sample += 0.02 * (random() * 2 - 1) * Math.sin(2 * Math.PI * beatPosition);
      channel[index] = envelope * sample;
    }
  });
  return out;
}

function _buildFixtures(clipSamples, sampleRate, bpm, seed) {
  const house = _normaliseFixture(
      "house-124",
      "synthesized",
      _house124(clipSamples, sampleRate, bpm, seed),
  );
  const pad = _normaliseFixture(
      "pad-124",
      "synthesized",
      _pad124(clipSamples, sampleRate, bpm, seed ^ 0x55aa),
  );
  house.seed = seed;
  pad.seed = seed ^ 0x55aa;
  return [house, pad];
}

function _zeros(channels = 2, length) {
  return Array.from({ length: channels }, () => new Float64Array(length));
}

function _withSilence(channels, length) {
  return channels.map((channel) => {
    const result = new Float64Array(length);
    result.set(channel);
    return result;
  });
}

function _checkChannels(value, length, context, { checkPeak = true } = {}) {
  if (!Array.isArray(value) || value.length !== 2)
    throw new VetoError({ veto: "renderer-contract", ...context, measured: "channels", limit: "stereo" });
  for (const channel of value) {
    if (!(channel instanceof Float64Array) || channel.length !== length)
      throw new VetoError({ veto: "renderer-contract", ...context, measured: channel?.length ?? "missing", limit: length });
    for (const sample of channel) {
      if (!Number.isFinite(sample) || (sample !== 0 && Math.abs(sample) < FLT_MIN_NORMAL))
        throw new VetoError({ veto: "finite", ...context, measured: sample, limit: "finite normal float64" });
      if (checkPeak && Math.abs(sample) > 1)
        throw new VetoError({ veto: "peak", ...context, measured: Math.abs(sample), limit: 1 });
    }
  }
}

function _renderContext(pair, variant, fixture, purpose, position) {
  return {
    file: `clips/${pair?.key ?? "diagnostic"}-${purpose}.wav`,
    fixture: fixture?.name,
    effect: pair?.effect,
    variant,
    position,
    purpose,
  };
}

function _eventsFor(axis) {
  if (axis === "wet-return") return [0, 0.25, 0.75, 1];
  if (axis === "send-tone-dark") return [0, 0.25];
  return [1, 0.75];
}

function _eventProgram(axis, sampleRate, bpm, clipSamples) {
  const values = _eventsFor(axis);
  const segmentBeats = axis === "wet-return" ? 4 : 8;
  const events = values.map((value, index) => ({
    sample: _beatToSample(index * segmentBeats, bpm, sampleRate),
    value,
  }));
  events.push({ sample: clipSamples, value: 0.5 });
  return events;
}

function _optionsFor(pair, variant) {
  const options = { ...BASE_OPTIONS };
  const changes = VARIANTS[pair.axis]?.[variant];
  if (!changes) throw new Error(`unknown ${pair.axis} variant ${variant}`);
  if (pair.axis === "wet-return") {
    options[pair.effect === "ECHO" ? "echoWet" : "spaceWet"] = changes.wet;
  } else Object.assign(options, changes);
  return options;
}

function _variantSupported(renderer, pair, variant) {
  if (typeof renderer.supportedOptions !== "function") return;
  const supported = renderer.supportedOptions(pair.effect);
  if (!(supported instanceof Set)) return;
  const optionKeys = Object.keys(_optionsFor(pair, variant));
  const unsupported = optionKeys.filter((key) => !supported.has(key));
  if (unsupported.length > 0)
    throw new Error(
      `renderer ${renderer.id} lacks Color FX options ${unsupported.join(", ")} for ${pair.effect}`,
    );
}

function _clickInput(length) {
  const click = _zeros(2, length);
  click[0][0] = 0.5;
  click[1][0] = 0.5;
  return click;
}

function _pinkInput(length, sampleRate, seed, excitationFrames) {
  const result = _zeros(2, length);
  result.forEach((channel, side) => {
    const random = _rng(seed ^ (0x3300 + side));
    const octave = new Float64Array(8);
    let held = 0;
    for (let index = 0; index < Math.min(length, excitationFrames); index++) {
      for (let bit = 0; bit < octave.length; bit++) {
        if (index % 2 ** bit === 0) octave[bit] = random() * 2 - 1;
      }
      held = octave.reduce((sum, value) => sum + value, 0) / Math.sqrt(octave.length);
      channel[index] = held * 0.15;
    }
  });
  return result;
}

function _fft(real, imaginary) {
  const length = real.length;
  for (let i = 1, j = 0; i < length; i++) {
    let bit = length >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) {
      [real[i], real[j]] = [real[j], real[i]];
      [imaginary[i], imaginary[j]] = [imaginary[j], imaginary[i]];
    }
  }
  for (let size = 2; size <= length; size <<= 1) {
    const half = size >> 1;
    const phase = (-2 * Math.PI) / size;
    for (let start = 0; start < length; start += size) {
      for (let offset = 0; offset < half; offset++) {
        const angle = phase * offset;
        const wr = Math.cos(angle);
        const wi = Math.sin(angle);
        const even = start + offset;
        const odd = even + half;
        const tr = wr * real[odd] - wi * imaginary[odd];
        const ti = wr * imaginary[odd] + wi * real[odd];
        real[odd] = real[even] - tr;
        imaginary[odd] = imaginary[even] - ti;
        real[even] += tr;
        imaginary[even] += ti;
      }
    }
  }
}

/** Measure the wet-to-dry energy ratio in dB over the first `seconds`. */
export function wetToDryDb(wet, dry, sampleRate, seconds = PROXY_SECONDS, context = {}) {
  const frames = Math.min(wet[0].length, dry[0].length, Math.round(seconds * sampleRate));
  let wetEnergy = 0;
  let dryEnergy = 0;
  for (let channel = 0; channel < 2; channel++) {
    for (let index = 0; index < frames; index++) {
      wetEnergy += wet[channel][index] ** 2;
      dryEnergy += dry[channel][index] ** 2;
    }
  }
  if (!(dryEnergy > 0) || !Number.isFinite(dryEnergy))
    throw new VetoError({ veto: "wet-to-dry", ...context, measured: dryEnergy, limit: "> 0 and finite dry energy" });
  if (!(wetEnergy > 0) || !Number.isFinite(wetEnergy))
    throw new VetoError({ veto: "wet-to-dry", ...context, measured: wetEnergy, limit: "> 0 and finite wet energy" });
  return _round(10 * Math.log10(wetEnergy / dryEnergy), 3);
}

/** Measure a positive-frequency wet spectral centroid using Hann-windowed radix-2 FFTs. */
export function spectralCentroid(channels, sampleRate, seconds = PROXY_SECONDS, context = {}) {
  const windowSize = 2048;
  const hop = 1024;
  const frames = Math.min(channels[0].length, Math.round(seconds * sampleRate));
  let weighted = 0;
  let magnitudeTotal = 0;
  let windows = 0;
  for (let start = 0; start + windowSize <= frames; start += hop) {
    for (const channel of channels) {
      const real = new Float64Array(windowSize);
      const imaginary = new Float64Array(windowSize);
      for (let index = 0; index < windowSize; index++) {
        const hann = 0.5 - 0.5 * Math.cos((2 * Math.PI * index) / (windowSize - 1));
        real[index] = channel[start + index] * hann;
      }
      _fft(real, imaginary);
      for (let bin = 1; bin < windowSize / 2; bin++) {
        const magnitude = Math.hypot(real[bin], imaginary[bin]);
        const hz = (bin * sampleRate) / windowSize;
        weighted += hz * magnitude;
        magnitudeTotal += magnitude;
      }
      windows++;
    }
  }
  if (windows === 0 || !(magnitudeTotal > 0) || !Number.isFinite(magnitudeTotal))
    throw new VetoError({ veto: "spectral-centroid", ...context, measured: magnitudeTotal, limit: "> 0 and finite magnitude" });
  return _round(weighted / magnitudeTotal, 3);
}

export const wetSpectralCentroid = spectralCentroid;

function _tailResult(channels, sendClosingSample, sampleRate, dryPeak, context) {
  const required = sendClosingSample + Math.round(TAIL_SECONDS * sampleRate);
  if (channels[0].length < required)
    throw new VetoError({ veto: "tail-observation", ...context, measured: channels[0].length, limit: required });
  if (!(dryPeak > 0) || !Number.isFinite(dryPeak))
    throw new VetoError({ veto: "tail-reference", ...context, measured: dryPeak, limit: "> 0 and finite" });
  const threshold = Math.min(1, dryPeak) * 10 ** (-90 / 20);
  let lastAbove = -1;
  for (let index = sendClosingSample; index < channels[0].length; index++) {
    const magnitude = Math.max(Math.abs(channels[0][index]), Math.abs(channels[1][index]));
    if (magnitude >= threshold) lastAbove = index;
  }
  const decaySeconds = lastAbove < 0 ? 0 : (lastAbove - sendClosingSample + 1) / sampleRate;
  if (decaySeconds > TAIL_LIMIT_SECONDS)
    throw new VetoError({ veto: "tail-decay", ...context, measured: decaySeconds, limit: TAIL_LIMIT_SECONDS });
  return {
    threshold: _round(threshold, 12),
    decay_seconds: _round(decaySeconds, 6),
    observation_seconds: TAIL_SECONDS,
  };
}

function _scale(channels, db) {
  const gain = _dbToLin(db);
  return channels.map((channel) => Float64Array.from(channel, (sample) => sample * gain));
}

function _applyGain(channels, gainDb) {
  return _scale(channels, gainDb);
}

function _encodeWav(channels, sampleRate) {
  const frames = channels[0].length;
  const output = Buffer.alloc(44 + frames * 4);
  output.write("RIFF", 0);
  output.writeUInt32LE(36 + frames * 4, 4);
  output.write("WAVEfmt ", 8);
  output.writeUInt32LE(16, 16);
  output.writeUInt16LE(1, 20);
  output.writeUInt16LE(2, 22);
  output.writeUInt32LE(sampleRate, 24);
  output.writeUInt32LE(sampleRate * 4, 28);
  output.writeUInt16LE(4, 32);
  output.writeUInt16LE(16, 34);
  output.write("data", 36);
  output.writeUInt32LE(frames * 4, 40);
  for (let index = 0; index < frames; index++) {
    output.writeInt16LE(Math.round(channels[0][index] * 32767), 44 + index * 4);
    output.writeInt16LE(Math.round(channels[1][index] * 32767), 46 + index * 4);
  }
  return output;
}

function _assertDestination(outDir) {
  if (typeof outDir !== "string" || !outDir) throw new Error("--out <dir> is required");
  if (existsSync(outDir) && readdirSync(outDir).length > 0)
    throw new Error(`--out ${outDir} is not empty; refusing to overwrite an earlier rating round`);
}

function _assertManifestValue(value, field, { min = -Infinity, max = Infinity } = {}) {
  if (!Number.isFinite(value) || value < min || value > max)
    throw new ManifestSchemaError(`pair metric ${field} must be finite and in ${min}..${max}`);
}

function _assertRequiredSchema(manifest, repoRoot) {
  const schemaPath = join(repoRoot, "tools/fx-ab/manifest.schema.json");
  if (!existsSync(schemaPath)) return;
  let schema;
  try {
    schema = JSON.parse(readFileSync(schemaPath, "utf8"));
  } catch (error) {
    throw new ManifestSchemaError(`cannot read manifest schema: ${error instanceof Error ? error.message : String(error)}`);
  }
  for (const field of schema.required ?? ["family", "round", "pairs"]) {
    if (!(field in manifest)) throw new ManifestSchemaError(`manifest missing required field ${field}`);
  }
  for (const pair of manifest.pairs ?? []) {
    for (const field of ["id", "a", "b", "question"])
      if (typeof pair?.[field] !== "string" || !pair[field])
        throw new ManifestSchemaError(`pair missing required string ${field}`);
  }
}

/** Validate the family-specific manifest before any file is written. */
export function validateManifestSchema(manifest, repoRoot = REPO_ROOT) {
  const fail = (field) => {
    throw new ManifestSchemaError(`color-fx pairs manifest: ${field}`);
  };
  if (manifest?.family !== FAMILY) fail(`family must be ${FAMILY}`);
  if (manifest?.round !== 1) fail("round must be 1");
  if (!Number.isInteger(manifest?.seed) || manifest.seed < 0 || manifest.seed > 0xffffffff) fail("seed must be a uint32");
  if (typeof manifest?.renderer?.id !== "string" || !manifest.renderer.id || typeof manifest.renderer.real_path !== "boolean") fail("renderer must be {id, real_path}");
  if (!Array.isArray(manifest.hidden_fields) || !manifest.hidden_fields.includes("meta")) fail("hidden_fields must include meta");
  if (!Array.isArray(manifest.pairs) || manifest.pairs.length !== PAIR_COUNT) fail(`pairs must hold ${PAIR_COUNT} items`);
  if (!Number.isFinite(manifest.listening_seconds) || manifest.listening_seconds < 0 || manifest.listening_seconds > LISTENING_MAX_SEC) fail("listening_seconds must be finite and within budget");
  if (!Number.isFinite(manifest.preview_listening_seconds) || manifest.preview_listening_seconds < 0 || manifest.preview_listening_seconds > LISTENING_MAX_SEC) fail("preview_listening_seconds must be finite and within budget");
  if (manifest.bpm !== BPM || manifest.bars !== CLIP_BARS || !Number.isInteger(manifest.sample_rate) || manifest.sample_rate < 12000 || manifest.sample_rate > 192000) fail("sample timing");
  const expectedSamples = _beatToSample(CLIP_BEATS, BPM, manifest.sample_rate);
  if (!Number.isInteger(manifest.samples) || manifest.samples !== expectedSamples || !Number.isInteger(manifest.excerpt_samples) || manifest.excerpt_samples !== manifest.samples) fail("excerpt_samples");
  const expectedPreview = _round(PAIR_COUNT * clipSeconds(BPM, CLIP_BARS), 2);
  if (manifest.preview_listening_seconds !== expectedPreview || manifest.listening_seconds !== _round(expectedPreview * 2, 2)) fail("listening totals");
  if (JSON.stringify(manifest.base_options) !== JSON.stringify(BASE_OPTIONS) || JSON.stringify(manifest.variants) !== JSON.stringify(VARIANTS)) fail("reference options");
  if (!Array.isArray(manifest.fixtures) || manifest.fixtures.length !== FIXTURE_NAMES.length) fail("fixture provenance");
  for (const [index, fixture] of manifest.fixtures.entries()) {
    if (fixture?.name !== FIXTURE_NAMES[index] || fixture.source !== "synthesized" || fixture.generator !== (index === 0 ? "_house124" : "_pad124") || fixture.generator_version !== 1 || fixture.seed !== (index === 0 ? manifest.seed : (manifest.seed ^ 0x55aa))) fail("fixture provenance");
    _assertManifestValue(fixture.normalization?.target_rms_dbfs, `${fixture.name}.target_rms_dbfs`);
    _assertManifestValue(fixture.normalization?.gain_db, `${fixture.name}.normalization_gain_db`);
    _assertManifestValue(fixture.dry_rms_dbfs, `${fixture.name}.dry_rms_dbfs`);
    _assertManifestValue(fixture.peak_dbfs, `${fixture.name}.peak_dbfs`, { max: FIXTURE_PEAK_MAX_DBFS });
  }
  const ids = new Set();
  const paths = new Set();
  const keys = new Set();
  const expectedKeys = new Set(FIXTURE_NAMES.flatMap((fixture) => CANONICAL_PAIRS.map((pair) => `${pair.key}:${fixture}`)));
  for (const pair of manifest.pairs) {
    if (typeof pair?.id !== "string" || !/^p\d{2}$/.test(pair.id) || ids.has(pair.id)) fail(`pair ${pair?.id} id must be unique and neutral`);
    ids.add(pair.id);
    for (const side of ["a", "b"]) {
      if (pair[side] !== `clips/${pair.id}-${side}.wav` || paths.has(pair[side])) fail(`pair ${pair.id} ${side} path`);
      paths.add(pair[side]);
    }
    if (pair.a === pair.b || pair.question !== QUESTION) fail(`pair ${pair.id} public fields`);
    const meta = pair.meta;
    if (!meta || !EFFECTS.includes(meta.effect) || !AXES.includes(meta.axis) || !FIXTURE_NAMES.includes(meta.fixture)) fail(`pair ${pair.id} metadata identity`);
    if (keys.has(meta.key) || !expectedKeys.has(meta.key)) fail(`pair ${pair.id} canonical key must be unique and known`);
    keys.add(meta.key);
    const canonical = CANONICAL_PAIRS.find((candidate) => `${candidate.key}:${meta.fixture}` === meta.key);
    if (!canonical || !((meta.a_variant === canonical.a && meta.b_variant === canonical.b) || (meta.a_variant === canonical.b && meta.b_variant === canonical.a))) fail(`pair ${pair.id} canonical variants`);
    if (!Array.isArray(meta.knob_events) || meta.knob_events.length < 2 || meta.knob_events.at(-1)?.sample !== manifest.samples || meta.knob_events.at(-1)?.value !== 0.5) fail(`pair ${pair.id} knob events`);
    const expectedEvents = _eventProgram(meta.axis, manifest.sample_rate, manifest.bpm, manifest.excerpt_samples);
    if (JSON.stringify(meta.knob_events) !== JSON.stringify(expectedEvents)) fail(`pair ${pair.id} knob event program`);
    if (JSON.stringify(meta.options?.a) !== JSON.stringify(_optionsFor(meta, meta.a_variant)) || JSON.stringify(meta.options?.b) !== JSON.stringify(_optionsFor(meta, meta.b_variant))) fail(`pair ${pair.id} options`);
    _assertManifestValue(meta.lufs_a, `${pair.id}.lufs_a`);
    _assertManifestValue(meta.lufs_b, `${pair.id}.lufs_b`);
    _assertManifestValue(meta.lufs_delta_db, `${pair.id}.lufs_delta_db`, { min: 0, max: LUFS_MATCH_MAX_DB });
    _assertManifestValue(meta.match_gain_db?.a, `${pair.id}.match_gain_db.a`);
    _assertManifestValue(meta.match_gain_db?.b, `${pair.id}.match_gain_db.b`);
    for (const side of ["a", "b"]) {
      const proxy = meta.proxies?.[side];
      if (!proxy || !Array.isArray(proxy.positions) || proxy.positions.length === 0 || !proxy.listening_tail) fail(`pair ${pair.id} ${side} proxy record`);
      const expectedPositions = _proxyPositions(meta.axis);
      if (proxy.positions.length !== expectedPositions.length || proxy.positions.some((position, index) => position.knob_value !== expectedPositions[index])) fail(`pair ${pair.id} ${side} proxy positions`);
      for (const position of proxy.positions) {
        _assertManifestValue(position.knob_value, `${pair.id}.${side}.knob_value`, { min: 0, max: 1 });
        _assertManifestValue(position.wet_to_dry_db, `${pair.id}.${side}.wet_to_dry_db`, { min: -300, max: 100 });
        _assertManifestValue(position.wet_centroid_hz, `${pair.id}.${side}.wet_centroid_hz`, { min: 0, max: manifest.sample_rate / 2 });
        if (!position.diagnostic?.click || !position.diagnostic?.pink || position.diagnostic.click.kind !== "single-click" || position.diagnostic.pink.kind !== "pink-noise" || position.diagnostic.click.window_seconds !== PROXY_SECONDS || position.diagnostic.pink.window_seconds !== PROXY_SECONDS || !position.tail) fail(`pair ${pair.id} ${side} proxy provenance`);
        _assertManifestValue(position.tail.threshold, `${pair.id}.${side}.position_tail.threshold`, { min: 0 });
        if (position.tail.observation_seconds !== TAIL_SECONDS || position.tail.decay_seconds < 0 || position.tail.decay_seconds > TAIL_LIMIT_SECONDS) fail(`pair ${pair.id} ${side} position tail`);
      }
      _assertManifestValue(proxy.listening_tail.decay_seconds, `${pair.id}.${side}.listening_tail`);
      if (proxy.listening_tail.observation_seconds !== TAIL_SECONDS || proxy.listening_tail.decay_seconds > TAIL_LIMIT_SECONDS || proxy.listening_tail.matched !== true) fail(`pair ${pair.id} ${side} listening tail`);
    }
  }
  if (keys.size !== PAIR_COUNT) fail("canonical pair count");
  _assertRequiredSchema(manifest, repoRoot);
  return true;
}

export const assertPairsManifestShape = validateManifestSchema;

function _assertRenderer(renderer, allowTestDouble) {
  if (typeof renderer?.id !== "string" || typeof renderer.realPath !== "boolean" || typeof renderer.render !== "function")
    throw new Error("renderer {id, realPath, render} is required");
  if (renderer.realPath !== true && !allowTestDouble)
    throw new Error(`renderer ${renderer.id} is not a real-path renderer; pass allowTestDouble only from tests`);
}

async function _render(renderer, request, context) {
  const result = await renderer.render(request);
  if (!result || !("out" in result) || !("wet" in result))
    throw new VetoError({ veto: "renderer-contract", ...context, measured: "missing out/wet", limit: "{out, wet}" });
  _checkChannels(result.out, request.input[0].length, context);
  _checkChannels(result.wet, request.input[0].length, context, { checkPeak: false });
  return result;
}

function _proxyPositions(axis) {
  return _eventsFor(axis);
}

/**
 * @param {{outDir:string, renderer:object, allowTestDouble?:boolean, seed?:number, sampleRate?:number}} options
 */
export async function exportColorFxPairs({
  outDir,
  renderer,
  allowTestDouble = false,
  seed = DEFAULT_SEED,
  sampleRate = SAMPLE_RATE,
}) {
  _assertDestination(outDir);
  _assertRenderer(renderer, allowTestDouble);
  if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) throw new Error("invalid seed");
  if (!Number.isInteger(sampleRate) || sampleRate < 12000 || sampleRate > 192000) throw new Error("invalid sample rate");
  const clipSamples = _beatToSample(CLIP_BEATS, BPM, sampleRate);
  const firstBarSamples = _beatToSample(BEATS_PER_BAR, BPM, sampleRate);
  const tailSamples = Math.round(TAIL_SECONDS * sampleRate);
  const fixtures = _buildFixtures(clipSamples, sampleRate, BPM, seed);
  const next = _rng(seed);
  const work = [];
  for (const fixture of fixtures)
    for (const canonical of CANONICAL_PAIRS) work.push({ ...canonical, fixture });
  for (let index = work.length - 1; index > 0; index--) {
    const swapIndex = Math.floor(next() * (index + 1));
    [work[index], work[swapIndex]] = [work[swapIndex], work[index]];
  }
  const clipWrites = [];
  const pairs = [];
  const blindKey = { seed, pairs: [] };
  // Cache only reduced diagnostics. Raw renderer buffers stay scoped to one measurement.
  const diagnosticCache = new Map();

  for (let pairIndex = 0; pairIndex < work.length; pairIndex++) {
    const pair = work[pairIndex];
    const id = `p${String(pairIndex + 1).padStart(2, "0")}`;
    const swap = next() < 0.5;
    const variants = swap ? [pair.b, pair.a] : [pair.a, pair.b];
    const eventProgram = _eventProgram(pair.axis, sampleRate, BPM, clipSamples);
    const sides = [];
    for (const variant of variants) {
      _variantSupported(renderer, pair, variant);
      const options = _optionsFor(pair, variant);
      const positions = [];
      for (const position of _proxyPositions(pair.axis)) {
        const positionEvents = [
          { sample: 0, value: position },
          { sample: firstBarSamples, value: 0.5 },
        ];
        const diagnosticFrames = firstBarSamples + tailSamples;
        const diagnosticKey = `${pair.fixture.name}|${pair.effect}|${pair.axis}|${variant}|${position}|${sampleRate}|${seed}`;
        let diagnostic = diagnosticCache.get(diagnosticKey);
        if (!diagnostic) {
          const click = _clickInput(diagnosticFrames);
          const clickRequest = {
            effect: pair.effect,
            axis: pair.axis,
            variant,
            fixture: pair.fixture.name,
            purpose: "click-proxy",
            input: click,
            sampleRate,
            bpm: BPM,
            seed,
            options,
            knobEvents: positionEvents,
            requestedFrames: diagnosticFrames,
            sendClosingSample: firstBarSamples,
          };
          const clickContext = _renderContext(pair, variant, pair.fixture, "click-proxy", position);
          const clickRendered = await _render(renderer, clickRequest, clickContext);
          const pinkSeed = seed ^ pair.fixture.seed ^ Math.round(position * 100);
          const pink = _pinkInput(diagnosticFrames, sampleRate, pinkSeed, firstBarSamples);
          const pinkContext = { ...clickContext, purpose: "pink-proxy" };
          const pinkRendered = await _render(renderer, {
            ...clickRequest,
            purpose: "pink-proxy",
            input: pink,
            seed: pinkSeed,
          }, pinkContext);
          const tailInput = _withSilence(pair.fixture.channels.map((channel) => channel.slice(0, firstBarSamples)), diagnosticFrames);
          const tailContext = { ...clickContext, purpose: "tail-probe" };
          const tailRendered = await _render(renderer, {
            ...clickRequest,
            purpose: "tail-probe",
            input: tailInput,
          }, tailContext);
          const tail = _tailResult(tailRendered.out, firstBarSamples, sampleRate, _peak(tailInput), tailContext);
          diagnostic = {
            knob_value: position,
            wet_to_dry_db: wetToDryDb(clickRendered.wet, click, sampleRate, PROXY_SECONDS, clickContext),
            wet_centroid_hz: spectralCentroid(pinkRendered.wet, sampleRate, PROXY_SECONDS, pinkContext),
            diagnostic: {
              click: { kind: "single-click", seed, window_seconds: PROXY_SECONDS, normalization: { amplitude: 0.5, peak: 0.5 } },
              pink: { kind: "pink-noise", seed: pinkSeed, window_seconds: PROXY_SECONDS, fft_window: 2048, fft_hop: 1024, normalization: { amplitude: 0.15, peak: "measured" } },
            },
            tail,
          };
          diagnosticCache.set(diagnosticKey, diagnostic);
        }
        positions.push(structuredClone(diagnostic));
      }
      const listeningInput = _withSilence(pair.fixture.channels, clipSamples + tailSamples);
      const listeningContext = _renderContext(pair, variant, pair.fixture, "listening-tail", "program");
      const listeningRendered = await _render(renderer, {
        effect: pair.effect,
        axis: pair.axis,
        variant,
        fixture: pair.fixture.name,
        purpose: "listening-tail",
        input: listeningInput,
        sampleRate,
        bpm: BPM,
        seed,
        options,
        knobEvents: eventProgram,
        requestedFrames: listeningInput[0].length,
        sendClosingSample: clipSamples,
      }, listeningContext);
      _tailResult(listeningRendered.out, clipSamples, sampleRate, _peak(pair.fixture.channels), listeningContext);
      sides.push({ variant, options, positions, listeningOut: listeningRendered.out });
    }
    let matched;
    try {
      matched = levelMatchPair(
        sides[0].listeningOut.slice(0, 2).map((channel) => channel.slice(0, clipSamples)),
        sides[1].listeningOut.slice(0, 2).map((channel) => channel.slice(0, clipSamples)),
        sampleRate,
      );
    } catch (error) {
      throw new VetoError({
        veto: "lufs-match",
        file: `clips/${id}-a.wav,clips/${id}-b.wav`,
        fixture: pair.fixture.name,
        effect: pair.effect,
        variant: `${sides[0].variant}|${sides[1].variant}`,
        position: "program",
        purpose: "matched-excerpt",
        measured: error instanceof Error ? error.message : String(error),
        limit: LUFS_MATCH_MAX_DB,
      });
    }
    if (matched.lufs_delta_db > LUFS_MATCH_MAX_DB)
      throw new VetoError({ veto: "lufs-match", file: `clips/${id}-a.wav,clips/${id}-b.wav`, fixture: pair.fixture.name, effect: pair.effect, variant: `${sides[0].variant}|${sides[1].variant}`, position: "program", purpose: "matched-excerpt", measured: matched.lufs_delta_db, limit: LUFS_MATCH_MAX_DB });
    const matchedSides = [matched.a, matched.b];
    const matchedTails = [];
    for (let sideIndex = 0; sideIndex < sides.length; sideIndex++) {
      const side = sides[sideIndex];
      const gain = matched.match_gain_db[sideIndex === 0 ? "a" : "b"];
      const matchedTail = _applyGain(side.listeningOut, gain);
      const excerptContext = _renderContext(pair, side.variant, pair.fixture, `matched-${id}`, "excerpt");
      _checkChannels(matchedSides[sideIndex], clipSamples, excerptContext);
      const matchedTailResult = _tailResult(matchedTail, clipSamples, sampleRate, _peak(pair.fixture.channels), _renderContext(pair, side.variant, pair.fixture, `matched-${id}`, "program"));
      matchedTailResult.matched = true;
      matchedTailResult.gain_db = gain;
      matchedTails.push(matchedTailResult);
      const path = `clips/${id}-${sideIndex === 0 ? "a" : "b"}.wav`;
      clipWrites.push([path, matchedSides[sideIndex]]);
    }
    const aPath = `clips/${id}-a.wav`;
    const bPath = `clips/${id}-b.wav`;
    const meta = {
      key: `${pair.key}:${pair.fixture.name}`,
      effect: pair.effect,
      axis: pair.axis,
      fixture: pair.fixture.name,
      knob_events: eventProgram,
      a_variant: sides[0].variant,
      b_variant: sides[1].variant,
      options: { a: sides[0].options, b: sides[1].options },
      lufs_a: matched.lufs_a,
      lufs_b: matched.lufs_b,
      lufs_delta_db: matched.lufs_delta_db,
      match_gain_db: matched.match_gain_db,
      proxies: {
        a: { positions: sides[0].positions, listening_tail: matchedTails[0] },
        b: { positions: sides[1].positions, listening_tail: matchedTails[1] },
      },
    };
    pairs.push({ id, a: aPath, b: bPath, question: QUESTION, meta });
    blindKey.pairs.push({ id, a_variant: meta.a_variant, b_variant: meta.b_variant, a: aPath, b: bPath });
  }

  const previewSeconds = _round(PAIR_COUNT * clipSeconds(BPM, CLIP_BARS), 2);
  const listeningSeconds = _round(previewSeconds * 2, 2);
  if (listeningSeconds > LISTENING_MAX_SEC) throw new Error(`listening_seconds ${listeningSeconds} exceeds ${LISTENING_MAX_SEC} s budget`);
  const manifest = {
    family: FAMILY,
    round: 1,
    seed,
    generated_by: GENERATED_BY,
    renderer: { id: renderer.id, real_path: renderer.realPath },
    sample_rate: sampleRate,
    bpm: BPM,
    bars: CLIP_BARS,
    samples: clipSamples,
    excerpt_samples: clipSamples,
    preview_listening_seconds: previewSeconds,
    listening_seconds: listeningSeconds,
    fixtures: fixtures.map(({ name, source, generator, generator_version, seed: fixtureSeed, dry_rms_dbfs, peak_dbfs, normalization_gain_db }) => ({
      name,
      source,
      generator,
      generator_version,
      seed: fixtureSeed,
      normalization: { target_rms_dbfs: dry_rms_dbfs, gain_db: normalization_gain_db },
      dry_rms_dbfs,
      peak_dbfs,
    })),
    base_options: BASE_OPTIONS,
    variants: VARIANTS,
    proxy_definitions: {
      wet_to_dry: { window_seconds: PROXY_SECONDS, formula: "10*log10(sum(wet^2)/sum(dry^2))" },
      wet_spectral_centroid: { window: 2048, hop: 1024, window_function: "hann", excludes_dc: true },
    },
    vetoes_applied: ["renderer-contract", "finite", "peak", "wet-to-dry", "spectral-centroid", "tail-decay", "lufs-match"],
    hidden_fields: ["meta"],
    pairs,
  };
  validateManifestSchema(manifest);
  // Encode in memory before the first filesystem mutation. A late encoder failure
  // therefore cannot leave a partial round behind.
  const encodedClips = clipWrites.map(([relative, channels]) => [relative, _encodeWav(channels, sampleRate)]);
  mkdirSync(join(outDir, "clips"), { recursive: true });
  for (const [relative, encoded] of encodedClips) writeFileSync(join(outDir, relative), encoded);
  writeFileSync(join(outDir, "pairs.json"), `${JSON.stringify(manifest, null, 2)}\n`);
  writeFileSync(join(outDir, "blind_key.json"), `${JSON.stringify(blindKey, null, 2)}\n`);
  return manifest;
}

function _parseArgs(argv) {
  const options = {};
  for (let index = 0; index < argv.length; index++) {
    const flag = argv[index];
    const value = argv[++index];
    if (value === undefined || value.startsWith("--")) throw new Error(`${flag} needs a value`);
    if (flag === "--out") options.outDir = value;
    else if (flag === "--seed") options.seed = Number(value);
    else if (flag === "--sample-rate") options.sampleRate = Number(value);
    else throw new Error(`unknown argument ${flag}`);
  }
  if (!options.outDir) throw new Error("--out <dir> is required");
  if ("seed" in options && (!Number.isInteger(options.seed) || options.seed < 0 || options.seed > 0xffffffff)) throw new Error("invalid --seed");
  if ("sampleRate" in options && (!Number.isInteger(options.sampleRate) || options.sampleRate < 12000 || options.sampleRate > 192000)) throw new Error("invalid --sample-rate");
  _assertDestination(options.outDir);
  return options;
}

export async function main(argv) {
  let options;
  try {
    options = _parseArgs(argv);
  } catch (error) {
    console.error(`[ERROR] ${error instanceof Error ? error.message : String(error)}`);
    return 1;
  }
  let renderer;
  try {
    renderer = resolveRealRenderer();
  } catch (error) {
    if (error instanceof UnavailableError) {
      console.error(`[UNAVAILABLE] ${error.message}`);
      return EXIT_UNAVAILABLE;
    }
    console.error(`[ERROR] ${error instanceof Error ? error.message : String(error)}`);
    return 1;
  }
  try {
    const manifest = await exportColorFxPairs({ ...options, renderer });
    console.log(`[OK] wrote ${manifest.pairs.length} pairs at ${manifest.sample_rate} Hz, ${manifest.pairs.length * 2} clips, listening time ${manifest.listening_seconds} s, preview ${manifest.preview_listening_seconds} s`);
    return 0;
  } catch (error) {
    console.error(`[ERROR] ${error instanceof Error ? error.message : String(error)}`);
    return 1;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  process.exitCode = await main(process.argv.slice(2));
