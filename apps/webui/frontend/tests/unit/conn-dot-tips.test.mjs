/**
 * BL conn-dot tips (#11172): per-dot meaning, ask-agent prompts, copy-all.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const panelPath = fileURLToPath(
	new URL('../../src/lib/components/rb/BrowserPanel.svelte', import.meta.url)
);
const stripPath = fileURLToPath(
	new URL('../../src/lib/components/rb/ConnDotsStrip.svelte', import.meta.url)
);

const tips = await loadTypeScriptModule('src/lib/rb/conn-dot-tips.ts');
const health = await loadTypeScriptModule('src/lib/rb/library-health-dots.ts');

// [if] red/gray conn dot [then] ask-agent prompt exists, [else stop].
test('conn tips include ask-agent lines when a bright dot is down or unknown', () => {
	const down = tips.connTipFromHealthDot({
		label: 'Backend',
		state: 'error',
		detail: 'engine not answering'
	});
	assert.ok(down?.askAgent?.length, 'error backend must ship ask-agent prompts');
	const unknown = tips.connTipFromHealthDot({
		label: 'Library health',
		state: 'unavailable',
		detail: 'unknown - timed out'
	});
	assert.ok(unknown?.askAgent?.length, 'gray library must ship ask-agent prompts');
	const up = tips.connTipFromHealthDot({
		label: 'Frontend',
		state: 'complete',
		detail: 'dev server online'
	});
	assert.equal(up?.askAgent, undefined, 'green dots must not invent ask-agent lines');
});

// [if] copy-all runs [then] clipboard text includes every tip and policy, [else stop].
test('formatCopyAllTips includes the policy line and every dot block', () => {
	const all = [
		tips.softDotTip({ id: 'spotify', label: 'Spotify', up: false, detail: 'not signed in' }),
		tips.connTipFromHealthDot({ label: 'Backend', state: 'error', detail: 'down' })
	];
	const text = tips.formatCopyAllTips(all);
	assert.match(text, /Nothing leaves this machine until you submit/);
	assert.match(text, /Spotify \(soft\)/);
	assert.match(text, /BE \(backend API\)/);
	assert.match(text, /Ask agent:/);
});

// [if] health state is error/unavailable [then] connDotNeedsAskPrompt is true, [else stop].
test('library-health-dots connDotNeedsAskPrompt matches red and gray only', () => {
	assert.equal(health.connDotNeedsAskPrompt('error'), true);
	assert.equal(health.connDotNeedsAskPrompt('unavailable'), true);
	assert.equal(health.connDotNeedsAskPrompt('complete'), false);
});

// [if] soft dot is off [then] tip is off with ask lines, [else stop].
test('softDotTip adds ask-agent prompts when a soft dependency is off', () => {
	const tip = tips.softDotTip({
		id: 'rekordbox',
		label: 'Rekordbox',
		up: false,
		detail: 'no key'
	});
	assert.equal(tip.status, 'off');
	assert.ok(tip.askAgent?.some((line) => line.includes('rekordbox')));
});

test('ConnDotsStrip exposes pin, copy-all, policy, and keyboard close', () => {
	const src = readFileSync(stripPath, 'utf8');
	assert.match(src, /data-testid="conn-dot-pin"/);
	assert.match(src, /data-testid="conn-dot-copy-all"/);
	assert.match(src, /data-testid="conn-dot-policy"/);
	assert.match(src, /data-custom-tip=""/);
	assert.match(src, /e\.key === 'Escape'/);
	assert.doesNotMatch(src, /openGithubDraft/);
});

test('BrowserPanel mounts ConnDotsStrip with live health dots', () => {
	const src = readFileSync(panelPath, 'utf8');
	assert.match(src, /import ConnDotsStrip from '\.\/ConnDotsStrip\.svelte'/);
	assert.match(
		src,
		/<ConnDotsStrip libDot=\{libraryHealth\} beDot=\{backendOnline\} feDot=\{frontendOnline\}/
	);
});

// LIBUX-15702 (owner, Mon 16 Nov 2026): "Is there supposed to be a second set of traffic
// lights with large modals that appear floating over playlists?"
test('if the status dots float over the playlist rows or the hover panel is a large card then the one-set rule is broken', () => {
	const strip = readFileSync(stripPath, 'utf8');
	const rule = strip.match(/\.conn-dots \{([^}]*)\}/)?.[1] ?? '';
	assert.doesNotMatch(rule, /position:\s*absolute|position:\s*fixed/, 'the strip stays in flow');
	assert.match(rule, /flex-direction:\s*row/);
	assert.match(strip, /max-width: min\(240px, 70vw\)/, 'tooltip sized panel');
	assert.match(strip, /\{#if pinned\}\s*<p class="conn-panel-policy"/, 'details only once pinned');
	const panel = readFileSync(panelPath, 'utf8');
	const bar = panel.slice(panel.indexOf('<div class="bottom-bar">'));
	assert.ok(bar.indexOf('<ConnDotsStrip') > 0, 'mounted inside the bottom bar');
	assert.ok(
		bar.indexOf('<ConnDotsStrip') < bar.indexOf('class="library-health"'),
		'beside the coverage dots'
	);
	assert.equal(panel.split('<ConnDotsStrip').length - 1, 1, 'exactly one set');
});

// HEALTH-16483 (owner, Fri 20 Nov 2026): "lights seem pretty unreliable... says FE and BE are
// offline for instance." An amber retrying or starting-up dot was worded OFF in its hover.
test('if an amber retrying or starting Backend or App UI dot says off then the lights lie about offline', () => {
	for (const dot of [
		{ label: 'Backend', state: 'waiting', detail: 'engine starting up - busy booting, retrying' },
		{
			label: 'App UI',
			state: 'waiting',
			detail: 'served by the engine, which is starting up or busy'
		},
		{ label: 'Backend', state: 'loading', detail: 'checking backend' }
	]) {
		const tip = tips.connTipFromHealthDot(dot);
		assert.equal(tip?.status, 'busy', `${dot.label} ${dot.state} is busy, not off`);
		assert.doesNotMatch(tip.statusWord, /off/i);
		assert.doesNotMatch(
			tip.meaning,
			/online:/i,
			'a not-green dot never leads with the online wording'
		);
		assert.match(tip.meaning, /not offline/);
		assert.match(
			tip.meaning,
			new RegExp(dot.detail.split(' - ')[0]),
			'the live reason stays readable'
		);
	}
});

test('if an amber library dot (broken links) says off then the lights lie about the library', () => {
	const tip = tips.connTipFromHealthDot({
		label: 'Library health',
		state: 'incomplete',
		detail: '2800 of 3215 tracks expected on this machine resolve, 415 broken links here'
	});
	assert.equal(tip?.status, 'attention');
	assert.doesNotMatch(tip.statusWord, /off/i);
	assert.match(tip.meaning, /415 broken links/);
	assert.ok(tips.shouldShowAskAgent(tip), 'amber with a fault keeps its agent prompts');
});

test('if only a real failure reads down then a red dot means the subject stopped answering', () => {
	assert.equal(tips.connStatusFromHealthState('error'), 'down');
	assert.equal(tips.connStatusFromHealthState('unavailable'), 'unknown');
	assert.equal(tips.connStatusFromHealthState('complete'), 'up');
	const down = tips.connTipFromHealthDot({
		label: 'Backend',
		state: 'error',
		detail: 'engine not answering'
	});
	assert.match(down.statusWord, /not answering|down/i);
	assert.match(down.meaning, /^Backend down/);
});

test('if the Spotify soft dot reads a bare phase word then its amber has no readable reason', () => {
	assert.equal(tips.spotifySoftDetail('idle', null), 'Spotify account not connected (optional)');
	assert.equal(tips.spotifySoftDetail('error', 'token expired'), 'token expired');
	const tip = tips.softDotTip({
		id: 'spotify',
		label: 'Spotify',
		up: false,
		detail: tips.spotifySoftDetail('idle', null)
	});
	assert.equal(tip.statusWord, 'not set up');
	assert.match(tip.meaning, /not connected/);
});
