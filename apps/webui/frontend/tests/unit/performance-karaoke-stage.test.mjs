/**
 * Issue #15345: keyboard lifecycle of the karaoke stage opened from the top bar.
 *
 * The Stage opener is a native button inside the LYR hover menu (TopBar.svelte).
 * The stage dialog (StageOverlay.svelte) mounts the shared focusTrap action, so
 * opening it moves focus to the close button and unmounting it on close restores
 * focus. Focus leaving the LYR menu closes that menu, which removes the Stage
 * button, so the trap's nearest-survivor fallback hands focus to the LYR trigger.
 *
 * [if] keyboard activation of the LYR menu Stage button opens the stage [then]
 * the stage dialog mounts the shared focus trap
 * [if] the stage opens [then] focus moves to the stage close button
 * [if] Escape closes the stage [then] the overlay's keydown handler calls closeStage
 * [if] the stage closes while the Stage button is still in the page [then] focus
 * returns to it
 * [if] the stage closes after the LYR menu removed the Stage button [then] focus
 * returns to the LYR trigger, not body and not inside the stage
 */

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';
import { compile } from 'svelte/compiler';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STAGE_PATH = fileURLToPath(
	new URL('../../src/lib/components/lyrics/StageOverlay.svelte', import.meta.url)
);
const TOPBAR_PATH = fileURLToPath(
	new URL('../../src/lib/components/rb/TopBar.svelte', import.meta.url)
);
const stageSource = readFileSync(STAGE_PATH, 'utf8');
const topbarSource = readFileSync(TOPBAR_PATH, 'utf8');

let trapMod;
let realDocument;
let fakeDocument;

before(async () => {
	trapMod = await loadTypeScriptModule('src/lib/keyboard/focus-trap.ts');
	realDocument = globalThis.document;
});

after(() => {
	globalThis.document = realDocument;
});

//----- source contract

test('StageOverlay.svelte compiles with the focus trap', () => {
	compile(stageSource, { filename: STAGE_PATH, generate: 'client' });
});

test('the TopBar Stage control is a native button that opens the stage', () => {
	/** [if] keyboard activation of the Stage button opens the stage [then] it is a native button. */
	assert.match(
		topbarSource,
		/<button\s+type="button"\s+class="bsm-toggle lyr-menu-stage"\s+data-testid="lyr-menu-stage"[\s\S]*?onclick=\{_openStageFromTopBar\}/
	);
	assert.match(
		topbarSource,
		/function _openStageFromTopBar\(\): void \{[\s\S]*?openStage\(stageTarget\.stableId,\s*stageTarget\.deck\)/
	);
	// The LYR trigger precedes the menu inside lyr-wrap, so the fallback finds it first.
	assert.match(
		topbarSource,
		/class="lyr-wrap topbar-slot-lyr-wrap"[\s\S]*?class="bsm-toggle topbar-slot-lyr"[\s\S]*?data-testid="lyr-menu-stage"/
	);
});

test('the stage dialog mounts the shared focus trap on its close button', () => {
	/** [if] the stage opens [then] the dialog carries focusTrap with initial focus on .stage-close. */
	assert.match(stageSource, /import\s*\{\s*focusTrap\s*\}\s*from\s*'\$lib\/keyboard\/focus-trap'/);
	assert.match(
		stageSource,
		/role="dialog"\s+aria-modal="true"\s+aria-label="Stage lyrics view"\s+tabindex="-1"\s+use:focusTrap=\{\{\s*initialFocus:\s*'\.stage-close'\s*\}\}/
	);
	assert.match(stageSource, /class="stage-close"\s+onclick=\{\(\) => closeStage\(\)\}/);
});

test('Escape closes the stage through closeStage', () => {
	/** [if] Escape is pressed with the stage open [then] the keydown handler calls closeStage. */
	assert.match(stageSource, /<svelte:window onkeydown=\{onWindowKeydown\} \/>/);
	assert.match(
		stageSource,
		/function onWindowKeydown\(e: KeyboardEvent\): void \{\s*if \(!stageState\.open \|\| e\.key !== 'Escape'\) return;[\s\S]*?closeStage\(\);/
	);
});

//----- focus lifecycle on the real focusTrap

/** Build a fake element that records focus and blur on the fake document. */
function fakeEl(label, parentElement = null) {
	return {
		label,
		parentElement,
		tabIndex: 0,
		isConnected: true,
		matches: () => false,
		closest: () => null,
		checkVisibility: () => true,
		getClientRects: () => [{ width: 1 }],
		querySelectorAll: () => [],
		focus() {
			fakeDocument.activeElement = this;
		},
		blur() {
			if (fakeDocument.activeElement === this) fakeDocument.activeElement = fakeDocument.body;
		}
	};
}

/** Top bar with the LYR menu open and its Stage button focused, then the stage opened. */
async function openStageFromKeyboard() {
	const body = { label: 'body', focus() {} };
	fakeDocument = { activeElement: body, body, addEventListener() {}, removeEventListener() {} };
	globalThis.document = fakeDocument;

	const topbar = fakeEl('topbar');
	const lyrWrap = fakeEl('lyr-wrap', topbar);
	const lyrTrigger = fakeEl('lyr-trigger', lyrWrap);
	const lyrMenu = fakeEl('lyr-menu', lyrWrap);
	const stageBtn = fakeEl('stage-btn', lyrMenu);
	lyrWrap.querySelectorAll = () => [lyrTrigger, ...(lyrMenu.isConnected ? [stageBtn] : [])];
	topbar.querySelectorAll = () => lyrWrap.querySelectorAll();
	stageBtn.focus();

	const closeBtn = fakeEl('stage-close');
	const stage = {
		label: 'stage',
		tabIndex: -1,
		isConnected: true,
		contains: (el) => el === stage || el === closeBtn,
		querySelector: (sel) => (sel === '.stage-close' ? closeBtn : null),
		querySelectorAll: () => [closeBtn],
		focus() {
			fakeDocument.activeElement = this;
		}
	};
	const trap = trapMod.focusTrap(stage, { initialFocus: '.stage-close' });
	await Promise.resolve();
	return { trap, body, lyrTrigger, lyrMenu, stageBtn, closeBtn };
}

/** The LYR wrap's focusout closes the menu, which unmounts the Stage button. */
function closeLyrMenu(lyrMenu, stageBtn) {
	lyrMenu.isConnected = false;
	stageBtn.isConnected = false;
}

test('opening the stage moves focus to its close button', async () => {
	/** [if] the stage opens [then] focus leaves the Stage button for the close button. */
	const { closeBtn } = await openStageFromKeyboard();
	assert.equal(fakeDocument.activeElement, closeBtn);
});

test('closing the stage returns focus to a Stage button still in the page', async () => {
	/** [if] Escape closes the stage and the opener survives [then] the opener gets focus back. */
	const { trap, stageBtn } = await openStageFromKeyboard();

	trap.destroy();

	assert.equal(fakeDocument.activeElement, stageBtn);
});

test('closing the stage after the LYR menu closed returns focus to the LYR trigger', async () => {
	/** [if] the Stage button left the page before close [then] the LYR trigger gets focus. */
	const { trap, body, lyrTrigger, lyrMenu, stageBtn, closeBtn } = await openStageFromKeyboard();
	closeLyrMenu(lyrMenu, stageBtn);

	trap.destroy();

	assert.equal(fakeDocument.activeElement, lyrTrigger);
	assert.notEqual(fakeDocument.activeElement, body);
	assert.notEqual(fakeDocument.activeElement, closeBtn);
});
