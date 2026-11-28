/**
 * Issue #10119: Mixer Mode (internal or external) and the saved deck to
 * output-pair map, as pure functions.
 *
 * rekordbox Preferences > Audio has Mixer Mode: Internal (the software mixer)
 * or External (a hardware mixer, each deck on its own output channel pair).
 * The external routing used to exist only as the `?extroute=1:1,2:7` URL
 * query; it is now a saved setting, and the query still overrides it for one
 * page load. The engine reads `resolveExternalRouting` once per graph build,
 * so a change while decks play applies on the next engine start, never as a
 * mid-set rebuild.
 */

import type { DeckId } from '$lib/rb/deck-id';

export type MixerMode = 'internal' | 'external';

/** Highest 1-based output channel a saved pair may use (USB 31/32). */
export const EXTERNAL_OUTPUT_MAX_CHANNEL = 32;

/** Saved map: deck ('1'..'4', JSON keys) to the 1-based LEFT channel of its pair. */
export type ExternalOutputs = Partial<Record<'1' | '2' | '3' | '4', number>>;

const _DECK_KEYS = ['1', '2', '3', '4'] as const;

export function isMixerMode(value: unknown): value is MixerMode {
	return value === 'internal' || value === 'external';
}

/**
 * Why a saved map is malformed, or null when it is valid: decks 1-4 only,
 * each left channel an odd integer within 1..31 (its pair ends at 32 at most),
 * no two decks on one pair.
 */
export function externalOutputsProblem(value: unknown): string | null {
	if (value === null || typeof value !== 'object' || Array.isArray(value)) {
		return 'external_outputs must be an object of deck to left channel';
	}
	const seen = new Map<number, string>();
	for (const [deck, left] of Object.entries(value as Record<string, unknown>)) {
		if (!(_DECK_KEYS as readonly string[]).includes(deck)) {
			return `external_outputs: deck '${deck}' is not 1-4`;
		}
		if (typeof left !== 'number' || !Number.isInteger(left)) {
			return `external_outputs: deck ${deck} left channel must be an integer, got ${String(left)}`;
		}
		if (left < 1 || left + 1 > EXTERNAL_OUTPUT_MAX_CHANNEL) {
			return `external_outputs: deck ${deck} left channel ${left} is outside 1..${EXTERNAL_OUTPUT_MAX_CHANNEL - 1}`;
		}
		if (left % 2 !== 1) {
			return `external_outputs: deck ${deck} left channel ${left} must be odd (a pair starts on 1, 3, 5 ...)`;
		}
		const other = seen.get(left);
		if (other !== undefined) {
			return `external_outputs: decks ${other} and ${deck} share the pair ${usbPairLabel(left)}`;
		}
		seen.set(left, deck);
	}
	return null;
}

/** A copy of a valid saved map; throws with the problem otherwise. */
export function validateExternalOutputs(value: unknown): ExternalOutputs {
	const problem = externalOutputsProblem(value);
	if (problem !== null) throw new Error(problem);
	const out: ExternalOutputs = {};
	for (const deck of _DECK_KEYS) {
		const left = (value as ExternalOutputs)[deck];
		if (left !== undefined) out[deck] = left;
	}
	return out;
}

/**
 * The `?extroute=` value syntax (`deck:usbLeft`, comma separated) as a deck
 * map. Throws on any malformed segment: a half-applied routing would send a
 * deck to the wrong soundcard channel. An empty value is no routing.
 */
function parseExtrouteValue(raw: string): Map<DeckId, number> | null {
	if (raw === '') return null;
	const routing = new Map<DeckId, number>();
	for (const part of raw.split(',')) {
		const match = part.match(/^([1-4]):(\d{1,2})$/);
		if (match === null) {
			throw new Error(`extroute: bad segment '${part}' (want deck:usbLeft, e.g. 1:1,2:7)`);
		}
		const deck = Number(match[1]) as DeckId;
		const usbLeft = Number(match[2]);
		if (usbLeft < 1) throw new Error(`extroute: usbLeft must be >= 1 in '${part}'`);
		if (routing.has(deck)) throw new Error(`extroute: deck ${deck} routed twice`);
		routing.set(deck, usbLeft);
	}
	return routing;
}

/**
 * The same `deck:usbLeft` syntax as a saved map (the CLI and the
 * `mixer_mode` command take it), validated like a saved map; '' clears it.
 */
export function parseExternalOutputsSpec(spec: string): ExternalOutputs {
	const routing = parseExtrouteValue(spec.trim());
	const outputs: ExternalOutputs = {};
	for (const [deck, left] of routing ?? []) outputs[String(deck) as '1'] = left;
	return validateExternalOutputs(outputs);
}

/** The `deck:usbLeft,...` spec `parseExternalOutputsSpec` reads, in deck order ('' when empty). */
export function externalOutputsSpec(outputs: ExternalOutputs): string {
	return _DECK_KEYS
		.flatMap((deck) => {
			const left = outputs[deck];
			return left === undefined ? [] : [`${deck}:${left}`];
		})
		.join(',');
}

function externalOutputsToRouting(outputs: ExternalOutputs): Map<DeckId, number> | null {
	const routing = new Map<DeckId, number>();
	for (const deck of _DECK_KEYS) {
		const left = outputs[deck];
		if (left !== undefined) routing.set(Number(deck) as DeckId, left);
	}
	return routing.size === 0 ? null : routing;
}

/**
 * Issue #16021: true when Mixer Mode is external with at least one saved deck
 * pair (the routing a graph build would wire). A controller's automatic djio
 * redirect yields to it.
 */
export function hasSavedExternalRouting(input: {
	mode: MixerMode;
	outputs: ExternalOutputs;
}): boolean {
	return (
		input.mode === 'external' &&
		externalOutputsToRouting(validateExternalOutputs(input.outputs)) !== null
	);
}

interface ExternalRoutingResolution {
	routing: Map<DeckId, number> | null;
	/** url: `?extroute=` for this page load (not saved); saved: external mode's map. */
	source: 'url' | 'saved' | null;
}

/**
 * The external routing a graph build wires: the URL `?extroute=` when the
 * page names it (one load, never saved), else the saved map when the mode is
 * external, else none. The engine calls this at build time only.
 */
export function resolveExternalRouting(input: {
	search: string;
	mode: MixerMode;
	outputs: ExternalOutputs;
}): ExternalRoutingResolution {
	const raw = new URLSearchParams(input.search).get('extroute');
	if (raw !== null && raw !== '') return { routing: parseExtrouteValue(raw), source: 'url' };
	if (input.mode === 'external') {
		const routing = externalOutputsToRouting(validateExternalOutputs(input.outputs));
		return { routing, source: routing === null ? null : 'saved' };
	}
	return { routing: null, source: null };
}

/** `USB 1/2` style label for the pair whose left channel is `left`. */
export function usbPairLabel(left: number): string {
	return `USB ${left}/${left + 1}`;
}

/** Output channels a routing needs: the right channel of its highest pair. */
function externalRoutingNeededChannels(routing: ReadonlyMap<DeckId, number>): number {
	return Math.max(...[...routing.values()].map((left) => left + 1));
}

/**
 * The "needs N output channels" refusal when the output device has fewer
 * channels than the routing's highest pair, else null. The graph build
 * throws this text; the I/O panel shows it, never a silent fallback.
 */
export function externalRoutingChannelError(
	routing: ReadonlyMap<DeckId, number> | null,
	availableChannels: number
): string | null {
	if (routing === null || routing.size === 0) return null;
	const needed = externalRoutingNeededChannels(routing);
	if (availableChannels >= needed) return null;
	return (
		`extroute needs ${needed} output channels but the current output device exposes ` +
		`${availableChannels} - select the multichannel interface as the system output device and reload`
	);
}

/** True when the saved setting would wire a different routing than the live graph. */
function externalRoutingRestartRequired(
	active: ReadonlyMap<DeckId, number> | null,
	next: ReadonlyMap<DeckId, number> | null
): boolean {
	const a = active ?? new Map<DeckId, number>();
	const b = next ?? new Map<DeckId, number>();
	if (a.size !== b.size) return true;
	for (const [deck, left] of a) if (b.get(deck) !== left) return true;
	return false;
}

/** Odd left channels a device with `channels` outputs offers (1, 3, ... up to its last pair). */
export function externalPairChoices(channels: number): number[] {
	const top = Math.min(Math.max(0, Math.floor(channels)), EXTERNAL_OUTPUT_MAX_CHANNEL);
	const choices: number[] = [];
	for (let left = 1; left + 1 <= top; left += 2) choices.push(left);
	return choices;
}

/** The mixer mirror's `mixer_mode` block (agents read it; the I/O panel draws it). */
export interface MixerModeView {
	mode: MixerMode;
	/** The saved map, whatever the mode. */
	outputs: ExternalOutputs;
	/** The map the live graph wired and where it came from; null when no deck is routed out. */
	active: { source: 'url' | 'saved'; outputs: ExternalOutputs } | null;
	/** The output device's channel count, null before the engine starts. */
	output_channels: number | null;
	/** The saved setting differs from the live graph: it applies at the next engine start. */
	restart_required: boolean;
	/** The "needs N output channels" refusal for the saved external map on this output, else null. */
	channel_error: string | null;
}

function _routingToOutputs(routing: ReadonlyMap<DeckId, number>): ExternalOutputs {
	const outputs: ExternalOutputs = {};
	for (const [deck, left] of routing) outputs[String(deck) as '1'] = left;
	return outputs;
}

export function mixerModeView(input: {
	mode: MixerMode;
	outputs: ExternalOutputs;
	active: ReadonlyMap<DeckId, number> | null;
	activeSource: 'url' | 'saved' | null;
	outputChannels: number | null;
}): MixerModeView {
	const saved = input.mode === 'external' ? externalOutputsToRouting(input.outputs) : null;
	const active =
		input.active === null || input.activeSource === null
			? null
			: { source: input.activeSource, outputs: _routingToOutputs(input.active) };
	// A URL ?extroute= load overrides the setting on purpose; only a started engine can be stale.
	const restart_required =
		input.outputChannels !== null &&
		input.activeSource !== 'url' &&
		externalRoutingRestartRequired(input.active, saved);
	return {
		mode: input.mode,
		outputs: { ...input.outputs },
		active,
		output_channels: input.outputChannels,
		restart_required,
		channel_error:
			input.outputChannels === null
				? null
				: externalRoutingChannelError(saved, input.outputChannels)
	};
}
