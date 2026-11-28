/**
 * OJ3: the buttons under each finished OJ reply. Pure: the sidebar draws them, the snapshot lists
 * them for agents, and both read this one fold over the conversation items.
 *
 * In order, at most four per reply, a label shown once:
 * 1. OJ's own, from its `reply_buttons` call, then those a skill tool's result carries
 *    (OJ-SKILLS: Open in editor, Undo), in the same shape.
 * 2. A jump `view_open` held back (a deck was audible): Show it.
 * 3. Defaults: Show it after a new set or playlist (the set wins), unless OJ already went there;
 *    otherwise Undo after an edit OJ made, and Load on deck N for the top loadable search hit when
 *    a deck is free.
 */
import type { Item } from './agent-session';
import {
	ojWorkForItem,
	ojWorkKey,
	readOjWorkResult,
	type OjWorkRef,
	type OjWorkState
} from './oj-work';
import { parseOjJumpTarget, type OjJumpOutcome, type OjJumpTarget } from './oj-jump';

export const OJ_MAX_BUTTONS = 4;

/** Every button label OJ writes itself (alternatives for the owner: .tmp/app-wed18/oj3/LABELS.md). */
export const OJ_BUTTON_WORDS = {
	show: 'Show it',
	undo: 'Undo',
	load: (deck: number) => `Load on deck ${deck}`
} as const;

export type OjButtonAction =
	| { kind: 'tool'; tool: string; arguments: Record<string, unknown> }
	| { kind: 'jump'; target: OjJumpTarget };

export interface OjButton {
	id: string;
	label: string;
	action: OjButtonAction;
	/** Optional short explainer; shown beside the panel on hover and posted on press. */
	description?: string;
	/** Repeatable status read bound to this exact operation. */
	work?: OjWorkRef;
}

export interface OjButtonContext {
	/** The deck a Load button fills, or null when none is free (or no Gig page is open). */
	freeDeck: number | null;
	/** Missing means the initial read is pending, never that the target ended. */
	work?: Readonly<Record<string, OjWorkState>>;
	/** Pressed buttons by id: each keeps the label and action it was pressed with. */
	kept: Readonly<Record<string, OjButton>>;
}

/** Skill tools whose results carry buttons in the reply_buttons shape (OJ-SKILLS). */
const SKILL_BUTTON_TOOLS = new Set(['skill_save', 'skill_delete', 'skill_restore', 'skill_offer']);

/** Edits OJ's playlist history steps back (playlist_undo). */
const PLAYLIST_EDITS = new Set([
	'playlist_add_tracks',
	'playlist_remove_tracks',
	'playlist_reorder',
	'playlist_rename'
]);
/** Edits OJ's own undo session steps back (undo_last). */
const SESSION_EDITS = new Set(['tag_create', 'tag_assign', 'tag_unassign']);

type ToolItem = Extract<Item, { kind: 'tool' }>;

const record = (value: unknown): Record<string, unknown> | null =>
	typeof value === 'object' && value !== null && !Array.isArray(value)
		? (value as Record<string, unknown>)
		: null;

function jump(target: Record<string, unknown> | null): OjButtonAction | null {
	if (target === null) return null;
	try {
		return { kind: 'jump', target: parseOjJumpTarget(target, { ignore: ['name'] }) };
	} catch {
		return null;
	}
}

/** The buttons one reply_buttons (or skill tool) result carries. */
function ownButtons(item: ToolItem): OjButton[] {
	const list = record(item.result)?.buttons;
	if (!Array.isArray(list)) return [];
	return list.flatMap((raw, index) => {
		const one = record(raw);
		if (one === null || typeof one.label !== 'string') return [];
		const action: OjButtonAction | null =
			typeof one.tool === 'string'
				? { kind: 'tool', tool: one.tool, arguments: record(one.arguments) ?? {} }
				: jump(record(one.place));
		if (action === null) return [];
		const description =
			typeof one.description === 'string' && one.description.trim() !== ''
				? one.description
				: undefined;
		return description === undefined
			? [{ id: `${item.call.id}:${index}`, label: one.label, action }]
			: [{ id: `${item.call.id}:${index}`, label: one.label, action, description }];
	});
}

function showTarget(item: ToolItem): Record<string, unknown> | null {
	const result = record(item.result);
	switch (item.call.name) {
		case 'playlist_create':
			return typeof result?.playlist_id === 'string'
				? { place: 'playlist', playlist_id: result.playlist_id }
				: null;
		case 'set_create': {
			const set = record(result?.set);
			return typeof set?.set_id === 'number' && typeof item.call.arguments.playlist_id === 'string'
				? { place: 'set', playlist_id: item.call.arguments.playlist_id, set_id: set.set_id }
				: null;
		}
		default:
			return null;
	}
}

function loadButton(item: ToolItem, freeDeck: number | null): OjButton | null {
	if (item.call.name !== 'library_search' || freeDeck === null) return null;
	const rows = record(item.result)?.items;
	const top = Array.isArray(rows)
		? rows.map(record).find((row) => row?.loadable === true)
		: undefined;
	if (typeof top?.stable_id !== 'string') return null;
	return {
		id: `${item.call.id}:load`,
		label: OJ_BUTTON_WORDS.load(freeDeck),
		action: {
			kind: 'tool',
			tool: 'deck_load',
			arguments: { deck: freeDeck, stable_id: top.stable_id }
		}
	};
}

function undoButton(item: ToolItem): OjButton | null {
	const tool = PLAYLIST_EDITS.has(item.call.name)
		? 'playlist_undo'
		: SESSION_EDITS.has(item.call.name)
			? 'undo_last'
			: null;
	return tool === null
		? null
		: {
				id: `${item.call.id}:undo`,
				label: OJ_BUTTON_WORDS.undo,
				action: { kind: 'tool', tool, arguments: {} }
			};
}

/** The buttons of one reply (the items after one user message). */
function replyButtons(reply: Item[], context: OjButtonContext): OjButton[] {
	const done = reply.filter(
		(item): item is ToolItem => item.kind === 'tool' && item.status === 'ok'
	);
	const boundChecks: OjButton[] = done.flatMap((item) => {
		const work = ojWorkForItem(item);
		if (!work) return [];
		return [
			{
				id: `${item.call.id}:check:${ojWorkKey(work)}`,
				label: 'Check',
				work,
				action: {
					kind: 'tool',
					tool: work.kind === 'duty' ? 'duty_list' : 'stems_job',
					arguments: work.kind === 'duty' ? { duty_id: work.id } : { job_id: work.id }
				}
			}
		];
	});
	const checks = boundChecks.filter(
		(button) => button.work && context.work?.[ojWorkKey(button.work)]?.live !== false
	);
	// An explicit copy of the same read must not reappear after the bound control ends.
	const boundActions = new Set(boundChecks.map((button) => JSON.stringify(button.action)));
	const own = [
		...done.filter((item) => item.call.name === 'reply_buttons'),
		...done.filter((item) => SKILL_BUTTON_TOOLS.has(item.call.name))
	]
		.flatMap(ownButtons)
		.filter((button) => !boundActions.has(JSON.stringify(button.action)));
	const wentThere = done.some(
		(item) => item.call.name === 'view_open' && record(item.result)?.jumped === true
	);
	const heldJumps = done.flatMap((item) => {
		const result = record(item.result);
		const action =
			item.call.name === 'view_open' && result?.jumped === false
				? jump(record(result.place))
				: null;
		return action === null
			? []
			: [{ id: `${item.call.id}:show`, label: OJ_BUTTON_WORDS.show, action }];
	});
	const lastShow = done.findLast((item) => showTarget(item) !== null);
	const showAction = lastShow && !wentThere ? jump(showTarget(lastShow)) : null;
	const show =
		lastShow && showAction
			? [{ id: `${lastShow.call.id}:show`, label: OJ_BUTTON_WORDS.show, action: showAction }]
			: [];
	// A reply that made something offers Show it alone: Undo would undo only the fill, and a
	// search OJ ran to find tracks for it is not the DJ's search.
	const made = lastShow !== undefined;
	const lastEdit = made ? undefined : done.findLast((item) => undoButton(item) !== null);
	const undo = lastEdit ? [undoButton(lastEdit) as OjButton] : [];
	const load = made
		? []
		: done
				.flatMap(
					(item) => context.kept[`${item.call.id}:load`] ?? loadButton(item, context.freeDeck) ?? []
				)
				.slice(0, 1);
	// One button per label and one per action: OJ's own "Show playlist" and the default Show it
	// for the same place are the same button.
	const seen = new Set<string>();
	const fresh = (key: string): boolean => !seen.has(key) && Boolean(seen.add(key));
	const candidates: OjButton[] = [...checks, ...own, ...heldJumps, ...show, ...undo, ...load];
	return candidates.filter(
		(button) =>
			fresh(button.work ? `work:${ojWorkKey(button.work)}` : `label:${button.label}`) &&
			fresh(`action:${JSON.stringify(button.action)}`)
	);
}

/**
 * Buttons per finished reply, keyed by the index of the reply's last item (where the row is drawn).
 * The reply being written while `busy` gets none until it ends, so nothing jumps under the stream.
 */
export function ojReplyButtons(
	items: Item[],
	busy: boolean,
	context: OjButtonContext
): Map<number, OjButton[]> {
	return new Map(
		[...ojReplyButtonBindings(items, busy, context)].map(([index, buttons]) => [
			index,
			buttons.slice(0, OJ_MAX_BUTTONS)
		])
	);
}

/** All reply bindings for answer ownership, including work beyond the visible button limit. */
export function ojReplyButtonBindings(
	items: Item[],
	busy: boolean,
	context: OjButtonContext
): Map<number, OjButton[]> {
	const rows = new Map<number, OjButton[]>();
	let start = 0;
	items.forEach((item, index) => {
		const last = index === items.length - 1;
		const ends = last || items[index + 1].kind === 'user';
		if (item.kind === 'user') start = index + 1;
		if (!ends || item.kind === 'user' || (last && busy)) return;
		const row = replyButtons(items.slice(start, index + 1), context);
		if (row.length > 0) rows.set(index, row);
	});
	return rows;
}

//----- pressing

export type OjButtonStatus = 'idle' | 'running' | 'done' | 'failed' | 'gone' | 'confirm';

export interface OjButtonState {
	status: OjButtonStatus;
	/** What the button says in place of its status word: why it failed, that its target is gone. */
	message: string | null;
}

export const OJ_BUTTON_IDLE: OjButtonState = { status: 'idle', message: null };

/** The words a pressed button shows in place, beside its label. */
export const OJ_BUTTON_STATUS_WORDS: Record<Exclude<OjButtonStatus, 'idle'>, string> = {
	running: 'Working',
	done: 'Done',
	failed: 'Failed',
	gone: 'Gone',
	confirm: 'Deletes tracks: press again'
};

/** The press route's own refusal codes (apps/engine_core/assistant/api.py). */
export const OJ_PRESS_PATH = '/api/v1/assistant/press';
const NEEDS_YES_CODE = 'assistant_press_needs_yes';

export interface OjPressDeps {
	jump: (target: OjJumpTarget) => Promise<OjJumpOutcome>;
	/** POST the press route; answers the status and parsed JSON body. */
	post: (body: Record<string, unknown>) => Promise<{ status: number; body: unknown }>;
}

function detailMessage(body: unknown): { code: string | null; message: string } {
	const detail = record(record(body)?.detail);
	return {
		code: typeof detail?.code === 'string' ? detail.code : null,
		message: typeof detail?.message === 'string' ? detail.message : 'The press was refused.'
	};
}

/**
 * Press one button. A jump moves the screen; a tool call runs once through the press route. A call
 * that deletes tracks comes back `confirm` and runs only on the next press (`state` is `confirm`).
 */
export async function pressOjButton(
	button: OjButton,
	state: OjButtonState,
	deps: OjPressDeps
): Promise<OjButtonState> {
	if (button.action.kind === 'jump') {
		const outcome = await deps.jump(button.action.target);
		if (outcome.ok) return { status: 'done', message: null };
		return { status: outcome.reason === 'gone' ? 'gone' : 'failed', message: outcome.message };
	}
	const answer = await deps.post({
		tool: button.action.tool,
		arguments: button.action.arguments,
		confirm_delete: state.status === 'confirm'
	});
	if (answer.status === 409 && detailMessage(answer.body).code === NEEDS_YES_CODE)
		return { status: 'confirm', message: detailMessage(answer.body).message };
	if (answer.status !== 200)
		return { status: 'failed', message: detailMessage(answer.body).message };
	const result = record(answer.body);
	if (result?.ok === true) {
		if (!button.work) return { status: 'done', message: null };
		try {
			const work = readOjWorkResult(button.work, result.result);
			return { status: work.live ? 'idle' : 'gone', message: work.message ?? null };
		} catch (failure: unknown) {
			return {
				status: 'failed',
				message: failure instanceof Error ? failure.message : String(failure)
			};
		}
	}
	const error = record(result?.error);
	const message = typeof error?.message === 'string' ? error.message : 'It did not work.';
	const gone = /\b404\b/.test(message);
	return {
		status: gone ? 'gone' : 'failed',
		message: gone && button.work ? 'That work is no longer available.' : message
	};
}

/** Shared by mouse and agent presses; a live Check returns to idle after each read. */
export function canPressOjButton(_button: OjButton, state: OjButtonState): boolean {
	return state.status === 'idle' || state.status === 'failed' || state.status === 'confirm';
}

/** What the conversation log needs to draw and press the rows. */
export interface OjReplyButtons {
	rows: Map<number, OjButton[]>;
	states: Record<string, OjButtonState>;
	/** Status answers survive removal of their completed control. */
	answers?: Map<number, OjWorkAnswer[]>;
	onpress: (id: string) => void;
}

/** The words beside a pressed button's label, or null while idle. */
export function ojButtonStateWords(state: OjButtonState): string | null {
	if (state.status === 'idle') return null;
	if ((state.status === 'failed' || state.status === 'gone') && state.message) return state.message;
	return OJ_BUTTON_STATUS_WORDS[state.status];
}

export interface OjWorkAnswer {
	id: string;
	message: string;
	failed: boolean;
}

/** Keep the last scoped answer at its originating reply, including a terminal answer. */
export function ojWorkAnswers(
	rows: Map<number, OjButton[]>,
	states: Record<string, OjButtonState>
): Map<number, OjWorkAnswer[]> {
	const answers = new Map<number, OjWorkAnswer[]>();
	for (const [index, buttons] of rows) {
		const row = buttons.flatMap((button) => {
			const state = states[button.id];
			return button.work && state?.message
				? [{ id: button.id, message: state.message, failed: state.status === 'failed' }]
				: [];
		});
		if (row.length) answers.set(index, row);
	}
	return answers;
}

/** A terminal background read wins over a delayed press that captured an earlier live state. */
export function ojWorkButtonStates(
	rows: Map<number, OjButton[]>,
	states: Record<string, OjButtonState>,
	work: Record<string, OjWorkState>
): Record<string, OjButtonState> {
	const result = { ...states };
	for (const button of [...rows.values()].flat()) {
		if (!button.work) continue;
		const target = work[ojWorkKey(button.work)];
		const state = states[button.id] ?? OJ_BUTTON_IDLE;
		if (target?.live === false && (state.message || target.error)) {
			result[button.id] = {
				status: 'gone',
				message: target.message ?? target.error ?? 'That work is no longer active.'
			};
		} else if (target?.error && state.status !== 'running') {
			result[button.id] = { status: 'failed', message: target.error };
		}
	}
	return result;
}
