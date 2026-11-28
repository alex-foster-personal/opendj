/**
 * B2BMCAST-04: the B2B panel's "this network is blocking Link" notice, pure half.
 * Turns GET /api/v1/b2b/multicast into what the notice shows. The backend owns the
 * copy (headline, text, fixes, title); this module only shapes it and adds the one
 * number, never rewords it. No Svelte, no DOM, no globals.
 */

/** Poll interval while the panel is open (the backend measures continuously; this only reads). */
export const B2B_MULTICAST_POLL_MS = 5000;

/** The shape of GET /api/v1/b2b/multicast this view reads (structural, so this file stays pure). */
export interface B2bMulticastAnswer {
	hold_s: number;
	link: { state: string; reason: string; for_s: number | null; remaining_s: number | null };
	message: null | {
		code: 'multicast_blocked' | 'link_off_remote';
		severity: 'warn' | 'info';
		headline: string;
		text: string;
		fixes: readonly string[];
		title: string;
	};
}

type B2bMulticastSeverity = 'warn' | 'info';

export interface B2bMulticastNotice {
	code: string;
	severity: B2bMulticastSeverity;
	headline: string;
	text: string;
	fixes: string[];
	/** The backend's evidence, for the notice's hover. */
	title: string;
	/** "0 Link peers for 43 s" while Link is named blocked; null otherwise. */
	count: { text: string; title: string } | null;
}

function noticeSeverity(severity: string): B2bMulticastSeverity {
	if (severity === 'warn') return 'warn';
	if (severity === 'info') return 'info';
	throw new Error(`b2b multicast: unknown message severity ${JSON.stringify(severity)}`);
}

function zeroPeersCount(answer: B2bMulticastAnswer): B2bMulticastNotice['count'] {
	if (answer.link.state !== 'multicast_blocked') return null;
	const hold = `The notice appears once that has held for ${answer.hold_s} s (Link drops a silent peer after 5 s, plus margin).`;
	if (answer.link.for_s === null) {
		return {
			text: '0 Link peers, duration unknown',
			title: `This laptop's Carabiner counts 0 Link peers, but how long that has held was not measured. ${hold}`
		};
	}
	return {
		text: `0 Link peers for ${Math.round(answer.link.for_s)} s`,
		title: `This laptop's Carabiner has counted 0 other Link peers continuously for ${answer.link.for_s.toFixed(1)} s (its own status poll, not this panel). ${hold}`
	};
}

/** The notice to show, or null when the backend has nothing to tell the DJ (`message` null). */
export function b2bMulticastNotice(answer: B2bMulticastAnswer): B2bMulticastNotice | null {
	const message = answer.message;
	if (message === null) return null;
	return {
		code: message.code,
		severity: noticeSeverity(message.severity),
		headline: message.headline,
		text: message.text,
		fixes: [...message.fixes],
		title: message.title,
		count: zeroPeersCount(answer)
	};
}
