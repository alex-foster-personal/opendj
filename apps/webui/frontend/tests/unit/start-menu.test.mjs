// requirement: PERFMODE-13
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const menu = await loadTypeScriptModule('src/lib/launch/start-menu.ts');
const appMode = await loadTypeScriptModule('src/lib/rb/app-mode.ts');

test('if the menu is not Practice, Gig, Library, Player in that order, then broken', () => {
	assert.deepEqual(
		menu.startMenuModes().map((m) => m.label),
		['Practice', 'Gig', 'Library', 'Player']
	);
});

test('if a mode id or route changed with the label rename, then broken (ids live in ui-prefs)', () => {
	const byId = Object.fromEntries(appMode.APP_MODES.map((m) => [m.id, m]));
	assert.equal(byId['library-management'].label, 'Practice');
	assert.equal(byId['library-management'].href, '/performance?context=practice');
	assert.equal(byId['music-player'].label, 'Player');
	assert.equal(byId['music-player'].href, '/music-player');
	assert.match(byId['music-player'].gain, /without the heavy engine/);
	assert.match(byId['music-player'].gain, /Spotify alternative/);
	assert.match(byId.library.gain, /most management features/);
});

test('if arrows do not move and wrap, then broken', () => {
	assert.deepEqual(menu.startMenuKey('library-management', 'ArrowRight'), {
		kind: 'highlight',
		mode: 'performance'
	});
	assert.deepEqual(menu.startMenuKey('music-player', 'ArrowRight'), {
		kind: 'highlight',
		mode: 'library-management'
	});
	assert.deepEqual(menu.startMenuKey('library-management', 'ArrowLeft'), {
		kind: 'highlight',
		mode: 'music-player'
	});
	assert.deepEqual(menu.startMenuKey('performance', 'ArrowDown'), {
		kind: 'highlight',
		mode: 'library'
	});
});

test('if Enter does not open the highlighted mode or 1 to 4 do not open directly, then broken', () => {
	assert.deepEqual(menu.startMenuKey('library', 'Enter'), { kind: 'open', mode: 'library' });
	assert.deepEqual(menu.startMenuKey('library', '1'), { kind: 'open', mode: 'library-management' });
	assert.deepEqual(menu.startMenuKey('library', '2'), { kind: 'open', mode: 'performance' });
	assert.deepEqual(menu.startMenuKey('library', '4'), { kind: 'open', mode: 'music-player' });
	assert.deepEqual(menu.startMenuKey('library', '5'), { kind: 'none' });
	assert.deepEqual(menu.startMenuKey('library', 'x'), { kind: 'none' });
});

test('if a non-mode id is accepted as a mode, then broken', () => {
	assert.equal(menu.isAppModeId('performance'), true);
	assert.equal(menu.isAppModeId('trackify'), false);
	assert.equal(menu.isAppModeId(3), false);
	assert.throws(() => menu.startMenuKey('nope', 'Enter'), /not a mode/);
});

// PERFMODE-16456: Practice is a performance mode, not prep.
test('if Practice does not sit beside Gig under Performance then broken', () => {
	const groups = menu.startMenuGroups();
	assert.deepEqual(
		groups.map((g) => [g.label, g.modes.map((m) => m.mode.label)]),
		[
			['Performance', ['Practice', 'Gig']],
			['Library', ['Library', 'Player']]
		]
	);
	assert.deepEqual(
		groups.flatMap((g) => g.modes.map((m) => m.key)),
		[1, 2, 3, 4],
		'menu keys follow the visible order'
	);
});

test('if Practice opens anything but the Gig surface in practice context then broken', () => {
	const practice = appMode.appModeForId('library-management');
	const url = new URL(`http://x${practice.href}`);
	assert.equal(url.pathname, '/performance');
	assert.equal(appMode.performanceContextFromSearch(url.search), 'practice');
	assert.equal(appMode.appModeForPath(url.pathname, url.search).id, 'library-management');
	// Control: plain /performance is still Gig, and a stray context value is Gig, never Practice.
	assert.equal(appMode.appModeForPath('/performance').id, 'performance');
	assert.equal(appMode.appModeForPath('/performance', '?context=gigx').id, 'performance');
	assert.equal(appMode.isAppModeRoute('/performance'), true);
	assert.equal(appMode.isAppModeRoute('/prep'), false);
});

// Codex P2 on PR #16467: a Practice -> Gig switch was skipped because the guard compared paths only.
test('if switching between Practice and Gig counts as already there then broken', () => {
	const gig = appMode.appModeForId('performance').href;
	const practice = appMode.appModeForId('library-management').href;
	assert.equal(appMode.modeHrefIsCurrent(gig, '/performance?context=practice'), false);
	assert.equal(appMode.modeHrefIsCurrent(practice, '/performance'), false);
	// Control: a mode already on screen needs no navigation.
	assert.equal(appMode.modeHrefIsCurrent(practice, '/performance?context=practice'), true);
	assert.equal(appMode.modeHrefIsCurrent(gig, '/performance'), true);
});
