/** Restore once per panel lifetime; live work, New chat and disposal invalidate late reads. */
import { getConversation, restoreSession, type ConversationRecord } from './conversation-restore';
import { foldEvents, type Session } from './agent-session';
import type { AgentEvent } from './agent-contract';

export function createConversationHistory(options: {
	current: () => Session;
	adopt: (session: Session, restoredItemCount: number) => void;
	onerror: (error: unknown) => void;
	read?: (signal: AbortSignal) => Promise<ConversationRecord[]>;
}): { restore: () => Promise<void>; cancel: () => void } {
	let asked = false;
	let cancelled = false;
	let controller: AbortController | null = null;
	return {
		async restore(): Promise<void> {
			if (asked || cancelled) return;
			asked = true;
			const own = (controller = new AbortController());
			try {
				const records = await (options.read ?? getConversation)(own.signal);
				if (own.signal.aborted || cancelled || options.current().items.length > 0) return;
				const restored = restoreSession(records);
				options.adopt(restored, restored.items.length);
			} catch (error: unknown) {
				if (!own.signal.aborted && !cancelled) options.onerror(error);
			} finally {
				if (controller === own) controller = null;
			}
		},
		cancel(): void {
			cancelled = true;
			controller?.abort();
			controller = null;
		}
	};
}

/** A resumed/retried answer may continue old text; keep its new words outside Earlier. */
export function foldHistoricalEvents(
	session: Session,
	restoredItemCount: number,
	events: AgentEvent[]
): Session {
	return events.reduce((current, event) => {
		if (
			event.type === 'text' &&
			restoredItemCount > 0 &&
			current.items.length === restoredItemCount &&
			current.items.at(-1)?.kind === 'text'
		) {
			current = { ...current, items: [...current.items, { kind: 'text', text: '' }] };
		}
		return foldEvents(current, [event]);
	}, session);
}
