// requirement: RBPERFORMANCE-16358
// [if] an active ECHO division changes [then] the real color graph steps the silent line and crossfades the taps, [else stop]
// [if] ECHO receives its current division again [then] its delay and line-gain timelines stay unchanged, [else stop]
// [if] ECHO is switched to FILTER [then] its input closes while its feedback loop and wet return remain connected, [else stop]
import assert from 'node:assert/strict';
import { describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { fakeContext } from './fixtures/color-fx-schedule-fakes.mjs';

const graph = await loadTypeScriptModule('src/lib/rb/color-fx-graph.ts');

function channelRuntime(ctx) {
	const gain = () => ctx.createGain();
	const nodes = {
		high: gain(),
		colorBus: gain(),
		dryGate: gain(),
		cue: gain(),
		fader: gain(),
		filterLp: ctx.createBiquadFilter(),
		filterHp: ctx.createBiquadFilter(),
		filterDry: gain(),
		filterLpWet: gain(),
		filterHpWet: gain()
	};
	return { nodes, graph: null, crush: null, spaceQuietSince: null };
}

function echoSettings(echo_beats) {
	return { effect: 'echo', echo_beats };
}

function filterSettings(echo_beats) {
	return { effect: 'filter', echo_beats };
}

function drive(runtime, settings, tempo = 124, value = 0.9) {
	graph.driveColorChannel(runtime, settings, tempo, value, 0.5);
}

function timeline(param) {
	return param.events.map((event) => [...event]);
}

function assertClose(actual, expected, message) {
	assert.ok(Math.abs(actual - expected) < 1e-12, `${message}: ${actual} !== ${expected}`);
}

function retainedTailConnections(echo, colorGraph, runtime) {
	return [
		[echo.input, echo.loopSum],
		[echo.loopSum, echo.softClip],
		[echo.softClip, echo.clipMakeup],
		[echo.clipMakeup, echo.lines[0]],
		[echo.clipMakeup, echo.lines[1]],
		[echo.lines[0], echo.lineGains[0]],
		[echo.lines[1], echo.lineGains[1]],
		[echo.lineGains[0], echo.lineSum],
		[echo.lineGains[1], echo.lineSum],
		[echo.lineSum, echo.loopHp],
		[echo.loopHp, echo.loopLp],
		[echo.loopLp, echo.feedback],
		[echo.feedback, echo.loopSum],
		[echo.loopHp, echo.tapeFeedback],
		[echo.tapeFeedback, echo.loopSum],
		[echo.lineSum, echo.holdFeedback],
		[echo.holdFeedback, echo.loopSum],
		[echo.lineSum, echo.wet],
		[echo.wet, echo.output],
		[echo.output, colorGraph.echoReturn],
		[colorGraph.echoReturn, runtime.nodes.cue],
		[colorGraph.echoReturn, runtime.nodes.fader]
	];
}

function assertConnectionsIntact(edges, message) {
	for (const [source, target] of edges) {
		assert.ok(source.outputs.has(target), `${message}: retained connection is missing`);
	}
}

describe('color-fx graph echo retuning', () => {
	test('division changes step the idle line and crossfade without replacing the graph', () => {
		const ctx = fakeContext();
		ctx.sampleRate = 48000;
		const runtime = channelRuntime(ctx);

		ctx.currentTime = 10;
		drive(runtime, echoSettings(0.25));
		const colorGraph = runtime.graph;
		assert.ok(colorGraph !== null);
		const echo = colorGraph.echo;
		const originalNodes = [...colorGraph.nodes];
		const originalLine = echo.lines[0];
		const originalLineEvents = timeline(originalLine.delayTime);
		const originalFeedback = echo.feedback;
		const originalReturn = colorGraph.echoReturn;
		const originalFeedbackEvents = timeline(echo.feedback.gain);
		const originalReturnEvents = timeline(colorGraph.echoReturn.gain);
		const originalTailConnections = retainedTailConnections(echo, colorGraph, runtime);
		assert.equal(echo.time(), (0.25 * 60) / 124);
		assert.deepEqual(originalLineEvents, [['set', (0.25 * 60) / 124, 10]]);
		assert.equal(echo.lines[1].delayTime.events.length, 0);
		assert.equal(colorGraph.echoIn.gain.landing(), 1);

		ctx.currentTime = 11;
		drive(runtime, echoSettings(1));
		assert.ok(runtime.graph === colorGraph, 'retuning reuses the color graph');
		assert.ok(colorGraph.echo === echo, 'retuning reuses the echo kernel');
		assert.ok(echo.lines[0] === originalLine, 'the live delay line is retained');
		assert.ok(echo.feedback === originalFeedback, 'the feedback node is retained');
		assert.ok(colorGraph.echoReturn === originalReturn, 'the wet return is retained');
		assert.equal(
			colorGraph.nodes.length,
			originalNodes.length,
			'retuning allocates no graph nodes'
		);
		for (const [index, node] of colorGraph.nodes.entries()) {
			assert.ok(node === originalNodes[index], `node ${index} was replaced`);
		}
		assert.deepEqual(
			timeline(originalLine.delayTime),
			originalLineEvents,
			'the live delay is untouched'
		);
		assert.deepEqual(echo.lines[1].delayTime.events, [['set', 60 / 124, 11]]);
		assert.equal(echo.lineGains[0].gain.events.at(-2)[0], 'set');
		assert.equal(echo.lineGains[0].gain.events.at(-2)[1], 1);
		assert.equal(echo.lineGains[0].gain.events.at(-1)[0], 'linear');
		assertClose(echo.lineGains[0].gain.events.at(-1)[1], 0, 'old line fades out');
		assert.equal(echo.lineGains[0].gain.events.at(-1)[2], 11.03);
		assert.equal(echo.lineGains[1].gain.events.at(-2)[0], 'set');
		assert.equal(echo.lineGains[1].gain.events.at(-2)[1], 0);
		assert.equal(echo.lineGains[1].gain.events.at(-1)[0], 'linear');
		assertClose(echo.lineGains[1].gain.events.at(-1)[1], 1, 'new line fades in');
		assert.equal(echo.lineGains[1].gain.events.at(-1)[2], 11.03);
		for (const delay of [...echo.lines, echo.pong]) {
			assert.ok(delay.delayTime.events.length > 0, 'every delay has a recorded step');
			assert.ok(
				delay.delayTime.events.every(([kind]) => kind === 'set'),
				'delay time never ramps'
			);
		}
		assert.deepEqual(
			timeline(echo.feedback.gain),
			originalFeedbackEvents,
			'retune does not automate feedback'
		);
		assert.deepEqual(
			timeline(colorGraph.echoReturn.gain),
			originalReturnEvents,
			'retune does not automate the wet return'
		);
		assert.equal(echo.feedback.gain.value, graph.ECHO_FEEDBACK);
		assert.equal(echo.feedback.gain.landing(), graph.ECHO_FEEDBACK);
		assert.equal(colorGraph.echoReturn.gain.value, graph.ECHO_WET_GAIN);
		assert.equal(colorGraph.echoReturn.gain.landing(), graph.ECHO_WET_GAIN);
		assertConnectionsIntact(originalTailConnections, 'retune');
		assert.ok(echo.feedback.outputs.has(echo.loopSum), 'feedback still feeds the loop');
		assert.ok(echo.loopSum.outputs.has(echo.softClip), 'loop still feeds the clip');
		assert.ok(echo.output.outputs.has(colorGraph.echoReturn), 'echo still feeds the wet return');
		assert.ok(colorGraph.echoReturn.outputs.has(runtime.nodes.cue));
		assert.ok(colorGraph.echoReturn.outputs.has(runtime.nodes.fader));
	});

	test('an unchanged echo time is a graph no-op', () => {
		const ctx = fakeContext();
		ctx.sampleRate = 48000;
		const runtime = channelRuntime(ctx);
		ctx.currentTime = 10;
		drive(runtime, echoSettings(0.25));
		ctx.currentTime = 11;
		drive(runtime, echoSettings(1));
		const echo = runtime.graph.echo;
		const delayTimelines = echo.lines.map((line) => timeline(line.delayTime));
		const gainTimelines = echo.lineGains.map((line) => timeline(line.gain));
		const settledTime = echo.time();

		ctx.currentTime = 12;
		drive(runtime, echoSettings(1));
		assert.equal(echo.time(), settledTime);
		assert.deepEqual(
			echo.lines.map((line) => timeline(line.delayTime)),
			delayTimelines
		);
		assert.deepEqual(
			echo.lineGains.map((line) => timeline(line.gain)),
			gainTimelines
		);
	});

	test('switching away from ECHO closes its input but preserves the tail loop', () => {
		const ctx = fakeContext();
		ctx.sampleRate = 48000;
		const runtime = channelRuntime(ctx);
		ctx.currentTime = 10;
		drive(runtime, echoSettings(0.25));
		ctx.currentTime = 11;
		drive(runtime, echoSettings(1));
		const colorGraph = runtime.graph;
		const echo = colorGraph.echo;
		const delayTimelines = echo.lines.map((line) => timeline(line.delayTime));
		const gainTimelines = echo.lineGains.map((line) => timeline(line.gain));
		const feedbackTimeline = timeline(echo.feedback.gain);
		const returnTimeline = timeline(colorGraph.echoReturn.gain);
		const tailConnections = retainedTailConnections(echo, colorGraph, runtime);
		const originalNodes = [...colorGraph.nodes];

		ctx.currentTime = 12;
		drive(runtime, filterSettings(1));
		assert.equal(colorGraph.echoIn.gain.landing(), 0, 'switching effects closes the echo input');
		assert.deepEqual(colorGraph.echoIn.gain.events.slice(-1), [['target', 0, 12, 0.01]]);
		assert.deepEqual(
			echo.lines.map((line) => timeline(line.delayTime)),
			delayTimelines
		);
		assert.deepEqual(
			echo.lineGains.map((line) => timeline(line.gain)),
			gainTimelines
		);
		assert.deepEqual(
			timeline(echo.feedback.gain),
			feedbackTimeline,
			'disabling ECHO does not mute feedback'
		);
		assert.deepEqual(
			timeline(colorGraph.echoReturn.gain),
			returnTimeline,
			'disabling ECHO does not mute the wet return'
		);
		assert.equal(echo.feedback.gain.value, graph.ECHO_FEEDBACK);
		assert.equal(echo.feedback.gain.landing(), graph.ECHO_FEEDBACK);
		assert.equal(colorGraph.echoReturn.gain.value, graph.ECHO_WET_GAIN);
		assert.equal(colorGraph.echoReturn.gain.landing(), graph.ECHO_WET_GAIN);
		assertConnectionsIntact(tailConnections, 'disable');
		assert.ok(echo.feedback.outputs.has(echo.loopSum), 'feedback remains connected for the tail');
		assert.ok(
			echo.output.outputs.has(colorGraph.echoReturn),
			'wet return remains connected for the tail'
		);
		assert.equal(colorGraph.nodes.length, originalNodes.length);
		for (const [index, node] of colorGraph.nodes.entries())
			assert.ok(node === originalNodes[index]);

		ctx.currentTime = 13;
		drive(runtime, filterSettings(1));
		assert.equal(colorGraph.echoIn.gain.landing(), 0);
		assert.deepEqual(colorGraph.echoIn.gain.events.slice(-1), [['target', 0, 13, 0.01]]);
		assert.deepEqual(
			echo.lines.map((line) => timeline(line.delayTime)),
			delayTimelines
		);
		assert.deepEqual(
			echo.lineGains.map((line) => timeline(line.gain)),
			gainTimelines
		);
		assert.deepEqual(timeline(echo.feedback.gain), feedbackTimeline);
		assert.deepEqual(timeline(colorGraph.echoReturn.gain), returnTimeline);
		assertConnectionsIntact(tailConnections, 'filter remains selected');

		ctx.currentTime = 14;
		drive(runtime, echoSettings(1));
		assert.equal(
			colorGraph.echoIn.gain.landing(),
			1,
			'reselecting ECHO reopens the existing input'
		);
		assert.deepEqual(colorGraph.echoIn.gain.events.slice(-1), [['target', 1, 14, 0.01]]);
		assert.deepEqual(
			echo.lines.map((line) => timeline(line.delayTime)),
			delayTimelines
		);
		assert.deepEqual(
			echo.lineGains.map((line) => timeline(line.gain)),
			gainTimelines
		);
		assert.deepEqual(timeline(echo.feedback.gain), feedbackTimeline);
		assert.deepEqual(timeline(colorGraph.echoReturn.gain), returnTimeline);
		assertConnectionsIntact(tailConnections, 'reselect ECHO');
		assert.equal(runtime.graph, colorGraph, 'reselecting ECHO reuses the graph');
		assert.equal(runtime.graph.echo, echo, 'reselecting ECHO reuses the kernel');
	});
});
