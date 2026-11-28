/**
 * B2BPAIR-01..03: pure view logic for the B2B pairing card (no Svelte, no fetch), so the
 * node unit tests cover the copy and the typed-code rules.
 *
 * Copy never names a hostname, IP or port (LINK-34): the peer is its label, the path
 * is the LINK PATHS kind.
 */

export const CODE_LENGTH = 6;
export const INERT_TOOLTIP = 'not implemented - see PARITY-TODO';
const CROCKFORD = /^[0-9A-HJKMNP-TV-Z]$/;
const LOOKALIKE: Record<string, string> = { I: '1', L: '1', O: '0' };

/** What the joiner typed -> the canonical 6 characters as far as typed, formatted `K7Q-4MX`. */
export function formatTypedCode(typed: string): string {
	const chars = [...typed.toUpperCase()]
		.map((ch) => LOOKALIKE[ch] ?? ch)
		.filter((ch) => CROCKFORD.test(ch))
		.slice(0, CODE_LENGTH);
	return chars.length > 3
		? `${chars.slice(0, 3).join('')}-${chars.slice(3).join('')}`
		: chars.join('');
}

export function codeComplete(formatted: string): boolean {
	return formatted.replace('-', '').length === CODE_LENGTH;
}

/** B2BPAIR-07: the typed code is the one this laptop is showing under INVITE (that code is for
 * the OTHER DJ to type; accepting it here can never pair). Compared canonically, so case,
 * separators and I/L/O look-alikes match as the engine's own check does. */
export function isOwnInviteCode(typed: string, shownInviteCode: string | null): boolean {
	if (shownInviteCode === null) return false;
	const mine = formatTypedCode(typed);
	return codeComplete(mine) && mine === formatTypedCode(shownInviteCode);
}

const PATH_LABELS: Record<string, string> = {
	bridge: 'cable (Thunderbolt Bridge)',
	wired: 'wired LAN',
	wifi: 'Wi-Fi',
	vpn: 'VPN'
};

export function pathLabel(path: string | null | undefined): string {
	return path ? (PATH_LABELS[path] ?? path) : '--';
}

/** B2BREADDR-05: the fields of `GET /api/v1/b2b/pairing` the address line reads (all optional:
 * an older engine sends none). */
export interface PeerStateFields {
	paired?: boolean;
	peer_label?: string | null;
	peer_state?: string | null;
	peer_address?: string | null;
	peer_previous_address?: string | null;
	peer_search_s?: number | null;
	peer_recovery_s?: number | null;
	peer_refused?: number | null;
}

export interface PeerStateLine {
	tone: 'searching' | 'readdressed';
	/** The sentence. Never an address (LINK-34): those are in `title`. */
	text: string;
	/** The one number, shown beside the sentence with `secondsTitle` as its hover. */
	seconds: string | null;
	secondsTitle: string;
	title: string;
}

/** The paired card's line while the partner is being searched for, or after it was found at a
 * new address; null while it simply answers (and for an engine that reports no state). */
export function peerStateLine(pairing: PeerStateFields | null | undefined): PeerStateLine | null {
	if (!pairing || pairing.paired !== true) return null;
	const name = pairing.peer_label || 'the other laptop';
	const refused = pairing.peer_refused ?? 0;
	const refusedText =
		refused > 0
			? ` ${refused} other device${refused === 1 ? '' : 's'} answered to its name and could not prove the pairing, so ${refused === 1 ? 'it was' : 'they were'} ignored.`
			: '';
	if (pairing.peer_state === 'searching') {
		const s = pairing.peer_search_s;
		return {
			tone: 'searching',
			text: `Looking for ${name} on this network...`,
			seconds: typeof s === 'number' ? `${Math.round(s)} s` : null,
			secondsTitle: `Seconds since ${name} stopped answering and this laptop started looking for it`,
			title: `${name} stopped answering at ${pairing.peer_address ?? 'its address'}, probably because its network address changed. This laptop is looking for it and carries on by itself when it is found; nothing to press.${refusedText}`
		};
	}
	if (pairing.peer_state === 'readdressed') {
		const s = pairing.peer_recovery_s;
		return {
			tone: 'readdressed',
			text: `${name} changed address and was found again.`,
			seconds: typeof s === 'number' ? `${s} s` : null,
			secondsTitle: `Seconds between ${name}'s last answer at the old address and its proof at the new one`,
			title: `Was at ${pairing.peer_previous_address ?? 'unknown'}, now at ${pairing.peer_address ?? 'unknown'}. It proved the pairing again before this laptop used the new address.${refusedText}`
		};
	}
	return null;
}

const ERROR_COPY: Record<string, string> = {
	bad_code_format: 'A code is 6 letters or digits, like K7Q-4MX.',
	wrong_code: 'Wrong code. Check it with the other DJ and try again.',
	invite_closed: 'That invite is closed. Ask for a new one.',
	own_invite_code:
		"That's your own code. Send it to the other DJ, or paste the code they give you.",
	no_inviter_found:
		'No Open DJ with an open invite was found on this network. Same Wi-Fi, cable or LAN?',
	mdns_unavailable: 'Network discovery is not available on this computer.',
	peer_unreachable: 'The other laptop stopped answering. Try again.',
	bad_seal: 'Pairing was interrupted. Try again with a new code.'
};

/** The user-facing sentence for a refusal code; unknown codes say so rather than guess. */
export function errorCopy(code: string | null | undefined, fallback: string): string {
	return (code && ERROR_COPY[code]) || fallback;
}
