/**
 * Pure core of the fx blind A/B page (FXCAL, issue #9776): manifest validation,
 * the seeded side order and the ratings shape. DOM-free, so build.mjs, the page
 * and the e2e test all use the same code.
 *
 * Mini-PRD:
 * - ✔︎ ✅ 🎯 assertManifest accepts `{family, round, pairs: [{id, a, b, question}]}` and ignores every
 *   other key, so the exporters' manifests (seed, meta, variants, ...) load unchanged.
 * - ✔︎ ✅ 🎯 sideOrder is a pure function of (seed, pair ids): one PRNG draw per pair in manifest order.
 * - ✔︎ ✅ 🎯 Picks are stored in manifest terms (a, b, same), so the analysis never needs the swap table.
 *
 * Acceptance tests:
 * - [if] a pair has no id, question, a or b [then ⛔️] assertManifest throws naming the path.
 * - [if] a clip src is not a data: URI [then ⛔️] assertManifest throws (no external audio, ever).
 * - [if] the same seed gives a different side order [then ⛔️] a reload un-blinds or re-maps the session.
 */
import type { Fixture } from "../../apps/webui/frontend/tests/e2e/support/fx-render-harness";

export type Recipe = { fixture: Fixture; gainDb?: number };
/** A path (build input only), an embedded clip, or a recipe synthesized in the page. */
export type Clip = string | { src: string } | { recipe: Recipe };
export type Pair = {
  id: string;
  question: string;
  a: Clip;
  b: Clip;
  meta?: unknown;
};
export type Manifest = { family: string; round: number; pairs: Pair[] };
export type Pick = "a" | "b" | "same";
export type Label = "A" | "B" | "same";
export type Answer = { id: string; pick: Pick; ms: number };
export type Ratings = {
  family: string;
  round: number;
  rater: string;
  seed: number;
  answers: Answer[];
};

const FIXTURE_KINDS = new Set(["pink", "clicks", "sweep"]);

//----------------------------------------------------------------------------- validation

function _isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function _fail(path: string, why: string): never {
  throw new Error(`fx-ab manifest: ${path} ${why}`);
}

function _assertClip(raw: unknown, path: string, allowPath: boolean): void {
  if (typeof raw === "string") {
    if (!allowPath)
      _fail(
        path,
        "is a file path; build the page with tools/fx-ab/build.mjs to embed it",
      );
    if (raw === "") _fail(path, "is an empty path");
    return;
  }
  if (!_isObject(raw)) _fail(path, "must be a path, {src} or {recipe}");
  if ("src" in raw) {
    if (typeof raw.src !== "string" || !raw.src.startsWith("data:audio/"))
      _fail(
        `${path}.src`,
        "must be a data:audio/ URI (no external audio is fetched)",
      );
    return;
  }
  if (!("recipe" in raw) || !_isObject(raw.recipe))
    _fail(path, "must be a path, {src} or {recipe}");
  const recipe = raw.recipe;
  if (recipe.gainDb !== undefined && typeof recipe.gainDb !== "number")
    _fail(`${path}.recipe.gainDb`, "must be a number");
  const fixture = recipe.fixture;
  if (!_isObject(fixture)) _fail(`${path}.recipe.fixture`, "must be an object");
  if (typeof fixture.kind !== "string" || !FIXTURE_KINDS.has(fixture.kind))
    _fail(`${path}.recipe.fixture.kind`, "must be pink, clicks or sweep");
  if (typeof fixture.seconds !== "number" || !(fixture.seconds > 0))
    _fail(`${path}.recipe.fixture.seconds`, "must be a positive number");
}

/** Validate a manifest; `allowPaths` is true only for build input (paths are embedded by the build). */
export function assertManifest(raw: unknown, allowPaths = false): Manifest {
  if (!_isObject(raw)) _fail("(root)", "must be an object");
  if (typeof raw.family !== "string" || raw.family === "")
    _fail("family", "must be a non-empty string");
  if (!Number.isInteger(raw.round) || (raw.round as number) < 0)
    _fail("round", "must be an integer >= 0");
  if (!Array.isArray(raw.pairs) || raw.pairs.length === 0)
    _fail("pairs", "must be a non-empty array");
  const seen = new Set<string>();
  raw.pairs.forEach((pair: unknown, i: number) => {
    const at = `pairs[${i}]`;
    if (!_isObject(pair)) _fail(at, "must be an object");
    if (typeof pair.id !== "string" || pair.id === "")
      _fail(`${at}.id`, "must be a non-empty string");
    if (seen.has(pair.id)) _fail(`${at}.id`, `duplicates ${pair.id}`);
    seen.add(pair.id);
    if (typeof pair.question !== "string")
      _fail(`${at}.question`, "must be a string");
    _assertClip(pair.a, `${at}.a`, allowPaths);
    _assertClip(pair.b, `${at}.b`, allowPaths);
  });
  return raw as unknown as Manifest;
}

//----------------------------------------------------------------------------- blind order

/** mulberry32: a small, standard 32-bit PRNG returning [0, 1). */
export function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** true means the pair is swapped: manifest `b` plays as on-screen A. */
export function sideOrder(
  seed: number,
  ids: string[],
): Record<string, boolean> {
  const rand = mulberry32(seed);
  return Object.fromEntries(ids.map((id) => [id, rand() < 0.5]));
}

/** On-screen label back to the manifest side. */
export function pickFromKey(label: Label, swapped: boolean): Pick {
  if (label === "same") return "same";
  return (label === "A") !== swapped ? "a" : "b";
}

/** The download shape: answers in manifest pair order, unanswered pairs omitted. */
export function buildRatings(
  manifest: Manifest,
  rater: string,
  seed: number,
  answers: Map<string, Answer>,
): Ratings {
  const ordered = manifest.pairs.flatMap((p) => {
    const answer = answers.get(p.id);
    return answer === undefined
      ? []
      : [{ id: answer.id, pick: answer.pick, ms: answer.ms }];
  });
  return {
    family: manifest.family,
    round: manifest.round,
    rater,
    seed,
    answers: ordered,
  };
}
