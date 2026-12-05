/**
 * Issue #2061 / DECKUX-16: double-click tempo edit modal - pure math and
 * source-scan wiring tests.
 *
 * Regression lines (issue #10118, tap writes the grid BPM):
 * - if a tap of 127.98 BPM stores anything but 128 then broken
 * - if a refused grid write still resets the deck tempo then broken
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, describe, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

function readSrc(relPath) {
	return readFileSync(`${FRONTEND_ROOT}/${relPath}`, 'utf8');
}

let tempoEdit;

before(async () => {
	tempoEdit = await loadTypeScriptModule('src/lib/rb/tempo-edit.ts');
});

describe('tempo-edit pure helpers', () => {
	test('parseTempoBpmInput accepts valid BPM and rejects invalid', () => {
		const { parseTempoBpmInput } = tempoEdit;
		assert.equal(parseTempoBpmInput('130'), 130);
		assert.equal(parseTempoBpmInput('128.50'), 128.5);
		assert.equal(parseTempoBpmInput(' 128 '), 128);
		assert.equal(parseTempoBpmInput(''), null);
		assert.equal(parseTempoBpmInput('abc'), null);
		assert.equal(parseTempoBpmInput('0'), null);
		assert.equal(parseTempoBpmInput('-1'), null);
	});

	test('tempoWritesFromTargetBpm emits tempo write for in-range BPM', () => {
		const { tempoWritesFromTargetBpm } = tempoEdit;
		const writes = tempoWritesFromTargetBpm({
			deck: 1,
			targetBpm: 130,
			baseBpm: 128,
			currentRange: 16
		});
		assert.deepEqual(writes, [{ type: 'tempo', deck: 1, ratio: 130 / 128 }]);
	});

	test('range expand prepends pitch_range when needed', () => {
		const { tempoWritesFromTargetBpm } = tempoEdit;
		const wide = tempoWritesFromTargetBpm({
			deck: 1,
			targetBpm: 150,
			baseBpm: 128,
			currentRange: 16
		});
		assert.deepEqual(wide, [
			{ type: 'pitch_range', deck: 1, range: 100 },
			{ type: 'tempo', deck: 1, ratio: 150 / 128 }
		]);
		const inRange = tempoWritesFromTargetBpm({
			deck: 1,
			targetBpm: 130,
			baseBpm: 128,
			currentRange: 16
		});
		assert.deepEqual(inRange, [{ type: 'tempo', deck: 1, ratio: 130 / 128 }]);
		// DECKCTL-16903: +8.6% from the 6% range expands to the smallest range that holds it, 10.
		const expand10 = tempoWritesFromTargetBpm({
			deck: 1,
			targetBpm: 139,
			baseBpm: 128,
			currentRange: 6
		});
		assert.deepEqual(expand10, [
			{ type: 'pitch_range', deck: 1, range: 10 },
			{ type: 'tempo', deck: 1, ratio: 139 / 128 }
		]);
		const expand16 = tempoWritesFromTargetBpm({
			deck: 1,
			targetBpm: 145,
			baseBpm: 128,
			currentRange: 6
		});
		assert.deepEqual(expand16, [
			{ type: 'pitch_range', deck: 1, range: 16 },
			{ type: 'tempo', deck: 1, ratio: 145 / 128 }
		]);
	});

	test('WIDE overflow returns null', () => {
		const { tempoWritesFromTargetBpm } = tempoEdit;
		assert.equal(
			tempoWritesFromTargetBpm({
				deck: 1,
				targetBpm: 400,
				baseBpm: 128,
				currentRange: 100
			}),
			null
		);
	});

	test('halveDoubleVisibility thresholds', () => {
		const { halveDoubleVisibility } = tempoEdit;
		assert.deepEqual(halveDoubleVisibility(150), { halve: true, double: false });
		assert.deepEqual(halveDoubleVisibility(149.99), { halve: false, double: false });
		assert.deepEqual(halveDoubleVisibility(100), { halve: false, double: true });
		assert.deepEqual(halveDoubleVisibility(75), { halve: false, double: true });
		assert.deepEqual(halveDoubleVisibility(74.99), { halve: false, double: false });
		assert.deepEqual(halveDoubleVisibility(101), { halve: false, double: false });
	});

	test('nudgeBpm arithmetic', () => {
		const { nudgeBpm } = tempoEdit;
		assert.equal(nudgeBpm(128, 1), 129);
		assert.equal(nudgeBpm(128, -1), 127);
		assert.equal(nudgeBpm(128, 5), 133);
		assert.equal(nudgeBpm(128, -5), 123);
	});
});

describe('DeckHeader dblclick wiring', () => {
	const header = readSrc('src/lib/components/rb/deck/DeckHeader.svelte');

	test('dblclick on tempo readout opens TempoEditModal without dispatching tempo', () => {
		assert.match(header, /onTempoReadoutDblClick|ondblclick/);
		assert.match(header, /class="bpm"/);
		assert.match(header, /TempoEditModal/);
		assert.match(header, /clientX/);
		assert.match(header, /clientY/);
		assert.match(header, /tempoEditAt/);
		// The handler itself must not dispatch: scoped to the dblclick handler, since the
		// header dispatches other commands (the key nudge step row, DECKGAP-7691b) elsewhere.
		const start = header.indexOf('function onTempoReadoutDblClick(');
		assert.notEqual(start, -1, 'no onTempoReadoutDblClick handler');
		const handler = header.slice(start, header.indexOf('\n\t}\n', start));
		assert.doesNotMatch(handler, /runPerformanceCommandFromUi|onResetTempo|type: 'tempo'/);
		assert.doesNotMatch(header, /ondblclick=\{[^}]*runPerformanceCommandFromUi/);
	});

	test('dblclick no-ops when unloaded and uses preventDefault/stopPropagation', () => {
		assert.match(header, /stable_id === null/);
		assert.match(header, /preventDefault/);
		assert.match(header, /stopPropagation/);
	});
});

// Codex P2 on PR #6235: a refused tempo write resolves ok: false instead of
// throwing, so a TAP that changed nothing must not read as applied.
describe('runTempoWrites', () => {
	const writes = [
		{ type: 'pitch_range', deck: 1, range: 16 },
		{ type: 'tempo', deck: 1, ratio: 1.1 }
	];
	test('a refused write reports false and stops the rest', async () => {
		const sent = [];
		const taken = await tempoEdit.runTempoWrites(writes, async (write) => {
			sent.push(write.type);
			return { ok: false };
		});
		assert.equal(taken, false);
		assert.deepEqual(sent, ['pitch_range'], 'no tempo against a refused range');
	});
	test('control: every write taken reports true', async () => {
		const sent = [];
		const taken = await tempoEdit.runTempoWrites(writes, async (write) => {
			sent.push(write.type);
			return { ok: true };
		});
		assert.equal(taken, true);
		assert.deepEqual(sent, ['pitch_range', 'tempo']);
	});
	test('the modal reports what the writes returned', () => {
		const modal = readSrc('src/lib/components/rb/deck/TempoEditModal.svelte');
		assert.match(
			modal,
			/const taken = await runTempoWrites\(writes, \(write\) => runPerformanceCommandFromUi\(write, pressT0Ms\)\);/
		);
		assert.match(modal, /return taken;/);
		assert.match(modal, /tapApplied = await _dispatchWrites\(id, bpm, event\.timeStamp\);/);
	});
});

describe('DECKUX-13420 Beat Sync follower tempo lock', () => {
	test('a playing Beat Sync follower is locked, with the engine reason', () => {
		// Intent: the engine refuses every tempo write on a playing follower, so the editor says so.
		const { followerTempoLock } = tempoEdit;
		assert.equal(
			followerTempoLock({ deck: 2, playing: true, beatSync: true, syncMaster: 1 }),
			'Tempo locked while CH2 follows CH1 with Beat Sync: disable Beat Sync before changing follower deck 2'
		);
	});

	test('a stopped follower, the master and a deck without Beat Sync are not locked', () => {
		// Intent: nothing the engine allows is blocked.
		const { followerTempoLock } = tempoEdit;
		assert.equal(followerTempoLock({ deck: 2, playing: false, beatSync: true, syncMaster: 1 }), null);
		assert.equal(followerTempoLock({ deck: 1, playing: true, beatSync: true, syncMaster: 1 }), null);
		assert.equal(followerTempoLock({ deck: 2, playing: true, beatSync: false, syncMaster: 1 }), null);
		assert.equal(followerTempoLock({ deck: 2, playing: true, beatSync: true, syncMaster: null }), null);
	});

	test('a stopped follower still widens its pitch range for a type-in', () => {
		// Intent: the engine lets a stopped follower widen, so the writes are the ordinary ones.
		assert.deepEqual(
			tempoEdit.tempoWritesFromTargetBpm({ deck: 2, targetBpm: 150, baseBpm: 128, currentRange: 8 }),
			[
				{ type: 'pitch_range', deck: 2, range: 100 },
				{ type: 'tempo', deck: 2, ratio: 150 / 128 }
			]
		);
	});
});

describe('TempoEditModal commit path', () => {
	const modal = readSrc('src/lib/components/rb/deck/TempoEditModal.svelte');

	test('commits through runPerformanceCommandFromUi and tempoWritesFromTargetBpm', () => {
		assert.match(modal, /runPerformanceCommandFromUi/);
		assert.match(modal, /type: 'tempo'/);
		assert.match(modal, /tempoWritesFromTargetBpm/);
		assert.doesNotMatch(modal, /engine\.setTempoRatio/);
	});

	test('halve/double, slider, and context controls', () => {
		assert.match(modal, /halveDoubleVisibility/);
		assert.match(modal, /200px/);
		assert.match(modal, /BEAT SYNC/);
		assert.match(modal, /MASTER/);
		assert.match(modal, /sync_mode/);
		assert.match(modal, /key_nudge/);
		assert.match(modal, /master_tempo/);
	});
});

// Issue #13435: keyboard cancel and commit, through the same two helpers the
// modal's keydown handlers call (tempoEditKeyAction, then tempoDraftCommit).
describe('TempoEditModal keyboard cancel and commit', () => {
	const LIVE_BPM = 128;
	const CHANGED_DRAFT = '130';

	/** One key in deck 1's BPM field, as the modal runs it; returns the writes sent. */
	async function pressInBpmField(key, draft, shiftKey = false) {
		const sent = [];
		const action = tempoEdit.tempoEditKeyAction({ key, shiftKey }, draft, LIVE_BPM);
		let commit = null;
		if (action.kind === 'commit') {
			commit = tempoEdit.tempoDraftCommit({
				deck: 1,
				raw: action.raw,
				baseBpm: LIVE_BPM,
				currentRange: 16
			});
			if (commit.kind === 'write') {
				await tempoEdit.runTempoWrites(commit.writes, async (write) => {
					sent.push(write);
					return { ok: true };
				});
			}
		}
		return { action, commit, sent };
	}

	// [if] a changed BPM draft is cancelled with Escape [then] it closes with no tempo write and the draft is dropped, [else stop].
	test('Escape after changing the BPM closes without a tempo update', async () => {
		const { action, commit, sent } = await pressInBpmField('Escape', CHANGED_DRAFT);
		assert.deepEqual(action, { kind: 'close' }, 'Escape carries no draft to commit');
		assert.equal(commit, null);
		assert.deepEqual(sent, [], 'the deck keeps its original BPM');
	});

	// [if] a changed BPM draft is committed with Enter [then] exactly one tempo write for that BPM is sent, [else stop].
	test('Enter after changing the BPM commits it once', async () => {
		const { action, sent } = await pressInBpmField('Enter', CHANGED_DRAFT);
		assert.deepEqual(action, { kind: 'commit', raw: CHANGED_DRAFT });
		assert.deepEqual(sent, [{ type: 'tempo', deck: 1, ratio: 130 / LIVE_BPM }]);
	});

	// [if] Escape follows an invalid BPM commit [then] neither key sends a write and the field reverts to live BPM, [else stop].
	test('Escape after a validation error closes without an update or stale draft', async () => {
		for (const invalid of ['', 'abc', '0', '-5', '400']) {
			const enter = await pressInBpmField('Enter', invalid);
			assert.deepEqual(enter.commit, { kind: 'revert' }, `${JSON.stringify(invalid)} must revert`);
			assert.deepEqual(enter.sent, [], `${JSON.stringify(invalid)} must not dispatch`);
			const escape = await pressInBpmField('Escape', invalid);
			assert.deepEqual(escape.action, { kind: 'close' });
			assert.deepEqual(escape.sent, []);
		}
		const noBase = tempoEdit.tempoDraftCommit({
			deck: 1,
			raw: '130',
			baseBpm: null,
			currentRange: 16
		});
		assert.deepEqual(noBase, { kind: 'revert' }, 'no tempo base to scale from reverts too');
	});

	// [if] an arrow key is pressed in the BPM field [then] it commits the nudged BPM, Shift steps 5, [else stop].
	test('arrow keys commit a nudge from the draft or the live BPM', async () => {
		assert.deepEqual((await pressInBpmField('ArrowUp', '128')).action, {
			kind: 'commit',
			raw: '129'
		});
		assert.deepEqual((await pressInBpmField('ArrowUp', '128', true)).action, {
			kind: 'commit',
			raw: '133'
		});
		assert.deepEqual((await pressInBpmField('ArrowDown', 'abc')).action, {
			kind: 'commit',
			raw: '127'
		});
		assert.deepEqual(tempoEdit.tempoEditKeyAction({ key: 'ArrowUp', shiftKey: false }, '', null), {
			kind: 'none'
		});
	});

	// [if] a plain digit is typed in the BPM field [then] nothing commits until Enter, blur or an arrow, [else stop].
	test('typing digits does not commit', async () => {
		const { action, sent } = await pressInBpmField('1', '1');
		assert.deepEqual(action, { kind: 'none' });
		assert.deepEqual(sent, []);
	});
});

// Issue #14108: a BPM field blur commits only a draft the user edited, as the
// modal's onBpmBlur runs it (tempoBlurCommits, then tempoDraftCommit).
describe('TempoEditModal blur commits only an edited draft (issue #14108)', () => {
	const LIVE_BPM = 128.004;
	const SHOWN = LIVE_BPM.toFixed(2);

	async function runCommit(raw) {
		const sent = [];
		const commit = tempoEdit.tempoDraftCommit({ deck: 1, raw, baseBpm: LIVE_BPM, currentRange: 16 });
		if (commit.kind === 'write') {
			await tempoEdit.runTempoWrites(commit.writes, async (write) => {
				sent.push(write);
				return { ok: true };
			});
		}
		return sent;
	}

	/** Blur deck 1's BPM field holding `draft`; returns the writes sent. */
	async function blurBpmField(draft) {
		if (!tempoEdit.tempoBlurCommits(draft, SHOWN)) return [];
		return runCommit(draft);
	}

	// [if] the modal opens on 128.004 BPM and the field blurs with no edit [then] no tempo update is issued [else stop].
	test('an untouched field sends nothing on blur', async () => {
		assert.equal(SHOWN, '128.00');
		assert.equal(
			tempoEdit.tempoDraftCommit({ deck: 1, raw: SHOWN, baseBpm: LIVE_BPM, currentRange: 16 }).kind,
			'write',
			'without the guard the rounded display value would be written'
		);
		assert.deepEqual(await blurBpmField(SHOWN), []);
	});

	// [if] the user types 130 and the field blurs [then] exactly one update to 130 is issued [else stop].
	test('an edited field commits once on blur', async () => {
		assert.deepEqual(await blurBpmField('130'), [{ type: 'tempo', deck: 1, ratio: 130 / LIVE_BPM }]);
	});

	// [if] the user types 130 and presses Enter [then] exactly one update to 130 is issued, as today [else stop].
	test('Enter still commits the typed BPM once', async () => {
		const action = tempoEdit.tempoEditKeyAction({ key: 'Enter', shiftKey: false }, '130', LIVE_BPM);
		assert.deepEqual(action, { kind: 'commit', raw: '130' });
		assert.deepEqual(await runCommit(action.raw), [{ type: 'tempo', deck: 1, ratio: 130 / LIVE_BPM }]);
	});

	test('the modal blur handler is guarded by tempoBlurCommits', () => {
		const modal = readSrc('src/lib/components/rb/deck/TempoEditModal.svelte');
		const start = modal.indexOf('function onBpmBlur(');
		assert.notEqual(start, -1);
		const blur = modal.slice(start, modal.indexOf('function ', start + 1));
		assert.match(blur, /tempoBlurCommits\(raw, shownDrafts\[id\]\)/);
		assert.match(modal, /oninput=\{\(e\) => \(drafts\[id\] = e\.currentTarget\.value\)\}/);
		assert.doesNotMatch(modal, /\bdrafts\[id\] = _formatBpm\(/, 'programmatic drafts go through _showDraft');
	});
});

describe('issue #10118: tapped tempo writes the grid BPM', () => {
	test('snapTappedBpm rounds to 0.01, then snaps to a half BPM within 0.03', () => {
		const { snapTappedBpm } = tempoEdit;
		assert.equal(snapTappedBpm(127.98), 128);
		assert.equal(snapTappedBpm(127.9), 127.9);
		assert.equal(snapTappedBpm(128.03), 128);
		assert.equal(snapTappedBpm(128.04), 128.04);
		assert.equal(snapTappedBpm(128.47), 128.5);
		assert.equal(snapTappedBpm(128.53), 128.5);
		assert.equal(snapTappedBpm(128.54), 128.54);
		assert.equal(snapTappedBpm(127.444), 127.44);
		assert.throws(() => snapTappedBpm(Number.NaN), RangeError);
	});

	function stubPorts({ putError = null, resetOk = true } = {}) {
		const log = [];
		return {
			log,
			ports: {
				putGridBpm: async (bpm) => {
					log.push(`put:${bpm}`);
					if (putError !== null) throw putError;
				},
				resetTempo: async () => {
					log.push('reset');
					return { ok: resetOk };
				}
			}
		};
	}

	test('Write to grid PUTs the snapped BPM, then resets the deck tempo', async () => {
		const { log, ports } = stubPorts();
		const result = await tempoEdit.writeTappedBpmToGrid(127.98, ports);
		assert.deepEqual(result, { kind: 'written', bpm: 128 });
		assert.deepEqual(log, ['put:128', 'reset']);
		assert.match(tempoEdit.tapToGridStatus(result), /Grid set to 128\.00 BPM/);
	});

	test('a refused grid write sends no tempo write and reports the route reason', async () => {
		const refusal = Object.assign(new Error('the beatgrid is locked'), { code: 'GRID_LOCKED' });
		const { log, ports } = stubPorts({ putError: refusal });
		const result = await tempoEdit.writeTappedBpmToGrid(127.98, ports);
		assert.deepEqual(result, { kind: 'grid_refused', reason: 'GRID_LOCKED: the beatgrid is locked' });
		assert.deepEqual(log, ['put:128']);
		assert.match(tempoEdit.tapToGridStatus(result), /GRID_LOCKED: the beatgrid is locked/);
	});

	test('a refused tempo reset keeps the stored grid and says the reset was refused', async () => {
		const { log, ports } = stubPorts({ resetOk: false });
		const result = await tempoEdit.writeTappedBpmToGrid(127.9, ports);
		assert.deepEqual(result, { kind: 'tempo_reset_refused', bpm: 127.9 });
		assert.deepEqual(log, ['put:127.9', 'reset']);
		assert.match(tempoEdit.tapToGridStatus(result), /tempo reset was refused/);
	});

	test('the tempo modal wires Write to grid and the session checkbox', () => {
		const modal = readSrc('src/lib/components/rb/deck/TempoEditModal.svelte');
		for (const needle of [
			'tempo-edit-tap-to-grid-deck-',
			'tempo-edit-taps-write-grid-deck-',
			'tempo-edit-tap-grid-status-deck-',
			'writeTappedBpmToGrid',
			'gridBpmWriteUnavailableReason',
			"edit: { kind: 'bpm', bpm: snapped, anchor_t: anchorT }",
			"{ type: 'tempo', deck: id, ratio: 1 }"
		]) {
			assert.ok(modal.includes(needle), `TempoEditModal.svelte is missing ${needle}`);
		}
		// Issue #16932: the grid write is the `grid_edit` command (preset lock,
		// persistence scope), never the route called from the modal.
		assert.doesNotMatch(modal, /putTappedGridBpm|putGridEditBpm|grid-edit-api/);
		assert.match(modal, /data-rust-command="grid_edit"\s+data-testid=\{`tempo-edit-tap-to-grid-deck-/);
		// Session memory: module scope, so reopening the modal keeps the checkbox.
		assert.match(modal, /<script lang="ts" module>[\s\S]*tapGridSession = \$state\(\{ on: false \}\)[\s\S]*<\/script>/);
	});
});
