/**
 * Ableton Link tempo sync, live half (LINK-10, LINK-11). The LINK button and
 * the `link_tempo` command (typed dispatcher, HTTP, `opendj link_tempo`) all
 * call `setLinkTempo`. While joined, this polls `GET /api/v1/link` and applies
 * `decideLinkStep`: the master deck follows a session tempo change, and this
 * machine proposes its own master tempo when the DJ moves it or nobody else is
 * in the session.
 *
 * Flag `link.tempo_sync` is OFF by default and fails CLOSED: the button stays
 * inert and the command is refused with the reason until the daemon says on.
 */
import { getLinkStatus, proposeLinkTempo, setLinkEnabled, type LinkStatus } from '$lib/api';
import { buildFlags } from '$lib/api/store-build.svelte';
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { deckEffectiveBpm, deckStates } from '$lib/player/state.svelte';
import { LINK_FLAG_ID, LINK_TEMPO_TOLERANCE_BPM, decideLinkStep, followRatio } from './link-tempo';
import {
	linkSessionOwnsTempo,
	noteEngineLink,
	resumeLinkSession,
	stopLinkSession
} from './link-session-lazy';
import { linkTempo, type LinkTempoView } from './link-tempo-state.svelte';

export const LINK_DISABLED_REASON =
	'Ableton Link tempo sync is off in this build (feature flag link.tempo_sync is off; see GET /api/v1/flags)';

/** Poll period while joined. Tempo only, so 4 Hz is plenty; phase is LINK-01. */
const POLL_MS = 250;

export { linkTempo, type LinkTempoView } from './link-tempo-state.svelte';

type TempoDispatch = (command: { type: 'tempo'; deck: DeckId; ratio: number }) => Promise<unknown>;
let _dispatchTempo: TempoDispatch | null = null;
let _timer: ReturnType<typeof setInterval> | null = null;
let _polling = false;
/** LINK-54: while not polling, re-read the engine this often so a LINK join or leave made
 * elsewhere (an agent's POST /api/v1/link, the CLI, another tab) shows on this page. */
const ENGINE_WATCH_MS = 2000;
let _watch: ReturnType<typeof setInterval> | null = null;
/** LINK-100: a session re-attach (`resumeLinkSession`) is in flight from the engine watch. */
let _attaching = false;
let _previousSession: number | null = null;
let _previousMaster: number | null = null;
/**
 * After acting, wait for the action to land before deciding again. A lead's
 * proposal reaches Carabiner's status a poll or two late, and a followed deck
 * may settle a hair off the target (pitch steps, range clamps); deciding on
 * either half-landed reading reads as a move and sends the tempo straight back
 * (flip-flop). Settling ends when the waited-on side reads within tolerance of
 * the target, or after SETTLE_MAX_POLLS, whichever comes first.
 */
const SETTLE_MAX_POLLS = 8;
let _settle: { kind: 'follow' | 'lead'; bpm: number; polls: number } | null = null;

/** The dispatcher hands in its own `tempo` entry point, so a follow goes
 * through the same queue, validation and pitch-range checks as a fader move. */
export function installLinkTempoDispatch(dispatch: TempoDispatch): void {
	_dispatchTempo = dispatch;
	if (_watch === null) {
		_watch = setInterval(() => {
			followEngineLink().catch((error: unknown) => {
				linkTempo.error = error instanceof Error ? error.message : String(error);
			});
		}, ENGINE_WATCH_MS);
	}
}

/** The inverse of `installLinkTempoDispatch`: stops the engine watch and any follow poll, and
 * drops the dispatcher, so an unmounted /performance page polls nothing. The engine stays joined;
 * the next install's watch re-attaches (LINK-54/LINK-100). */
export function uninstallLinkTempoDispatch(): void {
	if (_watch !== null) clearInterval(_watch);
	_watch = null;
	_stopPolling();
	_dispatchTempo = null;
}

/**
 * LINK-54: adopt the engine's LINK state. Joined elsewhere (or still joined across a page
 * reload): re-attach the B2B session first (LINK-100, `resumeLinkSession`: the engine's role,
 * no engine writes), then start the same poll a JOIN starts (without posting again), which
 * stands down because the session owns tempo. Left elsewhere: stop as LEAVE does. Exported
 * as a seam.
 */
export async function followEngineLink(): Promise<void> {
	if (_polling || _attaching || !linkTempoAvailable()) return;
	const status = await getLinkStatus();
	if (status.enabled && _timer === null) {
		_publish(status);
		linkTempo.last_step = null;
		// One attach at a time: the next 2 s tick must not restart a warm-up in flight.
		_attaching = true;
		try {
			await resumeLinkSession();
		} finally {
			_attaching = false;
		}
		if (_timer !== null) return; // a LINK press on this page started the poll meanwhile
		await _poll();
		_timer = setInterval(() => void _poll(), POLL_MS);
	} else if (!status.enabled && _timer !== null) {
		_stopPolling();
		stopLinkSession();
		_publish(status);
	} else {
		_publish(status);
	}
}

export function linkTempoAvailable(): boolean {
	void buildFlags.load();
	return buildFlags.flag(LINK_FLAG_ID)?.enabled === true;
}

export function linkTempoView(): LinkTempoView {
	return { available: buildFlags.flag(LINK_FLAG_ID)?.enabled === true, ...linkTempo };
}

function _masterDeck(): DeckId | null {
	return (
		DECK_IDS.find((deck) => deckStates[deck].is_master && deckStates[deck].stable_id !== null) ??
		null
	);
}

function _publish(status: LinkStatus): void {
	noteEngineLink(status);
	linkTempo.enabled = status.enabled;
	linkTempo.connected = status.connected;
	linkTempo.peers = status.peers;
	linkTempo.session_bpm = status.bpm;
	linkTempo.error = status.error;
}

async function _poll(): Promise<void> {
	if (_polling) return;
	_polling = true;
	try {
		const status = await getLinkStatus();
		_publish(status);
		if (!status.enabled) {
			// Left elsewhere (agent, CLI, another tab): stand down exactly as LEAVE does.
			_stopPolling();
			stopLinkSession();
			return;
		}
		// B2B on (link-session.svelte.ts): the session drives tempo AND phase; this tempo-only rule stands down.
		if (linkSessionOwnsTempo()) return;
		if (!status.connected || status.bpm === null || status.peers === null) return;
		const deck = _masterDeck();
		const masterBpm = deck === null ? null : deckEffectiveBpm(deck);
		if (_settle !== null) {
			_settle.polls += 1;
			const waited = _settle.kind === 'lead' ? status.bpm : masterBpm;
			const landed = waited !== null && Math.abs(waited - _settle.bpm) <= LINK_TEMPO_TOLERANCE_BPM;
			// Only the waited-on side becomes the new baseline, so a move on the
			// other side while settling still reads as a move afterwards.
			if (_settle.kind === 'lead') _previousSession = status.bpm;
			else _previousMaster = masterBpm;
			if (landed || _settle.polls >= SETTLE_MAX_POLLS) _settle = null;
			return;
		}
		const step = decideLinkStep({
			sessionBpm: status.bpm,
			previousSessionBpm: _previousSession,
			peers: status.peers,
			masterBpm,
			previousMasterBpm: _previousMaster
		});
		linkTempo.last_step = step.kind;
		if (step.kind === 'follow' && deck !== null && masterBpm !== null) {
			if (_dispatchTempo === null) throw new Error('Link follow has no tempo dispatcher installed');
			await _dispatchTempo({
				type: 'tempo',
				deck,
				ratio: followRatio(step.bpm, masterBpm, deckStates[deck].pitch)
			});
			_previousMaster = step.bpm;
			_settle = { kind: 'follow', bpm: step.bpm, polls: 0 };
		} else {
			if (step.kind === 'lead') {
				await proposeLinkTempo(step.bpm);
				_settle = { kind: 'lead', bpm: step.bpm, polls: 0 };
			}
			_previousMaster = masterBpm;
		}
		_previousSession = step.kind === 'lead' ? step.bpm : status.bpm;
	} catch (error) {
		// A follow the deck cannot take (outside its pitch range) or a dropped
		// sidecar is shown on the button, never swallowed.
		linkTempo.error = error instanceof Error ? error.message : String(error);
	} finally {
		_polling = false;
	}
}

function _stopPolling(): void {
	if (_timer !== null) clearInterval(_timer);
	_timer = null;
	_previousSession = null;
	_previousMaster = null;
	_settle = null;
}

/** Join or leave the Link session. Refused with the reason when the flag is
 * off or Carabiner is not answering; a refused join leaves nothing running. */
export async function setLinkTempo(enabled: boolean): Promise<LinkTempoView> {
	if (!linkTempoAvailable()) throw new Error(LINK_DISABLED_REASON);
	_stopPolling();
	if (!enabled) stopLinkSession();
	const status = await setLinkEnabled(enabled);
	_publish(status);
	linkTempo.last_step = null;
	if (enabled) {
		await _poll();
		_timer = setInterval(() => void _poll(), POLL_MS);
	}
	return linkTempoView();
}

/** Test seam: one poll, as the timer runs it. */
export async function _pollLinkForTests(): Promise<void> {
	await _poll();
}

/** Test seam: whether the LINK-54 engine watch or the follow poll holds a timer. */
export function _linkTimersActiveForTests(): { watch: boolean; poll: boolean } {
	return { watch: _watch !== null, poll: _timer !== null };
}

/** Test seam. */
export function _resetLinkTempoForTests(): void {
	_stopPolling();
	stopLinkSession();
	_attaching = false;
	if (_watch !== null) clearInterval(_watch);
	_watch = null;
	_dispatchTempo = null;
	Object.assign(linkTempo, {
		enabled: false,
		connected: false,
		peers: null,
		session_bpm: null,
		last_step: null,
		error: null
	});
}
