// requirement: HARMONIC-16802
// [if] the inspector shows a track keyed 8A [then] its key wheel renders with 8A current and 9A lit, [else stop].
// [if] a lit segment 9A is picked [then] setLibraryKeyFilter is called once with ['9A'], [else stop].
// [if] the track has no key [then] the wheel is inert and no filter call is possible, [else stop].
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const ENTRY = [
	"export { default as TrackInspectorView } from '$lib/components/library/TrackInspectorView.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

const VIEW = readFileSync(
	new URL('../../src/lib/components/library/TrackInspectorView.svelte', import.meta.url),
	'utf8'
);
const CONTAINER = readFileSync(
	new URL('../../src/lib/components/library/TrackInspector.svelte', import.meta.url),
	'utf8'
);

let wheel;
let ssr;

before(async () => {
	wheel = await loadTypeScriptModule('src/lib/rb/library-key-filter.ts');
	ssr = await loadSvelteSsrModule(ENTRY);
});

const noop = () => {};

const row = (key) => ({
	stable_id: 'a'.repeat(40),
	title: 'Night Drive',
	artist: 'Lumen Fields',
	genre: 'Deep House',
	key,
	bpm: 124,
	rating: 3,
	energy: 6,
	comments: null,
	duration_ms: 412_000,
	artwork_available: false
});

/** The inspector's HTML for one selected row with this key. */
function renderInspector(key) {
	return ssr.render(ssr.TrackInspectorView, {
		props: {
			rowCount: 1,
			paneTitle: 'Collection',
			summary: null,
			single: row(key),
			keyShown: key,
			artworkSrc: null,
			onArtworkLoad: noop,
			onArtworkError: noop,
			track: null,
			loadError: null,
			saveError: null,
			playlists: null,
			playlistsError: null,
			newTag: '',
			applyPatch: async () => {},
			addTag: noop,
			onTempoPref: noop,
			onOpenDetail: noop,
			onPickKey: noop
		}
	}).body;
}

/** The wheel's svg markup inside the inspector HTML. */
function wheelSvg(html) {
	const match = html.match(/<svg[^>]*data-testid="inspector-key-wheel"[\s\S]*?<\/svg>/);
	assert.ok(match, 'the inspector renders the key wheel');
	return match[0];
}

/** The container's handler, applied to a stub setter that records its calls. */
function containerPick(calls) {
	const setLibraryKeyFilter = (keys) => {
		calls.push(keys);
		return Promise.resolve();
	};
	return (key) => void setLibraryKeyFilter([key]);
}

test('an 8A track shows the wheel at 120 px with 8A current and 9A lit', () => {
	const svg = wheelSvg(renderInspector('8A'));
	assert.match(svg, /aria-label="Key 8A"/);
	assert.match(svg, /width="120"/);
	assert.match(svg, /data-camelot-key="8A" data-state="current"/);
	assert.match(svg, /data-camelot-key="9A" data-state="lit"/);
	assert.match(
		VIEW,
		/<InspectorKeyWheel trackKey=\{single\.key\} size=\{120\} onpick=\{onPickKey\} \/>/
	);
});

test('picking 9A calls setLibraryKeyFilter once with [9A]', () => {
	const calls = [];
	const model = wheel.inspectorKeyWheelModel('8A', 120, containerPick(calls));
	model.segments.find((s) => s.code === '9A').activate();
	assert.deepEqual(calls, [['9A']]);
	assert.match(CONTAINER, /import \{ setLibraryKeyFilter \} from '\$lib\/rb\/prefs\.svelte';/);
	assert.match(CONTAINER, /onPickKey=\{\(key\) => void setLibraryKeyFilter\(\[key\]\)\}/);
	assert.doesNotMatch(VIEW, /prefs\.svelte/, 'the view stays props-only');
});

test('a track with no key shows an inert wheel and no filter call is possible', () => {
	const svg = wheelSvg(renderInspector(null));
	assert.match(svg, /<title>No key<\/title>/);
	assert.doesNotMatch(svg, /data-state="(current|lit)"/);
	assert.doesNotMatch(svg, /role="button"|tabindex=/);
	const calls = [];
	const model = wheel.inspectorKeyWheelModel(null, 120, containerPick(calls));
	assert.ok(model.segments.every((s) => s.activate === undefined));
	assert.deepEqual(calls, []);
});
