// requirement: LINK-32
// requirement: LINK-33
// requirement: LINK-50
// requirement: LINK-52
// Fixtures are real GET /api/v1/link/transports answers from silver, Sat 10 Oct 2026
// (tailnet address scrubbed to <tailnet-ip>): the PEER row on the Thunderbolt cable while the
// only Link peer was heard on Wi-Fi, and the PEER row over Tailscale.
// [if] the peer channel is on the cable and Link peers are heard only on Wi-Fi [then] the cable row says "peer info", the Wi-Fi row says "Link peers here", [else stop]
// [if] the peer channel has a round trip [then] the row shows p50 and its title carries p90 and the sample count, [else stop]
// [if] the peer channel goes over Tailscale [then] the internet row carries the peer info badge and a warning line explains Link needs the LAN, [else stop]
// [if] Link's own path cannot be measured [then] a "Link path: unknown" line carries the reason, never a guess, [else stop]
// [if] the panel is dragged past an edge [then] it is clamped on screen with an 8 px margin
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let lv;

before(async () => {
	lv = await loadTypeScriptModule('src/lib/rb/link/link-panel-view.ts');
});

const fixture = (name) =>
	JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));
const CABLE = fixture('link-transports-silver-cable-peer.json');
const TAILSCALE = fixture('link-transports-silver-tailscale-peer.json');

describe('linkTransportRows', () => {
	test('cable peer channel and Wi-Fi Link peers are two separate answers', () => {
		const rows = lv.linkTransportRows(CABLE);
		const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
		assert.equal(byId.bridge.status, 'no Link peers + peer info');
		assert.equal(byId.bridge.channel.text, 'peer info');
		assert.equal(byId.bridge.tone, 'available');
		assert.equal(byId.wifi.status, 'Link peers here (1)');
		assert.equal(byId.wifi.tone, 'in-use');
		assert.equal(byId.wifi.channel, null);
		assert.equal(rows.filter((r) => r.channel !== null).length, 1);
	});

	test('the round trip is p50 with p90 and the sample count in the title', () => {
		const bridge = lv.linkTransportRows(CABLE).find((r) => r.id === 'bridge');
		const raw = CABLE.transports.find((t) => t.id === 'bridge');
		assert.ok(raw.rtt_samples >= 2, 'fixture holds a window, not one sample');
		assert.equal(bridge.rtt.text, `${raw.rtt_ms.toFixed(1)} ms`);
		assert.match(bridge.rtt.title, /median \(p50\)/);
		assert.match(
			bridge.rtt.title,
			new RegExp(
				`p90 ${raw.rtt_p90_ms.toFixed(2)} ms over the last ${raw.rtt_samples} TCP connects`
			)
		);
		assert.ok(lv.linkTransportRows(CABLE).filter((r) => r.rtt !== null).length === 1);
	});

	test('Tailscale: peer info on the internet row, Link cannot cross, and a warning line', () => {
		const internet = lv.linkTransportRows(TAILSCALE).find((r) => r.id === 'internet');
		assert.equal(internet.status, 'Link cannot cross + peer info');
		assert.equal(internet.tone, 'unavailable');
		assert.match(internet.title, /multicast/);
		const warnings = lv.linkTransportWarnings(TAILSCALE);
		assert.equal(warnings.length, 1);
		assert.match(warnings[0].text, /^Peer info goes over the internet/);
		assert.match(warnings[0].title, /Tailscale/);
	});

	test('warnings sort warn before info', () => {
		const answer = {
			...TAILSCALE,
			warnings: [
				TAILSCALE.warnings[0],
				{ code: 'link_alone', severity: 'warn', text: 'w', title: 't' }
			]
		};
		assert.deepEqual(
			lv.linkTransportWarnings(answer).map((w) => w.severity),
			['warn', 'info']
		);
	});

	test('unknown stays unknown and says why', () => {
		assert.equal(lv.linkTransportUnknownLine(CABLE), null);
		const unmeasured = {
			...CABLE,
			link_reach: {
				state: 'unknown',
				reason: "Link's path cannot be measured: could not listen on UDP 20808."
			},
			transports: CABLE.transports.map((t) => ({ ...t, link: 'unknown', link_nodes: null }))
		};
		const line = lv.linkTransportUnknownLine(unmeasured);
		assert.equal(line.text, 'Link path: unknown');
		assert.match(line.title, /cannot be measured/);
		assert.ok(
			lv
				.linkTransportRows(unmeasured)
				.every((r) => r.status.startsWith('Link: unknown') || r.status === 'not available')
		);
	});
});

describe('dragPanelPosition', () => {
	const vp = { width: 1280, height: 800 };
	const size = { width: 266, height: 420 };
	test('follows the pointer inside the viewport', () => {
		assert.deepEqual(lv.dragPanelPosition({ x: 100, y: 40 }, { dx: 200.4, dy: 100 }, size, vp), {
			x: 300,
			y: 140
		});
	});
	test('clamps at every edge with the margin', () => {
		assert.deepEqual(lv.dragPanelPosition({ x: 100, y: 40 }, { dx: -500, dy: -500 }, size, vp), {
			x: 8,
			y: 8
		});
		assert.deepEqual(lv.dragPanelPosition({ x: 100, y: 40 }, { dx: 5000, dy: 5000 }, size, vp), {
			x: 1280 - 266 - 8,
			y: 800 - 420 - 8
		});
	});
	test('a panel taller than the viewport pins its top-left on screen', () => {
		assert.deepEqual(
			lv.dragPanelPosition({ x: 0, y: 0 }, { dx: 50, dy: 50 }, { width: 266, height: 900 }, vp),
			{ x: 50, y: 8 }
		);
	});
});
