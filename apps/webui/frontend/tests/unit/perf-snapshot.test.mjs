// requirement: PERF-16844
// [if] the ring holds 40 fat rows [then] buildPerfSnapshot serialises at or under maxBytes, newest first, [else stop].
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const mod = await loadTypeScriptModule('src/lib/rb/perf-snapshot.ts');
const CONTEXT = { hz: 48000, memoryMb: 312, surface: '/performance' };

function row(i, kind, extra = {}) {
	const t = new Date(Date.UTC(2026, 10, 24, 6, 0, i)).toISOString();
	return { t, kind, deck: 1, message: `row ${i}`, ...extra };
}

function bytes(value) {
	return new TextEncoder().encode(JSON.stringify(value)).length;
}

test('newest rows first, at most four per list, other kinds excluded', () => {
	const kinds = ['deck-load', 'transport-schedule', 'audio-context', 'deck-load-fail'];
	const events = Array.from({ length: 20 }, (_, i) => row(i, kinds[i % kinds.length]));
	const snap = mod.buildPerfSnapshot(events, CONTEXT);
	assert.equal(snap.deck_loads.length, mod.PERF_SNAPSHOT_MAX_ROWS);
	assert.equal(snap.transport.length, mod.PERF_SNAPSHOT_MAX_ROWS);
	assert.deepEqual(
		snap.deck_loads.map((r) => r.message),
		['row 19', 'row 16', 'row 15', 'row 12']
	);
	assert.deepEqual(
		snap.transport.map((r) => r.message),
		['row 17', 'row 13', 'row 9', 'row 5']
	);
	assert.ok([...snap.deck_loads, ...snap.transport].every((r) => r.kind !== 'audio-context'));
});

test('40 fat rows never serialise above maxBytes', () => {
	const fat = { labels: { blob: 'x'.repeat(900) }, stages: { fetch: 12.5 } };
	const events = Array.from({ length: 40 }, (_, i) =>
		row(i, i % 2 ? 'deck-load' : 'transport-schedule', fat)
	);
	for (const maxBytes of [mod.PERF_SNAPSHOT_MAX_BYTES, 512]) {
		const snap = mod.buildPerfSnapshot(events, CONTEXT, maxBytes);
		assert.ok(bytes(snap) <= maxBytes, `${bytes(snap)} > ${maxBytes}`);
	}
	const capped = mod.buildPerfSnapshot(events, CONTEXT);
	assert.ok(capped.deck_loads.length + capped.transport.length > 0);
	assert.equal(capped.deck_loads[0].t, events[39].t);
});

test('mapped rows carry no ring-only keys', () => {
	const events = [row(1, 'deck-load', { series: { ms: [1, 2] }, id: 'abc', severity: 'warn' })];
	const [mapped] = mod.buildPerfSnapshot(events, CONTEXT).deck_loads;
	assert.equal('series' in mapped, false);
	assert.equal('id' in mapped, false);
	assert.equal(mapped.severity, 'warn');
});

test('empty ring keeps hz, memory and surface', () => {
	assert.deepEqual(mod.buildPerfSnapshot([], CONTEXT), {
		deck_loads: [],
		transport: [],
		hz: 48000,
		memory_mb: 312,
		surface: '/performance'
	});
});
