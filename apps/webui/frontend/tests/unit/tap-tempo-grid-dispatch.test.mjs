/**
 * Issue #16932 (Codex P1 on PR #16886): the tempo modal's tapped-BPM grid
 * write goes through the shared `grid_edit` performance command, so the
 * preset lifecycle lock refuses it before anything is stored.
 *
 * - if a preset owns controls and a tapped BPM is still PUT then broken
 * - if the tapped BPM PUT drops the edit's offset or shift then broken
 * - (the modal's wiring is pinned in tempo-edit.test.mjs, which may read it as text)
 * - if `grid_edit` accepts a bpm edit the route would refuse then broken
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SID = 'f'.repeat(40);
const BEATS = [
	{ t: 0.5, n: 1, bpm: 120 },
	{ t: 1.0, n: 2, bpm: 120 }
];

function anlz(edit = null) {
	return { beatgrid: { source: 'rekordbox', beats: BEATS, ...(edit === null ? {} : { edit }) } };
}

async function withDispatcher(run) {
	const entry = await loadTypeScriptModule('tests/unit/fixtures/grid-edit-ipc-entry.ts', {
		viteApiBase: 'https://tap-tempo-grid-dispatch.example.test'
	});
	const originalFetch = globalThis.fetch;
	const originalWindow = globalThis.window;
	const puts = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		const path = new URL(request.url).pathname;
		if (request.method === 'PUT' && path.endsWith(`/tracks/${SID}/grid-edit`)) {
			puts.push(JSON.parse(await request.text()));
			return new Response(
				JSON.stringify({
					stable_id: SID,
					source: 'rekordbox',
					offset_ms: 4,
					beat_shift: 1,
					modified_at: null
				}),
				{ status: 200, headers: { 'content-type': 'application/json' } }
			);
		}
		return new Response('{}', { status: 500, headers: { 'content-type': 'application/json' } });
	};
	globalThis.window = {};
	const uninstall = entry.installPerformanceBrowserIpc();
	const deck = entry.deckStates[3];
	const prior = {
		stable_id: deck.stable_id,
		load_generation: deck.load_generation,
		anlz: deck.anlz
	};
	try {
		Object.assign(deck, {
			stable_id: SID,
			load_generation: 7,
			anlz: anlz({ source: 'rekordbox', offset_ms: 4, beat_shift: 1 })
		});
		await run(entry, puts);
	} finally {
		Object.assign(deck, prior);
		uninstall();
		globalThis.fetch = originalFetch;
		globalThis.window = originalWindow;
	}
}

const bpmPress = { type: 'grid_edit', deck: 3, edit: { kind: 'bpm', bpm: 128, anchor_t: 12.5 } };

// requirement: GRIDEDIT-17010
test('[if] a preset owns controls [then] the tapped BPM grid write is refused and nothing is PUT [else stop]', async () => {
	await withDispatcher(async (entry, puts) => {
		const presetId = 'tap-grid-preset-lock';
		const prepared = entry.preparePerformancePresetTransaction(presetId, async () => {});
		try {
			await assert.rejects(
				entry.dispatchPerformanceCommand({ ...bpmPress, edit: { ...bpmPress.edit } }),
				/owns controls at .*command grid_edit rejected/
			);
			assert.deepEqual(puts, [], 'the refused tap wrote no grid');
		} finally {
			await prepared.catch(() => {});
			entry.abortPreparedPerformancePreset(presetId, 'test release');
		}
	});
});

test('[if] no preset owns controls [then] the tapped BPM is PUT with the edit offset and shift kept [else stop]', async () => {
	await withDispatcher(async (entry, puts) => {
		// The re-read after the write has no /anlz fixture; only the PUT is under test.
		await entry
			.dispatchPerformanceCommand({ ...bpmPress, edit: { ...bpmPress.edit } })
			.catch(() => {});
		assert.deepEqual(puts, [
			{ source: 'rekordbox', offset_ms: 4, beat_shift: 1, bpm: 128, anchor_t: 12.5 }
		]);
	});
});

test('grid_edit validates a bpm edit like any IPC input', async () => {
	const command = await loadTypeScriptModule('src/lib/rb/grid-edit-command.ts');
	assert.deepEqual(command.parseGridEditIntent({ kind: 'bpm', bpm: 128, anchor_t: 0 }), {
		kind: 'bpm',
		bpm: 128,
		anchor_t: 0
	});
	assert.throws(
		() => command.parseGridEditIntent({ kind: 'bpm', bpm: 0, anchor_t: 1 }),
		RangeError
	);
	assert.throws(
		() => command.parseGridEditIntent({ kind: 'bpm', bpm: Number.NaN, anchor_t: 1 }),
		RangeError
	);
	assert.throws(
		() => command.parseGridEditIntent({ kind: 'bpm', bpm: 128, anchor_t: -1 }),
		RangeError
	);
	assert.throws(() => command.parseGridEditIntent({ kind: 'bpm', bpm: 128 }), TypeError);
	assert.throws(
		() => command.parseGridEditIntent({ kind: 'bpm', bpm: 128, anchor_t: 1, offset_ms: 0 }),
		TypeError
	);
});

// Review on PR #17010: the bpm PUT replaces the whole stored edit, so a nudge
// still queued or running ahead of the tap must not be undone by the offset
// and shift the deck held when the tap was pressed.
test('a bpm write behind a nudge in the same busy run keeps that nudge, and an idle queue uses the pressed values', async () => {
	const queueMod = await loadTypeScriptModule('src/lib/rb/grid-edit-queue.ts');
	const calls = [];
	let releaseNudge;
	const nudgeHeld = new Promise((resolve) => (releaseNudge = resolve));
	let stored = { source: 'rekordbox', offset_ms: 4, beat_shift: 1 };
	const ports = {
		async nudge(_id, source, step) {
			calls.push(['nudge', step.offset_ms]);
			await nudgeHeld;
			stored = {
				source,
				offset_ms: stored.offset_ms + step.offset_ms,
				beat_shift: stored.beat_shift + step.beats
			};
			return stored;
		},
		async reset() {
			throw new Error('not used');
		},
		async undo() {
			throw new Error('not used');
		},
		async bpm(_id, source, edit) {
			calls.push(['bpm', edit]);
			stored = { source, offset_ms: edit.offset_ms, beat_shift: edit.beat_shift };
			return stored;
		},
		async refresh() {
			calls.push(['refresh']);
		}
	};
	const q = queueMod.createGridEditQueue(ports);
	// The deck still shows offset 4, shift 1 when the tap lands behind the nudge.
	const nudge = q.submit(SID, 'rekordbox', { kind: 'nudge', offset_ms: 2, beats: 1 });
	const tap = q.submit(SID, 'rekordbox', {
		kind: 'bpm',
		bpm: 128,
		anchor_t: 3,
		offset_ms: 4,
		beat_shift: 1
	});
	releaseNudge();
	await Promise.all([nudge, tap]);
	assert.deepEqual(calls, [
		['nudge', 2],
		['bpm', { offset_ms: 6, beat_shift: 2, bpm: 128, anchor_t: 3 }],
		['refresh']
	]);
	await q.idle(SID);
	// Control: once idle (the decks re-read), a tap uses the values it was pressed with.
	calls.length = 0;
	await q.submit(SID, 'rekordbox', {
		kind: 'bpm',
		bpm: 126,
		anchor_t: 1,
		offset_ms: 6,
		beat_shift: 2
	});
	assert.deepEqual(calls, [
		['bpm', { offset_ms: 6, beat_shift: 2, bpm: 126, anchor_t: 1 }],
		['refresh']
	]);
});
