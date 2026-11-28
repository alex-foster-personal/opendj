<script lang="ts">
	/**
	 * The live agent sidebar: owns the NDJSON stream (agent-api.ts) and the
	 * session fold (agent-session.ts) and hands both to AgentSidebarView.
	 *
	 * Events are folded once per animation frame, never per delta, so a
	 * streaming reply costs the /performance waveform at most one Svelte
	 * update a frame.
	 *
	 * OJ (#13711): the header glass thinks while a turn runs and smiles when the reply lands;
	 * the panel fills with juice meanwhile. ojMotionPolicy holds it static while a deck plays
	 * on /performance and under reduced motion; the loading variant can turn the fill off.
	 * Mood (#13937): each folded batch of events may start one beat of smile, slosh or bubbles
	 * (oj-agent-mood.ts); one timer ends the beat, and the mood variant can keep it calm.
	 * Starters (#14040): an empty log shows route-keyed chips (oj-starters.ts); a chip fills the
	 * draft and never sends.
	 */
	import { openSkills } from '$lib/oj-skills/skills-sheet.svelte';
	import type { AgentEvent, ContextRef } from '$lib/assistant/agent-contract';
	import { streamAgent } from '$lib/assistant/agent-api';
	import {
		AVAILABILITY_NOTICE,
		availabilityOf,
		contextChip,
		contextChipId
	} from '$lib/assistant/agent-labels';
	import {
		OJ_MOOD_BEAT_MS,
		OJ_MOOD_VARIANT,
		ojMoodBeat,
		ojMoodLook,
		ojMoodStyle,
		type OjMoodBeat
	} from '$lib/assistant/oj-agent-mood';
	import {
		EMPTY_SESSION,
		endTurn,
		heldCalls,
		requestFor,
		resumeTurn,
		retryTurn,
		recordChoice,
		startTurn,
		type Session
	} from '$lib/assistant/agent-session';
	import {
		AssistantError,
		getApprovalModes,
		getAssistantStatus,
		getModelChoice,
		putModelChoice,
		type ModelState,
		previewInstant,
		putApprovalModes,
		type ApprovalGroup
	} from '$lib/assistant/assistant-api';
	import { ojAnswerRefusal, ojConversationSnapshot } from '$lib/assistant/oj-conversation';
	import { jumpFromToolResult, runOjJump } from '$lib/assistant/oj-jump';
	import { ojJumpDeps } from '$lib/assistant/oj-jump-deps';
	import { getDeckState, pageJumpDeps, uiPrefs } from '$lib/rb/performance-ipc.svelte';
	import { deckLayoutChoiceFor } from '$lib/rb/deck-layout-prefs';
	import type { DeckId } from '$lib/rb/deck-slots';
	import { API_BASE } from '$lib/api/base';
	import {
		OJ_BUTTON_IDLE,
		canPressOjButton,
		OJ_PRESS_PATH,
		ojReplyButtons,
		ojReplyButtonBindings,
		ojWorkAnswers,
		ojWorkButtonStates,
		pressOjButton,
		type OjButton,
		type OjButtonState,
		type OjReplyButtons
	} from '$lib/assistant/oj-buttons';
	import { ojWorkReferences } from '$lib/assistant/oj-work';
	import { createOjWorkPoll } from '$lib/assistant/oj-work-poll.svelte';
	import { choiceLine } from '$lib/assistant/oj-reply-description';
	import { pushToast } from '$lib/stores.svelte';
	import { registerOjPanel, reportOjActivity } from '$lib/assistant/oj-sidebar.svelte';
	import { ojStartersFor } from '$lib/assistant/oj-starters';
	import { createAssistantStatusProbe } from '$lib/assistant/status-probe.svelte';
	import { prefersReducedMotion, watchReducedMotionMedia } from '$lib/motion/reduced-motion';
	import { anyDeckPlaying } from '$lib/rb/playing-gate';
	import { readVariant } from '$lib/rb/prefs.svelte';
	import { OJ_LOADING_VARIANT, ojAgentLook, ojLoadingStyle } from './oj-agent-header';
	import { ojMotionPolicy } from './oj-motion-policy';

	import AgentSidebarView, { type Decision, type TierChoice } from './AgentSidebarView.svelte';
	import OjStarterChips from './OjStarterChips.svelte';
	import OjDutyLine from './OjDutyLine.svelte';
	import OjPlanList from './OjPlanList.svelte';
	import { cancelDuty } from '$lib/assistant/duties-api';
	import { createDutyPoll } from '$lib/assistant/duty-poll.svelte';
	import { startNewConversation } from '$lib/assistant/conversation-restore';
	import {
		createConversationHistory,
		foldHistoricalEvents
	} from '$lib/assistant/conversation-history';

	let {
		open = true,
		onclose,
		contexts = $bindable([]),
		layout = 'panel',
		onexpand,
		docked = false,
		ondock
	}: {
		open?: boolean;
		onclose: () => void;
		contexts?: ContextRef[];
		/** OJ-MON16: hosted as the floating popover or the side panel; one conversation either way. */
		layout?: 'panel' | 'popover';
		onexpand?: () => void;
		docked?: boolean;
		ondock?: () => void;
	} = $props();

	/** Typing pause before a keyless draft is checked against the engine's instant rules. */
	const PREVIEW_DEBOUNCE_MS = 150;

	let session = $state.raw<Session>(EMPTY_SESSION);
	/** Zero means no items from an earlier panel lifetime. Live updates preserve this boundary. */
	let restoredItemCount = $state(0);
	const history = createConversationHistory({
		current: () => session,
		adopt: (restored, count) => {
			session = restored;
			restoredItemCount = count;
		},
		onerror: (error) => console.error('OJ could not restore its conversation', error)
	});
	$effect(() => {
		if (open) void history.restore();
	});
	let decisions = $state.raw<Record<string, Decision>>({});
	let chosenAlternatives = $state.raw<Record<string, string>>({});
	const statusProbe = createAssistantStatusProbe(() => open);
	const dutyPoll = createDutyPoll(() => open);
	const workRefs = $derived(ojWorkReferences(session.items));
	const workPoll = createOjWorkPoll(
		() => open,
		() => workRefs,
		dutyPoll
	);
	let draft = $state('');
	/** This machine's approval groups (Approvals button); null until read. */
	let approvals = $state.raw<ApprovalGroup[] | null>(null);
	let approvalsError = $state<string | null>(null);
	const playbackPreapproved = $derived(
		approvals?.some((group) => group.id === 'playback' && group.preapproved) ?? false
	);

	// Re-read on every open: an agent may have changed them through the route meanwhile.
	$effect(() => {
		if (!open) return;
		const probe = new AbortController();
		getApprovalModes(probe.signal).then(
			(modes) => {
				approvals = modes.groups;
				approvalsError = null;
			},
			(error: unknown) => {
				if (!probe.signal.aborted) approvalsError = messageOf(error);
			}
		);
		return () => probe.abort();
	});

	function setApprovals(preapproved: string[]): void {
		putApprovalModes(preapproved).then(
			(modes) => {
				approvals = modes.groups;
				approvalsError = null;
			},
			(error: unknown) => (approvalsError = `Not saved: ${messageOf(error)}`)
		);
	}
	// The Model menu (OJ backlog B8): read when opened, so an agent's change shows.
	let model = $state.raw<ModelState | null>(null);
	let modelCost = $state<number | null>(null);
	let modelError = $state<string | null>(null);

	function readModel(): void {
		Promise.all([getModelChoice(), getAssistantStatus()]).then(
			([state, status]) => {
				model = state;
				modelCost = status.last_turn_cost_usd ?? null;
				modelError = null;
			},
			(error: unknown) => (modelError = messageOf(error))
		);
	}

	function setModel(id: string): void {
		putModelChoice(id).then(
			(state) => {
				model = state;
				modelError = null;
			},
			(error: unknown) => (modelError = `Not saved: ${messageOf(error)}`)
		);
	}
	let tierChoice = $state<TierChoice>('auto');

	let controller: AbortController | null = null;
	let queue: AgentEvent[] = [];
	let frame = 0;

	/** Bumped when the OS reduced-motion query flips; a hidden document counts as reduced. */
	let motionTick = $state(0);
	let documentHidden = $state(false);
	const ojMotion = $derived.by(() => {
		void motionTick;
		return ojMotionPolicy({
			reducedMotion: prefersReducedMotion() || documentHidden,
			anyDeckPlaying: anyDeckPlaying(),
			performanceVisible:
				typeof location !== 'undefined' && location.pathname.startsWith('/performance'),
			streaming: session.busy
		});
	});
	const ojMood = $derived(ojMoodStyle(readVariant(OJ_MOOD_VARIANT.id)));
	/** The live mood beat and the clock it is judged against; the beat timer advances the clock. */
	let moodBeat = $state.raw<OjMoodBeat | null>(null);
	let moodClock = $state(0);
	let moodTimer: ReturnType<typeof setTimeout> | undefined;
	const ojLook = $derived(
		ojMoodLook(
			ojAgentLook(session, ojMotion, ojLoadingStyle(readVariant(OJ_LOADING_VARIANT.id))),
			moodBeat,
			moodClock,
			ojMood
		)
	);

	$effect(() => {
		const onVisibility = () => (documentHidden = document.visibilityState === 'hidden');
		onVisibility();
		const stopWatching = watchReducedMotionMedia(() => (motionTick += 1));
		document.addEventListener('visibilitychange', onVisibility);
		return () => {
			stopWatching();
			document.removeEventListener('visibilitychange', onVisibility);
		};
	});

	/** The panel stays mounted across routes, so each open re-reads the route for the starter list. */
	const starters = $derived.by(() => {
		void open;
		return ojStartersFor(typeof location === 'undefined' ? '' : location.pathname, session.items);
	});

	const chips = $derived(contexts.map(contextChip));
	const availability = $derived(availabilityOf(statusProbe.status, statusProbe.statusError));
	/** Keyless only: whether the draft is an instant command; null while the engine is asked. */
	let instantDraft = $state<boolean | null>(null);
	/** Why the last draft check failed. About this draft only: never availability, and the next edit clears it. */
	let instantError = $state<string | null>(null);

	$effect(() => {
		const text = draft.trim();
		instantDraft = null;
		instantError = null;
		if (availability !== 'keyless' || !text) return;
		const probe = new AbortController();
		const timer = setTimeout(() => {
			previewInstant(text, probe.signal).then(
				(value) => (instantDraft = value),
				(error: unknown) => {
					if (!probe.signal.aborted) instantError = messageOf(error);
				}
			);
		}, PREVIEW_DEBOUNCE_MS);
		return () => {
			clearTimeout(timer);
			probe.abort();
		};
	});

	$effect(() => () => {
		history.cancel();
		controller?.abort();
		cancelAnimationFrame(frame);
		clearTimeout(moodTimer);
	});

	//----- stream

	async function run(
		next: Session,
		approved: string[] = [],
		approvedAlternatives: { call_id: string; alternative_id: string }[] = []
	): Promise<void> {
		history.cancel();
		restoredItemCount = Math.min(restoredItemCount, next.items.length);
		session = next;
		const own = (controller = new AbortController());
		const options = {
			tier: tierChoice === 'auto' ? null : tierChoice,
			context: contexts,
			holdAll,
			approvedAlternatives
		};
		try {
			for await (const event of streamAgent(requestFor(next, approved, options), own.signal))
				enqueue(event);
		} catch (error: unknown) {
			if (!own.signal.aborted) {
				flush();
				fold([{ type: 'error', code: codeOf(error), message: messageOf(error) }]);
			}
		} finally {
			if (controller === own) {
				flush();
				session = endTurn(session);
				controller = null;
			}
		}
	}

	function enqueue(event: AgentEvent): void {
		queue.push(event);
		frame ||= requestAnimationFrame(flush);
	}

	function flush(): void {
		cancelAnimationFrame(frame);
		frame = 0;
		if (queue.length === 0) return;
		const events = queue;
		queue = [];
		fold(events);
	}

	function fold(events: AgentEvent[]): void {
		session = foldHistoricalEvents(session, restoredItemCount, events);
		react(events);
		jump(events);
	}

	//----- reply buttons (OJ3)

	let buttonStates = $state<Record<string, OjButtonState>>({});
	/** Pressed buttons keep what they did: a filled deck must not relabel a spent Load. */
	let pressedButtons = $state<Record<string, OjButton>>({});

	/**
	 * The lowest empty deck on screen, for Load on deck N; none off Gig. Reads the deck stores
	 * directly: the page query includes OJ's own snapshot, which lists these buttons.
	 */
	function freeDeck(): number | null {
		if (!location.pathname.startsWith('/performance')) return null;
		const shown: DeckId[] =
			deckLayoutChoiceFor(uiPrefs.deck_layout) === 'two-deck' ? [1, 2] : [1, 2, 3, 4];
		return shown.find((deck) => getDeckState(deck).stable_id === null) ?? null;
	}

	const allButtonRows = $derived(
		ojReplyButtonBindings(session.items, session.busy, {
			freeDeck: freeDeck(),
			kept: pressedButtons
		})
	);
	const buttonRows = $derived(
		ojReplyButtons(session.items, session.busy, {
			freeDeck: freeDeck(),
			kept: pressedButtons,
			work: workPoll.states
		})
	);

	async function postPress(
		body: Record<string, unknown>
	): Promise<{ status: number; body: unknown }> {
		const response = await fetch(`${API_BASE}${OJ_PRESS_PATH}`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify(body)
		});
		return { status: response.status, body: await response.json() };
	}

	/** Press one button by id, as a click does; answers the state it ends in. */
	async function press(id: string): Promise<OjButtonState> {
		const button = [...buttonRows.values()].flat().find((one) => one.id === id);
		if (button === undefined) throw new Error(`no button has id ${id}`);
		const before = buttonStates[id] ?? OJ_BUTTON_IDLE;
		if (!canPressOjButton(button, before)) throw new Error(`button ${id} is ${before.status}`);
		if (!button.work) session = recordChoice(session, choiceLine(button.label, button.description));
		buttonStates = { ...buttonStates, [id]: { status: 'running', message: null } };
		pressedButtons = { ...pressedButtons, [id]: button };
		const beforeChat = session.items[0];
		const after = await pressOjButton(button, before, {
			jump: (target) => runOjJump(target, ojJumpDeps(pageJumpDeps())),
			post: async (body) => {
				const response = await postPress(body);
				// Ignore a late response after New chat. Poll results remain authoritative.
				if (button.work && session.items[0] === beforeChat && response.status === 200) {
					const answer = response.body as { ok?: boolean; result?: unknown };
					if (answer?.ok) workPoll.reconcile(button.work, answer.result);
				}
				return response;
			}
		}).catch((error: unknown) => ({ status: 'failed' as const, message: messageOf(error) }));
		if (session.items[0] === beforeChat) buttonStates = { ...buttonStates, [id]: after };
		return after;
	}

	const replies: OjReplyButtons = {
		get rows() {
			return buttonRows;
		},
		get states() {
			return ojWorkButtonStates(allButtonRows, buttonStates, workPoll.states);
		},
		get answers() {
			return ojWorkAnswers(allButtonRows, replies.states);
		},
		onpress: (id) => void press(id)
	};

	/**
	 * An agent's press: refuses an unknown or spent button at once, then starts the same press a
	 * click does and returns. It does not wait: a tool button posts its own page order, which the
	 * page claims only after this one ends (oj_send works the same way). The outcome is the
	 * button's status in the snapshot.
	 */
	function pressFromAgent(id: string): void {
		const button = [...buttonRows.values()].flat().find((one) => one.id === id);
		if (button === undefined) throw new Error(`no button has id ${id}`);
		const state = buttonStates[id] ?? OJ_BUTTON_IDLE;
		const status = state.status;
		if (!canPressOjButton(button, state)) throw new Error(`button ${id} is ${status}`);
		void press(id);
	}

	/** OJ3: a view_open call that answered jumped:true moves the screen, from any mode. */
	function jump(events: AgentEvent[]): void {
		for (const event of events) {
			if (event.type !== 'tool_result' || !event.ok) continue;
			const item = session.items.find(
				(one) => one.kind === 'tool' && one.call.id === event.call_id
			);
			const target = item?.kind === 'tool' ? jumpFromToolResult(item.call, event.result) : null;
			if (target === null) continue;
			void runOjJump(target, ojJumpDeps(pageJumpDeps())).then((outcome) => {
				if (!outcome.ok) pushToast(`OJ could not open that: ${outcome.message}`, 'error');
			});
		}
	}

	/** Start the beat these events earn, if any; a newer beat replaces a running one. */
	function react(events: AgentEvent[]): void {
		const now = Date.now();
		const beat = ojMoodBeat(events, { items: session.items, motion: ojMotion, style: ojMood, now });
		if (beat === null) return;
		clearTimeout(moodTimer);
		moodBeat = beat;
		moodClock = now;
		moodTimer = setTimeout(() => (moodClock = beat.endsAt), OJ_MOOD_BEAT_MS);
	}

	//----- view callbacks

	/** An agent's oj_send hold_all: this turn, its answers and retries hold every action. */
	let holdAll = false;

	function send(text: string, hold = false): void {
		if (session.busy) return;
		holdAll = hold;
		decisions = {};
		chosenAlternatives = {};
		void run(startTurn(session, text));
	}

	/** Resume only once every held call has an answer; unapproved ones are declined by the engine. */
	function decide(callId: string, decision: Decision, alternativeId?: string): void {
		decisions = { ...decisions, [callId]: decision };
		if (decision === 'alternative' && alternativeId) {
			chosenAlternatives = { ...chosenAlternatives, [callId]: alternativeId };
		}
		const held = heldCalls(session);
		if (!held.every((call) => decisions[call.id])) return;
		const approved = held.filter((call) => decisions[call.id] === 'approve').map((call) => call.id);
		const approvedAlternatives = held
			.filter((call) => decisions[call.id] === 'alternative' && chosenAlternatives[call.id])
			.map((call) => ({ call_id: call.id, alternative_id: chosenAlternatives[call.id] }));
		void run(resumeTurn(session), approved, approvedAlternatives);
	}

	/** Try again after a failed turn: same history, no approvals; held calls cannot exist after an error. */
	function retry(): void {
		if (session.busy) return;
		decisions = {};
		chosenAlternatives = {};
		void run(retryTurn(session));
	}

	function newChat(): void {
		history.cancel();
		restoredItemCount = 0;
		controller?.abort();
		controller = null;
		queue = [];
		cancelAnimationFrame(frame);
		frame = 0;
		session = EMPTY_SESSION;
		void startNewConversation().catch((error: unknown) =>
			console.error('OJ could not start a new conversation', error)
		);
		decisions = {};
		chosenAlternatives = {};
		buttonStates = {};
		pressedButtons = {};
		draft = '';
		clearTimeout(moodTimer);
		moodBeat = null;
	}

	//----- agent control (#15164): the same send and decide a person uses, refusing in plain words

	/** Longest an agent's message waits for a just-opened panel's status read. */
	const STATUS_WAIT_MS = 10_000;

	async function sendFromAgent(text: string, options: { holdAll?: boolean } = {}): Promise<void> {
		const trimmed = text.trim();
		if (!trimmed) throw new Error('the message is empty');
		const deadline = Date.now() + STATUS_WAIT_MS;
		while (availability === 'checking' && Date.now() < deadline)
			await new Promise((resolve) => setTimeout(resolve, 100));
		if (availability === 'checking' || availability === 'unreachable')
			throw new Error(`OJ cannot take a message: ${AVAILABILITY_NOTICE[availability]}`);
		if (session.busy) throw new Error('OJ is still answering; wait until it is done');
		if (heldCalls(session).length > 0)
			throw new Error(
				'OJ is waiting for an answer on a held action; answer it with oj_answer first'
			);
		send(trimmed, options.holdAll === true);
	}

	function answerFromAgent(callId: string, decision: Decision): void {
		const refusal = ojAnswerRefusal(session, decisions, callId);
		if (refusal) throw new Error(refusal);
		decide(callId, decision);
	}

	$effect(() =>
		registerOjPanel({
			send: sendFromAgent,
			answer: answerFromAgent,
			newChat,
			press: pressFromAgent,
			snapshot: () =>
				ojConversationSnapshot(session, availability, playbackPreapproved, {
					rows: buttonRows,
					states: replies.states,
					answers: replies.answers
				})
		})
	);

	// OJ's icon thinks while a turn runs and badges held actions and answers not yet seen.
	$effect(() => {
		reportOjActivity(
			session.busy,
			heldCalls(session).length,
			session.items.filter((item) => item.kind === 'text').length
		);
	});

	function removeContext(id: string): void {
		contexts = contexts.filter((ref) => contextChipId(ref) !== id);
	}

	//----- errors

	function codeOf(error: unknown): string {
		return error instanceof AssistantError ? error.code : 'assistant_client_error';
	}

	function messageOf(error: unknown): string {
		return error instanceof Error ? error.message : String(error);
	}
</script>

{#snippet dutyLine()}
	<OjDutyLine
		duties={dutyPoll.duties}
		now={dutyPoll.now}
		error={dutyPoll.error}
		oncancel={(id) => void cancelDuty(id).then(() => dutyPoll.refresh())}
	/>
	<OjPlanList plan={dutyPoll.plan} />
{/snippet}

{#snippet starterChips()}
	<OjStarterChips {starters} motion={ojMotion} onpick={(text) => (draft = text)} />
{/snippet}

<AgentSidebarView
	items={session.items}
	{restoredItemCount}
	busy={session.busy}
	done={session.done}
	{availability}
	{open}
	{instantDraft}
	{instantError}
	mode={statusProbe.status?.mode ?? null}
	oj={ojLook}
	bind:draft
	starters={starterChips}
	status={dutyLine}
	{decisions}
	contexts={chips}
	{tierChoice}
	ontier={(choice) => (tierChoice = choice)}
	onremovecontext={removeContext}
	onsend={send}
	onapprove={(id) => decide(id, 'approve')}
	ondecline={(id) => decide(id, 'decline')}
	onalternative={(id, alternativeId) => decide(id, 'alternative', alternativeId)}
	onstop={() => controller?.abort()}
	onnewchat={newChat}
	onskills={() => void openSkills()}
	onretry={retry}
	{replies}
	{approvals}
	{approvalsError}
	onapprovals={setApprovals}
	{model}
	{modelCost}
	{modelError}
	onmodelopen={readModel}
	onmodel={setModel}
	{onclose}
	{layout}
	{onexpand}
	{docked}
	{ondock}
/>
