/**
 * master12-cue34 output topology, rendered by a real Web Audio graph.
 *
 * The room delay (`master_delay_ms`, CUEOUT-14) aligns the room with the
 * headphones, so it belongs on master 1/2 only. Cue 3/4 already carries its
 * own headphone delay; delaying it again by the room amount makes cue
 * monitoring late and cancels the calibration.
 *
 * Runs under playwright.audio-output-topology.config.ts (no server): the
 * module is bundled here and wired into an OfflineAudioContext with four
 * output channels, then the rendered samples are read back. Nothing is faked:
 * the delays, the channel mixing and the merge are Chromium's own.
 *
 * Requirements:
 *
 * - ✔︎ ✅ 🎯 Room delay reaches master 1/2 and never cue 3/4.
 * - ✔︎ ✅ 🎯 The master mute still silences all four channels.
 * - ✔︎ ✅ 🎯 A signal injected at the room delay node stays on the master pair.
 * - ✔︎ ✅ 🎯 B2BROOM-01 (#16199): Speakers off silences master 1/2 and leaves cue 3/4; on an
 *   external mixer it silences the whole output.
 *
 * Acceptance tests:
 *
 * - [if] cue 3/4 arrives late by the room delay [then ⛔️] headphones lag the room split.
 * - [if] master 1/2 arrives undelayed [then ⛔️] the room delay setting does nothing.
 * - [if] the master mute leaves any channel audible [then ⛔️] a muted page makes sound.
 * - [if] a signal entering the room delay node reaches 3/4 [then ⛔️] the calibration chirp leaks into cue.
 * - [if] djio with Speakers off renders anything on 1/2 [then ⛔️] the control laptop plays to the PA.
 * - [if] djio with Speakers off silences cue 3/4 [then ⛔️] the DJ loses the headphone monitor.
 * - [if] an external mixer with Speakers off renders any channel [then ⛔️] the room still hears it.
 */
import { expect, test } from '@playwright/test';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SAMPLE_RATE_HZ = 48_000;
const RENDER_FRAMES = 4_800;
const ROOM_DELAY_FRAMES = 960;

interface ChannelOnset {
	/** First frame whose sample is nonzero, or -1 for a silent channel. */
	frame: number;
	/** That sample's value. */
	value: number;
}

async function topologyBundle(): Promise<string> {
	const result = await build({
		entryPoints: [`${FRONTEND_ROOT}/src/lib/rb/audio-output-topology.ts`],
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: `${FRONTEND_ROOT}/src/lib` },
		bundle: true,
		format: 'iife',
		globalName: 'outputTopology',
		platform: 'browser',
		write: false,
		logLevel: 'silent'
	});
	return result.outputFiles[0].text;
}

/** Render the djio graph and report each output channel's first nonzero sample. */
async function renderOnsets(
	page: import('@playwright/test').Page,
	options: { muted: boolean; inject: 'buses' | 'room-delay-node'; speakersOn?: boolean }
): Promise<ChannelOnset[]> {
	return page.evaluate(
		async ({ sampleRate, frames, delayFrames, muted, inject, speakersOn }) => {
			const topology = (globalThis as unknown as { outputTopology: Record<string, Function> })
				.outputTopology;
			const context = new OfflineAudioContext(4, frames, sampleRate);
			const masterGain = context.createGain();
			const masterMuteGain = context.createGain();
			masterMuteGain.gain.value = muted ? 0 : 1;
			const masterDelay = context.createDelay(1);
			masterDelay.delayTime.value = delayFrames / sampleRate;
			const headphoneDelay = context.createDelay(1);
			headphoneDelay.delayTime.value = 0;
			// The profile comes from the same decision the engine makes, fed the
			// real destination's channel count: a fix that always falls back to
			// stereo fails here.
			const resolution = topology.resolveDjOutputProfile(
				'master12-cue34',
				context.destination.maxChannelCount
			);
			if (resolution.profile !== 'master12-cue34' || resolution.fallback !== null) {
				throw new Error(
					`a 4-channel output did not resolve to djio: ${JSON.stringify(resolution)}`
				);
			}
			const wired = topology.wireAudioOutputTopology({
				context,
				routing: null,
				profile: resolution.profile,
				masterGain,
				masterMuteGain,
				masterDelay,
				headphoneDelay
			});
			if (wired.multichannelMonitorActive !== true) throw new Error('djio graph was not wired');
			if (wired.roomTopology !== 'multichannel') throw new Error('djio is not a multichannel room');
			// B2BROOM-01: the engine's attachRoomSpeakersNode stamps the Speakers choice here.
			wired.roomGain.gain.value = speakersOn ? 1 : 0;
			const impulse = (left: number, right: number | null): AudioBufferSourceNode => {
				const buffer = context.createBuffer(right === null ? 1 : 2, 1, sampleRate);
				buffer.getChannelData(0)[0] = left;
				if (right !== null) buffer.getChannelData(1)[0] = right;
				const source = context.createBufferSource();
				source.buffer = buffer;
				source.start(0);
				return source;
			};
			if (inject === 'buses') {
				impulse(1, 0.5).connect(masterGain);
				impulse(0.25, 0.125).connect(headphoneDelay);
			} else {
				impulse(0.75, null).connect(masterDelay);
			}
			const rendered = await context.startRendering();
			if (rendered.numberOfChannels !== 4) {
				throw new Error(`rendered ${rendered.numberOfChannels} channels, expected 4`);
			}
			return [0, 1, 2, 3].map((channel) => {
				const samples = rendered.getChannelData(channel);
				const frame = samples.findIndex((sample) => sample !== 0);
				return { frame, value: frame === -1 ? 0 : samples[frame] };
			});
		},
		{
			sampleRate: SAMPLE_RATE_HZ,
			frames: RENDER_FRAMES,
			delayFrames: ROOM_DELAY_FRAMES,
			muted: options.muted,
			inject: options.inject,
			speakersOn: options.speakersOn ?? true
		}
	);
}

test.describe('master12-cue34 output topology', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('about:blank');
		await page.addScriptTag({ content: await topologyBundle() });
	});

	test('room delay lands on master 1/2 and leaves cue 3/4 on time', async ({ page }) => {
		const [masterLeft, masterRight, cueLeft, cueRight] = await renderOnsets(page, {
			muted: false,
			inject: 'buses'
		});
		expect(masterLeft).toEqual({ frame: ROOM_DELAY_FRAMES, value: 1 });
		expect(masterRight).toEqual({ frame: ROOM_DELAY_FRAMES, value: 0.5 });
		expect(cueLeft, 'if late then the room delay is also delaying the headphones').toEqual({
			frame: 0,
			value: 0.25
		});
		expect(cueRight).toEqual({ frame: 0, value: 0.125 });
	});

	test('the master mute silences all four channels', async ({ page }) => {
		const onsets = await renderOnsets(page, { muted: true, inject: 'buses' });
		expect(onsets).toEqual(Array.from({ length: 4 }, () => ({ frame: -1, value: 0 })));
	});

	test('a signal entering the room delay node stays on the master pair', async ({ page }) => {
		const [masterLeft, masterRight, cueLeft, cueRight] = await renderOnsets(page, {
			muted: false,
			inject: 'room-delay-node'
		});
		expect(masterLeft).toEqual({ frame: ROOM_DELAY_FRAMES, value: 0.75 });
		expect(masterRight.frame, 'discrete input: a mono signal is not copied to the right').toBe(-1);
		expect(cueLeft.frame).toBe(-1);
		expect(cueRight.frame).toBe(-1);
	});

	test('B2BROOM-01: Speakers off silences master 1/2 and keeps cue 3/4', async ({ page }) => {
		const [masterLeft, masterRight, cueLeft, cueRight] = await renderOnsets(page, {
			muted: false,
			inject: 'buses',
			speakersOn: false
		});
		expect(masterLeft.frame, 'if audible then the room still hears this laptop').toBe(-1);
		expect(masterRight.frame).toBe(-1);
		expect(cueLeft, 'if silent then Speakers off took the headphone monitor').toEqual({
			frame: 0,
			value: 0.25
		});
		expect(cueRight).toEqual({ frame: 0, value: 0.125 });
	});
});

async function deckGraphBundle(): Promise<string> {
	const result = await build({
		entryPoints: [`${FRONTEND_ROOT}/src/lib/rb/deck-channel-graph-core.ts`],
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: `${FRONTEND_ROOT}/src/lib` },
		bundle: true,
		format: 'iife',
		globalName: 'deckGraph',
		platform: 'browser',
		write: false,
		logLevel: 'silent',
		plugins: [
			{
				name: 'stub-vite-url-imports',
				setup(build) {
					build.onResolve({ filter: /\?url$/ }, (args) => ({
						path: args.path,
						namespace: 'vite-url-stub'
					}));
					build.onLoad({ filter: /.*/, namespace: 'vite-url-stub' }, () => ({
						contents: 'export default "";',
						loader: 'js'
					}));
				}
			}
		]
	});
	return result.outputFiles[0].text;
}

test.describe('external_mixer output topology', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('about:blank');
		await page.addScriptTag({ content: await topologyBundle() });
		await page.addScriptTag({ content: await deckGraphBundle() });
	});

	test('four post-stem decks stay on four pairs when the software fader is down', async ({
		page
	}) => {
		const peaks = await renderExternalPeaks(page, true);
		expect(peaks[0].peak).toBeCloseTo(0.11, 1);
		expect(peaks[1].peak).toBeCloseTo(0.055, 2);
		expect(peaks[2].peak).toBeCloseTo(0.22, 1);
		expect(peaks[3].peak).toBeCloseTo(0.11, 1);
		expect(peaks[4].peak).toBeCloseTo(0.33, 1);
		expect(peaks[5].peak).toBeCloseTo(0.165, 1);
		expect(peaks[6].peak).toBeCloseTo(0.44, 1);
		expect(peaks[7].peak).toBeCloseTo(0.22, 1);
	});

	test('B2BROOM-01: Speakers off silences every external mixer pair', async ({ page }) => {
		const peaks = await renderExternalPeaks(page, false);
		expect(peaks.map(({ peak }) => peak)).toEqual(Array.from({ length: 8 }, () => 0));
	});
});

/** Four decks on the default external mixer pairs, rendered with Speakers `speakersOn`. */
async function renderExternalPeaks(
	page: import('@playwright/test').Page,
	speakersOn: boolean
): Promise<{ channel: number; peak: number }[]> {
	return page.evaluate(
		async ({ sampleRate, frames, speakersOn }) => {
			const topology = (globalThis as unknown as { outputTopology: Record<string, Function> })
				.outputTopology;
			const { buildDeckChannelGraphCore } = (
				globalThis as unknown as { deckGraph: { buildDeckChannelGraphCore: Function } }
			).deckGraph;
			const resolved = topology.resolvePerformanceAudioRouting({
				audio_output_mode: 'external_mixer',
				maxChannelCount: 8,
				urlExtroute: null
			});
			if (!resolved.external_mixer_wired) throw new Error('external_mixer did not wire');
			const context = new OfflineAudioContext(8, frames, sampleRate);
			context.destination.channelCount = 8;
			const masterGain = context.createGain();
			const masterMuteGain = context.createGain();
			const masterDelay = context.createDelay(1);
			const headphoneDelay = context.createDelay(1);
			const wired = topology.wireAudioOutputTopology({
				context,
				routing: resolved.routing,
				profile: null,
				masterGain,
				masterMuteGain,
				masterDelay,
				headphoneDelay
			});
			if (wired.externalMerger === null) throw new Error('external merger missing');
			if (wired.roomTopology !== 'external') throw new Error('extroute is not an external room');
			wired.roomGain.gain.value = speakersOn ? 1 : 0;
			const idle = {
				trim: 0,
				fader: 0,
				assign: 'THRU',
				eq_high: 0,
				eq_mid: 0,
				eq_low: 0,
				filter: 0.5,
				cue_enabled: false
			};
			const decks: Record<number, AnalyserNode> = {};
			buildDeckChannelGraphCore({
				ctx: context,
				mixerState: {
					crossfader: 0,
					master: 0,
					channels: {
						1: { ...idle, deck_id: 1 },
						2: { ...idle, deck_id: 2 },
						3: { ...idle, deck_id: 3 },
						4: { ...idle, deck_id: 4 }
					}
				},
				masterGain,
				externalMerger: wired.externalMerger,
				routing: resolved.routing,
				externalMixerBypass: true,
				eqVoicing: 'current',
				cueSum: context.createGain(),
				xfGainFor: () => 0,
				onDeck: (deck: number, nodes: { analyser: AnalyserNode }) => {
					decks[deck] = nodes.analyser;
				},
				trimStageGain: () => 0,
				colorFilterParamsForBuild: () => ({
					lpHz: 20_000,
					hpHz: 20,
					dryGain: 1,
					lpWetGain: 0,
					hpWetGain: 0
				}),
				colorFxChannelBuilt: () => {},
				postFaderInsert: (_d: number, fader: AudioNode) => fader,
				faderGainFor: (position: number) => position
			});
			const amps = [0.11, 0.22, 0.33, 0.44];
			for (const [deck, amp] of amps.entries()) {
				const buffer = context.createBuffer(2, 1, sampleRate);
				buffer.getChannelData(0)[0] = amp;
				buffer.getChannelData(1)[0] = amp / 2;
				const source = context.createBufferSource();
				source.buffer = buffer;
				source.connect(decks[deck + 1]);
				source.start(0);
			}
			const rendered = await context.startRendering();
			return [0, 1, 2, 3, 4, 5, 6, 7].map((channel) => {
				const samples = rendered.getChannelData(channel);
				let peak = 0;
				for (const sample of samples) peak = Math.max(peak, Math.abs(sample));
				return { channel, peak };
			});
		},
		{ sampleRate: SAMPLE_RATE_HZ, frames: 256, speakersOn }
	);
}
