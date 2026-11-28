// requirement: MIXUX-16945
// The actual connection and client run against a transport double. No audio engine is simulated as evidence.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/rust-mode-entry.ts');
});

async function connectionRig(run) {
	const prior = { fetch: globalThis.fetch, WebSocket: globalThis.WebSocket };
	const sockets = [];
	m.releaseRustEngineConnection();
	m.uiPrefs.eq_voicing = 'current';
	globalThis.fetch = async () => ({
		ok: true,
		status: 200,
		json: async () => ({
			state: 'running',
			ws_url: 'ws://127.0.0.1:9',
			token: 'test',
			protocol: 1,
			generation: 1
		})
	});
	globalThis.WebSocket = class {
		sent = [];
		closed = false;
		constructor() {
			sockets.push(this);
			setImmediate(() => this.message({ type: 'hello', protocol: 1, not_built: [] }));
		}
		message(body) {
			this.onmessage({ data: JSON.stringify(body) });
		}
		send(data) {
			const message = JSON.parse(data);
			this.sent.push(message);
			if (message.cmd.type !== 'eq_voicing') this.ack(message);
		}
		ack(message, ok = true) {
			this.message({
				type: 'result',
				id: message.id,
				ok,
				...(ok ? {} : { error: { code: 'invalid', message: 'refused EQ' } })
			});
		}
		close() {
			this.closed = true;
		}
	};
	const until = async (predicate) => {
		for (let n = 0; n < 100; n += 1) {
			if (predicate()) return;
			await new Promise((resolve) => setImmediate(resolve));
		}
		assert.fail('the connection never reached the expected transport boundary');
	};
	const eqMessages = () => sockets[0]?.sent.filter((item) => item.cmd.type === 'eq_voicing') ?? [];
	try {
		await run({ sockets, until, eqMessages });
	} finally {
		m.releaseRustEngineConnection();
		m.uiPrefs.eq_voicing = 'current';
		Object.assign(globalThis, prior);
	}
}

test('a voicing changed during connection is synchronized before the connection is published', async () => {
	await connectionRig(async ({ sockets, until, eqMessages }) => {
		const connection = m.connectRustEngine();
		await until(() => eqMessages().length === 1);
		m.setEqVoicing('djm');
		sockets[0].ack(eqMessages()[0]);
		await until(() => eqMessages().length === 2);
		assert.equal(m.link.client, null, 'no client published with the old corners');
		assert.equal(eqMessages()[1].cmd.set, 'djm');
		sockets[0].ack(eqMessages()[1]);
		await connection;
		m.setEqVoicing('current');
		assert.equal(eqMessages()[2].cmd.set, 'current', 'later settings use the live forwarder');
		sockets[0].ack(eqMessages()[2]);
	});
});

test('a released connection cannot publish after its EQ acknowledgement', async () => {
	await connectionRig(async ({ sockets, until, eqMessages }) => {
		const connection = m.connectRustEngine();
		const rejected = assert.rejects(connection, /released before it finished/);
		await until(() => eqMessages().length === 1);
		m.releaseRustEngineConnection();
		sockets[0].ack(eqMessages()[0]);
		await rejected;
		assert.equal(m.link.client, null);
		assert.equal(sockets[0].closed, true);
	});
});

test('an initial EQ refusal closes the pending socket and fails the connection', async () => {
	await connectionRig(async ({ sockets, until, eqMessages }) => {
		const connection = m.connectRustEngine();
		const rejected = assert.rejects(connection, /refused EQ/);
		await until(() => eqMessages().length === 1);
		sockets[0].ack(eqMessages()[0], false);
		await rejected;
		assert.equal(m.link.client, null);
		assert.equal(sockets[0].closed, true);
	});
});
