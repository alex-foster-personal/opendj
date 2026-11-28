/** OJ-17088: explicit background-work bindings and bounded, target-only status answers. */
import type { Item } from './agent-session';

export interface OjWorkRef {
	kind: 'duty' | 'stems_job';
	id: string;
}

export interface OjWorkState {
	live: boolean;
	message?: string;
	error?: string;
}

export const ojWorkKey = (work: OjWorkRef): string => `${work.kind}:${work.id}`;
const record = (value: unknown): Record<string, unknown> | null =>
	typeof value === 'object' && value !== null && !Array.isArray(value)
		? (value as Record<string, unknown>)
		: null;
const identifier = (value: unknown): value is string =>
	typeof value === 'string' && value.trim().length > 0;

/** Only successful, named producer contracts create a binding, never reply prose or poll URLs. */
export function ojWorkForItem(item: Item): OjWorkRef | null {
	if (item.kind !== 'tool' || item.status !== 'ok') return null;
	const result = record(item.result);
	if (item.call.name === 'set_run') {
		const id = record(result?.duty)?.id;
		return identifier(id) ? { kind: 'duty', id } : null;
	} else if (item.call.name === 'stems_generate') {
		const id = result?.job_id;
		return identifier(id) ? { kind: 'stems_job', id } : null;
	}
	return null;
}

/** Independent of rendered rows so polling never depends on its own liveness output. */
export function ojWorkReferences(items: Item[]): OjWorkRef[] {
	const refs = new Map<string, OjWorkRef>();
	for (const item of items) {
		const work = ojWorkForItem(item);
		if (work) refs.set(ojWorkKey(work), work);
	}
	return [...refs.values()];
}

const compact = (value: string): string => value.replace(/\s+/g, ' ').trim().slice(0, 240);

/** Validate the exact target and finite state vocabulary before publishing an answer. */
export function readOjWorkResult(work: OjWorkRef, value: unknown): OjWorkState {
	const result = record(value);
	if (work.kind === 'duty') {
		if (result?.id !== work.id) throw new Error('The duty status did not identify this duty.');
		const state = result.state;
		if (state === 'live') {
			if (typeof result.line !== 'string' || !result.line.trim())
				throw new Error('The duty status has no current description.');
			return { live: true, message: compact(result.line) };
		} else if (state === 'ended' || state === 'cancelled') {
			const reason = typeof result.ended_reason === 'string' ? compact(result.ended_reason) : '';
			return {
				live: false,
				message: compact(`Duty ${work.id}: ${state}.${reason ? ` ${reason}` : ''}`)
			};
		}
		throw new Error('The duty status has an unknown state.');
	} else if (work.kind === 'stems_job') {
		if (result?.job_id !== work.id) throw new Error('The job status did not identify this job.');
		const state = result.state;
		if (state !== 'running' && state !== 'done' && state !== 'failed')
			throw new Error('The job status has an unknown state.');
		const code = result.returncode;
		const suffix = typeof code === 'number' && Number.isInteger(code) ? ` (exit ${code})` : '';
		return {
			live: state === 'running',
			message: compact(`Stems job ${work.id}: ${state}${suffix}.`)
		};
	}
	const _exhaustive: never = work.kind;
	throw new Error(`Unknown work kind: ${_exhaustive}`);
}
