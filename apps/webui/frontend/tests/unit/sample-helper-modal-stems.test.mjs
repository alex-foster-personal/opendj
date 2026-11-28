// requirement: STEM-16757
/** Mounted coverage for materialize-first selection, real ready playback, and Original restoration. */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { bundlePerformanceModalsClient } from './mount-svelte-client.mjs';
import { installQualityBadgeDom } from './quality-badge-client-harness.mjs';

let client;
let teardownDom;
const listeners = [];

function extendDom() {
	const proto = globalThis.Element.prototype;
	proto.matches = function (selector) {
		return selector.split(',').some((part) => {
			const trimmed = part.trim();
			if (trimmed === '*') return true;
			const tag = trimmed.match(/^[a-z][\w-]*/i);
			if (tag && this.tagName.toLowerCase() !== tag[0].toLowerCase()) return false;
			const attrs = [...trimmed.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)];
			if (
				attrs.some(
					(match) => this.getAttribute(match[1]) !== (match[2] ?? this.getAttribute(match[1]))
				)
			)
				return false;
			const classes = [...trimmed.matchAll(/\.([\w-]+)/g)].map((match) => match[1]);
			return classes.every((name) => this.classList.contains(name));
		});
	};
	proto.closest = function (selector) {
		for (let node = this; node; node = node.parentElement) if (node.matches(selector)) return node;
		return null;
	};
	proto.focus = function () {
		this.ownerDocument.activeElement = this;
	};
	proto.getClientRects = () => [];
	proto.pause = () => {};
	proto.load = () => {};
	Object.defineProperty(proto, 'options', {
		configurable: true,
		get() {
			return this.childNodes.filter((node) => node.tagName?.toLowerCase() === 'option');
		}
	});
	Object.defineProperty(proto, 'tabIndex', {
		configurable: true,
		get() {
			return this.hasAttribute('tabindex') ? Number(this.getAttribute('tabindex')) : 0;
		}
	});
	globalThis.addEventListener = (type, fn, options) =>
		listeners.push({ type, fn, capture: options === true || options?.capture === true });
	globalThis.removeEventListener = (type, fn, options) => {
		const capture = options === true || options?.capture === true;
		const index = listeners.findIndex(
			(item) => item.type === type && item.fn === fn && item.capture === capture
		);
		if (index >= 0) listeners.splice(index, 1);
	};
	globalThis.MutationObserver = class {
		observe() {}
		disconnect() {}
	};
}

function fire(target, type, init = {}) {
	const event = {
		type,
		target,
		...init,
		defaultPrevented: false,
		cancelBubble: false,
		preventDefault() {
			this.defaultPrevented = true;
		},
		stopPropagation() {
			this.cancelBubble = true;
		},
		composedPath() {
			const path = [];
			for (let node = target; node; node = node.parentNode) path.push(node);
			return [...path, globalThis];
		}
	};
	event.currentTarget = target;
	for (const listener of listeners.filter((item) => item.type === type && item.capture))
		listener.fn(event);
	if (!event.cancelBubble) target.dispatchEvent(event);
	for (const listener of listeners.filter((item) => item.type === type && !item.capture))
		listener.fn(event);
	return event;
}

async function settle() {
	for (let index = 0; index < 8; index += 1) {
		await new Promise((resolve) => setTimeout(resolve, 0));
		client.flushSync();
	}
}

before(async () => {
	teardownDom = installQualityBadgeDom();
	extendDom();
	client = await bundlePerformanceModalsClient();
});

after(() => {
	delete globalThis.addEventListener;
	delete globalThis.removeEventListener;
	delete globalThis.MutationObserver;
	teardownDom?.();
});

test('materializes a staged file, prepares a real ready part, and restores Original', async (t) => {
	/** [if] a staged sample resolves to a ready bundle part [then] it plays that part and Original restores the source preview, [else stop]. */
	const calls = [];
	globalThis.__sampleHelperModalStubs = {
		pushToast: (...args) => calls.push(`toast:${args.join('|')}`),
		downloadSampleFromUrl: async () => {
			calls.push('download');
			return {
				batch: 'batch-1',
				dest_dir: 'ingest',
				video_id: 'video-1',
				source_url: 'https://video.example.test/1',
				preview_url: '/api/v1/sample-helper/preview?batch=batch-1&filename=sample.wav',
				results: [
					{
						filename: 'sample.wav',
						staged_path: 'staged/sample.wav',
						skipped_duplicate: false,
						verdict: 'new',
						duplicate_of: null,
						duration_s: 1,
						fingerprint_method: 'duration',
						unchecked_library_tracks: []
					}
				]
			};
		},
		materializeIngestBatch: async () => {
			calls.push('materialize');
			return {
				batch: 'batch-1',
				tracks: [{ relative_path: 'sample.wav', stable_id: 'stable-1', inserted: true }]
			};
		},
		startIngestRefresh: async () => {
			calls.push('refresh');
		},
		requestSampleStem: async (_stableId, part) => {
			calls.push('stem');
			return {
				status: 'ready',
				stable_id: 'stable-1',
				part,
				preview_url: `/api/v1/tracks/stable-1/stems/${part}`
			};
		}
	};
	t.after(() => delete globalThis.__sampleHelperModalStubs);

	const opener = document.createElement('button');
	const host = document.createElement('div');
	document.body.appendChild(opener);
	document.body.appendChild(host);
	opener.focus();
	const instance = client.mount(client.SampleHelperModal, { target: host, props: { open: true } });
	t.after(() => {
		client.unmount(instance);
		opener.remove();
		host.remove();
	});
	await settle();

	const input = host.querySelector('[data-testid="sample-helper-url"]');
	input.value = 'https://youtu.be/video-1';
	fire(input, 'input');
	fire(host.querySelector('[data-testid="sample-helper-download"]'), 'click');
	await settle();
	await new Promise((resolve) => setTimeout(resolve, 100));
	client.flushSync();

	const picker = host.querySelectorAll('select')[0];
	assert.ok(picker, `modal after download: ${host.textContent}; calls=${calls.join(',')}`);
	picker.value = 'drums';
	fire(picker, 'change');
	fire(picker, 'input');
	await settle();
	const prepare = host.querySelector('[data-testid="sample-helper-prepare-stem"]');
	assert.ok(prepare, `modal after part choice: ${host.textContent}`);
	fire(prepare, 'click');
	await settle();
	assert.equal(
		host.querySelector('[data-testid="sample-helper-preview"]').getAttribute('src'),
		'/api/v1/tracks/stable-1/stems/drums'
	);

	picker.value = 'original';
	fire(picker, 'change');
	await settle();
	assert.equal(
		host.querySelector('[data-testid="sample-helper-preview"]').getAttribute('src'),
		'/api/v1/sample-helper/preview?batch=batch-1&filename=sample.wav'
	);
});
