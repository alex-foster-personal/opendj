/**
 * The right-click menu registry (W28, ADR-NEW-context-menu-registry, CTXMENU-01..06).
 *
 * One declarative table says, for every right-clickable target kind, which
 * items exist and when each is visible, enabled, or disabled with a reason.
 * One pure resolver, `menuFor(target, ctx)`, reads it. Hosts (TrackContextMenu,
 * TreeContextMenu, QuickDrawMenu) only gather the context and bind each
 * resolved item's command id to a runner; they never decide what shows.
 *
 * Modeled on VS Code's menu contributions: an item is a contribution with a
 * `when` clause (here a typed predicate over the target and context, not a
 * string expression) plus a command id. Unlike VS Code, a contribution may
 * also say WHY it is disabled, because the house rule is that an inert
 * control explains itself.
 *
 * Requirements (mini-PRD):
 *   ✔︎ Every target kind in MenuTargetKind has an entry in MENU_CONTRIBUTIONS
 *     (the mapped type makes a missing kind a type error).
 *     [if] a new kind is added to the union with no contributions [then] ⛔️ svelte-check
 *   ✔︎ Every item carries a command id from MENU_COMMANDS, and every command
 *     id resolves to a real IPC type or HTTP route (unit harness).
 *     [if] an enabled item names a route that is not in openapi.json [then] ⛔️
 *   ✔︎ A disabled item always carries a non-empty reason.
 *     [if] an item resolves disabled with no reason [then] ⛔️
 *   ✔︎ Every menu change shows as a diff in private-path-redacted/<kind>.md.
 *     [if] the registry changes and the golden matrix does not [then] ⛔️
 *
 * Pure: no Svelte, no DOM, no engine import.
 */
import type { MenuCommandId } from './commands';
import {
	autoGainResetReason,
	STEM_NAMES,
	stemLaneActionReason,
	type AutoGainFact,
	type ControlValue,
	type MixerControlClass
} from './mixer-actions';
import type { StemControl } from '../rb/stem-types';
import {
	OFFLOAD_NOT_SET_UP_MENU_REASON,
	OFFLOAD_NOT_SET_UP_REASON
} from '../offload/offload-reason';
import {
	REMOVE_FROM_LIBRARY_SCOPE,
	REMOVE_FROM_PLAYLIST_SCOPE
} from '../components/rb/browser/track-library-menu';
import {
	REKORDBOX_TRACK_COLOR_IDS,
	TRACK_COLOUR_NAMES
} from '../components/rb/browser/track-table-column-filters';

export type DeckNumber = 1 | 2 | 3 | 4;
export type CueSlot = 'A' | 'B' | 'C' | 'D' | 'E' | 'F' | 'G' | 'H';

/** Where a library row came from. Anything but collection/playlist is read only. */
export type TrackSource = 'collection' | 'playlist' | 'usb' | 'readonly-import' | 'deleted';
/** Local audio as the listing reports it (FileAvailabilityStatus, bucketed). */
/** OFFLOAD: `offloaded` is in the cloud on purpose (a deck load downloads it first);
 * `temporary` is back for 24 h and goes to the cloud again after (spec e8da14b8). */
export type TrackAudio =
	'present' | 'missing' | 'streaming' | 'offloaded' | 'temporary' | 'cloud_unconfigured';

/** The context each target kind is resolved against. Every field is a finite
 * domain, so the permutation harness can enumerate it. */
export interface MenuContextByKind {
	/** A library row (TrackTable). `selection` counts rows the action covers. */
	track: {
		selection: 'one' | 'many';
		source: TrackSource;
		audio: TrackAudio;
		stems: 'none' | 'ready';
		/** NOWP-11487: whether the right-clicked row is hidden from tracklists. */
		tracklistHidden: 'shown' | 'hidden';
		/** LIBWS-03: Library mode has no decks and starts no workers. */
		workspace: 'performance' | 'library';
		/** #14909: `unconfigured` when the engine has no R2 credentials (GET /offload/config). */
		cloudOffload: 'ready' | 'unconfigured';
	};
	/** A row that only names a track (Suggest-next, Cmd-K, library jobs). */
	'track-chip': { audio: TrackAudio };
	/** The "Playlists" folder header at the top of the tree. */
	'playlists-root': Record<string, never>;
	playlist: { forbidDuplicates: boolean };
	'playlist-folder': Record<string, never>;
	/** A divider in the track table. `editable`: the open list can be changed. */
	'playlist-section': { editable: boolean };
	/** `refreshing`: a Refresh now for this smartlist is still in flight. */
	smartlist: { refreshing: boolean };
	/** Taglists, autolists, Missing Tracks, Recently Deleted, stick trees.
	 * `stick` is true only inside a plugged-in USB stick's tree (USBEXP-04). */
	'tree-readonly': { stick: boolean };
	/** Library source tabs and the icon rail. */
	'library-source': Record<string, never>;
	deck: {
		loaded: boolean;
		playing: boolean;
		looping: boolean;
		synced: boolean;
		master: boolean;
		/** The browser has a selected track row to load (Load selected track). */
		selection: boolean;
		/** Deck settings, kept with no track loaded: key lock (Master Tempo), quantize, slip. */
		keyLock: boolean;
		quantize: boolean;
		slip: boolean;
		/** Other decks holding a track: the sources an instant double can copy from. */
		otherLoaded: readonly DeckNumber[];
	};
	/** moveLoses: what a move to the playhead would drop from the filled cue
	 * (the save command keeps the comment, not a loop or a color). */
	'hot-cue': { loaded: boolean; filled: boolean; moveLoses: 'nothing' | 'color' | 'loop' };
	/** `cueAt` (AGENT-51): where a transition-in cue would go. `position`: the
	 * click resolves to a track time; `none`: it does not (no wave surface or no
	 * measured length); `stick`: the track is on a USB stick, which keeps no own cues. */
	waveform: {
		loaded: boolean;
		looping: boolean;
		vocalHit: boolean;
		cueAt: 'position' | 'none' | 'stick';
		/** AGENT-50: the decks a transition out of this one may go to (loaded, not played to their end). */
		outTargets: readonly DeckNumber[];
	};
	'mixer-channel': {
		eqFlat: boolean;
		filterFlat: boolean;
		cue: boolean;
		assign: 'A' | 'B' | 'THRU';
		trimUnity: boolean;
		autoGain: AutoGainFact;
	};
	/** ANIM-01: one dial or fader (EQ, TRIM, FILTER, stem dial, channel fader, crossfader). */
	'mixer-control': {
		animating: boolean;
		control: MixerControlClass;
		value: ControlValue;
		autoGain: AutoGainFact;
	};
	/** A waveform stem lane (`data-stem` on `StemWaveRowView`). */
	stem: {
		loaded: boolean;
		stems: 'none' | 'ready';
		available: boolean;
		muted: boolean;
		solo: boolean;
		levelsUnity: boolean;
	};
	/** One logged play row in the History day list (#9745 hosts the tree). */
	'history-row': Record<string, never>;
	/** One day entry in the History list. */
	'history-day': { empty: boolean };
	/** Right-click on nothing in particular inside the performance page. */
	'perf-empty': {
		development: boolean;
		/** True when the track browser is mounted so BrowseAdapter can load a selection. */
		browser: boolean;
		view: 'waveform' | 'list' | 'phase-scope' | 'phase-meter';
	};
}

export type MenuTargetKind = keyof MenuContextByKind;

/**
 * Right-click targets owned by the library browser (LIBM-14 parity scope).
 * Performance-only kinds (deck, mixer, waveform, perf-empty, …) stay out.
 */
export const LIBRARY_CONTEXT_MENU_TARGET_KINDS = [
	'track',
	'track-chip',
	'playlists-root',
	'playlist',
	'playlist-folder',
	'playlist-section',
	'smartlist',
	'tree-readonly',
	'library-source',
	'history-row',
	'history-day'
] as const satisfies readonly MenuTargetKind[];

/** What was right-clicked. Only the fields labels need; ids stay in the host. */
export type MenuTarget =
	/** `count` is the distinct tracks an action acts on; `rows` is the selected rows (duplicates included). */
	| { kind: 'track'; count: number; rows: number }
	| { kind: 'track-chip' }
	| { kind: 'playlists-root' }
	| { kind: 'playlist' }
	| { kind: 'playlist-folder' }
	| { kind: 'playlist-section' }
	| { kind: 'smartlist' }
	| { kind: 'tree-readonly' }
	| { kind: 'library-source' }
	| { kind: 'deck'; deck: DeckNumber }
	| { kind: 'hot-cue'; deck: DeckNumber; slot: CueSlot }
	| { kind: 'waveform'; deck: DeckNumber }
	| { kind: 'mixer-channel'; deck: DeckNumber }
	/** `label` is the control's caption (EQ LOW, FADER, CROSSFADER). */
	| { kind: 'mixer-control'; label: string }
	| { kind: 'stem'; deck: DeckNumber; stem: StemControl }
	| { kind: 'history-row' }
	| { kind: 'history-day'; date: string }
	| { kind: 'perf-empty' };

type TargetOf<K extends MenuTargetKind> = Extract<MenuTarget, { kind: K }>;

/** One contribution. Predicates default to "always". */
export interface MenuContribution<K extends MenuTargetKind> {
	id: string;
	label: string | ((target: TargetOf<K>, ctx: MenuContextByKind[K]) => string);
	command: MenuCommandId;
	/** VS Code's `when`: false hides the item. */
	when?: (ctx: MenuContextByKind[K], target: TargetOf<K>) => boolean;
	/** Non-null means shown but disabled, with this reason as its tooltip. */
	disabledWhen?: (ctx: MenuContextByKind[K], target: TargetOf<K>) => string | null;
	/** User-facing explanation for an enabled item; defaults to its resolved label. */
	title?: (target: TargetOf<K>) => string;
	/** Present for check items; the value is the checked state. */
	checked?: (ctx: MenuContextByKind[K]) => boolean;
	testId?: (target: TargetOf<K>) => string;
}

export interface ResolvedMenuItem {
	id: string;
	label: string;
	command: MenuCommandId;
	enabled: boolean;
	/** User-facing tooltip: the disabled reason or an action explanation. */
	title: string;
	disabledReason?: string;
	checked?: boolean;
	testId?: string;
}

const DECKS: readonly DeckNumber[] = [1, 2, 3, 4];

/** Issue #9737: rekordbox track colour labels in ColorID order, then 0 = None (clear). */
const TRACK_COLOUR_MENU: readonly (readonly [number, string])[] = [
	...REKORDBOX_TRACK_COLOR_IDS.map((n) => [n, TRACK_COLOUR_NAMES[n]] as const),
	[0, 'None']
];

/** Labels for perf-empty layout check items (must match topbar-view-prefs PERF_VIEWS). */
const VIEW_LABEL: Record<'waveform' | 'list' | 'phase-scope' | 'phase-meter', string> = {
	waveform: 'Waveform',
	list: 'List',
	'phase-scope': 'Phase scope',
	'phase-meter': 'Phase meter'
};

const READ_ONLY_SOURCES: ReadonlySet<TrackSource> = new Set(['usb', 'readonly-import', 'deleted']);

function writable(ctx: { source: TrackSource }): boolean {
	return !READ_ONLY_SOURCES.has(ctx.source);
}

/** Starts an analysis, stem or lyrics worker: writable rows outside Library mode. */
function startsWorker(ctx: MenuContextByKind['track']): boolean {
	return writable(ctx) && ctx.workspace === 'performance';
}

const NO_LOCAL_AUDIO: Record<TrackAudio, string | null> = {
	present: null,
	missing: 'the audio file is missing - use Relocate first',
	streaming: 'streaming track - there is no local audio file',
	offloaded: 'offloaded to the cloud - use Download for 24h first',
	temporary: null,
	cloud_unconfigured: 'Cloud audio is not set up on this machine, so this track cannot be fetched.'
};

/** Shown on every offload item, and toasted by offload-ops, while the engine has no R2 credentials (#14909). */
export { OFFLOAD_NOT_SET_UP_MENU_REASON, OFFLOAD_NOT_SET_UP_REASON };

type OffloadCtx = {
	audio: TrackAudio;
	selection: 'one' | 'many';
	cloudOffload?: 'ready' | 'unconfigured';
};

/** OFFLOAD menu rules: Spotify / Apple Music "Download / Remove download", mimicked. */
function offloadDisabled(ctx: OffloadCtx): string | null {
	if (ctx.cloudOffload === 'unconfigured') return OFFLOAD_NOT_SET_UP_MENU_REASON;
	if (ctx.audio === 'streaming' || ctx.audio === 'missing') return NO_LOCAL_AUDIO[ctx.audio];
	return ctx.audio === 'offloaded' && ctx.selection === 'one'
		? 'already offloaded to the cloud'
		: null;
}

function restoreDisabled(ctx: OffloadCtx): string | null {
	if (ctx.cloudOffload === 'unconfigured') return OFFLOAD_NOT_SET_UP_MENU_REASON;
	if (ctx.selection === 'many') return null;
	return ctx.audio === 'offloaded' || ctx.audio === 'temporary'
		? null
		: 'not offloaded - the audio is already on this machine';
}

function oneTrackOnly(ctx: { selection: 'one' | 'many' }): string | null {
	return ctx.selection === 'many' ? 'works on one track at a time - select a single row' : null;
}

function plural(count: number): string {
	return count === 1 ? '1 track' : `${count} tracks`;
}

/** Deck load is refused only when audio cannot be resolved here (issue #11290). */
function loadDeckDisabled(ctx: { audio: TrackAudio }): string | null {
	if (ctx.audio === 'missing' || ctx.audio === 'streaming' || ctx.audio === 'cloud_unconfigured') {
		return NO_LOCAL_AUDIO[ctx.audio];
	}
	return null;
}

const TRACK_MENU: MenuContribution<'track'>[] = [
	...DECKS.map((deck): MenuContribution<'track'> => ({
		id: `load-${deck}`,
		label: `Load to deck ${deck}`,
		command: 'deck.load',
		// LIBWS-06: in Library mode the load opens Gig with the track on that deck.
		disabledWhen: loadDeckDisabled,
		testId: () => `context-menu-load-deck-${deck}`
	})),
	{
		id: 'track-info',
		label: 'Track info',
		command: 'track.info_open',
		when: writable,
		disabledWhen: oneTrackOnly,
		testId: () => 'context-menu-track-info'
	},
	{
		id: 'add-playlist',
		label: 'Add to playlist...',
		command: 'track.add_to_playlist',
		title: () => 'Choose a playlist for the selected tracks',
		when: writable
	},
	{
		// LIBM-16518: rekordbox Create playlist from selection (mimicked): one POST, then items:add.
		id: 'new-playlist-from-selection',
		label: 'New playlist from selection',
		command: 'playlist.create',
		when: writable,
		testId: () => 'context-menu-new-playlist-from-selection'
	},
	{
		// Issue #10028: rekordbox Add to Tag List (mimicked), every selected row at once.
		id: 'add-tag-list',
		label: 'Add to Tag List',
		command: 'track.tag_list_add',
		when: writable,
		testId: () => 'context-menu-add-tag-list'
	},
	{
		id: 'bulk-edit',
		label: (target) => `Bulk edit (${target.count})`,
		command: 'track.edit',
		when: writable
	},
	{ id: 'find-replace', label: 'Find/replace', command: 'track.edit', when: writable },
	{ id: 'add-tag', label: 'Add tag...', command: 'track.edit', when: writable },
	{ id: 'mytag', label: 'My Tag editor', command: 'track.edit', when: writable },
	...[0, 1, 2, 3, 4, 5].map((n): MenuContribution<'track'> => ({
		id: `rate-${n}`,
		label: n === 0 ? 'Rating: none' : n === 1 ? 'Rating: 1 star' : `Rating: ${n} stars`,
		command: 'track.edit',
		when: writable,
		testId: () => `context-menu-rate-${n}`
	})),
	// Issue #9737: the Colour group (rekordbox ColorID 1..8, then None), one PATCH per selected row.
	...TRACK_COLOUR_MENU.map(([n, name]): MenuContribution<'track'> => ({
		id: `colour-${n}`,
		label: `Colour: ${name}`,
		command: 'track.edit',
		when: writable,
		testId: () => `context-menu-colour-${n}`
	})),
	{
		// LIBUX-56: opens the row's Comment cell editor (double-click the cell does the same).
		id: 'edit-comment',
		label: 'Edit comment',
		command: 'track.comment',
		when: writable,
		disabledWhen: oneTrackOnly,
		testId: () => 'context-menu-edit-comment'
	},
	{
		id: 'tracklist-hidden',
		label: (_t, ctx) =>
			ctx.tracklistHidden === 'hidden' ? 'Show in tracklists' : 'Hide in tracklists',
		command: 'track.tracklist_hidden',
		when: writable,
		testId: () => 'context-menu-tracklist-hidden'
	},
	{
		id: 'relocate',
		label: 'Relocate',
		command: 'track.relocate',
		when: (ctx) => writable(ctx) && ctx.audio !== 'streaming',
		disabledWhen: oneTrackOnly
	},
	{
		id: 'finder',
		label: 'Show in Finder',
		command: 'track.reveal',
		when: writable,
		disabledWhen: (ctx) => oneTrackOnly(ctx) ?? NO_LOCAL_AUDIO[ctx.audio]
	},
	{
		id: 'show-in-playlists',
		label: 'Show in playlists',
		command: 'track.playlists',
		when: writable,
		disabledWhen: oneTrackOnly
	},
	{
		id: 'related-tracks',
		label: 'Related tracks',
		command: 'track.related',
		when: writable,
		disabledWhen: (ctx) =>
			oneTrackOnly(ctx) ??
			'no related-tracks list yet - the similar-tracks route has no view to show it in',
		testId: () => 'context-menu-related-tracks'
	},
	{
		id: 'copy-path',
		label: 'Copy path',
		command: 'track.read',
		when: writable,
		disabledWhen: (ctx) => (ctx.audio === 'streaming' ? NO_LOCAL_AUDIO.streaming : null)
	},
	{
		id: 'offload',
		label: (target) =>
			target.count > 1 ? `Offload ${plural(target.count)} to cloud` : 'Offload to cloud',
		command: 'track.offload',
		when: writable,
		disabledWhen: offloadDisabled,
		testId: () => 'context-menu-offload'
	},
	{
		id: 'offload-restore-24h',
		label: 'Download for 24h',
		command: 'track.offload_restore',
		when: writable,
		disabledWhen: restoreDisabled,
		testId: () => 'context-menu-offload-restore-24h'
	},
	{
		id: 'offload-restore-permanent',
		label: 'Re-download permanently',
		command: 'track.offload_restore',
		when: writable,
		disabledWhen: restoreDisabled,
		testId: () => 'context-menu-offload-restore-permanent'
	},
	{
		id: 'analyze',
		label: (target) => (target.count > 1 ? `Re-analyze ${plural(target.count)}` : 'Re-analyze'),
		command: 'track.reanalyze',
		when: startsWorker,
		disabledWhen: (ctx) => NO_LOCAL_AUDIO[ctx.audio]
	},
	{
		id: 'stems-generate',
		label: (_target, ctx) =>
			ctx.stems === 'ready' && ctx.selection === 'one'
				? 'Stems: regenerate next'
				: 'Stems: do next',
		command: 'track.library_job',
		when: startsWorker,
		disabledWhen: (ctx) => NO_LOCAL_AUDIO[ctx.audio]
	},
	{
		id: 'lyrics',
		label: 'Lyrics: do next',
		command: 'track.library_job',
		when: startsWorker,
		disabledWhen: (ctx) => NO_LOCAL_AUDIO[ctx.audio]
	},
	{
		// TITLEFIXSELECT-12587: proposals land on /admin?tab=title-fix for review.
		id: 'title-fix-scan',
		label: (target) =>
			target.count > 1 ? `Scan titles for fixes (${plural(target.count)})` : 'Scan title for fixes',
		command: 'title_fix.scan',
		when: writable,
		testId: () => 'context-menu-title-fix-scan'
	},
	{
		// PAIR-10 (the maintainer, Thu 8 Oct 2026): "Selecting 2 songs should have pair
		// these 2 tracks as right click option." It makes a LOOSE pair, with no
		// alignment; aligned pairs come from the top-bar Create pairing sheet,
		// which captures them from two loaded decks.
		id: 'pair',
		label: (target) =>
			target.rows === 2 && target.count === 2 ? 'Pair these 2 tracks' : 'Pair tracks',
		command: 'track.pair',
		when: (ctx) => writable(ctx) && ctx.selection === 'many',
		disabledWhen: (_ctx, target) => {
			if (target.rows !== 2) return 'pairs exactly 2 tracks - select two rows';
			// Two rows of one track cannot pair: runPairTracks needs two distinct ids.
			return target.count === 2
				? null
				: 'pairs 2 different tracks - the selected rows are duplicates';
		},
		testId: () => 'context-menu-pair'
	},
	{
		id: 'insert-section',
		label: 'Insert section above',
		command: 'section.add',
		when: (ctx, target) => ctx.source === 'playlist' && target.count === 1
	},
	{
		// LIBUX-8679: a backup track stays in the set, dimmed, out of the total.
		id: 'set-skip',
		label: 'Skip in set (toggle, Cmd/Ctrl+Shift+X)',
		command: 'set.skip',
		when: (ctx) => ctx.source === 'playlist'
	},
	{
		id: 'remove-playlist',
		label: 'Remove from playlist',
		command: 'playlist.remove_items',
		title: () => REMOVE_FROM_PLAYLIST_SCOPE,
		when: (ctx) => ctx.source === 'playlist'
	},
	{ id: 'work-edit', label: 'Work...', command: 'work.edit', when: writable },
	{
		id: 'link-version',
		label: (target) => (target.count > 1 ? 'Link as versions' : 'Link a version...'),
		command: 'work.link_many',
		when: writable
	},
	{
		id: 'remove-library',
		label: (target) =>
			target.count > 1 ? `Remove ${plural(target.count)} from library` : 'Remove from library',
		command: 'track.remove_from_library',
		title: () => REMOVE_FROM_LIBRARY_SCOPE,
		when: writable
	},
	{
		id: 'restore-library',
		label: (target) =>
			target.count > 1 ? `Restore ${plural(target.count)} to library` : 'Restore to library',
		command: 'track.undelete',
		title: () => 'Restore the removed track and its playlist memberships',
		when: (ctx) => ctx.source === 'deleted'
	}
];

/** The two "New ..." items apply to every tree target; they ignore the context. */
function newItems<
	K extends 'playlists-root' | 'playlist' | 'playlist-folder' | 'smartlist'
>(): MenuContribution<K>[] {
	return [
		{ id: 'new-playlist', label: 'New playlist', command: 'playlist.create' },
		{ id: 'new-smartlist', label: 'New smartlist', command: 'smartlist.create' }
	];
}

const DECK_UNLOAD: MenuContribution<'deck' | 'waveform'> = {
	id: 'unload',
	label: (target) => `Unload CH${target.deck}`,
	command: 'deck.unload',
	disabledWhen: (ctx, target) => (ctx.loaded ? null : `CH${target.deck} is empty`)
};
const DECK_EXIT_LOOP: MenuContribution<'deck' | 'waveform'> = {
	id: 'exit-loop',
	label: (target) => `Exit Loop CH${target.deck}`,
	command: 'deck.loop.exit',
	when: (ctx) => ctx.loaded && ctx.looping
};

const emptyDeck = (ctx: MenuContextByKind['deck'], target: TargetOf<'deck'>): string | null =>
	ctx.loaded ? null : `CH${target.deck} is empty`;

export const MENU_CONTRIBUTIONS: { [K in MenuTargetKind]: MenuContribution<K>[] } = {
	track: TRACK_MENU,
	'track-chip': [
		...DECKS.map((deck): MenuContribution<'track-chip'> => ({
			id: `load-${deck}`,
			label: `Load to CH${deck}`,
			command: 'deck.load',
			disabledWhen: (ctx) => NO_LOCAL_AUDIO[ctx.audio],
			testId: () => `quick-draw-load-ch${deck}`
		})),
		{
			// Expanded by the host into one item per stem tier (INSTALL-32).
			id: 'stems-tiers',
			label: 'Stems',
			command: 'track.stems.generate',
			when: (ctx) => ctx.audio === 'present'
		}
	],
	'playlists-root': [
		...newItems<'playlists-root'>(),
		// Issue #15616 (R-FOLD-5): one POST /api/v1/playlists with kind folder.
		{ id: 'new-folder', label: 'New folder', command: 'playlist.create' },
		// LIBTREE-02: writes the whole tree order, the same route a drag uses.
		{ id: 'sort-name', label: 'Sort playlists A-Z', command: 'playlist_tree.order' }
	],
	playlist: [
		...newItems<'playlist'>(),
		{ id: 'rename', label: 'Rename', command: 'playlist.update' },
		{ id: 'delete', label: 'Delete', command: 'playlist.delete' },
		{ id: 'duplicate', label: 'Duplicate', command: 'playlist.duplicate' },
		{
			id: 'forbid-duplicates',
			label: 'Forbid duplicates',
			command: 'playlist.update',
			checked: (ctx) => ctx.forbidDuplicates
		},
		{ id: 'reveal', label: 'Reveal in tree', command: 'playlist.select' },
		{
			id: 'export-text',
			label: 'Export as text',
			command: 'playlist.export_txt'
		},
		{
			id: 'export-m3u8',
			label: 'Export as M3U8',
			command: 'playlist.export_m3u8'
		},
		{
			id: 'export-csv',
			label: 'Export as CSV',
			command: 'playlist.export_csv'
		},
		{
			id: 'export-xml',
			label: 'Export as rekordbox XML',
			command: 'playlist.export_xml'
		},
		{
			id: 'offload-playlist',
			label: 'Offload to cloud',
			command: 'playlist.offload'
		},
		{
			id: 'offload-playlist-restore-24h',
			label: 'Download for 24h',
			command: 'playlist.offload_restore'
		},
		{
			id: 'offload-playlist-restore-permanent',
			label: 'Re-download permanently',
			command: 'playlist.offload_restore'
		},
		{
			// TITLEFIXSELECT-12587: scan every track in the playlist for title fixes.
			id: 'title-fix-scan',
			label: 'Scan titles for fixes',
			command: 'title_fix.scan'
		},
		{
			// USBEXP-04: opens the USB export screen with this playlist's name.
			id: 'export-usb',
			label: 'Export to USB...',
			command: 'usb.export.plan',
			title: () => 'Open the USB export screen for this playlist'
		}
	],
	'playlist-folder': [
		...newItems<'playlist-folder'>(),
		// Issue #15616 (R-FOLD-5): one POST /api/v1/playlists with this folder as parent_id.
		{ id: 'new-sublist', label: 'New sub-list', command: 'playlist.create' },
		{ id: 'rename', label: 'Rename', command: 'playlist.update' },
		{ id: 'delete', label: 'Delete', command: 'playlist.delete' }
	],
	'playlist-section': [
		{ id: 'rename', label: 'Rename…', command: 'section.update', when: (ctx) => ctx.editable },
		{
			id: 'insert-section-above',
			label: 'Insert section above',
			command: 'section.add',
			when: (ctx) => ctx.editable
		},
		{
			id: 'remove-divider',
			label: 'Remove divider',
			command: 'section.delete',
			when: (ctx) => ctx.editable
		}
	],
	smartlist: [
		...newItems<'smartlist'>(),
		// SMART (#10024): rekordbox Edit Intelligent Playlist and a manual refresh (mimicked).
		{
			id: 'edit-rule',
			label: 'Edit rule...',
			command: 'smartlist.update',
			testId: () => 'smartlist-edit-rule'
		},
		{
			id: 'refresh',
			label: 'Refresh now',
			command: 'smartlist.refresh',
			disabledWhen: (ctx) =>
				ctx.refreshing ? 'a refresh of this smartlist is already running' : null,
			testId: () => 'smartlist-refresh-now'
		},
		{ id: 'rename', label: 'Rename', command: 'smartlist.update' },
		{ id: 'delete', label: 'Delete', command: 'smartlist.delete' },
		{ id: 'duplicate', label: 'Duplicate', command: 'smartlist.duplicate' }
	],
	// Empty off a stick: those surfaces have no write API behind them, and an
	// empty menu means "suppress the wrong menu", not "show the browser's".
	// Library source tabs (#9451) use their own host menu; a USB stick's tree
	// gets the device rows (USBEXP-04).
	'tree-readonly': [
		{
			id: 'usb-status',
			label: 'USB status...',
			command: 'usb.volumes',
			when: (ctx) => ctx.stick,
			title: () => 'Open the USB export screen: sticks, access and export'
		},
		{
			id: 'usb-sync',
			label: 'Sync to stick',
			command: 'usb.export.plan',
			when: (ctx) => ctx.stick,
			disabledWhen: () =>
				'no playlist sync to a stick yet: use Export to USB on a playlist, which writes exportLibrary.db only'
		},
		{
			id: 'usb-eject',
			label: 'Eject stick',
			command: 'usb.eject',
			when: (ctx) => ctx.stick
		}
	],
	'library-source': [
		{
			id: 'source-refresh',
			label: 'Refresh library',
			command: 'library.refresh',
			testId: () => 'context-menu-source-refresh'
		},
		{
			id: 'source-finder',
			label: 'Show in Finder',
			command: 'library.folders',
			disabledWhen: () =>
				'no route reveals a source folder yet - Source settings lists the folder paths',
			testId: () => 'context-menu-source-finder'
		},
		{
			id: 'source-settings',
			label: 'Source settings...',
			command: 'library.folders',
			testId: () => 'context-menu-source-settings'
		},
		{
			id: 'source-export-xml',
			label: 'Export collection as rekordbox XML',
			command: 'library.export_xml',
			testId: () => 'context-menu-source-export-xml'
		}
	],
	deck: [
		{
			id: 'load-selection',
			label: 'Load selected track',
			command: 'deck.load',
			disabledWhen: (ctx) => (ctx.selection ? null : 'no track is selected in the browser')
		},
		{
			id: 'play',
			label: (target, ctx) => `${ctx.playing ? 'Pause' : 'Play'} CH${target.deck}`,
			command: 'deck.play',
			disabledWhen: emptyDeck
		},
		DECK_UNLOAD as MenuContribution<'deck'>,
		DECK_EXIT_LOOP as MenuContribution<'deck'>,
		{
			id: 'beat-sync',
			label: 'Beat sync',
			command: 'deck.beat_sync',
			checked: (ctx) => ctx.synced,
			disabledWhen: emptyDeck
		},
		{
			id: 'make-master',
			label: 'Make master',
			command: 'deck.master',
			when: (ctx) => !ctx.master,
			disabledWhen: emptyDeck
		},
		{
			id: 'key-lock',
			label: 'Key lock',
			command: 'deck.key_lock',
			checked: (ctx) => ctx.keyLock
		},
		{
			id: 'quantize',
			label: 'Quantize',
			command: 'deck.quantize',
			checked: (ctx) => ctx.quantize
		},
		{
			id: 'slip',
			label: 'Slip',
			command: 'deck.slip',
			checked: (ctx) => ctx.slip
		},
		...DECKS.map((n): MenuContribution<'deck'> => ({
			id: `move-to-${n}`,
			label: `Move track to deck ${n}`,
			command: 'deck.move',
			when: (_ctx, target) => target.deck !== n,
			disabledWhen: emptyDeck
		})),
		...DECKS.map((n): MenuContribution<'deck'> => ({
			id: `double-from-${n}`,
			label: `Instant double from deck ${n}`,
			command: 'deck.instant_double',
			when: (_ctx, target) => target.deck !== n,
			disabledWhen: (ctx, target) => {
				if (!ctx.otherLoaded.includes(n)) return `CH${n} is empty`;
				if (ctx.playing) return `CH${target.deck} is playing - pause it before doubling onto it`;
				return null;
			}
		})),
		{
			id: 'find-in-library',
			label: 'Find in library',
			command: 'playlist.select',
			disabledWhen: emptyDeck
		},
		{
			id: 'track-info',
			label: 'Track info',
			command: 'deck.track_info',
			disabledWhen: emptyDeck
		},
		{
			id: 'reanalyze',
			label: 'Re-analyze',
			command: 'track.reanalyze',
			disabledWhen: emptyDeck
		},
		{
			id: 'grid-lock',
			label: 'Lock beatgrid',
			command: 'track.grid_edit',
			disabledWhen: (ctx, target) =>
				!ctx.loaded
					? `CH${target.deck} is empty`
					: 'beatgrid lock is not built yet - there is no lock flag for a grid; edit the grid in Grid Edit instead'
		}
	],
	'hot-cue': [
		{
			id: 'cue-jump',
			label: (target) => `Jump to cue ${target.slot}`,
			command: 'hot_cue.trigger',
			when: (ctx) => ctx.filled
		},
		{
			id: 'cue-save',
			label: (target, ctx) =>
				ctx.filled ? `Move cue ${target.slot} to playhead` : `Set cue ${target.slot} at playhead`,
			command: 'hot_cue.save',
			disabledWhen: (ctx, target) => {
				if (!ctx.loaded) return `CH${target.deck} is empty`;
				if (ctx.moveLoses === 'loop')
					return `cue ${target.slot} is a loop - moving it would turn it into a point cue`;
				if (ctx.moveLoses === 'color') return `moving cue ${target.slot} would drop its color`;
				return null;
			}
		},
		{
			id: 'cue-clear',
			label: (target) => `Delete cue ${target.slot}`,
			command: 'hot_cue.clear',
			when: (ctx) => ctx.filled
		}
	],
	waveform: [
		{
			// The vocal-lane Fix / add comment pin (FB-12); its own probe may
			// still disable it at run time when the daemon serves no feedback API.
			id: 'vocal-fix-comment',
			label: 'Fix / add comment',
			command: 'feedback.comment',
			when: (ctx) => ctx.loaded && ctx.vocalHit,
			testId: () => 'quick-draw-vocal-fix'
		},
		{
			// AGENT-51: Traktor's Fade In cue / Mixxx's intro start, at the click.
			// The engine snaps it to the nearest downbeat; AutoDJ mixes in there.
			id: 'transition-in',
			label: 'Transition in around here',
			command: 'track.transition_in.set',
			when: (ctx) => ctx.loaded,
			disabledWhen: (ctx) => {
				if (ctx.cueAt === 'stick') return 'a USB stick track keeps no transition-in cue';
				if (ctx.cueAt === 'none') return 'no track time under the pointer';
				return null;
			},
			testId: () => 'quick-draw-transition-in'
		},
		...DECKS.map((deck): MenuContribution<'waveform'> => ({
			// AGENT-50: plan a transition leaving this track near the click, into the named deck.
			id: `transition-out-${deck}`,
			label: `Transition out around here to CH${deck}`,
			command: 'deck.transition_out_here',
			when: (ctx, target) => ctx.loaded && target.deck !== deck && ctx.outTargets.includes(deck),
			disabledWhen: (ctx) => (ctx.cueAt === 'position' ? null : 'no track time under the pointer'),
			testId: () => `quick-draw-transition-out-${deck}`
		})),
		DECK_UNLOAD as MenuContribution<'waveform'>,
		DECK_EXIT_LOOP as MenuContribution<'waveform'>
	],
	'mixer-channel': [
		{
			id: 'eq-reset',
			label: 'Reset EQ',
			command: 'mixer.eq',
			disabledWhen: (ctx) => (ctx.eqFlat ? 'EQ is already flat' : null)
		},
		{
			id: 'filter-reset',
			label: 'Reset filter',
			command: 'mixer.filter',
			disabledWhen: (ctx) => (ctx.filterFlat ? 'filter is already off' : null)
		},
		{
			id: 'channel-cue',
			label: 'Headphone cue',
			command: 'mixer.channel_cue',
			checked: (ctx) => ctx.cue
		},
		{
			id: 'trim-auto-gain',
			label: 'Reset trim to auto gain',
			command: 'mixer.auto_gain',
			disabledWhen: (ctx) => autoGainResetReason(ctx.autoGain, ctx.trimUnity)
		},
		...(['A', 'B', 'THRU'] as const).map((assign): MenuContribution<'mixer-channel'> => ({
			id: `assign-${assign.toLowerCase()}`,
			label: assign === 'THRU' ? 'Crossfader: thru' : `Crossfader: ${assign}`,
			command: 'mixer.assign',
			checked: (ctx) => ctx.assign === assign
		}))
	],
	'mixer-control': [
		{
			id: 'animate',
			label: (target) => `Animate ${target.label}...`,
			command: 'mixer.animate',
			title: () => 'opendj animate <deck> <control> "<to> --over <duration>" (MCP animate_control)',
			testId: () => 'quick-draw-animate'
		},
		{
			id: 'animate-stop',
			label: 'Stop animation',
			command: 'mixer.animate',
			when: (ctx) => ctx.animating,
			testId: () => 'quick-draw-animate-stop'
		},
		...(
			[
				{ control: 'eq', id: 'reset-eq', command: 'mixer.eq' },
				{ control: 'trim', id: 'reset-trim', command: 'mixer.trim' },
				{ control: 'filter', id: 'reset-filter', command: 'mixer.filter' },
				{ control: 'fader', id: 'reset-fader', command: 'mixer.fader' },
				{ control: 'crossfader', id: 'reset-crossfader', command: 'mixer.crossfader' },
				{ control: 'stem', id: 'reset-stem', command: 'stem.gain' }
			] as const
		).map(({ control, id, command }): MenuContribution<'mixer-control'> => ({
			id,
			label: (target) => `Reset ${target.label} to default`,
			command,
			when: (ctx) => ctx.control === control,
			disabledWhen: (ctx, target) =>
				ctx.value === 'default' ? `${target.label} is already at its default` : null,
			testId: () => 'quick-draw-control-reset'
		})),
		{
			id: 'eq-kill',
			label: (target) => `Kill ${target.label}`,
			command: 'mixer.eq',
			when: (ctx) => ctx.control === 'eq',
			disabledWhen: (ctx, target) =>
				ctx.value === 'cut' ? `${target.label} is already cut` : null,
			testId: () => 'quick-draw-eq-kill'
		},
		{
			id: 'trim-auto-gain',
			label: 'Reset trim to auto gain',
			command: 'mixer.auto_gain',
			when: (ctx) => ctx.control === 'trim',
			disabledWhen: (ctx) => autoGainResetReason(ctx.autoGain, ctx.value === 'default'),
			testId: () => 'quick-draw-trim-auto-gain'
		}
	],
	stem: [
		{
			id: 'stem-mute',
			label: (target) => `Mute ${STEM_NAMES[target.stem]}`,
			command: 'stem.mute',
			checked: (ctx) => ctx.muted,
			disabledWhen: (ctx, target) =>
				stemLaneActionReason(ctx.loaded, ctx.stems, ctx.available, target.deck, target.stem),
			testId: () => 'quick-draw-stem-mute'
		},
		{
			id: 'stem-solo',
			label: (target) => `Solo ${STEM_NAMES[target.stem]}`,
			command: 'stem.solo',
			checked: (ctx) => ctx.solo,
			disabledWhen: (ctx, target) =>
				stemLaneActionReason(ctx.loaded, ctx.stems, ctx.available, target.deck, target.stem),
			testId: () => 'quick-draw-stem-solo'
		},
		{
			id: 'stem-levels-reset',
			label: 'Reset stem levels',
			command: 'stem.gain',
			disabledWhen: (ctx, target) =>
				stemLaneActionReason(ctx.loaded, ctx.stems, ctx.available, target.deck, target.stem) ??
				(ctx.levelsUnity ? 'stem levels are already at unity' : null),
			testId: () => 'quick-draw-stem-levels-reset'
		},
		{
			id: 'stems-tiers',
			label: 'Generate stems',
			command: 'track.stems.generate',
			disabledWhen: (ctx, target) => (!ctx.loaded ? `CH${target.deck} is empty` : null),
			testId: () => 'quick-draw-stem-generate'
		}
	],
	'history-row': [
		{
			id: 'delete-play',
			label: 'Delete from history',
			command: 'history.delete_play',
			testId: () => 'history-row-delete-play'
		}
	],
	'history-day': [
		{
			id: 'delete-day',
			label: 'Delete history day',
			command: 'history.delete_day',
			disabledWhen: (ctx) => (ctx.empty ? 'this day has no plays' : null),
			testId: () => 'history-day-delete'
		}
	],
	'perf-empty': [
		...DECKS.map((deck): MenuContribution<'perf-empty'> => ({
			id: `load-selected-${deck}`,
			when: (ctx) => ctx.development,
			label: `Load selection to CH${deck}`,
			command: 'deck.load',
			disabledWhen: (ctx) =>
				ctx.browser ? null : 'the track browser is not open - there is no selection to load',
			testId: () => `quick-draw-load-selected-ch${deck}`
		})),
		...(['waveform', 'list', 'phase-scope', 'phase-meter'] as const).map(
			(view): MenuContribution<'perf-empty'> => ({
				id: `view-${view}`,
				when: (ctx) => ctx.development,
				label: `Layout: ${VIEW_LABEL[view]}`,
				command: 'perf.view',
				checked: (ctx) => ctx.view === view,
				testId: () => `quick-draw-view-${view}`
			})
		),
		{
			id: 'settings',
			label: 'Settings...',
			command: 'app.settings',
			testId: () => 'quick-draw-settings'
		}
	]
};

/**
 * Resolve the menu for one right-click. Pure and total: the same target and
 * context always give the same items, in contribution order.
 */
export function menuFor<K extends MenuTargetKind>(
	target: TargetOf<K>,
	ctx: MenuContextByKind[K]
): ResolvedMenuItem[] {
	const contributions = MENU_CONTRIBUTIONS[target.kind as K] as MenuContribution<K>[];
	const items: ResolvedMenuItem[] = [];
	for (const c of contributions) {
		if (c.when !== undefined && !c.when(ctx, target)) continue;
		const reason = c.disabledWhen?.(ctx, target) ?? null;
		const label = typeof c.label === 'string' ? c.label : c.label(target, ctx);
		const item: ResolvedMenuItem = {
			id: c.id,
			label,
			command: c.command,
			enabled: reason === null,
			title: reason ?? c.title?.(target) ?? label
		};
		if (reason !== null) item.disabledReason = reason;
		if (c.checked !== undefined) item.checked = c.checked(ctx);
		if (c.testId !== undefined) item.testId = c.testId(target);
		items.push(item);
	}
	return items;
}

/** Bucket a listing's FileAvailabilityStatus for the registry. */
export function trackAudioOf(row: {
	file_availability?: string | null;
	file_exists?: boolean | null;
	is_streaming?: boolean | null;
	deck_load_refusal?: 'streaming' | 'cloud_policy_unconfigured' | null;
	offload?: { state: string } | null | undefined;
}): TrackAudio {
	const offload = row.offload?.state;
	if (offload === 'offloaded' || offload === 'restoring') return 'offloaded';
	if (offload === 'temporary') return 'temporary';
	if (row.deck_load_refusal === 'cloud_policy_unconfigured') return 'cloud_unconfigured';
	if (row.deck_load_refusal === 'streaming') return 'streaming';
	const availability = row.file_availability ?? '';
	if (
		row.is_streaming === true ||
		availability === 'streaming' ||
		availability.endsWith('-streaming')
	) {
		return 'streaming';
	}
	if (availability === 'absent' || row.file_exists === false) return 'missing';
	return 'present';
}
