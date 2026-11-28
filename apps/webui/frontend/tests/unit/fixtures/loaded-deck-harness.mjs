/**
 * Loaded-deck engine harness shared by roll-state.test.mjs and slip-hold.test.mjs:
 * enough browser and AudioContext surface for engine.load / play / pause to run
 * against a stretch-processor stub. Plain JS, loaded directly by node:test.
 * `lastLoadedDeckAudioContext()` lets a test move `currentTime` to age the clock.
 */
let _lastContext = null;

export function lastLoadedDeckAudioContext() {
	if (_lastContext === null) throw new Error('no harness AudioContext has been constructed yet');
	return _lastContext;
}

function makeAudioParam(value = 1) {
	return {
		value,
		setValueAtTime(v) {
			this.value = v;
		},
		setTargetAtTime(v) {
			this.value = v;
		},
		linearRampToValueAtTime() {}
	};
}

/** Browser + AudioContext stand-ins a deck LOAD and play need (decode, worklet, rAF). */
export function installLoadedDeckAudioGlobals(apiBase, userAgent = 'loaded-deck-harness') {
	const localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
	Object.defineProperty(globalThis, 'window', {
		value: {
			location: { href: `${apiBase}/performance`, search: '' },
			localStorage,
			addEventListener() {},
			removeEventListener() {}
		},
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'navigator', {
		value: { userAgent },
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'localStorage', {
		value: localStorage,
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'AudioWorkletNode', {
		value: function AudioWorkletNode() {
			return {
				connect() {},
				disconnect() {},
				port: { onmessage: null },
				addEventListener() {},
				removeEventListener() {}
			};
		},
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'requestAnimationFrame', {
		value: (cb) => setTimeout(() => cb(performance.now()), 0),
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'cancelAnimationFrame', {
		value: (id) => clearTimeout(id),
		configurable: true,
		writable: true
	});
	Object.defineProperty(globalThis, 'AudioContext', {
		value: class AudioContext {
			constructor() {
				_lastContext = this;
				this.state = 'running';
				this.sampleRate = 48_000;
				this.currentTime = 1;
				this.baseLatency = 128 / 48_000;
				this.outputLatency = 0.032;
				this.destination = { connect() {}, disconnect() {} };
				this.audioWorklet = { addModule: async () => {} };
			}
			#node(extra = {}) {
				return {
					context: this,
					connect() {},
					disconnect() {},
					gain: makeAudioParam(),
					frequency: makeAudioParam(1000),
					Q: makeAudioParam(1),
					...extra
				};
			}
			createGain() {
				return this.#node();
			}
			createBufferSource() {
				return this.#node({
					buffer: null,
					playbackRate: makeAudioParam(1),
					start() {},
					stop() {},
					onended: null
				});
			}
			createAnalyser() {
				return this.#node();
			}
			createBiquadFilter() {
				return this.#node({ type: 'lowpass' });
			}
			createChannelSplitter() {
				return this.#node();
			}
			createChannelMerger() {
				return this.#node();
			}
			createDelay() {
				return this.#node({ delayTime: makeAudioParam(0) });
			}
			createMediaStreamDestination() {
				return { context: this, stream: { getTracks: () => [] }, connect() {}, disconnect() {} };
			}
			createBuffer(_c, length, sampleRate) {
				return {
					duration: length / sampleRate,
					length,
					sampleRate,
					getChannelData: () => new Float32Array(length)
				};
			}
			async decodeAudioData(bytes) {
				const byteLength = bytes.byteLength ?? bytes.length ?? 0;
				const sampleRate = 48_000;
				const length = Math.max(1, Math.floor(byteLength / 4));
				return {
					duration: length / sampleRate,
					length,
					numberOfChannels: 2,
					sampleRate,
					getChannelData: () => new Float32Array(length)
				};
			}
			getOutputTimestamp() {
				return { contextTime: 1, performanceTime: performance.now() };
			}
			addEventListener() {}
			removeEventListener() {}
			async resume() {}
			async close() {}
		},
		configurable: true,
		writable: true
	});
}

/** One fixture track `sid` at 128 BPM with `beats`, no hot cues and no stems. */
export function stubLoadedDeckFetch(sid, beats, audioBytes) {
	globalThis.fetch = async (input) => {
		const url = input instanceof Request ? input.url : String(input);
		if (url.includes('/anlz?')) {
						return new Response(
				JSON.stringify({
					stable_id: sid,
					points: 38_400,
					waveform: {
						kind: 'tri',
						preview: { length: 1, low: [0], mid: [0], high: [0] },
						detail: { length: 3200, low: [0.4], mid: [0.3], high: [0.2] }
					},
					beatgrid: { source: 'own', status: 'ok', beat_count: beats.length, beats },
					beatgrid_source: 'own',
					cues: [],
					phrases: [],
					vocals: { status: 'not_analyzed' }
				}),
				{ headers: { 'content-type': 'application/json' } }
			);
		}
		if (url.endsWith('/hot-cues')) {
			return new Response(JSON.stringify([]), { headers: { 'content-type': 'application/json' } });
		}
		if (url.endsWith('/audio')) {
			return new Response(new Uint8Array(audioBytes));
		}
		if (url.endsWith('/stems')) {
			return new Response(JSON.stringify({ detail: { code: 'STEMS_NOT_FOUND' } }), { status: 404 });
		}
		if (url.includes(`/tracks/${sid}`)) {
			return new Response(
				JSON.stringify({ stable_id: sid, title: 'Fixture', artist: 'Fixture', bpm: 128 }),
				{ headers: { 'content-type': 'application/json' } }
			);
		}
		throw new Error(`unexpected request ${url}`);
	};
}
