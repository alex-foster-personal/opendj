/**
 * CRASH-16130: on launch, one quiet line when crashes were recorded since the
 * last launch (the shell and the engine write them to logs/crashes.jsonl).
 * The line names the count and how to read them; the crashes are then marked
 * offered, so the next launch says nothing new. No modal, no upload.
 */

export const CRASHES_UNSEEN_URL = '/api/v1/crashes?unseen=true&limit=500';
export const CRASHES_SEEN_URL = '/api/v1/crashes/seen';

export interface CrashNoticeDeps {
	fetch(url: string, init?: RequestInit): Promise<Response>;
	toast(message: string, level: 'info' | 'warn'): void;
}

interface UnseenCrashes {
	unseen_count: number;
	crashes: { id: string }[];
}

export async function offerCrashesOnLaunch(deps: CrashNoticeDeps): Promise<void> {
	const response = await deps.fetch(CRASHES_UNSEEN_URL);
	if (!response.ok) {
		deps.toast(
			`Could not read the crash list (HTTP ${response.status}); see logs/crashes.jsonl`,
			'warn'
		);
		return;
	}
	const body = (await response.json()) as UnseenCrashes;
	if (body.unseen_count === 0 || body.crashes.length === 0) return;
	const count = body.unseen_count;
	deps.toast(
		`Open DJ recorded ${count} ${count === 1 ? 'crash' : 'crashes'} since last time, kept on this Mac for fixing (opendj crashes).`,
		'info'
	);
	await deps.fetch(CRASHES_SEEN_URL, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ ids: body.crashes.map((crash) => crash.id) })
	});
}
