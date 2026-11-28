// requirement: LINK-29
// requirement: LINK-30
// requirement: LINK-31
// requirement: LINK-105
// requirement: LINK-106
// [if] Link is not joined or no peer URL is set [then] the shout button is hidden
// [if] several incoming shouts are open [then] at most two bubbles show, newest first, with the rest counted
// [if] an incoming shout is answered [then] its bubble closes
// [if] the sender's newest shout is answered [then] the small bubble names the peer and the reply
// [if] a track shout arrives [then] the line shows title, artist, Camelot key and BPM, and the title explains the numbers
// [if] the peer did not answer the last poll [then] the problem is named, never hidden
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';
import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** A source file with its line wraps folded away. The checks below match statements and markup as
 * written; the formatter wraps long lines at main's print width, which is not a behaviour change. */
const readSource = (path, encoding) =>
	String(readFileSync(path, encoding))
		.replace(/\s*\n\s*/g, ' ')
		.replace(/\(\s+/g, '(')
		.replace(/\s+\)/g, ')');

let bs;

before(async () => {
	bs = await loadTypeScriptModule('src/lib/rb/link/b2b-shout.ts');
});

function shout(id, at, extra = {}) {
	return {
		id,
		seq: at,
		at_ms: at,
		from: 'peter',
		preset_id: 'sick',
		text: `shout ${id}`,
		track: null,
		reply: null,
		open: true,
		...extra
	};
}

function feed(overrides = {}) {
	return {
		machine: 'maintainer',
		peer_machine: 'peter',
		presets: [],
		incoming: [],
		outgoing: [],
		peer: { url: 'http://127.0.0.1:17711', reachable: true, code: null, message: null },
		...overrides
	};
}

describe('shout button visibility', () => {
	test('needs Link joined AND a peer URL', () => {
		assert.equal(bs.shoutButtonVisible(true, feed()), true);
		assert.equal(bs.shoutButtonVisible(false, feed()), false);
		assert.equal(bs.shoutButtonVisible(true, null), false);
		assert.equal(
			bs.shoutButtonVisible(
				true,
				feed({ peer: { url: null, reachable: false, code: 'no_peer_url', message: 'x' } })
			),
			false
		);
	});
});

describe('incoming bubbles', () => {
	test('newest first, capped, rest counted, answered ones closed', () => {
		const f = feed({
			incoming: [
				shout('a', 1),
				shout('b', 2, { open: false, reply: 'up' }),
				shout('c', 3),
				shout('d', 4)
			]
		});
		assert.deepEqual(
			bs.openIncoming(f).map((s) => s.id),
			['d', 'c']
		);
		assert.equal(bs.hiddenIncomingCount(f), 1);
		assert.deepEqual(
			bs.openIncoming(feed()).map((s) => s.id),
			[]
		);
		assert.equal(bs.hiddenIncomingCount(null), 0);
	});
});

describe('outgoing bubble', () => {
	test('newest open shout, waiting then answered', () => {
		const waiting = shout('o1', 5, { from: 'maintainer' });
		const closed = shout('o0', 4, { from: 'maintainer', open: false, reply: 'down' });
		const f = feed({ outgoing: [closed, waiting] });
		assert.equal(bs.latestOpenOutgoing(f).id, 'o1');
		assert.equal(
			bs.outgoingStatus(waiting, 'peter'),
			'Sent "shout o1", waiting for peter to answer'
		);
		// LINK-105: the reply is quoted so it reads as the other DJ's words; a dismiss is not words.
		assert.equal(bs.outgoingStatus({ ...waiting, reply: 'wait' }, 'peter'), 'peter: "1 sec"');
		assert.equal(bs.outgoingStatus({ ...waiting, reply: 'up' }, null), 'the other laptop: "yes"');
		assert.equal(bs.outgoingStatus({ ...waiting, reply: 'dismiss' }, 'peter'), 'seen by peter');
		// Design audit item 15: text replies, no icons.
		assert.deepEqual(
			bs.SHOUT_REPLY_BUTTONS.map((b) => [b.reply, b.label]),
			[
				['up', 'YES'],
				['wait', '1 SEC'],
				['down', 'NO']
			]
		);
		assert.ok(bs.SHOUT_REPLY_BUTTONS.every((b) => !('icon' in b)));
		assert.equal(bs.SHOUT_REPLY_LABEL.dismiss, 'SEEN');
		assert.equal(bs.latestOpenOutgoing(feed({ outgoing: [closed] })), null);
	});
});

describe('track line', () => {
	test('shows the real fields and explains the numbers', () => {
		const track = {
			stable_id: 's',
			title: 'Song',
			artist: 'Artist',
			key: 'Am',
			key_camelot: '8A',
			key_musical: 'Am',
			bpm: 124,
			source: 'selected'
		};
		assert.equal(bs.trackLine(track), 'Song - Artist | 8A | 124.0 BPM');
		assert.match(bs.trackTitle(track), /8A Camelot/);
		assert.match(bs.trackTitle(track), /124\.0 BPM/);
		const bare = {
			...track,
			title: null,
			artist: null,
			key_camelot: null,
			key_musical: null,
			key: null,
			bpm: null
		};
		assert.equal(bs.trackLine(bare), '(untitled)');
		assert.match(bs.trackTitle(bare), /key unknown; BPM unknown/);
	});
});

describe('peer problem and history', () => {
	test('names the problem and merges history newest first', () => {
		assert.equal(bs.peerProblem(feed()), null);
		assert.equal(bs.peerProblem(null), 'not polled yet');
		assert.equal(
			bs.peerProblem(
				feed({
					peer: {
						url: 'u',
						reachable: false,
						code: 'peer_unreachable',
						message: 'Peer u is unreachable'
					}
				})
			),
			'Peer u is unreachable'
		);
		const f = feed({ incoming: [shout('i', 10)], outgoing: [shout('o', 20, { from: 'maintainer' })] });
		assert.deepEqual(
			bs.shoutHistory(f).map((s) => [s.id, s.direction]),
			[
				['o', 'out'],
				['i', 'in']
			]
		);
		assert.equal(bs.ageLabel(0, 12_000), '12s ago');
		assert.equal(bs.ageLabel(0, 180_000), '3m ago');
	});
});

describe('mount and placement', () => {
	// LINK-106: DEMO, YOUR TURN and SHOUT sit inside the purple LINK section, in that order.
	test('the shout button mounts inside the LINK section, after DEMO and the turn button', () => {
		const topbar = readSource('src/lib/components/rb/TopBar.svelte', 'utf8');
		assert.doesNotMatch(
			topbar,
			/B2bShoutButton/,
			'the top bar no longer mounts SHOUT outside the LINK section'
		);
		const status = readSource('src/lib/components/rb/link/LinkTopBarStatus.svelte', 'utf8');
		const demo = status.indexOf('data-testid="link-topbar-demo"');
		const turn = status.indexOf('<LinkTurnButton {send} />');
		const shoutAt = status.indexOf('<B2bShoutButton />');
		assert.ok(
			demo > 0 && turn > demo && shoutAt > turn,
			`order DEMO ${demo} < TURN ${turn} < SHOUT ${shoutAt}`
		);
		const live = readSource('src/lib/components/rb/link/LinkTopBarButton.svelte', 'utf8');
		const open = live.indexOf('<span class="link-section"');
		const statusAt = live.indexOf('<LinkStatus {send} />');
		const close = live.indexOf('</span>', statusAt);
		assert.ok(
			open > 0 &&
				live.indexOf('class="rb-lit-button link-btn live"') > open &&
				statusAt > open &&
				statusAt < close,
			'LINK button and status inside .link-section'
		);
		assert.match(
			live,
			/\.link-section\.joined \{[^}]*border-left-color: var\(--rb-link\);[^}]*border-right-color: var\(--rb-link\);/
		);
	});
	test('bubbles are portaled out of the clipping top bar and pinned under the button', () => {
		const component = readSource('src/lib/components/rb/link/B2bShoutButton.svelte', 'utf8');
		assert.match(component, /\.shout-pop \{[^}]*position: fixed;/);
		assert.match(component, /y: rect\.bottom \+ 8/);
		assert.equal(
			(component.match(/use:portal style="left: \{anchor\.x\}px; top: \{anchor\.y\}px"/g) ?? [])
				.length,
			3
		);
		assert.doesNotMatch(
			component,
			/audio|previewCue/i,
			'LISTEN is not shipped: no audio path from the shout bubbles'
		);
	});
});

describe('LINK-34 pending shout stays off the screen', () => {
	test('if a sent shout is unanswered then no bubble shows, only the pending dot', () => {
		const waiting = shout('o1', 5, { from: 'maintainer' });
		assert.equal(bs.outgoingBubbleVisible(waiting), false);
		assert.equal(bs.outgoingPending(waiting), true);
	});
	test('if the answer arrives then the bubble shows and the dot goes', () => {
		const answered = shout('o1', 5, { from: 'maintainer', reply: 'up' });
		assert.equal(bs.outgoingBubbleVisible(answered), true);
		assert.equal(bs.outgoingPending(answered), false);
	});
	test('if nothing is outgoing then neither bubble nor dot', () => {
		assert.equal(bs.outgoingBubbleVisible(null), false);
		assert.equal(bs.outgoingPending(null), false);
	});
});

describe('LINK-34 never a raw hostname in copy', () => {
	test('if the peer name is a hostname then it reads "the other laptop"', () => {
		for (const raw of [
			'STEVE-SILVER-PRO.LOCAL',
			'Steve-Silver-Pro',
			'Peters-MacBook-Pro-2.local',
			'Peters-MacBook-Pro-2',
			'silver.local',
			'box.example-tailnet.ts.net',
			'maintainer-Mac-mini',
			'',
			'  ',
			null
		]) {
			assert.equal(bs.peerDisplayName(raw), 'the other laptop', String(raw));
		}
	});
	test('if the operator set a label then that label is kept (control: the rule is not "always fallback")', () => {
		for (const raw of ['Peter', 'peter', 'the maintainer B2B', 'Deck-Left']) {
			assert.equal(bs.peerDisplayName(raw), raw.trim());
		}
	});
	test('if the waiting status is built from a hostname then the hostname is absent from it', () => {
		const status = bs.outgoingStatus(shout('o', 1), 'Peters-MacBook-Pro-2.local');
		assert.doesNotMatch(status, /MacBook|\.local/);
		assert.match(status, /the other laptop/);
	});
});
