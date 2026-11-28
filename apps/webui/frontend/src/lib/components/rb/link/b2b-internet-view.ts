/**
 * B2BNET-10..12: pure view logic for "Pair over the internet" (no Svelte, no fetch), so the node
 * unit tests cover every state's copy and the countdown.
 *
 * The engine names the state (`GET /api/v1/b2b/internet` -> `state`, `state_reason`); this file
 * only words it. An unknown state throws rather than render as fine. Unlike the LAN invite
 * (B2BPAIR-08, no timer), an internet invite has the relay's 12 h time-box, so it shows a
 * countdown read from the engine's `expires_at`.
 */
import { formatTypedCode } from './b2b-pairing-view';

export type InternetState =
	| 'unconfigured'
	| 'idle'
	| 'inviting'
	| 'expired'
	| 'burned'
	| 'connecting'
	| 'waiting_for_partner'
	| 'connected'
	| 'relay_unreachable';

/** The fields of `GET /api/v1/b2b/internet` this view reads (structural, so this file stays pure). */
export interface InternetStatusFields {
	relay_url: string | null;
	paired: boolean;
	peer_label: string | null;
	invite: {
		code: string;
		open: boolean;
		attempts_left: number;
		expires_at: string;
		expires_in_s: number;
	} | null;
	channel: { connected_since: string | null } | null;
	state: string;
	state_reason: string | null;
}

export type InternetTone = 'idle' | 'wait' | 'ok' | 'bad';

export interface Readout {
	text: string;
	title: string;
}

export interface InternetCard {
	state: InternetState;
	/** Unconfigured relay: the control renders inert with `title` naming the setting. */
	inert: boolean;
	tone: InternetTone;
	headline: string;
	/** The engine's own reason, verbatim; null when it gave none. */
	detail: string | null;
	title: string;
	/** A code that still pairs; null otherwise (an expired or burned code is never shown as usable). */
	code: string | null;
	countdown: Readout | null;
	since: Readout | null;
	actions: { invite: boolean; cancel: boolean; join: boolean; forget: boolean };
}

const NONE = { invite: false, cancel: false, join: false, forget: false };
/** The relay's invite time-box (cloud--b2b-relay wrangler.jsonc INVITE_TTL_MS), for the hover only. */
const TIME_BOX_TEXT = 'The relay closes an internet invite 12 h after it opens.';

/** Seconds -> `11 h 59 m`, `1 m 30 s`, `12 s`; never negative. */
export function formatCountdown(seconds: number): string {
	const s = Math.max(0, Math.floor(seconds));
	const h = Math.floor(s / 3600);
	const m = Math.floor((s % 3600) / 60);
	const rest = s % 60;
	if (h > 0) return `${h} h ${String(m).padStart(2, '0')} m`;
	if (m > 0) return `${m} m ${String(rest).padStart(2, '0')} s`;
	return `${rest} s`;
}

/** Age in seconds -> `42 s`, `19 min`, `2 h 05 m`. */
function formatAge(seconds: number): string {
	const s = Math.max(0, Math.floor(seconds));
	if (s < 60) return `${s} s`;
	if (s < 3600) return `${Math.floor(s / 60)} min`;
	return formatCountdown(s);
}

function countdown(expiresAt: string, nowMs: number): Readout {
	const left = (Date.parse(expiresAt) - nowMs) / 1000;
	return {
		text: formatCountdown(left),
		title: `Time left before this code stops working: at ${expiresAt} (UTC). ${TIME_BOX_TEXT} Then make a new code.`
	};
}

function since(connectedSince: string | null, nowMs: number): Readout | null {
	if (connectedSince === null) return null;
	return {
		text: formatAge((nowMs - Date.parse(connectedSince)) / 1000),
		title: `How long this sealed session through the relay has been up: since ${connectedSince} (UTC)`
	};
}

/** What the card shows for one engine answer at `nowMs` (epoch ms). */
export function internetCard(status: InternetStatusFields, nowMs: number): InternetCard {
	const state = status.state as InternetState;
	const reason = status.state_reason;
	const name = status.peer_label || 'the other laptop';
	const base = { state, inert: false, detail: reason, code: null, countdown: null, since: null };
	switch (state) {
		case 'unconfigured':
			return {
				...base,
				inert: true,
				tone: 'idle',
				headline: 'Pair over the internet',
				title: `Not available: ${reason ?? 'no relay URL is set'}`,
				actions: NONE
			};
		case 'idle':
			return {
				...base,
				tone: 'idle',
				headline: 'Pair over the internet',
				title:
					'Make a code for a DJ on another network, or type theirs. Pairs through the relay, which only sees encrypted traffic.',
				actions: { ...NONE, invite: true, join: true }
			};
		case 'inviting': {
			const invite = status.invite;
			if (invite === null) throw new Error('state inviting with no invite in the answer');
			return {
				...base,
				tone: 'wait',
				headline: 'Waiting for the other DJ to type this code',
				title: `Read or send this code to the other DJ. ${invite.attempts_left} wrong tries left before it burns.`,
				code: invite.code,
				countdown: countdown(invite.expires_at, nowMs),
				actions: { ...NONE, cancel: true }
			};
		}
		case 'expired':
			return {
				...base,
				tone: 'bad',
				headline: 'This code expired',
				title: `${TIME_BOX_TEXT} Make a new code.`,
				actions: { ...NONE, invite: true, join: true }
			};
		case 'burned':
			return {
				...base,
				tone: 'bad',
				headline: 'This code is burned',
				title: 'Too many wrong tries closed it. Make a new code.',
				actions: { ...NONE, invite: true, join: true }
			};
		case 'connecting':
			return {
				...base,
				tone: 'wait',
				headline: 'Connecting to the relay...',
				title: 'Opening the encrypted room on the relay.',
				actions: { ...NONE, forget: true }
			};
		case 'waiting_for_partner':
			return {
				...base,
				tone: 'wait',
				headline: `Waiting for ${name} on the relay`,
				title: 'This laptop is on the relay; the other one is not connected yet. Nothing to press.',
				actions: { ...NONE, forget: true }
			};
		case 'connected':
			return {
				...base,
				tone: 'ok',
				headline: `Connected via relay to ${name}`,
				title:
					'Paired over the internet: door messages travel sealed through the relay, which sees sizes and timing only.',
				since: since(status.channel?.connected_since ?? null, nowMs),
				actions: { ...NONE, forget: true }
			};
		case 'relay_unreachable':
			return {
				...base,
				tone: 'bad',
				headline: 'Relay unreachable',
				title:
					`The relay at ${status.relay_url ?? 'the configured URL'} did not answer. ${reason ?? ''}`.trim(),
				actions: status.paired ? { ...NONE, forget: true } : { ...NONE, invite: true, join: true }
			};
		default: {
			const unknown: never = state;
			throw new Error(`Unhandled internet pairing state: ${String(unknown)}`);
		}
	}
}

const ERROR_COPY: Record<string, string> = {
	relay_unconfigured: 'No relay is set on this laptop.',
	relay_unreachable: 'The relay did not answer.',
	relay_refused: 'The relay refused.',
	bad_code_format: 'An internet code is a number then 6 letters or digits, like 12-K7Q-4MX.',
	wrong_code: 'Wrong code. Check it with the other DJ and try again.',
	invite_closed: 'That code is closed: used, cancelled, burned or expired. Ask for a new one.',
	no_inviter_found:
		'Nobody is holding that code open on the relay. Ask the other DJ to make a new one.',
	own_invite_code: "That's your own code. Send it to the other DJ.",
	already_paired: 'Already paired over the internet. Forget that partner first.',
	peer_unreachable: 'The other laptop did not answer through the relay.',
	rate_limited: 'Too many codes from this network. Wait a few minutes.',
	too_many_open_invites: 'This network already holds its share of open codes. Cancel one first.',
	no_nameplate: 'The relay has no free codes right now.',
	busy: 'Someone else is typing that code right now. Try again in a minute.'
};

/** A refusal as shown: the sentence, with the engine's code kept visible as the named reason. */
export function internetErrorText(code: string | null | undefined, message: string): string {
	const sentence = (code && ERROR_COPY[code]) || message;
	return code ? `${sentence} (${code})` : sentence;
}

/** What was typed -> `12-K7Q-4MX` as far as typed: the nameplate digits, then the LAN code's form. */
export function formatInternetCode(typed: string): string {
	const match = /^\s*(\d{1,4})[\s-]*(.*)$/.exec(typed);
	if (match === null) return formatTypedCode(typed);
	const rest = formatTypedCode(match[2]);
	return rest === '' ? match[1] : `${match[1]}-${rest}`;
}

export function internetCodeComplete(formatted: string): boolean {
	return /^\d{1,4}-[0-9A-Z]{3}-[0-9A-Z]{3}$/.test(formatted);
}
