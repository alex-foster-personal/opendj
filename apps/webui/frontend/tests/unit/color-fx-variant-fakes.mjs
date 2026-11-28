/**
 * Fake Web Audio context and channel graph shared by the color-knob variant tests
 * (color-fx-variants.test.mjs, echo-variants.test.mjs): records automation events
 * instead of rendering, so the tests read what a voicing change scheduled.
 */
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
	exponentialRampToValueAtTime(v, t) {
		this.events.push(['exponential', v, t]);
	}
	landing() {
		let out = this.value;
		for (const e of this.events) out = e[1];
		return out;
	}
	last() {
		return this.events[this.events.length - 1];
	}
}
// Context kept non-enumerable so a failing assert never walks the whole fake graph.
class FakeNode {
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
		createWaveShaper() {
			const n = ctx._node('waveshaper');
			n.curve = null;
			n.oversample = 'none';
			return n;
		},
		createChannelMerger() {
			return ctx._node('merger');
		},
		createConvolver() {
			const n = ctx._node('convolver');
			n.buffer = null;
			return n;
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

function channelState() {
	return {
		trim: 0.5,
		eq_low: 0.5,
		eq_mid: 0.5,
		eq_high: 0.5,
		filter: 0.5,
		fader: 1,
		cue_enabled: false,
		assign: 'thru'
	};
}

export function deckOneNodes(channel, ctx) {
	const byDeck = {};
	const channels = { 1: channelState(), 2: channelState(), 3: channelState(), 4: channelState() };
	channel.buildDeckChannelGraph({
		eqVoicing: 'current',
		ctx,
		mixerState: { channels, crossfader: 0.5 },
		masterGain: ctx.createGain(),
		externalMerger: null,
		routing: null,
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck: (deck, nodes) => {
			byDeck[deck] = nodes;
		}
	});
	return byDeck[1];
}
