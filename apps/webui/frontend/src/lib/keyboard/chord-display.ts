/**
 * One platform-aware chord formatter for visible labels and accessible names
 * (A11Y). Chords are stored platform-neutrally with `Cmd` as the primary
 * modifier (keymap.ts `chordFromEvent`): Command on Apple platforms, Control
 * everywhere else, decided by the same `assistantChordUsesMeta` keymap.ts reads.
 *
 * The label is what a user reads (`⌘K` on macOS, `Ctrl+K` elsewhere); the
 * accessible name is what a screen reader says, in words only (`Command K`),
 * so no symbol or `+` can be misread.
 */

import { assistantChordUsesMeta } from '$lib/components/rb/hotkeys/hotkeys-registry';

export interface ChordDisplay {
	label: string;
	accessibleName: string;
}

interface ModifierDisplay {
	apple: string;
	other: string;
	name: { apple: string; other: string };
	/** Apple's menu order: Control, Option, Shift, Command. */
	appleOrder: number;
}

const MODIFIERS: Record<string, ModifierDisplay> = {
	Cmd: { apple: '⌘', other: 'Ctrl', name: { apple: 'Command', other: 'Control' }, appleOrder: 3 },
	Ctrl: { apple: '⌃', other: 'Ctrl', name: { apple: 'Control', other: 'Control' }, appleOrder: 0 },
	Meta: { apple: '⌘', other: 'Meta', name: { apple: 'Command', other: 'Meta' }, appleOrder: 3 },
	Alt: { apple: '⌥', other: 'Alt', name: { apple: 'Option', other: 'Alt' }, appleOrder: 1 },
	Shift: { apple: '⇧', other: 'Shift', name: { apple: 'Shift', other: 'Shift' }, appleOrder: 2 }
};

/** Punctuation keys: canonical chords carry the character (keymap.ts) or its code name. */
const PUNCTUATION: Record<string, { label: string; name: string }> = {
	',': { label: ',', name: 'Comma' },
	Comma: { label: ',', name: 'Comma' },
	'.': { label: '.', name: 'Period' },
	Period: { label: '.', name: 'Period' },
	'/': { label: '/', name: 'Slash' },
	Slash: { label: '/', name: 'Slash' },
	';': { label: ';', name: 'Semicolon' },
	Semicolon: { label: ';', name: 'Semicolon' },
	"'": { label: "'", name: 'Quote' },
	Quote: { label: "'", name: 'Quote' },
	'[': { label: '[', name: 'Left Bracket' },
	BracketLeft: { label: '[', name: 'Left Bracket' },
	']': { label: ']', name: 'Right Bracket' },
	BracketRight: { label: ']', name: 'Right Bracket' },
	'-': { label: '-', name: 'Minus' },
	Minus: { label: '-', name: 'Minus' },
	'=': { label: '=', name: 'Equals' },
	Equal: { label: '=', name: 'Equals' },
	'\\': { label: '\\', name: 'Backslash' },
	Backslash: { label: '\\', name: 'Backslash' },
	Backquote: { label: '`', name: 'Backquote' }
};

const ARROWS: Record<string, string> = {
	ArrowUp: 'Up Arrow',
	ArrowDown: 'Down Arrow',
	ArrowLeft: 'Left Arrow',
	ArrowRight: 'Right Arrow'
};

function _key(part: string): { label: string; name: string } {
	const punctuation = PUNCTUATION[part];
	if (punctuation !== undefined) return punctuation;
	const arrow = ARROWS[part];
	if (arrow !== undefined) return { label: part, name: arrow };
	const upper = part.length === 1 ? part.toUpperCase() : part;
	return { label: upper, name: upper };
}

/** The label and accessible name of a canonical chord such as `Cmd+Shift+Comma` on `platform`. */
export function formatChord(
	chord: string,
	platform = globalThis.navigator?.platform ?? ''
): ChordDisplay {
	const parts = chord.split('+').filter((part) => part !== '');
	// A chord ending in "+" (the plus key itself) splits to an empty last part.
	const keyPart = chord.endsWith('+') && chord.length > 1 ? '+' : (parts.pop() ?? '');
	const apple = assistantChordUsesMeta(platform);
	const modifiers = parts
		.map((part) => MODIFIERS[part])
		.filter((modifier): modifier is ModifierDisplay => modifier !== undefined);
	if (apple) modifiers.sort((a, b) => a.appleOrder - b.appleOrder);
	const key = _key(keyPart);
	const label = apple
		? modifiers.map((modifier) => modifier.apple).join('') + key.label
		: [...modifiers.map((modifier) => modifier.other), key.label].join('+');
	const names = modifiers.map((modifier) => (apple ? modifier.name.apple : modifier.name.other));
	return { label, accessibleName: [...names, key.name].join(' ') };
}
