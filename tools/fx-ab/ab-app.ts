/**
 * FX blind A/B page (FXCAL, issue #9776): the taste half of every effect
 * family's quality signal, generalised from COLORFX-07's color-fx page.
 *
 * Mini-PRD:
 * - ✔︎ ✅ 🎯 Reads the pairs manifest build.mjs inlines (`#fx-ab-manifest`), any family, any round.
 * - ✔︎ ✅ 🎯 Blind: sides are swapped per pair from a seed (`?seed=`, else the saved one, else crypto)
 *   that is recorded in the output; the mapping is shown only after the last answer.
 * - ✔︎ ✅ 🎯 Every clip has a waveform with click-to-seek and a playhead (never a bare audio control).
 * - ✔︎ ✅ 🎯 A, B and no difference are one key each; picks are stored in manifest terms (a, b, same).
 * - ✔︎ ✅ 🎯 Ratings download as `{family, round, rater, seed, answers: [{id, pick, ms}]}` and, published
 *   as an Artifact with `db` + `user`, persist at `ratings/<viewer id>`; otherwise in localStorage.
 * - ✔︎ ✅ 🎯 No audio is fetched: clips are base64 data decoded in the page or synthesized from a recipe.
 *
 * Acceptance tests:
 * - [if] the manifest is invalid [then ⛔️] the status line names the bad path and no trial renders.
 * - [if] the page reloads mid-session [then ⛔️ unless] the side order and the answers come back unchanged.
 * - [if] a click lands 75% across a waveform [then ⛔️ unless] playback starts near 75% of the clip.
 */
import {
  SAMPLE_RATE,
  makeFixture,
} from "../../apps/webui/frontend/tests/e2e/support/fx-render-harness";
import {
  assertManifest,
  buildRatings,
  pickFromKey,
  sideOrder,
  type Answer,
  type Clip,
  type Label,
  type Manifest,
  type Pair,
  type Ratings,
} from "./fx-ab-core";

/** The capabilities this page uses when published as an Artifact (declare exactly these). */
export const ARTIFACT_CAPABILITIES = {
  db: {
    rules: [
      { path: "ratings", read: "view", write: "owner" },
      { path: "ratings/{self}", write: "interact" },
    ],
  },
  user: {},
  downloads: true,
};

type Side = "a" | "b";
type ClipView = {
  key: string;
  label: "A" | "B";
  side: Side;
  canvas: HTMLCanvasElement;
  buffer: AudioBuffer | null;
  wave: ImageData | null;
};
type TrialView = {
  pair: Pair;
  card: HTMLElement;
  clips: Record<"A" | "B", ClipView>;
  reveal: HTMLElement;
  buttons: HTMLButtonElement[];
};
type Saved = { seed: number; answers: Answer[] };

// ------------------------------------------------------------------ state

let manifest: Manifest;
let seed = 0;
let rater = "anonymous";
let raterFromUrl = false;
let swapped: Record<string, boolean> = {};
const answers = new Map<string, Answer>();
const shownAt = new Map<string, number>();
let views: TrialView[] = [];
let current = 0;
let currentLabel: "A" | "B" = "A";
let audioCtx: AudioContext | null = null;
let playing: {
  clip: ClipView;
  node: AudioBufferSourceNode;
  startedAt: number;
  offset: number;
} | null = null;
let storageKey = "";

// ------------------------------------------------------------------ helpers

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  text = "",
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== "") node.textContent = text;
  return node;
}

function setText(id: string, text: string): void {
  const node = document.getElementById(id);
  if (node !== null) node.textContent = text;
}

function status(text: string): void {
  setText("status", text);
}

function storageNote(text: string): void {
  setText("storage", text);
}

function ratings(): Ratings {
  return buildRatings(manifest, rater, seed, answers);
}

function _seedFromUrl(params: URLSearchParams): number | null {
  const raw = params.get("seed");
  if (raw === null) return null;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 0 || value > 0xffffffff)
    throw new Error(`?seed=${raw} must be an integer 0..4294967295`);
  return value;
}

function _freshSeed(): number {
  return crypto.getRandomValues(new Uint32Array(1))[0];
}

function _applySaved(saved: Saved): void {
  answers.clear();
  const ids = new Set(manifest.pairs.map((p) => p.id));
  for (const a of saved.answers) if (ids.has(a.id)) answers.set(a.id, a);
}

function _setSeed(value: number): void {
  seed = value;
  swapped = sideOrder(
    seed,
    manifest.pairs.map((p) => p.id),
  );
  setText("seed", String(seed));
}

// ------------------------------------------------------------------ local persistence

function _readLocal(): Saved | null {
  try {
    const raw = localStorage.getItem(storageKey);
    return raw === null ? null : (JSON.parse(raw) as Saved);
  } catch (error) {
    status(`could not restore saved ratings: ${String(error)}`);
    return null;
  }
}

function persist(): void {
  const body = ratings();
  try {
    localStorage.setItem(
      storageKey,
      JSON.stringify({ seed, answers: body.answers }),
    );
  } catch {
    // Storage can be unavailable (private window); the page save and download still work.
  }
  const doc = remoteDoc;
  if (doc === null) return;
  // One write at a time per document (the db contract); each carries the full state.
  writing = writing
    .then(() => doc.set({ ...body, updated: new Date().toISOString() }))
    .then(() =>
      storageNote(
        `Saved to this page at ${new Date().toISOString().slice(11, 19)}Z.`,
      ),
    )
    .catch((error: unknown) =>
      storageNote(
        `Saving to the page failed (${String(error)}); kept in this browser.`,
      ),
    );
}

// ------------------------------------------------------------------ artifact storage

interface DocRef {
  get(): Promise<{
    exists: boolean;
    data(): Record<string, unknown> | undefined;
  }>;
  set(data: Record<string, unknown>): Promise<void>;
}
interface ArtifactDb {
  doc(path: string): DocRef;
}
interface ArtifactUser {
  id(): Promise<string | null>;
}
interface ArtifactDownloads {
  save(request: { filename: string; data: string }): Promise<void>;
}
type ClaudeGlobal = { use(name: string): Promise<unknown> };

let remoteDoc: DocRef | null = null;
let downloads: ArtifactDownloads | null = null;
let writing: Promise<void> = Promise.resolve();

function _claude(): ClaudeGlobal | null {
  const c = (window as unknown as { claude?: ClaudeGlobal }).claude;
  return c !== undefined && typeof c.use === "function" ? c : null;
}

/** Light up page-side saving when this runs as an Artifact; a plain file keeps localStorage. */
async function connectArtifactStorage(seedPinned: boolean): Promise<void> {
  const claude = _claude();
  if (claude === null) {
    storageNote(
      "Ratings save in this browser (localStorage). Use Download to keep a copy.",
    );
    return;
  }
  const [db, user, dl] = (await Promise.all([
    claude.use("db"),
    claude.use("user"),
    claude.use("downloads"),
  ])) as [ArtifactDb | null, ArtifactUser | null, ArtifactDownloads | null];
  downloads = dl;
  const uid = user === null ? null : await user.id();
  if (uid !== null && !raterFromUrl) {
    rater = uid;
    setText("rater", rater);
  }
  if (db === null || uid === null) {
    storageNote(
      "This view cannot save to the page (signed out or not granted); ratings save in this browser.",
    );
    return;
  }
  remoteDoc = db.doc(`ratings/${uid}`);
  try {
    const snap = await remoteDoc.get();
    const body = snap.exists ? snap.data() : undefined;
    if (
      body !== undefined &&
      body.family === manifest.family &&
      body.round === manifest.round &&
      Array.isArray(body.answers)
    ) {
      const remoteSeed = body.seed as number;
      if (!seedPinned || remoteSeed === seed) {
        _setSeed(remoteSeed);
        _applySaved({ seed: remoteSeed, answers: body.answers as Answer[] });
        layoutSides();
      }
    }
    refresh();
    storageNote("Ratings save to this page as you answer.");
  } catch (error) {
    remoteDoc = null;
    storageNote(
      `Could not read saved ratings from the page (${String(error)}); saving in this browser.`,
    );
  }
}

// ------------------------------------------------------------------ audio

function _base64ToBytes(dataUri: string): ArrayBuffer {
  const comma = dataUri.indexOf(",");
  if (comma < 0 || !dataUri.slice(0, comma).endsWith(";base64"))
    throw new Error("clip src must be a base64 data URI");
  const bin = atob(dataUri.slice(comma + 1));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

async function loadClip(clip: Clip): Promise<AudioBuffer> {
  if (typeof clip === "string")
    throw new Error(
      `clip ${clip} is a path; build the page with tools/fx-ab/build.mjs`,
    );
  if ("src" in clip)
    return new OfflineAudioContext(2, 1, SAMPLE_RATE).decodeAudioData(
      _base64ToBytes(clip.src),
    );
  const [left, right] = makeFixture(clip.recipe.fixture);
  const gain = 10 ** ((clip.recipe.gainDb ?? 0) / 20);
  const buffer = new AudioBuffer({
    numberOfChannels: 2,
    length: left.length,
    sampleRate: SAMPLE_RATE,
  });
  buffer.copyToChannel(
    left.map((v) => v * gain),
    0,
  );
  buffer.copyToChannel(
    right.map((v) => v * gain),
    1,
  );
  return buffer;
}

function stop(): void {
  if (playing === null) return;
  const { node, clip } = playing;
  playing = null;
  node.onended = null;
  node.stop();
  clip.canvas.parentElement?.classList.remove("playing");
}

function position(): number {
  if (playing === null || audioCtx === null) return 0;
  return playing.offset + (audioCtx.currentTime - playing.startedAt);
}

async function play(clip: ClipView, offsetSec: number): Promise<void> {
  if (clip.buffer === null) return;
  stop();
  audioCtx ??= new AudioContext({ sampleRate: SAMPLE_RATE });
  await audioCtx.resume();
  const offset = Math.min(Math.max(0, offsetSec), clip.buffer.duration);
  const node = audioCtx.createBufferSource();
  node.buffer = clip.buffer;
  node.connect(audioCtx.destination);
  node.start(0, offset);
  playing = { clip, node, startedAt: audioCtx.currentTime, offset };
  node.onended = () => {
    if (playing?.node === node) stop();
  };
  clip.canvas.parentElement?.classList.add("playing");
  requestAnimationFrame(tick);
}

// ------------------------------------------------------------------ waveform

function _css(name: string): string {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}

function drawWave(clip: ClipView): void {
  const { canvas, buffer } = clip;
  if (buffer === null) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(canvas.clientWidth * dpr));
  canvas.height = Math.max(1, Math.round(canvas.clientHeight * dpr));
  const g = canvas.getContext("2d");
  if (g === null) throw new Error("canvas 2d context unavailable");
  const { width, height } = canvas;
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, c) =>
    buffer.getChannelData(c),
  );
  const per = buffer.length / width;
  g.clearRect(0, 0, width, height);
  g.fillStyle = _css("--wave");
  for (let x = 0; x < width; x++) {
    let lo = 0;
    let hi = 0;
    const from = Math.floor(x * per);
    const to = Math.max(from + 1, Math.floor((x + 1) * per));
    for (const ch of channels)
      for (let i = from; i < to && i < ch.length; i++) {
        if (ch[i] < lo) lo = ch[i];
        if (ch[i] > hi) hi = ch[i];
      }
    const top = ((1 - hi) / 2) * height;
    g.fillRect(x, top, 1, Math.max(1, ((hi - lo) / 2) * height));
  }
  clip.wave = g.getImageData(0, 0, width, height);
  canvas.dataset.durationSec = buffer.duration.toFixed(4);
  canvas.dataset.drawn = "1";
  drawPlayhead(clip, 0);
}

function drawPlayhead(clip: ClipView, sec: number): void {
  const { canvas, buffer, wave } = clip;
  if (buffer === null || wave === null) return;
  const g = canvas.getContext("2d");
  if (g === null) return;
  g.putImageData(wave, 0, 0);
  const x = Math.round((sec / buffer.duration) * canvas.width);
  g.fillStyle = _css("--accent");
  g.fillRect(Math.min(x, canvas.width - 2), 0, 2, canvas.height);
  canvas.dataset.playheadSec = sec.toFixed(4);
}

function tick(): void {
  if (playing === null) return;
  drawPlayhead(
    playing.clip,
    Math.min(position(), playing.clip.buffer?.duration ?? 0),
  );
  requestAnimationFrame(tick);
}

// ------------------------------------------------------------------ view

function _clipView(pair: Pair, label: "A" | "B"): ClipView {
  const canvas = el("canvas", {
    "data-testid": "waveform",
    "data-playhead-sec": "0",
  });
  return {
    key: `${pair.id}:${label}`,
    label,
    side: "a",
    canvas,
    buffer: null,
    wave: null,
  };
}

/** Put each pair's manifest sides under the on-screen labels the seed names. */
function layoutSides(): void {
  for (const view of views) {
    const swap = swapped[view.pair.id];
    for (const label of ["A", "B"] as const) {
      const clip = view.clips[label];
      const side: Side = (label === "A") !== swap ? "a" : "b";
      clip.side = side;
      clip.buffer = null;
      clip.canvas.parentElement?.setAttribute("data-side", side);
      void loadClip(view.pair[side])
        .then((buffer) => {
          if (clip.side !== side) return;
          clip.buffer = buffer;
          drawWave(clip);
        })
        .catch((error: unknown) =>
          status(`could not load ${view.pair.id} ${side}: ${String(error)}`),
        );
    }
  }
}

function buildViews(): void {
  const root = document.getElementById("trials");
  if (root === null) throw new Error("#trials missing from the template");
  views = manifest.pairs.map((pair, index) => {
    const card = el("section", { class: "trial", "data-pair-id": pair.id });
    card.append(el("h2", {}, `${index + 1}. ${pair.question}`));
    const clips = { A: _clipView(pair, "A"), B: _clipView(pair, "B") };
    for (const label of ["A", "B"] as const) {
      const clip = clips[label];
      const row = el("div", { class: "clip", "data-label": label });
      row.append(el("span", { class: "label" }, label), clip.canvas);
      clip.canvas.addEventListener("click", (event) => {
        const rect = clip.canvas.getBoundingClientRect();
        const frac = (event.clientX - rect.left) / rect.width;
        select(index, label);
        if (clip.buffer !== null) void play(clip, frac * clip.buffer.duration);
      });
      card.append(row);
    }
    const row = el("div", { class: "row" });
    const buttons = (["A", "B", "same"] as const).map((label) => {
      const text =
        label === "same"
          ? "No difference (n)"
          : `${label} is better (${label.toLowerCase()})`;
      const button = el("button", { type: "button", "data-pick": label }, text);
      button.addEventListener("click", () => pick(index, label));
      row.append(button);
      return button;
    });
    card.append(row);
    const reveal = el("p", { class: "reveal", hidden: "" });
    card.append(reveal);
    root.append(card);
    return { pair, card, clips, reveal, buttons };
  });
}

function _labelFor(pick: Answer["pick"], swap: boolean): Label {
  if (pick === "same") return "same";
  return (pick === "a") !== swap ? "A" : "B";
}

function refresh(): void {
  const done = answers.size === views.length;
  views.forEach((view, index) => {
    view.card.classList.toggle("current", index === current);
    const answer = answers.get(view.pair.id);
    const picked =
      answer === undefined
        ? null
        : _labelFor(answer.pick, swapped[view.pair.id]);
    for (const button of view.buttons)
      button.classList.toggle("picked", button.dataset.pick === picked);
    view.reveal.hidden = !done;
    if (done) {
      const meta =
        view.pair.meta === undefined
          ? ""
          : ` ${JSON.stringify(view.pair.meta)}`;
      view.reveal.textContent = `A = manifest ${view.clips.A.side}, B = manifest ${view.clips.B.side}.${meta}`;
    }
  });
  status(
    `${answers.size}/${views.length} answered${done ? "; mapping revealed below" : ""}`,
  );
}

function select(index: number, label: "A" | "B" = currentLabel): void {
  current = Math.min(Math.max(0, index), views.length - 1);
  currentLabel = label;
  const id = views[current].pair.id;
  if (!shownAt.has(id)) shownAt.set(id, performance.now());
  refresh();
}

function pick(index: number, label: Label): void {
  const id = views[index].pair.id;
  const start = shownAt.get(id) ?? performance.now();
  answers.set(id, {
    id,
    pick: pickFromKey(label, swapped[id]),
    ms: Math.max(0, Math.round(performance.now() - start)),
  });
  persist();
  stop();
  const next = [...views.keys()]
    .map((k) => (index + 1 + k) % views.length)
    .find((k) => !answers.has(views[k].pair.id));
  select(next ?? index, "A");
}

function onKey(event: KeyboardEvent): void {
  if (
    event.target instanceof HTMLInputElement ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey
  )
    return;
  const view = views[current];
  const key = event.key.toLowerCase();
  if (key === "a" || key === "1") pick(current, "A");
  else if (key === "b" || key === "2") pick(current, "B");
  else if (key === "n" || key === "0") pick(current, "same");
  else if (key === " ") {
    const clip = view.clips[currentLabel];
    if (playing?.clip === clip) stop();
    else void play(clip, 0);
  } else if (key === "arrowleft" || key === "arrowright") {
    const at = position();
    const wasPlaying =
      playing !== null && playing.clip.key.startsWith(`${view.pair.id}:`);
    select(current, key === "arrowleft" ? "A" : "B");
    if (wasPlaying) void play(view.clips[currentLabel], at);
  } else if (key === "arrowdown" || key === "j") select(current + 1, "A");
  else if (key === "arrowup" || key === "k") select(current - 1, "A");
  else return;
  event.preventDefault();
}

async function download(): Promise<void> {
  const body = ratings();
  const text = `${JSON.stringify(body, null, 2)}\n`;
  const filename = `fx-ab-${body.family}-r${body.round}-${body.rater.replace(/[^\w.-]+/g, "_")}.json`;
  if (downloads !== null) {
    try {
      await downloads.save({ filename, data: text });
    } catch (error) {
      status(
        `download not saved (${String((error as { code?: string }).code ?? error)})`,
      );
    }
    return;
  }
  const link = el("a", {
    href: URL.createObjectURL(new Blob([text], { type: "application/json" })),
    download: filename,
  });
  link.click();
}

// ------------------------------------------------------------------ boot

function boot(): void {
  const node = document.getElementById("fx-ab-manifest");
  try {
    if (node === null)
      throw new Error(
        "no #fx-ab-manifest in the page; build it with tools/fx-ab/build.mjs",
      );
    manifest = assertManifest(JSON.parse(node.textContent ?? ""));
  } catch (error) {
    status(`[ERROR] ${error instanceof Error ? error.message : String(error)}`);
    throw error;
  }
  const params = new URLSearchParams(location.search);
  storageKey = `odj.fx-ab.v1:${manifest.family}:r${manifest.round}`;
  const urlSeed = _seedFromUrl(params);
  const saved = _readLocal();
  _setSeed(urlSeed ?? saved?.seed ?? _freshSeed());
  if (saved !== null && saved.seed === seed) _applySaved(saved);
  raterFromUrl = params.has("rater");
  rater = params.get("rater") ?? "anonymous";
  setText("rater", rater);
  setText("title", `FX blind A/B: ${manifest.family}, round ${manifest.round}`);
  buildViews();
  layoutSides();
  select(
    Math.max(
      0,
      views.findIndex((v) => !answers.has(v.pair.id)),
    ),
    "A",
  );
  persist();
  document.addEventListener("keydown", onKey);
  document
    .getElementById("download")
    ?.addEventListener("click", () => void download());
  (window as unknown as { __fxab: { ratings(): Ratings } }).__fxab = {
    ratings,
  };
  void connectArtifactStorage(urlSeed !== null);
}

boot();
