import { TAIL_DUCK_DEFAULT_DB, TAIL_DUCK_MAX_DB } from '$lib/rb/tail-duck';
import type { SettingDef } from './catalog-types';

export const FX_TAIL_DUCK_SETTING: SettingDef = {
	id: 'fx.tail_duck_db',
	label: 'Tail duck depth',
	group: 'performance',
	keywords: ['fx', 'tail', 'duck', 'echo', 'sidechain', 'transition'],
	title: 'How much the incoming kick ducks an echo or wash tail on the master',
	detail:
		'0 dB is off (default). At 6 dB the FX return drops 6 dB when the incoming deck low band hits, keyed through 150 Hz with 5 ms attack and 120 ms release. Wash out is unavailable until #10273 lands.',
	implemented: true,
	control: {
		kind: 'number',
		min: 0,
		max: TAIL_DUCK_MAX_DB,
		step: 1,
		defaultValue: TAIL_DUCK_DEFAULT_DB,
		unit: ' dB'
	}
};
