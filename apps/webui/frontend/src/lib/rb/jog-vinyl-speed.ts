/** Jog ramp definitions for future transport integration (issue #15779); no audio dependencies. */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const JOG_BRAKE_STOP_VARIANT = defineVariantSetting({
	id: 'variant_jog_brake_stop',
	label: 'Jog brake on stop',
	group: 'advanced',
	keywords: ['variant', 'jog', 'vinyl', 'brake', 'stop'],
	detail: 'Duration of the jog vinyl brake when stopping playback.',
	variants: [
		{ value: 'off', label: 'Off', summary: 'Instant stop; no brake ramp.' },
		{ value: 'short', label: 'Short', summary: 'Brake to a stop over 0.25 seconds.' },
		{ value: 'vinyl', label: 'Vinyl', summary: 'Brake to a stop over 0.7 seconds.' },
		{ value: 'long', label: 'Long', summary: 'Brake to a stop over 1.5 seconds.' }
	],
	defaultValue: 'off'
});

export const JOG_SPIN_UP_VARIANT = defineVariantSetting({
	id: 'variant_jog_spin_up',
	label: 'Jog spin-up on start',
	group: 'advanced',
	keywords: ['variant', 'jog', 'vinyl', 'spin-up', 'start'],
	detail: 'Duration of the jog vinyl spin-up when starting playback.',
	variants: [
		{ value: 'off', label: 'Off', summary: 'Instant start; no spin-up ramp.' },
		{ value: 'short', label: 'Short', summary: 'Spin up to playback speed over 0.25 seconds.' },
		{ value: 'vinyl', label: 'Vinyl', summary: 'Spin up to playback speed over 0.7 seconds.' }
	],
	defaultValue: 'off'
});

/** Seconds for either jog ramp setting; Off preserves instant transport. */
export function rampSeconds(value: string): number | null {
	switch (value) {
		case 'off':
			return null;
		case 'short':
			return 0.25;
		case 'vinyl':
			return 0.7;
		case 'long':
			return 1.5;
		default:
			throw new RangeError(`Unknown jog ramp value ${JSON.stringify(value)}`);
	}
}
