import { expect, fireEvent, fn, userEvent, within } from 'storybook/test';

import type { DeckState } from '$lib/rb/deck-state-types';
import { separateActionView, type SeparateActionView } from '$lib/rb/stem-separate-view';
import type { StemQuickMode } from '$lib/rb/stem-quick-mode';
import type { StemRowCommand, StemRowMode } from '$lib/rb/stem-row-mode';
import type { StemControl, StemControlState, StemDeckState } from '$lib/rb/stem-types';

/**
 * StemRow UI contract, shared by the Svelte story (StemRow.stories.ts) and
 * its React twin (StemRow.stories.tsx). See src/react/README.md.
 *
 * StemRow reads only `deck.deck_id` and `deck.stems`, so the fixture fills
 * those two and casts; every other DeckState field is irrelevant here.
 */

type Args = {
	deck: Pick<DeckState, 'deck_id' | 'stems'>;
	pending: boolean;
	testIdScope?: 'deck' | 'channel';
	onMute: (stem: StemControl) => Promise<void>;
	onSolo: (stem: StemControl) => Promise<void>;
	onGain: (stem: StemControl, value: number) => void;
	onLoad?: () => Promise<void>;
	separate?: SeparateActionView | null;
	onSeparate?: () => Promise<void>;
	onQuickMode?: (mode: StemQuickMode) => Promise<void>;
	mode?: StemRowMode;
	onModeChange?: (mode: StemRowMode) => void;
	onStemCommand?: (command: StemRowCommand) => Promise<void>;
	stemsResetOn?: boolean;
	onOpenResetConfig?: (el: HTMLElement) => void;
};
type Ctx = { canvasElement: HTMLElement; args: Args };

const ctl = (over: Partial<StemControlState> = {}): StemControlState => ({ muted: false, solo: false, gain: 0.5, fx_send: 0, ...over });

function deck(deck_id: 1 | 2 | 3 | 4, stems: Partial<StemDeckState>): DeckState {
	const full: StemDeckState = {
		status: 'ready',
		source: 'demucs',
		model: 'htdemucs',
		layout: 'demucs4',
		available_controls: ['vocal', 'instrumental', 'drums', 'bass', 'other'],
		alignment: null,
		controls: { vocal: ctl(), instrumental: ctl(), drums: ctl(), bass: ctl(), other: ctl() },
		error: null,
		load: null,
		...stems
	};
	return { deck_id, stems: full } as DeckState;
}

const chips = (root: HTMLElement): HTMLButtonElement[] => Array.from(root.querySelectorAll<HTMLButtonElement>('button.chip'));
const chipText = (root: HTMLElement): string[] => chips(root).map((c) => c.textContent?.trim() ?? '');

/** A NO STEMS deck (STEM-48, STEM-77), shaped as stem-graph's `unavailableStemDeckState`
 * reports it; not imported from there, since that module pulls the audio engine into the
 * React type check. */
const noStems = (deck_id: 1 | 2 | 3 | 4): DeckState =>
	deck(deck_id, {
		status: 'unavailable',
		source: null,
		model: null,
		layout: null,
		available_controls: [],
		error: 'no bundle on this machine and none indexed in the cloud'
	});
/** Every separate view comes from `separateActionView`, the function the deck uses. */
const SEPARATE_BASE = { refusal: null, checking: false, job: null, enqueueError: null, starting: false, probed: true };

/** The separate button renders the view it is given, with the deck's testid, and clicks only when enabled. */
async function expectSeparate({ canvasElement, args }: Ctx, deckId: number, enabled: boolean): Promise<void> {
	const view = args.separate as SeparateActionView;
	const button = within(canvasElement).getByTestId(`stem-separate-deck-${deckId}`);
	await expect(button).toHaveClass('status', 'action', 'separate');
	await expect(button).toHaveTextContent(view.label);
	await expect(button).toHaveAttribute('title', view.tip);
	await expect(button).toHaveAttribute('aria-label', `${view.label} deck ${deckId}`);
	await expect(button).toHaveAttribute('data-performance-control', 'stem-separate');
	if (enabled) {
		await expect(button).toBeEnabled();
		await userEvent.click(button);
		await expect(args.onSeparate).toHaveBeenCalledTimes(1);
	} else {
		await expect(button).toBeDisabled();
		// A pointer click, as a user makes it: a disabled button never receives one.
		await userEvent.click(button);
		await expect(args.onSeparate).not.toHaveBeenCalled();
	}
	await expect(args.onLoad).not.toHaveBeenCalled();
}

const READY_TIP = 'real htdemucs stems (demucs4) - click mute, Shift+click solo';

/** STEMPERF-11695: the quick chips light from the read model alone. */
async function expectQuickActive(root: HTMLElement, deckId: number, active: StemQuickMode | null): Promise<void> {
	for (const mode of ['aca', 'inst', 'all'] as const) {
		await expect(within(root).getByTestId(`stem-quick-${mode}-deck-${deckId}`)).toHaveAttribute('data-active', String(mode === active));
	}
}

const RESET_TIP = 'Reset level, stems, EQ, trim, or filter when a new track loads. Open DJ resets; your controller does not.';

/** DECKGAP-7691: the RST chip shows its armed state, opens the panel anchored on itself, and leaves the stem callbacks alone. */
async function expectResetChip({ canvasElement, args }: Ctx, scope: 'deck' | 'channel', deckId: number, armed: boolean): Promise<void> {
	const canvas = within(canvasElement);
	const reset = canvas.getByTestId(`track-load-reset-${scope}-${deckId}`);
	await expect(reset).toHaveClass('reset-cfg');
	await expect(reset).toHaveTextContent('RST');
	await expect(reset).toHaveAttribute('type', 'button');
	await expect(reset).toHaveAttribute('data-track-load-reset-open');
	await expect(reset).toHaveAttribute('aria-label', `Reset level, stems, EQ when a new track loads, deck ${deckId}`);
	await expect(reset).toHaveAttribute('title', RESET_TIP);
	await expect(reset).toBeEnabled();
	if (armed) await expect(reset).toHaveClass('armed');
	else await expect(reset).not.toHaveClass('armed');

	await userEvent.click(reset);
	await expect(args.onOpenResetConfig).toHaveBeenCalledTimes(1);
	await expect(args.onOpenResetConfig).toHaveBeenCalledWith(reset);
	await expect(args.onMute).not.toHaveBeenCalled();
	await expect(args.onSolo).not.toHaveBeenCalled();
	await expect(args.onGain).not.toHaveBeenCalled();

	await userEvent.click(canvas.getByTestId(`stem-vocal-${scope}-${deckId}`));
	await expect(args.onMute).toHaveBeenCalledTimes(1);
	await expect(args.onMute).toHaveBeenCalledWith('vocal');
	await expect(args.onOpenResetConfig).toHaveBeenCalledTimes(1);
	// The parent owns the armed state; clicks alone never flip it.
	if (armed) await expect(reset).toHaveClass('armed');
	else await expect(reset).not.toHaveClass('armed');
}

export const contracts = {
	/** Four-stem bundle: five live chips, mute and solo state shown, click mutes, Shift+click solos. */
	ReadyDemucs: {
		args: {
			deck: deck(2, {
				controls: { vocal: ctl({ muted: true }), instrumental: ctl(), drums: ctl({ solo: true }), bass: ctl(), other: ctl() }
			}),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const group = canvas.getByRole('group', { name: 'stem controls deck 2' });
			await expect(group).toHaveAttribute('data-stems-status', 'ready');
			await expect(group).toHaveAttribute('data-stems-state', 'ready');
			await expect(group).not.toHaveAttribute('data-stems-phase');
			await expect(group).toHaveAttribute('title', READY_TIP);
			await expect(canvas.getByText('MUTE')).toHaveClass('mute');
			await expect(chipText(canvasElement)).toEqual(['VOCAL', 'INST', 'DRUMS', 'BASS', 'HARM']);
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeEnabled();
				await expect(chip).toHaveAttribute('aria-busy', 'false');
			}

			const vocal = canvas.getByTestId('stem-vocal-deck-2');
			await expect(vocal).toHaveClass('muted');
			await expect(vocal).toHaveAttribute('aria-pressed', 'true');
			await expect(vocal).toHaveAttribute('data-muted', 'true');
			await expect(vocal).toHaveAttribute('data-solo', 'false');
			await expect(vocal).toHaveAttribute('aria-busy', 'false');
			await expect(vocal).toHaveAttribute('data-unavailable', 'false');
			await expect(vocal).toHaveAttribute('data-performance-control', 'stem-vocal');
			await expect(vocal).toHaveAttribute('title', `VOCAL stem is muted now, level 0.0 dB. Click to mute, Shift+click to solo, scroll for level, double-click for unity. ${READY_TIP}`);
			const drums = canvas.getByTestId('stem-drums-deck-2');
			await expect(drums).toHaveClass('solo');
			await expect(drums).toHaveAttribute('title', `DRUMS stem is solo selected, level 0.0 dB. Click to mute, Shift+click to solo, scroll for level, double-click for unity. ${READY_TIP}`);
			const inst = canvas.getByRole('button', { name: 'INST stem mute deck 2' });
			await expect(inst).toHaveAttribute(
				'title',
				`INST stem is unmuted (other solo/group controls still apply), level 0.0 dB. Click to mute, Shift+click to solo, scroll for level, double-click for unity. ${READY_TIP}`
			);
			await expect(inst.style.getPropertyValue('--chip-color').trim()).toBe('var(--rb-stem-instrumental, #9ad67a)');

			await userEvent.click(inst);
			await expect(args.onMute).toHaveBeenCalledWith('instrumental');
			await fireEvent.click(canvas.getByTestId('stem-bass-deck-2'), { shiftKey: true });
			await expect(args.onSolo).toHaveBeenCalledWith('bass');
			await expect(args.onMute).toHaveBeenCalledTimes(1);
			// No status text while the chips speak for themselves.
			await expect(canvasElement.querySelector('.status')).toBeNull();
			// STEMPERF-11699: no level bar while every stem sits at unity.
			await expect(canvasElement.querySelector('.chip .level')).toBeNull();
		}
	},
	/** STEMPERF-11699: VOCAL at -6 dB and DRUMS at +3 dB show a level bar; click mutes at once, double-click returns to unity. */
	LevelsOffUnity: {
		args: {
			deck: deck(1, {
				controls: { vocal: ctl({ gain: 0.25 }), instrumental: ctl(), drums: ctl({ gain: 0.75 }), bass: ctl(), other: ctl() }
			}),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const vocal = canvas.getByTestId('stem-vocal-deck-1');
			await expect(vocal.querySelector<HTMLElement>('.level')?.style.height).toBe('1px');
			await expect(vocal.getAttribute('title')).toContain('level -6.0 dB');
			const drums = canvas.getByTestId('stem-drums-deck-1');
			await expect(drums.querySelector<HTMLElement>('.level')?.style.height).toBe('3px');
			await expect(drums.getAttribute('title')).toContain('level +3.0 dB');
			await expect(canvas.getByTestId('stem-instrumental-deck-1').querySelector('.level')).toBeNull();
			await fireEvent.click(vocal);
			// Class A: a click off unity mutes at once, no double-click window.
			await expect(args.onMute).toHaveBeenCalledTimes(1);
			await expect(args.onMute).toHaveBeenCalledWith('vocal');
			await fireEvent.dblClick(vocal);
			await expect(args.onGain).toHaveBeenCalledWith('vocal', 0.5);
			// The dblclick itself sends no stem_mute.
			await expect(args.onMute).toHaveBeenCalledTimes(1);
		}
	},
	/** Two-stem RoFormer bundle on a mixer channel: BASS/HARM hidden, DRUMS inert with the reason, 3-letter labels. */
	RoformerChannel: {
		args: {
			deck: deck(1, { source: 'roformer', model: 'roformer', layout: 'roformer2', available_controls: ['vocal', 'instrumental'] }),
			pending: false,
			testIdScope: 'channel',
			onMute: fn(),
			onSolo: fn(),
			onGain: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			await expect(chipText(canvasElement)).toEqual(['VOC', 'INS', 'DRU']);
			const drums = canvas.getByTestId('stem-drums-channel-1');
			await expect(drums).toBeDisabled();
			await expect(drums).toHaveClass('unavailable');
			await expect(drums).toHaveAttribute('data-unavailable', 'true');
			await expect(drums).toHaveAttribute(
				'title',
				'DRUMS is not a separate stem in this roformer2 - it is mixed into INST, so it cannot be muted on its own'
			);
			await expect(canvas.getByTestId('stem-vocal-channel-1')).toBeEnabled();
			await userEvent.click(canvas.getByTestId('stem-vocal-channel-1'));
			await expect(args.onMute).toHaveBeenCalledWith('vocal');
		}
	},
	/** A failed load with onLoad: chips disabled, a RETRY action button that calls onLoad. */
	FailedRetry: {
		args: {
			deck: deck(3, { status: 'error', source: null, model: null, layout: null, available_controls: [], error: 'decode failed' }),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			await expect(chipText(canvasElement)).toEqual(['VOCAL', 'INST', 'DRUMS']);
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'false');
			}
			const retry = canvas.getByRole('button', { name: 'Stems failed to load: decode failed. Click to retry. Deck 3.' });
			await expect(retry).toHaveClass('status', 'action', 'failed');
			await expect(retry).toHaveTextContent('STEMS FAILED - RETRY');
			await expect(retry).toHaveAttribute('data-stems-action', 'retry');
			await expect(retry).toHaveAttribute('data-testid', 'stem-status-deck-3');
			await userEvent.click(retry);
			await expect(args.onLoad).toHaveBeenCalledTimes(1);
		}
	},
	/** A cloud fetch in flight: a busy status label with file progress, chips busy and disabled. */
	Fetching: {
		args: {
			deck: deck(4, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'fetching', progress: { files_total: 4, files_done: 2, bytes_done: 3 * 1024 * 1024 }, reason: null }
			}),
			pending: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const group = canvas.getByRole('group', { name: 'stem controls deck 4' });
			await expect(group).toHaveAttribute('data-stems-phase', 'fetching');
			const status = canvas.getByRole('status');
			await expect(status).toHaveClass('status', 'busy');
			await expect(status).toHaveTextContent('FETCHING STEMS 2/4');
			await expect(status).toHaveAttribute('data-stems-state', 'fetching');
			await expect(status).toHaveAttribute(
				'title',
				"Fetching this track's stems from the cloud: 2 of 4 files, 3.0 MB so far. The deck already plays; the stem buttons switch on when this finishes."
			);
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
			await expect(args.onLoad).not.toHaveBeenCalled();
		}
	},
	/** Probing for stem availability: busy status, chips disabled, no load action. */
	Probing: {
		args: {
			deck: deck(1, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'probing', progress: null, reason: null }
			}),
			pending: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const tip = 'Checking whether this track has stems. The deck already plays; the stem buttons switch on when this finishes.';
			const group = canvas.getByRole('group', { name: 'stem controls deck 1' });
			await expect(group).toHaveAttribute('data-stems-status', 'loading');
			await expect(group).toHaveAttribute('data-stems-state', 'probing');
			await expect(group).toHaveAttribute('title', tip);
			const status = canvas.getByRole('status');
			await expect(status).toHaveClass('status', 'busy');
			await expect(status).toHaveTextContent('CHECKING STEMS');
			await expect(status).toHaveAttribute('data-stems-state', 'probing');
			await expect(status).toHaveAttribute('title', tip);
			await expect(status).not.toHaveAttribute('data-stems-action');
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
			await expect(args.onLoad).not.toHaveBeenCalled();
			await expect(canvasElement.querySelector('button[data-performance-control="stem-load"]')).toBeNull();
		}
	},
	/** Local stem files downloading: busy status, chips disabled, no load action. */
	Downloading: {
		args: {
			deck: deck(2, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'downloading', progress: null, reason: null }
			}),
			pending: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const tip = 'Reading the stem files from this machine. The deck already plays; the stem buttons switch on when this finishes.';
			const group = canvas.getByRole('group', { name: 'stem controls deck 2' });
			await expect(group).toHaveAttribute('data-stems-status', 'loading');
			await expect(group).toHaveAttribute('data-stems-state', 'downloading');
			await expect(group).toHaveAttribute('title', tip);
			const status = canvas.getByRole('status');
			await expect(status).toHaveClass('status', 'busy');
			await expect(status).toHaveTextContent('LOADING STEMS');
			await expect(status).toHaveAttribute('data-stems-state', 'downloading');
			await expect(status).toHaveAttribute('title', tip);
			await expect(status).not.toHaveAttribute('data-stems-action');
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
			await expect(args.onLoad).not.toHaveBeenCalled();
			await expect(canvasElement.querySelector('button[data-performance-control="stem-load"]')).toBeNull();
		}
	},
	/** #12449: stems downloading with no command pending: the chips still read busy from the deck state. */
	LoadingNotPending: {
		args: {
			deck: deck(2, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'downloading', progress: null, reason: null }
			}),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement }: Ctx) => {
			const canvas = within(canvasElement);
			const group = canvas.getByRole('group', { name: 'stem controls deck 2' });
			await expect(group).toHaveAttribute('data-stems-phase', 'downloading');
			await expect(canvas.getByRole('status')).toHaveClass('status', 'busy');
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
		}
	},
	/** Stem audio decoding: busy status, chips disabled, no load action. */
	Decoding: {
		args: {
			deck: deck(3, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'decoding', progress: null, reason: null }
			}),
			pending: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const tip = 'Decoding the stem audio. The deck already plays; the stem buttons switch on when this finishes.';
			const group = canvas.getByRole('group', { name: 'stem controls deck 3' });
			await expect(group).toHaveAttribute('data-stems-status', 'loading');
			await expect(group).toHaveAttribute('data-stems-state', 'decoding');
			await expect(group).toHaveAttribute('title', tip);
			const status = canvas.getByRole('status');
			await expect(status).toHaveClass('status', 'busy');
			await expect(status).toHaveTextContent('DECODING STEMS');
			await expect(status).toHaveAttribute('data-stems-state', 'decoding');
			await expect(status).toHaveAttribute('title', tip);
			await expect(status).not.toHaveAttribute('data-stems-action');
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
			await expect(args.onLoad).not.toHaveBeenCalled();
			await expect(canvasElement.querySelector('button[data-performance-control="stem-load"]')).toBeNull();
		}
	},
	/** Load held back until the user opts in: load_now action, chips idle but disabled. */
	Waiting: {
		args: {
			deck: deck(4, {
				status: 'loading',
				available_controls: [],
				load: {
					phase: 'waiting',
					progress: null,
					reason: 'this machine is under memory pressure while a deck is playing'
				}
			}),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const tip =
				'Stems are held back: this machine is under memory pressure while a deck is playing. Click to load them now.';
			const group = canvas.getByRole('group', { name: 'stem controls deck 4' });
			await expect(group).toHaveAttribute('data-stems-status', 'loading');
			await expect(group).toHaveAttribute('data-stems-state', 'waiting');
			await expect(group).toHaveAttribute('title', tip);
			const loadNow = canvas.getByRole('button', { name: 'STEMS WAITING - LOAD NOW deck 4' });
			await expect(loadNow).toHaveClass('status', 'action');
			await expect(loadNow).not.toHaveClass('busy', 'failed');
			await expect(loadNow).toHaveTextContent('STEMS WAITING - LOAD NOW');
			await expect(loadNow).toHaveAttribute('data-stems-state', 'waiting');
			await expect(loadNow).toHaveAttribute('data-stems-action', 'load_now');
			await expect(loadNow).toHaveAttribute('data-performance-control', 'stem-load');
			await expect(loadNow).toHaveAttribute('data-testid', 'stem-status-deck-4');
			await expect(loadNow).toHaveAttribute('title', tip);
			await expect(loadNow).toHaveAttribute('aria-label', 'STEMS WAITING - LOAD NOW deck 4');
			await expect(loadNow).toBeEnabled();
			await userEvent.click(loadNow);
			await expect(args.onLoad).toHaveBeenCalledTimes(1);
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'false');
			}
		}
	},
	/** Decoded stems taking over playback: busy status, chips disabled, no load action. */
	Switching: {
		args: {
			deck: deck(1, {
				status: 'loading',
				available_controls: [],
				load: { phase: 'switching', progress: null, reason: null }
			}),
			pending: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const tip = 'The stems are decoded and are taking over the playing deck without stopping it.';
			const group = canvas.getByRole('group', { name: 'stem controls deck 1' });
			await expect(group).toHaveAttribute('data-stems-status', 'loading');
			await expect(group).toHaveAttribute('data-stems-state', 'switching');
			await expect(group).toHaveAttribute('title', tip);
			const status = canvas.getByRole('status');
			await expect(status).toHaveClass('status', 'busy');
			await expect(status).toHaveTextContent('SWITCHING TO STEMS');
			await expect(status).toHaveAttribute('data-stems-state', 'switching');
			await expect(status).toHaveAttribute('title', tip);
			await expect(status).not.toHaveAttribute('data-stems-action');
			for (const chip of chips(canvasElement)) {
				await expect(chip).toBeDisabled();
				await expect(chip).toHaveAttribute('aria-busy', 'true');
			}
			await expect(args.onLoad).not.toHaveBeenCalled();
			await expect(canvasElement.querySelector('button[data-performance-control="stem-load"]')).toBeNull();
		}
	},
	/** NO STEMS with no separate action wired: the status label only, no button (what the mixer strip shows). */
	NoStemsNoAction: {
		args: { deck: noStems(1), pending: false, onMute: fn(), onSolo: fn(),
			onGain: fn(), onLoad: fn(), separate: null, onSeparate: fn() } satisfies Args,
		play: async ({ canvasElement }: Ctx) => {
			const group = within(canvasElement).getByRole('group', { name: 'stem controls deck 1' });
			await expect(group).not.toHaveAttribute('data-stems-phase');
			await expect(within(canvasElement).getByTestId('stem-status-deck-1')).toHaveAttribute('data-stems-state', 'none');
			await expect(canvasElement.querySelector('.separate')).toBeNull();
		}
	},
	/** A stems source answers: one click separates this track (STEM-77). */
	NoStemsSeparate: {
		args: {
			deck: noStems(1),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn(),
			separate: separateActionView(SEPARATE_BASE),
			onSeparate: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('stem-status-deck-1')).toHaveAttribute('data-stems-state', 'none');
			await expectSeparate(ctx, 1, true);
		}
	},
	/** No source on this machine: the button is inert and says why on hover. */
	NoStemsNoSource: {
		args: {
			deck: noStems(2),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn(),
			separate: separateActionView({ ...SEPARATE_BASE, refusal: 'this build has no GPU relay and no local separator' }),
			onSeparate: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('stem-status-deck-2')).toHaveAttribute('data-stems-state', 'none');
			await expectSeparate(ctx, 2, false);
		}
	},
	/** The job is queued: named, inert until it finishes. */
	NoStemsQueued: {
		args: {
			deck: noStems(3),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn(),
			separate: separateActionView({ ...SEPARATE_BASE, job: { id: 'job-42', status: 'queued' } }),
			onSeparate: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('stem-status-deck-3')).toHaveAttribute('data-stems-state', 'none');
			await expectSeparate(ctx, 3, false);
		}
	},
	/** The job failed: the button offers another try and carries the error. */
	NoStemsFailed: {
		args: {
			deck: noStems(4),
			pending: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onLoad: fn(),
			separate: separateActionView({ ...SEPARATE_BASE, job: { id: 'job-42', status: 'failed', error: 'relay answered HTTP 503' } }),
			onSeparate: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('stem-status-deck-4')).toHaveAttribute('data-stems-state', 'none');
			await expectSeparate(ctx, 4, true);
		}
	},
	/** STEMPERF-11695: VOCAL soloed alone lights ACA; ALL asks for everything. */
	QuickAca: {
		args: { deck: deck(1, { controls: { vocal: ctl({ solo: true }), instrumental: ctl(), drums: ctl(), bass: ctl(), other: ctl() } }), pending: false, onMute: fn(), onSolo: fn(), onGain: fn(), onQuickMode: fn() } satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			await expectQuickActive(canvasElement, 1, 'aca');
			await userEvent.click(within(canvasElement).getByTestId('stem-quick-all-deck-1'));
			await expect(args.onQuickMode).toHaveBeenCalledWith('all');
		}
	},
	/** VOCAL the only mute, no solo: INST is lit; ACA asks for the acapella. */
	QuickInst: {
		args: { deck: deck(1, { controls: { vocal: ctl({ muted: true }), instrumental: ctl(), drums: ctl(), bass: ctl(), other: ctl() } }), pending: false, onMute: fn(), onSolo: fn(), onGain: fn(), onQuickMode: fn() } satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			await expectQuickActive(canvasElement, 1, 'inst');
			await userEvent.click(within(canvasElement).getByTestId('stem-quick-aca-deck-1'));
			await expect(args.onQuickMode).toHaveBeenCalledWith('aca');
		}
	},
	/** VOCAL soloed with DRUMS muted matches no quick mode. */
	QuickCustom: {
		args: { deck: deck(1, { controls: { vocal: ctl({ solo: true }), instrumental: ctl(), drums: ctl({ muted: true }), bass: ctl(), other: ctl() } }), pending: false, onMute: fn(), onSolo: fn(), onGain: fn(), onQuickMode: fn() } satisfies Args,
		play: async ({ canvasElement }: Ctx) => {
			await expectQuickActive(canvasElement, 1, null);
			await expect(within(canvasElement).getByTestId('stem-quick-aca-deck-1')).toBeEnabled();
		}
	},
	/** Stems not ready: the quick chips are inert and carry the STEM-48 status tip. */
	QuickLoading: {
		args: { deck: deck(1, { status: 'loading', load: { phase: 'decoding', progress: null, reason: null } }), pending: false, onMute: fn(), onSolo: fn(), onGain: fn(), onQuickMode: fn() } satisfies Args,
		play: async ({ canvasElement }: Ctx) => {
			const group = within(canvasElement).getByRole('group', { name: 'stem controls deck 1' });
			await expect(group).toHaveAttribute('data-stems-phase', 'decoding');
			const groupTitle = group.getAttribute('title') ?? '';
			await expect(groupTitle).not.toBe('');
			for (const mode of ['aca', 'inst', 'all'] as const) {
				const button = within(canvasElement).getByTestId(`stem-quick-${mode}-deck-1`);
				await expect(button).toBeDisabled();
				await expect(button.getAttribute('title') ?? '').toContain(groupTitle);
			}
		}
	},
	/** STEMPERF-11755: MUTE mode with the mode button and onStemCommand dispatch. */
	ModeMute: {
		args: {
			deck: deck(2, {}),
			pending: false,
			mode: 'mute',
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onModeChange: fn(),
			onStemCommand: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const modeBtn = canvas.getByTestId('stem-row-mode-deck-2');
			await expect(modeBtn).toHaveTextContent('MUTE');
			await expect(modeBtn).toHaveAttribute('data-mode', 'mute');
			await expect(modeBtn.getAttribute('title') ?? '').toContain('Click to mute');
			await userEvent.click(canvas.getByTestId('stem-vocal-deck-2'));
			await expect(args.onStemCommand).toHaveBeenCalledWith({
				type: 'stem_mute',
				deck: 2,
				stem: 'vocal',
				muted: true
			});
			await fireEvent.click(canvas.getByTestId('stem-bass-deck-2'), { shiftKey: true });
			await expect(args.onStemCommand).toHaveBeenCalledWith({
				type: 'stem_solo',
				deck: 2,
				stem: 'bass',
				solo: true
			});
			await userEvent.click(modeBtn);
			await expect(args.onModeChange).toHaveBeenCalledWith('solo');
		}
	},
	/** STEMPERF-11755: SOLO mode exclusive solo and clear-on-repeat. */
	ModeSolo: {
		args: {
			deck: deck(1, {
				controls: { vocal: ctl({ solo: true }), instrumental: ctl(), drums: ctl(), bass: ctl(), other: ctl() }
			}),
			pending: false,
			mode: 'solo',
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onModeChange: fn(),
			onStemCommand: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const canvas = within(canvasElement);
			const modeBtn = canvas.getByTestId('stem-row-mode-deck-1');
			await expect(modeBtn).toHaveTextContent('SOLO');
			await userEvent.click(canvas.getByTestId('stem-vocal-deck-1'));
			await expect(args.onStemCommand).toHaveBeenCalledWith({
				type: 'stem_solo',
				deck: 1,
				stem: 'vocal',
				solo: false
			});
			await userEvent.click(canvas.getByTestId('stem-drums-deck-1'));
			await expect(args.onStemCommand).toHaveBeenCalledWith({
				type: 'stem_solo',
				deck: 1,
				stem: 'drums',
				solo: true,
				exclusive: true
			});
			await fireEvent.click(canvas.getByTestId('stem-bass-deck-1'), { shiftKey: true });
			await expect(args.onStemCommand).toHaveBeenCalledWith({
				type: 'stem_mute',
				deck: 1,
				stem: 'bass',
				muted: true
			});
			await userEvent.click(modeBtn);
			await expect(args.onModeChange).toHaveBeenCalledWith('mute');
		}
	},
	/** STEMPERF-11755: roformer2 DRUMS chip stays inert in SOLO mode. */
	ModeSoloRoformer: {
		args: {
			deck: deck(1, { source: 'roformer', model: 'roformer', layout: 'roformer2', available_controls: ['vocal', 'instrumental'] }),
			pending: false,
			mode: 'solo',
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onModeChange: fn(),
			onStemCommand: fn()
		} satisfies Args,
		play: async ({ canvasElement, args }: Ctx) => {
			const drums = within(canvasElement).getByTestId('stem-drums-deck-1');
			await expect(drums).toBeDisabled();
			await userEvent.click(drums);
			await expect(args.onStemCommand).not.toHaveBeenCalled();
		}
	},
	/** #12456: the RST chip with the stems reset off. */
	ResetOff: {
		args: {
			deck: deck(1, {}),
			pending: false,
			stemsResetOn: false,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onOpenResetConfig: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			const chip = within(ctx.canvasElement).getByTestId('track-load-reset-deck-1');
			await expect(chip).not.toHaveClass('armed');
			await expectResetChip(ctx, 'deck', 1, false);
		}
	},
	/** #12456: the RST chip armed while the stems reset is on. */
	ResetArmed: {
		args: {
			deck: deck(1, {}),
			pending: false,
			stemsResetOn: true,
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			onOpenResetConfig: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			const chip = within(ctx.canvasElement).getByTestId('track-load-reset-deck-1');
			await expect(chip).toHaveClass('armed');
			await expectResetChip(ctx, 'deck', 1, true);
		}
	},
	/** DECKGAP-7691: the RST chip unarmed on a loaded deck; a click opens the panel on the chip, a stem click does not. */
	ResetChipUnarmed: {
		args: { deck: deck(2, {}), pending: false, onMute: fn(), onSolo: fn(), onGain: fn(), stemsResetOn: false, onOpenResetConfig: fn() } satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('track-load-reset-deck-2')).toHaveTextContent('RST');
			await expectResetChip(ctx, 'deck', 2, false);
		}
	},
	/** The stems reset is on: the RST chip shows armed on a mixer channel, with the same callbacks. */
	ResetChipArmed: {
		args: {
			deck: deck(3, {}),
			pending: false,
			testIdScope: 'channel',
			onMute: fn(),
			onSolo: fn(),
			onGain: fn(),
			stemsResetOn: true,
			onOpenResetConfig: fn()
		} satisfies Args,
		play: async (ctx: Ctx) => {
			await expect(within(ctx.canvasElement).getByTestId('track-load-reset-channel-3')).toHaveTextContent('RST');
			await expectResetChip(ctx, 'channel', 3, true);
		}
	}
};
