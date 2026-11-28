import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

// The engine reads the page URL for ?extroute=; these tests run as a page with no query.
globalThis.location ??= { search: '' };

let ipc;
let pairing;
let registry;

before(async () => {
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	registry = await loadTypeScriptModule('src/lib/rb/view-registry.ts');
	pairing = await loadTypeScriptModule('tests/unit/fixtures/pairing-snapshot-entry.ts', {
		viteApiBase: 'https://pairing.example.test'
	});
});

test('queue scopes isolate deck loads and coordinate only sync-sensitive commands', () => {
	assert.deepEqual(ipc.PERFORMANCE_PRESET_COMMAND_SCOPES, [
		1,
		2,
		3,
		4,
		'persistence-1',
		'persistence-2',
		'persistence-3',
		'persistence-4',
		'sync',
		'headphone'
	]);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'load', deck: 1, stable_id: 'a' }),
		[1]
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'pitch_range', deck: 1, range: 10 }),
		[1]
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'quantize', deck: 2, enabled: false }),
		[2]
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'beat_loop', deck: 2, beats: 4 }),
		[2]
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({
			type: 'stem_mute',
			deck: 2,
			stem: 'instrumental',
			muted: true
		}),
		null
	);
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'beat_jump_size', deck: 2, beats: 16 }),
		null,
		'beat_jump_size is view state and must not wait on a deck scope'
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'seek', deck: 3, position_ms: 1000 }),
		[3, 'sync']
	);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'master', deck: 4 }), [4, 'sync']);
	// requirement: RBPERFORMANCE-13960
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'deck_move', from: 1, to: 4 }),
		[1, 4, 'sync']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({
			type: 'hot_cue_save',
			deck: 4,
			slot: 'A',
			in_ms: 1000,
			revision: 'etag'
		}),
		['persistence-4']
	);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'key_sync', deck: 4 }), [4, 'sync']);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'channel_cue', deck: 4, enabled: true }),
		[4]
	);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'headphone_outputs_refresh' }), [
		'headphone'
	]);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'headphone_output_acquire' }), [
		'headphone'
	]);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'headphone_output_select', device_id: 'usb' }),
		['headphone']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'headphone_master_select', device_id: 'speakers' }),
		['headphone']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'headphone_booth_select', device_id: 'booth-usb' }),
		['headphone']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'headphone_input_select', device_id: 'mic' }),
		['headphone']
	);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'output_mode', mode: 'practice' }), [
		'headphone'
	]);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'output_mode', mode: 'two_outputs' }),
		['headphone']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'output_mode', mode: 'split_cable' }),
		['headphone']
	);
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'head_delay_ms', value: 40 }), [
		'headphone'
	]);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({
			type: 'analysis_source',
			feature: 'beatgrid',
			source: 'own'
		}),
		[1, 2, 3, 4, 'sync']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'key_nudge', deck: 4, semitones: -1 }),
		[4, 'sync']
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'slip', deck: 4, enabled: true }),
		[4]
	);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'trim', deck: 2, value: 0.7 }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'filter', deck: 2, value: 0.7 }), null);
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'stem_gain', deck: 2, stem: 'vocal', value: 0.7 }),
		null
	);
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'stem_eq_mode', deck: 2, enabled: true }),
		null
	);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'crossfader', value: 0.3 }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'pairing_snapshot_open' }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'track_info_toggle' }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'track_info_open', deck: 2 }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'track_info_close' }), null);
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'track_info_open', stable_id: 'x' }),
		null
	);
	assert.equal(
		ipc.performanceCommandQueueScopes({
			type: 'pairing_snapshot_remove_eq_adjuster',
			deck: 1,
			band: 'low'
		}),
		null
	);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'auto_play_two_track' }), null);
});

test('a stale internal roll generation is skipped inside the deck queue', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	const deck = pairing.deckStates[1];
	try {
		const currentGeneration = deck.load_generation;
		const before = pairing.queryPerformanceState().decks[1];
		await pairing.dispatchPerformanceCommand(
			{ type: 'roll', deck: 1, beats: null },
			undefined,
			'app-command',
			undefined,
			{ if_load_generation: currentGeneration + 1 }
		);
		const after = pairing.queryPerformanceState().decks[1];
		assert.deepEqual(after.roll_stack, before.roll_stack);
		assert.equal(pairing.performanceCommandStatus.queued, 0);
		assert.equal(pairing.performanceCommandStatus.active, 0);
		assert.equal(pairing.performanceCommandStatus.last_error, null);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('a roll captured before reload is skipped when the reload wins before execution', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	const deck = pairing.deckStates[1];
	const originalGeneration = deck.load_generation;
	try {
		const before = pairing.queryPerformanceState().decks[1];
		const queued = pairing.dispatchPerformanceCommand(
			{ type: 'roll', deck: 1, beats: 1 },
			undefined,
			'app-command',
			undefined,
			{ if_load_generation: originalGeneration }
		);
		deck.load_generation = originalGeneration + 1;
		await queued;
		assert.deepEqual(pairing.queryPerformanceState().decks[1].roll_stack, before.roll_stack);
	} finally {
		deck.load_generation = originalGeneration;
		uninstall();
		delete globalThis.window;
	}
});

test('load suppressCommandErrorToast parses through parsePerformanceCommandForTest', () => {
	const cmd = ipc.parsePerformanceCommandForTest({
		type: 'load',
		deck: 1,
		stable_id: 'track-a',
		suppressCommandErrorToast: true
	});
	assert.deepEqual(cmd, {
		type: 'load',
		deck: 1,
		stable_id: 'track-a',
		suppressCommandErrorToast: true
	});
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'load',
				deck: 1,
				stable_id: 'track-a',
				extra: true
			}),
		/unexpected fields/
	);
});

test('web audio browser load without stems passes undefined stems through to engine.load', async () => {
	const src = await readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	assert.match(
		src,
		/await engine\.load\(command\.deck, command\.stable_id, \{[\s\S]*stems: command\.stems,/
	);
	assert.doesNotMatch(src, /stems: command\.stems \?\? false/);
});

test('virtual edit load parses a complete bounded window and rejects partial windows', () => {
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({
			type: 'load',
			deck: 2,
			stable_id: 'source-a',
			edit_id: 'edit-a',
			in_ms: 1_000,
			out_ms: 9_000
		}),
		{
			type: 'load',
			deck: 2,
			stable_id: 'source-a',
			edit_id: 'edit-a',
			in_ms: 1_000,
			out_ms: 9_000
		}
	);
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'load',
				deck: 2,
				stable_id: 'source-a',
				in_ms: 1_000
			}),
		/edit window/
	);
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'load',
				deck: 2,
				stable_id: 'source-a',
				in_ms: 9_000,
				out_ms: 9_000
			}),
		/edit window/
	);
});

test('pairing snapshot freezes deck state, removes only real adjustments, and saves only the selected pair', async () => {
	const originalFetch = globalThis.fetch;
	const requests = [];
	globalThis.fetch = async (request) => {
		const body = JSON.parse(await request.clone().text());
		requests.push(body);
		return new Response(
			JSON.stringify({
				pairing_id: 'pairing-1',
				...body,
				direction: '->',
				source: 'manual',
				notes: null,
				created_at: '2026-09-05T00:00:00.000000Z',
				updated_at: '2026-09-05T00:00:00.000000Z'
			}),
			{ status: 201, headers: { 'content-type': 'application/json' } }
		);
	};
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		pairing.uiPrefs.beat_sync_max = false;
		for (const deckId of [1, 2, 3, 4]) {
			const deck = pairing.deckStates[deckId];
			deck.stable_id = deckId <= 3 ? `track-${deckId}` : null;
			deck.title = deckId <= 3 ? `Track ${deckId}` : null;
			deck.position_ms = deckId * 1000;
			deck.anlz = null;
			Object.assign(pairing.mixerState.channels[deckId], {
				eq_low: 0.2,
				eq_mid: 0.5,
				eq_high: 0.8
			});
		}
		await pairing.dispatchPerformanceCommand({ type: 'pairing_snapshot_open' });
		pairing.deckStates[1].position_ms = 99999;
		pairing.mixerState.channels[1].eq_low = 0.9;
		await pairing.dispatchPerformanceCommand({
			type: 'pairing_snapshot_remove_eq_adjuster',
			deck: 1,
			band: 'low'
		});
		await assert.rejects(
			pairing.dispatchPerformanceCommand({
				type: 'pairing_snapshot_remove_eq_adjuster',
				deck: 1,
				band: 'mid'
			}),
			/has no mid EQ adjustment/
		);
		await pairing.dispatchPerformanceCommand({
			type: 'pairing_snapshot_save',
			from_deck: 1,
			to_deck: 3
		});
		const snapshot = pairing.queryPerformanceState().pairing_snapshot;
		assert.equal(snapshot.decks[0].position_ms, 1000);
		assert.deepEqual(snapshot.decks[0].eq_adjusts, [{ band: 'high', value: 0.8 }]);
		assert.deepEqual(
			requests[0].snapshot.decks.map((deck) => deck.deck_id),
			[1, 3]
		);
	} finally {
		uninstall();
		globalThis.fetch = originalFetch;
		delete globalThis.window;
	}
});

test('LIBUX-02 (#2166): the library panel chevron is driven through the performance dispatcher and reported by the query', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		assert.equal(pairing.queryPerformanceState().library_panels.collapsed, false);
		await pairing.dispatchPerformanceCommand({ type: 'library_panels_toggle' });
		assert.equal(pairing.queryPerformanceState().library_panels.collapsed, true);
		assert.equal(pairing.isLibraryPanelsCollapsed(), true);
		await pairing.dispatchPerformanceCommand({ type: 'library_panels_toggle' });
		assert.equal(pairing.queryPerformanceState().library_panels.collapsed, false);
		await pairing.dispatchPerformanceCommand({ type: 'library_panels_toggle', collapsed: true });
		await pairing.dispatchPerformanceCommand({ type: 'library_panels_toggle', collapsed: true });
		assert.equal(pairing.queryPerformanceState().library_panels.collapsed, true);

		pairing.noteVisibleLibraryRowCount(5, 'x');
		assert.equal(pairing.isLibraryPanelsCollapsed(), true);
		await pairing.dispatchPerformanceCommand({ type: 'library_panels_toggle', collapsed: false });
		pairing.noteVisibleLibraryRowCount(14, 'x');
		pairing.noteVisibleLibraryRowCount(5, 'x');
		assert.equal(pairing.isLibraryPanelsCollapsed(), false);

		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'library_panels_toggle', collapsed: 'yes' }),
			/boolean/
		);
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'library_panels_toggle', panel: 'next' }),
			/unexpected fields/
		);
		assert.equal(ipc.performanceCommandQueueScopes({ type: 'library_panels_toggle' }), null);

		const browser = readFrontendSource('src/lib/components/rb/BrowserPanel.svelte');
		assert.match(
			browser,
			/runPerformanceCommandFromUi\(\{[\s\S]*?type: 'library_panels_toggle'/
		);
		assert.doesNotMatch(browser, /onclick=\{\(\) => toggleLibraryPanels\(\)\}/);
	} finally {
		pairing.setLibraryPanelsCollapsed(false);
		uninstall();
		delete globalThis.window;
	}
});

test('MIDI-13228: deck pair select runs through the dispatcher and the query reports the selection', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		assert.deepEqual(
			ipc.parsePerformanceCommandForTest({ type: 'mixer_deck_pair_select', pair: '2-4' }),
			{ type: 'mixer_deck_pair_select', pair: '2-4' }
		);
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'mixer_deck_pair_select', pair: '1-2' }),
			/1-3 or 2-4/
		);
		assert.throws(
			() =>
				ipc.parsePerformanceCommandForTest({ type: 'mixer_deck_pair_select', pair: '1-3', deck: 2 }),
			/not in pair 1-3/
		);
		assert.equal(
			ipc.performanceCommandQueueScopes({ type: 'mixer_deck_pair_select', pair: '1-3' }),
			null
		);

		await pairing.dispatchPerformanceCommand({ type: 'mixer_deck_pair_select', pair: '1-3', deck: 1 });
		await pairing.dispatchPerformanceCommand({ type: 'mixer_deck_pair_select', pair: '2-4', deck: 2 });
		assert.deepEqual(pairing.queryPerformanceState().mixer_selection, {
			selected: [1, 2],
			clicked_deck: null
		});
		await pairing.dispatchPerformanceCommand({ type: 'mixer_deck_pair_select', pair: '1-3' });
		assert.deepEqual(pairing.queryPerformanceState().mixer_selection.selected, [2, 3]);

		const glue = readFrontendSource('src/lib/rb/midi/action-glue.svelte.ts');
		assert.match(glue, /dispatchPerformanceCommand\(\s*action\.deck === undefined\s*\? \{ type: 'mixer_deck_pair_select'/);
		assert.doesNotMatch(glue, /midiSelectDeckPair/);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// Issue #13403: the UI path and the combined query agree even when the legacy per-panel prefs disagree.
test('LIBUX-02 (#13403): UI toggle and query report the combined state, not the legacy per-panel prefs', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	const priorNext = pairing.uiPrefs.next_panel_collapsed;
	const priorRecommended = pairing.uiPrefs.recommended_panel_collapsed;
	try {
		pairing.setLibraryPanelsCollapsed(false);
		const shown = await pairing.runPerformanceCommandFromUi({
			type: 'library_panels_toggle',
			collapsed: true
		});
		assert.equal(shown.ok, true);
		assert.equal(pairing.isLibraryPanelsCollapsed(), true);
		assert.equal(pairing.queryPerformanceState().library_panels.collapsed, true);

		// Legacy prefs say both panels are open while the combined strip is collapsed.
		await pairing.dispatchPerformanceCommand({ type: 'library_panels', panel: 'next', collapsed: false });
		await pairing.dispatchPerformanceCommand({
			type: 'library_panels',
			panel: 'recommended',
			collapsed: false
		});
		let snapshot = pairing.queryPerformanceState().library_panels;
		assert.deepEqual(snapshot, {
			collapsed: true,
			next_collapsed: false,
			recommended_collapsed: false,
			single_column: false,
			split_column: false,
			mytag_pane: false
		});

		// The reverse disagreement: legacy prefs collapsed, combined strip flipped open by the UI.
		await pairing.dispatchPerformanceCommand({ type: 'library_panels', panel: 'next', collapsed: true });
		await pairing.dispatchPerformanceCommand({
			type: 'library_panels',
			panel: 'recommended',
			collapsed: true
		});
		assert.equal(pairing.isLibraryPanelsCollapsed(), true, 'legacy prefs never move the strip');
		const flipped = await pairing.runPerformanceCommandFromUi({ type: 'library_panels_toggle' });
		assert.equal(flipped.ok, true);
		snapshot = pairing.queryPerformanceState().library_panels;
		assert.deepEqual(snapshot, {
			collapsed: false,
			next_collapsed: true,
			recommended_collapsed: true,
			single_column: false,
			split_column: false,
			mytag_pane: false
		});
		assert.equal(snapshot.collapsed, pairing.isLibraryPanelsCollapsed());
	} finally {
		pairing.setLibraryPanelsCollapsed(false);
		pairing.uiPrefs.next_panel_collapsed = priorNext;
		pairing.uiPrefs.recommended_panel_collapsed = priorRecommended;
		uninstall();
		delete globalThis.window;
	}
});

test('TOPVIEW-05: the (i) overlay opens and closes through the dispatcher and the query reports it (Codex P1 4300879440)', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		for (const deckId of [1, 2, 3, 4]) pairing.deckStates[deckId].stable_id = null;
		await assert.rejects(
			pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' }),
			/no deck holds a track/
		);
		assert.deepEqual(pairing.queryPerformanceState().track_info, {
			open: false,
			deck: null,
			stable_id: null
		});

		pairing.deckStates[1].stable_id = 'track-a';
		await pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' });
		assert.deepEqual(pairing.queryPerformanceState().track_info, {
			open: true,
			deck: 1,
			stable_id: 'track-a'
		});
		await pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' });
		assert.equal(
			pairing.queryPerformanceState().track_info.open,
			false,
			'a second toggle closes it'
		);

		await pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' });
		pairing.deckStates[1].stable_id = 'track-b';
		assert.equal(
			pairing.queryPerformanceState().track_info.open,
			false,
			"the record opened for track-a is not reported open on the deck's new track"
		);
		await pairing.dispatchPerformanceCommand({ type: 'track_info_close' });
		// Control: once closed, a toggle opens for the deck's current track.
		await pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' });
		assert.deepEqual(pairing.queryPerformanceState().track_info, {
			open: true,
			deck: 1,
			stable_id: 'track-b'
		});
		await pairing.dispatchPerformanceCommand({ type: 'track_info_close' });
		assert.equal(pairing.queryPerformanceState().track_info.open, false);
	} finally {
		pairing.deckStates[1].stable_id = null;
		uninstall();
		delete globalThis.window;
	}
});

test(
	'#9448 track_info_open: deck-targeted record open (Codex P1 PRRT_kwDOSEvNd860v-hu)',
	async () => {
		globalThis.window = {};
		const uninstall = pairing.installPerformanceBrowserIpc();
		try {
			for (const deckId of [1, 2, 3, 4]) pairing.deckStates[deckId].stable_id = null;
			await assert.rejects(
				pairing.dispatchPerformanceCommand({ type: 'track_info_open', deck: 2 }),
				/CH2 holds no track/
			);
			pairing.deckStates[1].stable_id = 'track-a';
			pairing.deckStates[2].stable_id = 'track-b';
			await pairing.dispatchPerformanceCommand({ type: 'track_info_open', deck: 1 });
			assert.deepEqual(pairing.queryPerformanceState().track_info, {
				open: true,
				deck: 1,
				stable_id: 'track-a'
			});
			await pairing.dispatchPerformanceCommand({ type: 'track_info_open', deck: 2 });
			assert.deepEqual(pairing.queryPerformanceState().track_info, {
				open: true,
				deck: 2,
				stable_id: 'track-b'
			});
			await pairing.dispatchPerformanceCommand({ type: 'track_info_open', deck: 2 });
			assert.deepEqual(pairing.queryPerformanceState().track_info, {
				open: true,
				deck: 2,
				stable_id: 'track-b'
			});
			await pairing.dispatchPerformanceCommand({ type: 'track_info_close' });
			await pairing.dispatchPerformanceCommand({ type: 'track_info_toggle' });
			assert.deepEqual(pairing.queryPerformanceState().track_info, {
				open: true,
				deck: 2,
				stable_id: 'track-b'
			});
			assert.throws(() => ipc.parsePerformanceCommandForTest({ type: 'track_info_open' }), /deck must be one of/);
			assert.throws(
				() => ipc.parsePerformanceCommandForTest({ type: 'track_info_open', deck: 2, extra: 1 }),
				/unexpected fields/
			);
		} finally {
			for (const deckId of [1, 2, 3, 4]) pairing.deckStates[deckId].stable_id = null;
			await pairing.dispatchPerformanceCommand({ type: 'track_info_close' }).catch(() => {});
			uninstall();
			delete globalThis.window;
		}
	}
);

test('track_info_open opens a browser-row record with deck null (issue #9451, PRRT_kwDOSEvNd860wEnM)', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		await pairing.dispatchPerformanceCommand({ type: 'track_info_open', stable_id: 'row-x' });
		// deckId null: library/context-menu open is not tied to a loaded deck.
		assert.deepEqual(pairing.queryPerformanceState().track_info, {
			open: true,
			deck: null,
			stable_id: 'row-x'
		});
		await pairing.dispatchPerformanceCommand({ type: 'track_info_close' });
		assert.deepEqual(pairing.queryPerformanceState().track_info, {
			open: false,
			deck: null,
			stable_id: null
		});
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'track_info_open', stable_id: '' }),
			/stable_id must be a non-empty string/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('pairing snapshot falls back to time units when a deck has no beat to stamp', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		pairing.uiPrefs.beat_sync_max = true;
		for (const deckId of [1, 2, 3, 4]) {
			pairing.deckStates[deckId].stable_id = null;
			pairing.deckStates[deckId].anlz = null;
		}
		pairing.deckStates[1].stable_id = 'track-no-grid';
		pairing.deckStates[1].title = 'No Grid';
		pairing.deckStates[1].position_ms = 500;
		pairing.deckStates[1].anlz = { beatgrid: { beats: [] } };
		// Deck 2 HAS a grid but sits before its first beat, as a fresh load does.
		pairing.deckStates[2].stable_id = 'track-at-zero';
		pairing.deckStates[2].title = 'At Zero';
		pairing.deckStates[2].position_ms = 0;
		pairing.deckStates[2].anlz = { beatgrid: { beats: [{ n: 1, bpm: 128, t: 0.135 }] } };
		await pairing.dispatchPerformanceCommand({ type: 'pairing_snapshot_open' });
		const snapshot = pairing.queryPerformanceState().pairing_snapshot;
		assert.equal(snapshot.beat_sync_max, false);
		assert.deepEqual(
			snapshot.decks.map((deck) => [deck.deck_id, deck.timestamp.unit, deck.timestamp.value]),
			[
				[1, 'time', 500],
				[2, 'time', 0]
			]
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('pairing snapshot captures a beat for decks parked in the lead-in before their first beat (Mac check, PR #4014)', async () => {
	// A freshly loaded deck sits at 0:00 and its first grid beat is a few ms
	// in, so "the last beat at or before the playhead" used to be nothing and
	// Create pairing failed with "CH1 has no beatgrid timestamp".
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		pairing.uiPrefs.beat_sync_max = true;
		for (const deckId of [1, 2, 3, 4]) {
			const deck = pairing.deckStates[deckId];
			deck.stable_id = deckId <= 2 ? `track-lead-in-${deckId}` : null;
			deck.title = deckId <= 2 ? `Lead-in ${deckId}` : null;
			deck.position_ms = deckId === 1 ? 0 : 1000;
			deck.anlz =
				deckId <= 2
					? {
							beatgrid: {
								beats: [
									{ n: 1, bpm: 120, t: 0.05 },
									{ n: 2, bpm: 120, t: 0.55 },
									{ n: 3, bpm: 120, t: 1.05 }
								]
							}
						}
					: null;
		}
		await pairing.dispatchPerformanceCommand({ type: 'pairing_snapshot_open' });
		const decks = pairing.queryPerformanceState().pairing_snapshot.decks;
		assert.deepEqual(
			decks.map((deck) => [deck.deck_id, deck.timestamp]),
			[
				[1, { unit: 'beats', value: 4 }],
				[2, { unit: 'beats', value: 2 }]
			]
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('a beatgrid-landed resync claims only its own deck, and widening never makes that claim wait on the wide work', () => {
	// PARITY-09 / PR #765 P1 ("Route deferred resync through the scoped
	// scheduler") + three further BLOCKING findings on the fix itself ("Claim
	// follower scopes during the deferred resync", then r3913350814, then
	// r3913492572, then r3913693383): audio-engine.svelte.ts's deferred
	// beatgrid upgrade fires its resync from a continuation that runs well
	// after the load() command already released its own [deck] scope. That
	// callback cannot import _commandScheduler directly (this module already
	// imports audio-engine.svelte.ts, so the reverse import would be cycle #2
	// against frontend.import_cycles' floor of 1) - so the engine calls back
	// into a runner installed here, and that runner must be the SAME
	// scheduler every other performance command uses, not a bypass.
	//
	// r3913693383 P1 BLOCKING "keep narrow settlements off unrelated deck
	// tails": an earlier design reserved [_deck] plus every other deck and
	// 'sync' up front on EVERY settlement, even the common narrow one that
	// never touches them - rejected as an unacceptable latency/independence
	// cost. This claim must reserve [_deck] ALONE.
	//
	// r3913492572 P1 BLOCKING "no acquisition that can observe a successor
	// registered in between": claiming [_deck] alone, then LATER claiming the
	// wide scopes from a nested call AWAITED by this claim, can deadlock - a
	// successor submitted in between that shares [_deck] depends on this
	// claim, and this claim depending on the wide work too (once the
	// successor has taken a wide scope first) closes a cycle. The fix is
	// that `widen`'s wide claim must never be awaited or returned by this
	// claim's own body - fired and left detached, this claim's own tail
	// resolves independent of the wide work, breaking the only edge that
	// could close the cycle.
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	const start = source.indexOf('installScopedSyncRunner((_deck, run) => {');
	assert.ok(
		start > 0,
		'installScopedSyncRunner call not found - this test is reading the wrong file'
	);
	const end = source.indexOf('\nlet _commandGeneration', start);
	assert.ok(end > start, 'end of installScopedSyncRunner call not found');
	const body = source.slice(start, end);
	assert.match(
		body,
		/_commandScheduler\s*\n?\s*\.run\(\[_deck\],/,
		'installScopedSyncRunner must claim ONLY [_deck] up front - reserving the wide scopes too, ' +
			'even for a settlement that turns out narrow, reopens the r3913693383 finding'
	);
	assert.doesNotMatch(
		body,
		/\breserve\(/,
		'installScopedSyncRunner must not call the removed reserve() primitive'
	);
	const widenStart = body.indexOf('const widen: WidenScope = (work) => {');
	assert.ok(widenStart > 0, 'widen closure not found');
	const runCallStart = body.indexOf('.run([_deck],');
	assert.ok(
		runCallStart > widenStart,
		'widen must be defined BEFORE the [_deck] claim so it can be passed in, never awaited by it'
	);
	const widenBody = body.slice(widenStart, runCallStart);
	assert.match(
		widenBody,
		/_commandScheduler\.run\(\[\.\.\.DECK_IDS, 'sync'\],/,
		"widen must fire a SEPARATE top-level claim for every deck (INCLUDING [_deck] itself, r3914267990) plus 'sync' - " +
			'excluding [_deck] leaves a gap, the instant this claim releases it, where a fresh command on the same deck ' +
			'can race the still in-flight wide reconciliation'
	);
	assert.match(
		widenBody,
		/await work\(\)/,
		'the wide claim must still actually run the caller-supplied work, even once wrapped in its own ' +
			'queued/active bookkeeping (discussion_r3914921214)'
	);
	const outerClaimBody = body.slice(runCallStart);
	assert.doesNotMatch(
		outerClaimBody,
		/await widen\(/,
		"the [_deck] claim's own body must never await widen(...) - doing so reopens the r3913492572 deadlock"
	);
});

test('the deferred resync is counted in performanceCommandStatus while it holds the scheduler, not invisible to it', () => {
	// P1 raised on re-review, Tue 2 Sep 2026: every OTHER caller of
	// _commandScheduler.run (_enqueuePresetPhase, the regular command
	// dispatcher) bumps queued/active/deck_pending around the call so
	// startPerformancePresetTransaction's `state.command_pending ||
	// state.command_queued !== 0` readiness check can see in-flight work. The
	// installScopedSyncRunner callback claims the SAME scheduler scope but,
	// before this fix, was a bare pass-through with none of that bookkeeping -
	// so a preset transaction could observe command_pending === false and
	// publish 'ready' while this resync was still queued or running behind
	// it, letting it silently alter transport schedules after the preset
	// claimed to be settled. Bookkeeping now bumps [_deck] around the outer
	// claim and, separately, every deck (including [_deck] again, r3914267990:
	// the widen closure's own claim now covers [_deck] too, so its pending
	// count must stay elevated across the same span) around the widen closure -
	// never an unconditional DECK_IDS sweep for the OUTER claim, which would
	// count a narrow-scope resync against decks it never actually claimed.
	//
	// discussion_r3914921214 (P1 BLOCKING, further re-review): the widen
	// closure bumped deck_pending for the wide phase but never queued/active,
	// so queryPerformanceState()'s AGGREGATE command_pending (active > 0 ||
	// queued > 0) stayed false the entire time the wide reconciliation was
	// queued or running - only the PER-DECK command_pending (deck_pending >
	// 0) saw it. A preset transaction's readiness check reads the aggregate
	// field, so it could still publish 'ready' while the wide phase ran. The
	// wide phase now gets its own queued-to-active transition, mirroring the
	// outer [_deck] claim's, so the aggregate field sees it too.
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	const start = source.indexOf('installScopedSyncRunner((_deck, run) => {');
	assert.ok(
		start > 0,
		'installScopedSyncRunner call not found - this test is reading the wrong file'
	);
	const end = source.indexOf('\nlet _commandGeneration', start);
	const body = source.slice(start, end);
	for (const bump of [
		'performanceCommandStatus.queued += 1',
		'performanceCommandStatus.deck_pending[_deck] += 1',
		'performanceCommandStatus.active += 1',
		'performanceCommandStatus.active -= 1',
		'performanceCommandStatus.deck_pending[_deck] -= 1',
		'for (const deck of DECK_IDS) performanceCommandStatus.deck_pending[deck] += 1',
		'for (const deck of DECK_IDS) performanceCommandStatus.deck_pending[deck] -= 1'
	]) {
		assert.ok(
			body.includes(bump),
			`installScopedSyncRunner's callback must include "${bump}" - otherwise the ` +
				'deferred resync is invisible to command_pending/command_queued while it ' +
				'holds the scheduler scope, or counts against decks it never actually claimed'
		);
	}
	const widenStart = body.indexOf('const widen: WidenScope = (work) => {');
	assert.ok(widenStart > 0, 'widen closure not found');
	const widenBody = body.slice(widenStart, body.indexOf('.run([_deck],'));
	assert.ok(
		widenBody.includes('performanceCommandStatus.queued += 1'),
		"widen's own wide claim must bump queued when it is scheduled, not just deck_pending - " +
			"otherwise queryPerformanceState()'s aggregate command_pending (active > 0 || queued > 0) " +
			'never sees the wide phase, even though the per-deck field does (discussion_r3914921214)'
	);
	assert.ok(
		widenBody.includes('performanceCommandStatus.active += 1') &&
			widenBody.includes('performanceCommandStatus.active -= 1'),
		"widen's own wide claim must transition queued -> active once its work actually starts, " +
			'mirroring the outer [_deck] claim (discussion_r3914921214)'
	);
});

test('startPerformancePresetTransaction and stopPerformancePresetTransaction poll for the queue to drain before their readiness check', () => {
	// discussion_r3919212909 (P1 BLOCKING): a settlement's narrow [_deck] claim
	// can detach (its own command() resolves) before widen() has even been
	// called, so the wide claim only registers itself in the scheduler's tail
	// map at that later point. If a preset START/STOP claim is submitted in
	// between, it already took over the tail map for every scope the wide
	// claim needs, so the wide claim ends up waiting on the PRESET's tail
	// while the preset itself only ever waited on the narrow claim. The
	// preset's own claim releases its tail (letting the wide claim start)
	// BEFORE _enqueuePresetPhase's await in startPerformancePresetTransaction/
	// stopPerformancePresetTransaction returns, so a single synchronous
	// idleness check right after it reads the wide claim as still
	// queued/active EVERY time this ordering occurs - not a rare race, a
	// guaranteed one, since the very fix that made the wide claim visible to
	// command_pending/command_queued (r3914921214, the test above) is what
	// turned this into a hard, deterministic throw instead of a silent miss.
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	const pollFnStart = source.indexOf('async function _pollUntilSettled(');
	assert.ok(pollFnStart > 0, '_pollUntilSettled not found - this test is reading the wrong file');
	const pollFnEnd = source.indexOf('\nasync function _awaitCommandQueueIdle', pollFnStart);
	assert.ok(
		pollFnEnd > pollFnStart,
		'_awaitCommandQueueIdle marker not found after _pollUntilSettled'
	);
	const pollFnBody = source.slice(pollFnStart, pollFnEnd);
	assert.ok(
		pollFnBody.includes('setTimeout') &&
			pollFnBody.includes('requestAnimationFrame') &&
			pollFnBody.includes('Promise.race'),
		'the shared preset settle poll must race a timer-backed deadline against each requestAnimationFrame wait ' +
			'(discussion_r3919293437 P2 BLOCKING) - a bound checked only before awaiting rAF never actually ' +
			'expires on a hidden/backgrounded tab, since Chromium can suspend rAF callbacks indefinitely while ' +
			'setTimeout keeps firing, so a plain rAF-only poll can leave a preset transaction, including ' +
			'unmount stop cleanup, pending forever even after the command queue has drained'
	);
	const idleFnStart = source.indexOf('async function _awaitCommandQueueIdle(');
	assert.ok(
		idleFnStart > 0,
		'_awaitCommandQueueIdle not found - this test is reading the wrong file'
	);
	const idleFnBody = source.slice(idleFnStart, source.indexOf('\n/**', idleFnStart));
	assert.ok(
		idleFnBody.includes('!state.command_pending && state.command_queued === 0'),
		'_awaitCommandQueueIdle must poll queryPerformanceState() itself, not a snapshot taken once before the loop'
	);
	for (const [name, marker] of [
		[
			'startPerformancePresetTransaction',
			'export async function startPerformancePresetTransaction<T>('
		],
		[
			'stopPerformancePresetTransaction',
			'export async function stopPerformancePresetTransaction<T>('
		]
	]) {
		const fnStart = source.indexOf(marker);
		assert.ok(fnStart > 0, `${name} not found - this test is reading the wrong file`);
		const fnEnd = source.indexOf('\nexport', fnStart + 1);
		const fnBody = source.slice(fnStart, fnEnd);
		const enqueueIndex = fnBody.indexOf('await _enqueuePresetPhase(id, work)');
		const idleIndex = fnBody.indexOf('await _awaitCommandQueueIdle()');
		const checkIndex = fnBody.indexOf('_assertPresetSettled(id,');
		assert.ok(enqueueIndex > 0, `${name} must call _enqueuePresetPhase`);
		assert.ok(
			idleIndex > enqueueIndex && idleIndex < checkIndex,
			`${name} must await _awaitCommandQueueIdle() AFTER _enqueuePresetPhase resolves and BEFORE the ` +
				'readiness check, so a wide claim that only just became visible to command_pending/' +
				'command_queued gets a real chance to drain instead of failing the check on its first, ' +
				'guaranteed-non-idle read'
		);
	}
});

test('a preset publishes ready only once every deck has presented its desired schedule revision', () => {
	// discussion_r3919293425 (P1 BLOCKING): draining the command queue is not the
	// same guarantee as reaching the audio output. A settlement whose narrow
	// [_deck] claim preceded START, but which only registered its WIDE claim
	// after START had claimed every scope, sits BEHIND the preset in the tail
	// map - so it runs after startPerformancePreset already finished its own
	// waitForPerformancePresetPresented, and its cross-deck phase-lock can
	// acknowledge a fresh schedule revision on any deck it touches. Waiting for
	// the queue makes that reconciliation FINISH; it does not make its revision
	// audible. AGENTS.md's preset contract is explicit that ready comes only
	// "after all decks are audible with matching desired/presented revisions and
	// an idle command queue", and the revision half was never rechecked here.
	//
	// Restoring the settlement's queue POSITION instead would mean claiming the
	// wide scopes up front, at submission time - the design r3913693383 already
	// rejected as an unacceptable latency and independence cost, and the exact
	// opposite of what r3919411682 asks for. So the fix is the postcondition.
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	const assertStart = source.indexOf('function _assertPresetSettled(');
	assert.ok(
		assertStart > 0,
		'_assertPresetSettled not found - this test is reading the wrong file'
	);
	const assertBody = source.slice(
		assertStart,
		source.indexOf('\nfunction _recordPresetFailure', assertStart)
	);
	assert.ok(
		assertBody.includes('state.command_pending || state.command_queued !== 0'),
		'the readiness assertion must still reject a non-idle command queue'
	);
	assert.ok(
		assertBody.includes('performanceDecksAwaitingPresentation(state)'),
		'the readiness assertion must ALSO reject a deck whose desired schedule revision has not been presented'
	);
	for (const [name, marker] of [
		[
			'startPerformancePresetTransaction',
			'export async function startPerformancePresetTransaction<T>('
		],
		[
			'stopPerformancePresetTransaction',
			'export async function stopPerformancePresetTransaction<T>('
		]
	]) {
		const fnStart = source.indexOf(marker);
		const fnBody = source.slice(fnStart, source.indexOf('\nexport', fnStart + 1));
		const idleIndex = fnBody.indexOf('await _awaitCommandQueueIdle()');
		const presentedIndex = fnBody.indexOf('await _awaitPresentedScheduleRevisions()');
		const assertIndex = fnBody.indexOf('_assertPresetSettled(id,');
		const releaseIndex = fnBody.indexOf('_releasePreset(id,');
		assert.ok(
			presentedIndex > idleIndex && assertIndex > presentedIndex && releaseIndex > assertIndex,
			`${name} must drain the queue, then wait for every deck's desired revision to be presented, ` +
				'then assert both, and only then publish the lifecycle phase - asserting without waiting ' +
				'would throw on a reconciliation that is merely still in flight'
		);
	}
});

test('a preset settle failure raised after the work returned still mutes and stops the decks', () => {
	// discussion_r3919692501 (P1 BLOCKING): the two settle waits above run
	// AFTER _enqueuePresetPhase resolves, and they have to - holding the
	// all-scope claim while waiting for the widened reconciliation that needs
	// those very scopes is the r3913492572 deadlock. But that also puts them
	// outside startPerformancePreset's own rollback boundary, which closed when
	// it returned with playback already unmuted. A timeout therefore threw with
	// four decks audible, and the route's _start catch only records routeError.
	// So the transaction re-creates the boundary itself.
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	const compStart = source.indexOf('async function _compensateLateSettlement(');
	assert.ok(
		compStart > 0,
		'_compensateLateSettlement not found - this test is reading the wrong file'
	);
	const compBody = source.slice(
		compStart,
		source.indexOf('\nfunction _recordPresetFailure', compStart)
	);
	const muteIndex = compBody.indexOf('engine.setMaster(MUTED_MASTER_VOLUME)');
	const stopIndex = compBody.indexOf('await _enqueuePresetPhase(id, compensate)');
	assert.ok(muteIndex > 0, 'the compensation must hard-mute the master output');
	assert.ok(
		stopIndex > muteIndex,
		'the hard mute must be taken BEFORE the reverse-order stop is enqueued - the stop queues behind the ' +
			'very work that just failed to settle, so muting after it would keep the decks audible for exactly ' +
			'as long as the failure lasts (same ordering createFailClosedPerformanceTeardown uses)'
	);
	assert.ok(
		compBody.includes('_recordPresetFailure(id, failure)') && compBody.includes('throw failure'),
		'the settle failure must still be recorded and propagated - compensating must not swallow it'
	);
	assert.ok(
		compBody.includes('new AggregateError('),
		'a rollback that itself fails must be reported alongside the settle failure, not instead of it'
	);
	for (const [name, marker, phase] of [
		[
			'startPerformancePresetTransaction',
			'export async function startPerformancePresetTransaction<T>(',
			'ready'
		],
		[
			'stopPerformancePresetTransaction',
			'export async function stopPerformancePresetTransaction<T>(',
			'idle'
		]
	]) {
		const fnStart = source.indexOf(marker);
		const fnBody = source.slice(fnStart, source.indexOf('\nexport', fnStart + 1));
		assert.ok(
			fnBody.includes(
				'compensate: (driver: PerformancePresetTransactionDriver) => Promise<unknown>'
			),
			`${name} must take the caller's compensating action - only the caller knows the preset's deck order`
		);
		const catchIndex = fnBody.indexOf(
			'await _compensateLateSettlement(id, settleError, compensate)'
		);
		const releaseIndex = fnBody.indexOf(`_releasePreset(id, '${phase}', null)`);
		assert.ok(
			catchIndex > 0,
			`${name} must route a settle failure through _compensateLateSettlement, not let it escape to the ` +
				'route with the decks left as they were'
		);
		assert.ok(
			releaseIndex > catchIndex,
			`${name} must only publish '${phase}' after the settle block has passed`
		);
		assert.ok(
			fnBody.indexOf('await _awaitCommandQueueIdle()') >
				fnBody.indexOf('_enqueuePresetPhase(id, work)'),
			`${name} must not move the settle waits back inside the all-scope claim (r3913492572 deadlock)`
		);
	}
});

test('performanceDecksAwaitingPresentation names exactly the decks whose desired revision has not reached the output', () => {
	// The pure half of the fix above, so the postcondition itself is proven
	// rather than only its call order. A revision pair is the same signal
	// assertPerformancePresetPresented reads, generalized to every deck: a
	// deferred reconciliation reschedules whichever followers the sync master
	// has, and those need not be the preset's own decks.
	const fresh = ipc.queryPerformanceState();
	assert.deepEqual(
		ipc.performanceDecksAwaitingPresentation(fresh),
		[],
		'a freshly booted engine has every deck at desired 0 / presented 0 and owes the output nothing'
	);
	const clocks = { 1: [4, 4], 2: [7, 5], 3: [0, 0], 4: [2, 1] };
	const state = {
		...fresh,
		decks: Object.fromEntries(
			Object.entries(clocks).map(([deck, [desired, presented]]) => [
				deck,
				{
					...fresh.decks[deck],
					transport_clock: {
						...fresh.decks[deck].transport_clock,
						desired_revision: desired,
						presented_revision: presented
					}
				}
			])
		)
	};
	assert.deepEqual(
		ipc.performanceDecksAwaitingPresentation(state),
		[2, 4],
		'only the decks whose acknowledged schedule revision has not crossed the presentation clock may be reported'
	);
});

test('[if] beatgrid analysis landing refreshes are wired [then] they claim every deck plus sync, [else stop].', () => {
	const src = readFrontendSource('src/lib/rb/analysis-source.svelte.ts');
	const landing = src.slice(
		src.indexOf('async function _refreshLandedAnalysisDecks'),
		src.indexOf('async function _refreshSectionsOnDecks')
	);
	assert.match(landing, /_analysisBeatgridLandingScopes/, 'beatgrid landing must name the wide refresh scopes');
	assert.match(
		src,
		/const _analysisBeatgridLandingScopes = \[\.\.\.DECK_IDS,\s*'sync'\]/,
		'beatgrid landing scopes must be every deck plus sync'
	);
	assert.match(landing, /_analysisBeatgridLandingScopes/, 'beatgrid landing must pass the wide scopes into _refreshRunner');
	assert.doesNotMatch(
		landing,
		/refreshAnalysisSourceDecks\(holders[^)]*\)\s*,\s*holders\s*\)/,
		'beatgrid landing must not reuse sections-only holder scopes'
	);
});

test('analysis-source commands are validated through the typed all-deck scheduler', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'analysis_source',
				feature: 'vocals',
				source: 'own'
			}),
			/feature must be one of beatgrid, key, waveform, loudness, vocal, phrase; got vocals/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'analysis_source',
				feature: 'beatgrid',
				source: 'invalid'
			}),
			/source must be rekordbox or own/i
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('beat_jump_size validates, dispatches, and mirrors in queryPerformanceState', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const handle = globalThis.window.musicDjToolsPerformance;
		assert.equal(
			ipc.queryPerformanceState().decks[2].beat_jump_size_beats,
			4,
			'if the default is not 4 then broken'
		);
		const after = await handle.dispatch({ type: 'beat_jump_size', deck: 2, beats: 16 });
		assert.equal(
			after.decks[2].beat_jump_size_beats,
			16,
			'if a valid beat_jump_size dispatch does not update the deck snapshot then broken'
		);
		assert.equal(
			after.decks[1].beat_jump_size_beats,
			4,
			'if a sibling deck moves on beat_jump_size then broken'
		);
		await assert.rejects(
			() => handle.dispatch({ type: 'beat_jump_size', deck: 2, beats: 3 }),
			/beat jump size must be one of/i
		);
		assert.equal(
			ipc.queryPerformanceState().decks[2].beat_jump_size_beats,
			16,
			'if queryPerformanceState after dispatch does not mirror beat_jump_size_beats then broken'
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('key controls validate through IPC and round-trip serializable shift state', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const initial = ipc.queryPerformanceState().decks[1];
		assert.equal(initial.key, null);
		assert.equal(initial.key_shift_semitones, 0);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'key_nudge', deck: 1, semitones: 0 }),
			/non-zero integer from -12 to 12/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'key_nudge', deck: 1, semitones: 13 }),
			/non-zero integer from -12 to 12/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'key_sync',
				deck: 1,
				enabled: true,
				extra: true
			}),
			/unexpected fields/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'key_sync', deck: 1 }),
			/missing keys|enabled/i
		);
		assert.equal(initial.key_sync_enabled, false);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// requirement: KEYSYNC-01
test('key_sync takes an optional mode and target deck, validated on the wire, and the snapshot shows them', async () => {
	const parse = ipc.parsePerformanceCommandForTest;
	assert.deepEqual(parse({ type: 'key_sync', deck: 2, enabled: true }), {
		type: 'key_sync',
		deck: 2,
		enabled: true
	});
	assert.deepEqual(
		parse({ type: 'key_sync', deck: 2, enabled: true, mode: 'relative', target: 3 }),
		{
			type: 'key_sync',
			deck: 2,
			enabled: true,
			mode: 'relative',
			target: 3
		}
	);
	assert.deepEqual(parse({ type: 'key_sync', deck: 2, enabled: true, target: 'master' }), {
		type: 'key_sync',
		deck: 2,
		enabled: true,
		target: 'master'
	});
	assert.throws(
		() => parse({ type: 'key_sync', deck: 2, enabled: true, mode: 'loose' }),
		/mode must be exact, relative or compatible/
	);
	assert.throws(() => parse({ type: 'key_sync', deck: 2, enabled: true, target: 5 }), /target/);
	assert.deepEqual(parse({ type: 'key_shift', deck: 1, semitones: 0 }), {
		type: 'key_shift',
		deck: 1,
		semitones: 0
	});
	assert.throws(() => parse({ type: 'key_shift', deck: 1, semitones: 13 }), /-12 to 12/);
	assert.throws(() => parse({ type: 'key_shift', deck: 1, semitones: 1.5 }), /-12 to 12/);
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const initial = ipc.queryPerformanceState().decks[1];
		assert.equal(initial.key_sync_mode, 'exact', 'exact is the default (the maintainer)');
		assert.equal(initial.key_sync_target, 'master');
		assert.deepEqual(initial.key_options, {}, 'no loaded keyed decks, no ladder');
		const mirrorSource = await readFile(
			new URL('../../src/lib/rb/ui-mirror.ts', import.meta.url),
			'utf8'
		);
		assert.match(
			mirrorSource,
			/key_sync: \{ mode: deck\.key_sync_mode, target: deck\.key_sync_target, status: deck\.key_sync_status, shift_semitones: deck\.key_shift_semitones, options: deck\.key_options \}/,
			'if the agent mirror drops key_sync then deck_key_options cannot read the ladder'
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// requirement: PREF-02
test('the feedback thumbs use thumb glyphs and routes every mark through the typed dispatcher', async () => {
	const source = await readFile(
		new URL('../../src/lib/components/rb/FeedbackThumbs.svelte', import.meta.url),
		'utf8'
	);
	assert.match(source, /recordFeedback\('bad', event\)/);
	assert.match(source, /event\.shiftKey \? 'great' : 'good'/);
	assert.match(source, /type: 'feedback_mark'/);
	assert.doesNotMatch(source, /voteVibe\(/);
	assert.match(source, /M5 2\.2h5\.1/);
});

test('SLIP validates through IPC and exposes its inactive read state', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const initial = ipc.queryPerformanceState().decks[1];
		assert.equal(initial.slip_enabled, false);
		assert.equal(initial.slip_active, false);
		assert.equal(initial.slip_position_ms, null);
		assert.equal(initial.slip_offset_ms, null);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'slip', deck: 1, enabled: 'yes' }),
			/enabled must be boolean/i
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// requirement: DECKUX-16910
// [if] an active slip deck's state query lacks slip_offset_ms = hidden minus audible [then] agents cannot read the jog's SLIP offset
test('SLIP state query exposes the hidden-minus-audible offset the jog shows', () => {
	const deck = pairing.deckStates[2];
	const saved = { ...deck };
	try {
		Object.assign(deck, {
			duration_ms: 60000,
			position_ms: 10000,
			slip_enabled: true,
			slip_active: true,
			slip_position_ms: 11200
		});
		assert.equal(pairing.queryPerformanceState().decks[2].slip_offset_ms, 1200);
		deck.slip_position_ms = 90000; // past the end: the hidden head clamps to the track end
		assert.equal(pairing.queryPerformanceState().decks[2].slip_offset_ms, 50000);
		deck.slip_active = false;
		assert.equal(pairing.queryPerformanceState().decks[2].slip_offset_ms, null);
	} finally {
		Object.assign(deck, saved);
	}
});

test('hot-cue controls are strict IPC commands with serializable slot state', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const initial = ipc.queryPerformanceState().decks[1];
		assert.equal(initial.hot_cue_slots.length, 8);
		assert.deepEqual(
			initial.hot_cue_slots.map((slot) => slot.slot),
			['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
		);
		assert.ok(initial.hot_cue_slots.every((slot) => typeof slot.revision === 'string'));
		assert.equal(initial.hot_cue_reversal, null);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'hot_cue_save',
				deck: 1,
				slot: 'I',
				in_ms: 1000,
				revision: 'etag'
			}),
			/hot-cue slot must be A through H/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'hot_cue_restore',
				deck: 1,
				slot: 'A',
				revision: 'etag',
				reversal_id: 'token',
				extra: true
			}),
			/unexpected fields/i
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
	const [deckSource, ipcSource] = await Promise.all([
		readFile('src/lib/rb/deck-hot-cue-actions.ts', 'utf8'),
		readFile('src/lib/rb/performance-ipc.svelte.ts', 'utf8')
	]);
	assert.match(deckSource, /type: 'hot_cue_save' as const/);
	assert.match(
		deckSource,
		/type: 'hot_cue_restore', deck: deckId, slot, revision, reversal_id: reversalId/
	);
	assert.match(
		ipcSource,
		/await saveHotCue\(\s*stableId, command\.slot, savedPositionMs, command\.revision, command\.comment, command\.out_ms \?\? null\s*\)/
	);
	assert.match(
		ipcSource,
		/await restoreHotCue\(stableId, command\.slot, command\.revision, command\.reversal_id\)/
	);
});

test('hot-cue IPC dispatch sends CAS revisions and exposes one-time reversal state', async () => {
	const originalFetch = globalThis.fetch;
	// This test is about CAS/reversal plumbing, not BeatSyncMax quantization,
	// and the stubbed deck below carries no real PQTZ beatgrid - but the
	// default preference (prefs.svelte.ts DEFAULTS.beat_sync_max) is true, and
	// hot_cue_save gates its quantize path on it, so an empty grid would throw
	// "beat grid must contain at least 2 beats" before this test ever reaches
	// the CAS assertions it actually cares about.
	const originalBeatSyncMax = ipc.uiPrefs.beat_sync_max;
	ipc.uiPrefs.beat_sync_max = false;
	const requests = [];
	let restoreCalls = 0;
	globalThis.fetch = async (input, init = {}) => {
		requests.push({ url: String(input), init });
		if (String(input).endsWith('/restore')) {
			restoreCalls += 1;
			if (restoreCalls > 1) {
				return Response.json(
					{ detail: { code: 'HOT_CUE_REVERSAL_CONSUMED', message: 'already used' } },
					{ status: 409 }
				);
			}
			return Response.json({ cue: null, revision: 'restore-revision' });
		}
		if (init.method === 'DELETE') {
			return Response.json({
				cue: null,
				revision: 'clear-revision',
				reversal: { reversal_id: 'clear-token' }
			});
		}
		return Response.json({
			cue: { slot: 'A', revision: 'save-revision' },
			revision: 'save-revision',
			reversal: { reversal_id: 'save-token' }
		});
	};
	globalThis.window = {};
	const resetDriver = ipc.installPerformanceHotCueDriverForTest({
		stableId: () => 'loaded-track',
		refresh: async () => {}
	});
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const saved = await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_save',
			deck: 1,
			slot: 'A',
			in_ms: 1000,
			revision: 'empty-revision'
		});
		assert.deepEqual(saved.decks[1].hot_cue_reversal, {
			slot: 'A',
			revision: 'save-revision',
			reversal_id: 'save-token'
		});
		await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_clear',
			deck: 1,
			slot: 'A',
			revision: 'save-revision'
		});
		const restored = await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_restore',
			deck: 1,
			slot: 'A',
			revision: 'clear-revision',
			reversal_id: 'clear-token'
		});
		assert.equal(restored.decks[1].hot_cue_reversal, null);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'hot_cue_restore',
				deck: 1,
				slot: 'A',
				revision: 'clear-revision',
				reversal_id: 'clear-token'
			}),
			/HOT_CUE_REVERSAL_CONSUMED/i
		);
		assert.equal(requests[0].init.headers['If-Match'], 'empty-revision');
		assert.equal(requests[1].init.headers['If-Match'], 'save-revision');
		assert.equal(requests[2].init.headers['If-Match'], 'clear-revision');
		assert.equal(requests[3].init.headers['If-Match'], 'clear-revision');
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
		globalThis.fetch = originalFetch;
		ipc.uiPrefs.beat_sync_max = originalBeatSyncMax;
	}
});

test('hot_cue_save reaches the network for any loaded deck, mapped or not (CUES-01)', async () => {
	const originalFetch = globalThis.fetch;
	let fetchCalls = 0;
	globalThis.fetch = async () => {
		fetchCalls += 1;
		throw new Error('network reached');
	};
	globalThis.window = {};
	const resetDriver = ipc.installPerformanceHotCueDriverForTest({
		stableId: () => 'loaded-track',
		refresh: async () => {}
	});
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'hot_cue_save',
				deck: 1,
				slot: 'A',
				in_ms: 1000,
				revision: 'etag'
			}),
			(error) => {
				assert.doesNotMatch(String(error), /rekordbox mapping/i);
				return true;
			}
		);
		assert.ok(fetchCalls >= 1, 'hot_cue_save must reach saveHotCue with no rekordbox-mapping gate');
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
		globalThis.fetch = originalFetch;
	}
});

// Downbeats at 0.135 and 2.025, matching beat-sync-math.test.mjs's real PQTZ
// capture, so a wrong armAtPositionSec would surface as a wrong test number
// rather than an untestable magic value.
const TRIGGER_PQTZ_BEATS = [
	{ n: 1, bpm: 127, t: 0.135 },
	{ n: 2, bpm: 127, t: 0.608 },
	{ n: 3, bpm: 127, t: 1.08 },
	{ n: 4, bpm: 127, t: 1.553 },
	{ n: 1, bpm: 127, t: 2.025 },
	{ n: 2, bpm: 127, t: 2.497 },
	{ n: 3, bpm: 127, t: 2.97 },
	{ n: 4, bpm: 127, t: 3.442 }
];

function triggerDriverStub({ playing, loopEngaged, positionSec, contextTimeNowSec }) {
	const cue = {
		slot: 'A',
		in_ms: 4000,
		out_ms: null,
		is_loop: false,
		beat_loop_size: null,
		color_table_index: null,
		comment: null
	};
	const jumpCalls = [];
	const armCalls = [];
	let clockSec = contextTimeNowSec;
	return {
		driver: {
			stableId: () => 'loaded-track',
			refresh: async () => {},
			triggerState: () => ({ cue, playing, loopEngaged, positionSec, beats: TRIGGER_PQTZ_BEATS }),
			jump: async (deck, positionMs) => {
				jumpCalls.push({ deck, positionMs });
			},
			arm: async (deck, positionMs, armAt) => {
				// The engine contract: a resolver arm point is resolved against its live position.
				const armAtPositionSec = typeof armAt === 'function' ? armAt(positionSec) : armAt;
				armCalls.push({ deck, positionMs, armAtPositionSec });
				const targetContextTime = clockSec + (armAtPositionSec - positionSec);
				return targetContextTime;
			},
			contextTimeNowSec: () => clockSec
		},
		jumpCalls,
		armCalls,
		advanceClock: (bySec) => {
			clockSec += bySec;
		}
	};
}

test('hot_cue_trigger jumps immediately unless BeatSyncMax, playing and unlooped all hold (#884)', async () => {
	globalThis.window = {};
	const cases = [
		{ playing: true, loopEngaged: false, beatSyncMax: false, label: 'BeatSyncMax off' },
		{ playing: false, loopEngaged: false, beatSyncMax: true, label: 'stopped deck' },
		{ playing: true, loopEngaged: true, beatSyncMax: true, label: 'engaged loop' }
	];
	const originalBeatSyncMax = ipc.uiPrefs.beat_sync_max;
	try {
		for (const { playing, loopEngaged, beatSyncMax, label } of cases) {
			ipc.uiPrefs.beat_sync_max = beatSyncMax;
			const { driver, jumpCalls, armCalls } = triggerDriverStub({
				playing,
				loopEngaged,
				positionSec: 1.8,
				contextTimeNowSec: 10
			});
			const resetDriver = ipc.installPerformanceHotCueDriverForTest(driver);
			const uninstall = ipc.installPerformanceBrowserIpc();
			try {
				const state = await window.musicDjToolsPerformance.dispatch({
					type: 'hot_cue_trigger',
					deck: 1,
					slot: 'A'
				});
				assert.deepEqual(jumpCalls, [{ deck: 1, positionMs: 4000 }], label);
				assert.deepEqual(armCalls, [], label);
				assert.equal(state.decks[1].hot_cue_armed, null, label);
			} finally {
				uninstall();
				resetDriver();
			}
		}
	} finally {
		delete globalThis.window;
		ipc.uiPrefs.beat_sync_max = originalBeatSyncMax;
	}
});

test('hot_cue_trigger arms for the next downbeat and exposes a live, self-expiring countdown (#884)', async () => {
	globalThis.window = {};
	const originalBeatSyncMax = ipc.uiPrefs.beat_sync_max;
	ipc.uiPrefs.beat_sync_max = true;
	const { driver, jumpCalls, armCalls, advanceClock } = triggerDriverStub({
		playing: true,
		loopEngaged: false,
		positionSec: 1.8,
		contextTimeNowSec: 10
	});
	const resetDriver = ipc.installPerformanceHotCueDriverForTest(driver);
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const state = await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_trigger',
			deck: 1,
			slot: 'A'
		});
		// positionSec 1.8 -> next downbeat is 2.025, not the nearer-but-past one.
		assert.deepEqual(armCalls, [{ deck: 1, positionMs: 4000, armAtPositionSec: 2.025 }]);
		assert.deepEqual(jumpCalls, []);
		const armed = state.decks[1].hot_cue_armed;
		assert.equal(armed.slot, 'A');
		assert.equal(armed.target_position_ms, 4000);
		assert.ok(armed.remaining_ms > 0, 'a freshly-armed trigger reports a positive countdown');
		assert.equal(
			Math.round(armed.remaining_ms),
			225,
			'remaining_ms derives from the live clock, not a cached value'
		);
		// The countdown is recomputed live, not cached: advancing the stubbed
		// clock changes the NEXT read without a new command.
		advanceClock(0.1);
		const midway = ipc.queryPerformanceState().decks[1].hot_cue_armed;
		assert.ok(
			midway.remaining_ms < armed.remaining_ms,
			'remaining_ms must fall as the clock advances'
		);
		// Once the target context time is reached, the armed record self-clears.
		advanceClock(1);
		const landed = ipc.queryPerformanceState().decks[1].hot_cue_armed;
		assert.equal(landed, null, 'an armed record must not linger once its target time has passed');
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
		ipc.uiPrefs.beat_sync_max = originalBeatSyncMax;
	}
});

test('hot_cue_trigger rejects an empty slot before touching jump or arm (#884)', async () => {
	globalThis.window = {};
	const { driver, jumpCalls, armCalls } = triggerDriverStub({
		playing: true,
		loopEngaged: false,
		positionSec: 1.8,
		contextTimeNowSec: 10
	});
	const resetDriver = ipc.installPerformanceHotCueDriverForTest({
		...driver,
		triggerState: () => ({
			cue: null,
			playing: true,
			loopEngaged: false,
			positionSec: 1.8,
			beats: TRIGGER_PQTZ_BEATS
		})
	});
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'hot_cue_trigger', deck: 1, slot: 'B' }),
			/nothing to trigger/i
		);
		assert.deepEqual(jumpCalls, []);
		assert.deepEqual(armCalls, []);
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
	}
});

test('queryPerformanceState serializes has_rb_mapping so a browser/CLI agent can gate on it (#736)', () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const initial = ipc.queryPerformanceState().decks[1];
		assert.equal(
			initial.has_rb_mapping,
			true,
			'a fresh unloaded deck defaults has_rb_mapping true'
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('queryPerformanceState exposes validated vocals per deck (#1031)', () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	try {
		const empty = pairing.queryPerformanceState().decks[1];
		assert.equal(empty.vocals, null);

		pairing.deckStates[1].stable_id = 'track-vocals';
		pairing.deckStates[1].anlz = {
			beatgrid: { beats: [] },
			vocals: { status: 'demucs', fps: 10, regions: [{ start_s: 0, end_s: 1, intensity: 0.5 }] }
		};
		const loaded = pairing.queryPerformanceState().decks[1];
		assert.equal(loaded.vocals.status, 'demucs');
		assert.equal(loaded.vocals.regions.length, 1);
		assert.notEqual(
			loaded.vocals.regions,
			pairing.deckStates[1].anlz.vocals.regions,
			'snapshot regions must be isolated from deck state'
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('STEMPERF-11699: Deck forwards stem chip onGain into stem_gain IPC (#10323)', async () => {
	const deckSource = await readFile('src/lib/components/rb/Deck.svelte', 'utf8');
	assert.match(deckSource, /\{ type: 'stem_gain', deck: deckId, stem, value \}/);
	assert.match(deckSource, /onGain=\{setStemGain\}/);
	assert.match(deckSource, /onGain: setStemGain/);
});

test('deck header key controls dispatch only through the typed performance dispatcher', async () => {
	const deckSource = await readFile('src/lib/components/rb/Deck.svelte', 'utf8');
	const headerSource = await readFile('src/lib/components/rb/deck/DeckHeader.svelte', 'utf8');
	assert.match(
		deckSource,
		/runPerformanceCommandFromUi\(\{\s*type: 'key_sync',\s*deck: deckId,\s*enabled: !deck\.key_sync_enabled\s*\}\)/
	);
	assert.match(deckSource, /type: 'key_nudge', deck: deckId, semitones/);
	assert.match(headerSource, /onKeySync/);
	assert.match(headerSource, /onKeyNudge/);
	assert.match(headerSource, /lower key by one semitone/);
	assert.match(headerSource, /raise key by one semitone/);
	assert.match(headerSource, /aria-label=\{nudgeAria\(-1\)\}/);
	assert.match(headerSource, /aria-label=\{nudgeAria\(1\)\}/);
	assert.match(headerSource, /onKeyNudge\(delta\)/);
	assert.match(deckSource, /candidate !== deckId/);
});

test('stem commands are strict typed IPC and default state never claims artifacts exist', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const state = ipc.queryPerformanceState();
		assert.equal(state.decks[1].stems.status, 'unavailable');
		assert.deepEqual(state.decks[1].stems.controls, {
			vocal: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
			instrumental: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
			drums: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
			bass: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
			other: { muted: false, solo: false, gain: 0.5, fx_send: 0 }
		});

		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_mute',
				deck: 1,
				stem: 'mix',
				muted: true
			}),
			/unknown stem control: mix/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_solo',
				deck: 1,
				stem: 'vocal',
				solo: 'yes'
			}),
			/solo must be boolean/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_solo',
				deck: 1,
				stem: 'bass',
				solo: true,
				exclusive: 'yes'
			}),
			/exclusive must be boolean/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_eq_mode',
				deck: 1,
				enabled: 'yes'
			}),
			/enabled must be boolean/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_gain',
				deck: 1,
				stem: 'vocal',
				value: 1.5
			}),
			/value must be within 0..1/i
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'stem_gain',
				deck: 1,
				stem: 'mix',
				value: 0.5
			}),
			/unknown stem control: mix/i
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('jog SLIP control dispatches only through the typed performance dispatcher', async () => {
	const deckSource = await readFile('src/lib/components/rb/Deck.svelte', 'utf8');
	const jogSource = await readFile('src/lib/components/rb/deck/JogDial.svelte', 'utf8');
	assert.match(deckSource, /type: 'slip',[\s\S]*enabled: !deck\.slip_enabled/);
	assert.match(jogSource, /onSlip/);
	assert.match(jogSource, /data-performance-control="slip"/);
});

test('jog live BPM uses PQTZ playbackBpm, not tag BPM times pitch', async () => {
	const jogSource = await readFile('src/lib/components/rb/deck/JogDial.svelte', 'utf8');
	assert.match(jogSource, /playbackBpm/);
	assert.doesNotMatch(jogSource, /deck\.bpm === null \? null : deck\.bpm \* deck\.pitch/);
});

test('continuous mixer controls execute through IPC immediately and round-trip in query state', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		for (const deckId of [1, 2, 3, 4]) {
			const channel = pairing.mixerState.channels[deckId];
			channel.trim = 0.5;
			channel.eq_high = 0.5;
			channel.eq_mid = 0.5;
			channel.eq_low = 0.5;
			channel.filter = 0.5;
			channel.fader = 1;
			channel.assign = deckId % 2 === 1 ? 'A' : 'B';
			channel.cue_enabled = false;
			channel.stem_eq_mode = false;
		}
		pairing.mixerState.crossfader = 0.5;
		pairing.mixerState.master = 1;

		await ipc.dispatchPerformanceCommand({ type: 'trim', deck: 2, value: 0.7 });
		await ipc.dispatchPerformanceCommand({ type: 'eq', deck: 2, band: 'mid', value: 0.25 });
		await ipc.dispatchPerformanceCommand({ type: 'filter', deck: 2, value: 0.9 });
		await ipc.dispatchPerformanceCommand({ type: 'fader', deck: 2, value: 0.8 });
		await ipc.dispatchPerformanceCommand({ type: 'assign', deck: 2, assign: 'THRU' });
		await ipc.dispatchPerformanceCommand({ type: 'channel_cue', deck: 2, enabled: true });
		await ipc.dispatchPerformanceCommand({ type: 'crossfader', value: 0.3 });
		await ipc.dispatchPerformanceCommand({ type: 'master_volume', value: 0.6 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_mix', value: 0.25 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_level', value: 0.75 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_booth_level', value: 0.25 });

		const state = ipc.queryPerformanceState();
		assert.equal(state.command_pending, false);
		assert.equal(state.command_queued, 0);
		assert.deepEqual(state.mixer, {
			crossfader: 0.3,
			master: 0.6,
			// Issue #10095: master output MONO / STEREO, stereo by default.
			master_mono: false,
			eq_voicing: 'current',
			// Issue #10098: the master attenuator, 0 dB by default.
			master_attenuator_db: 0,
			trim_range_db: 6,
			// Issue #10111: the MIC channel, off by default.
			mic: {
				enabled: false,
				level: 0.5,
				state: 'off',
				// Issue #10116: flat MIC EQ.
				eq_high: 0.5,
				eq_low: 0.5,
				// Issue #10113: TALK OVER off, normal, -18 dB.
				talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
			},
			// Issue #10119: Mixer Mode, internal with no saved map and no engine started.
			mixer_mode: {
				mode: 'internal',
				outputs: {},
				active: null,
				output_channels: null,
				restart_required: false,
				channel_error: null
			},
			booth: {
				level: 0.25,
				selected_output_device_id: null,
				signal_mode: 'independent',
				route: { state: 'default', selected: false }
			},
			headphones: {
				mix: 0.25,
				level: 0.75,
				// Issue #10088: MASTER CUE, off by default.
				master_cue: false,
				// Issue #10092: headphone MONO SPLIT, STEREO by default.
				mono_split: false,
				selected_output_device_id: null,
				selected_master_output_device_id: null,
				selected_input_device_id: null,
				output_mode: 'practice',
				split_reason: null,
				launch_restore: null,
				fidelity_guard: null,
				head_delay_ms: 0,
				alignment_mode: 'hybrid',
				master_delay_ms: 0,
				calibration: {
					step: 'idle',
					cue_latency_ms: null,
					master_latency_ms: null,
					offset_ms: null,
					verify_residual_ms: null,
					probe: null,
					error: null,
					diagnostics: {
						probe: 'chirp',
						alternate_probe: 'click_train',
						failure: null,
						master_measurements_ms: [],
						cue_measurements_ms: [],
						spread_ms: null
					}
				},
				routes: {
					master: { state: 'default', selected: false },
					cue: { state: 'default', selected: false }
				},
				signals: Object.fromEntries(
					['master', 'cue', 'input'].map((bus) => [
						bus,
						{
							state: bus === 'input' ? 'inactive' : 'unavailable',
							rms: null,
							peak: null,
							measured_at: null,
							source: bus === 'input' ? 'captured_input' : 'application_bus',
							physical_output_proven: false
						}
					])
				),
				outputs: [],
				inputs: [],
				device_access: {
					status: 'not_checked',
					action: 'retry',
					message:
						'Audio devices have not been checked yet. Audio plays through the system default output.',
					detail: null,
					output_pinning: true,
					notices: []
				},
				supported: false,
				active: false,
				error: null,
				routing_refusal: null
			},
			channels: {
				1: {
					deck_id: 1,
					trim: 0.5,
					eq_high: 0.5,
					eq_mid: 0.5,
					eq_low: 0.5,
					filter: 0.5,
					fader: 1,
					assign: 'A',
					cue_enabled: false,
					stem_eq_mode: false
				},
				2: {
					deck_id: 2,
					trim: 0.7,
					eq_high: 0.5,
					eq_mid: 0.25,
					eq_low: 0.5,
					filter: 0.9,
					fader: 0.8,
					assign: 'THRU',
					cue_enabled: true,
					stem_eq_mode: false
				},
				3: {
					deck_id: 3,
					trim: 0.5,
					eq_high: 0.5,
					eq_mid: 0.5,
					eq_low: 0.5,
					filter: 0.5,
					fader: 1,
					assign: 'A',
					cue_enabled: false,
					stem_eq_mode: false
				},
				4: {
					deck_id: 4,
					trim: 0.5,
					eq_high: 0.5,
					eq_mid: 0.5,
					eq_low: 0.5,
					filter: 0.5,
					fader: 1,
					assign: 'B',
					cue_enabled: false,
					stem_eq_mode: false
				}
			}
		});

		await ipc.dispatchPerformanceCommand({ type: 'trim', deck: 2, value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'eq', deck: 2, band: 'mid', value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'filter', deck: 2, value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'fader', deck: 2, value: 1 });
		await ipc.dispatchPerformanceCommand({ type: 'assign', deck: 2, assign: 'B' });
		await ipc.dispatchPerformanceCommand({ type: 'channel_cue', deck: 2, enabled: false });
		await ipc.dispatchPerformanceCommand({ type: 'crossfader', value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'master_volume', value: 1 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_mix', value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_level', value: 0.5 });
		await ipc.dispatchPerformanceCommand({ type: 'headphone_booth_level', value: 0.5 });
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('mixer headphone controls use the typed dispatcher from every visible control', async () => {
	const [mixer, strip, headphones] = await Promise.all([
		readFile('src/lib/components/rb/Mixer.svelte', 'utf8'),
		readFile('src/lib/components/rb/mixer/ChannelStrip.svelte', 'utf8'),
		readFile('src/lib/components/rb/mixer/HeadphoneCluster.svelte', 'utf8')
	]);
	assert.match(mixer, /type: 'channel_cue'/);
	assert.match(mixer, /type: 'headphone_mix'/);
	assert.match(mixer, /type: 'headphone_level'/);
	assert.match(mixer, /type: 'headphone_booth_level'/);
	assert.match(mixer, /type: 'head_delay_ms'/);
	assert.match(mixer, /type: 'headphone_outputs_refresh'/);
	assert.match(mixer, /type: 'headphone_output_acquire'/);
	assert.match(mixer, /type: 'headphone_output_select'/);
	assert.match(mixer, /type: 'headphone_master_select'/);
	assert.match(mixer, /type: 'headphone_booth_select'/);
	assert.match(mixer, /type: 'headphone_input_select'/);
	assert.match(headphones, /onclick=\{onacquire\}/);
	// Opening settings is read-only; permission/chooser is a separate explicit
	// action. Both still reach the typed dispatcher via Mixer callbacks.
	// Pin 894af5672c3b: SET OUTPUTS records the session click, then opens the panel.
	assert.match(headphones, /function handleSetOutputs\(\): void \{[^}]*openIo\(\);/);
	assert.match(headphones, /aria-label="SHOW AUDIO I\/O"[^>]*onclick=\{handleSetOutputs\}/);
	assert.match(headphones, /Choose output \/ allow device access/);
	assert.match(
		headphones,
		/Device access can open an output chooser or microphone permission prompt/
	);
	assert.match(strip, /aria-pressed=\{cueEnabled\}/);
	assert.match(headphones, /aria-label="headphone output device"/);
	assert.match(headphones, /ondelay/);
});

// requirement: CUEOUT-13
// [if] BOOTH commands enter IPC [then] strict select and independent gain payloads are accepted
test('BOOTH select and gain are strict typed IPC commands', () => {
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'headphone_booth_select', device_id: 'booth-usb' }),
		{ type: 'headphone_booth_select', device_id: 'booth-usb' }
	);
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'headphone_booth_select', device_id: '' }),
		{ type: 'headphone_booth_select', device_id: '' }
	);
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'headphone_booth_level', value: 0.25 }),
		{ type: 'headphone_booth_level', value: 0.25 }
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'headphone_booth_select', device_id: ' ' }),
		/empty or a non-blank string/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'headphone_booth_level', value: 2 }),
		/within 0\.\.1/
	);
});

// requirement: CUEOUT-02 / CUEOUT-10753
// [if] output_mode is set outside the enum via IPC [then] the command throws and state is unchanged
test('output_mode IPC accepts split_cable and rejects unknown modes', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const before = ipc.queryPerformanceState().mixer.headphones;
		assert.equal(before.output_mode, 'practice');
		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'split_cable' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');
		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'practice' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'practice');
		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'split_cable' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');
		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'two_outputs' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'two_outputs');
		await assert.rejects(
			ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'nope' }),
			/split_cable/
		);
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'two_outputs');
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// Issue #13237: UI Split L/R and agent dispatch must land the same output_mode query state.
test('issue 13237 output_mode agent and UI paths agree on split_cable and reject unknown modes', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'practice' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'practice');

		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'split_cable' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');

		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'practice' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'practice');

		const fromUi = await ipc.runPerformanceCommandFromUi({ type: 'output_mode', mode: 'split_cable' });
		assert.equal(fromUi.ok, true);
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');

		await assert.rejects(
			ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'nope' }),
			/split_cable|practice|two_outputs/
		);
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');

		const badUi = await ipc.runPerformanceCommandFromUi({ type: 'output_mode', mode: 'nope' });
		assert.equal(badUi.ok, false);
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'split_cable');

		const twoOutUi = await ipc.runPerformanceCommandFromUi({ type: 'output_mode', mode: 'two_outputs' });
		assert.equal(twoOutUi.ok, true);
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'two_outputs');

		await ipc.dispatchPerformanceCommand({ type: 'output_mode', mode: 'practice' });
		assert.equal(ipc.queryPerformanceState().mixer.headphones.output_mode, 'practice');

		assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'output_mode', mode: 'split_cable' }), {
			type: 'output_mode',
			mode: 'split_cable'
		});
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'output_mode', mode: 'split_cable', extra: 'x' }),
			/unexpected fields/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('uninstall invalidates retained IPC dispatchers and a new route session remains usable', async () => {
	globalThis.window = {};
	pairing.mixerState.master = 1;
	try {
		const uninstallOldSession = ipc.installPerformanceBrowserIpc();
		const staleDispatch = window.musicDjToolsPerformance.dispatch;
		uninstallOldSession();

		await assert.rejects(
			staleDispatch({ type: 'master_volume', value: 0.2 }),
			/performance command session .* invalidated/i
		);
		assert.equal(ipc.queryPerformanceState().mixer.master, 1);

		const uninstallNewSession = ipc.installPerformanceBrowserIpc();
		await window.musicDjToolsPerformance.dispatch({ type: 'master_volume', value: 0.4 });
		const state = ipc.queryPerformanceState();
		assert.equal(state.mixer.master, 0.4);
		assert.equal(state.command_pending, false);
		assert.equal(state.command_queued, 0);
		await window.musicDjToolsPerformance.dispatch({ type: 'master_volume', value: 1 });
		uninstallNewSession();
	} finally {
		delete globalThis.window;
	}
});

test('uninstall cannot invalidate a session after browser IPC ownership changes', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	const ownedIpc = window.musicDjToolsPerformance;
	const foreignIpc = { version: 1 };
	window.musicDjToolsPerformance = foreignIpc;
	try {
		assert.throws(uninstall, /ownership changed before cleanup/i);
		assert.equal(window.musicDjToolsPerformance, foreignIpc);
		await ownedIpc.dispatch({ type: 'master_volume', value: 0.4 });
		assert.equal(ipc.queryPerformanceState().mixer.master, 0.4);
		await ownedIpc.dispatch({ type: 'master_volume', value: 1 });
	} finally {
		window.musicDjToolsPerformance = ownedIpc;
		uninstall();
		delete globalThis.window;
	}
});

//-----------------------------------------------------------------------------
// agent-native parity for the toast tray
//-----------------------------------------------------------------------------

/**
 * Every pointer interaction the toast tray offers must have an equal here, or
 * an agent cannot drive and assert the same flows a human can.
 *
 * Behavior lives in toast-behavior.test.mjs against the store; what is pinned
 * here is that the bridge EXPOSES it, validates its input like every other IPC
 * entry point, and delegates rather than reimplementing.
 *
 * Regression lines:
 * - if a tray method disappears from the IPC then agent parity silently lapses
 *   and only a human can dismiss a stuck toast
 * - if an id reaches a store lookup unvalidated then the untyped bridge is the
 *   one input path that skips the validation every other one performs
 * - if a method reimplements the behavior instead of delegating then the pointer
 *   and the agent can drift apart
 */
test('the IPC exposes an equal for every toast interaction a pointer has', () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const bridge = globalThis.window.musicDjToolsPerformance;
		for (const method of ['toasts', 'dismissToast', 'holdToast', 'releaseToast', 'copyToast']) {
			assert.equal(typeof bridge[method], 'function', `${method} must be reachable by an agent`);
		}
		assert.ok(Array.isArray(bridge.toasts()), 'toasts() lists what is on screen');
	} finally {
		uninstall();
	}
});

test('a toast id arriving over the untyped bridge is validated, not trusted', () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const bridge = globalThis.window.musicDjToolsPerformance;
		for (const method of ['dismissToast', 'holdToast', 'releaseToast']) {
			for (const bad of [undefined, null, 42, '', {}]) {
				assert.throws(
					() => bridge[method](bad),
					TypeError,
					`${method} must refuse ${JSON.stringify(bad) ?? 'undefined'}`
				);
			}
		}
	} finally {
		uninstall();
	}
});

test('dismissing a toast is NOT gated on the performance command session', async () => {
	// A toast outlives any one command session. Gating it would mean a preset
	// transaction moving on could leave a stuck error undismissable, which is
	// the bug the dismiss control exists to fix.
	const source = await readFile(
		new URL('../../src/lib/rb/performance-ipc.svelte.ts', import.meta.url),
		'utf8'
	);
	const block = source.slice(source.indexOf('dismissToast: (id: unknown)'));
	const nextMethod = block.indexOf('copyToast:');
	assert.equal(
		/_assertCommandSession/.test(block.slice(0, nextMethod)),
		false,
		'no toast method may sit behind the command-session gate'
	);
	assert.match(
		source,
		/dismissToast: \(id: unknown\) => dismissToast\(_toastId\(id\)\)/,
		'the bridge must delegate to the store, not reimplement dismissal'
	);
	assert.match(source, /copyToast: \(id: unknown\) => copyToast\(_toastId\(id\)\)/);
});

test('load play intent is strictly validated, immediate, and visible to agents', async () => {
	const typesSource = await readFile(
		new URL('../../src/lib/rb/performance-ipc-types.ts', import.meta.url),
		'utf8'
	);
	const guardsSource = await readFile(
		new URL('../../src/lib/rb/performance-ipc-guards.ts', import.meta.url),
		'utf8'
	);
	const svelteSource = await readFile(
		new URL('../../src/lib/rb/performance-ipc.svelte.ts', import.meta.url),
		'utf8'
	);
	assert.match(
		typesSource,
		/type: 'load_play_intent'; deck: DeckId; generation: number; desired_play: boolean/
	);
	assert.match(
		guardsSource,
		/_exactKeys\(record, \['type', 'deck', 'generation', 'desired_play'\]\)/
	);
	assert.match(guardsSource, /generation must be a positive safe integer/);
	// Any number of sibling types (line comments between them allowed) may share the
	// load_play_intent early-return group; a fixed
	// character window broke when PREF-02 appended feedback_mark to it (main red, Fri 11 Sep 2026).
	assert.match(
		svelteSource,
		/command\.type === 'load_play_intent'(?:\s*(?:\/\/[^\n]*\n\s*)*\|\| command\.type === '[a-z_]+')*\s*\)\s*\{\s*return null;/
	);
	assert.match(
		typesSource,
		/load_play_intent: Record<DeckId, \{ generation: number; desired_play: boolean \} \| null>/
	);
});

test('queryPerformanceState publishes browser pane search, sort, and selected row from the adapter', () => {
	const empty = ipc.queryPerformanceState().browser;
	assert.equal(empty.search, null);
	assert.equal(empty.sort, null);
	assert.equal(empty.selected_row, null);

	const unregister = ipc.registerPerformanceBrowserAdapter({
		selectPlaylist: async () => {},
		readSnapshot: () => ({
			search: 'house',
			sort: { key: 'title', direction: 'asc' },
			selected_row: 'track-99',
			load: { complete: false, rows_loaded: 7 }
		})
	});
	try {
		const live = ipc.queryPerformanceState().browser;
		assert.equal(live.search, 'house');
		assert.deepEqual(live.sort, { key: 'title', direction: 'asc' });
		assert.equal(live.selected_row, 'track-99');
		assert.deepEqual(live.load, { complete: false, rows_loaded: 7 });
		assert.doesNotThrow(() => structuredClone(live));
	} finally {
		unregister();
	}

	const unregisterDesc = ipc.registerPerformanceBrowserAdapter({
		selectPlaylist: async () => {},
		readSnapshot: () => ({
			search: null,
			sort: { key: 'bpm', direction: 'desc' },
			selected_row: null,
			load: null
		})
	});
	try {
		assert.deepEqual(ipc.queryPerformanceState().browser.sort, {
			key: 'bpm',
			direction: 'desc'
		});
	} finally {
		unregisterDesc();
	}

	const after = ipc.queryPerformanceState().browser;
	assert.equal(after.search, null);
	assert.equal(after.sort, null);
	assert.equal(after.selected_row, null);
});

test('a slow playlist load answers complete:false, then the queried state flips to complete', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	const pane = { complete: false, rows_loaded: 0 };
	const unregister = ipc.registerPerformanceBrowserAdapter({
		// Answers at first rows, as BrowserPanel does; the fill keeps going.
		selectPlaylist: async () => {
			pane.rows_loaded = 500;
		},
		readSnapshot: () => ({ search: null, sort: null, selected_row: null, load: { ...pane } })
	});
	try {
		const answered = await ipc.dispatchPerformanceCommand({
			type: 'browser_select_playlist',
			playlist_id: 'all'
		});
		assert.deepEqual(
			answered.browser.load,
			{ complete: false, rows_loaded: 500 },
			'a partial list says so'
		);
		Object.assign(pane, { complete: true, rows_loaded: 9000 });
		assert.deepEqual(ipc.queryPerformanceState().browser.load, {
			complete: true,
			rows_loaded: 9000
		});
	} finally {
		unregister();
		uninstall();
		delete globalThis.window;
	}
});

test('master mute and browser playlist selection are bus commands with queryable state', async () => {
	const seen = [];
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	const unregister = ipc.registerPerformanceBrowserAdapter({
		selectPlaylist: async (playlistId) => {
			seen.push(playlistId);
		},
		readSnapshot: () => ({ search: null, sort: null, selected_row: null, load: null })
	});
	try {
		const before = ipc.queryPerformanceState().history.length;
		const muted = await ipc.dispatchPerformanceCommand({ type: 'master_mute', muted: true });
		assert.equal(muted.master.muted, true);
		assert.equal(muted.history.at(-1).type, 'master_mute');
		const observed = await ipc.dispatchPerformanceCommand({
			type: 'pitch_range',
			deck: 1,
			range: 10
		});
		assert.equal(observed.decks[1].last_command_id, observed.history.at(-1).id);

		const selected = await ipc.dispatchPerformanceCommand({
			type: 'browser_select_playlist',
			playlist_id: 'playlist-42'
		});
		assert.deepEqual(seen, ['playlist-42']);
		assert.equal(selected.browser.active_playlist, 'playlist-42');
		assert.equal(selected.history.length, before + 3);
	} finally {
		unregister();
		uninstall();
		delete globalThis.window;
	}
});

test('failed browser_select_playlist does not claim an alternate active_playlist', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	const unregister = ipc.registerPerformanceBrowserAdapter({
		selectPlaylist: async () => {
			throw new Error('playlist load failed');
		},
		readSnapshot: () => ({ search: null, sort: null, selected_row: null, load: null })
	});
	try {
		await assert.rejects(
			() =>
				ipc.dispatchPerformanceCommand({
					type: 'browser_select_playlist',
					playlist_id: 'missing-playlist'
				}),
			/playlist load failed/
		);
		assert.equal(ipc.queryPerformanceState().browser.active_playlist, null);
	} finally {
		unregister();
		uninstall();
		delete globalThis.window;
	}
});

test('IOPIN-06 takeover mode is a strict dispatcher command with a query-visible result', async () => {
	// [if] MIDI settings choose Jump [then] IPC reports Jump, [else stop].
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	const originalMode = ipc.queryPerformanceState().midi_takeover.mode;
	try {
		const jumped = await window.musicDjToolsPerformance.dispatch({
			type: 'midi_takeover_mode',
			mode: 'jump'
		});
		assert.equal(jumped.midi_takeover.mode, 'jump');
		assert.equal(ipc.queryPerformanceState().midi_takeover.mode, 'jump');
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'midi_takeover_mode', mode: 'teleport' }),
			/midi takeover mode must be pickup or jump/
		);
	} finally {
		await ipc.dispatchPerformanceCommand({ type: 'midi_takeover_mode', mode: originalMode });
		uninstall();
		delete globalThis.window;
	}
});

// Issue #3543 / AGENT-01: auto_play_two_track must record on the bus without the old
// not_implemented command error (TOPVIEW-06 wires the live pref toggle on main).
test('auto_play_two_track is a registered performance command that completes without a command error', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const state = await ipc.dispatchPerformanceCommand({
			type: 'auto_play_two_track',
			enabled: true
		});
		assert.equal(state.history.at(-1)?.type, 'auto_play_two_track');
		assert.equal(state.last_error, null);
		assert.doesNotMatch(JSON.stringify(state), /auto_play_two_track: not_implemented/);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// Issue #13108: bus record, pref write, deck transport and mixer unchanged (TOPVIEW-06).
test('auto_play_two_track records on the bus without mutating deck transport or mixer', async () => {
	// [if] auto_play_two_track toggles the pref [then] decks and mixer are unchanged, [else stop].
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const before = ipc.queryPerformanceState();
		const decksBefore = structuredClone(before.decks);
		const mixerBefore = structuredClone(before.mixer);
		const state = await ipc.dispatchPerformanceCommand({
			type: 'auto_play_two_track',
			enabled: true
		});
		assert.equal(state.history.at(-1)?.type, 'auto_play_two_track');
		assert.equal(state.last_error, null);
		assert.equal(state.ui.auto_play_two_deck, true);
		assert.doesNotMatch(JSON.stringify(state), /auto_play_two_track: not_implemented/);
		assert.deepEqual(state.decks, decksBefore);
		assert.deepEqual(state.mixer, mixerBefore);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('TOPVIEW-06 two-track AutoPlay has a queue scope and the checkbox uses the typed dispatcher', async () => {
	// [if] auto_play_two_track has no queue scope [then] every IPC/CLI call throws, [else stop].
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'auto_play_two_track', enabled: true }),
		null
	);
	// [if] the TopBar checkbox writes the pref directly [then] it bypasses the shared dispatcher, [else stop].
	const source = await readFile('src/lib/components/rb/TopBar.svelte', 'utf8');
	assert.match(source, /runPerformanceCommandFromUi\(\{\s*type: 'auto_play_two_track',/);
	assert.doesNotMatch(source, /setAutoPlayTwoDeck\(/);
});

test('AGENT-48 AutoPlay intent selector dispatches auto_play_next_intent through the shared path', async () => {
	// [if] auto_play_next_intent has no queue scope [then] every IPC/CLI call throws, [else stop].
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'auto_play_next_intent', intent: 'smooth' }),
		null
	);
	const plan = await loadTypeScriptModule('src/lib/rb/auto-play-next-plan.ts');
	const topBar = await readFile('src/lib/components/rb/TopBar.svelte', 'utf8');
	assert.match(topBar, /runPerformanceCommandFromUi\(\{\s*type: 'auto_play_next_intent'/);
	assert.doesNotMatch(topBar, /autoPlayNextState\.intent\s*=/);
	for (const intent of plan.TRANSITION_INTENTS) {
		assert.deepEqual(
			ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent }),
			{
				type: 'auto_play_next_intent',
				intent
			}
		);
	}
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent' }),
		/unknown intent/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent: 'teleport' }),
		/unknown intent/
	);
	assert.throws(() =>
		ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent: 'smooth', deck: 1 })
	);
	const ipcSource = await readFile('src/lib/rb/performance-ipc.svelte.ts', 'utf8');
	assert.match(ipcSource, /command\.type === 'auto_play_next_intent'/);
	const mirrorSource = await readFile('src/lib/rb/ui-mirror.ts', 'utf8');
	assert.match(mirrorSource, /auto_play_next: readAutoPlayNextMirror\(\)/);
});

test('TOPVIEW-01..04 view icons and PAD are typed, query-visible dispatcher commands', async () => {
	// [if] set_perf_view or show_pads has no queue scope [then] every IPC/CLI call throws, [else stop].
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'set_perf_view', view: 'list' }), null);
	assert.equal(
		ipc.performanceCommandQueueScopes({ type: 'set_layout_size', region: 'browser.tree', px: 300 }),
		null
	);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'reset_layout' }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'show_pads', enabled: false }), null);
	// [if] the parser accepts a view outside PERF_VIEWS or an extra key [then] an agent can write a bad pref, [else stop].
	for (const view of ['waveform', 'list', 'phase-scope', 'phase-meter']) {
		assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'set_perf_view', view }), {
			type: 'set_perf_view',
			view
		});
	}
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'set_perf_view', view: 'grid' }),
		/set_perf_view view must be one of/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'set_perf_view' }),
		/set_perf_view view must be one of/
	);
	assert.throws(() =>
		ipc.parsePerformanceCommandForTest({ type: 'set_perf_view', view: 'list', deck: 1 })
	);
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'show_pads', enabled: false }), {
		type: 'show_pads',
		enabled: false
	});
	assert.throws(() => ipc.parsePerformanceCommandForTest({ type: 'show_pads', enabled: 'no' }));
	assert.throws(() =>
		ipc.parsePerformanceCommandForTest({ type: 'show_pads', enabled: true, deck: 1 })
	);

	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({
			type: 'set_layout_size',
			region: 'browser.tree',
			px: 300
		}),
		{ type: 'set_layout_size', region: 'browser.tree', px: 300 }
	);
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'reset_layout' }), {
		type: 'reset_layout'
	});
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'reset_layout', region: 'browser.tree' }),
		{
			type: 'reset_layout',
			region: 'browser.tree'
		}
	);
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'set_layout_size',
				region: 'browser.tree',
				px: 9999
			}),
		/220\.\.520/
	);
	assert.throws(() =>
		ipc.parsePerformanceCommandForTest({
			type: 'set_layout_size',
			region: 'browser.tree',
			px: 300,
			deck: 1
		})
	);
	assert.throws(() =>
		ipc.parsePerformanceCommandForTest({ type: 'set_layout_size', region: 'nope', px: 300 })
	);
	// [if] the query snapshot omits either pref [then] an agent cannot observe the controls, [else stop].
	const ipcSource = await readFile('src/lib/rb/performance-ipc.svelte.ts', 'utf8');
	assert.match(ipcSource, /perf_view: uiPrefs\.perf_view,/);
	assert.match(ipcSource, /show_pads: uiPrefs\.show_pads,/);
	assert.match(ipcSource, /command\.type === 'set_perf_view'\) \{\s*setPerfView\(command\.view\);/);
	assert.match(ipcSource, /command\.type === 'show_pads'\) \{\s*setShowPads\(command\.enabled\);/);
	// [if] a TopBar control writes the pref directly [then] it bypasses the shared dispatcher, [else stop].
	const source = await readFile('src/lib/components/rb/TopBar.svelte', 'utf8');
	for (const view of ['waveform', 'list', 'phase-scope', 'phase-meter']) {
		assert.match(
			source,
			new RegExp(`runPerformanceCommandFromUi\\(\\{ type: 'set_perf_view', view: '${view}' \\}\\)`)
		);
	}
	assert.match(
		source,
		/runPerformanceCommandFromUi\(\{ type: 'show_pads', enabled: !uiPrefs\.show_pads \}\)/
	);
	assert.doesNotMatch(source, /setPerfView\(/);
	assert.doesNotMatch(source, /setShowPads\(/);
});

test('alternate view and skin configuration share the registry command contract', () => {
	assert.deepEqual([...registry.PERF_VIEW_DISPATCHER_COMMAND_TYPES], ['set_perf_view', 'set_skin']);
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'set_perf_view', view: 'phase-meter' }), {
		type: 'set_perf_view',
		view: 'phase-meter'
	});
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({
			type: 'set_skin',
			ui_skin: 'default',
			wave_palette: 'rekordbox',
			wave_split_master: 'auto'
		}),
		{
			type: 'set_skin',
			ui_skin: 'default',
			wave_palette: 'rekordbox',
			wave_split_master: 'auto'
		}
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'set_perf_view', view: 'view-bypass' }),
		/set_perf_view view must be one of/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({
			type: 'set_skin',
			ui_skin: 'default',
			wave_palette: 'not-a-palette',
			wave_split_master: 'auto'
		}),
		/skin|palette|wave_palette/i
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'set_skin', ui_skin: 'default' }),
		/set_skin/i
	);
});

test('IOPIN-06 MIDI panel sends takeover radios through the typed dispatcher', async () => {
	// [if] a takeover radio changes [then] it dispatches the shared command, [else stop].
	const source = await readFile('src/lib/components/rb/MidiPanel.svelte', 'utf8');
	assert.match(source, /runPerformanceCommandFromUi\(\{ type: 'midi_takeover_mode', mode \}\)/);
	assert.doesNotMatch(source, /setMidiTakeoverMode\(/);
});

test('issue 10580 midi learn query is idle and commands require the MIDI runtime when unregistered', async () => {
	// [if] no learn adapter is registered [then] query midi_learn is idle, [else stop].
	const idle = {
		phase: 'idle',
		target: null,
		reason: null,
		kind: null,
		device_id: null,
		binding: null
	};
	assert.deepEqual(ipc.queryPerformanceState().midi_learn, idle);
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'midi_learn_retry' }),
			/midi_learn_retry requires the MIDI runtime/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('issue 10580 midi_learn_retry and midi_learn_cancel reject unexpected fields', async () => {
	// [if] an agent adds extra keys [then] parse fails before dispatch, [else stop].
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'midi_learn_cancel', extra: 1 }),
		/unexpected fields: extra/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'midi_learn_retry', deck: 1 }),
		/unexpected fields: deck/
	);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'midi_learn_retry' }), null);
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'midi_learn_cancel' }), null);
});

test('issue 10580 registered learn adapter round-trips retry and cancel on the dispatcher', async () => {
	// [if] learn is ambiguous [then] retry and cancel reach the adapter, [else stop].
	let phase = 'ambiguous';
	const reason = 'too few messages';
	let retryCalls = 0;
	let cancelCalls = 0;
	const unregister = ipc.registerMidiLearnIpc({
		read: () => ({
			phase,
			target: { action: { type: 'browse_encoder' }, shift: false },
			reason: phase === 'ambiguous' ? reason : null,
			kind: null,
			device_id: null,
			binding: null
		}),
		retry: async () => {
			retryCalls += 1;
			phase = 'armed';
		},
		cancel: () => {
			cancelCalls += 1;
			phase = 'idle';
		}
	});
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		assert.equal(ipc.queryPerformanceState().midi_learn.phase, 'ambiguous');
		assert.equal(ipc.queryPerformanceState().midi_learn.reason, reason);
		await ipc.dispatchPerformanceCommand({ type: 'midi_learn_retry' });
		assert.equal(retryCalls, 1);
		assert.equal(ipc.queryPerformanceState().midi_learn.phase, 'armed');
		await ipc.dispatchPerformanceCommand({ type: 'midi_learn_cancel' });
		assert.equal(cancelCalls, 1);
		assert.equal(ipc.queryPerformanceState().midi_learn.phase, 'idle');
	} finally {
		uninstall();
		delete globalThis.window;
		unregister();
	}
});

test('issue 10580 MidiLearnStatus routes Retry and Cancel through runPerformanceCommandFromUi', async () => {
	const source = await readFile('src/lib/components/rb/midi/MidiLearnStatus.svelte', 'utf8');
	assert.match(source, /runPerformanceCommandFromUi\(\{ type: 'midi_learn_retry' \}\)/);
	assert.match(source, /runPerformanceCommandFromUi\(\{ type: 'midi_learn_cancel' \}\)/);
	assert.doesNotMatch(source, /retryMidiLearn/);
	assert.doesNotMatch(source, /cancelMidiLearn/);
});

test('issue 10580 learn-ipc leaf imports only types at runtime', async () => {
	const source = await readFile('src/lib/rb/midi/learn-ipc.ts', 'utf8');
	for (const line of source.split('\n')) {
		const trimmed = line.trim();
		if (!trimmed.startsWith('import ')) continue;
		assert.match(trimmed, /^import type /, `non-type import: ${trimmed}`);
	}
	const ipcSource = await readFile('src/lib/rb/performance-ipc.svelte.ts', 'utf8');
	assert.doesNotMatch(ipcSource, /midi-ui-state/);
});

// ----- pin 88e3abec02a0: "show other users' pins" is stubbed, not silent --
// The community-pins toggle in FeedbackWidget is inert (rb-inert, disabled),
// but per AGENT-NATIVE PARITY every UI control still needs a matching
// performance-bus command - one that answers honestly rather than pretending
// to work.
test('pins_show_other_users is a registered performance command that refuses not_implemented', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			() => ipc.dispatchPerformanceCommand({ type: 'pins_show_other_users' }),
			/not_implemented/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// PARITY-02, discussion_r3968214027 P1 BLOCKING: the SOURCE toggle is a real UI
// control whose whole point is A/B testing rbx-vs-own, and every UI action needs
// an agent-native counterpart. The WRITE half existed (the `analysis_source`
// command), but an agent reading queryPerformanceState() saw no field for it, so
// it could switch the source and never confirm which one was in effect - and
// could not attribute a beatgrid/BPM readback to a lane at all.
test('queryPerformanceState publishes transition from readTransition and defaults to idle', () => {
	const source = readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	assert.match(source, /transition:\s*readTransition\(\)/);
	assert.equal(ipc.queryPerformanceState().transition.state, 'idle');
	assert.doesNotThrow(() => structuredClone(ipc.queryPerformanceState().transition));
});

test('queryPerformanceState reports the analysis source selection, as a snapshot not the live rune', () => {
	pairing.analysisSourceState.features = { beatgrid: 'own' };

	const state = pairing.queryPerformanceState();

	assert.deepEqual(state.analysis_source, { beatgrid: 'own' });
	// Real Svelte 5 wraps a $state object in a Proxy and structuredClone throws
	// DataCloneError on one (see performance-ipc-pairing-clone.test.mjs), so the
	// field has to be a rebuilt plain object. Identity is the check that bites
	// under the test loader, where $state is an identity function.
	assert.notEqual(
		state.analysis_source,
		pairing.analysisSourceState.features,
		'handing back the live rune sends a Proxy across the IPC boundary'
	);
	assert.doesNotThrow(() => structuredClone(state.analysis_source));

	state.analysis_source.beatgrid = 'rekordbox';
	assert.equal(
		pairing.analysisSourceState.features.beatgrid,
		'own',
		'an IPC consumer mutating its own snapshot must not write back into the toggle'
	);
});

// REQ: LATENCY-02
test('LATENCY-02 play.quantize arms countdown and plain play cancels while armed', async () => {
	globalThis.window = {};
	ipc.resetQuantizedLaunchArmedForTest();
	const armCalls = [];
	const clearCalls = [];
	let clockSec = 10;
	const resetDriver = ipc.installPerformanceQuantizedLaunchDriverForTest({
		arm: async (...args) => {
			armCalls.push(args);
			return 12.25;
		},
		clear: (deck) => {
			clearCalls.push(deck);
		},
		contextTimeNowSec: () => clockSec
	});
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		ipc.getDeckState(2).stable_id = 'quantize-fixture';
		await window.musicDjToolsPerformance.dispatch({
			type: 'play',
			deck: 2,
			playing: true,
			quantize: true
		});
		assert.equal(armCalls.length, 1);
		const armed = ipc.queryPerformanceState().decks[2].quantized_launch_armed;
		assert.notEqual(armed, null);
		assert.ok(armed.remaining_ms > 0);
		await window.musicDjToolsPerformance.dispatch({ type: 'play', deck: 2, playing: true });
		assert.equal(clearCalls.length, 1);
		assert.equal(ipc.queryPerformanceState().decks[2].quantized_launch_armed, null);
		clockSec = 12.26;
		assert.equal(ipc.queryPerformanceState().decks[2].quantized_launch_armed, null);
	} finally {
		ipc.getDeckState(2).stable_id = null;
		uninstall();
		resetDriver();
		ipc.resetQuantizedLaunchArmedForTest();
		delete globalThis.window;
	}
});

test('play parse rejects a command that omits playing', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'play', deck: 1 }),
			/playing must be boolean/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('LATENCY-02 play parse accepts omitted quantize and rejects unknown fields', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'play',
				deck: 1,
				playing: true,
				extra: true
			}),
			/unexpected fields/i
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// DECKUX-4985 / Sentry OPEN-DJ-BE-6Y
// [if] play is dispatched on an empty deck [then] IPC refuses before engine throw
test('DECKUX-4985 play on an empty deck refuses without play: no track loaded', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		assert.equal(ipc.getDeckState(1).stable_id, null);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'play', deck: 1, playing: true }),
			/Deck 1 is empty - load a track before play/
		);
		assert.match(ipc.performanceCommandStatus.last_error ?? '', /Deck 1 is empty/);
		assert.doesNotMatch(ipc.performanceCommandStatus.last_error ?? '', /no track loaded on deck/);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('DECKUX-4985 pause on an empty deck is a no-op', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		assert.equal(ipc.getDeckState(1).stable_id, null);
		await window.musicDjToolsPerformance.dispatch({
			type: 'play',
			deck: 1,
			playing: false
		});
		assert.equal(ipc.queryPerformanceState().command_pending, false);
		assert.equal(ipc.performanceCommandStatus.last_error, null);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('DECKUX-4985 cue on an empty deck refuses like MIDI', async () => {
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'cue', deck: 1 }),
			/Deck 1 is empty - load a track before cueing/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('RESCUE-02 rescue_resume and rescue_stop_all parse, scope all decks, and lock play during restore', async () => {
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({
			type: 'rescue_resume',
			decks: [
				{ deck: 1, position_ms: 5000 },
				{ deck: 3, position_ms: 12_000 }
			],
			master_deck: 1
		}),
		ipc.PERFORMANCE_RESCUE_COMMAND_SCOPES
	);
	assert.deepEqual(
		ipc.performanceCommandQueueScopes({ type: 'rescue_stop_all' }),
		ipc.PERFORMANCE_RESCUE_COMMAND_SCOPES
	);

	ipc.setRescueRestorePhaseForTest('restoring');
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'load', deck: 1, stable_id: 'track-a' }),
			/rescue restore owns controls/
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'rescue_resume', decks: [], master_deck: 1 }),
			/requires at least one deck/
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'rescue_resume',
				decks: [{ deck: 1, position_ms: 0 }],
				master_deck: 3
			}),
			/master_deck 3 is not one of the resumed decks/
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({
				type: 'rescue_resume',
				decks: [{ deck: 1, position_ms: 0 }]
			}),
			/master_deck/
		);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'rescue_stop_all', extra: true }),
			/unexpected fields/i
		);
	} finally {
		ipc.setRescueRestorePhaseForTest('idle');
		uninstall();
		delete globalThis.window;
	}
});

test('master command accepts optional lock and query exposes master_mode', async () => {
	assert.deepEqual(ipc.performanceCommandQueueScopes({ type: 'master', deck: 4, lock: true }), [
		4,
		'sync'
	]);
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'master', deck: 1, lock: true, extra: true }),
			/unexpected fields/i
		);
		const state = ipc.queryPerformanceState();
		assert.equal(state.master_mode, 'auto');
		assert.equal(state.master_reason, null);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

// STEM-77, Codex on #6819: a deck's end-of-job probe names its track, and the
// check runs at the command's turn in the deck queue, so a load of another
// track queued ahead of it is never reloaded on the probe's behalf.
test('stem_load parses an optional stable_id and refuses an empty one', () => {
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'stem_load', deck: 2 }), {
		type: 'stem_load',
		deck: 2
	});
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'stem_load', deck: 2, stable_id: 'track-a' }),
		{
			type: 'stem_load',
			deck: 2,
			stable_id: 'track-a'
		}
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'stem_load', deck: 2, stable_id: ' ' }),
		/non-empty string/
	);
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'stem_separate', deck: 2, stable_id: 'a' }),
		{
			type: 'stem_separate',
			deck: 2,
			stable_id: 'a'
		}
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'stem_separate', deck: 2, stable_id: '' }),
		/non-empty string/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'stem_separate', deck: 2, extra: 'a' }),
		/unexpected fields/
	);
});

test('a stem_load for a track the deck no longer holds does nothing, with no error, toast or deck banner', async () => {
	globalThis.window = {};
	const uninstall = pairing.installPerformanceBrowserIpc();
	const deck = pairing.deckStates[4];
	const before = deck.stable_id;
	try {
		// The deck now holds track-b: a probe for track-a arrives after the swap.
		deck.stable_id = 'track-b';
		await pairing.dispatchPerformanceCommand({ type: 'stem_load', deck: 4, stable_id: 'track-a' });
		const result = await pairing.runPerformanceCommandFromUi({
			type: 'stem_load',
			deck: 4,
			stable_id: 'track-a'
		});
		assert.equal(result.ok, true, 'skipped, not failed');
		assert.equal(pairing.performanceCommandStatus.deck_errors[4], null, 'no deck banner');
		assert.equal(pairing.performanceCommandStatus.last_error, null, 'no command error');
		// Controls: naming the track the deck holds, or no track at all, is no
		// skip: both reach the engine, which refuses this unloaded deck for its
		// own reason (no audio runtime behind the stable_id set above).
		for (const command of [
			{ type: 'stem_load', deck: 4, stable_id: 'track-b' },
			{ type: 'stem_load', deck: 4 }
		]) {
			await assert.rejects(
				pairing.dispatchPerformanceCommand(command),
				/retryStems/,
				JSON.stringify(command)
			);
		}
	} finally {
		deck.stable_id = before;
		uninstall();
		delete globalThis.window;
	}
});

test('shadow_start parses shadow_deck, parent_deck, stable_id and manifest part', () => {
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({
			type: 'shadow_start',
			shadow_deck: 5,
			parent_deck: 1,
			stable_id: 'track-a',
			part: 'vocals'
		}),
		{
			type: 'shadow_start',
			shadow_deck: 5,
			parent_deck: 1,
			stable_id: 'track-a',
			part: 'vocals'
		}
	);
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'shadow_start',
				shadow_deck: 4,
				parent_deck: 1,
				stable_id: 'track-a',
				part: 'vocals'
			}),
		/shadow_deck/
	);
});

test('shadow_start refuses a missing part before calling the engine', async () => {
	const shadow = await loadTypeScriptModule('src/lib/rb/performance-ipc-shadow.ts');
	const calls = [];
	await assert.rejects(
		shadow.runShadowStart(
			{
				type: 'shadow_start',
				shadow_deck: 5,
				parent_deck: 1,
				stable_id: 'track-a',
				part: 'drums'
			},
			{
				engine: {
					shadowStart: (...args) => {
						calls.push(args);
					}
				}
			},
			{
				async resolvePath() {
					throw new Error('bundle for "track-a" has no part "drums"');
				}
			}
		),
		/has no part/
	);
	assert.equal(calls.length, 0);
});

test('shadow_stop calls engine shadowStop on a shadow deck', async () => {
	const shadow = await loadTypeScriptModule('src/lib/rb/performance-ipc-shadow.ts');
	const stops = [];
	await shadow.runShadowStop(
		{ type: 'shadow_stop', shadow_deck: 6 },
		{
			engine: {
				shadowStop: (deck) => {
					stops.push(deck);
				}
			}
		}
	);
	assert.deepEqual(stops, [6]);
});

test('STEMS-16181 shadow wire payloads use only keys the engine protocol accepts', async () => {
	// [if] the webui sends a shadow key protocol.rs does not list [then] every Rust start is refused (#16203).
	const shadow = await loadTypeScriptModule('src/lib/rb/performance-ipc-shadow.ts');
	const protocol = await readFile('../../audio-engine/src/protocol.rs', 'utf8');
	const engineKeys = (command) => {
		const match = protocol.match(new RegExp(`"${command}" => &\\[([^\\]]*)\\]`));
		assert.ok(match, `protocol.rs command_keys has no "${command}" key array`);
		return [...match[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
	};
	const start = shadow.shadowStartWire(5, 1, 'stem.wav');
	assert.deepEqual(start, { type: 'shadow_start', deck: 5, parent: 1, path: 'stem.wav' });
	assert.equal('parent_deck' in start, false);
	const startKeys = engineKeys('shadow_start');
	assert.ok(startKeys.includes('parent'));
	for (const key of Object.keys(start)) assert.ok(startKeys.includes(key), `shadow_start key ${key}`);
	const stop = shadow.shadowStopWire(6);
	assert.deepEqual(stop, { type: 'shadow_stop', deck: 6 });
	const stopKeys = engineKeys('shadow_stop');
	for (const key of Object.keys(stop)) assert.ok(stopKeys.includes(key), `shadow_stop key ${key}`);
});

test('AUTOPLAY-16291 auto_play_next_intent carries a wished length and style, and refuses a bad one', () => {
	// [if] an intent arrives with bars and a style [then] the wire keeps both, and a bad length or empty style throws, [else stop].
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({
			type: 'auto_play_next_intent',
			intent: 'smooth',
			bars: 16,
			style: 'bass_swap_blend'
		}),
		{ type: 'auto_play_next_intent', intent: 'smooth', bars: 16, style: 'bass_swap_blend' }
	);
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent: 'smooth' }),
		{ type: 'auto_play_next_intent', intent: 'smooth' }
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent: 'smooth', bars: 0 }),
		/bars must be an integer/
	);
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'auto_play_next_intent', intent: 'smooth', style: ' ' }),
		/style must be a non-empty/
	);
});
