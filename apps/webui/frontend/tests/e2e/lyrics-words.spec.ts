/**
 * Karaoke lyrics surfaces, end to end (#2079 + #2082): one real engine over a
 * real seeded state.db and a real karaoke_words artifact, driven in a real
 * browser. Nothing is stubbed - every glyph, percent, line and word below was
 * read back out of the database support/lyrics_words_fixture.py wrote.
 *
 * The library holds exactly two tracks. A carries a 'vocal' verdict, 40
 * aligned words and 7 derived lines; B carries NO verdict row at all and a
 * ' (Remix)' title. That pair is the whole point: every assertion has a
 * positive AND a negative control on the same page, so "the column renders"
 * can never pass by painting the same thing into both rows.
 *
 * Single-line acceptance checks:
 * - if the words route does not return an explicit empty payload for a known
 *   wordless track, then expected absence is reported as a resource failure
 *   -> broken.
 * - if the track page stops rendering LyricsPanel's QC banner or its word
 *   buttons for the seeded track -> broken.
 * - if listing enrichment stops distinguishing the aligned row from the
 *   unprocessed one for the Vocals predicate -> broken.
 * - if GET /tracks stops carrying lyrics/is_remix, or invents a verdict for
 *   the unprocessed track, then absence and no-lyrics have become the same
 *   thing -> broken.
 * - if the words route stops deriving 7 lines from the stored 40 words then
 *   the server's grouping and the stored n_lines disagree -> broken.
 * - if the Lyrics column shows no verdict glyph, an untitled number, or
 *   treats the unprocessed row as anything but no-data -> broken.
 * - if hovering a lyrics cell never opens LyricTip with the real first line,
 *   or the panel never closes again -> broken.
 * - if the Vocals filter keeps the unprocessed track, or the Remixes filter
 *   keeps the non-remix, or both together show rows instead of an
 *   empty-state -> broken.
 * - if sorting by Lyrics does not put the aligned track above the
 *   unprocessed one -> broken.
 * - if /track/{id}?stage=1 does not open the stage overlay on its own (deep
 *   link parity), render the real words, and close on Esc -> broken.
 * - if /admin does not render the server-held source order and put the one
 *   seeded verdict in the triage table -> broken.
 *
 * Every test writes a named screenshot into SHOT_DIR, which is the visual
 * proof #2082 asks for.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
	LYRIC_NO_DATA_TITLE,
	LYRIC_QUALITY_TITLE,
	lyricVerdictMark
} from '../../src/lib/components/rb/browser/lyric-column';

const MANIFEST_PATH = fileURLToPath(new URL('fixtures/lyrics-words-manifest.json', import.meta.url));

/** One proof dir per suite, under the already-gitignored Playwright output
 *  root, so a reviewer reads the whole flow in step order. */
const SHOT_DIR = fileURLToPath(new URL('../../test-results/lyrics-words-proof', import.meta.url));

interface LyricsWordsManifest {
	words_stable_id: string;
	words_title: string;
	wordless_stable_id: string;
	wordless_title: string;
	words_n_lines: number;
	words_n_words: number;
	words_first_line: string;
	words_sync_quality_pct: number;
	fixture_playlist_name: string;
	vocals_filter_min_lines: number;
	line_cache_stable_id: string;
	line_cache_source: string;
	line_cache_n_lines: number;
	line_cache_first_line: string;
	line_cache_lines: Array<{ text: string; start_ms: number }>;
}

interface LyricsRowSummaryWire {
	verdict: string;
	effective: string;
	n_words: number | null;
	has_words: boolean;
	n_lines: number | null;
	pct_witness_red: number | null;
	source: string | null;
	language_iso3: string | null;
	override: string | null;
}

interface TrackListRowWire {
	stable_id: string;
	title: string | null;
	lyrics: LyricsRowSummaryWire | null;
	is_remix: boolean;
	is_radio_edit: boolean;
}

//-----------------------------------------------------------------------------
// helpers
//-----------------------------------------------------------------------------

function _loadManifest(): LyricsWordsManifest {
	const raw = JSON.parse(readFileSync(MANIFEST_PATH, 'utf8')) as Record<string, unknown>;
	for (const key of [
		'words_stable_id',
		'words_title',
		'wordless_stable_id',
		'wordless_title',
		'words_n_lines',
		'words_n_words',
		'words_first_line',
		'words_sync_quality_pct',
		'fixture_playlist_name',
		'vocals_filter_min_lines',
		'line_cache_stable_id',
		'line_cache_source',
		'line_cache_n_lines',
		'line_cache_first_line'
	] as const) {
		if (typeof raw[key] !== 'string' && typeof raw[key] !== 'number') {
			throw new Error(`lyrics-words manifest missing ${key}`);
		}
	}
	const lineCacheLines = raw.line_cache_lines;
	if (!Array.isArray(lineCacheLines) || lineCacheLines.length === 0) {
		throw new Error('lyrics-words manifest missing line_cache_lines');
	}
	for (const line of lineCacheLines) {
		if (
			typeof line !== 'object' ||
			line === null ||
			typeof (line as { text?: unknown }).text !== 'string' ||
			typeof (line as { start_ms?: unknown }).start_ms !== 'number'
		) {
			throw new Error('lyrics-words manifest line_cache_lines entry must have text and start_ms');
		}
	}
	return raw as unknown as LyricsWordsManifest;
}

/**
 * Every screenshot goes through here.
 *
 * BrandLaunch paints an opaque full-screen overlay for a couple of seconds on
 * every fresh browser context, and the DOM assertions pass underneath it, so
 * a shot taken while it is up shows the logo and proves nothing (#2082 wants
 * visual proof). Wait it out; never seed the odj.brand-launch.v1 skip key,
 * because the shot must show what a user actually sees.
 */
async function shot(page: Page, name: string): Promise<void> {
	await expect(page.getByLabel('Open DJ launch animation')).toBeHidden({ timeout: 10_000 });
	await page.screenshot({ path: join(SHOT_DIR, `${name}.png`), fullPage: false });
}

/** The two fixture rows, addressed by the stable ids the fixture recorded -
 *  never by list position, because those ids are content hashes the ingest
 *  computes and a literal here would rot the moment the audio changed. */
async function fixtureRows(
	request: APIRequestContext,
	manifest: LyricsWordsManifest
): Promise<{ a: TrackListRowWire; b: TrackListRowWire }> {
	const response = await request.get('/api/v1/tracks?limit=50');
	expect(response.status(), 'GET /api/v1/tracks').toBe(200);
	const body = (await response.json()) as { items: TrackListRowWire[] };
	expect(body.items, 'the fixture library must hold exactly two tracks').toHaveLength(2);
	const a = body.items.find((row) => row.stable_id === manifest.words_stable_id);
	const b = body.items.find((row) => row.stable_id === manifest.wordless_stable_id);
	expect(a, 'the seeded words track must appear in the listing').toBeDefined();
	expect(b, 'the wordless fixture track must appear in the listing').toBeDefined();
	return { a: a as TrackListRowWire, b: b as TrackListRowWire };
}

/** Open /performance and select the fixture playlist, so the browser table
 *  holds exactly the two fixture rows and the Lyrics column is on screen. */
async function openFixtureLibrary(page: Page, manifest: LyricsWordsManifest): Promise<void> {
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const playlist = page
		.getByTestId('playlist-row')
		.filter({ hasText: manifest.fixture_playlist_name });
	await expect(
		playlist,
		`fixture playlist "${manifest.fixture_playlist_name}" is not in the tree - ` +
			'lyrics_words_fixture.py seeds it through deckload_fixture --seed-playlists'
	).toBeVisible();
	await playlist.click();
	await expect(page.getByTestId('track-row')).toHaveCount(2);
	// Bring the browser table (below the four decks) and its Lyrics column
	// into the shot: a library screenshot with no table proves nothing.
	await page.locator('th.h-lyrics').scrollIntoViewIfNeeded();
}

/** Pin 3c204b5727aa C: when the deck's cue-flex has room for more than one
 *  lyric row, the strip under the hot cues (LYR-14) must actually render 2 rows,
 *  each laid out inside .cue-flex rather than clipped away. The room is
 *  MEASURED first, so a layout that stops giving the strip 48px fails here
 *  by name instead of passing on a single compact row. */
async function expectMultiRowDeckLyrics(page: Page): Promise<void> {
	const deck = page.locator('section.rb-deck[data-deck="1"]');
	const cueFlex = deck.locator('.cue-flex');
	const strip = deck.locator('.deck-lyric-host .dkl');
	await expect(strip).toHaveCount(1);
	const cueFlexHeight = await cueFlex.evaluate((el) => el.getBoundingClientRect().height);
	expect(
		cueFlexHeight,
		'deck 1 .cue-flex must be tall enough for 2+ lyric rows (48px) on this viewport; ' +
			'if the deck layout shrank, the pin 3c204b5727aa multi-row case is no longer exercised'
	).toBeGreaterThanOrEqual(48);
	await expect(strip).not.toHaveClass(/\bdkl-compact\b/);
	const rows = strip.locator('.dkl-row');
	await expect.poll(async () => rows.count(), { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
	// Clip against .cue-flex, not the strip itself: the strip is sized by its
	// own rows, while .cue-flex is stretched to .main-row, whose overflow is
	// hidden, so its box is the space the rows actually get on screen.
	const layout = await strip.evaluate((el) => {
		const host = el.closest('.cue-flex');
		if (!(host instanceof HTMLElement)) throw new Error('.dkl is not inside .cue-flex');
		const box = host.getBoundingClientRect();
		return {
			top: box.top,
			bottom: box.bottom,
			rows: Array.from(el.querySelectorAll('.dkl-row')).map((row) => {
				const r = row.getBoundingClientRect();
				return { top: r.top, bottom: r.bottom, width: r.width, height: r.height };
			})
		};
	});
	expect(layout.rows.length, 'a deck lyric strip shows at most 3 rows').toBeLessThanOrEqual(3);
	for (const [i, r] of layout.rows.entries()) {
		expect(r.height, `lyric row ${i} must have layout height`).toBeGreaterThan(0);
		expect(r.width, `lyric row ${i} must have layout width under the hot cues`).toBeGreaterThan(0);
		expect(r.top, `lyric row ${i} must not be clipped above .cue-flex`).toBeGreaterThanOrEqual(
			layout.top - 0.5
		);
		expect(r.bottom, `lyric row ${i} must not be clipped below .cue-flex`).toBeLessThanOrEqual(
			layout.bottom + 0.5
		);
	}
}

function row(page: Page, stableId: string) {
	return page.locator(`[data-testid="track-row"][data-stable-id="${stableId}"]`);
}

//-----------------------------------------------------------------------------
// 1. the words route and its explicit wordless state (#2079)
//-----------------------------------------------------------------------------
test('words route returns an explicit empty payload for a wordless track', async ({ request }) => {
	const manifest = _loadManifest();
	const response = await request.get(
		`/api/v1/tracks/${encodeURIComponent(manifest.wordless_stable_id)}/lyrics/words`
	);
	expect(response.status(), 'known wordless fixture must return an empty payload').toBe(200);
	expect(await response.json()).toEqual({ words: [], lines: [], available: false });
});

test('line-cache track returns empty words but serves cached lines on /lyrics', async ({ request }) => {
	const manifest = _loadManifest();
	const stableId = manifest.line_cache_stable_id;
	expect(stableId).toBe(manifest.wordless_stable_id);
	const words = await request.get(
		`/api/v1/tracks/${encodeURIComponent(stableId)}/lyrics/words?include=lines`
	);
	expect(words.status(), 'known line-cache track must return an empty words payload').toBe(200);
	const lines = await request.get(`/api/v1/tracks/${encodeURIComponent(stableId)}/lyrics`);
	expect(lines.status(), 'GET /tracks/{id}/lyrics').toBe(200);
	const body = (await lines.json()) as {
		source: string;
		lines: Array<{ text: string; start_ms: number }>;
	};
	expect(body.source).toBe(manifest.line_cache_source);
	expect(body.lines).toHaveLength(manifest.line_cache_n_lines);
	expect(body.lines).toEqual(manifest.line_cache_lines);
});

//-----------------------------------------------------------------------------
// 2. the track page panel (#2079)
//-----------------------------------------------------------------------------
// REQ: LYR-05
test('track page renders LyricsPanel for the seeded words fixture', async ({ page }) => {
	const manifest = _loadManifest();
	await page.goto(`/track/${encodeURIComponent(manifest.words_stable_id)}`);
	await expect(page.getByRole('heading', { name: 'Lyrics', exact: true })).toBeVisible();
	await expect(page.locator('.qc')).toBeVisible({ timeout: 15_000 });
	await expect(page.locator('.words button.w')).not.toHaveCount(0);
	await shot(page, '02-track-lyrics-panel');
});

//-----------------------------------------------------------------------------
// 3. listing enrichment (#2079)
//-----------------------------------------------------------------------------
test('listing enrichment hides wordless rows from the vocals filter predicate', async ({
	request
}) => {
	const manifest = _loadManifest();
	const response = await request.get('/api/v1/tracks?limit=10');
	expect(response.ok(), 'tracks listing must succeed against the fixture library').toBeTruthy();
	const body = (await response.json()) as {
		items: Array<{
			stable_id: string;
			lyrics: {
				n_lines: number | null;
			} | null;
		}>;
	};
	const wordsRow = body.items.find((r) => r.stable_id === manifest.words_stable_id);
	const wordlessRow = body.items.find((r) => r.stable_id === manifest.wordless_stable_id);
	expect(wordsRow, 'seeded words track must appear in the listing').toBeDefined();
	expect(wordlessRow, 'wordless fixture track must appear in the listing').toBeDefined();
	const passesVocalsFilter = (lyrics: { n_lines: number | null } | null | undefined): boolean =>
		lyrics !== null &&
		lyrics !== undefined &&
		lyrics.n_lines !== null &&
		lyrics.n_lines >= manifest.vocals_filter_min_lines;
	expect(
		passesVocalsFilter(wordsRow?.lyrics),
		'seeded words track must pass the vocals filter predicate'
	).toBe(true);
	expect(
		passesVocalsFilter(wordlessRow?.lyrics),
		'wordless fixture track must fail the vocals filter predicate'
	).toBe(false);
});

//-----------------------------------------------------------------------------
// 4. API parity (#2082 flow 1)
//-----------------------------------------------------------------------------
// REQ: LYR-05
test('the listing row and the words route both answer from the seeded database', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a, b } = await fixtureRows(request, manifest);

	// A: a real verdict, real words, real line count.
	expect(a.lyrics, 'track A must carry a lyric summary').not.toBeNull();
	const lyricsA = a.lyrics as LyricsRowSummaryWire;
	expect(lyricsA.effective).toBe('vocal');
	expect(lyricsA.has_words).toBe(true);
	expect(lyricsA.n_lines).toBe(manifest.words_n_lines);
	expect(lyricsA.n_words).toBe(manifest.words_n_words);

	// B: absence stays absence. A fabricated 'no-lyrics' verdict here would
	// make "never processed" indistinguishable from "judged silent".
	expect(b.lyrics, 'track B has no verdict row, so its summary must be null').toBeNull();

	// Exactly one remix in the library, and it is B.
	expect(a.is_remix).toBe(false);
	expect(b.is_remix).toBe(true);
	expect(a.is_radio_edit).toBe(false);
	expect(b.is_radio_edit).toBe(false);
	expect(b.title).toBe(manifest.wordless_title);

	const words = await request.get(
		`/api/v1/tracks/${encodeURIComponent(a.stable_id)}/lyrics/words?include=lines`
	);
	expect(words.status(), 'GET /tracks/{id}/lyrics/words').toBe(200);
	const track = (await words.json()) as {
		words: { word: string }[];
		lines: { text: string }[] | null;
	};
	expect(track.words).toHaveLength(manifest.words_n_words);
	expect(track.lines, 'include=lines must derive lines server-side').not.toBeNull();
	const lines = track.lines as { text: string }[];
	expect(lines).toHaveLength(manifest.words_n_lines);
	expect(lines[0].text).toBe(manifest.words_first_line);

	// The API proof is text, not pixels: write it beside the screenshots so
	// the run's evidence is complete rather than half-visual.
	mkdirSync(SHOT_DIR, { recursive: true });
	writeFileSync(
		join(SHOT_DIR, '01-api-parity.json'),
		`${JSON.stringify({ a, b, n_words: track.words.length, n_lines: lines.length }, null, 2)}\n`,
		'utf-8'
	);
	// A rendered page for the same two rows, so step 1 has a screenshot too.
	await openFixtureLibrary(page, manifest);
	await shot(page, '01-api-parity');
});

//-----------------------------------------------------------------------------
// 5. the library column (#2082 flow 2)
//-----------------------------------------------------------------------------
test('the Lyrics column shows a titled verdict and quality for A, and no-data for B', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a, b } = await fixtureRows(request, manifest);
	await openFixtureLibrary(page, manifest);

	await expect(page.locator('th.h-lyrics'), 'the Lyrics column header must render').toHaveCount(1);

	const cellA = row(page, a.stable_id).locator('td.c-lyrics');
	// CHROME-01: the vocal verdict renders as an SVG icon, not a note character.
	const vocalMark = lyricVerdictMark('vocal');
	if (vocalMark.kind !== 'icon') throw new Error('the vocal verdict mark must be an icon');
	await expect(cellA.locator('.lyr-glyph svg path')).toHaveAttribute('d', vocalMark.path);
	// House rule: every numeric readout explains itself on hover. The percent
	// itself is the fixture's own independent arithmetic over the same
	// pct_witness_red the verdict row carries.
	const pct = cellA.locator(`.lyr-pct[title="${LYRIC_QUALITY_TITLE}"]`);
	await expect(pct, 'the sync-quality number must carry its explainer title').toHaveCount(1);
	await expect(pct).toHaveText(`${manifest.words_sync_quality_pct}%`);

	const cellB = row(page, b.stable_id).locator('td.c-lyrics');
	await expect(
		cellB.locator(`.lyr-dash[title="${LYRIC_NO_DATA_TITLE}"]`),
		'the unprocessed row must render the explicit no-data state'
	).toHaveCount(1);
	await expect(cellB.locator('.lyr-glyph')).toHaveCount(0);

	await shot(page, '03-library-column');
});

//-----------------------------------------------------------------------------
// 6. the hover panel (#2082 flow 3)
//-----------------------------------------------------------------------------
test('hovering the lyrics cell opens LyricTip with the real first line, and leaving closes it', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a, b } = await fixtureRows(request, manifest);
	await openFixtureLibrary(page, manifest);

	// #5748/#5991: the enrich card once covered this cell. Assert the product
	// layout leaves the cell itself as the topmost element under its centre.
	const lyricsCell = row(page, a.stable_id).locator('td.c-lyrics');
	await expect
		.poll(
			() =>
				lyricsCell.evaluate((cell) => {
					const r = cell.getBoundingClientRect();
					const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
					return top !== null && cell.contains(top);
				}),
			{ message: 'nothing (e.g. the enrich card) may sit over the lyrics cell' }
		)
		.toBe(true);
	await lyricsCell.hover();
	const tip = page.locator('.lyric-tip');
	await expect(
		tip,
		'LyricTip must open on hover (LyricColumn opens it after a 200ms dwell)'
	).toBeVisible({ timeout: 5_000 });
	// The lyric-cache hover strategy is a 500ms debounce, then one fetch.
	await expect(
		tip.locator('.lt-line').first(),
		'the panel must render the real first derived line, not a placeholder'
	).toHaveText(manifest.words_first_line);
	await expect(tip.locator('.lt-line')).toHaveCount(manifest.words_n_lines);
	await shot(page, '04-lyric-tip-open');

	// Moving away closes it: the panel is a hover affordance, not a popup that
	// has to be dismissed.
	await row(page, b.stable_id).locator('td.c-title').first().hover();
	await expect(tip).toHaveCount(0);
	await shot(page, '04-lyric-tip-closed');
});

//-----------------------------------------------------------------------------
// 7. the two filters (#2082 flow 4)
//-----------------------------------------------------------------------------
test('the Vocals filter keeps only A, the Remixes filter keeps only B, and both empty the list', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a, b } = await fixtureRows(request, manifest);
	await openFixtureLibrary(page, manifest);

	const vocals = page.locator('label.vocals-filter input[type="checkbox"]');
	const remixes = page.locator('label.remixes-filter input[type="checkbox"]');

	await vocals.check();
	await expect(page.getByTestId('track-row')).toHaveCount(1);
	await expect(row(page, a.stable_id)).toBeVisible();
	await shot(page, '05-filter-vocals');

	await vocals.uncheck();
	await remixes.check();
	await expect(page.getByTestId('track-row')).toHaveCount(1);
	await expect(row(page, b.stable_id)).toBeVisible();
	await shot(page, '05-filter-remixes');

	// Both: A is not a remix and B has no lyrics, so nothing survives. The
	// message is whichever of the two filter explanations BrowserPanel's
	// empty-state chain reaches first - both name the filter that emptied the
	// list, which is the behaviour under test.
	await vocals.check();
	await expect(page.getByTestId('track-row')).toHaveCount(0);
	// Scoped to the track table's own sibling: the deck headers carry an
	// unrelated `.meta.empty`, so a bare `div.empty` is ambiguous.
	await expect(page.locator('table[data-testid="track-table"] ~ div.empty')).toHaveText(
		/^(no remixes in this list \(title markers: remix\/bootleg\/rework\/VIP\/edit\)|no tracks here with >5 lines of lyrics \(Vocals filter\))$/
	);
	await shot(page, '05-filter-both-empty');
});

//-----------------------------------------------------------------------------
// 8. sorting (#2082 flow 5)
//-----------------------------------------------------------------------------
test('sorting by Lyrics puts the aligned track above the unprocessed one', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a, b } = await fixtureRows(request, manifest);
	await openFixtureLibrary(page, manifest);

	// Put B on top FIRST (title descending), so the Lyrics click has to
	// actually reorder the table rather than agree with the order it found.
	const title = page.locator('th.h-title');
	await title.click();
	await title.click();
	await expect(
		page.getByTestId('track-row').first(),
		'title descending must put the remix row first before the Lyrics sort runs'
	).toHaveAttribute('data-stable-id', b.stable_id);

	await page.locator('th.h-lyrics').click();
	await expect(
		page.getByTestId('track-row').first(),
		'a judged track must outrank a track with no lyric data at all'
	).toHaveAttribute('data-stable-id', a.stable_id);

	// The shot also catches the header's own `.column-explain-panel`, which
	// the click leaves open under the pointer. That is real UI, not a stray
	// artifact: it names the column the sort just applied.
	await shot(page, '06-sort-by-lyrics');
});

//-----------------------------------------------------------------------------
// 9. the stage deep link (#2082 flow 6)
//-----------------------------------------------------------------------------
test('/track/{id}?stage=1 opens the stage overlay on the real words, and Esc closes it', async ({
	page
}) => {
	const manifest = _loadManifest();
	const firstLineWords = manifest.words_first_line.split(' ');
	await page.goto(`/track/${encodeURIComponent(manifest.words_stable_id)}?stage=1`);

	const stage = page.locator('.stage[role="dialog"]');
	await expect(stage, 'the ?stage=1 deep link must open the overlay with no click').toBeVisible();

	// The clock sits at 0:00, inside the first line's prelight window, so the
	// current line is line 1 rendered word by word.
	const words = stage.locator('.line.current .word');
	await expect(words).toHaveCount(firstLineWords.length);
	await expect(words.first()).toHaveText(firstLineWords[0]);
	await expect(words.nth(1)).toHaveText(firstLineWords[1]);
	await shot(page, '07-stage-open');

	await page.keyboard.press('Escape');
	await expect(stage).toHaveCount(0);
	await shot(page, '07-stage-closed');
});

//-----------------------------------------------------------------------------
// 10. the admin surfaces (#2082 flow 7)
//-----------------------------------------------------------------------------
test('/admin lists the server-held source order and triages the one seeded verdict', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const { a } = await fixtureRows(request, manifest);
	await page.goto('/admin?tab=lyrics');

	const sourceOrder = page.locator('section#lyrics-generator .source-order ol.rows li.row');
	await expect(
		sourceOrder.first(),
		'the source-order list must render the server-held order'
	).toBeVisible();
	expect(await sourceOrder.count()).toBeGreaterThan(0);

	const triageRows = page.locator('.triage table tbody tr.row');
	await expect(triageRows, 'exactly one verdict row is seeded, so exactly one triages').toHaveCount(
		1
	);
	const only = triageRows.first();
	await expect(only.locator('td.id code')).toHaveText(a.stable_id.slice(0, 10));
	await expect(only.locator('.chip.v-vocal')).toHaveCount(1);
	await expect(page.locator('.triage p.copy.foot')).toContainText('1 row(s), most suspect first');

	await shot(page, '08-admin-lyrics');
});

//-----------------------------------------------------------------------------
// REGRESSION GUARD (#2082, fixed Fri 11 Sep 2026): the triage table used to
// format a 0..1 fraction with the same helper it uses for a 0..100 percent, so
// a track whose witness distrusted 5% of its words rendered as "0.1%".
//
// The two fields genuinely differ in scale and both bounds are enforced in
// code: `coverage_pct` is 0..100 (`apps/lyrics/vocal_presence.py` raises
// outside that), `pct_witness_red` is a 0..1 fraction (`lyric-column.ts`'s
// `lyricSyncQualityPct` THROWS outside [0,1]). LyricTriage.svelte now scales
// the fraction through `_fmtFractionPct` and leaves `_fmtPct` for coverage.
//
// Seeded pct_witness_red is 0.05 (2 red words of 40), so the cell must read
// "5%" and not "0.1%". The `.num` cells of a triage row are, in order,
// coverage / red / words, so the red share is nth(1).
//-----------------------------------------------------------------------------
test(
	'the triage red column shows the witness-red share as a real percent',
	async ({ page }) => {
		const manifest = _loadManifest();
		await page.goto('/admin?tab=lyrics');
		const redCell = page.locator('.triage table tbody tr.row td.num').nth(1);
		await expect(redCell).toHaveText(`${100 - manifest.words_sync_quality_pct}%`);
	}
);

//-----------------------------------------------------------------------------
// 11. deck hot-cue lyric strip (#3984 pin 3c204b5727aa, LYR-07)
//-----------------------------------------------------------------------------
// REQ: LYR-07
// [if] words fixture loads on deck 1 [then] lyric text shows beside hot cues [else stop].
test('LYR-07: performance deck shows loaded lyrics beside hot cues, not NO LYRIC DATA', async ({
	page
}) => {
	const manifest = _loadManifest();
	await openFixtureLibrary(page, manifest);
	const firstWord = manifest.words_first_line.split(/\s+/)[0];
	await page.evaluate((stableId) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		void ipc.dispatch({ type: 'load', deck: 1, stable_id: stableId });
	}, manifest.words_stable_id);

	const deckLyrics = page.locator('section.rb-deck[data-deck="1"] .deck-lyric-host');
	await expect(deckLyrics).toBeVisible({ timeout: 15_000 });
	const stateHost = deckLyrics.locator('[data-deck-lyric-state]');
	await expect(stateHost).toHaveAttribute('data-deck-lyric-state', 'loaded', { timeout: 90_000 });
	await expect(deckLyrics.getByText('NO LYRIC DATA')).toHaveCount(0);
	await expect(deckLyrics).toContainText(firstWord);
	await expectMultiRowDeckLyrics(page);
	const previewRow = deckLyrics.locator('.dkl-row.dkl-next').first();
	await expect(previewRow).toBeVisible();
	await expect(previewRow).not.toBeEmpty();
	await shot(page, '09-deck-lyrics-loaded');
});

// REQ: LYR-07
// [if] line-cache fixture loads on deck 1 [then] cached lines render beside hot cues [else stop].
test('LYR-07: performance deck shows line-cache lyrics beside hot cues after empty words', async ({
	page,
	request
}) => {
	const manifest = _loadManifest();
	const stableId = manifest.line_cache_stable_id;
	const words = await request.get(
		`/api/v1/tracks/${encodeURIComponent(stableId)}/lyrics/words?include=lines`
	);
	expect(words.status()).toBe(200);
	const lines = await request.get(`/api/v1/tracks/${encodeURIComponent(stableId)}/lyrics`);
	expect(lines.status()).toBe(200);
	const linesBody = (await lines.json()) as {
		source: string;
		lines: Array<{ text: string; start_ms: number }>;
	};
	expect(linesBody.source).toBe(manifest.line_cache_source);
	expect(linesBody.lines).toEqual(manifest.line_cache_lines);

	await openFixtureLibrary(page, manifest);
	const firstLine = manifest.line_cache_first_line;
	await page.evaluate(async (id) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: id });
	}, stableId);
	await expect
		.poll(
			async () =>
				page.evaluate(
					(id) => window.musicDjToolsPerformance?.query().decks[1].stable_id === id,
					stableId
				),
			{ timeout: 45_000 }
		)
		.toBe(true);

	const deckLyrics = page.locator('section.rb-deck[data-deck="1"] .deck-lyric-host');
	await expect(deckLyrics).toBeVisible({ timeout: 15_000 });
	const stateHost = deckLyrics.locator('[data-deck-lyric-state]');
	await expect(stateHost).toHaveAttribute('data-deck-lyric-state', 'loaded', { timeout: 90_000 });
	await expect(deckLyrics.getByText('NO LYRIC DATA')).toHaveCount(0);
	await expect(deckLyrics).toContainText(firstLine);
	await expectMultiRowDeckLyrics(page);
	await shot(page, '10-deck-line-cache-lyrics');
});

//-----------------------------------------------------------------------------
// 12. bug B3: a long current line wraps and shrinks, never loses words (LYR-10)
//-----------------------------------------------------------------------------

interface LyricFitReport {
	text: string;
	fontPx: number;
	scrollWidth: number;
	clientWidth: number;
	scrollHeight: number;
	clientHeight: number;
	words: number;
	hiddenWords: string[];
}

/** Every word of deck 1's current lyric line must be painted: each word's
 *  glyph boxes sit inside every overflow-clipping ancestor (the row itself,
 *  .dkl, .deck-lyric-host, .cue-flex, .main-row...), and the row has no
 *  scroll overflow that an ellipsis or a clamp would be hiding. */
async function measureCurrentLyricFit(page: Page): Promise<LyricFitReport> {
	const current = page.locator('section.rb-deck[data-deck="1"] .deck-lyric-host .dkl-current');
	await expect(current).toHaveCount(1);
	return current.evaluate((el) => {
		const clipAncestors: Element[] = [];
		for (let node: Element | null = el; node !== null; node = node.parentElement) {
			const style = getComputedStyle(node);
			if (style.overflowX !== 'visible' || style.overflowY !== 'visible') clipAncestors.push(node);
		}
		const hiddenWords: string[] = [];
		let words = 0;
		const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
		for (let text = walker.nextNode(); text !== null; text = walker.nextNode()) {
			const value = text.nodeValue ?? '';
			for (const match of value.matchAll(/\S+/g)) {
				words += 1;
				const range = document.createRange();
				range.setStart(text, match.index ?? 0);
				range.setEnd(text, (match.index ?? 0) + match[0].length);
				const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0);
				const visible =
					rects.length > 0 &&
					rects.every((r) =>
						clipAncestors.every((clip) => {
							const box = clip.getBoundingClientRect();
							return (
								r.left >= box.left - 0.5 &&
								r.right <= box.right + 0.5 &&
								r.top >= box.top - 0.5 &&
								r.bottom <= box.bottom + 0.5
							);
						})
					);
				if (!visible) hiddenWords.push(match[0]);
			}
		}
		return {
			text: (el.textContent ?? '').replace(/\s+/g, ' ').trim(),
			fontPx: parseFloat(getComputedStyle(el).fontSize),
			scrollWidth: el.scrollWidth,
			clientWidth: el.clientWidth,
			scrollHeight: el.scrollHeight,
			clientHeight: el.clientHeight,
			words,
			hiddenWords
		};
	});
}

async function loadLineCacheOnDeck1(page: Page, manifest: LyricsWordsManifest): Promise<void> {
	await openFixtureLibrary(page, manifest);
	await page.evaluate(async (id) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: id });
	}, manifest.line_cache_stable_id);
	const stateHost = page.locator(
		'section.rb-deck[data-deck="1"] .deck-lyric-host [data-deck-lyric-state]'
	);
	await expect(stateHost).toHaveAttribute('data-deck-lyric-state', 'loaded', { timeout: 90_000 });
}

async function seekDeck1(page: Page, positionMs: number): Promise<void> {
	await page.evaluate(async (ms) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch({ type: 'seek', deck: 1, position_ms: ms });
	}, positionMs);
}

// REQ: LYR-10
// [if] the 103-char B3 line is current [then] every word is painted in the deck column [else stop].
test('LYR-10: a long deck lyric line wraps and shrinks, every word stays visible', async ({
	page
}, testInfo) => {
	const manifest = _loadManifest();
	const longLine = manifest.line_cache_lines[0];
	expect(longLine.text.length, 'fixture line 0 must be the 103-char B3 reproducer').toBe(103);
	await loadLineCacheOnDeck1(page, manifest);
	const shortLine = manifest.line_cache_lines[1];
	for (const skin of ['mono-dev', 'default'] as const) {
		await page.evaluate((s) => {
			if (s === 'default') delete document.documentElement.dataset.skin;
			else document.documentElement.dataset.skin = s;
		}, skin);
		await seekDeck1(page, longLine.start_ms + 500);
		await expect(
			page.locator('section.rb-deck[data-deck="1"] .dkl-current')
		).toContainText(longLine.text.slice(0, 20));
		const long = await measureCurrentLyricFit(page);
		await testInfo.attach(`fit-long-${skin}.json`, {
			body: JSON.stringify(long, null, 2),
			contentType: 'application/json'
		});
		expect(long.text, `${skin}: the whole long line is in the DOM`).toBe(longLine.text);
		expect(long.words, `${skin}: all 13 words were measured`).toBe(13);
		expect(long.hiddenWords, `${skin}: no word of the long line may be clipped`).toEqual([]);
		expect(long.scrollWidth, `${skin}: no horizontal overflow (ellipsis)`).toBeLessThanOrEqual(
			long.clientWidth + 1
		);
		expect(long.scrollHeight, `${skin}: no vertical overflow (clamp)`).toBeLessThanOrEqual(
			long.clientHeight + 1
		);
		await shot(page, `11-deck-long-line-${skin}`);

		await seekDeck1(page, shortLine.start_ms + 500);
		await expect(
			page.locator('section.rb-deck[data-deck="1"] .dkl-current')
		).toContainText(shortLine.text);
		const short = await measureCurrentLyricFit(page);
		await testInfo.attach(`fit-short-${skin}.json`, {
			body: JSON.stringify(short, null, 2),
			contentType: 'application/json'
		});
		expect(short.hiddenWords, `${skin}: the short control line is fully visible`).toEqual([]);
		expect(short.fontPx, `${skin}: a line that fits keeps the normal 12.5px size`).toBe(12.5);
		expect(long.fontPx, `${skin}: the long line shrinks no further than the 9px floor`)
			.toBeGreaterThanOrEqual(9);
	}
});
