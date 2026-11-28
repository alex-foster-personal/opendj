/**
 * Fast root-cause pins for bugs fixed by PRs 16488, 16491 and 16519.
 * Each test reads source only, so the file runs in well under a second.
 *
 * - if any src file outside the named debt calls window.prompt then Electron dialogs are dead again (16491)
 * - if TrackTable stops calling window.prompt this strict expected failure flips: move it out of the debt list (16491)
 * - if a library track-details link does not route its click through openTrackDetailFromLink then the link leaves the page (16488)
 * - if a POST /api/v1/playlists that places a row under a parent omits X-Undo-Session then the server answers 422 (16519)
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const SRC = join(ROOT, 'src');
const read = (p) => readFileSync(join(ROOT, p), 'utf8');

function sourceFiles(dir) {
	const out = [];
	for (const name of readdirSync(dir)) {
		const full = join(dir, name);
		if (statSync(full).isDirectory()) out.push(...sourceFiles(full));
		else if (/\.(svelte|ts)$/.test(name) && !/\.(test|stories)\.ts$/.test(name)) out.push(full);
	}
	return out;
}

const PROMPT_CALL = /^(?!\s*(\/\/|\*)).*\bwindow\.prompt\(/m;
// Known debt: the edit row dialogs still use window.prompt, dead in Electron like Save as playlist was.
const PROMPT_DEBT = ['src/lib/components/rb/browser/TrackTable.svelte'];

test('if any src file outside the named debt calls window.prompt then Electron dialogs are dead again', () => {
	const offenders = sourceFiles(SRC)
		.map((f) => relative(ROOT, f))
		.filter((f) => !PROMPT_DEBT.includes(f) && PROMPT_CALL.test(read(f)));
	assert.deepEqual(offenders, []);
});

test('strict expected failure: TrackTable edit dialogs still call window.prompt (flip when fixed)', () => {
	for (const f of PROMPT_DEBT) {
		assert.ok(
			PROMPT_CALL.test(read(f)),
			`${f} no longer calls window.prompt: remove it from PROMPT_DEBT`
		);
	}
});

test('if a library track-details link does not route its click through openTrackDetailFromLink then the link leaves the page', () => {
	const overlay = read('src/lib/components/rb/TrackInfoOverlay.svelte');
	assert.match(
		overlay,
		/href=\{`\/track\/.*`\}\s*onclick=\{\(event\) => \{\s*if \(openTrackDetailFromLink\(event,/
	);
	const view = read('src/lib/components/library/TrackInspectorView.svelte');
	assert.match(view, /href=\{`\/track\/.*`\}\s*onclick=\{\(event\) => [^}]*onOpenDetail\(event,/);
	assert.match(
		read('src/lib/components/library/TrackInspector.svelte'),
		/onOpenDetail=\{openTrackDetailFromLink\}/
	);
	assert.match(read('src/lib/components/library/CrateDesk.svelte'), /<TrackDetailDrawer \/>/);
	const drawer = read('src/lib/library/track-detail-drawer.svelte.ts');
	assert.match(drawer, /export function openTrackDetailFromLink[\s\S]*?event\.preventDefault\(\)/);
});

test('if a POST /api/v1/playlists that places a row under a parent omits X-Undo-Session then the server answers 422', () => {
	const calls = [];
	for (const f of sourceFiles(SRC)) {
		const text = readFileSync(f, 'utf8');
		for (const m of text.matchAll(/api\.POST\('\/api\/v1\/playlists',\s*\{[\s\S]*?\}\s*\)/g)) {
			if (/parent_id/.test(m[0])) calls.push({ file: relative(ROOT, f), body: m[0] });
		}
	}
	assert.ok(calls.length > 0, 'no placement POST found: update this pin');
	for (const c of calls)
		assert.match(
			c.body,
			/'X-Undo-Session':/,
			`${c.file} places a playlist without an undo session`
		);
});
