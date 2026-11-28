/**
 * @pytest.mark.requirement VARIANT-16356
 * [if] variant picks ship [then] ring, dwell and export behave per #15402, [else stop ⛔️]
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
const TEST_ID = 'variant_test_echo';

function makeLocalStorage(seed) {
	const map = new Map();
	let setCount = 0;
	return {
		map,
		storage: {
			getItem: (key) => (map.has(key) ? map.get(key) : null),
			setItem: (key, value) => {
				setCount += 1;
				map.set(key, String(value));
			},
			removeItem: (key) => map.delete(key),
			get setCount() {
				return setCount;
			}
		}
	};
}

async function loadEntry(blob) {
	const { map, storage } = makeLocalStorage();
	globalThis.window = {
		localStorage: storage,
		addEventListener() {},
		removeEventListener() {}
	};
	if (blob !== undefined) {
		map.set(STORAGE_KEY, JSON.stringify(blob));
	}
	const mod = await loadTypeScriptModule('tests/unit/variant-setting-entry.mjs');
	return { mod, map, storage };
}

test('setVariant appends one pick with expected fields', async () => {
	const { mod, map } = await loadEntry();
	mod.prefs.setVariant(TEST_ID, 'c');
	const parsed = JSON.parse(map.get(STORAGE_KEY));
	assert.equal(parsed.variant_picks.length, 1);
	const pick = parsed.variant_picks[0];
	assert.equal(pick.id, TEST_ID);
	assert.equal(pick.from, 'b');
	assert.equal(pick.to, 'c');
	assert.equal(typeof pick.at, 'string');
	assert.ok(Number.isFinite(Date.parse(pick.at)));
	assert.equal(typeof pick.any_deck_playing, 'boolean');
});

test('noop setVariant does not append a pick', async () => {
	const { mod, map } = await loadEntry();
	mod.prefs.setVariant(TEST_ID, 'c');
	mod.prefs.setVariant(TEST_ID, 'c');
	const raw = map.get(STORAGE_KEY);
	assert.ok(raw);
	const parsed = JSON.parse(raw);
	assert.equal(parsed.variant_picks.length, 1);
});

test('appendVariantPick caps at 500 and drops oldest', async () => {
	const { appendVariantPick, VARIANT_PICKS_CAP } = await loadTypeScriptModule(
		'src/lib/rb/variant-picks.ts'
	);
	let ring = [];
	for (let i = 0; i < VARIANT_PICKS_CAP + 1; i++) {
		ring = appendVariantPick(ring, {
			id: TEST_ID,
			from: 'a',
			to: 'b',
			at: new Date(i).toISOString(),
			any_deck_playing: false
		});
	}
	assert.equal(ring.length, VARIANT_PICKS_CAP);
	assert.equal(ring[0].at, new Date(1).toISOString());
	assert.equal(ring[ring.length - 1].at, new Date(VARIANT_PICKS_CAP).toISOString());
});

test('computeDwellS counts only live intervals deterministically', async () => {
	const { computeDwellS } = await loadTypeScriptModule('src/lib/rb/variant-picks.ts');
	const id = TEST_ID;
	const picks = [
		{
			id,
			from: 'a',
			to: 'b',
			at: new Date(2000).toISOString(),
			any_deck_playing: true
		}
	];
	const transport = [
		{ at: 0, live: true },
		{ at: 5000, live: false }
	];
	const dwell = computeDwellS(picks, transport, { [id]: 'a' }, 10_000);
	assert.deepEqual(dwell, { [id]: { a: 2, b: 3 } });
});

test('parseVariantPicks throws naming the entry index', async () => {
	const { parseVariantPicks } = await loadTypeScriptModule('src/lib/rb/prefs-fields.ts');
	assert.throws(
		() =>
			parseVariantPicks(
				[{ id: 'x', from: 'a', to: 'b', at: 1, any_deck_playing: false }],
				STORAGE_KEY
			),
		/variant_picks\[0\]\.at must be a string/
	);
	const { mod, map } = await loadEntry();
	mod.prefs.setShowDevUi(true);
	const base = JSON.parse(map.get(STORAGE_KEY));
	await assert.rejects(
		() =>
			loadEntry({
				...base,
				variant_picks: [
					{ id: '', from: 'a', to: 'b', at: '2020-01-01T00:00:00.000Z', any_deck_playing: false }
				]
			}),
		(err) => /variant_picks\[0\]\.id/.test(err.message)
	);
});

test('exportVariantPicks includes rater, exported_at, picks and dwell_s', async (t) => {
	const picksMod = await loadTypeScriptModule('src/lib/rb/variant-picks.ts');
	picksMod._setTransportLogForTests([
		{ at: 0, live: true },
		{ at: 4000, live: false }
	]);
	t.after(() => picksMod._setTransportLogForTests([]));
	const picks = [
		{
			id: TEST_ID,
			from: 'b',
			to: 'c',
			at: new Date(1000).toISOString(),
			any_deck_playing: true
		}
	];
	const nowMs = 5000;
	const payload = picksMod.exportVariantPicks(picks, { [TEST_ID]: 'c' }, nowMs);
	assert.deepEqual(payload, {
		rater: 'maintainer',
		exported_at: new Date(nowMs).toISOString(),
		picks,
		dwell_s: { [TEST_ID]: { b: 1, c: 3 } }
	});
	assert.notEqual(payload.picks, picks);
});

test('computeDwellS credits time before the first pick to its from value, not the current value', async () => {
	const { computeDwellS } = await loadTypeScriptModule('src/lib/rb/variant-picks.ts');
	const picks = [
		{
			id: TEST_ID,
			from: 'b',
			to: 'c',
			at: new Date(1000).toISOString(),
			any_deck_playing: true
		}
	];
	const transport = [
		{ at: 0, live: true },
		{ at: 4000, live: false }
	];
	const dwell = computeDwellS(picks, transport, { [TEST_ID]: 'c', other: 'x' }, 5000);
	assert.deepEqual(dwell, { [TEST_ID]: { b: 1, c: 3 }, other: { x: 4 } });
});
