/**
 * LYR-10 (the maintainer's bug B3, Tue 6 Oct 2026): "Sometimes lyrics try to have a 3rd
 * line of words but they just disappear." The deck lyric column beside the
 * hot cues is ~115px wide and drew the current line on ONE ellipsized row,
 * so a long line lost most of its words. deck-lyric-fit.ts now wraps,
 * shrinks, borrows the preview rows' height and, last, pages - never drops.
 *
 * The measurer here is a monospace model (glyph = 0.6em, row = 1.3em,
 * greedy word wrap), so the arithmetic is checkable by hand. The real DOM
 * proof, with real fonts in both skins, is the LYR-10 case in
 * tests/e2e/lyrics-words.spec.ts.
 *
 * Single-line acceptance checks:
 * - if the synthetic 103-char line does not fit whole in the 1600x1000 deck box -> broken.
 * - if a short line is drawn smaller than the normal 12.5px -> broken.
 * - if paging in a 1-row box loses, repeats or reorders a word -> broken.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

/** Synthetic 103-char line reproducing B3 (LYR-10): thirteen invented
 *  6-letter words, each followed by a comma. */
const LONG_LINE =
	'Zorvik, Plimba, Tavrex, Quonel, Mirdax, Selvup, Kexalo, ' +
	'Wumbra, Fenvul, Yaskor, Brimlo, Jottex, Nuvrak,';
const SHORT_LINE = 'neon signs above the river bend';
/** The deck column measured in the LYR-07/LYR-10 e2e at 1600x1000. */
const COLUMN_W = 115;
const COLUMN_H = 90;
/** LYR-14 two-row strip height in the deck cue column. */
const STRIP_TWO_ROW_H = 34;

function monospaceMeasure(widthPx) {
	return (text, fontPx) => {
		const perRow = Math.floor(widthPx / (0.6 * fontPx));
		let rows = 1;
		let used = 0;
		for (const word of text.split(' ')) {
			if (word.length > perRow) return Number.POSITIVE_INFINITY;
			const need = used === 0 ? word.length : used + 1 + word.length;
			if (need <= perRow) used = need;
			else {
				rows += 1;
				used = word.length;
			}
		}
		return rows * 1.3 * fontPx;
	};
}

function options(boxHeightPx, maxPreviews = 2) {
	return {
		baseFontPx: 12.5,
		floorFontPx: 9,
		stepPx: 0.5,
		maxPreviews,
		previewRowPx: 12,
		boxHeightPx
	};
}

const words = (line) => line.split(/\s+/).filter((w) => w.length > 0);

test('LYR-10: a short line keeps the normal 12.5px and both preview rows', async () => {
	const { fitDeckLyricLine } = await loadTypeScriptModule('src/lib/rb/lyrics/deck-lyric-fit.ts');
	const fit = fitDeckLyricLine(words(SHORT_LINE), options(COLUMN_H), monospaceMeasure(COLUMN_W));
	assert.deepEqual(fit, { fontPx: 12.5, previews: 2, pageStarts: [0] });
});

test('LYR-10: the 103-char line fits whole, wrapped and shrunk, never clipped', async () => {
	const { fitDeckLyricLine } = await loadTypeScriptModule('src/lib/rb/lyrics/deck-lyric-fit.ts');
	assert.equal(LONG_LINE.length, 103);
	const measure = monospaceMeasure(COLUMN_W);
	const fit = fitDeckLyricLine(words(LONG_LINE), options(COLUMN_H), measure);
	assert.deepEqual(fit.pageStarts, [0], 'one page: every word on screen at once');
	assert.ok(fit.fontPx >= 9 && fit.fontPx < 12.5, `shrunk within the floor, got ${fit.fontPx}`);
	const available = COLUMN_H - fit.previews * 12;
	assert.ok(
		measure(LONG_LINE, fit.fontPx) <= available,
		'the chosen size really holds the whole line in the height left after previews'
	);
	// The largest size that holds it: one step up must not fit at these previews.
	assert.ok(fit.fontPx === 12.5 || measure(LONG_LINE, fit.fontPx + 0.5) > available);
});

test('LYR-10: a 1-row box pages the line and every word appears exactly once, in order', async () => {
	const { fitDeckLyricLine, deckLyricPageIndex } = await loadTypeScriptModule(
		'src/lib/rb/lyrics/deck-lyric-fit.ts'
	);
	const tokens = words(LONG_LINE);
	const measure = monospaceMeasure(COLUMN_W);
	const fit = fitDeckLyricLine(tokens, options(15, 0), measure);
	assert.equal(fit.fontPx, 9);
	assert.equal(fit.previews, 0);
	assert.ok(fit.pageStarts.length > 1, 'a 15px row cannot hold 103 chars, so it pages');
	const pages = fit.pageStarts.map((start, i) => tokens.slice(start, fit.pageStarts[i + 1]));
	assert.deepEqual(pages.flat(), tokens, 'no word lost, repeated or reordered');
	for (const page of pages) assert.ok(measure(page.join(' '), 9) <= 15, 'each page fits');
	assert.equal(deckLyricPageIndex(fit.pageStarts, null, 0), 0);
	assert.equal(deckLyricPageIndex(fit.pageStarts, null, 1), fit.pageStarts.length - 1);
	assert.equal(deckLyricPageIndex(fit.pageStarts, tokens.length - 1, 0), fit.pageStarts.length - 1);
	assert.equal(deckLyricPageIndex([0], null, 0.7), 0);
});

test('[if] the 103-char line is fitted in the two-row strip box [then] pages preserve every word', async () => {
	const { fitDeckLyricLine } = await loadTypeScriptModule('src/lib/rb/lyrics/deck-lyric-fit.ts');
	const tokens = words(LONG_LINE);
	const measure = monospaceMeasure(COLUMN_W);
	const fit = fitDeckLyricLine(tokens, { ...options(STRIP_TWO_ROW_H, 1), maxPreviews: 1 }, measure);
	const pages = fit.pageStarts.map((start, i) => tokens.slice(start, fit.pageStarts[i + 1]));
	const joined = pages.flat().join(' ');
	assert.equal(joined, tokens.join(' '), 'strip fit must not drop or reorder words');
	for (const page of pages) {
		assert.ok(
			measure(page.join(' '), fit.fontPx) <= STRIP_TWO_ROW_H,
			'each page fits the strip height at the chosen size'
		);
	}
});

test('[if] fit pages concatenate [then] they match the input word sequence', async () => {
	const { fitDeckLyricLine } = await loadTypeScriptModule('src/lib/rb/lyrics/deck-lyric-fit.ts');
	const tokens = words(LONG_LINE);
	const fit = fitDeckLyricLine(tokens, options(15, 0), monospaceMeasure(COLUMN_W));
	const pages = fit.pageStarts.map((start, i) => tokens.slice(start, fit.pageStarts[i + 1]));
	assert.deepEqual(pages.flat(), tokens);
});

test('LYR-10: an unmeasured box (0 height, first frame) falls back to base, no paging', async () => {
	const { fitDeckLyricLine } = await loadTypeScriptModule('src/lib/rb/lyrics/deck-lyric-fit.ts');
	const fit = fitDeckLyricLine(words(LONG_LINE), options(0), () => {
		throw new Error('must not measure an unlaid-out box');
	});
	assert.deepEqual(fit, { fontPx: 12.5, previews: 2, pageStarts: [0] });
});
