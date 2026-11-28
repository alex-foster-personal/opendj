/**
 * The hotkeys overlay's seven sections over the effective keymap (issue #10348):
 * every keymap action lands in exactly one of Transport, Cues, Loops, Library,
 * Mixer, Layout, Overlays, by its command id. An action no rule covers throws
 * naming it, so a new command cannot slip out of the overlay unseen.
 */
import type { Keymap } from '$lib/keyboard/keymap';
import { KEYMAP_COMMANDS, type KeymapCommand } from '$lib/keyboard/keymap-commands';

export const HOTKEYS_OVERLAY_SECTIONS = [
	'Transport',
	'Cues',
	'Loops',
	'Library',
	'Mixer',
	'Layout',
	'Overlays'
] as const;
export type HotkeysOverlaySection = (typeof HOTKEYS_OVERLAY_SECTIONS)[number];

export interface HotkeysOverlayKeymapRow {
	id: string;
	label: string;
	chords: readonly string[];
}

export interface HotkeysOverlayKeymapSection {
	section: HotkeysOverlaySection;
	rows: HotkeysOverlayKeymapRow[];
}

const PREFIX_SECTIONS: readonly (readonly [string, HotkeysOverlaySection])[] = [
	['transport.', 'Transport'],
	['grid.', 'Transport'],
	['comment.', 'Cues'],
	['loop.', 'Loops'],
	['library.', 'Library'],
	['mixer.', 'Mixer'],
	['layout.', 'Layout'],
	['wave.', 'Layout'],
	['overlay.', 'Overlays']
];

const DECK_OP_SECTIONS: Readonly<Record<string, HotkeysOverlaySection>> = {
	play: 'Transport',
	cue: 'Transport',
	jump_start: 'Transport',
	beat_sync: 'Transport',
	sync_master: 'Transport',
	keylock: 'Transport',
	tempo_down: 'Transport',
	tempo_up: 'Transport',
	loop_in: 'Loops',
	loop_out: 'Loops',
	reloop_exit: 'Loops',
	loop_halve: 'Loops',
	loop_double: 'Loops',
	load: 'Library',
	instant_double: 'Library'
};

/** The section a keymap action is listed under; throws naming an action no rule covers. */
export function hotkeysOverlaySection(commandId: string): HotkeysOverlaySection {
	const deck = /^deck\.[1-4]\.([a-z_]+)(?:\.[A-H])?$/.exec(commandId);
	if (deck !== null) {
		const op = deck[1];
		if (op.startsWith('hot_cue')) return 'Cues';
		const section = DECK_OP_SECTIONS[op];
		if (section !== undefined) return section;
	} else {
		for (const [prefix, section] of PREFIX_SECTIONS) {
			if (commandId.startsWith(prefix)) return section;
		}
	}
	throw new Error(`hotkeys overlay: keymap action ${commandId} has no section`);
}

/** The keymap's bound actions as overlay rows, in the seven sections in order. */
export function hotkeysOverlayKeymapSections(
	keymap: Keymap,
	commands: readonly KeymapCommand[] = KEYMAP_COMMANDS
): HotkeysOverlayKeymapSection[] {
	const sections = HOTKEYS_OVERLAY_SECTIONS.map((section) => ({
		section,
		rows: [] as HotkeysOverlayKeymapRow[]
	}));
	for (const command of commands) {
		const index = HOTKEYS_OVERLAY_SECTIONS.indexOf(hotkeysOverlaySection(command.id));
		const chords = keymap.bindings[command.id] ?? [];
		if (chords.length === 0) continue;
		sections[index].rows.push({ id: command.id, label: command.label, chords });
	}
	return sections;
}
