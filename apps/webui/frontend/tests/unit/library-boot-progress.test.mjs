/**
 * #15949: the library header says the rest of the library is still loading while the
 * boot index walk runs. Drives the real `startLibraryBootHydration` with fake fetches.
 *
 * Regression lines:
 *   [if] the walk never reports walking [then] the owner reads the first 100 rows as the whole library - broken
 *   [if] a failed index load leaves the phase walking [then] the note never goes away - broken
 */
import assert from 'node:assert/strict';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let boot;

before(async () => {
	boot = await loadTypeScriptModule('tests/unit/fixtures/library-boot-progress-entry.ts');
});

afterEach(() => {
	boot.resetLibraryBootHydrationForTests();
});

function deferred() {
	let resolve;
	let reject;
	const promise = new Promise((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

function fakeBoot(index) {
	boot.setPrefsHydratorForTests(async () => {});
	boot.setFetchBootPlaylistsForTests(() => Promise.resolve([]));
	boot.setFetchBootTracksPageForTests(() => Promise.resolve({ items: [], next_cursor: 'c1' }));
	boot.setLoadBootIndexForTests(() => index.promise);
}

function noteShows() {
	return boot.showsLibraryLoadingNote(boot.libraryBootProgress.phase);
}

test('[if] the first page resolves and the index load is pending [then] the phase is walking and the note shows', async () => {
	const index = deferred();
	fakeBoot(index);
	boot.startLibraryBootHydration();
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(boot.libraryBootProgress.phase, 'walking');
	assert.equal(noteShows(), true);
	index.resolve({ items: [] });
});

test('[if] the index load then resolves or rejects [then] the phase is done or failed and the note hides', async () => {
	const landed = deferred();
	fakeBoot(landed);
	boot.startLibraryBootHydration();
	landed.resolve({ items: [] });
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(boot.libraryBootProgress.phase, 'done');
	assert.equal(noteShows(), false);

	boot.resetLibraryBootHydrationForTests();
	const refused = deferred();
	fakeBoot(refused);
	boot.startLibraryBootHydration();
	refused.reject(new Error('index unavailable'));
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(boot.libraryBootProgress.phase, 'failed');
	assert.equal(noteShows(), false);
});

test('[if] startLibraryBootHydration(false) runs on a route with no All Tracks pane [then] the phase stays idle', async () => {
	fakeBoot(deferred());
	boot.startLibraryBootHydration(false);
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(boot.libraryBootProgress.phase, 'idle');
	assert.equal(noteShows(), false);
});
