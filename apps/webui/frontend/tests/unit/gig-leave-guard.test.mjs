// requirement: GIGLEAVE-16473
// [if] a deck plays and Gig is left for a route where decks stop [then] the leave asks first [else stop]
// [if] no deck plays, or the route is backstage or Gig [then] no modal [else stop]
// [if] the user returns [then] nothing navigates; go and keep navigate once with that decision [else stop]
// [if] keep is chosen for a route that takes the engine [then] it is refused [else stop]
// [if] Esc is pressed with a dialog, menu or field active [then] it does not return to Gig [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const guard = await loadTypeScriptModule('src/lib/rb/gig-leave-guard.svelte.ts');

test.beforeEach(() => {
	guard.dropGigLeaveConfirm();
	guard.gigLeave.kept_playing = false;
});

test('only a playing Gig left for a route where the decks stop asks first', () => {
	for (const path of ['/', '/library', '/music-player', '/practice/ddj', '/second-screen']) {
		assert.equal(guard.gigLeaveNeedsConfirm(path, true), true, path);
		assert.equal(guard.gigLeaveNeedsConfirm(path, false), false, `${path} with nothing playing`);
	}
	for (const path of [null, '/performance', '/performance/preload1', '/settings', '/pairings']) {
		assert.equal(guard.gigLeaveNeedsConfirm(path, true), false, String(path));
	}
});

test('the plan names the destination, the Library recovery and where keep is offered', () => {
	const library = guard.planGigLeave(new URL('http://x/?tab=2#a'), 30_000);
	assert.deepEqual(library, {
		href: '/?tab=2#a',
		pathname: '/',
		label: 'Library',
		recoverable: true,
		recover_ms: 30_000,
		keep_allowed: true
	});
	assert.match(guard.gigLeaveStopNote(library), /stops every deck.*within 30 s/);
	const player = guard.planGigLeave(new URL('http://x/music-player'), 30_000);
	assert.equal(player.label, 'Player');
	assert.equal(player.recoverable, false);
	assert.equal(player.keep_allowed, false);
	assert.match(guard.gigLeaveStopNote(player), /takes over the audio engine/);
	const second = guard.planGigLeave(new URL('http://x/second-screen'), 30_000);
	assert.equal(second.keep_allowed, false, 'the second screen has no top bar for the way back');
	assert.doesNotMatch(
		guard.gigLeaveStopNote(second),
		/takes over/,
		'the second screen owns no engine'
	);
	assert.equal(
		guard.gigLeaveStopNote(guard.planGigLeave(new URL('http://x/'), 0)),
		'Going to Library stops every deck.'
	);
	assert.equal(
		guard.planGigLeave(new URL('http://x/'), 0).recoverable,
		false,
		'a grace of 0 recovers nothing'
	);
});

test('return stays put; go and keep navigate once carrying their decision', () => {
	const visits = [];
	const navigate = (href) => {
		visits.push([href, guard.takeGigLeaveDecision()]);
	};
	const pending = guard.planGigLeave(new URL('http://x/'), 30_000);
	guard.openGigLeaveConfirm(pending, navigate);
	assert.equal(guard.readGigLeave().pending.label, 'Library');
	guard.chooseGigLeave('return');
	assert.deepEqual(visits, []);
	assert.equal(guard.readGigLeave().pending, null);
	assert.equal(guard.takeGigLeaveDecision(), null);
	for (const choice of ['go', 'keep']) {
		guard.openGigLeaveConfirm(pending, navigate);
		guard.chooseGigLeave(choice);
	}
	assert.deepEqual(visits, [
		['/', 'go'],
		['/', 'keep']
	]);
	assert.equal(guard.takeGigLeaveDecision(), null, 'a decision is consumed by one navigation');
});

test('choosing with no modal open, or keep where the engine is taken, throws', () => {
	assert.throws(() => guard.chooseGigLeave('go'), /no Gig leave is waiting/);
	guard.openGigLeaveConfirm(guard.planGigLeave(new URL('http://x/music-player'), 30_000), () => {});
	assert.throws(() => guard.chooseGigLeave('keep'), /only in Library/);
	assert.notEqual(guard.readGigLeave().pending, null, 'a refused choice leaves the modal open');
});

function _doc(selectorHit, onScreen = true) {
	const element = { getClientRects: () => (onScreen ? [{}] : []) };
	return { querySelectorAll: () => (selectorHit ? [element] : []) };
}

test('Esc returns only when nothing on the page wants it', () => {
	const esc = { key: 'Escape', defaultPrevented: false, target: null };
	assert.equal(guard.gigReturnEscapeApplies(esc, _doc(false)), true);
	assert.equal(
		guard.gigReturnEscapeApplies(esc, _doc(true)),
		false,
		'an open dialog or menu owns Esc'
	);
	assert.equal(
		guard.gigReturnEscapeApplies(esc, _doc(true, false)),
		true,
		'a hidden mounted menu does not'
	);
	assert.equal(
		guard.gigReturnEscapeApplies({ ...esc, defaultPrevented: true }, _doc(false)),
		false
	);
	assert.equal(guard.gigReturnEscapeApplies({ ...esc, key: 'Enter' }, _doc(false)), false);
	assert.equal(guard.gigReturnEscapeApplies({ ...esc, metaKey: true }, _doc(false)), false);
});
