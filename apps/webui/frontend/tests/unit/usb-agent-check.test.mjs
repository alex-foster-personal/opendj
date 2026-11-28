import assert from 'node:assert/strict';
import { before, describe, it } from 'node:test';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const ENTRY = [
	"export { default as UsbAgentCheck } from '$lib/components/rb/UsbAgentCheck.svelte';",
	"export { usbAgentCheck, confirmUsbFixWarning } from '$lib/rb/usb-agent-check.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let agent;
let view;

before(async () => {
	agent = await loadTypeScriptModule('src/lib/rb/usb-agent-check.svelte.ts');
	view = await loadSvelteSsrModule(ENTRY);
});

/** Render the real component for one volume with the store in the given state. */
function renderCheck(state, { confirmed = false, volumeBusy = false } = {}) {
	view.usbAgentCheck.byVolume = state ? { v1: state } : {};
	view.usbAgentCheck.fixWarningConfirmed = confirmed ? { v1: true } : {};
	return view.render(view.UsbAgentCheck, { props: { volumeId: 'v1', volumeBusy } }).body;
}

/** The opening tag of the element carrying this data-testid, or undefined. */
function tagFor(html, testId) {
	return html.match(new RegExp(`<[^>]*data-testid="${testId}"[^>]*>`))?.[0];
}

const done = (fixAvailable = true) => ({
	state: 'done',
	report: { fix_available: fixAvailable, read_only: true, findings: [], summary: 's' }
});

describe('usb agentic check fix gate (#11168)', () => {
	it('keeps the fix disabled until the check is done, the warning confirmed and the stick idle', () => {
		const { fixControlEnabled } = agent;
		for (const state of [undefined, { state: 'idle' }, { state: 'running' }, { state: 'busy' }]) {
			assert.equal(fixControlEnabled(state, true, false), false);
		}
		assert.equal(fixControlEnabled(done(), false, false), false, 'warning not confirmed');
		assert.equal(fixControlEnabled(done(), true, true), false, 'export or eject holds the stick');
		assert.equal(fixControlEnabled(done(false), true, false), false, 'server says fix unavailable');
		assert.equal(fixControlEnabled(done(), true, false), true);
	});

	it('sends the confirmation phrase only from the fix call and never defaults the fix', () => {
		assert.equal(agent.USB_FIX_CONFIRMATION_PHRASE, 'yes i understand');
		assert.deepEqual(agent.usbAgentCheck.fixWarningConfirmed, {});

		const idle = renderCheck(undefined);
		assert.equal(tagFor(idle, 'usb-agent-report'), undefined, 'no report before a check');
		assert.equal(tagFor(idle, 'usb-agent-fix'), undefined);

		const unconfirmed = renderCheck(done());
		assert.ok(tagFor(unconfirmed, 'usb-agent-report'), 'done renders the report');
		assert.ok(tagFor(unconfirmed, 'usb-agent-fix-open'), 'the warning gate comes first');
		assert.equal(
			tagFor(unconfirmed, 'usb-agent-fix'),
			undefined,
			'no fix control before the warning'
		);
		assert.doesNotMatch(unconfirmed, /autofocus|type="submit"/);

		const ready = tagFor(renderCheck(done(), { confirmed: true }), 'usb-agent-fix');
		assert.ok(ready, 'confirmed warning shows the fix control');
		assert.doesNotMatch(ready, /\sdisabled/, 'enabled once confirmed and idle');

		const held = tagFor(
			renderCheck(done(), { confirmed: true, volumeBusy: true }),
			'usb-agent-fix'
		);
		assert.match(held, /\sdisabled/, 'export or eject holds the stick');
		assert.match(tagFor(renderCheck(done(false)), 'usb-agent-fix-open'), /\sdisabled/);
	});
});
