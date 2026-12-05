import type { DeckId } from '$lib/rb/deck-slots';
import { PITCH_RANGES, type PitchRange } from '$lib/player/constants';

export function parseTempoBpmInput(raw: string): number | null {
	const trimmed = raw.trim();
	if (trimmed === '') return null;
	const value = Number(trimmed);
	if (!Number.isFinite(value) || value <= 0) return null;
	return value;
}

export function tempoRatioFromTargetBpm(targetBpm: number, baseBpm: number): number {
	if (!Number.isFinite(targetBpm) || targetBpm <= 0) {
		throw new RangeError(`targetBpm must be finite and positive, got ${targetBpm}`);
	}
	if (!Number.isFinite(baseBpm) || baseBpm <= 0) {
		throw new RangeError(`baseBpm must be finite and positive, got ${baseBpm}`);
	}
	return targetBpm / baseBpm;
}

export function smallestPitchRangeForRatio(ratio: number): PitchRange | null {
	if (!Number.isFinite(ratio) || ratio <= 0) return null;
	const deviationPct = Math.abs(ratio - 1) * 100;
	for (const range of PITCH_RANGES) {
		if (deviationPct <= range + 1e-9) return range;
	}
	return null;
}

export function halveDoubleVisibility(effectiveBpm: number): { halve: boolean; double: boolean } {
	if (!Number.isFinite(effectiveBpm)) return { halve: false, double: false };
	return {
		halve: effectiveBpm >= 150,
		double: effectiveBpm >= 75 && effectiveBpm <= 100
	};
}

export function nudgeBpm(currentBpm: number, delta: number): number {
	return currentBpm + delta;
}

export type TempoWrite =
	| { type: 'pitch_range'; deck: DeckId; range: PitchRange }
	| { type: 'tempo'; deck: DeckId; ratio: number };

export function tempoWritesFromTargetBpm(input: {
	deck: DeckId;
	targetBpm: number;
	baseBpm: number;
	currentRange: PitchRange;
}): TempoWrite[] | null {
	const ratio = tempoRatioFromTargetBpm(input.targetBpm, input.baseBpm);
	const neededRange = smallestPitchRangeForRatio(ratio);
	if (neededRange === null) return null;
	const writes: TempoWrite[] = [];
	if (neededRange > input.currentRange) {
		writes.push({ type: 'pitch_range', deck: input.deck, range: neededRange });
	}
	writes.push({ type: 'tempo', deck: input.deck, ratio });
	return writes;
}

/** DECKUX-13420: why the engine refuses every tempo write on this deck right
 * now, or null when it takes them. Mirrors setTempoRatio in both engines: a
 * PLAYING Beat Sync follower of a playing master is held to the master's
 * tempo (spec f1345d8c, "Beat Sync followers": the DJ turns Beat Sync off and
 * retries). A stopped follower changes tempo, and widens its pitch range, like
 * any other deck. `syncMaster` is the playing master the engine locks to. */
export function followerTempoLock(input: {
	deck: DeckId;
	playing: boolean;
	beatSync: boolean;
	syncMaster: DeckId | null;
}): string | null {
	const { deck, syncMaster } = input;
	if (!input.playing || !input.beatSync || syncMaster === null || syncMaster === deck) return null;
	return `Tempo locked while CH${deck} follows CH${syncMaster} with Beat Sync: disable Beat Sync before changing follower deck ${deck}`;
}

/** Send `writes` in order through `run`; true only when every one was taken.
 * The first refused write (a preset owns the controls, the deck unloaded)
 * stops the rest, so a tempo is never sent against a range that was refused. */
export async function runTempoWrites(
	writes: readonly TempoWrite[],
	run: (write: TempoWrite) => Promise<{ ok: boolean }>
): Promise<boolean> {
	for (const write of writes) {
		if (!(await run(write)).ok) return false;
	}
	return true;
}

/** What one key press does in the tempo edit modal: `commit` sends `raw`
 * through the same parse and writes as a blur, `close` discards the draft. */
export type TempoEditKeyAction =
	{ kind: 'commit'; raw: string } | { kind: 'close' } | { kind: 'none' };

/** Map a key press in the tempo edit modal to its action: Enter commits the draft, an arrow commits a nudged BPM, Escape closes with no write. */
export function tempoEditKeyAction(
	press: { key: string; shiftKey: boolean },
	draft: string,
	liveBpm: number | null
): TempoEditKeyAction {
	if (press.key === 'Escape') return { kind: 'close' };
	if (press.key === 'Enter') return { kind: 'commit', raw: draft };
	if (press.key === 'ArrowUp' || press.key === 'ArrowDown') {
		const base = parseTempoBpmInput(draft) ?? liveBpm;
		if (base === null) return { kind: 'none' };
		const step = press.shiftKey ? 5 : 1;
		return { kind: 'commit', raw: String(nudgeBpm(base, press.key === 'ArrowUp' ? step : -step)) };
	}
	return { kind: 'none' };
}

export type TempoDraftCommit = { kind: 'write'; writes: TempoWrite[] } | { kind: 'revert' };

/** Resolve committing a typed BPM draft: the writes to send, or revert (no write, the field shows the live BPM again) when it cannot apply. */
export function tempoDraftCommit(input: {
	deck: DeckId;
	raw: string;
	baseBpm: number | null;
	currentRange: PitchRange;
}): TempoDraftCommit {
	const targetBpm = parseTempoBpmInput(input.raw);
	if (targetBpm === null || input.baseBpm === null) return { kind: 'revert' };
	const writes = tempoWritesFromTargetBpm({
		deck: input.deck,
		targetBpm,
		baseBpm: input.baseBpm,
		currentRange: input.currentRange
	});
	return writes === null ? { kind: 'revert' } : { kind: 'write', writes };
}

/** Issue #14108: whether a BPM field blur commits. Only a draft the user
 * changed from the text the modal last showed (on open or after a commit)
 * commits; an untouched field would otherwise send its rounded display value
 * (128.004 shown as 128.00) as a small, unintended tempo change. */
export function tempoBlurCommits(raw: string, shownRaw: string): boolean {
	return raw !== shownRaw;
}

/** A gap longer than this between taps starts a new tap run. */
export const TAP_TEMPO_RESET_MS = 2000;
/** Taps needed before a tapped tempo is applied (three intervals). */
export const TAP_TEMPO_MIN_TAPS = 4;
/** The tempo is the mean of at most this many of the latest intervals. */
export const TAP_TEMPO_WINDOW = 8;

/** I12 (TEMPO-SRC-01): add one tap at `nowMs` to a tap run. A gap longer
 * than TAP_TEMPO_RESET_MS, or a clock that went backwards, starts a new run
 * rather than averaging across it. Keeps only the taps the window needs. */
export function pushTempoTap(taps: readonly number[], nowMs: number): number[] {
	if (!Number.isFinite(nowMs)) throw new RangeError(`tap time must be finite, got ${nowMs}`);
	const last = taps.length > 0 ? taps[taps.length - 1] : null;
	if (last === null || nowMs <= last || nowMs - last > TAP_TEMPO_RESET_MS) return [nowMs];
	return [...taps, nowMs].slice(-(TAP_TEMPO_WINDOW + 1));
}

/** The tempo a tap run marks, or null until TAP_TEMPO_MIN_TAPS taps landed. */
export function tapTempoBpm(taps: readonly number[]): number | null {
	if (taps.length < TAP_TEMPO_MIN_TAPS) return null;
	const recent = taps.slice(-(TAP_TEMPO_WINDOW + 1));
	const spanMs = recent[recent.length - 1] - recent[0];
	if (!(spanMs > 0)) return null;
	return (60000 * (recent.length - 1)) / spanMs;
}

/** Issue #10118: the tempo a tap run stores as the track's grid BPM. Rounded
 * to 0.01 BPM, then snapped to the nearest 0.5 BPM when within 0.03 of one:
 * DJ tempos are usually whole or half numbers, so this mimics how a tap
 * readout settles. Compared in hundredths so float noise never decides. */
export function snapTappedBpm(bpm: number): number {
	if (!Number.isFinite(bpm)) throw new RangeError(`tapped bpm must be finite, got ${bpm}`);
	const hundredths = Math.round(bpm * 100);
	const nearestHalf = Math.round(hundredths / 50) * 50;
	return (Math.abs(hundredths - nearestHalf) <= 3 ? nearestHalf : hundredths) / 100;
}

/** What "Write to grid" needs from the page: the grid write (rejects with
 * the refusal; the `grid_edit` command it runs re-reads the grid itself) and
 * the deck tempo reset to 0 percent. */
export type TapToGridPorts = {
	putGridBpm: (bpm: number) => Promise<unknown>;
	resetTempo: () => Promise<{ ok: boolean }>;
};

export type TapToGridResult =
	| { kind: 'written'; bpm: number }
	| { kind: 'grid_refused'; reason: string }
	| { kind: 'tempo_reset_refused'; bpm: number };

/** Issue #10118 (rekordbox grid edit TAP): store the snapped tapped BPM as the
 * track's grid BPM, then reset the deck to 0 percent so it plays at that grid
 * tempo. A refused grid write sends no tempo write; a refused reset leaves the
 * stored grid (the user's intent; undo exists) and says so. */
export async function writeTappedBpmToGrid(
	tappedBpm: number,
	ports: TapToGridPorts
): Promise<TapToGridResult> {
	const bpm = snapTappedBpm(tappedBpm);
	try {
		await ports.putGridBpm(bpm);
	} catch (error) {
		return { kind: 'grid_refused', reason: _refusalReason(error) };
	}
	const reset = await ports.resetTempo();
	return reset.ok ? { kind: 'written', bpm } : { kind: 'tempo_reset_refused', bpm };
}

/** The route's refusal as `CODE: message` (an ApiError carries `code`), else the message. */
function _refusalReason(error: unknown): string {
	if (!(error instanceof Error)) return String(error);
	const code = (error as Error & { code?: unknown }).code;
	return typeof code === 'string' && code !== '' ? `${code}: ${error.message}` : error.message;
}

/** The tap panel's status line for one Write to grid result. */
export function tapToGridStatus(result: TapToGridResult): string {
	switch (result.kind) {
		case 'written':
			return `Grid set to ${result.bpm.toFixed(2)} BPM; the deck plays at it (0 percent)`;
		case 'grid_refused':
			return `Grid not written: ${result.reason}`;
		case 'tempo_reset_refused':
			return `Grid set to ${result.bpm.toFixed(2)} BPM, but the tempo reset was refused`;
		default: {
			const _exhaustive: never = result;
			throw new Error(`Unhandled tap-to-grid result: ${JSON.stringify(_exhaustive)}`);
		}
	}
}
