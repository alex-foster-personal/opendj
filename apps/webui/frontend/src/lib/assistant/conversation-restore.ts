/** OJ-16264: rebuild the panel's session from the conversation the engine kept, so a reload loses nothing. */
import { API_BASE } from '$lib/api/base';
import { parseAgentLine } from './agent-api';
import type { AgentEvent } from './agent-contract';
import {
	applyEvent,
	EMPTY_SESSION,
	endTurn,
	resumeTurn,
	retryTurn,
	startTurn,
	type Session
} from './agent-session';

export const CONVERSATION_PATH = '/api/v1/assistant/conversation';

export type ConversationRecord =
	| { kind: 'user'; text: string }
	| { kind: 'resume' }
	| { kind: 'retry' }
	| { kind: 'event'; event: AgentEvent };

/** Replay the records through the same reducer live events go through; each event is validated as if streamed. */
export function restoreSession(records: ConversationRecord[]): Session {
	let session = EMPTY_SESSION;
	for (const record of records) {
		switch (record.kind) {
			case 'user':
				session = startTurn(session, record.text);
				break;
			case 'resume':
				session = resumeTurn(session);
				break;
			case 'retry':
				session = retryTurn(session);
				break;
			case 'event':
				session = applyEvent(session, parseAgentLine(JSON.stringify(record.event)));
				break;
			default: {
				const _exhaustive: never = record;
				throw new Error(`unknown conversation record: ${JSON.stringify(_exhaustive)}`);
			}
		}
	}
	return endTurn(session);
}

export async function getConversation(signal: AbortSignal): Promise<ConversationRecord[]> {
	const response = await fetch(`${API_BASE}${CONVERSATION_PATH}`, { signal });
	if (!response.ok) throw new Error(`GET conversation answered ${response.status}`);
	return ((await response.json()) as { records: ConversationRecord[] }).records;
}

/** New chat: the engine archives the current conversation. */
export async function startNewConversation(): Promise<void> {
	const response = await fetch(`${API_BASE}${CONVERSATION_PATH}`, { method: 'DELETE' });
	if (!response.ok) throw new Error(`DELETE conversation answered ${response.status}`);
}
