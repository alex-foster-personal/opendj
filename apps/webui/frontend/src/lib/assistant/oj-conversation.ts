/**
 * What the OJ panel shows, as a plain cloneable object for agents (#15164).
 *
 * The page query (`oj.conversation`) and the UI mirror (`GET /api/v1/state/ui-mirror`,
 * `opendj dj state`) carry it, so an agent reads the same conversation, held
 * actions and notice a person reads off the panel. Pure: no runes, no DOM.
 */
import type { DoneReason } from './agent-contract';
import { availabilityNotice, errorText, toolLabel, type Availability } from './agent-labels';
import { heldCalls, type Item, type Session, type ToolStatus } from './agent-session';
import {
	OJ_BUTTON_IDLE,
	type OjButton,
	type OjButtonState,
	type OjWorkAnswer,
	type OjButtonStatus
} from './oj-buttons';

/** Most recent items kept; a long chat stays cheap to publish every second. */
export const OJ_SNAPSHOT_ITEMS = 30;
/** Longest text kept per item. */
export const OJ_SNAPSHOT_TEXT = 600;

export type OjSnapshotItem =
	| { kind: 'user'; text: string }
	| { kind: 'text'; text: string; summary?: string }
	| {
			kind: 'tool';
			call_id: string;
			name: string;
			label: string;
			status: ToolStatus;
			error: string | null;
			/** Ran without asking: its approval group is ticked. */
			preapproved: boolean;
	  }
	| { kind: 'error'; code: string; text: string };

export interface OjConversationSnapshot {
	availability: Availability;
	/** The notice the panel shows in place of the conversation, or null when ready. */
	notice: string | null;
	busy: boolean;
	done: DoneReason | null;
	items: OjSnapshotItem[];
	/** Actions waiting for Do it / Don't, oldest first. */
	held: { call_id: string; name: string; label: string }[];
	/** OJ3: the reply buttons on screen, oldest first; press one with `opendj oj_press <id>`. */
	buttons: OjSnapshotButton[];
}

export interface OjSnapshotButton {
	id: string;
	label: string;
	/** jump: moves the screen (target is the place); tool: runs that one call. */
	kind: 'jump' | 'tool';
	target: Record<string, unknown>;
	status: OjButtonStatus;
	message: string | null;
	/** Optional short explainer OJ attached to the button. */
	description?: string;
}

function snapshotButton(button: OjButton, state: OjButtonState): OjSnapshotButton {
	const { action } = button;
	return {
		id: button.id,
		label: button.label,
		...(button.description ? { description: button.description } : {}),
		kind: action.kind,
		target:
			action.kind === 'jump'
				? { ...action.target }
				: { tool: action.tool, arguments: action.arguments },
		status: state.status,
		message: state.message
	};
}

const clip = (text: string): string =>
	text.length > OJ_SNAPSHOT_TEXT ? `${text.slice(0, OJ_SNAPSHOT_TEXT)}...` : text;

function snapshotItem(item: Item): OjSnapshotItem | null {
	switch (item.kind) {
		case 'user':
			return { kind: item.kind, text: clip(item.text) };
		case 'text':
			return item.summary === undefined
				? { kind: 'text', text: clip(item.text) }
				: { kind: 'text', text: clip(item.text), summary: item.summary };
		case 'tool':
			return {
				kind: 'tool',
				call_id: item.call.id,
				name: item.call.name,
				label: toolLabel(item.call.name, item.call.arguments, item.names),
				status: item.status,
				error: item.error?.message ?? null,
				preapproved: item.preapproved
			};
		case 'error':
			return { kind: 'error', code: item.code, text: errorText(item.code, item.message) };
		case 'tier':
			return null;
		default: {
			const _exhaustive: never = item;
			throw new Error(`unknown item: ${String(_exhaustive)}`);
		}
	}
}

export function ojConversationSnapshot(
	session: Session,
	availability: Availability,
	playbackPreapproved = false,
	buttons: {
		rows: Map<number, OjButton[]>;
		states: Record<string, OjButtonState>;
		answers?: Map<number, OjWorkAnswer[]> | undefined;
	} = {
		rows: new Map(),
		states: {}
	}
): OjConversationSnapshot {
	const items = session.items.flatMap((item, index) => {
		const original = snapshotItem(item);
		const answers: OjSnapshotItem[] = (buttons.answers?.get(index) ?? []).map((answer) => ({
			kind: 'text',
			text: clip(answer.message)
		}));
		return [...(original ? [original] : []), ...answers];
	});
	const held = items.flatMap((item) =>
		item.kind === 'tool' && item.status === 'held'
			? [{ call_id: item.call_id, name: item.name, label: item.label }]
			: []
	);
	return {
		availability,
		notice: availability === 'ready' ? null : availabilityNotice(availability, playbackPreapproved),
		busy: session.busy,
		done: session.done,
		items: items.slice(-OJ_SNAPSHOT_ITEMS),
		held,
		buttons: [...buttons.rows.values()]
			.flat()
			.map((button) => snapshotButton(button, buttons.states[button.id] ?? OJ_BUTTON_IDLE))
	};
}

/** Why an agent's oj_answer is refused, or null when it may run (#16024): the rule the panel
 * buttons follow (canAnswerHeld), plus one answer per held call. */
export function ojAnswerRefusal(
	session: Session,
	decisions: Readonly<Record<string, string>>,
	callId: string
): string | null {
	if (session.busy) return 'OJ is still answering; wait until it is done';
	if (!heldCalls(session).some((call) => call.id === callId))
		return `no held action has call id ${callId}`;
	if (session.done !== 'needs_confirmation')
		return 'OJ is not waiting for an answer on a held action';
	if (decisions[callId]) return `held action ${callId} is already answered (${decisions[callId]})`;
	return null;
}
