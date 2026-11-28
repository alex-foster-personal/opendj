/**
 * Pill and card sentences for OJ's mixer, deck and FX tools, and for the generic tools whose
 * fixed labels hid what they did (library_read always read "Search library", command read
 * "Deck command"). Same rules as agent-labels-typed.ts: say what OJ did or would do in plain
 * words; a missing argument reads as plain words, never a raw tool name. Pure: no DOM.
 */
import { deck, valueText, type ToolArgs } from './agent-labels-typed';

//----- argument words

function level(value: unknown): string {
	return typeof value === 'number' ? `${Math.round(value * 100)}%` : 'a new level';
}

function Deck(value: unknown): string {
	const text = deck(value);
	return text.charAt(0).toUpperCase() + text.slice(1);
}

function beats(value: unknown): string {
	return typeof value === 'number'
		? `${value} ${Math.abs(value) === 1 ? 'beat' : 'beats'}`
		: 'some beats';
}

/** 0 is the A side, 1 the B side, 0.5 the middle. */
function crossfader(value: unknown): string {
	if (typeof value !== 'number') return 'Move the crossfader';
	if (value === 0.5) return 'Crossfader to the middle';
	if (value <= 0) return 'Crossfader fully to the left';
	if (value >= 1) return 'Crossfader fully to the right';
	return `Crossfader to ${level(value)}`;
}

/** The route's first word after /api/v1, in plain words: "set-notes" reads "set notes". */
function routeWords(path: unknown): string[] {
	if (typeof path !== 'string') return [];
	const route = path
		.split(/[?#]/, 1)[0]
		.replace(/^\/api\/v1\/?/, '')
		.replace(/^\/api\//, '');
	return route.split('/').filter(Boolean);
}

function noun(word: string): string {
	return word.replace(/[-_]+/g, ' ');
}

function libraryRead(a: ToolArgs): string {
	const words = routeWords(a.path);
	if (words.length === 0) return 'Read the library';
	const [head] = words;
	if (head === 'search') return 'Search the library';
	if (head === 'set-notes') return 'Read the Set notes';
	if (head === 'playlists' && words[2] === 'sets') return 'Read the sets of a playlist';
	if (head === 'playlists' && words.length > 1) return 'Read a playlist';
	return `Read ${noun(head)}`;
}

function libraryWrite(a: ToolArgs): string {
	const words = routeWords(a.path);
	const what = words.length ? noun(words[0]) : 'the library';
	const method = typeof a.method === 'string' ? a.method.toUpperCase() : '';
	return method === 'DELETE' ? `Delete from ${what}` : `Change ${what}`;
}

/** One order step: "play deck 1", "crossfader 0.5". */
function step(node: unknown): string | null {
	if (typeof node !== 'object' || node === null) return null;
	const { type, deck: onDeck } = node as Record<string, unknown>;
	if (typeof type !== 'string') return null;
	return typeof onDeck === 'number' ? `${noun(type)} deck ${onDeck}` : noun(type);
}

function orderSteps(order: unknown): string[] {
	if (typeof order !== 'object' || order === null) return [];
	const { steps, command, type } = order as Record<string, unknown>;
	if (Array.isArray(steps)) return steps.flatMap((s) => orderSteps(s));
	if (typeof type === 'string' && !['single', 'sequence', 'parallel', 'ramp'].includes(type)) {
		const one = step(order);
		return one ? [one] : [];
	}
	return command !== undefined ? orderSteps(command) : [];
}

function deckCommand(a: ToolArgs): string {
	if (typeof a.verb === 'string' && a.verb.trim()) return `Deck command: ${a.verb.trim()}`;
	const steps = orderSteps(a.order);
	return steps.length ? `Deck command: ${steps.join(', then ')}` : 'Deck command (not given yet)';
}

//----- the table

/** One sentence per tool of this batch, from its call arguments. */
export const TYPED_TOOL_LABEL_3: Record<string, (a: ToolArgs) => string> = {
	// generic tools (core_tools.py)
	status: () => 'Check the engine',
	app_state: () => 'Look at the decks and mixer',
	library_read: libraryRead,
	library_write: libraryWrite,
	command: deckCommand,
	// reads added by other OJ PRs (room.py, sections); set_find's sentence is at the end of this table
	room_read: () => 'Listen to what the room hears',
	track_sections: (a) =>
		`Look up the ${typeof a.section === 'string' ? `${a.section} sections` : 'sections'} of ${typeof a.deck === 'number' ? `the track on deck ${a.deck}` : 'a track'}`,
	// mixer.py
	mixer_fader: (a) => `${Deck(a.deck)} fader to ${level(a.value)}`,
	mixer_eq: (a) => {
		const band = typeof a.band === 'string' ? `${a.band} EQ` : 'EQ';
		return a.value === 0
			? `Cut the ${band} on ${deck(a.deck)}`
			: `${Deck(a.deck)} ${band} to ${level(a.value)}`;
	},
	mixer_filter: (a) =>
		a.value === 0.5
			? `${Deck(a.deck)} filter to the centre`
			: `${Deck(a.deck)} filter to ${level(a.value)}`,
	mixer_trim: (a) => `${Deck(a.deck)} trim to ${level(a.value)}`,
	mixer_crossfader: (a) => crossfader(a.value),
	mixer_channel_cue: (a) =>
		`${a.enabled === false ? 'Stop' : 'Start'} headphone cue on ${deck(a.deck)}`,
	mixer_master_volume: (a) => `Master volume to ${level(a.value)}`,
	// deck_loops.py
	deck_beat_loop: (a) => `Loop ${beats(a.beats)} on ${deck(a.deck)}`,
	deck_loop_exit: (a) => `Leave the loop on ${deck(a.deck)}`,
	deck_beat_jump: (a) => `Jump ${beats(a.beats)} on ${deck(a.deck)}`,
	deck_hot_cue_trigger: (a) =>
		`Play hot cue ${typeof a.slot === 'string' ? a.slot : 'a slot'} on ${deck(a.deck)}`,
	// fx.py
	fx_beat: (a) => {
		const effect = typeof a.effect === 'string' ? noun(a.effect) : 'beat FX';
		const where =
			a.target === 'master'
				? 'the master'
				: typeof a.target === 'string'
					? `deck ${a.target}`
					: 'a channel';
		if (a.enabled === false) return `Turn off ${effect} on ${where}`;
		return `${effect.charAt(0).toUpperCase() + effect.slice(1)} on ${where}${typeof a.beats === 'number' ? `, ${beats(a.beats)}` : ''}`;
	},
	fx_color: (a) => {
		const effect = typeof a.effect === 'string' ? `${a.effect} colour FX` : 'colour FX';
		const where =
			a.deck === 'all' ? 'every deck' : typeof a.deck === 'string' ? `deck ${a.deck}` : 'a deck';
		return `${effect.charAt(0).toUpperCase() + effect.slice(1)} on ${where}${typeof a.value === 'number' ? ` at ${valueText(a.value)}` : ''}`;
	},
	set_find: (a) =>
		typeof a.name === 'string' && a.name.trim()
			? `Looking for the set "${a.name.trim()}"`
			: 'Looking for a set',
	// soundcloud.py
	soundcloud_status: () => 'Checking SoundCloud',
	soundcloud_sign_in: () => 'Open SoundCloud sign-in in your browser',
	soundcloud_tracks: () => 'Reading your SoundCloud tracks',
	soundcloud_upload_set: (a) =>
		`Upload ${typeof a.title === 'string' && a.title.trim() ? `"${a.title.trim()}"` : 'this set'} to SoundCloud${a.sharing === 'public' ? ' (public)' : ' (private)'}; you confirm you hold the rights`,
	soundcloud_upload_status: () => 'Checking the SoundCloud upload',
	// soundcloud_browser.py
	soundcloud_browser_open: () => 'Open the SoundCloud window',
	soundcloud_browser_snapshot: () => 'Looking at the SoundCloud window',
	soundcloud_browser_click: () => 'Click in the SoundCloud window',
	soundcloud_browser_type: () => 'Type in the SoundCloud window',
	soundcloud_browser_read_tracks: () => 'Reading your tracks in the SoundCloud window',
	soundcloud_browser_stage_upload: () =>
		'Put this set on the SoundCloud upload page; you confirm you hold the rights and press Save',
	soundcloud_browser_close: () => 'Close the SoundCloud window',
	// machine_tools.py
	usb_agent_check: () => 'Checking the USB stick',
	usb_agent_fix: () => 'Work out how to fix the USB stick'
};
