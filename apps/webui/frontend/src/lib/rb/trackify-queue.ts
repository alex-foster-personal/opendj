/**
 * Pure Trackify up-next planner (PLAY-16457): the user queue, the shuffle
 * mode and the preview the player draws, all from one function, so the list
 * on screen is exactly what autoplay picks next.
 */
import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
import { pickNextTrackifyCandidate } from '$lib/rb/trackify-autoplay';

/** Spotify's three states: in order, shuffled, and smart (harmonic/tempo-fit). */
export const TRACKIFY_SHUFFLE_MODES = ['off', 'shuffle', 'smart'] as const;
export type TrackifyShuffleMode = (typeof TRACKIFY_SHUFFLE_MODES)[number];

/** How many rows the up-next list shows (and plans ahead). */
export const TRACKIFY_UP_NEXT_COUNT = 10;

export function isTrackifyShuffleMode(value: unknown): value is TrackifyShuffleMode {
	return typeof value === 'string' && (TRACKIFY_SHUFFLE_MODES as readonly string[]).includes(value);
}

/** Fisher-Yates over the feed ids; `random` is injected so tests are exact. */
export function shuffledTrackifyOrder(
	feed: readonly AutoPlayTrackRow[],
	random: () => number
): string[] {
	const ids = feed.map((row) => row.stable_id);
	for (let i = ids.length - 1; i > 0; i -= 1) {
		const j = Math.floor(random() * (i + 1));
		[ids[i], ids[j]] = [ids[j], ids[i]];
	}
	return ids;
}

export interface TrackifyPlanInput {
	mode: TrackifyShuffleMode;
	feed: readonly AutoPlayTrackRow[];
	/** User-queued rows, played first and in order, whatever the mode. */
	queue: readonly AutoPlayTrackRow[];
	/** The shuffle permutation for this feed epoch (mode 'shuffle' only). */
	shuffle_order: readonly string[];
	played_ids: ReadonlySet<string>;
	quarantined_ids: ReadonlySet<string>;
	current_id: string | null;
	/** The last track played FROM the feed: in-order play resumes after it once
	 * the queue drains (Spotify's context), so a queued track never moves it.
	 * Null means the current track. */
	context_id: string | null;
	current_key: string | null;
	current_bpm: number | null;
	min_tempo_ratio: number;
	max_tempo_ratio: number;
	maximize_reach: boolean;
}

function _nextFromFeed(
	input: TrackifyPlanInput,
	played: ReadonlySet<string>,
	current: AutoPlayTrackRow | null,
	context: AutoPlayTrackRow | null,
	playable: ReadonlySet<string>
): string | null {
	if (input.mode === 'shuffle') {
		for (const id of input.shuffle_order) {
			if (!playable.has(id) || id === current?.stable_id) continue;
			if (played.has(id) || input.quarantined_ids.has(id)) continue;
			return id;
		}
		return null;
	}
	// In order follows the feed position; smart fits the key and tempo of what plays last.
	const anchor = input.mode === 'off' ? context : current;
	return pickNextTrackifyCandidate({
		feed: input.feed,
		played_ids: played,
		quarantined_ids: input.quarantined_ids,
		current_id: anchor?.stable_id ?? null,
		current_key: anchor?.key ?? null,
		current_bpm: anchor?.bpm ?? null,
		enforce_play_order: input.mode === 'off',
		min_tempo_ratio: input.min_tempo_ratio,
		max_tempo_ratio: input.max_tempo_ratio,
		maximize_reach: input.mode === 'smart' && input.maximize_reach
	});
}

/**
 * The next `count` tracks, in the order autoplay will play them: the queue
 * first (minus quarantined rows), then the feed under the shuffle mode, each
 * step planned from the one before it. `plan[0]` is the next pick.
 */
export function planTrackifyUpNext(input: TrackifyPlanInput, count: number): AutoPlayTrackRow[] {
	const byId = new Map(input.feed.map((row) => [row.stable_id, row]));
	const playable = new Set(input.feed.filter((row) => row.file_exists).map((row) => row.stable_id));
	const out: AutoPlayTrackRow[] = [];
	const planned = new Set(input.played_ids);
	let current: AutoPlayTrackRow | null =
		input.current_id === null
			? null
			: (byId.get(input.current_id) ?? {
					stable_id: input.current_id,
					key: input.current_key,
					bpm: input.current_bpm,
					file_exists: true,
					title: null,
					artist: null
				});
	if (current !== null) planned.add(current.stable_id);
	let context: AutoPlayTrackRow | null =
		input.context_id === null || input.context_id === input.current_id
			? current
			: (byId.get(input.context_id) ?? current);
	for (const row of input.queue) {
		if (out.length >= count) return out;
		if (input.quarantined_ids.has(row.stable_id)) continue;
		out.push(row);
		planned.add(row.stable_id);
		current = row;
	}
	while (out.length < count) {
		const id = _nextFromFeed(input, planned, current, context, playable);
		if (id === null) break;
		const row = byId.get(id);
		if (row === undefined) break;
		out.push(row);
		planned.add(id);
		current = row;
		context = row;
	}
	return out;
}
