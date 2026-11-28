/**
 * LINK-24..26 PEER decks, pure half: what the PEER row, the poller and the agent
 * mirror decide from a `GET /api/v1/b2b/peer/now-playing` answer. No Svelte, no
 * DOM, no fetch, so staleness, the playhead advance and every label are unit-tested
 * (tests/unit/b2b-peer.test.mjs) and the mirror reads the same values the row paints.
 *
 * Fail closed: a peer the engine does not call live (LINKROLE-02) is never shown as live,
 * and a projection never runs more than `PEER_MAX_PROJECT_MS` past its sample.
 *
 * LINK-27/28: the peer's mix (EQ, filter, faders, master FX, level) is optional on the
 * wire. A field an older peer does not send, or sends as null, renders as a dash
 * titled "not reported by peer": never as a flat or zero default.
 */
import { FILTER_DEADZONE_FRAC } from '$lib/player/constants';
import { PEER_MAX_PROJECT_MS } from './link-constants.generated';
import { METER_FLOOR_DBFS, segmentBand, segmentsLitFromDbfs, type MeterBand } from '../meter-math';

/** One compact overview (the deck strip's waveform), capped server-side to 2000 points. */
export interface PeerOverview {
	kind: string;
	length: number;
	low: number[];
	mid: number[];
	high: number[];
	hash: string;
}

/** One deck of the other laptop, as `/api/v1/b2b/now-playing` shapes it. */
export interface PeerDeck {
	deck: number;
	playing: boolean;
	stable_id: string;
	content_hash: string | null;
	title: string | null;
	artist: string | null;
	key_camelot: string | null;
	key_musical: string | null;
	bpm: number | null;
	current_bpm: number | null;
	duration_s: number | null;
	position_s: number | null;
	beat: number | null;
	is_master: boolean;
	overview: PeerOverview | null;
	overview_hash: string | null;
	overview_error: string | null;
	/** LINK-27, all optional (an older peer omits them). Knob units 0..1, 0.5 flat / bypass. */
	eq?: PeerEq | null;
	filter?: number | null;
	fader?: number | null;
	crossfader_assign?: 'A' | 'B' | 'THRU' | null;
	stem_eq_mode?: boolean | null;
	/** Post-EQ, post-fader held peak, linear amplitude 0..1. */
	level?: number | null;
	/** LINKAIR-01: the owning engine's ON AIR verdict and why; absent from an older build. */
	on_air?: boolean | null;
	on_air_reason?: string | null;
}

export interface PeerEq {
	low: number | null;
	mid: number | null;
	high: number | null;
}

export interface PeerFx {
	name: string;
	on: boolean;
	beats?: number | null;
	level?: number | null;
}

export interface PeerNowPlaying {
	machine: string;
	mirror_age_ms: number;
	stale: boolean;
	master_deck: number | null;
	decks: PeerDeck[];
	/** LINK-27, optional: crossfader 0 = full A, 1 = full B. */
	crossfader?: number | null;
	/** LINK-27, optional: master-bus FX; [] when the peer's rack is off in its build. */
	master_fx?: PeerFx[] | null;
	/** LINK-92 (M-72), optional: the peer's take-over claim; null from an older page. */
	link?: PeerLinkClaim | null;
	/** LINK-113, optional: the peer's OWN lane grid when its mirror was published (`mirror_age_ms`
	 * ago): beats into its phrase, the anchor's beat within the Link bar, and whether that is a
	 * MASTER deck's grid or its Link count. Null without a clock or from an older page. */
	link_phrase?: {
		beat_in_phrase: number;
		bar_phase_beats?: number;
		source?: 'master' | 'link';
	} | null;
	/** B2BDEMO: true when the "peer" is the scripted demo partner inside this engine (no audio anywhere). */
	demo?: boolean;
	/** B2BROOM-02, optional: whether the peer plays to the room; null from an older page. */
	room?: { speakers_on: boolean; room_path: 'room_only' | 'whole_output' } | null;
	/** LINKCLOCK-02, optional: the peer's audio clock watchdog; null from an older page. */
	audio_clock?: {
		state: 'unmeasured' | 'healthy' | 'suspect' | 'mispaced' | 'recovering' | 'failed';
		recovery_step: string | null;
		reason: string | null;
	} | null;
}

/** LINK-92: who claims ON AIR on the peer, its take-over sequence number (Lamport clock), and its pairing device id. */
export interface PeerLinkClaim {
	role: 'on_air' | 'following';
	took_seq: number | null;
	peer_id: string | null;
}

/** LINKROLE-02: the engine's one verdict on the peer: live or not, the age of its state when
 * judged (null when it never answered), and the limit, so no limit lives in the page. */
export interface PeerLiveness {
	live: boolean;
	age_ms: number | null;
	max_age_ms: number;
}

/** LINKBUILD-01: one engine's build stamp; `link_rules` is the version of the rules both engines must share. */
export interface PeerBuildStamp {
	link_rules: number;
	git_sha: string | null;
	app_version: string | null;
}

/** LINKBUILD-01: this engine's verdict on the partner's build (each engine reaches its own). */
export interface PeerBuildVerdict {
	verdict: 'same' | 'different_build' | 'different_rules' | 'unknown';
	message: string;
	ours: PeerBuildStamp;
	theirs: PeerBuildStamp | null;
}

/** What the proxy route answers on 200. The `peer_*` address fields (B2BREADDR-05) also ride on
 * a refusal's `detail`, and so does `liveness`. */
export interface PeerProxyAnswer {
	peer_url: string;
	rtt_ms: number;
	peer: PeerNowPlaying;
	liveness: PeerLiveness;
	/** LINKBUILD-01: absent from an older engine. */
	peer_build?: PeerBuildVerdict;
	peer_state?: PeerAddressState | null;
	peer_address?: string | null;
	peer_previous_address?: string | null;
	peer_search_s?: number | null;
	peer_recovery_s?: number | null;
}

/** B2BREADDR-05: `connected` = the partner answers where the pairing says; `searching` = it
 * stopped answering there and the engine is looking for it; `readdressed` = found, and proven,
 * at a new address. */
export type PeerAddressState = 'connected' | 'searching' | 'readdressed';

export interface PeerReaddress {
	state: PeerAddressState;
	/** `host:port` of the partner's door as the pairing holds it now. */
	address: string | null;
	/** The address before the last readdress; null until one happened. */
	previousAddress: string | null;
	/** Seconds the engine has been searching; null unless searching. */
	searchS: number | null;
	/** Seconds from the partner's last answer at the old address to its proof at the new one. */
	recoveryS: number | null;
}

const _ADDRESS_STATES: readonly string[] = ['connected', 'searching', 'readdressed'];

function _numberOrNull(value: unknown): number | null {
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** The address state out of a proxy answer or a refusal's `detail`; null when it carries none
 * (an older engine, or no LAN pairing) or a state this page does not know. */
export function readdressOf(body: unknown): PeerReaddress | null {
	if (body === null || typeof body !== 'object') return null;
	const fields = body as Record<string, unknown>;
	const state = fields.peer_state;
	if (typeof state !== 'string' || !_ADDRESS_STATES.includes(state)) return null;
	return {
		state: state as PeerAddressState,
		address: typeof fields.peer_address === 'string' ? fields.peer_address : null,
		previousAddress:
			typeof fields.peer_previous_address === 'string' ? fields.peer_previous_address : null,
		searchS: _numberOrNull(fields.peer_search_s),
		recoveryS: _numberOrNull(fields.peer_recovery_s)
	};
}

/** Hover text for a partner that was found at a new address; null in every other state. */
export function readdressNote(
	readdress: PeerReaddress | null | undefined,
	name: string
): string | null {
	if (readdress == null || readdress.state !== 'readdressed') return null;
	const Name = name.length === 0 ? name : name[0].toUpperCase() + name.slice(1);
	const gap =
		readdress.recoveryS === null
			? ''
			: ` It took ${readdress.recoveryS} s from its last answer at the old address to its proof at the new one.`;
	return `${Name} was found again at a new address: ${readdress.address ?? 'unknown'} (it was at ${readdress.previousAddress ?? 'unknown'}).${gap}`;
}

/** Never project a playhead further than PEER_MAX_PROJECT_MS past its sample (LINKCONST-01: generated). */
export { PEER_MAX_PROJECT_MS };
/** Poll interval while a peer answers (3 Hz), and while it does not. */
export const PEER_POLL_MS = 333;
export const PEER_POLL_IDLE_MS = 2000;
/** Wait this long before asking again for an overview that failed. */
export const PEER_OVERVIEW_RETRY_MS = 5000;

export type PeerReason =
	| 'not_started'
	| 'no_peer_url'
	| 'unreachable'
	| 'peer_refused'
	| 'peer_error'
	| 'flag_off'
	| 'no_page'
	| 'stale';

export const PEER_REASON_TEXT: Readonly<Record<PeerReason, string>> = {
	not_started: 'PEER is waiting for its first answer.',
	no_peer_url: "No peer set. Put the other laptop's URL in the LINK panel.",
	unreachable: 'The other laptop does not answer at the peer URL (Wi-Fi, tunnel or listener down).',
	peer_refused: 'The other laptop refused: its Link flag is off or the peer token is wrong.',
	peer_error: 'The other laptop answered with an error.',
	flag_off: 'Ableton Link is off in this build (feature flag link.tempo_sync).',
	no_page: 'The other laptop has no Open DJ performance page open.',
	stale:
		'This engine has not heard from the other laptop within its liveness limit, so it is not shown as live.'
};

/**
 * Design audit item 9/10: the PEER row's one visible line for a reason. Plain,
 * one line, no URL and no exception text; `title` carries the full reason,
 * the raw error and the peer URL. `name` is display-safe ("Peter" or "the
 * other laptop"); `since` is "21:43" once the channel had answered before.
 */
export function peerReasonLine(
	reason: PeerReason,
	name: string,
	since: string | null,
	linkCarriesTempo: boolean,
	raw: { message: string | null; peerUrl: string | null; readdress?: PeerReaddress | null }
): { text: string; title: string } {
	const Name = name.length === 0 ? name : name[0].toUpperCase() + name.slice(1);
	const sinceText = since === null ? '' : ` since ${since}`;
	const tempo = linkCarriesTempo ? ' Link still shares tempo and beat.' : '';
	// B2BREADDR-05: no answer AND the engine is looking for the partner: say that, not only "no answer".
	const searching =
		raw.readdress?.state === 'searching' && (reason === 'unreachable' || reason === 'stale')
			? raw.readdress
			: null;
	const text: Record<PeerReason, string> = {
		not_started: `Waiting for the first answer from ${name}.`,
		no_peer_url: 'No peer set. Add the other laptop in the LINK panel.',
		unreachable: `No answer from ${name}${sinceText}.${tempo}`,
		peer_refused: `${Name} refused the connection.${tempo}`,
		peer_error: `${Name} answered with an error.${tempo}`,
		flag_off: 'Link is off in this build.',
		no_page: `${Name} has no performance page open.${tempo}`,
		stale: `No fresh answer from ${name}${sinceText}.${tempo}`
	};
	const parts = [PEER_REASON_TEXT[reason]];
	if (searching !== null) {
		const forS = searching.searchS === null ? '' : `Searching for ${searching.searchS} s. `;
		parts.unshift(
			`${forS}${Name} stopped answering at ${searching.address ?? 'its address'}, probably because its network address changed. This laptop is looking for it on the network and carries on by itself when it is found.`
		);
	}
	if (raw.message !== null) parts.push(raw.message);
	if (raw.peerUrl !== null) parts.push(`Peer URL: ${raw.peerUrl}`);
	return {
		text:
			searching !== null
				? `Looking for ${name} on this network${sinceText}.${tempo}`
				: text[reason],
		title: parts.join('\n')
	};
}

export interface PeerOnAir {
	/** true = audible on their mixer, false = not, null = the peer did not report enough to tell. */
	onAir: boolean | null;
	/** LINK-107: the tag text, saying whose output it is. */
	label: string;
	title: string;
}

/**
 * LINK-107 (the maintainer, Mon 12 Oct 2026: "I can only hear my track even though the demo DJ's track
 * says 'On air'"): the peer's ON AIR is THEIR mixer, never this laptop's output, so the tag
 * says whose it is. The demo partner has no audio at all, so its tag says it is not heard.
 */
export const PEER_ON_AIR_LABEL = 'ON AIR (THEIR LAPTOP)';
export const DEMO_ON_AIR_LABEL = 'ON AIR (DEMO, NOT HEARD)';
const PEER_OUTPUT_NOTE = "That is their laptop's output; this laptop plays only its own decks.";
const DEMO_OUTPUT_NOTE =
	'The demo partner is simulated: its mixer has this deck up, but no audio for it plays on this laptop. You hear only your own decks.';

/**
 * LINKAIR-01 (audit #6646 move 3): the other DJ's deck is ON AIR when THEIR engine says so: it
 * applies the one rule (LINK joined, their Speakers on, their mixer open; Pioneer style, several
 * decks at once) to its own decks and puts the verdict on its now-playing answer. Before, this
 * page judged their mixer alone and ignored their Speakers. A verdict the peer did not send (an
 * older build) is unknown, never a guess.
 */
export function peerDeckOnAir(
	deck: Pick<PeerDeck, 'deck' | 'on_air' | 'on_air_reason'>,
	who: string,
	demo = false
): PeerOnAir {
	const label = demo ? DEMO_ON_AIR_LABEL : PEER_ON_AIR_LABEL;
	const note = demo ? DEMO_OUTPUT_NOTE : PEER_OUTPUT_NOTE;
	const name = `${who}'s deck ${deck.deck}`;
	const reason = deck.on_air_reason ?? null;
	if (deck.on_air === true)
		return {
			onAir: true,
			label,
			title: `${name} is ON AIR: ${reason ?? 'their engine says so'}. ${note}`
		};
	if (deck.on_air === false)
		return {
			onAir: false,
			label: '',
			title: `${name} is not on air: ${reason ?? 'their engine says so'}`
		};
	return {
		onAir: null,
		label: '--',
		title: `ON AIR of ${name}: unknown, ${reason ?? 'the other laptop did not send its verdict (an older build)'}`
	};
}

/** The named reason for a failed proxy call: HTTP status plus the route's `detail.code`. */
export function peerReasonFor(status: number, code: string | null): PeerReason {
	if (status === 403) return 'flag_off';
	if (code === 'no_peer_url') return 'no_peer_url';
	if (code === 'peer_unreachable') return 'unreachable';
	if (code === 'peer_refused') return 'peer_refused';
	if (code === 'peer_no_page') return 'no_page';
	return 'peer_error';
}

/** LINKROLE-02: the engine's verdict carried forward to `nowMs`: its age plus the time since this
 * page received it, against the engine's own limit. No verdict, or one the engine called not
 * live, is never live here. */
export function peerFreshness(
	view: Pick<PeerStoreView, 'liveness' | 'livenessAtMs'>,
	nowMs: number
): { ageMs: number | null; live: boolean } {
	const verdict = view.liveness;
	if (verdict === null || verdict.age_ms === null || view.livenessAtMs === null)
		return { ageMs: null, live: false };
	const ageMs = verdict.age_ms + Math.max(0, nowMs - view.livenessAtMs);
	return { ageMs, live: verdict.live && ageMs <= verdict.max_age_ms };
}

/** LINKROLE-02: the `liveness` a refusal's `detail` carries; null when absent or malformed. */
export function livenessOf(detail: unknown): PeerLiveness | null {
	if (detail === null || typeof detail !== 'object') return null;
	const raw = (detail as Record<string, unknown>).liveness;
	if (raw === null || typeof raw !== 'object') return null;
	const { live, age_ms: age, max_age_ms: max } = raw as Record<string, unknown>;
	if (
		typeof live !== 'boolean' ||
		typeof max !== 'number' ||
		!(age === null || typeof age === 'number')
	)
		return null;
	return { live, age_ms: age, max_age_ms: max };
}

/** The deck to show: the peer's master if loaded, else the first playing, else the first loaded. */
export function primaryPeerDeck(answer: PeerNowPlaying | null): PeerDeck | null {
	if (answer === null || answer.decks.length === 0) return null;
	return (
		answer.decks.find((d) => d.is_master) ?? answer.decks.find((d) => d.playing) ?? answer.decks[0]
	);
}

function _rate(deck: PeerDeck): number {
	return deck.bpm !== null && deck.current_bpm !== null && deck.bpm > 0
		? deck.current_bpm / deck.bpm
		: 1;
}

/** The peer deck's position at `nowMs`: the sampled position plus the time since the
 * sample at the deck's tempo ratio, while playing; frozen past `PEER_MAX_PROJECT_MS`
 * and clamped to the duration. Null when the peer did not report a position. */
export function projectPeerPosition(
	deck: PeerDeck,
	sampleAtMs: number,
	nowMs: number
): number | null {
	if (deck.position_s === null) return null;
	if (!deck.playing) return deck.position_s;
	const elapsedS = Math.min(Math.max(nowMs - sampleAtMs, 0), PEER_MAX_PROJECT_MS) / 1000;
	const pos = deck.position_s + elapsedS * _rate(deck);
	return deck.duration_s === null ? pos : Math.min(pos, deck.duration_s);
}

/** The peer deck's beat at `nowMs`, same projection rule, at its current BPM. */
export function projectPeerBeat(deck: PeerDeck, sampleAtMs: number, nowMs: number): number | null {
	if (deck.beat === null) return null;
	if (!deck.playing || deck.current_bpm === null) return deck.beat;
	const elapsedMs = Math.min(Math.max(nowMs - sampleAtMs, 0), PEER_MAX_PROJECT_MS);
	return deck.beat + (elapsedMs * deck.current_bpm) / 60000;
}

/** `m:ss`. */
export function formatClock(seconds: number): string {
	const s = Math.max(0, Math.floor(seconds));
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** Fraction of the track played, for the overview playhead, or null. */
export function peerPlayheadFraction(
	positionS: number | null,
	durationS: number | null
): number | null {
	if (positionS === null || durationS === null || !(durationS > 0)) return null;
	return Math.min(1, Math.max(0, positionS / durationS));
}

export interface PeerReadout {
	text: string;
	title: string;
}

/** Every number on the PEER row with its hover title (repo rule). */
export function peerReadouts(
	deck: PeerDeck,
	positionS: number | null,
	machine: string
): {
	key: PeerReadout;
	bpm: PeerReadout;
	remaining: PeerReadout;
} {
	const key = deck.key_camelot;
	const remaining =
		positionS !== null && deck.duration_s !== null ? deck.duration_s - positionS : null;
	return {
		key: {
			text: key ?? '--',
			title:
				key === null
					? `Key of ${machine}'s deck ${deck.deck}: unknown`
					: `Key of ${machine}'s deck ${deck.deck}: ${key} (${deck.key_musical ?? '?'})`
		},
		bpm: {
			text: deck.current_bpm === null ? '--' : deck.current_bpm.toFixed(1),
			title:
				deck.current_bpm === null
					? 'Playing BPM of the peer deck: unknown'
					: `Playing BPM of ${machine}'s deck ${deck.deck}: ${deck.current_bpm.toFixed(2)} (track ${deck.bpm === null ? 'unknown' : deck.bpm.toFixed(2)})`
		},
		remaining: {
			text: remaining === null ? '--:--' : `-${formatClock(remaining)}`,
			title:
				remaining === null
					? 'Time left on the peer deck: unknown (no position or duration)'
					: `Time left on ${machine}'s deck ${deck.deck}: ${formatClock(remaining)} of ${formatClock(deck.duration_s ?? 0)}`
		}
	};
}

/** Overview hashes the page holds, keyed by stable_id. A deck needs a fetch with
 * `with_overview=1` when the server names a hash the page does not hold, or names
 * none yet (the server builds it only on request). */
export function decksNeedingOverview(
	decks: PeerDeck[],
	held: ReadonlyMap<string, string>
): string[] {
	return decks
		.filter((d) => {
			const have = held.get(d.stable_id);
			return have === undefined || (d.overview_hash !== null && d.overview_hash !== have);
		})
		.map((d) => d.stable_id);
}

export interface PeerStoreView {
	reason: PeerReason | null;
	message: string | null;
	peerUrl: string | null;
	answer: PeerNowPlaying | null;
	receivedAtMs: number | null;
	rttMs: number | null;
	/** B2BREADDR-05: the partner's address state from the last answer or refusal; null = none sent. */
	readdress?: PeerReaddress | null;
	/** LINKROLE-02: the engine's last liveness verdict (answer or refusal), and when it arrived. */
	liveness: PeerLiveness | null;
	livenessAtMs: number | null;
	/** LINKBUILD-01: the engine's verdict on the partner's build from the last answer; null = none sent. */
	peerBuild?: PeerBuildVerdict | null;
}

/** What the PEER row shows, as plain data for ui-mirror (`link_session.peer`). */
export function peerMirror(
	view: PeerStoreView,
	held: ReadonlyMap<string, string>,
	nowMs: number
): Record<string, unknown> {
	const fresh = peerFreshness(view, nowMs);
	const reason: PeerReason | null =
		view.reason ?? (view.answer !== null && !fresh.live ? 'stale' : null);
	const at = view.receivedAtMs ?? nowMs;
	return {
		live: reason === null && fresh.live,
		reason,
		reason_text: reason === null ? null : PEER_REASON_TEXT[reason],
		message: view.message,
		peer_url: view.peerUrl,
		// B2BREADDR-05: searching / readdressed, with the old and the new address (null = not sent).
		peer_state: view.readdress?.state ?? null,
		peer_address: view.readdress?.address ?? null,
		peer_previous_address: view.readdress?.previousAddress ?? null,
		peer_search_s: view.readdress?.searchS ?? null,
		peer_recovery_s: view.readdress?.recoveryS ?? null,
		machine: view.answer?.machine ?? null,
		age_ms: fresh.ageMs,
		rtt_ms: view.rttMs,
		shown_deck: primaryPeerDeck(view.answer)?.deck ?? null,
		// LINK-27: null when the peer did not report it (older peer), same as the row's dash.
		crossfader: view.answer?.crossfader ?? null,
		master_fx: view.answer?.master_fx ?? null,
		decks: (view.answer?.decks ?? []).map((d) => ({
			deck: d.deck,
			playing: d.playing,
			is_master: d.is_master,
			stable_id: d.stable_id,
			content_hash: d.content_hash,
			title: d.title,
			artist: d.artist,
			key_camelot: d.key_camelot,
			key_musical: d.key_musical,
			bpm: d.bpm,
			current_bpm: d.current_bpm,
			duration_s: d.duration_s,
			position_s: projectPeerPosition(d, at, nowMs),
			beat: projectPeerBeat(d, at, nowMs),
			overview_held: held.has(d.stable_id),
			eq: d.eq ?? null,
			filter: d.filter ?? null,
			fader: d.fader ?? null,
			crossfader_assign: d.crossfader_assign ?? null,
			stem_eq_mode: d.stem_eq_mode ?? null,
			level: d.level ?? null,
			overview_error: d.overview_error
		}))
	};
}

// ---------------------------------------------------------------- LINK-27/28 mix view

/** Hover text for any mix field the peer did not send. */
export const PEER_NOT_REPORTED = 'not reported by peer';

function _known(v: number | null | undefined): v is number {
	return typeof v === 'number' && Number.isFinite(v);
}

/** One EQ band as a bar from the center line: `offset` in -1..1 (0 = flat, -1 = kill). */
export interface PeerEqBar {
	band: 'low' | 'mid' | 'high';
	known: boolean;
	offset: number;
	title: string;
}

export type PeerFilterSide = 'lp' | 'hp' | 'off';

export interface PeerMixView {
	eq: [PeerEqBar, PeerEqBar, PeerEqBar];
	filter: { known: boolean; side: PeerFilterSide; depth: number; title: string };
	fader: { known: boolean; frac: number; title: string };
	/** Same 10-segment dB scale and color bands as the local channel meter. */
	level: { known: boolean; frac: number; band: MeterBand; title: string };
	fx: { known: boolean; chips: PeerFx[]; title: string };
	crossfader: { known: boolean; frac: number; title: string };
}

const _BAND_LABEL = { low: 'LOW', mid: 'MID', high: 'HIGH' } as const;

/** Everything the PEER row's mix strip paints, with a hover title on every value (repo rule).
 * Pure: called once per peer answer (about 3 Hz), never per frame. */
export function peerMixView(
	deck: PeerDeck,
	answer: Pick<PeerNowPlaying, 'crossfader' | 'master_fx'>,
	machine: string
): PeerMixView {
	const who = `${machine}'s deck ${deck.deck}`;
	const stems = deck.stem_eq_mode === true ? ' (knobs drive stem levels)' : '';
	const bar = (band: 'low' | 'mid' | 'high'): PeerEqBar => {
		const v = deck.eq?.[band];
		if (!_known(v))
			return {
				band,
				known: false,
				offset: 0,
				title: `${_BAND_LABEL[band]} EQ of ${who}: ${PEER_NOT_REPORTED}`
			};
		return {
			band,
			known: true,
			offset: Math.max(-1, Math.min(1, (v - 0.5) * 2)),
			title: `${_BAND_LABEL[band]} EQ of ${who}: ${v.toFixed(2)} (0.50 flat, 0 kill)${stems}`
		};
	};
	const f = deck.filter;
	let filter: PeerMixView['filter'];
	if (!_known(f))
		filter = {
			known: false,
			side: 'off',
			depth: 0,
			title: `Filter of ${who}: ${PEER_NOT_REPORTED}`
		};
	else {
		const off = Math.abs(f - 0.5) <= FILTER_DEADZONE_FRAC;
		const side: PeerFilterSide = off ? 'off' : f < 0.5 ? 'lp' : 'hp';
		filter = {
			known: true,
			side,
			depth: off ? 0 : Math.min(1, Math.abs(f - 0.5) * 2),
			title: `Filter of ${who}: ${f.toFixed(2)} (${side === 'off' ? 'bypass' : side === 'lp' ? 'low-pass' : 'high-pass'}; 0.50 bypass)`
		};
	}
	const fd = deck.fader;
	const fader = _known(fd)
		? {
				known: true,
				frac: Math.max(0, Math.min(1, fd)),
				title: `Channel fader of ${who}: ${fd.toFixed(2)} (1 = full)`
			}
		: { known: false, frac: 0, title: `Channel fader of ${who}: ${PEER_NOT_REPORTED}` };
	const lv = deck.level;
	let level: PeerMixView['level'];
	if (!_known(lv))
		level = {
			known: false,
			frac: 0,
			band: 'green',
			title: `Level of ${who}: ${PEER_NOT_REPORTED}`
		};
	else {
		const db = lv > 0 ? 20 * Math.log10(lv) : null;
		const segments = db === null ? 0 : segmentsLitFromDbfs(db);
		level = {
			known: true,
			frac: segments / 10,
			band: segments === 0 ? 'green' : segmentBand(segments),
			title: `Post-fader peak of ${who}: ${db === null || db <= METER_FLOOR_DBFS ? 'silent' : `${db.toFixed(1)} dBFS`} (updates about once a second)`
		};
	}
	const mfx = answer.master_fx;
	const fx: PeerMixView['fx'] =
		mfx === undefined || mfx === null
			? { known: false, chips: [], title: `FX on ${machine}: ${PEER_NOT_REPORTED}` }
			: mfx.length === 0
				? { known: true, chips: [], title: `FX on ${machine}: beat FX are off in its build` }
				: {
						known: true,
						chips: mfx,
						title: `Master-bus FX on ${machine}: ${mfx.map((x) => `${x.name} ${x.on ? 'ON' : 'off'}${_known(x.beats) ? `, ${x.beats} beat` : ''}${_known(x.level) ? `, level ${x.level.toFixed(2)}` : ''}`).join('; ')}`
					};
	const xf = answer.crossfader;
	const assign = deck.crossfader_assign ?? null;
	const crossfader = _known(xf)
		? {
				known: true,
				frac: Math.max(0, Math.min(1, xf)),
				title: `Crossfader on ${machine}: ${xf.toFixed(2)} (0 = full A, 1 = full B); deck ${deck.deck} is on ${assign ?? 'an unreported side'}`
			}
		: { known: false, frac: 0, title: `Crossfader on ${machine}: ${PEER_NOT_REPORTED}` };
	return { eq: [bar('high'), bar('mid'), bar('low')], filter, fader, level, fx, crossfader };
}
