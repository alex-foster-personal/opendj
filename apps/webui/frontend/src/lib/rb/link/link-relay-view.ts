/**
 * B2BRELAY-08: the B2B LINK panel's "Link relay engaged" line, pure (no Svelte, no fetch).
 *
 * Reads `GET /api/v1/link/relay` (B2BRELAY-04). The relay engages only on the multicast
 * detector's `multicast_blocked` verdict, so the line says why in the engine's own words, the
 * relay ping round trip and since when. Not engaged: no visible line (null).
 */

/** The fields of `GET /api/v1/link/relay` this view reads (structural, so this file stays pure). */
export interface LinkRelayFields {
	engaged: boolean;
	reason: string;
	engaged_for_s: number | null;
	mode: string;
	sync: string;
	verdict: { state: string; reason: string; age_s: number } | null;
	clock: { rtt_ms: number; rtt_min_ms: number; samples: number } | null;
}

export interface Readout {
	text: string;
	title: string;
}

export interface LinkRelayLine {
	headline: string;
	/** The engine's reason for engaging, verbatim. */
	why: string;
	rtt: Readout;
	since: Readout;
	title: string;
}

function ageText(seconds: number): string {
	const s = Math.max(0, Math.floor(seconds));
	if (s < 60) return `${s} s`;
	if (s < 3600) return `${Math.floor(s / 60)} min`;
	return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')} m`;
}

function rttReadout(clock: LinkRelayFields['clock']): Readout {
	if (clock === null) {
		return {
			text: 'measuring',
			title:
				'Relay ping round trip to the other laptop: no estimate yet (the relay is still collecting pings).'
		};
	}
	return {
		text: `${Math.round(clock.rtt_ms)} ms`,
		title: `Relay ping round trip to the other laptop, median over the last 60 s: ${clock.rtt_ms} ms (fastest ${clock.rtt_min_ms} ms, ${clock.samples} samples). Half of it is roughly the one-way delay the relay corrects for.`
	};
}

function sinceReadout(engagedForS: number | null, nowMs: number): Readout {
	if (engagedForS === null) return { text: '--', title: 'When the relay engaged is not known.' };
	const at = new Date(nowMs - engagedForS * 1000).toISOString().slice(0, 19) + 'Z';
	return {
		text: ageText(engagedForS),
		title: `How long the relay has carried tempo and timeline: since ${at} (UTC).`
	};
}

/** The line to show, or null while the relay is not engaged. */
export function linkRelayLine(relay: LinkRelayFields, nowMs: number): LinkRelayLine | null {
	if (!relay.engaged) return null;
	const verdict =
		relay.verdict === null
			? 'no detector verdict read yet'
			: `detector: ${relay.verdict.state}, ${relay.verdict.reason.replace(/\.+$/, '')}`;
	return {
		headline: 'Link relay engaged',
		why: relay.reason,
		rtt: rttReadout(relay.clock),
		since: sinceReadout(relay.engaged_for_s, nowMs),
		title: `Ableton Link cannot cross this network, so tempo and beat travel over the pairing instead (mode ${relay.mode}, sync ${relay.sync}). ${verdict}.`
	};
}
