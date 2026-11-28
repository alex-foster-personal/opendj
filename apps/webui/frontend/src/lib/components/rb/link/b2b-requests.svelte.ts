/**
 * B2BNEAR-03: the B2B requests waiting on this laptop, polled for the Accept prompt while the
 * live LINK button exists (panel open or not). `GET /api/v1/b2b/nearby/requests` never starts
 * the Bonjour listing, so polling it costs one loopback read every 2 s and lists nobody.
 */
import { getIncoming, type B2bIncoming } from './b2b-nearby-api';

const POLL_MS = 2000;

export const b2bRequests = $state<{ list: B2bIncoming[]; error: string | null }>({
	list: [],
	error: null
});

export async function refreshB2bRequests(): Promise<void> {
	try {
		b2bRequests.list = (await getIncoming()).requests;
		b2bRequests.error = null;
	} catch (err) {
		b2bRequests.error = err instanceof Error ? err.message : String(err);
	}
}

/** Start polling; returns the stopper. */
export function watchB2bRequests(): () => void {
	void refreshB2bRequests();
	const timer = setInterval(() => void refreshB2bRequests(), POLL_MS);
	return () => clearInterval(timer);
}
