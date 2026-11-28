/**
 * Words the sidebar shows for contract names (agent-contract.ts), and the
 * held-call keyboard rule. Pure: no DOM, so node tests run it directly.
 */
import type { ContextKind, ContextRef, Tier } from './agent-contract';
import { Named, TYPED_TOOL_LABEL, valueText, type ToolArgs } from './agent-labels-typed';
import { TYPED_TOOL_LABEL_2 } from './agent-labels-typed-2';
import { TYPED_TOOL_LABEL_3 } from './agent-labels-typed-3';

export const TIER_LABEL: Record<Tier, string> = {
	instant: 'Instant',
	fast: 'Fast',
	think: 'Think'
};

/**
 * The chip under each message, in a DJ's words (OJ visual F6); the model id is only in its tooltip.
 * It names how OJ handled the turn, never "answer": a turn may end in an action held for approval (F10).
 */
export const TIER_CHIP: Record<Tier, string> = {
	instant: 'Instant command',
	fast: 'Quick',
	think: 'Thinking it through'
};

export const TIER_TITLE: Record<Tier, string> = {
	instant: 'Handled by a rule on this computer, no model call',
	fast: 'Handled by the fast model',
	think: 'Handled by the planning model'
};

const TOOL_LABEL: Record<string, string> = {
	status: 'Engine status',
	app_state: 'Deck state',
	library_read: 'Search library',
	library_write: 'Change library',
	command: 'Deck command',
	system_volume_get: 'Read system volume',
	system_volume_set: 'Set system volume',
	usb_list: 'List USB sticks',
	usb_eject: 'Eject USB stick',
	label_provider_hit: 'Label provider catalog hit'
};

/** An unknown tool reads as its name and its arguments, never as a blank. */
function unknownToolLabel(name: string, args: ToolArgs | undefined): string {
	const shown = name.trim() || 'Unnamed tool';
	const pairs = Object.entries(args ?? {}).map(([key, value]) => `${key}: ${valueText(value)}`);
	return pairs.length ? `${shown} (${pairs.join(', ')})` : shown;
}

/**
 * The card's words for one tool call. Typed OJ tools read as the sentence
 * their arguments make; generic tools keep their fixed label.
 */
/** Argument keys holding track or playlist ids; mirrors apps/engine_core/assistant/display_names.py. */
const ID_KEYS: readonly string[] = ['stable_id', 'survivor', 'playlist_id'];
const ID_LIST_KEYS: readonly string[] = ['stable_ids'];

/** `args` with every id swapped for its resolved name (or an unnamed marker), so no sentence prints an id. */
function namedArgs(args: ToolArgs, names: Readonly<Record<string, string>>): ToolArgs {
	const out: ToolArgs = { ...args };
	const named = (id: unknown): Named =>
		new Named(typeof id === 'string' ? (names[id] ?? null) : null);
	for (const key of ID_KEYS) if (key in out) out[key] = named(out[key]);
	for (const key of ID_LIST_KEYS)
		if (Array.isArray(out[key])) out[key] = (out[key] as unknown[]).map(named);
	return out;
}

/** Whether `name` has its own sentence (then the card shows no raw argument summary). */
export function hasOwnLabel(name: string): boolean {
	return (
		Object.hasOwn(TYPED_TOOL_LABEL, name) ||
		Object.hasOwn(TYPED_TOOL_LABEL_2, name) ||
		Object.hasOwn(TOOL_LABEL, name)
	);
}

export function toolLabel(
	name: string,
	args?: ToolArgs,
	names: Readonly<Record<string, string>> = {}
): string {
	if (Object.hasOwn(TYPED_TOOL_LABEL, name))
		return TYPED_TOOL_LABEL[name](namedArgs(args ?? {}, names));
	if (Object.hasOwn(TYPED_TOOL_LABEL_2, name))
		return TYPED_TOOL_LABEL_2[name](namedArgs(args ?? {}, names));
	if (Object.hasOwn(TYPED_TOOL_LABEL_3, name))
		return TYPED_TOOL_LABEL_3[name](namedArgs(args ?? {}, names));
	if (Object.hasOwn(TOOL_LABEL, name)) return TOOL_LABEL[name];
	return unknownToolLabel(name, args);
}

//----- setup state and context chips

/**
 * What the sidebar can do right now, from one /assistant/status reading.
 * 'keyless': the engine answered but has no usable model upstream, so only
 * instant commands (rule-matched, no model) work.
 */
export type Availability = 'checking' | 'unreachable' | 'keyless' | 'ready';

export function availabilityOf(
	status: { configured: boolean } | null,
	statusError: string | null
): Availability {
	if (statusError !== null) return 'unreachable';
	if (status === null) return 'checking';
	return status.configured ? 'ready' : 'keyless';
}

export const AVAILABILITY_NOTICE: Record<Exclude<Availability, 'ready'>, string> = {
	checking: 'Checking whether the assistant is set up...',
	unreachable:
		'The assistant could not be reached. Check that the engine is running, then reopen this panel.',
	keyless:
		'No model is connected for chat yet. For now, only instant commands work, such as "pause deck 1". OJ asks before running each one unless Playback and levels is ticked under Approvals. Open Gig to control decks.'
};

/** The keyless notice as it reads with Playback and levels ticked: instant commands then run at once. */
export const KEYLESS_NOTICE_PREAPPROVED =
	'No model is connected for chat yet. For now, only instant commands work, such as "pause deck 1". They run at once, because Playback and levels is ticked under Approvals. Open Gig to control decks.';

/** Technical configuration stays behind the keyless notice's setup disclosure. */
export const KEYLESS_SETUP_DETAILS =
	'Add either an OpenRouter key (OPENROUTER_API_KEY), or the Open DJ gateway address (MDT_ASSISTANT_GATEWAY_URL) together with its install token (MDT_ASSISTANT_INSTALL_TOKEN), not both, to the engine environment and restart it.';

/** The notice for `availability`, with the keyless wording following the Playback and levels tick. */
export function availabilityNotice(
	availability: Exclude<Availability, 'ready'>,
	playbackPreapproved: boolean
): string {
	return availability === 'keyless' && playbackPreapproved
		? KEYLESS_NOTICE_PREAPPROVED
		: AVAILABILITY_NOTICE[availability];
}

/** Refusals that mean no usable model upstream; mirrors the *_CODE names in apps/engine_core/assistant/upstream.py. */
export const SETUP_CODES: readonly string[] = [
	'assistant_key_missing',
	'assistant_upstream_ambiguous',
	'assistant_install_token_missing'
];

/**
 * One plain sentence per failure the panel can show; the raw code and message
 * stay under "Details for agents". Codes mirror apps/engine_core/assistant/agent.py
 * (UNREACHABLE_CODE, STATUS_CODES, UPSTREAM_ERROR_CODE), api.py and this client.
 */
export const ERROR_SENTENCE: Readonly<Record<string, string>> = {
	assistant_upstream_unreachable:
		"OJ could not reach its model service. Check this computer's internet connection, then try again.",
	assistant_upstream_refused:
		"OJ's model address refused the connection, so the service there is not running or the address is wrong. Try again, and check OJ's model address if it keeps happening.",
	assistant_upstream_busy: 'The model service is busy right now. Try again in a moment.',
	assistant_upstream_no_credit:
		'The OpenRouter account OJ uses is out of credit. Add credit at openrouter.ai, then try again.',
	assistant_upstream_key_refused:
		'OpenRouter refused the key saved on this computer. Check the key, then try again.',
	assistant_upstream_error: 'The model service sent a broken reply, so OJ stopped. Try again.',
	assistant_client_error:
		'OJ could not reach the Open DJ engine. Check that Open DJ is still running, then try again.',
	assistant_contract_drift:
		'OJ got a reply it could not read. Try again, and restart Open DJ if it keeps happening.',
	assistant_no_stream:
		'OJ got an empty reply from the engine. Try again, and restart Open DJ if it keeps happening.',
	assistant_bad_history: 'OJ could not continue this conversation. Start a new chat.'
};

/** For a code this list does not know: plain, never the raw message. */
export const UNKNOWN_ERROR_SENTENCE = 'OJ could not answer right now. Try again.';

/** Codes Try again cannot cure: setup has to change first, or the history is unusable. */
const NOT_RETRYABLE: readonly string[] = [...SETUP_CODES, 'assistant_bad_history'];

/** A setup refusal reads as the keyless notice; anything else as one plain sentence, never raw JSON or a bare code. */
export function errorText(code: string, _message: string): string {
	if (SETUP_CODES.includes(code)) return AVAILABILITY_NOTICE.keyless;
	return ERROR_SENTENCE[code] ?? UNKNOWN_ERROR_SENTENCE;
}

/** Whether the panel offers Try again under this failure. */
export function canRetryError(code: string): boolean {
	return !NOT_RETRYABLE.includes(code);
}

export const KEYLESS_SEND_TITLE =
	'Chat needs a model; instant commands like "pause deck 1" work now.';

const CONTEXT_KIND_LABEL: Record<ContextKind, string> = {
	deck: 'Deck',
	playlist: 'Playlist',
	usb: 'USB stick',
	track: 'Track'
};

export function contextChipId(ref: ContextRef): string {
	return `${ref.kind}:${ref.id}`;
}

export function contextChip(ref: ContextRef): { id: string; label: string; title: string } {
	return {
		id: contextChipId(ref),
		label: ref.label,
		title: `${CONTEXT_KIND_LABEL[ref.kind]}: ${ref.label}`
	};
}

//----- held-call keys

export interface HeldKeyFacts {
	key: string;
	/** Any of Alt, Ctrl, Meta or Shift held. */
	modified: boolean;
	/** The event target is inside the sidebar root. */
	inSidebar: boolean;
	/** The target is an input, textarea, select or contenteditable. */
	editing: boolean;
	/** The target is a button, whose own Enter activation must win. */
	onButton: boolean;
}

export interface SendFacts {
	draft: string;
	composerOpen: boolean;
	busy: boolean;
	held: boolean;
	keyless: boolean;
	/** Keyless only: the engine's verdict on the draft, null while it is asked. */
	instantDraft: boolean | null;
	/** Keyless only: the check itself failed, so no verdict is coming for this draft. */
	instantCheckFailed: boolean;
}

/**
 * What Enter or Send does with the draft. A keyless draft the engine is still
 * checking is queued and resolved by this same rule when the answer lands, so
 * a fast Enter is never dropped. A check that failed will never answer, so
 * the draft is refused rather than queued forever.
 */
export function sendOutcome(facts: SendFacts): 'send' | 'queue' | 'refuse' | 'ignore' {
	// OJ-16266: a new message while a card is held sends; the engine sets the held action aside.
	if (!facts.composerOpen || facts.busy || !facts.draft.trim()) return 'ignore';
	if (!facts.keyless || facts.instantDraft === true) return 'send';
	return facts.instantDraft === null && !facts.instantCheckFailed ? 'queue' : 'refuse';
}

export const QUEUED_SEND_NOTE =
	'Sends as soon as the engine confirms this is an instant command...';

/** The draft check failed, not the assistant: the composer stays open and any edit asks again. */
export function instantCheckFailedNote(reason: string): string {
	return `Could not check whether this is an instant command. Edit the draft to try again. (${reason})`;
}

/** Esc in the composer closes the sidebar only when nothing would be lost or left unanswered. */
export function composerEscapeAction(facts: { draft: string; held: boolean }): 'close' | 'blur' {
	return !facts.draft.trim() && !facts.held ? 'close' : 'blur';
}

/** Enter approves and Esc declines the next held call, only from inside the sidebar. */
export function heldKeyAction(facts: HeldKeyFacts): 'approve' | 'decline' | null {
	if (facts.modified || !facts.inSidebar || facts.editing) return null;
	if (facts.key === 'Escape') return 'decline';
	if (facts.key === 'Enter' && !facts.onButton) return 'approve';
	return null;
}
