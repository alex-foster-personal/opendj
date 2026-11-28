import { ApiError } from './errors';
import { formatErrorId, mintErrorId } from '../rb/error-id';

/** Read only a well-formed daemon request id from a typed API failure. */
export function readSupportId(error: unknown): string | null {
	if (!(error instanceof ApiError)) return null;
	const id = error.response.headers.get('x-request-id');
	return id !== null && /^[A-Za-z0-9-]{8,64}$/.test(id) ? id : null;
}

/** Daemon ids are stable; each fallback call allocates a fresh local id.
 * Retain the result when display and copy actions must share a fallback id. */
export function supportIdFor(error: unknown): { id: string; fromDaemon: boolean } {
	const id = readSupportId(error);
	if (id !== null) return { id, fromDaemon: true };
	return { id: formatErrorId(mintErrorId()), fromDaemon: false };
}

/** Select one support id and format the copy text. */
export function supportLine(error: unknown): string {
	return `Support id: ${supportIdFor(error).id}`;
}
