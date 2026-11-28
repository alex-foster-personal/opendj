/**
 * B2B Link panel, pure half for the panel-only parts (LINK-32 transport rows,
 * LINK-33 drag clamp). Kept out of link-view.ts so the top bar's first paint
 * (which imports link-view) does not carry code only the lazily loaded panel
 * uses. No Svelte, no DOM, no globals.
 */

// ------------------------------------------------------------ LINK-32 / LINK-50 transports

type Tri = 'yes' | 'no' | 'unknown';

/** The shape of GET /api/v1/link/transports this view reads (structural, so this file stays pure). */
export interface LinkTransportAnswer {
	transports: ReadonlyArray<{
		id: 'bridge' | 'wired' | 'wifi' | 'internet';
		label: string;
		available: boolean;
		/** Deprecated alias of peer_channel. */
		in_use: Tri;
		/** The HTTP route to the PEER row's laptop leaves on this path. */
		peer_channel: Tri;
		/** Ableton Link peers are heard on this path (unknown = cannot be measured; never a guess). */
		link: Tri;
		link_nodes: number | null;
		link_note: string;
		rtt_ms: number | null;
		rtt_p90_ms: number | null;
		rtt_samples: number;
		note: string;
	}>;
	peer: { reason: string; kind: string | null };
	link_reach: { state: 'heard' | 'none_heard' | 'unknown'; reason: string };
	warnings: ReadonlyArray<{ code: string; severity: 'warn' | 'info'; text: string; title: string }>;
}

export type LinkTransportTone = 'in-use' | 'available' | 'unavailable';

export interface LinkTransportRow {
	id: string;
	label: string;
	/** Link first ("Link peers here", "no Link peers", "Link: unknown"), then " + peer info" on the peer channel's row. */
	status: string;
	/** 'in-use' = Link peers are heard on this path. */
	tone: LinkTransportTone;
	title: string;
	/** Set on the one row the peer channel (PEER row HTTP) uses, for a separate badge. */
	channel: { text: string; title: string } | null;
	/** Peer channel round trip p50 (p90 and sample count in the title), on the peer channel's row only. */
	rtt: { text: string; title: string } | null;
}

function linkStatus(t: LinkTransportAnswer['transports'][number]): string {
	if (!t.available && t.id !== 'internet') return 'not available';
	if (t.link === 'yes') return `Link peers here (${t.link_nodes ?? 0})`;
	if (t.link === 'unknown') return 'Link: unknown';
	return t.id === 'internet' ? 'Link cannot cross' : 'no Link peers';
}

/**
 * One row per possible path, with the two answers kept apart: where Ableton
 * Link peers are heard (`link`, the row's tone) and whether the PEER row's
 * HTTP channel uses this path (`channel`). `unknown` stays `unknown`.
 */
export function linkTransportRows(answer: LinkTransportAnswer): LinkTransportRow[] {
	return answer.transports.map((t) => {
		const onChannel = t.peer_channel === 'yes';
		const status = linkStatus(t) + (onChannel ? ' + peer info' : '');
		const tone: LinkTransportTone =
			t.link === 'yes' ? 'in-use' : t.available ? 'available' : 'unavailable';
		const channelLine =
			t.peer_channel === 'unknown'
				? ` Peer info path: unknown. ${answer.peer.reason}`
				: onChannel
					? ` Peer info (the PEER row's laptop) goes this way.`
					: '';
		return {
			id: t.id,
			label: t.label,
			status,
			tone,
			title: `${t.label}: ${t.note} Link: ${t.link_note}${channelLine}`,
			channel: onChannel
				? {
						text: 'peer info',
						title: `Track info and shouts reach the other laptop this way. ${answer.peer.reason}`
					}
				: null,
			rtt:
				!onChannel || t.rtt_ms === null
					? null
					: {
							text: `${t.rtt_ms.toFixed(1)} ms`,
							title: `Round trip to the peer laptop's Open DJ: median (p50) ${t.rtt_ms.toFixed(2)} ms, p90 ${t.rtt_p90_ms === null ? '-' : t.rtt_p90_ms.toFixed(2)} ms over the last ${t.rtt_samples} TCP connects, measured by this laptop's engine. This is the peer info channel; Link's own packets are not timed.`
						}
		};
	});
}

/** Panel warning lines (peer info off the local network, macOS Local Network block, Link alone), worst first. */
export function linkTransportWarnings(
	answer: LinkTransportAnswer
): { text: string; title: string; severity: 'warn' | 'info' }[] {
	return [...answer.warnings]
		.sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'warn' ? -1 : 1))
		.map((w) => ({ text: w.text, title: w.title, severity: w.severity }));
}

// ------------------------------------------------------------ LINK-33 drag

export const LINK_PANEL_MARGIN_PX = 8;

/**
 * Where the dragged panel's top-left goes: its position at drag start plus the
 * pointer's travel, clamped so the whole panel (or its top-left, if it is
 * larger than the viewport) stays on screen with a margin.
 */
export function dragPanelPosition(
	start: { x: number; y: number },
	delta: { dx: number; dy: number },
	size: { width: number; height: number },
	viewport: { width: number; height: number }
): { x: number; y: number } {
	const clamp = (v: number, span: number, limit: number): number =>
		Math.max(
			LINK_PANEL_MARGIN_PX,
			Math.min(v, Math.max(LINK_PANEL_MARGIN_PX, limit - span - LINK_PANEL_MARGIN_PX))
		);
	return {
		x: Math.round(clamp(start.x + delta.dx, size.width, viewport.width)),
		y: Math.round(clamp(start.y + delta.dy, size.height, viewport.height))
	};
}

/** One line under the list when Link's own path cannot be measured (never a guess), else null. */
export function linkTransportUnknownLine(
	answer: LinkTransportAnswer
): { text: string; title: string } | null {
	if (answer.link_reach.state === 'unknown')
		return { text: 'Link path: unknown', title: answer.link_reach.reason };
	if (answer.transports.some((t) => t.peer_channel === 'unknown'))
		return { text: 'Peer info path: unknown', title: answer.peer.reason };
	return null;
}
