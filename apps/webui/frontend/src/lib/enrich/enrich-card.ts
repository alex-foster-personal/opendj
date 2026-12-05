/**
 * Enrich-on-open card policy (ENRICH-01, ENRICH-02, ENRICH-03). Pure: the component fetches
 * GET /api/v1/enrich/summary and renders exactly the lines this returns, so
 * every state in private-path-redacted is unit-testable here.
 *
 * Counts are SONGS when the summary carries the backend's song view
 * (apps/webui/server/enrich_songs.py): rows for one file, and copies of one
 * song, count once. Every number comes from the summary; nothing is recounted
 * here, and the red rule is the backend's `red` flag, never a threshold here.
 *
 * One line per lane, and each state reads differently:
 *   ready       green (white in Gothic): complete, or failures and gaps under
 *               the red share. BPM and key say how many songs have a value
 *               from ANY source; Open DJ's own re-analysis is a dim note
 *   working     "Loudness: 275 of 1,212 songs done, paused while a deck is playing"
 *   declined    counted apart: an answer, not unfinished work
 *   failed      red ONLY at the backend's red share of real failures
 *   unavailable this computer cannot produce the lane, with the reason
 *   duds        files that cannot be read: one neutral note, never a failure
 *
 * Tracks whose files are not on this Mac get their own lines, never a
 * percentage (private-path-redacted, the denominator house rule).
 */

export type DrainState = {
	state: 'running' | 'paused_playing' | 'waiting' | 'stalled' | 'starting' | 'done' | 'unavailable';
	waiting_on: string | null;
	reason: string | null;
};

export type UsableCounts = {
	denominator: string;
	total: number;
	ready: number;
	none: number;
	by_source: Record<string, number>;
	/** Song view only: gaps are under the red share, so the line is not "working". */
	allowable?: boolean;
};

export type SongCounts = {
	total: number;
	done: number;
	missing: number;
	/** Real failures only: duds are counted apart. */
	failed: number;
	declined: number;
	duds: number;
	failed_reasons: Record<string, number>;
	/** Real failures at or above the backend's red share. */
	red: boolean;
	/** Real failures plus still-to-analyse are under the red share: the ready tone. */
	allowable: boolean;
};

export type LaneCounts = {
	total: number;
	done: number;
	missing: number;
	failed: number;
	declined?: number;
	failed_reasons?: Record<string, number>;
	declined_reasons?: Record<string, number>;
	unavailable?: string | null;
	/** BPM and key only: values usable from any source (ENRICH-02). */
	usable?: UsableCounts;
	/** ENRICH-03: the same lane over unique songs. */
	songs?: SongCounts;
	usable_songs?: UsableCounts;
};

export type SongsSummary = { songs: number; files: number; rows: number; key: string; red_fail_share?: number };

export type StemsLine = {
	/** `failed`: nothing left to ask about, but separations failed (ENRICH-04). */
	state: 'ask' | 'done' | 'failed' | 'no_source' | 'user_declined' | 'unknown';
	pending: number | null;
	/** ENRICH-04: separations that failed every attempt; songs when the song view is known. */
	failed?: number | null;
	/** ENRICH-04, `no_source` only: stems this computer cannot make (songs when known). */
	missing?: number;
	reason: string | null;
	/** ENRICH-03: songs with a real stem bundle, and songs still without one. */
	separated?: number;
	not_yet?: number;
};

export type AbsentFolder = { folder: string; tracks: number };

type StepSongs = { done: number; terminal: number; pending: number; failed: number; red: boolean };

export type EnrichSummary = {
	show: boolean;
	analysis: {
		lanes: Record<string, LaneCounts>;
		drain?: Record<string, DrainState>;
		songs?: SongsSummary;
		duds?: { files: number; reasons: Record<string, number> };
	} | null;
	analysis_error: string | null;
	coverage: {
		on_disk: number;
		/** Playability buckets of every library row (library_playable). */
		availability?: Record<string, number>;
		absent_folders?: AbsentFolder[];
		songs?: (SongsSummary & { steps: Record<string, StepSongs> }) | null;
		done: Record<string, number>;
		terminal: Record<string, number>;
		failed: Record<string, number>;
		pending: Record<string, number>;
	} | null;
	coverage_error: string | null;
	stems: StemsLine;
	decisions: Record<string, string>;
	/** ENRICH-08: lanes that cannot run here, and where to set what is missing. */
	warnings?: EnrichWarning[];
	/** LIBM-189: store covers found, waiting on the user's OK. */
	artwork_suggestions?: number;
	/** SETPREP: imports that matched existing audio by hash (see /dedup). */
	ingest_duplicates?: number;
	/** SETPREP-10646: genre fill from the latest ingest enrichment batch. */
	ingest_genre?: { total: number; done?: number; needs_review?: number } | null;
	/** SETPREP-12099: fingerprint identify proposals from the latest ingest enrichment batch. */
	ingest_identify?: {
		total: number;
		proposals?: number;
		needs_review?: number;
		no_match?: number;
		deferred?: number;
	} | null;
};

export const TITLE_FIX_HREF = '/admin?tab=title-fix';

export type EnrichWarning = {
	lane: string;
	code: string;
	message: string;
	fix: string;
	severity: 'blocking' | 'info';
};

export type CardLine = {
	lane: string;
	tone: 'ready' | 'working' | 'failed' | 'unavailable' | 'note';
	text: string;
	/** Hover text: the named reasons behind a count. */
	title: string | null;
	/** When set, the card renders this as the line destination. */
	href?: string;
};

const LANE_LABELS: Record<string, string> = {
	tags: 'File tags',
	strip: 'Preview waveforms',
	beatgrid: 'BPM and beatgrid',
	key: 'Key',
	loudness: 'Loudness',
	waveform: 'Deck waveforms'
};

/** What the value line of a lane with library sources is called. */
const VALUE_LABELS: Record<string, string> = { beatgrid: 'BPM', key: 'Key' };

/** A lane named inside a sentence ("waiting for deck waveforms"). */
const LANE_PHRASES: Record<string, string> = {
	tags: 'file tags',
	strip: 'preview waveforms',
	beatgrid: 'beatgrids',
	key: 'keys',
	loudness: 'loudness',
	waveform: 'deck waveforms'
};

const SOURCE_PHRASES: Record<string, string> = {
	rekordbox: 'from rekordbox',
	open_dj: 'from Open DJ',
	inferred: 'inferred from file tags',
	mik: 'from Mixed In Key',
	manual: 'set by hand',
	webui: 'set by hand'
};

/** Shown on a folder-list line; the rest are on hover. */
const FOLDERS_INLINE = 3;

const n = (value: number): string => value.toLocaleString('en-US');

function reasonsTitle(reasons: Record<string, number> | undefined): string | null {
	const entries = Object.entries(reasons ?? {});
	if (entries.length === 0) return null;
	return entries.map(([why, count]) => `${n(count)}: ${why}`).join('\n');
}

/** The song view, from whichever reading carries it. */
function songsOf(summary: EnrichSummary): SongsSummary | null {
	return summary.analysis?.songs ?? summary.coverage?.songs ?? null;
}

/** Hover text naming the denominator: songs in files, and what makes two rows one song. */
export function songsTitle(summary: EnrichSummary): string | null {
	const s = songsOf(summary);
	if (s === null) return null;
	return `${n(s.songs)} songs in ${n(s.files)} files on this computer (${n(s.rows)} library rows). One song = ${s.key}.`;
}

/** What a lane is counted in, and the lane's counts in that unit. */
function view(c: LaneCounts): { noun: string; counts: SongCounts } {
	if (c.songs) return { noun: 'songs', counts: c.songs };
	return {
		noun: 'tracks',
		counts: {
			total: c.total,
			done: c.done,
			missing: c.missing,
			failed: c.failed,
			declined: c.declined ?? 0,
			duds: 0,
			failed_reasons: c.failed_reasons ?? {},
			red: c.failed > 0,
			allowable: c.missing === 0 && c.failed === 0
		}
	};
}

/** Why a lane is or is not moving, as the tail of a sentence. */
export function drainPhrase(drain: DrainState | undefined): string {
	if (drain === undefined) return 'the rest running in the background';
	switch (drain.state) {
		case 'running':
			return 'the rest running in the background';
		case 'paused_playing':
			return 'paused while a deck is playing';
		case 'waiting':
			return `waiting for ${LANE_PHRASES[drain.waiting_on ?? ''] ?? drain.waiting_on} to finish first`;
		case 'stalled':
			return `stalled (${drain.reason})`;
		case 'starting':
			return 'starting';
		case 'done':
			return 'done';
		case 'unavailable':
			return `cannot run on this computer (${drain.reason})`;
		default: {
			const exhaustive: never = drain.state;
			throw new Error(`Unhandled drain state: ${exhaustive}`);
		}
	}
}

function sourcesPhrase(bySource: Record<string, number>): string {
	return Object.entries(bySource)
		.map(([source, count]) => `${n(count)} ${SOURCE_PHRASES[source] ?? `from ${source}`}`)
		.join(', ');
}

const allowedFailures = (failed: number): string => (failed > 0 ? `, ${n(failed)} failed` : '');

/** BPM or key: ready from any source, then Open DJ's own re-analysis as a dim note. */
function valueLines(lane: string, c: LaneCounts, title: string | null, drain: DrainState | undefined): CardLine[] {
	const usable = (c.usable_songs ?? c.usable) as UsableCounts;
	const { noun, counts } = view(c);
	const sources = sourcesPhrase(usable.by_source);
	const settled = usable.allowable ?? usable.none === 0;
	// ENRICH-17210: with nothing left to analyse the gap is final (declined or failed),
	// so it is a note, not a lane "still running" that never ends.
	const finished = counts.missing === 0;
	const lines: CardLine[] = [
		{
			lane,
			tone: settled ? 'ready' : finished ? 'note' : 'working',
			text:
				`${VALUE_LABELS[lane]}: ${n(usable.ready)} of ${n(usable.total)} ${noun} ready` +
				(sources ? ` (${sources})` : '') +
				(usable.none > 0 ? `, ${n(usable.none)} with ${finished ? 'no answer' : 'none yet'}` : ''),
			title
		}
	];
	if (counts.missing > 0 || counts.failed > 0) {
		lines.push({
			lane,
			tone: c.songs?.red ? 'failed' : 'note',
			text:
				`Open DJ ${LANE_PHRASES[lane].replace(/s$/, '')} re-analysis: ${n(counts.done)} of ${n(counts.total)}, ` +
				(counts.missing > 0 ? drainPhrase(drain) : 'finished') +
				(counts.failed > 0 ? `, ${n(counts.failed)} could not be read` : '') +
				(counts.declined > 0 ? `, ${n(counts.declined)} with no confident answer` : ''),
			title: reasonsTitle(counts.failed_reasons) ?? title
		});
	}
	return lines;
}

/** One automatic lane: red only on the backend's red flag; complete reads green. */
function laneLine(lane: string, label: string, c: LaneCounts, title: string | null, drain: DrainState | undefined): CardLine {
	const { noun, counts } = view(c);
	if (counts.red) {
		return {
			lane,
			tone: 'failed',
			text: `${label}: ${n(counts.failed)} of ${n(counts.total)} ${noun} failed, ${n(counts.done)} done`,
			title: reasonsTitle(counts.failed_reasons)
		};
	}
	const progress = `${label}: ${n(counts.done)} of ${n(counts.total)} ${noun} done`;
	const remaining = counts.missing > 0 ? `, ${drainPhrase(drain)}` : '';
	// Failures plus still-to-analyse under the backend's red share is allowable: green, and the
	// text still names what is left, so green never hides undone work.
	const tone = counts.allowable ? 'ready' : 'working';
	return { lane, tone, text: `${progress}${remaining}${allowedFailures(counts.failed)}`, title: reasonsTitle(counts.failed_reasons) ?? title };
}

/** The analysis lane lines, in the drain's order. */
export function analysisLines(summary: EnrichSummary): CardLine[] {
	if (summary.analysis === null) {
		return summary.analysis_error
			? [{ lane: 'analysis', tone: 'unavailable', text: `Analysis status unknown: ${summary.analysis_error}`, title: null }]
			: [];
	}
	const title = songsTitle(summary);
	const lines: CardLine[] = [];
	for (const [lane, label] of Object.entries(LANE_LABELS)) {
		const c = summary.analysis.lanes[lane];
		if (!c) continue;
		const drain = summary.analysis.drain?.[lane];
		if ((c.usable_songs ?? c.usable) && VALUE_LABELS[lane]) {
			lines.push(...valueLines(lane, c, title, drain));
			if (c.unavailable) {
				lines.push({ lane, tone: 'unavailable', text: `${label}: this computer cannot re-analyse it (${c.unavailable})`, title: null });
			}
			continue;
		}
		if (c.unavailable) {
			lines.push({ lane, tone: 'unavailable', text: `${label}: this computer cannot produce it (${c.unavailable})`, title: null });
			continue;
		}
		lines.push(laneLine(lane, label, c, title, drain));
		const declined = view(c).counts.declined;
		if (declined > 0 && (c.missing > 0 || c.failed > 0)) {
			lines.push({
				lane,
				tone: 'note',
				text: `${label}: ${n(declined)} had no confident answer and ${declined === 1 ? 'is' : 'are'} left blank`,
				title: reasonsTitle(c.declined_reasons)
			});
		}
	}
	return lines;
}

/** Files no lane can read: one neutral note, never a failure. */
export function dudLines(summary: EnrichSummary): CardLine[] {
	const duds = summary.analysis?.duds;
	if (!duds || duds.files === 0) return [];
	return [
		{
			lane: 'duds',
			tone: 'note',
			text: `${n(duds.files)} ${duds.files === 1 ? "file can't be read and is" : "files can't be read and are"} skipped`,
			title: reasonsTitle(duds.reasons)
		}
	];
}

/**
 * ENRICH-08: one line per capability warning, its fix on hover and after the message.
 *
 *   [if] a blocking warning is reported [then] its line is "unavailable" and the pill needs you
 *   [if] an info warning (opt-in AI genre) is reported [then] its line is a note and never flags the pill
 */
/** SETPREP-12099: identify proposals after import; not in needsAttention (like genre). */
export function ingestIdentifyLine(summary: EnrichSummary): CardLine | null {
	const counts = summary.ingest_identify;
	if (counts === undefined || counts === null || counts.total === 0) return null;
	const proposals = counts.proposals ?? 0;
	const deferred = counts.deferred ?? 0;
	if (proposals === 0 && deferred === 0) return null;
	const pText = `${n(proposals)} ${proposals === 1 ? 'proposal' : 'proposals'} to review`;
	let text = `Identify: ${pText}`;
	if (deferred > 0) {
		text += `, ${n(deferred)} deferred`;
	}
	return {
		lane: 'identify',
		tone: proposals > 0 ? 'working' : 'ready',
		text,
		title: null
	};
}

/** SETPREP: recent imports that duplicated library audio, with a link to review. */
export function importDuplicateLine(summary: EnrichSummary): CardLine | null {
	const count = summary.ingest_duplicates ?? 0;
	if (count <= 0) return null;
	const files = count === 1 ? 'file' : 'files';
	return {
		lane: 'import-duplicates',
		tone: 'note',
		text: `${n(count)} imported ${files} duplicate tracks already in the library`,
		title: 'Same audio at another path; review and merge on the duplicate page',
		href: '/dedup'
	};
}

/** SETPREP-10646: genre fill after import, once artwork for the batch has settled. */
export function ingestGenreLine(summary: EnrichSummary): CardLine | null {
	const counts = summary.ingest_genre;
	if (counts === undefined || counts === null || counts.total === 0) return null;
	const filled = counts.done ?? 0;
	const review = counts.needs_review ?? 0;
	return {
		lane: 'genre',
		tone: review > 0 ? 'working' : 'ready',
		text: `Genre: ${n(filled)} of ${n(counts.total)} filled, ${n(review)} need a look`,
		title: null
	};
}

/**
 * ENRICH-08: one line per capability warning, its fix on hover and after the message.
 *
 *   [if] a blocking warning is reported [then] its line is "unavailable" and the pill needs you
 *   [if] an info warning (opt-in AI genre) is reported [then] its line is a note and never flags the pill
 */
export function warningLines(summary: EnrichSummary): CardLine[] {
	return (summary.warnings ?? []).map((w) => ({
		lane: `warning-${w.lane}-${w.code}`,
		tone: w.severity === 'blocking' ? 'unavailable' : 'note',
		text: `${w.message} ${w.fix}`,
		title: w.fix
	}));
}

/** The lyrics line: automatic, so progress only. */
export function lyricsLine(summary: EnrichSummary): CardLine | null {
	const c = summary.coverage;
	if (c === null) {
		return summary.coverage_error
			? { lane: 'lyrics', tone: 'unavailable', text: `Lyrics status unknown: ${summary.coverage_error}`, title: null }
			: null;
	}
	const songs = c.songs?.steps.lyrics;
	const pending = songs ? songs.pending : (c.pending.lyrics ?? 0);
	const failed = songs ? songs.failed : (c.failed.lyrics ?? 0);
	if (pending === 0 && failed === 0) return null;
	const found = songs ? songs.done : (c.done.lyrics ?? 0);
	const none = songs ? songs.terminal : (c.terminal.lyrics ?? 0);
	const red = songs ? songs.red : failed > 0;
	return {
		lane: 'lyrics',
		tone: red ? 'failed' : 'working',
		text:
			`Lyrics: ${n(found)} found, ${n(none)} with none available, ${n(pending)} still to look up` +
			(failed > 0 ? `, ${n(failed)} failed` : ''),
		title: songsTitle(summary)
	};
}

/**
 * Library rows whose audio is not on this Mac: a count and the folders they
 * point into, never folded into a percentage. Unplugged drives are said apart,
 * because the audio is presumed fine there.
 */
export function absentLines(summary: EnrichSummary): CardLine[] {
	const availability = summary.coverage?.availability;
	if (!availability) return [];
	const folders = summary.coverage?.absent_folders ?? [];
	const absent = (availability.off_machine ?? 0) + (availability.broken_here ?? 0);
	const unplugged = availability.awaiting_volume ?? 0;
	const lines: CardLine[] = [];
	if (absent > 0) {
		const brokenHere = availability.broken_here ?? 0;
		lines.push({
			lane: 'absent',
			tone: 'note',
			text:
				`${n(absent)} ${absent === 1 ? 'track points' : 'tracks point'} at files that aren't on this Mac` +
				(brokenHere > 0 ? ` (${n(brokenHere)} of them were here before)` : ''),
			title: `Of all ${n(availability.total ?? 0)} library rows. They are not counted in any line above.`
		});
	}
	if (absent > 0 && folders.length > 0) {
		const shown = folders.slice(0, FOLDERS_INLINE).map((f) => `${f.folder} (${n(f.tracks)})`);
		lines.push({
			lane: 'absent-folders',
			tone: 'note',
			text: `Most are in ${shown.join(', ')}`,
			title: folders.map((f) => `${n(f.tracks)}: ${f.folder}`).join('\n')
		});
	}
	if (unplugged > 0) {
		lines.push({
			lane: 'absent-volume',
			tone: 'note',
			text: `${n(unplugged)} ${unplugged === 1 ? 'track is' : 'tracks are'} on a drive that is not plugged in`,
			title: null
		});
	}
	return lines;
}

/** ENRICH-04: failed separations, the count the backend reports (0 when absent). */
const stemsFailed = (stems: StemsLine): number => stems.failed ?? 0;

/** Plural-aware "N songs" / "N tracks" for the stems row. */
const countOf = (count: number, have: boolean): string =>
	`${n(count)} ${have ? (count === 1 ? 'song' : 'songs') : count === 1 ? 'track' : 'tracks'}`;

/**
 * No stems source on this computer. With `missing` (ENRICH-04) the count of
 * stems that cannot be made here is named; without it (an older payload) the
 * pending-only wording stands.
 */
function noSourceText(stems: StemsLine, have: boolean, failed: number): string {
	const failedTail = failed > 0 ? `, ${n(failed)} failed` : '';
	if (stems.missing === undefined || stems.missing === 0) {
		const counted = have ? `Stems: ${n(stems.separated ?? 0)} separated, ${n(stems.not_yet ?? 0)} not yet${failedTail}` : null;
		return `${counted ?? `Stems: ${n(stems.pending ?? 0)} tracks have none${failedTail}`}, and this computer cannot make them (${stems.reason})`;
	}
	const notYet = have ? (stems.not_yet ?? 0) : (stems.pending ?? 0);
	const parts = [
		...(have ? [`${n(stems.separated ?? 0)} separated`] : []),
		...(notYet > 0 ? [`${n(notYet)} not yet`] : []),
		...(failed > 0 ? [`${n(failed)} failed`] : []),
		`${countOf(stems.missing, have)} can't be made on this computer (${stems.reason})`
	];
	return `Stems: ${parts.join(', ')}`;
}

/** What the stems row says, or null when there is nothing to say. Lyrics-style when songs are known. */
export function stemsText(stems: StemsLine): string | null {
	const have = stems.separated !== undefined && stems.not_yet !== undefined;
	const failed = stemsFailed(stems);
	const failedTail = failed > 0 ? `, ${n(failed)} failed` : '';
	const counted = have ? `Stems: ${n(stems.separated ?? 0)} separated, ${n(stems.not_yet ?? 0)} not yet${failedTail}` : null;
	switch (stems.state) {
		case 'ask':
			return counted ? `${counted}. Separate them?` : `${n(stems.pending ?? 0)} tracks have no stems yet${failedTail}. Separate them?`;
		case 'no_source':
			return noSourceText(stems, have, failed);
		case 'failed':
			return counted ?? `Stems: ${n(failed)} ${failed === 1 ? 'track' : 'tracks'} failed to separate`;
		case 'user_declined':
			return null;
		case 'unknown':
			return `Stems status unknown: ${stems.reason}`;
		case 'done':
			return null;
		default: {
			const exhaustive: never = stems.state;
			throw new Error(`Unhandled stems state: ${exhaustive}`);
		}
	}
}

/** ENRICH-05: the pill stays on screen while a "never" stands, so it can always be taken back. */
export function keepsCardReachable(summary: EnrichSummary | null): boolean {
	return summary !== null && stemsDeclinedText(summary) !== null;
}

/**
 * Whether the pill is on screen at all.
 *
 *   [if] a "never" stands [then] the pill shows even after Hide, so its undo stays reachable (ENRICH-05)
 *   [if] the user hid the card this session [then] nothing else shows it
 *   [if] the summary failed to load or says there is something to show [then] it shows
 */
export function cardVisible(summary: EnrichSummary | null, loadError: string | null, hidden: boolean): boolean {
	if (keepsCardReachable(summary)) return true;
	return !hidden && (loadError !== null || (summary?.show ?? false));
}

/**
 * ENRICH-05: a stored "never" is said, and can be taken back.
 *
 *   [if] the library's stems answer is "never" [then] the card names it and offers "Ask again"
 *   [if] there is no stored "never" [then] nothing is said (null)
 *   [if] stems are done or cannot be made here [then] nothing is said: that lane has its own line
 */
export function stemsDeclinedText(summary: EnrichSummary): string | null {
	if (summary.decisions.stems !== 'never' || summary.stems.state !== 'user_declined') return null;
	// not_yet counts SONGS (ENRICH-03); pending, the older payload, counts tracks.
	// The noun follows the count actually used: a null not_yet with a numeric
	// pending is a track count, never quoted as songs (Sol P1 on #6819).
	const songs = typeof summary.stems.not_yet === 'number';
	const left = songs ? summary.stems.not_yet : summary.stems.pending;
	// The server always counts a stored never (enrich_prompt.py); a summary
	// with neither count has drifted, and is said so rather than read as 0
	// (Sol on #6819).
	const tail =
		typeof left !== 'number'
			? ' How many have no stems is unknown: the summary carried neither not_yet nor pending.'
			: left > 0
				? ` ${countOf(left, songs)} ${left === 1 ? 'has' : 'have'} no stems.`
				: '';
	return `Stems: you chose never for this library.${tail} A deck can still separate one track.`;
}

/** The stems row's tone: failures read red, the question reads as work in progress. */
export function stemsTone(stems: StemsLine): CardLine['tone'] {
	if (stems.state === 'failed') return 'failed';
	return stems.state === 'ask' ? 'working' : 'unavailable';
}

/** Hover text for the stems row's counts (house rule: every number carries a title). */
export function stemsTitle(stems: StemsLine): string | null {
	const failed = stemsFailed(stems);
	const lines: string[] = [];
	if (stems.state === 'no_source' && (stems.missing ?? 0) > 0) {
		lines.push(
			`${n(stems.missing ?? 0)} without stems: no stems source on this computer can make them (${stems.reason}). ` +
				'Set up the stems farm or allow on-device separation to make them.'
		);
	}
	if (failed > 0) {
		lines.push(`${n(failed)} failed: separations that failed every attempt on the same file and are not retried automatically.`);
	}
	return lines.length > 0 ? lines.join('\n') : null;
}

/** True when the card should offer Retry: some automatic lane is red or cannot run. */
export function offersRetry(summary: EnrichSummary): boolean {
	if (summary.analysis === null) return summary.analysis_error !== null;
	return Object.keys(LANE_LABELS).some((lane) => {
		const c = summary.analysis?.lanes[lane];
		return c !== undefined && (view(c).counts.red || Boolean(c.unavailable));
	});
}

/**
 * True when the card opens expanded: something needs the user's eyes or a
 * click (the stems question, a red lane, a lane that cannot run, an unknown
 * status). Background progress, allowable failures and duds open collapsed.
 */
export function needsAttention(summary: EnrichSummary | null, loadError: string | null, actionError: string | null): boolean {
	if (loadError || actionError || summary === null) return true;
	if (summary.stems.state === 'ask' || summary.stems.state === 'unknown') return true;
	// ENRICH-04: failed separations need the user's eyes, unless they said never.
	if (stemsFailed(summary.stems) > 0 && summary.stems.state !== 'user_declined' && summary.decisions.stems !== 'never') return true;
	// A stems lane this computer cannot make stays collapsed: no answer here can change it, and the
	// collapsed line names it (collapsedLine), the same as background progress.
	if ((summary.artwork_suggestions ?? 0) > 0) return true; // LIBM-189: covers wait on the user
	const lines = [...analysisLines(summary), lyricsLine(summary), ...warningLines(summary)];
	return lines.some((line) => line !== null && (line.tone === 'failed' || line.tone === 'unavailable'));
}

/** Hover for the collapsed pill when the library needs a person, not just time. */
export function attentionTitle(summary: EnrichSummary): string {
	const parts: string[] = [];
	if (summary.stems.state === 'ask') parts.push('Stems still need a yes or no');
	if (summary.stems.state === 'unknown') {
		parts.push(`Stems status unknown: ${summary.stems.reason ?? 'no reason given'}`);
	}
	const lines = [...analysisLines(summary), lyricsLine(summary)].filter(
		(line): line is CardLine => line !== null && (line.tone === 'failed' || line.tone === 'unavailable')
	);
	for (const line of lines) parts.push(line.text);
	return `${parts.length > 0 ? parts.join('. ') : 'Something in the library needs you'}. Click to see it.`;
}

/** The collapsed card: a lane count, with the lane names on hover. */
export function collapsedLine(summary: EnrichSummary): { text: string; title: string } {
	const running = [...analysisLines(summary), lyricsLine(summary)].filter(
		(line): line is CardLine => line !== null && line.tone === 'working'
	);
	const labels = running.map((line) => {
		if (line.lane === 'lyrics') return 'Lyrics';
		const c = summary.analysis?.lanes[line.lane];
		return c?.usable || c?.usable_songs ? VALUE_LABELS[line.lane] : LANE_LABELS[line.lane];
	});
	// ENRICH-04: a stems lane this computer cannot make is collapsed, never hidden behind "nothing
	// left" or behind lanes still running.
	const noSource =
		summary.stems.state === 'no_source' && (summary.stems.missing ?? 0) > 0 && summary.decisions.stems !== 'never';
	const noSourceTitle = noSource ? (stemsTitle(summary.stems) ?? 'No stems source on this computer') : '';
	if (labels.length === 0) {
		if (noSource) {
			return {
				text: `Library: ${n(summary.stems.missing ?? 0)} without stems, none can be made here`,
				title: noSourceTitle
			};
		}
		if (stemsDeclinedText(summary) !== null) {
			return { text: 'Library: stems set to never', title: 'Click to ask about separating stems again' };
		}
		return { text: 'Library: nothing left running', title: 'No analysis lane is still running in the background' };
	}
	const drains = running.map((line) => summary.analysis?.drain?.[line.lane]?.state);
	const allPaused = drains.every((state) => state === 'paused_playing');
	const lanes = `${labels.length} ${labels.length === 1 ? 'lane' : 'lanes'}`;
	const text = allPaused ? `Library: ${lanes} paused while a deck is playing` : `Library: ${lanes} still running`;
	const title = `${allPaused ? 'Paused while a deck is playing' : 'Running in the background'}: ${labels.join(', ')}. Click for the counts.`;
	if (noSource) {
		return {
			text: `${text}; ${n(summary.stems.missing ?? 0)} without stems, none can be made here`,
			title: `${title} ${noSourceTitle}`
		};
	}
	return { text, title };
}
