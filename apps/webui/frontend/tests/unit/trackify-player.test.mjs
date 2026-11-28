import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

describe('TrackifyPlayer component contract', () => {
	it('renders a position bar without waveform canvas or mixer imports', () => {
		const playerSource = readFileSync(
			new URL('../../src/lib/components/rb/TrackifyPlayer.svelte', import.meta.url),
			'utf8'
		);
		assert.doesNotMatch(playerSource, /WaveformStack|Mixer|canvas/i);
		assert.match(playerSource, /PositionBar/);
		assert.match(playerSource, /data-testid="trackify-player"/);
		assert.match(playerSource, /const loaded = \$derived\(deck\.stable_id !== null\)/);
		assert.match(playerSource, /disabled=\{!loaded \|\| deck\.loading\}/);
		assert.match(playerSource, /if \(deck\.stable_id === null \|\| deck\.loading\) return;/);

		const pageSource = readFileSync(
			new URL('../../src/routes/music-player/+page.svelte', import.meta.url),
			'utf8'
		);
		assert.match(pageSource, /<TrackifyDrawers \/>/);
		const drawersSource = readFileSync(
			new URL('../../src/lib/components/rb/TrackifyDrawers.svelte', import.meta.url),
			'utf8'
		);
		assert.match(drawersSource, /<TrackifyPlayer \/>/);

		const barSource = readFileSync(
			new URL('../../src/lib/components/rb/PositionBar.svelte', import.meta.url),
			'utf8'
		);
		assert.match(barSource, /data-testid="trackify-position-bar"/);
		assert.doesNotMatch(barSource, /<canvas/i);
	});
});

describe('TrackifyPlayer with no track loaded', () => {
	// if Play is clickable with nothing loaded, the press raises a red "Deck audio hit a limit" toast -- broken.
	const source = readFileSync(
		new URL('../../src/lib/components/rb/TrackifyPlayer.svelte', import.meta.url),
		'utf8'
	);

	it('disables Play and says why', () => {
		const play = source.slice(source.indexOf('<button'), source.indexOf('</button>'));
		assert.match(play, /togglePlay\(\)/, 'the first transport button is Play');
		assert.match(play, /disabled=\{!loaded \|\| deck\.loading\}/);
		assert.match(play, /title=\{playTitle\}/);
		assert.match(source, /!loaded\s*\?\s*'no track loaded - nothing to play'/);
	});

	it('derives loaded from the deck having a track', () => {
		assert.match(source, /const loaded = \$derived\(deck\.stable_id !== null\);/);
	});
});

describe('TrackifyPlayer now-playing view (PERFMODE-6635)', () => {
	const source = readFileSync(
		new URL('../../src/lib/components/rb/TrackifyPlayer.svelte', import.meta.url),
		'utf8'
	);

	it('draws in the Gig palette, not unstyled defaults', () => {
		assert.match(source, /import '\$lib\/rb\/theme\.css';/);
		assert.match(source, /class="perf-root trackify-player"/);
		// the old look: a bare 40rem column with no palette at all
		assert.doesNotMatch(source, /max-width: 40rem/);
	});

	it('shows time as minutes:seconds, never a raw ms count, each with a hover title', () => {
		assert.match(source, /formatMsAsClock\(positionMs\)/);
		assert.match(source, /formatMsAsClock\(deck\.duration_ms\)/);
		assert.doesNotMatch(source, /\} ms\b/);
		assert.match(source, /title="Playback position \(minutes:seconds\)"/);
		assert.match(source, /title="Track duration \(minutes:seconds\)"/);
	});

	it('shows real artwork or the gray slate, never a fabricated cover', () => {
		assert.match(source, /artworkUrl\(sid, 'm'\)/);
		assert.match(source, /onerror=\{\(\) => coverFailed\(sid\)\}/);
		assert.match(source, /data-testid="trackify-artwork-slate"/);
	});

	it('titles the BPM and key chips', () => {
		assert.match(source, /title="Track tempo in beats per minute, from the library"/);
		assert.match(source, /title="Track key in Camelot notation, from the library"/);
	});
});

describe('Play drawers, queue and transport (PLAY-16457)', () => {
	// if the drawers mount BrowserPanel, Play pays the Library's polls it was built to shed (PERFMODE-15) -- broken.
	const drawers = readFileSync(
		new URL('../../src/lib/components/rb/TrackifyDrawers.svelte', import.meta.url),
		'utf8'
	);
	const player = readFileSync(
		new URL('../../src/lib/components/rb/TrackifyPlayer.svelte', import.meta.url),
		'utf8'
	);

	it('reuses the Library playlist tree, not BrowserPanel, and mounts it only while open', () => {
		assert.match(
			drawers,
			/import PlaylistTree from '\$lib\/components\/rb\/browser\/PlaylistTree\.svelte'/
		);
		assert.doesNotMatch(drawers, /BrowserPanel/);
		assert.match(drawers, /\{#if playlistsOpen\}\s*<aside class="drawer playlists"/);
		assert.match(drawers, /\{:else if hintsVisible\}\s*<button[^>]*class="hint left"/);
	});

	it('shows both hints on mouse movement and hides both drawers on a click on the player', () => {
		assert.match(drawers, /onpointermove=\{showHints\}/);
		assert.match(drawers, /data-testid="trackify-hint-tracks"/);
		assert.match(drawers, /onclick=\{onPlayerClick\}/);
		assert.match(drawers, /playlistsOpen = false;\s*tracksOpen = false;/);
	});

	it('a picked track switches the feed to its playlist before it plays', () => {
		assert.match(
			drawers,
			/await selectTrackifyFeedScope\(browsed\);\s*requestTrackifyPlayNow\(row\.stable_id\);/
		);
	});

	it('draws icon transport and the up-next list from the planner read model', () => {
		for (const testid of [
			'trackify-shuffle',
			'trackify-previous',
			'trackify-next',
			'trackify-up-next'
		]) {
			assert.match(player, new RegExp(`data-testid="${testid}"`));
		}
		assert.match(player, /trackifyQueueView\.up_next/);
		assert.match(
			player,
			/d=\{deck\.playing && !deck\.loading \? TRACKIFY_PAUSE_PATH : TRACKIFY_PLAY_PATH\}/
		);
	});
});

// requirement: PERFMODE-16546, PERFMODE-16547
// if the position bar animates its width then broken: it re-lays out the page every frame while a track plays
// if the position bar animates at all then broken: a transition restarted at 10 Hz keeps the page drawing 60 frames a second
// requirement: PERFMODE-16548
// if the fill or its title changes on every 10 Hz update then broken: only a visible step (0.1%, the second) may cost a frame
describe('PositionBar draw cost (PERFMODE-16546)', () => {
	for (const file of ['PositionBar.svelte', 'PositionBar.react.css']) {
		it(`${file} steps the fill by transform and never animates it`, () => {
			const source = readFileSync(
				new URL(`../../src/lib/components/rb/${file}`, import.meta.url),
				'utf8'
			);
			assert.doesNotMatch(source, /transition:/);
			assert.doesNotMatch(source, /animation:/);
			assert.match(source, /transform-origin: left center/);
		});
	}
});

describe('PositionBar steps (PERFMODE-16548)', () => {
	const source = readFileSync(
		new URL('../../src/lib/components/rb/PositionBar.svelte', import.meta.url),
		'utf8'
	);
	const pctExpr = source.match(
		/Math\.floor\(Math\.min\(100, Math\.max\(0, \(positionMs \/ durationMs\) \* 100\)\) \* 10\) \/ 10/
	);
	const pctOf = (positionMs, durationMs) =>
		Math.floor(Math.min(100, Math.max(0, (positionMs / durationMs) * 100)) * 10) / 10;

	it('the fill moves in 0.1% steps and never ahead of the playhead', () => {
		assert.ok(pctExpr, 'PositionBar quantizes the fill to 0.1%');
		const durationMs = 360_000;
		const values = new Set();
		for (let t = 60_000; t < 61_000; t += 100) values.add(pctOf(t, durationMs));
		assert.ok(values.size <= 4, `ten 10 Hz updates gave ${values.size} distinct fills`);
		assert.ok(pctOf(60_350, durationMs) <= (60_350 / durationMs) * 100);
	});

	it('the title changes by the second', () => {
		assert.match(source, /const titleMs = \$derived\(Math\.floor\(positionMs \/ 1000\) \* 1000\)/);
		assert.match(source, /title=\{`\$\{titleMs\} ms of/);
	});
});

describe('TrackifyPlayer while the carried track loads (#16213)', () => {
	// if Player shows Pause at 0:00 while the track is still loading -- broken.
	const source = readFileSync(
		new URL('../../src/lib/components/rb/TrackifyPlayer.svelte', import.meta.url),
		'utf8'
	);

	it('says Loading with an unknown clock and an inert Play button', () => {
		assert.match(source, /deck\.loading \? 'Loading'/);
		assert.match(source, /data-testid="trackify-status"/);
		assert.match(source, /deck\.loading \? '-:--' : formatMsAsClock\(positionMs\)/);
		const play = source.slice(source.indexOf('<button'), source.indexOf('</button>'));
		assert.match(play, /disabled=\{!loaded \|\| deck\.loading\}/);
	});

	it('ignores a Play press while loading', () => {
		assert.match(source, /if \(deck\.stable_id === null \|\| deck\.loading\) return;/);
	});
});
