// requirement: LINK-10
// requirement: LINK-11
// requirement: LINK-100
// requirement: B2BBOOTH-38
// [if] the Link session tempo moves and there are peers [then] the master deck follows with a tempo command
// [if] the DJ moves the master tempo, or nobody else is in the session [then] this machine proposes its tempo
// [if] session and master already agree [then] nothing is sent
// [if] a lead or follow has not landed yet [then] the half-landed reading is not read as a move (no flip-flop)
// [if] link.tempo_sync is off or unread [then] link_tempo is refused with the reason and nothing is called
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { after, before, beforeEach, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let link;
let linkLive;
let flags;
let player;
let ipc;
let linkSessionStore;

const BASE = 'http://127.0.0.1:9';

before(async () => {
	({ link, linkLive, flags, player, ipc, linkSessionStore } = await loadTypeScriptModule(
		'tests/unit/fixtures/link-tempo-entry.ts',
		{
			viteApiBase: BASE
		}
	));
});

after(() => linkLive._resetLinkTempoForTests());

describe('who follows whom', () => {
	const step = (o) =>
		link.decideLinkStep({ previousSessionBpm: null, previousMasterBpm: null, peers: 1, ...o });

	test('joining a session with peers follows it; alone, this machine leads', () => {
		assert.deepEqual(step({ sessionBpm: 128, masterBpm: 124 }), { kind: 'follow', bpm: 128 });
		assert.deepEqual(step({ sessionBpm: 120, masterBpm: 124, peers: 0 }), {
			kind: 'lead',
			bpm: 124
		});
	});

	test('a session change wins; a DJ tempo move with the session still leads', () => {
		assert.deepEqual(
			step({ sessionBpm: 130, previousSessionBpm: 128, masterBpm: 128, previousMasterBpm: 128 }),
			{
				kind: 'follow',
				bpm: 130
			}
		);
		assert.deepEqual(
			step({ sessionBpm: 128, previousSessionBpm: 128, masterBpm: 126, previousMasterBpm: 128 }),
			{
				kind: 'lead',
				bpm: 126
			}
		);
	});

	test('agreement inside the tolerance, or no master, sends nothing', () => {
		assert.deepEqual(step({ sessionBpm: 128.01, masterBpm: 128 }), { kind: 'idle' });
		assert.deepEqual(step({ sessionBpm: 128, masterBpm: null }), { kind: 'idle' });
		// Control: just outside the tolerance is not idle.
		assert.equal(step({ sessionBpm: 128.05, masterBpm: 128 }).kind, 'follow');
	});

	test('the follow ratio scales the grid tempo, not the current one', () => {
		assert.equal(link.followRatio(128, 126, 1.05), 128 / 120);
		assert.throws(() => link.followRatio(128, 0, 1), RangeError);
	});

	test('the dispatcher validates link_tempo', () => {
		assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'link_tempo', enabled: true }), {
			type: 'link_tempo',
			enabled: true
		});
		assert.throws(() => ipc.parsePerformanceCommandForTest({ type: 'link_tempo' }), TypeError);
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'link_tempo', enabled: true, bpm: 1 }),
			TypeError
		);
		// LINK-20: the B2B panel's JOIN/LEAVE twin.
		assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'link_session', enabled: false }), {
			type: 'link_session',
			enabled: false
		});
		assert.throws(() => ipc.parsePerformanceCommandForTest({ type: 'link_session' }), TypeError);
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'link_session', enabled: 'yes' }),
			TypeError
		);
	});
});

describe('live poller', () => {
	let calls;
	let session;
	let dispatched;

	function routed(flagOn) {
		return async (request) => {
			const url = new URL(request.url);
			const body = request.method === 'POST' ? await request.json().catch(() => null) : null;
			calls.push([request.method, url.pathname, body]);
			const json = (value, status = 200) =>
				new Response(JSON.stringify(value), {
					status,
					headers: { 'content-type': 'application/json' }
				});
			if (url.pathname === '/api/v1/flags') {
				return json({
					flags: [
						{
							flag_id: 'link.tempo_sync',
							enabled: flagOn,
							default: false,
							overridden: flagOn,
							owner: 'maintainer',
							note: '',
							retire_by: '2027-03-01',
							sandbox_gated: false
						}
					],
					build_profile: 'full',
					sandboxed: false
				});
			}
			const status = () => ({
				enabled: session.engineEnabled ?? true,
				connected: true,
				peers: session.peers,
				bpm: session.bpm,
				beat: 1,
				carabiner: '127.0.0.1:17000',
				error: null
			});
			// LINK-100: the B2B session the engine watch re-attaches reads the clock and pings it.
			if (url.pathname === '/api/v1/link/clock/ping')
				return json({ link_now_us: Math.round(performance.now() * 1000) });
			if (url.pathname === '/api/v1/link/clock') {
				const now = Math.round(performance.now() * 1000);
				return json({
					...status(),
					quantum: 4,
					link_now_us: now,
					start_us: 0,
					phase: 0,
					playing: null,
					role: session.role ?? 'following'
				});
			}
			if (url.pathname === '/api/v1/link' && request.method === 'POST') return json(status());
			if (url.pathname === '/api/v1/link') {
				// Carabiner reports a proposal a few polls late.
				if (session.pending && --session.pending.polls <= 0) {
					session.bpm = session.pending.bpm;
					session.pending = null;
				}
				return json(status());
			}
			if (url.pathname === '/api/v1/link/tempo') {
				if (session.lagPolls) {
					session.pending = { bpm: body.bpm, polls: session.lagPolls };
					return json(status());
				}
				session.bpm = body.bpm;
				return json(status());
			}
			return json({ detail: 'unrouted' }, 404);
		};
	}

	beforeEach(() => {
		linkLive._resetLinkTempoForTests();
		flags.buildFlags._resetForTests();
		calls = [];
		dispatched = [];
		session = { peers: 1, bpm: 128 };
		linkLive.installLinkTempoDispatch(async (command) => {
			dispatched.push(command);
		});
		for (const deck of [1, 2, 3, 4])
			Object.assign(player.deckStates[deck], {
				is_master: false,
				stable_id: null,
				bpm: null,
				pitch: 1,
				anlz: null
			});
		Object.assign(player.deckStates[1], {
			is_master: true,
			stable_id: 's1',
			bpm: 120,
			pitch: 1.05,
			anlz: null
		});
	});

	test('flag off: refused with the reason, the link routes never called', async () => {
		globalThis.fetch = routed(false);
		await flags.buildFlags.load();
		await assert.rejects(linkLive.setLinkTempo(true), /link\.tempo_sync is off/);
		assert.equal(calls.filter(([, path]) => path.startsWith('/api/v1/link')).length, 0);
	});

	test('LINK-54: a LINK join made elsewhere (agent POST /api/v1/link) is adopted without posting; a leave stands down', async () => {
		globalThis.fetch = routed(true);
		await flags.buildFlags.load();
		session.engineEnabled = true;
		session.role = 'on_air';
		await linkLive.followEngineLink();
		assert.equal(linkLive.linkTempo.enabled, true);
		assert.equal(linkLive.linkTempo.peers, 1);
		assert.equal(
			calls.filter(([method, path]) => method === 'POST' && path === '/api/v1/link').length,
			0
		);
		// LINK-100: the engine is still joined (a page reload): the B2B session re-attaches with the
		// engine's role, the engine-only adoption gives way to it, and only clock reads and pings went out.
		assert.equal(linkSessionStore.enabled, true);
		assert.equal(linkSessionStore.role, 'on_air');
		assert.equal(linkSessionStore.engineLink, null);
		assert.deepEqual(
			calls.filter(([method, path]) => method === 'POST' && path !== '/api/v1/link/clock/ping'),
			[],
			'no engine writes'
		);
		assert.deepEqual(dispatched, [], 'the tempo-only poll stood down: the deck tempo did not move');
		session.engineEnabled = false;
		await linkLive._pollLinkForTests();
		assert.equal(linkLive.linkTempo.enabled, false);
		// Control: the next watch tick while off posts nothing and stays off.
		await linkLive.followEngineLink();
		assert.equal(linkLive.linkTempo.enabled, false);
		assert.equal(
			calls.filter(([method, path]) => method === 'POST' && path === '/api/v1/link').length,
			0
		);
		session.engineEnabled = undefined;
	});

	test('join with a peer at 128: the master deck (120 x 1.05 = 126) follows with ratio 128/120', async () => {
		globalThis.fetch = routed(true);
		await flags.buildFlags.load();
		const view = await linkLive.setLinkTempo(true);
		assert.equal(view.enabled, true);
		assert.equal(view.peers, 1);
		assert.deepEqual(dispatched, [{ type: 'tempo', deck: 1, ratio: 128 / 120 }]);
		assert.equal(linkLive.linkTempo.last_step, 'follow');
		await linkLive.setLinkTempo(false);
	});

	test('alone in the session: this machine proposes its own master tempo', async () => {
		globalThis.fetch = routed(true);
		await flags.buildFlags.load();
		session = { peers: 0, bpm: 120 };
		await linkLive.setLinkTempo(true);
		assert.deepEqual(dispatched, []);
		const lead = calls.find(([method, path]) => method === 'POST' && path === '/api/v1/link/tempo');
		assert.ok(lead, 'a tempo was proposed');
		assert.ok(Math.abs(lead[2].bpm - 126) < 1e-9);
		assert.equal(linkLive.linkTempo.last_step, 'lead');
		await linkLive.setLinkTempo(false);
	});

	test('a lead the session reports late is not followed back', async () => {
		globalThis.fetch = routed(true);
		await flags.buildFlags.load();
		session = { peers: 1, bpm: 126, lagPolls: 3 };
		await linkLive.setLinkTempo(true);
		// The DJ moves the master from 126 to 130.
		Object.assign(player.deckStates[1], { bpm: 130, pitch: 1 });
		await linkLive._pollLinkForTests();
		assert.equal(linkLive.linkTempo.last_step, 'lead');
		for (let i = 0; i < 4; i += 1) await linkLive._pollLinkForTests();
		assert.deepEqual(dispatched, [], 'the stale 126 never pulled the deck back');
		assert.equal(session.bpm, 130, 'the proposal landed');
		await linkLive._pollLinkForTests();
		assert.equal(linkLive.linkTempo.last_step, 'idle');
		await linkLive.setLinkTempo(false);
	});

	test('a follow that lands a hair off the target is not proposed back to the session', async () => {
		globalThis.fetch = routed(true);
		await flags.buildFlags.load();
		await linkLive.setLinkTempo(true);
		assert.equal(dispatched.length, 1, 'followed 128');
		// The deck lands at 127.9 (a pitch step), not 128.
		Object.assign(player.deckStates[1], { bpm: 127.9, pitch: 1 });
		for (let i = 0; i < 12; i += 1) await linkLive._pollLinkForTests();
		const leads = calls.filter(
			([method, path]) => method === 'POST' && path === '/api/v1/link/tempo'
		);
		assert.deepEqual(leads, [], 'the session was never pulled to 127.9');
		assert.equal(session.bpm, 128);
		await linkLive.setLinkTempo(false);
	});
});

test('the top bar gates LINK on the flag and drives it through the dispatcher', () => {
	const topBar = readFileSync(
		new URL('../../src/lib/components/rb/TopBar.svelte', import.meta.url),
		'utf8'
	);
	assert.match(
		topBar,
		/\{#if linkControl\}\{@render linkControl\(inertLink, \(open\) => \(linkPanelOpen = open\)\)\}\{:else\}/
	);
	const page = readFileSync(
		new URL('../../src/routes/performance/+page.svelte', import.meta.url),
		'utf8'
	);
	assert.match(
		page,
		/<LinkTopBarControl send=\{runPerformanceCommandFromUi\} \{inert\} \{onPanelOpen\} \/>/
	);
	assert.match(
		topBar,
		/class="link-btn rb-inert" aria-disabled="true" aria-label="LINK" title=\{reason\}/
	);
	const live = readFileSync(
		new URL('../../src/lib/components/rb/link/LinkTopBarControl.svelte', import.meta.url),
		'utf8'
	);
	const button = readFileSync(
		new URL('../../src/lib/components/rb/link/LinkTopBarButton.svelte', import.meta.url),
		'utf8'
	);
	// The live button loads only once the flag is on; its Link status comes from the
	// Link chunk (link-session-ui), which only the facade imports, dynamically.
	assert.match(live, /import\('\.\/LinkTopBarButton\.svelte'\)/);
	assert.doesNotMatch(live, /^\s*import LinkTopBarButton/m);
	const chunk = readFileSync(
		new URL('../../src/lib/rb/link/link-session-ui.ts', import.meta.url),
		'utf8'
	);
	const facade = readFileSync(
		new URL('../../src/lib/rb/link/link-session-lazy.ts', import.meta.url),
		'utf8'
	);
	assert.match(facade, /import\('\.\/link-session-ui'\)/);
	assert.doesNotMatch(facade, /^import [^;]*'\.\/link-session-ui'/m);
	for (const lazy of ['DeckLinkBadge', 'LinkTopBarStatus']) {
		assert.match(chunk, new RegExp(`export \\{ default as ${lazy} \\}`));
	}
	assert.doesNotMatch(button, /^\s*import LinkTopBarStatus/m);
	assert.match(button, /linkComponents\(\)\?\.LinkTopBarStatus/);
	// LINK-20: the live LINK button opens the B2B panel (loaded on first open);
	// the panel's JOIN/LEAVE sends link_session through the dispatcher (it joins
	// LINK if needed, then startLinkSession; LEAVE stops it and leaves LINK).
	assert.match(button, /import\('\.\/LinkB2bPanel\.svelte'\)/);
	assert.doesNotMatch(button, /^\s*import LinkB2bPanel/m);
	const panel = readFileSync(
		new URL('../../src/lib/components/rb/link/LinkB2bPanel.svelte', import.meta.url),
		'utf8'
	);
	// One-step JOIN (pair + join) and header LEAVE go through b2b-join.ts, which sends link_session.
	assert.match(panel, /leaveLink\(send\)/);
	const join = readFileSync(
		new URL('../../src/lib/components/rb/link/b2b-join.ts', import.meta.url),
		'utf8'
	);
	assert.match(join, /send\(\{ type: 'link_session', enabled: true \}\)/);
	assert.match(join, /send\(\{ type: 'link_session', enabled: false \}\)/);
	assert.doesNotMatch(
		panel,
		/type: 'link_tempo'/,
		'the B2B panel must not join tempo-only LINK alone (LINK-11)'
	);
	assert.match(live, /LINK_DISABLED_REASON/);
});

// WP13: the B2B store loads only through the facade's dynamic import. A new static import of
// link-session.svelte anywhere else pulls the whole store back into the page's first paint.
test('only the Link chunk statically imports the B2B store (link-session.svelte)', () => {
	const src = new URL('../../src/', import.meta.url);
	const files = readdirSync(src, { recursive: true }).filter((f) => /\.(ts|svelte)$/.test(f));
	assert.ok(files.length > 100, `walked ${files.length} source files`);
	// A re-export (`export { x } from`) pulls the store in exactly like an import does.
	const staticImport =
		/^\s*(?:import|export) (?!type )[^;]*from ['"][^'"]*link-session\.svelte(?:\.(?:ts|js))?['"];/m;
	const importers = files
		.filter((f) => staticImport.test(readFileSync(new URL(f, src), 'utf8')))
		.map((f) => f.replaceAll('\\', '/'));
	assert.deepEqual(importers.sort(), ['lib/rb/link/link-session-ui.ts']);
	const laneImport = /^\s*import SyncLane from/m;
	const laneImporters = files.filter((f) => laneImport.test(readFileSync(new URL(f, src), 'utf8')));
	assert.deepEqual(
		laneImporters,
		[],
		'SyncLane is reached only through the Link chunk (link-session-ui)'
	);
	// Negative control: a type-only import is erased, so it does not count.
	assert.equal(
		staticImport.test("import type { LinkSessionEngine } from './link-session.svelte';"),
		false
	);
	assert.equal(staticImport.test("import { linkSession } from './link-session.svelte';"), true);
	assert.equal(
		staticImport.test("export { linkSession } from '$lib/rb/link/link-session.svelte';"),
		true
	);
});

// B2BBOOTH-31: the shared booth ships behind the same lazy boundary. The hotspots carry only the
// booth's additive seams (installPerformanceBoothGate, dispatchBoothAppliedCommand,
// installBoothBendTap); no module outside link/booth/ may statically import a booth module, or
// the booth (and through it the Link store) lands in the performance page's first paint.
test('B2BBOOTH-31: no module outside link/booth/ statically imports a booth module', () => {
	const src = new URL('../../src/', import.meta.url);
	const files = readdirSync(src, { recursive: true })
		.filter((f) => /\.(ts|svelte)$/.test(f))
		.map((f) => f.replaceAll('\\', '/'));
	assert.ok(files.length > 100, `walked ${files.length} source files`);
	const boothFiles = files.filter((f) => f.startsWith('lib/rb/link/booth/'));
	assert.ok(
		boothFiles.includes('lib/rb/link/booth/booth-mirror.svelte.ts'),
		'control: the walk sees the booth modules'
	);
	const staticBoothImport =
		/^\s*(?:import|export) (?!type )[^;]*from ['"][^'"]*\/booth\/booth[^'"]*['"];/m;
	const importers = files
		.filter((f) => !f.startsWith('lib/rb/link/booth/'))
		.filter((f) => staticBoothImport.test(readFileSync(new URL(f, src), 'utf8')));
	assert.deepEqual(importers, [], 'booth modules are reached only by a dynamic import()');
	// Controls: the pattern fires on a value import and a re-export, never on a type import or import().
	assert.equal(
		staticBoothImport.test(
			"import { installBoothMirror } from '$lib/rb/link/booth/booth-mirror.svelte';"
		),
		true
	);
	assert.equal(
		staticBoothImport.test("export { wireBooth } from './booth/booth-wire.svelte';"),
		true
	);
	assert.equal(
		staticBoothImport.test("import type { BoothOp } from './booth/booth-protocol';"),
		false
	);
	assert.equal(
		staticBoothImport.test("const wire = await import('./booth/booth-wire.svelte');"),
		false
	);
});

// B2BBOOTH-38: the Link store (inside the Link chunk) reaches the booth only by import(), only
// after its engine answered GET /booth (a 403 is the flag off and loads nothing), and stops it on
// LEAVE; the wire reaches the mirror only by import() as well.
test('B2BBOOTH-38: the booth loads from the Link store by import(), after the flag probe, and stops on LEAVE', () => {
	const store = readFileSync(
		new URL('../../src/lib/rb/link/link-session.svelte.ts', import.meta.url),
		'utf8'
	);
	const probe = store.indexOf('fetch(`${API_BASE}/api/v1/b2b/booth`');
	const flagOff = store.indexOf('if (response.status === 403) {');
	const load = store.indexOf("await import('./booth/booth-wire.svelte')");
	assert.ok(
		probe > 0 && flagOff > probe && load > flagOff,
		`probe ${probe} < 403 branch ${flagOff} < import ${load}`
	);
	// S6 (B2BBOOTH-50): the 403 branch records the engine's reason for the booth UI, then returns
	// before any booth module loads.
	const offBranch = store.slice(flagOff, store.indexOf('\n\t}\n', flagOff));
	assert.match(offBranch, /boothUi\.probe = \{ kind: 'off', reason \}/);
	assert.match(offBranch, /\n\t\treturn;$/);
	assert.doesNotMatch(offBranch, /import\(/);
	assert.match(
		store,
		/_startBoothWhenOn\(epoch\)\.catch\(/,
		'the start failure is logged, never swallowed'
	);
	assert.match(store, /export function stopLinkSession\(\): void \{\n\t_boothWire\?\.stop\(\);/);
	const wire = readFileSync(
		new URL('../../src/lib/rb/link/booth/booth-wire.svelte.ts', import.meta.url),
		'utf8'
	);
	assert.match(wire, /await import\('\.\/booth-mirror\.svelte'\)/);
	assert.doesNotMatch(
		wire,
		/^import (?!type )[^;]*'\.\/booth-mirror\.svelte'/m,
		'the wire imports the mirror only lazily (types apart)'
	);
});
