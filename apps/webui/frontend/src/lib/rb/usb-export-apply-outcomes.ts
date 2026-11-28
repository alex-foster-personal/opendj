import { describeUsbProblem } from './usb-export-envelope';

/** Refusal codes the daemon raises AFTER it started writing to the stick, so
 * the plan is spent even though the answer is a 4xx: rollback_refused (the
 * export was promoted and could not be undone), and promotion_failed /
 * promotion_hash_mismatch (the export folders were created on the stick, so a
 * retry of the same plan would only be refused as target_not_empty; Codex
 * 4291212605), and target_output_exists (raised when another writer's
 * exportLibrary.db lands during promotion, after the folders were created; when
 * raised before writing, the stick already holds an export, so the plan can
 * never be written either way; Codex P2 4293492013), and target_changed (the
 * export folders appeared between the last emptiness check and the mkdir, so
 * every retry would only be refused as target_not_empty; Codex P2 4300723944). */
export const SPENT_AFTER_WRITE = new Set([
	'rollback_refused',
	'promotion_failed',
	'promotion_hash_mismatch',
	'target_output_exists',
	'target_changed'
]);

/** Problems a finished write leaves behind: the stick may have been changed,
 * so they must outlive the stick leaving the scan (Codex P2 4293176272). */
export const AFTER_WRITE_PROBLEMS = new Set([
	'write_outcome_unknown',
	'written_readback_failed',
	'readback_unverified',
	// A 200 apply ran the write, so a malformed receipt is kept like the
	// other unverified writes when the stick leaves (Codex 4351287674).
	'written_receipt_malformed',
	...SPENT_AFTER_WRITE
]);

/** True when an apply failure says nothing about whether the stick was
 * touched: a transport failure (no HTTP status), a 5xx, or a malformed
 * envelope, which could be a post-write code that lost its sentence. A
 * well-formed 4xx is the daemon refusing before it writes, so the plan is
 * still good to retry, except a code in SPENT_AFTER_WRITE, which the daemon
 * raises after it wrote. */
export function applyOutcomeUnknown(exc: unknown): boolean {
	if (exc === null || typeof exc !== 'object') return true;
	const status = (exc as { status?: unknown }).status;
	if (typeof status !== 'number' || status >= 500) return true;
	// FastAPI's request validation (a 422 listing field errors) answers before
	// the route runs, so nothing was written; it is still described as a
	// malformed envelope, since it carries no daemon code (Sol P1 4349117026).
	const body = (exc as { body?: unknown }).body;
	if (
		status === 422 &&
		body !== null &&
		typeof body === 'object' &&
		Array.isArray((body as { detail?: unknown }).detail)
	) {
		return false;
	}
	const code = describeUsbProblem(exc).code;
	return code === 'daemon_envelope_malformed' || SPENT_AFTER_WRITE.has(code);
}
