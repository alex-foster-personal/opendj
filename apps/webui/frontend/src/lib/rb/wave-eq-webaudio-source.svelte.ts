/**
 * WAVE-EQ-16447: wires the Web Audio engine's deck strips into the waveform
 * gains store. The engine hands over only how to find a deck's channel nodes;
 * the knobs, the color FX selection and CRUSH's high-pass are read here, inside
 * the painter's call, so a Svelte effect that paints subscribes to them.
 */
import type { DeckId } from './deck-id';
import { mixerState } from '$lib/player/state.svelte';
import { colorChannelCrushHighpass, colorFx } from './color-fx.svelte';
import { registerWebAudioWaveGainSource } from './wave-eq-gains.svelte';
import { memoWaveGainSource, type WaveGainStrip } from './wave-eq-webaudio';

/** Register the Web Audio engine as the waveform gains source. `stripFor` returns a
 * deck's channel nodes, or null before the graph exists. */
export function registerWebAudioDeckStrips(stripFor: (deck: DeckId) => WaveGainStrip | null): void {
	registerWebAudioWaveGainSource(
		memoWaveGainSource((deck: DeckId) => {
			const strip = stripFor(deck);
			if (strip === null) return null;
			const crushHighpass = colorChannelCrushHighpass(deck);
			return {
				strip,
				knobs: mixerState.channels[deck],
				effect: colorFx[deck].effect,
				crushHighpass
			};
		})
	);
}
