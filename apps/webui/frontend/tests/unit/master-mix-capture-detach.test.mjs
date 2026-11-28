import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** FT: the master tap detaches cleanly after its master bus was torn down. */

let helpers;

before(async () => {
	helpers = await loadTypeScriptModule('src/lib/sets/audio-disconnect.ts');
});

function invalidAccess() {
	const error = new Error(
		"Failed to execute 'disconnect' on 'AudioNode': the given destination is not connected."
	);
	error.name = 'InvalidAccessError';
	return error;
}

test('if detaching a tap whose destination was already disconnected throws, then broken', () => {
	const calls = [];
	const node = {
		disconnect(dest) {
			calls.push(dest);
			throw invalidAccess();
		}
	};
	assert.doesNotThrow(() => helpers.disconnectIfConnected(node, 'worklet'));
	assert.doesNotThrow(() => helpers.disconnectIfConnected(node));
	assert.deepEqual(calls, ['worklet', undefined]);
});

test('if a non InvalidAccessError from disconnect is swallowed, then broken', () => {
	const node = {
		disconnect() {
			throw new TypeError('boom');
		}
	};
	assert.throws(() => helpers.disconnectIfConnected(node, 'worklet'), TypeError);
});

test('if detachTap does not disconnect every node and clear the tap even after a throw, then broken', () => {
	const order = [];
	const tap = {
		node: {
			disconnect: () => {
				order.push('node');
				throw invalidAccess();
			}
		},
		worklet: { port: { onmessage: () => {} }, disconnect: () => order.push('worklet') },
		sink: { disconnect: () => order.push('sink') }
	};
	helpers.detachTap(tap);
	assert.deepEqual(order, ['node', 'worklet', 'sink']);
	assert.equal(tap.worklet.port.onmessage, null);

	const failing = {
		node: {
			disconnect: () => {
				throw new TypeError('boom');
			}
		},
		worklet: { port: { onmessage: null }, disconnect: () => order.push('worklet2') },
		sink: { disconnect: () => order.push('sink2') }
	};
	assert.throws(() => helpers.detachTap(failing), TypeError);
});
