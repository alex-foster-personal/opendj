/**
 * Where the launch screen (and the start menu after it) plays. Pure.
 *
 * Every launch of the packaged app's main window plays it. A plain browser
 * tab (the dev server, the e2e suite, a second device) does not, unless the
 * URL carries `?launch=1`: hundreds of e2e specs act the moment the page
 * loads, and a menu over them would stop every one. `?launch=0` turns it off
 * in the shell. The answer, and why, is in the UI mirror's `launch` section.
 */
import { isAppModeRoute } from '$lib/rb/app-mode';
import { parseLaunchVariant, type LaunchVariantId } from './launch-timing';

export interface LaunchEnableInput {
	/** nativeShellKind(): 'electron' | 'tauri' | null */
	shellKind: string | null;
	/** location.search */
	search: string;
	/** a second window (second screen, side player) never shows it */
	mainWindow: boolean;
	/** The route loaded. A reload of a backstage page stays on it: no launch, no start menu (WEBUI-ADMIN-01). */
	pathname?: string;
}

export interface LaunchEnableResult {
	enabled: boolean;
	enabledBy:
		| 'shell'
		| 'url'
		| 'url_off'
		| 'browser'
		| 'not_main_window'
		| 'not_mode_route'
		| 'engine_restart';
	variant: LaunchVariantId;
}

export function resolveLaunchEnable(input: LaunchEnableInput): LaunchEnableResult {
	const params = new URLSearchParams(input.search);
	const variant = parseLaunchVariant(params.get('launch_variant'));
	const flag = params.get('launch');
	if (flag !== null && flag !== '0' && flag !== '1') {
		throw new Error(`launch must be 0 or 1, got ${JSON.stringify(flag)}`);
	}
	if (!input.mainWindow) return { enabled: false, enabledBy: 'not_main_window', variant };
	if (flag === '0') return { enabled: false, enabledBy: 'url_off', variant };
	if (flag === '1') return { enabled: true, enabledBy: 'url', variant };
	// RESCUE-16276 / RESCUE-17257: the shell reloads the page after the engine restarted
	// mid-play, and the decks play on from the session at once; no menu stands in front.
	if (params.get('resume') === 'engine-restart')
		return { enabled: false, enabledBy: 'engine_restart', variant };
	if (input.pathname !== undefined && !isAppModeRoute(input.pathname))
		return { enabled: false, enabledBy: 'not_mode_route', variant };
	if (input.shellKind !== null) return { enabled: true, enabledBy: 'shell', variant };
	return { enabled: false, enabledBy: 'browser', variant };
}
