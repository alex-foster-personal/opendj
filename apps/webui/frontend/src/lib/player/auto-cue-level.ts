/** DECKCTL-9768: rekordbox Preferences > Auto Cue Level, MEMORY then -36 to -78 dB. */
export const AUTO_CUE_LEVELS = [
	'memory',
	'-36',
	'-42',
	'-48',
	'-54',
	'-60',
	'-66',
	'-72',
	'-78'
] as const;
export type AutoCueLevel = (typeof AUTO_CUE_LEVELS)[number];

export function isAutoCueLevel(value: unknown): value is AutoCueLevel {
	return (AUTO_CUE_LEVELS as readonly unknown[]).includes(value);
}
