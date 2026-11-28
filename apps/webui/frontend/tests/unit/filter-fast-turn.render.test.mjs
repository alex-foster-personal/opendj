// requirement: FXFILT-16986
// Issue #10012: FILTER fast-turn render checks with a baseline file. Real Chromium Web Audio: the shipped
// deck channel graph on an OfflineAudioContext, driven by staircase knob flicks. Browser binaries are required, never skipped.
// Regenerate the baseline (the only way to move it):
//   node --experimental-strip-types tests/unit/filter-fast-turn.render.test.mjs --write-baseline
// The vetoes hold strictly on the shipped configuration (FILTER_GLIDE_DOMAIN at FILTER_RES_DEFAULT, and the tail at the
// resonance ceiling in that domain). Every other case's veto set is pinned in the baseline, so a candidate glide domain
// or resonance that fails one (or stops failing it) shows up in the baseline diff the moment it changes.
// [if] a shipped-config 60 ms flick, 2 s sweep or 64-step (7-bit) sweep has a click ratio over 1.5 [then ⛔️] the glide clicks
// [if] at the resonance ceiling in the shipped domain the pink channel is not below -90 dB within 200 ms of input silence [then ⛔️] resonance runs away
// [if] any shipped-domain sample is over 0 dBFS, NaN, infinite or subnormal [then ⛔️] broken
// [if] the rendered corner departs from the timeline the metrics module schedules by over 0.01 octave [then ⛔️] the span number is not what played
// [if] a case's span delivered moves more than 2 points, or a residual tone more than 0.5 dB, against the baseline [then ⛔️] drift, naming the case and both numbers
// [if] a case's veto set differs from the baseline, or a case is in only one of the run and the baseline [then ⛔️] the baseline is stale
// [if] a 60 ms HP flick with every FILTER param stepped is not vetoed as a click, the 400 ms flick delivers no more span than the 60 ms one, or a 400 ms HP leaves 100 Hz above -6 dB [then ⛔️] the measures cannot fail (control)
import assert from 'node:assert/strict';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';

import { build } from './esbuild-tsconfig.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const ENTRY = fileURLToPath(new URL('./fixtures/filter-fast-turn-entry.ts', import.meta.url));
const BASELINE = fileURLToPath(
	new URL('../fixtures/filter-fast-turn-baseline.json', import.meta.url)
);
const WRITE_BASELINE = process.argv.includes('--write-baseline');

const CLICK_RATIO_MAX = 1.5;
const TAIL_AFTER_SILENCE_MAX_SEC = 0.2;
const CORNER_MAX_ERR_OCT = 0.01;
const SPAN_TOLERANCE_PCT = 2;
const RESIDUAL_TOLERANCE_DB = 0.5;
const UI_FRAME_SEC = 1 / 60;
const MAIN = { t0: 0.5, seconds: 2, activeSec: 1.4 };
const DOMAINS = ['hz', 'octave'];
/** Pages rendering at once: each is its own renderer process, so the renders run in parallel. */
const PAGES = 8;

// ----------------------------------------------------------------- cases

/** Main grid: full-travel flicks, each side x length x glide domain x resonance. */
function mainCases(stepped = false) {
	const cases = [];
	for (const side of ['hp', 'lp'])
		for (const ms of [60, 150, 400])
			for (const domain of DOMAINS)
				for (const res of [0, 1]) {
					const durationSec = ms / 1000;
					cases.push({
						id: `${side}-${ms}ms-${domain}-res${res}`,
						side,
						domain,
						resonance: res,
						t0: MAIN.t0,
						durationSec,
						steps: Math.max(1, Math.round(durationSec / UI_FRAME_SEC)),
						seconds: MAIN.seconds,
						activeSec: MAIN.activeSec,
						settled: [
							[0.1, MAIN.t0 - 0.02],
							[MAIN.t0 + durationSec + 0.3, MAIN.activeSec - 0.05]
						],
						stepped
					});
				}
	return cases;
}

/** Veto-only: a 2 s HP sweep and 64-step (7-bit, one MIDI CC step a frame) sweeps, default and ceiling resonance. */
function sweepCases() {
	const cases = [];
	const sweep = (id, side, domain, res, durationSec, steps, seconds) =>
		cases.push({
			id,
			side,
			domain,
			resonance: res,
			t0: MAIN.t0,
			durationSec,
			steps,
			seconds,
			activeSec: seconds,
			settled: [
				[0.1, MAIN.t0 - 0.02],
				[MAIN.t0 + durationSec + 0.1, seconds - 0.02]
			],
			stepped: false
		});
	for (const domain of DOMAINS)
		for (const res of [0, 1]) {
			sweep(
				`hp-sweep2s-${domain}-res${res}`,
				'hp',
				domain,
				res,
				2,
				Math.round(2 / UI_FRAME_SEC),
				3
			);
			sweep(`hp-step64-${domain}-res${res}`, 'hp', domain, res, 64 * UI_FRAME_SEC, 64, 2);
			sweep(`lp-step64-${domain}-res${res}`, 'lp', domain, res, 64 * UI_FRAME_SEC, 64, 2);
		}
	return cases;
}

const CASES = [...mainCases(), ...sweepCases()];
/** Positive control, outside the baseline: the 60 ms HP flick with every FILTER param stepped. */
const STEPPED = {
	...mainCases(true).find((c) => c.id === 'hp-60ms-hz-res0'),
	id: 'control-hp-60ms-stepped'
};
const CASE_BY_ID = new Map([...CASES, STEPPED].map((c) => [c.id, c]));
const isMain = (id) => !/-(sweep2s|step64)-/.test(id) && id !== STEPPED.id;

// ----------------------------------------------------------------- vetoes

/** The hard vetoes a result fails, by name, each with its number. */
function vetoesOf(r) {
	const c = CASE_BY_ID.get(r.id);
	const out = {};
	if (!(r.peakDbfs <= 0))
		out.clip = `peak ${r.peakDbfs.toFixed(2)} dBFS on channel ${r.peakAt.channel} at ${r.peakAt.sec.toFixed(4)} s`;
	if (r.bad.nan + r.bad.inf + r.bad.subnormal > 0) out.badSamples = JSON.stringify(r.bad);
	if ((r.id.includes('-60ms-') || !isMain(r.id)) && !(r.clickRatio <= CLICK_RATIO_MAX))
		out.click = `click ratio ${r.clickRatio.toFixed(3)} > ${CLICK_RATIO_MAX} on channel ${r.clickChannel}`;
	if (
		isMain(r.id) &&
		c.resonance === 1 &&
		!(r.tailBelowFloorSec - c.activeSec <= TAIL_AFTER_SILENCE_MAX_SEC)
	)
		out.tail = `tail above -90 dB ${(r.tailBelowFloorSec - c.activeSec).toFixed(3)} s after input silence`;
	if (!(r.timelineMaxErrOct <= CORNER_MAX_ERR_OCT))
		out.corner = `rendered corner departs ${r.timelineMaxErrOct.toFixed(3)} octaves from the scheduled glide`;
	return out;
}

// ----------------------------------------------------------------- baseline

const round3 = (v) => Math.round(v * 1000) / 1000;
const sortedObject = (o) =>
	Object.fromEntries(
		Object.keys(o)
			.sort()
			.map((k) => [k, o[k]])
	);

function baselineEntry(r) {
	const entry = { clickRatio: round3(r.clickRatio), vetoed: Object.keys(vetoesOf(r)).sort() };
	if (isMain(r.id)) {
		entry.spanDeliveredPct = round3(r.spanDeliveredPct);
		entry.timeToSemitoneSec = round3(r.timeToSemitoneSec);
	}
	if (r.residualDb !== null)
		entry.residualDb = sortedObject(
			Object.fromEntries(Object.entries(r.residualDb).map(([hz, db]) => [hz, round3(db)]))
		);
	return sortedObject(entry);
}

function baselineOf(results, shipped) {
	const cases = Object.fromEntries(
		[...results].sort((a, b) => a.id.localeCompare(b.id)).map((r) => [r.id, baselineEntry(r)])
	);
	return { version: 1, sampleRate: shipped.sampleRate, glideS: shipped.glideS, cases };
}

/** Every drift against the baseline, one message per case and number. */
function driftAgainst(base, results) {
	const out = [];
	const ran = new Set(results.map((r) => r.id));
	for (const id of Object.keys(base.cases))
		if (!ran.has(id)) out.push(`${id}: in the baseline but not run`);
	for (const r of results) {
		const b = base.cases[r.id];
		if (b === undefined) {
			out.push(`${r.id}: run but not in the baseline`);
			continue;
		}
		const vetoed = Object.keys(vetoesOf(r)).sort();
		if (JSON.stringify(vetoed) !== JSON.stringify(b.vetoed))
			out.push(`${r.id}: vetoes [${vetoed.join(', ')}] vs baseline [${b.vetoed.join(', ')}]`);
		if (!isMain(r.id)) continue;
		if (!(Math.abs(r.spanDeliveredPct - b.spanDeliveredPct) <= SPAN_TOLERANCE_PCT))
			out.push(
				`${r.id}: span delivered ${r.spanDeliveredPct.toFixed(3)}% vs baseline ${b.spanDeliveredPct}%`
			);
		if ((r.residualDb === null) !== (b.residualDb === undefined))
			out.push(`${r.id}: residual tones present in only one of the run and the baseline`);
		for (const hz of Object.keys(r.residualDb ?? {})) {
			const [now, was] = [r.residualDb[hz], b.residualDb?.[hz]];
			if (!(Math.abs(now - was) <= RESIDUAL_TOLERANCE_DB))
				out.push(`${r.id}: residual ${hz} Hz ${now.toFixed(3)} dB vs baseline ${was} dB`);
		}
	}
	return out;
}

// ----------------------------------------------------------------- render

let browser;
let results;
let shipped;
let stepped;

before(async () => {
	assert.ok(
		existsSync(chromium.executablePath()),
		'Missing chromium; run pnpm exec playwright install chromium in apps/webui/frontend'
	);
	const bundle = await build({
		entryPoints: [ENTRY],
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: LIB_ROOT },
		bundle: true,
		platform: 'browser',
		format: 'iife',
		write: false,
		plugins: [viteUrlSuffixPlugin]
	});
	browser = await chromium.launch({ headless: true });
	const errors = [];
	const pages = await Promise.all(
		Array.from({ length: PAGES }, async () => {
			const page = await browser.newPage();
			page.on('pageerror', (e) => errors.push(e.message));
			await page.setContent('<!doctype html><title>filter-fast-turn</title>');
			await page.addScriptTag({ content: bundle.outputFiles[0].text });
			return page;
		})
	);
	assert.deepEqual(errors, [], 'the harness bundle must load without errors');
	shipped = await pages[0].evaluate(() => window.filterFastTurnHarness.shipped());
	const startedAt = performance.now();
	const batches = pages.map((page, i) =>
		page.evaluate(
			(cases) => window.filterFastTurnHarness.renderAll(cases),
			[...CASES, STEPPED].filter((_, k) => k % PAGES === i)
		)
	);
	const all = (await Promise.all(batches)).flat();
	stepped = all.find((r) => r.id === STEPPED.id);
	results = all.filter((r) => r.id !== STEPPED.id);
	console.log(
		`filter-fast-turn: ${results.length} renders in ${((performance.now() - startedAt) / 1000).toFixed(2)} s`
	);
	assert.equal(results.length, CASES.length);
	if (WRITE_BASELINE) {
		writeFileSync(BASELINE, `${JSON.stringify(baselineOf(results, shipped), null, 2)}\n`);
		console.log(`filter-fast-turn: wrote ${BASELINE}`);
	}
});

after(async () => {
	await browser?.close();
});

const byId = (id) => {
	const r = results.find((x) => x.id === id);
	assert.ok(r, `no result for ${id}`);
	return r;
};
const shippedDomain = (r) => CASE_BY_ID.get(r.id).domain === shipped.domain;
const shippedConfig = (r) =>
	shippedDomain(r) && CASE_BY_ID.get(r.id).resonance === shipped.resonance;

function assertNoVetoes(selected, label) {
	const failed = selected.flatMap((r) =>
		Object.entries(vetoesOf(r)).map(([name, why]) => `${r.id} ${name}: ${why}`)
	);
	assert.deepEqual(failed, [], `${label}:\n${failed.join('\n')}`);
}

test('the case grid covers every glide domain and both resonance ends', () => {
	assert.ok(
		DOMAINS.includes(shipped.domain),
		`shipped domain ${shipped.domain} is not in the grid`
	);
	assert.equal(shipped.resonance, 0, 'the default resonance the grid calls res0 moved');
	assert.equal(CASES.length, 24 + 12);
});

test('the shipped configuration passes every veto: no clip, bad sample, click or corner glitch', () => {
	const selected = results.filter(shippedConfig);
	assert.equal(selected.length, 6 + 3);
	assertNoVetoes(selected, 'shipped FILTER vetoed');
});

test('at the resonance ceiling in the shipped domain the tail settles, nothing clips and nothing goes bad', () => {
	const selected = results.filter((r) => shippedDomain(r) && CASE_BY_ID.get(r.id).resonance === 1);
	const failed = selected.flatMap((r) =>
		Object.entries(vetoesOf(r))
			.filter(([name]) => name !== 'click')
			.map(([name, why]) => `${r.id} ${name}: ${why}`)
	);
	assert.deepEqual(failed, [], `resonance ceiling vetoed:\n${failed.join('\n')}`);
});

test('the measures can fail (controls)', () => {
	assert.ok(
		stepped.clickRatio > CLICK_RATIO_MAX,
		`a stepped 60 ms HP flick reads click ratio ${stepped.clickRatio}`
	);
	assert.ok('click' in vetoesOf(stepped), 'a stepped 60 ms HP flick must be vetoed as a click');
	const [slow, fast] = [byId('hp-400ms-hz-res0'), byId('hp-60ms-hz-res0')];
	assert.ok(
		slow.spanDeliveredPct > fast.spanDeliveredPct,
		`400 ms span ${slow.spanDeliveredPct} must exceed 60 ms span ${fast.spanDeliveredPct}`
	);
	assert.ok(slow.residualDb['100'] < -6, `400 ms HP leaves 100 Hz at ${slow.residualDb['100']} dB`);
});

// ----------------------------------------------------------------- ratchet

test('span delivered, residual tones and every veto set hold against the baseline', () => {
	if (WRITE_BASELINE) return;
	assert.ok(existsSync(BASELINE), `missing ${BASELINE}; run this file with --write-baseline`);
	const drift = driftAgainst(JSON.parse(readFileSync(BASELINE, 'utf8')), results);
	assert.deepEqual(drift, [], `FILTER fast-turn drift:\n${drift.join('\n')}`);
});
