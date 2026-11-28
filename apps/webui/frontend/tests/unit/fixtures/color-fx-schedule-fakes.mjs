// Shared Web Audio fakes for color FX schedule/placement unit tests.
// Nodes keep context non-enumerable so node:assert does not walk the fake graph.

export class FakeParam {
	constructor(value = 0) {
		this.value = value;
		this.events = [];
	}
	cancelScheduledValues(t) {
		this.events = this.events.filter((e) => e[2] < t);
	}
	setValueAtTime(v, t) {
		this.events.push(['set', v, t]);
	}
	setTargetAtTime(v, t, tau) {
		this.events.push(['target', v, t, tau]);
	}
	linearRampToValueAtTime(v, t) {
		this.events.push(['linear', v, t]);
	}
	landing() {
		let out = this.value;
		for (const e of this.events) out = e[1];
		return out;
	}
}

export class FakeNode {
	constructor(kind, ctx) {
		this.kind = kind;
		Object.defineProperty(this, 'context', { value: ctx, enumerable: false });
		this.outputs = new Set();
	}
	connect(node) {
		this.outputs.add(node);
		return node;
	}
	disconnect(node) {
		if (node === undefined) this.outputs.clear();
		else this.outputs.delete(node);
	}
}

export function fakeContext() {
	const ctx = {
		currentTime: 10,
		sampleRate: 8000,
		_node(kind) {
			const n = new FakeNode(kind, ctx);
			ctx.created.push(n);
			return n;
		},
		createGain() {
			const n = ctx._node('gain');
			n.gain = new FakeParam(1);
			return n;
		},
		createAnalyser() {
			return ctx._node('analyser');
		},
		createChannelSplitter() {
			return ctx._node('splitter');
		},
		createDelay(max) {
			const n = ctx._node('delay');
			n.maxDelayTime = max;
			n.delayTime = new FakeParam(0);
			return n;
		},
		createBiquadFilter() {
			const n = ctx._node('biquad');
			n.type = 'lowpass';
			n.frequency = new FakeParam(350);
			n.Q = new FakeParam(1);
			n.gain = new FakeParam(0);
			return n;
		},
		createConvolver() {
			const n = ctx._node('convolver');
			n.buffer = null;
			return n;
		},
		createWaveShaper() {
			const n = ctx._node('waveshaper');
			n.curve = null;
			n.oversample = 'none';
			return n;
		},
		createChannelMerger() {
			return ctx._node('merger');
		},
		createBuffer(channels, length, sampleRate) {
			const data = Array.from({ length: channels }, () => new Float32Array(length));
			return {
				length,
				sampleRate,
				numberOfChannels: channels,
				copyToChannel: (src, ch) => data[ch].set(src),
				data
			};
		}
	};
	Object.defineProperty(ctx, 'created', { value: [], enumerable: false });
	return ctx;
}
