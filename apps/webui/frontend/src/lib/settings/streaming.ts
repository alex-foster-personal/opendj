/**
 * Settings > Performance > Streaming (issue #15401): the OBS overlay URL and the
 * now-playing / OBS WebSocket fields, as pure functions the section and its
 * node tests share.
 *
 * The overlay URL is built from the engine's own advertised address
 * (GET /api/v1/ui-url), never from this page's location: inside the native
 * shell the page origin is not the address OBS can reach.
 *
 * Requirements:
 * - ✔︎ ✅ 🎯 overlayUrl joins OVERLAY_PATH to the engine's ui_url.
 *     [if] the host or port differ from ui_url [then ⛔️] broken
 * - ✔︎ ✅ 🎯 changedFields returns only edited fields; '' becomes null.
 *     [if] editing one field returns another key [then ⛔️] broken
 *     [if] an untouched password is sent [then ⛔️] broken
 * - ✔︎ ✅ 🎯 a stored password is never shown.
 *     [if] formFromConfig fills the password [then ⛔️] broken
 *     [if] Clear password does not send password: null [then ⛔️] broken
 */

import type { components } from '$lib/api-types';
import { copyText } from '$lib/clipboard';

export type StreamingConfig = components['schemas']['NowPlayingConfigOut'];
export type StreamingConfigUpdate = components['schemas']['NowPlayingConfigIn'];

/** The overlay page (#15360) under the engine's /api/v1 mount; the path
 * private-path-redacted names, with the one-line bar style. */
export const OVERLAY_PATH = '/api/v1/overlay/now-playing?style=bar';

export interface StreamingForm {
	file_path: string;
	obs_url: string;
	obs_input_name: string;
	/** Typed replacement only; a stored password is never loaded here. */
	password: string;
}

type TextField = 'file_path' | 'obs_url' | 'obs_input_name';
const TEXT_FIELDS: readonly TextField[] = ['file_path', 'obs_url', 'obs_input_name'];

export function overlayUrl(address: { ui_url: string }): string {
	return new URL(OVERLAY_PATH, address.ui_url).toString();
}

export async function copyOverlayUrl(url: string): Promise<void> {
	await copyText(url);
}

export function formFromConfig(cfg: StreamingConfig): StreamingForm {
	return {
		file_path: cfg.file_path ?? '',
		obs_url: cfg.obs_url ?? '',
		obs_input_name: cfg.obs_input_name ?? '',
		password: ''
	};
}

export function passwordPlaceholder(cfg: StreamingConfig): string {
	return cfg.password_set ? 'Saved (hidden). Type to replace.' : 'No password';
}

/** The PUT body: only fields that differ from `original`. Empty means nothing to save. */
export function changedFields(
	original: StreamingConfig,
	form: StreamingForm,
	passwordCleared: boolean
): StreamingConfigUpdate {
	const changes: StreamingConfigUpdate = {};
	for (const key of TEXT_FIELDS) {
		const next = form[key].trim() === '' ? null : form[key].trim();
		if (next !== (original[key] ?? null)) changes[key] = next;
	}
	if (form.password !== '') changes.password = form.password;
	else if (passwordCleared) changes.password = null;
	return changes;
}
