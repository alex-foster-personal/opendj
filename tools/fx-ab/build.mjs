#!/usr/bin/env node
/**
 * Build the fx blind A/B page (FXCAL, issue #9776) from a pairs manifest into
 * ONE self-contained HTML file. Open it in any browser; it needs no server and
 * fetches no audio: path clips are embedded as data URIs, recipe clips are
 * synthesized in the page.
 *
 *   node tools/fx-ab/build.mjs --manifest <pairs.json> [--out <file.html>]
 *
 * Default --out: tools/fx-ab/dist/fx-ab-<family>-r<round>.html. Uses the
 * frontend's own esbuild (apps/webui/frontend/node_modules), so run
 * `pnpm install` in apps/webui/frontend first.
 *
 * Mini-PRD:
 * - ✔︎ ✅ 🎯 Accepts the manifests the pair exporters write (paths relative to the manifest, extra keys).
 * - ✔︎ ✅ 🎯 Embeds every path clip; the built page holds no file path.
 *
 * Acceptance tests:
 * - [if] the manifest is invalid or a clip file is missing [then ⛔️] the script exits non-zero naming it.
 * - [if] a clip has an unknown extension [then ⛔️] the script refuses it instead of guessing a mime type.
 * - [if] the template loses a slot [then ⛔️] the script refuses to write a page with no app or no pairs.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../..");
const FRONTEND = join(ROOT, "apps/webui/frontend");
const LIB = join(FRONTEND, "src/lib");
const require = createRequire(join(FRONTEND, "package.json"));
const { build } = require("esbuild");

const APP_SLOT = "<!-- APP -->";
const MANIFEST_SLOT = "<!-- MANIFEST -->";
const MIME = {
  ".wav": "audio/wav",
  ".flac": "audio/flac",
  ".mp3": "audio/mpeg",
  ".ogg": "audio/ogg",
};

const LIB_ALIAS = {
  name: "lib-alias",
  setup(b) {
    b.onResolve({ filter: /^\$lib\// }, (args) =>
      b.resolve(`./${args.path.slice("$lib/".length)}`, {
        resolveDir: LIB,
        kind: args.kind,
      }),
    );
  },
};

//----------------------------------------------------------------------------- helpers

async function _bundle(entry, format) {
  const result = await build({
    entryPoints: [join(HERE, entry)],
    bundle: true,
    format,
    write: false,
    platform: "browser",
    target: "es2022",
    logLevel: "silent",
    plugins: [LIB_ALIAS],
  });
  return result.outputFiles[0].text;
}

async function _loadCore() {
  const code = await _bundle("fx-ab-core.ts", "esm");
  return import(
    `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`
  );
}

function _embedClip(clip, manifestDir, at) {
  if (typeof clip !== "string") return clip;
  const file = resolve(manifestDir, clip);
  const mime = MIME[extname(file).toLowerCase()];
  if (mime === undefined)
    throw new Error(
      `${at}: ${clip} has no known audio extension (${Object.keys(MIME).join(", ")})`,
    );
  if (!existsSync(file))
    throw new Error(`${at}: clip file ${file} does not exist`);
  return {
    src: `data:${mime};base64,${readFileSync(file).toString("base64")}`,
  };
}

//----------------------------------------------------------------------------- build

export async function buildPage({ manifestPath, outPath }) {
  const { assertManifest } = await _loadCore();
  const manifest = assertManifest(
    JSON.parse(readFileSync(manifestPath, "utf8")),
    true,
  );
  const manifestDir = dirname(resolve(manifestPath));
  const embedded = {
    ...manifest,
    pairs: manifest.pairs.map((p, i) => ({
      ...p,
      a: _embedClip(p.a, manifestDir, `pairs[${i}].a`),
      b: _embedClip(p.b, manifestDir, `pairs[${i}].b`),
    })),
  };
  assertManifest(embedded, false);

  const template = readFileSync(join(HERE, "index.template.html"), "utf8");
  for (const slot of [APP_SLOT, MANIFEST_SLOT])
    if (!template.includes(slot))
      throw new Error(`index.template.html has no ${slot} slot`);
  const script = (await _bundle("ab-app.ts", "iife")).replace(
    /<\/script/gi,
    "<\\/script",
  );
  const json = JSON.stringify(embedded).replace(/</g, "\\u003c");
  const out =
    outPath ??
    join(HERE, `dist/fx-ab-${manifest.family}-r${manifest.round}.html`);
  mkdirSync(dirname(resolve(out)), { recursive: true });
  const html = template
    .replace(
      MANIFEST_SLOT,
      () =>
        `<script type="application/json" id="fx-ab-manifest">${json}</script>`,
    )
    .replace(APP_SLOT, () => `<script>\n${script}\n</script>`);
  writeFileSync(out, html);
  return {
    out,
    pairs: manifest.pairs.length,
    kib: Math.round(html.length / 1024),
  };
}

if (
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(resolve(process.argv[1])).href
) {
  const { values } = parseArgs({
    options: { manifest: { type: "string" }, out: { type: "string" } },
  });
  if (values.manifest === undefined) {
    console.error(
      "[ERROR] usage: node tools/fx-ab/build.mjs --manifest <pairs.json> [--out <file.html>]",
    );
    process.exit(2);
  }
  try {
    const { out, pairs, kib } = await buildPage({
      manifestPath: values.manifest,
      outPath: values.out,
    });
    console.log(`[OK] wrote ${out} (${pairs} pairs, ${kib} KiB)`);
  } catch (error) {
    console.error(
      `[ERROR] ${error instanceof Error ? error.message : String(error)}`,
    );
    process.exit(1);
  }
}
