/**
 * Shared booth UI handle (slice S6): what the booth components read to find this laptop's booth.
 * Kept OUT of `link/booth/` and holding only a TYPE of the store, so a component can import it
 * statically without pulling any booth module into the first paint (B2BBOOTH-31). The Link store
 * (`link-session.svelte.ts`) writes it: the probe answer of `GET /api/v1/b2b/booth` when its
 * session starts (403 = the flag is off, with the engine's reason), and the page's booth store once
 * the wire is running; both go back to unknown and null when the session stops.
 */
import type { BoothProbe } from '$lib/components/rb/booth/booth-view';
import type { BoothStore } from './booth/booth.svelte';

export const boothUi: { probe: BoothProbe; store: BoothStore | null } = $state({
	probe: { kind: 'unknown' },
	store: null
});

/** The engine's reason from a 403 body: `{detail: {code, message}}` or `{detail: "<text>"}`. */
export function boothOffReason(body: unknown, status: number): string {
	const detail = (body as { detail?: unknown } | null)?.detail;
	if (typeof detail === 'string') return detail;
	const message = (detail as { message?: unknown } | undefined)?.message;
	if (typeof message === 'string') return message;
	return `GET /api/v1/b2b/booth answered ${status} with no reason`;
}
