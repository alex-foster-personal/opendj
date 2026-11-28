/**
 * OJ-SKILLS editor logic: autosave, the rail's edge reveal and hierarchy, and where the editor opens.
 *
 * [if] a failed save shows "Saved", an open with no edit writes, the rail is visible before the
 * pointer reaches the left edge or hidden after, a body's uses branch is missing, or the sheet
 * covers Gig or Practice while a deck plays [then] broken.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let autosave;
let rail;
let opener;
let rect;

before(async () => {
	autosave = await loadTypeScriptModule('src/lib/oj-skills/autosave.ts');
	rail = await loadTypeScriptModule('src/lib/oj-skills/rail.ts');
	opener = await loadTypeScriptModule('src/lib/oj-skills/open-editor.ts');
	rect = await loadTypeScriptModule('src/lib/oj-skills/editor-rect.ts');
});

//----- autosave

function harness(save) {
	const timers = [];
	const statuses = [];
	const calls = [];
	const a = autosave.createAutosave({ description: 'Use when x', body: 'one' }, 't0', {
		save: async (draft, expected) => {
			calls.push({ draft, expected });
			return save(draft, expected);
		},
		onStatus: (s) => statuses.push(s),
		setTimer: (fn, ms) => {
			timers.push({ fn, ms });
			return timers.length;
		},
		clearTimer: (h) => {
			if (timers[h - 1]) timers[h - 1].fn = null;
		}
	});
	const fire = async () => {
		const live = timers.filter((t) => t.fn);
		for (const t of live) {
			const fn = t.fn;
			t.fn = null;
			fn();
		}
		await new Promise((r) => setTimeout(r, 0));
		await new Promise((r) => setTimeout(r, 0));
	};
	return { a, timers, statuses, calls, fire, last: () => statuses.at(-1) };
}

test('if an edit back to the saved text writes, then an open with no edit can write: broken', async () => {
	const h = harness(async () => ({ ok: true, updatedAt: 't1' }));
	h.a.edit({ description: 'Use when x', body: 'one' });
	await h.fire();
	assert.equal(h.calls.length, 0);
	assert.equal(autosave.autosaveLine(h.last()), 'Saved');
	await h.a.flush();
	assert.equal(h.calls.length, 0, 'flush with nothing changed writes nothing');
});

test('if a typed edit is not saved 600 ms after the last key with the loaded stamp, then autosave is broken', async () => {
	const h = harness(async () => ({ ok: true, updatedAt: 't1' }));
	h.a.edit({ description: 'Use when x', body: 'one two' });
	assert.equal(h.timers.at(-1).ms, 600);
	assert.equal(autosave.autosaveLine(h.last()), 'Not saved yet');
	await h.fire();
	assert.deepEqual(h.calls, [
		{ draft: { description: 'Use when x', body: 'one two' }, expected: 't0' }
	]);
	assert.equal(autosave.autosaveLine(h.last()), 'Saved');
	h.a.edit({ description: 'Use when x', body: 'one two three' });
	await h.fire();
	assert.equal(h.calls[1].expected, 't1', 'the next save sends the stamp the last one returned');
});

test('if a failed save shows "Saved", then the saved line lies: broken', async () => {
	const h = harness(async () => ({ ok: false, error: 'save skill a answered 503' }));
	h.a.edit({ description: 'Use when x', body: 'changed' });
	await h.fire();
	assert.equal(h.last().kind, 'failed');
	assert.equal(autosave.autosaveLine(h.last()), 'Not saved: save skill a answered 503');
	assert.notEqual(autosave.autosaveLine(h.last()), 'Saved');
	assert.equal(h.a.dirty(), true);
});

test('if a network error (fetch throws) shows "Saved", then broken', async () => {
	const h = harness(async () => {
		throw new TypeError('Failed to fetch');
	});
	h.a.edit({ description: 'Use when x', body: 'changed' });
	await h.fire();
	assert.equal(autosave.autosaveLine(h.last()), 'Not saved: Failed to fetch');
});

test('if a 409 overwrites or keeps saving, then the newer save is lost: broken', async () => {
	const theirs = { name: 'a', body: 'theirs', description: 'Use when y', updated_at: 't9' };
	let answer = { ok: false, conflict: theirs };
	const h = harness(async () => answer);
	h.a.edit({ description: 'Use when x', body: 'mine' });
	await h.fire();
	assert.equal(h.last().kind, 'conflict');
	assert.equal(h.last().theirs, theirs);
	h.a.edit({ description: 'Use when x', body: 'mine more' });
	await h.fire();
	assert.equal(h.calls.length, 1, 'no save while the conflict is open');
	answer = { ok: true, updatedAt: 't10' };
	await h.a.keepMine('t9');
	assert.equal(h.calls.length, 2);
	assert.equal(h.calls[1].expected, 't9', 'keep mine saves over the version it was shown');
	assert.equal(autosave.autosaveLine(h.last()), 'Saved');
});

//----- rail

const row = (name, extra = {}) => ({
	name,
	description: `Use when ${name}`,
	source: 'user',
	files: ['SKILL.md'],
	uses: [],
	used_by: [],
	lint: [],
	updated_at: null,
	last_used_at: null,
	use_count: 0,
	...extra
});

test('if the rail shows before the pointer reaches the left edge, or stays hidden after, then broken', () => {
	const base = { pinned: false, keyed: false, shown: false };
	assert.equal(rail.railShows({ ...base, pointerX: 400 }), false);
	assert.equal(rail.railShows({ ...base, pointerX: 13 }), false);
	assert.equal(rail.railShows({ ...base, pointerX: 12 }), true);
	assert.equal(rail.railShows({ ...base, pointerX: 0 }), true);
	assert.equal(
		rail.railShows({ ...base, shown: true, pointerX: 200 }),
		true,
		'stays while over it'
	);
	assert.equal(rail.railShows({ ...base, shown: true, pointerX: 241 }), false, 'hides off it');
	assert.equal(rail.railShows({ ...base, pointerX: null }), false);
	assert.equal(rail.railShows({ ...base, pinned: true, pointerX: null }), true);
	assert.equal(rail.railShows({ ...base, keyed: true, pointerX: 900 }), true);
});

test('if Yours and Built in are mixed, or a uses branch does not list the linked skills, then broken', () => {
	const skills = [
		row('build-a-set', { source: 'builtin', used_by: ['my-warmup'] }),
		row('my-warmup', { uses: ['build-a-set', 'gone-skill'], files: ['SKILL.md', 'notes.md'] }),
		row('write-a-skill', { source: 'user_override' })
	];
	const closed = rail.railRows(skills, '', new Set());
	assert.deepEqual(
		closed.map((r) => (r.kind === 'group' ? `#${r.label}` : (r.skill?.name ?? r.key))),
		['#Yours', 'my-warmup', 'write-a-skill', '#Built in', 'build-a-set']
	);
	const opened = rail.railRows(skills, '', new Set(['skill:my-warmup', 'uses:my-warmup']));
	const kinds = opened.map(
		(r) =>
			`${r.kind}:${r.path ?? r.target ?? (typeof r.skill === 'string' ? r.skill : r.skill?.name) ?? ''}`
	);
	assert.deepEqual(kinds.slice(1, 6), [
		'skill:my-warmup',
		'file:notes.md',
		'uses:my-warmup',
		'link:build-a-set',
		'link:gone-skill'
	]);
	assert.equal(opened.find((r) => r.kind === 'link' && r.target === 'gone-skill').known, false);
	assert.equal(rail.stepRow(opened, 0, 1), 1, 'arrows skip group headings');
});

test('if the filter hides a match or keeps a miss, then broken', () => {
	const skills = [
		row('build-a-set'),
		row('tidy-new-downloads', { description: 'Use when files arrive' })
	];
	const names = (f) =>
		rail
			.railRows(skills, f, new Set())
			.filter((r) => r.kind === 'skill')
			.map((r) => r.skill.name);
	assert.deepEqual(names('tidy'), ['tidy-new-downloads']);
	assert.deepEqual(names('ARRIVE'), ['tidy-new-downloads']);
	assert.deepEqual(names(''), ['build-a-set', 'tidy-new-downloads']);
});

//----- where it opens

function openDeps(over) {
	const log = [];
	return {
		log,
		deps: {
			pathname: () => '/',
			anyDeckPlaying: () => false,
			openShellWindow: null,
			openPopup: () => null,
			announce: (n) => log.push(['announce', n]),
			showSheet: (n) => log.push(['sheet', n]),
			refuse: (m) => log.push(['refuse', m]),
			...over
		}
	};
}

test('if the sheet covers Gig or Practice while a deck plays, then broken', async () => {
	opener.forgetSkillsPopup();
	for (const path of ['/performance', '/performance/']) {
		const { log, deps } = openDeps({ pathname: () => path, anyDeckPlaying: () => true });
		assert.equal(await opener.openSkillsEditor('a', deps), 'refused');
		assert.deepEqual(log, [['refuse', opener.SHEET_REFUSED_MESSAGE]]);
	}
	const idle = openDeps({ pathname: () => '/performance', anyDeckPlaying: () => false });
	assert.equal(await opener.openSkillsEditor('a', idle.deps), 'sheet');
	const library = openDeps({ pathname: () => '/', anyDeckPlaying: () => true });
	assert.equal(
		await opener.openSkillsEditor('a', library.deps),
		'sheet',
		'Library while playing is fine'
	);
});

test('if a skills-open event loses the skill it names, then OJ opens the wrong skill: broken', () => {
	const ev = (detail) => ({ detail });
	assert.equal(opener.SKILLS_OPEN_EVENT, 'opendj:skills-open');
	assert.equal(opener.skillFromOpenEvent(ev({ skill: 'build-a-set' })), 'build-a-set');
	assert.equal(opener.skillFromOpenEvent(ev({ skill: null })), null);
	assert.equal(opener.skillFromOpenEvent(ev({})), null);
	assert.equal(opener.skillFromOpenEvent(ev(undefined)), null);
});

test('if the pop-out is not tried first, or a second open opens another window, then broken', async () => {
	opener.forgetSkillsPopup();
	const hrefs = [];
	let focused = 0;
	const win = { closed: false, focus: () => (focused += 1) };
	const { log, deps } = openDeps({ openPopup: (href) => (hrefs.push(href), win) });
	assert.equal(await opener.openSkillsEditor('build a set', deps), 'popup');
	assert.deepEqual(hrefs, ['/oj/skills?name=build%20a%20set']);
	assert.equal(await opener.openSkillsEditor('other', deps), 'popup');
	assert.equal(hrefs.length, 1, 'second open reuses the window');
	assert.equal(focused, 1);
	assert.deepEqual(log, [['announce', 'other']]);
	opener.forgetSkillsPopup();
});

//----- size and place

const VIEW = { width: 1470, height: 920 };

test('if the sheet does not start 80 percent tall over the right 70 percent, then broken', () => {
	const r = rect.defaultSheetRect(VIEW);
	assert.equal(r.height, 736);
	assert.equal(r.width, 1029);
	assert.equal(r.x + r.width, VIEW.width);
	assert.equal(r.y, 92);
	assert.equal(rect.defaultWindowRect({ width: 1920, height: 1080 }).height, 864);
});

test('if a corner drag does not resize from that corner, or goes under the minimum or off screen, then broken', () => {
	const start = { x: 400, y: 100, width: 800, height: 600 };
	assert.deepEqual(rect.dragRect(start, 'se', 50, 40, VIEW), {
		x: 400,
		y: 100,
		width: 850,
		height: 640
	});
	assert.deepEqual(rect.dragRect(start, 'nw', -30, -20, VIEW), {
		x: 370,
		y: 80,
		width: 830,
		height: 620
	});
	assert.deepEqual(rect.dragRect(start, 'w', 600, 0, VIEW), {
		x: 680,
		y: 100,
		width: 520,
		height: 600
	});
	assert.equal(rect.dragRect(start, 'e', 5000, 0, VIEW).width, VIEW.width - 400);
	assert.equal(rect.dragRect(start, 'n', 0, -500, VIEW).y, 0);
	assert.deepEqual(rect.dragRect(start, 'move', 2000, 2000, VIEW), {
		x: 670,
		y: 320,
		width: 800,
		height: 600
	});
});

test('if a remembered rect does not read back, or a broken one is used, then reopen loses the size: broken', () => {
	const r = { x: 10, y: 20, width: 900, height: 700 };
	assert.deepEqual(rect.parseRect(JSON.stringify(r)), r);
	assert.equal(rect.parseRect('{"x":1}'), null);
	assert.equal(rect.parseRect('nope'), null);
	assert.equal(rect.parseRect(null), null);
	assert.deepEqual(rect.clampRect({ x: 5000, y: -50, width: 900, height: 700 }, VIEW), {
		x: 570,
		y: 0,
		width: 900,
		height: 700
	});
	assert.equal(rect.windowFeatures(r), 'popup,width=900,height=700,left=10,top=20');
});

test('if a pending skill survives being read, or is lost before the new window reads it, then broken', () => {
	const map = new Map();
	const store = {
		getItem: (k) => map.get(k) ?? null,
		setItem: (k, v) => map.set(k, v),
		removeItem: (k) => map.delete(k)
	};
	opener.rememberPendingSkill('build-a-set', store);
	assert.equal(opener.takePendingSkill(store), 'build-a-set');
	assert.equal(opener.takePendingSkill(store), null);
});
