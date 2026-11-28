/**
 * Edge sampler: which preload failures mean "this clip's audio is not on this machine"
 * (EDGESAMP-15418). The pool remembers such slots for the page session and
 * its preloader stops asking for them; a real press still asks, so the DJ sees the truth and a
 * later download is picked up. Every other error stays loud.
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 only the engine's two "not on this machine" 404 codes count as a refusal
 *     [if] a clip answers 404 CLOUD_ASSET_UNAVAILABLE or AUDIO_NOT_FOUND [then] it is a refusal [else ⛔️]
 *     [if] a clip answers 404 with another code, a 500, or a plain Error [then] it is not [else ⛔️]
 */

import { SamplerApiError } from './api-sampler';

/** 404 codes the clip route sends when the slot's source audio is not on this machine. */
export const NOT_ON_THIS_MACHINE_CODES: ReadonlySet<string> = new Set([
	'CLOUD_ASSET_UNAVAILABLE',
	'AUDIO_NOT_FOUND'
]);

/** True when `e` is the engine refusing a clip because its source audio is not on this machine. */
export function isNotOnThisMachine(e: unknown): boolean {
	if (!(e instanceof SamplerApiError) || e.status !== 404) return false;
	let code: unknown;
	try {
		code = (JSON.parse(e.body) as { detail?: { code?: unknown } } | null)?.detail?.code;
	} catch {
		return false; // a non-JSON 404 body carries no code, so it is not a refusal
	}
	return typeof code === 'string' && NOT_ON_THIS_MACHINE_CODES.has(code);
}
