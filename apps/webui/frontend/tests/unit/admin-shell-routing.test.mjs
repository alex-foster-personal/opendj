// requirement: WEBUI-16156
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const mode = await loadTypeScriptModule('src/lib/rb/app-mode.ts');
const enable = await loadTypeScriptModule('src/lib/launch/launch-enable.ts');

test('if /library throws app mode has no route (stuck on Loading library) then broken', () => {
	assert.equal(mode.appModeForPath('/library').id, 'library');
});

test('if a backstage page (/dedup, /sets) has no mode for the shared top bar then broken', () => {
	assert.equal(mode.shellModeForPath('/dedup').id, 'library');
	assert.equal(mode.shellModeForPath('/sets').id, 'library');
	assert.equal(mode.shellModeForPath('/performance').id, 'performance');
	// PERFMODE-16456: /prep is a More page now; Practice is /performance?context=practice.
	assert.equal(mode.shellModeForPath('/prep').id, 'library');
	assert.equal(mode.shellModeForPath('/performance', '?context=practice').id, 'library-management');
});

test('if a reload of an admin page in the packaged shell replays the launch and start menu (bounces to Gig) then broken', () => {
	const r = enable.resolveLaunchEnable;
	const admin = r({ shellKind: 'electron', search: '', mainWindow: true, pathname: '/dedup' });
	assert.equal(admin.enabled, false);
	assert.equal(admin.enabledBy, 'not_mode_route');
	assert.equal(
		r({ shellKind: 'electron', search: '', mainWindow: true, pathname: '/performance' }).enabled,
		true
	);
	assert.equal(
		r({ shellKind: 'electron', search: '', mainWindow: true, pathname: '/' }).enabled,
		true
	);
	assert.equal(
		r({ shellKind: null, search: '?launch=1', mainWindow: true, pathname: '/sets' }).enabled,
		true
	);
});

test('if /library renders inside the admin shell (two top bars) instead of full-window like / then broken', async () => {
	const preset = await loadTypeScriptModule('src/lib/rb/performance-preset.ts');
	assert.equal(preset.isLibraryWorkspaceRoutePath('/library'), true);
	assert.equal(preset.isLibraryWorkspaceRoutePath('/dedup'), false);
});
