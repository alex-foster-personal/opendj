/**
 * CUEOUT-14: cue/master alignment policy and the calibration state machine.
 *
 * Pure decisions over injected effects. Nothing here touches Web Audio, the
 * mic, the engine or storage: `CueAlignEffects` names every side effect the
 * calibration performs (open the mic, play a chirp train to one bus, record,
 * pause and resume decks, read the clock, persist a result) and the unit
 * tests drive the real decision path with all of them faked. The thin shells
 * that perform them live in player/headphones.ts (audio) and
 * rb/cue-align-session.svelte.ts (deck transport + composition).
 *
 *   idle -> mic_access -> mic_check_master -> mic_check_cue -> measuring -> verifying -> applied | failed
 *
 * Both stages measure against ONE clock. `openCapture` resolves only once the
 * microphone is really delivering frames, and reports the context time its
 * first frame landed on; the chirp is then SCHEDULED at an explicit time on
 * that same clock, so where it should appear in the capture is arithmetic
 * rather than a guess. Measured live Wed 16 Sep 2026, the previous shape (a
 * fresh capture context per measurement, and a 40 ms sleep before an immediate
 * `start()`) reported 174, 112, 121 and 203 ms for the SAME bus in the same
 * minute, at peaks of 0.48 that prove the chirp was heard clearly every time.
 * Nothing acoustic moves 91 ms; what varied was when the new capture context
 * happened to begin. A calibration cannot subtract two numbers like that.
 *
 * Each bus is measured in two stages. The `mic_check_*` step is stage one, a
 * level find: the chirp is replayed up the `CUE_LATENCY_GAIN_STEPS` ladder
 * until the mic actually hears that bus, and the rung that worked is kept.
 * Stage two is `measuring`, which replays two more chirps per bus AT THAT RUNG
 * so every latency is the median of three, and refuses the run when either bus
 * spreads more than `CUE_ALIGN_MAX_SPREAD_MS`. The level find doubles as run
 * one, so a bus the mic hears immediately costs exactly what it used to.
 * Escape / close / IPC abort at any step raises the AbortSignal every chirp
 * and recording is holding, stops the mic, resumes exactly the decks the run
 * paused, and persists nothing.
 */

import type { DeckId } from '$lib/player/constants';
import {
	CUE_LATENCY_GAIN_STEPS,
	CUE_LATENCY_PEAK_MIN,
	CUE_LATENCY_PEAK_TARGET,
	CUE_LATENCY_PREROLL_MS,
	buildCalibrationReference,
	calibrationProbeDiagnostics,
	crossCorrelateLagMs,
	cueLatencyCaptureMs
} from '$lib/player/cue-latency';
import {
	CueAlignMeasurementUnstable,
	clippedFraction,
	type MeasuredRun
} from '$lib/player/cue-align-unstable';
import {
	CUE_ALIGN_MAX_LAG_MS,
	CUE_ALIGN_RUNS,
	deriveAlignment,
	intendedResidualMs
} from '$lib/player/cue-align-policy';
import type {
	CueAlignStep,
	CueCalibrationFailure,
	HeadphoneCalibrationState
} from '$lib/rb/mixer-types';
import {
	CUE_ALIGN_MAX_SPREAD_MS,
	CUE_ALIGN_VERIFY_TOLERANCE_MS,
	chooseLevelRung,
	median3,
	spreadMs,
	_Aborted,
	_MicCouldNotHear,
	type AppliedAlignment,
	type CueAlignBus,
	type CueAlignChirpPurpose,
	type CueAlignController,
	type CueAlignEffects,
	type LevelAttempt,
	type MicHandle
} from '$lib/player/cue-align-model';

export {
	CUE_ALIGN_MAX_SPREAD_MS,
	CUE_ALIGN_VERIFY_TOLERANCE_MS,
	SILENT_PEAK_MAX,
	chooseLevelRung,
	median3,
	spreadMs
} from '$lib/player/cue-align-model';

export type {
	AppliedAlignment,
	CueAlignBus,
	CueAlignChirpPurpose,
	CueAlignController,
	CueAlignEffects,
	CueAlignProbe,
	LevelAttempt,
	MicHandle,
	OpenCapture
} from '$lib/player/cue-align-model';

/**
 * Build a controller over `calibration` (the live `mixerState.headphones.calibration`
 * in production, a plain object under test). Every step transition is a write
 * to that object, which is what the mirror publishes and the modal renders.
 */
export function createCueAlignController(
	effects: CueAlignEffects,
	calibration: HeadphoneCalibrationState
): CueAlignController {
	let running = false;
	let abortController: AbortController | null = null;
	let releaseCueCheck: (() => void) | null = null;
	let rejectCueCheck: ((error: Error) => void) | null = null;
	let activePreRunDelays: { head_delay_ms: number; master_delay_ms: number } | null = null;
	let verifyDelaysApplied = false;

	function _setStep(step: CueAlignStep): void {
		calibration.step = step;
	}

	function _throwIfAborted(): void {
		if (abortController?.signal.aborted === true) throw new _Aborted();
	}

	function _resetDiagnostics(): void {
		calibration.diagnostics = {
			...calibrationProbeDiagnostics(effects.calibrationProbe()),
			failure: null,
			master_measurements_ms: [],
			cue_measurements_ms: [],
			spread_ms: null
		};
	}

	function _recordFailure(failure: CueCalibrationFailure): void {
		calibration.diagnostics.failure = failure;
	}

	function _couldNotHear(bus: CueAlignBus, peak: number): _MicCouldNotHear {
		const error = new _MicCouldNotHear(bus, peak);
		_recordFailure(error.failure);
		return error;
	}

	/** One chirp at one rung. Reports what it heard; decides nothing. */
	async function _probe(
		bus: CueAlignBus,
		mic: MicHandle,
		gain: number,
		purpose: CueAlignChirpPurpose = 'measure'
	): Promise<MeasuredRun> {
		_throwIfAborted();
		const signal = (abortController as AbortController).signal;
		const sampleRate = effects.sampleRate();
		if (!Number.isFinite(sampleRate) || sampleRate <= 0) {
			throw new RangeError(`calibration sampleRate must be positive, got ${sampleRate}`);
		}
		const reference = buildCalibrationReference(sampleRate, effects.calibrationProbe());
		const capture = await effects.openCapture(
			mic,
			cueLatencyCaptureMs(CUE_ALIGN_MAX_LAG_MS),
			sampleRate,
			signal
		);
		// An abort rejects the capture while the chirp is still awaited; the
		// rejection is observed at `await capture.samples` below, never dangling.
		capture.samples.catch(() => undefined);
		_throwIfAborted();
		// Read the clock only now: the capture is live, so this preroll is real
		// headroom rather than a bet on how long a context takes to start.
		const whenSec = effects.contextTimeSec() + CUE_LATENCY_PREROLL_MS / 1000;
		await effects.playTrain(bus, reference, sampleRate, signal, gain, whenSec, purpose);
		const captured = await capture.samples;
		_throwIfAborted();
		const { lagMs, peakNormalized } = crossCorrelateLagMs(reference, captured, sampleRate);
		// Where the chirp was SENT, in the capture's own frames. Subtracting it
		// leaves the latency of the path, which is the only part that differs
		// between the two buses.
		const scheduledMs = (whenSec - capture.startedAtSec) * 1000;
		return {
			lagMs: Math.round(lagMs - scheduledMs),
			peak: Number.isFinite(peakNormalized) ? peakNormalized : 0,
			clippedFraction: clippedFraction(captured)
		};
	}

	/**
	 * Stage one. Climb the gain ladder until the mic hears this bus, and hand
	 * back the rung that worked plus the lag that rung measured, so the level
	 * find is also run one rather than a throwaway.
	 */
	async function _findLevel(
		bus: CueAlignBus,
		mic: MicHandle
	): Promise<{ gain: number; lagMs: number }> {
		const attempts: LevelAttempt[] = [];
		let best = 0;
		for (const gain of CUE_LATENCY_GAIN_STEPS) {
			effects.onProbe?.({
				bus,
				gain,
				peak: null,
				lagMs: null,
				best,
				threshold: CUE_LATENCY_PEAK_MIN
			});
			const { lagMs, peak } = await _probe(bus, mic, gain);
			if (peak > best) best = peak;
			attempts.push({ gain, peak, lagMs });
			effects.onProbe?.({ bus, gain, peak, lagMs, best, threshold: CUE_LATENCY_PEAK_MIN });
			if (peak >= CUE_LATENCY_PEAK_TARGET) break;
		}
		const chosen = chooseLevelRung(attempts);
		if (chosen === null) throw _couldNotHear(bus, best);
		return chosen;
	}

	/**
	 * Stage two. One confirming chirp at the rung stage one settled on, and if
	 * that one capture falls short, ONE retry at full level before the run is
	 * refused: a bus heard clearly a second ago is far more likely to have been
	 * hit by a noise or a cup shifting than to have gone deaf. Full level, not
	 * the next rung: on the real modal the speakers read 0.52 in the ramp and
	 * 0.34 one rung louder moments later.
	 */
	async function _measure(
		bus: CueAlignBus,
		mic: MicHandle,
		gain: number
	): Promise<{ run: MeasuredRun; gain: number }> {
		const first = await _probe(bus, mic, gain);
		effects.onProbe?.({
			bus,
			gain,
			peak: first.peak,
			lagMs: first.lagMs,
			best: first.peak,
			threshold: CUE_LATENCY_PEAK_MIN
		});
		if (first.peak >= CUE_LATENCY_PEAK_MIN) return { run: first, gain };
		const louder = CUE_LATENCY_GAIN_STEPS[CUE_LATENCY_GAIN_STEPS.length - 1];
		effects.onProbe?.({
			bus,
			gain: louder,
			peak: null,
			lagMs: null,
			best: first.peak,
			threshold: CUE_LATENCY_PEAK_MIN
		});
		const retry = await _probe(bus, mic, louder);
		effects.onProbe?.({
			bus,
			gain: louder,
			peak: retry.peak,
			lagMs: retry.lagMs,
			best: Math.max(first.peak, retry.peak),
			threshold: CUE_LATENCY_PEAK_MIN
		});
		if (retry.peak >= CUE_LATENCY_PEAK_MIN) return { run: retry, gain: louder };
		throw _couldNotHear(bus, Math.max(first.peak, retry.peak));
	}

	function _waitForCueCheck(): Promise<void> {
		return new Promise<void>((resolve, reject) => {
			releaseCueCheck = resolve;
			rejectCueCheck = reject;
		}).finally(() => {
			releaseCueCheck = null;
			rejectCueCheck = null;
		});
	}

	/** One back-to-back master/cue pair through the verify injection points. Expected residual 0 ms. */
	async function _verifyResidual(
		mic: MicHandle,
		masterGain: number,
		cueGain: number
	): Promise<number> {
		const master = await _probe('master', mic, masterGain, 'verify');
		effects.onProbe?.({
			bus: 'master',
			gain: masterGain,
			peak: master.peak,
			lagMs: master.lagMs,
			best: master.peak,
			threshold: CUE_LATENCY_PEAK_MIN
		});
		const cue = await _probe('cue', mic, cueGain, 'verify');
		effects.onProbe?.({
			bus: 'cue',
			gain: cueGain,
			peak: cue.peak,
			lagMs: cue.lagMs,
			best: cue.peak,
			threshold: CUE_LATENCY_PEAK_MIN
		});
		// A lag read off a chirp the mic could not hear is noise, and scoring it
		// could pass a wrong plan or steer the retry by a random amount.
		for (const [bus, result] of [
			['speakers', master],
			['headphones', cue]
		] as const) {
			if (result.peak < CUE_LATENCY_PEAK_MIN) {
				throw new Error(
					`verification could not hear the ${bus} (peak ${result.peak.toFixed(2)}, ` +
						`needs ${CUE_LATENCY_PEAK_MIN}); nothing was saved`
				);
			}
		}
		return cue.lagMs - master.lagMs;
	}

	async function _runBody(interactive: boolean, mic: MicHandle): Promise<void> {
		activePreRunDelays = effects.readDelays();
		_setStep('mic_check_master');
		const masterLevel = await _findLevel('master', mic);
		calibration.master_latency_ms = masterLevel.lagMs;
		_setStep('mic_check_cue');
		if (interactive) {
			await _waitForCueCheck();
			_throwIfAborted();
		}
		const cueLevel = await _findLevel('cue', mic);
		calibration.cue_latency_ms = cueLevel.lagMs;
		_setStep('measuring');
		// The result comes from back-to-back pairs only. The shared mic input drifts
		// a few ms per capture on BOTH buses (measured Wed 16 Sep 2026: speakers 151,
		// 159, 165 ms and headphones 190, 195, 201 ms), which cancels in cue minus
		// master when the two are measured seconds apart. The ramps are not paired:
		// an operator holding the ear cup in between can put many seconds of drift
		// between them.
		const masterRuns: MeasuredRun[] = [];
		const cueRuns: MeasuredRun[] = [];
		const master: number[] = [];
		const cue: number[] = [];
		const offsets: number[] = [];
		let verifyMasterGain = masterLevel.gain;
		let verifyCueGain = cueLevel.gain;
		for (let run = 0; run < CUE_ALIGN_RUNS; run += 1) {
			const masterResult = await _measure('master', mic, masterLevel.gain);
			masterRuns.push(masterResult.run);
			master.push(masterResult.run.lagMs);
			verifyMasterGain = Math.max(verifyMasterGain, masterResult.gain);
			const cueResult = await _measure('cue', mic, cueLevel.gain);
			cueRuns.push(cueResult.run);
			cue.push(cueResult.run.lagMs);
			verifyCueGain = Math.max(verifyCueGain, cueResult.gain);
			offsets.push(cue[run] - master[run]);
			calibration.diagnostics.master_measurements_ms = [...master];
			calibration.diagnostics.cue_measurements_ms = [...cue];
		}
		const spread = spreadMs(offsets);
		calibration.diagnostics.spread_ms = spread;
		if (spread > CUE_ALIGN_MAX_SPREAD_MS) {
			_recordFailure('inconsistent_measurements');
			// The reason is read off what was measured, never assumed (pin 9a722fd1).
			throw new CueAlignMeasurementUnstable(spread, masterRuns, cueRuns, {
				comfortablePeak: CUE_LATENCY_PEAK_TARGET,
				maxSpreadMs: CUE_ALIGN_MAX_SPREAD_MS
			});
		}
		const masterMs = median3(master);
		const cueMs = median3(cue);
		const offsetMs = median3(offsets);
		const plan = deriveAlignment(effects.alignmentMode(), offsetMs);
		const ids = effects.deviceIds();
		const record: AppliedAlignment['record'] = {
			cue_latency_ms: cueMs,
			master_latency_ms: masterMs,
			measured_at: new Date(effects.now()).toISOString(),
			cue_device_id: ids.cue,
			master_device_id: ids.master
		};
		// Applied provisionally: nothing reaches storage until verification passes,
		// so a cancelled or failed run cannot leave an unverified plan behind.
		effects.setDelays({ head_delay_ms: plan.head_delay_ms, master_delay_ms: plan.master_delay_ms });
		verifyDelaysApplied = true;
		calibration.master_latency_ms = masterMs;
		calibration.cue_latency_ms = cueMs;
		calibration.offset_ms = offsetMs;
		calibration.error = null;
		calibration.verify_residual_ms = null;
		_setStep('verifying');
		let workingOffsetMs = offsetMs;
		let finalPlan = plan;
		let residual = await _verifyResidual(mic, verifyMasterGain, verifyCueGain);
		const firstMiss = residual - intendedResidualMs(workingOffsetMs, plan);
		if (Math.abs(firstMiss) > CUE_ALIGN_VERIFY_TOLERANCE_MS) {
			workingOffsetMs = Math.round(workingOffsetMs + firstMiss);
			const retryPlan = deriveAlignment(effects.alignmentMode(), workingOffsetMs);
			effects.setDelays({
				head_delay_ms: retryPlan.head_delay_ms,
				master_delay_ms: retryPlan.master_delay_ms
			});
			const secondResidual = await _verifyResidual(mic, verifyMasterGain, verifyCueGain);
			const secondMiss = secondResidual - intendedResidualMs(workingOffsetMs, retryPlan);
			if (Math.abs(secondMiss) > CUE_ALIGN_VERIFY_TOLERANCE_MS) {
				throw new Error(
					`the fix did not hold after verification ` +
						`(attempt 1: ${firstMiss} ms off, attempt 2: ${secondMiss} ms off)`
				);
			}
			residual = secondResidual;
			finalPlan = retryPlan;
		}
		// The stored record carries the offset that verified, so a later mode change
		// re-derives the delays from the corrected figure rather than the first guess.
		effects.persist({
			head_delay_ms: finalPlan.head_delay_ms,
			master_delay_ms: finalPlan.master_delay_ms,
			record: { ...record, cue_latency_ms: record.master_latency_ms + workingOffsetMs }
		});
		verifyDelaysApplied = false;
		calibration.cue_latency_ms = record.master_latency_ms + workingOffsetMs;
		calibration.offset_ms = workingOffsetMs;
		calibration.verify_residual_ms = residual;
		calibration.diagnostics.failure = null;
		_setStep('applied');
	}

	async function run(opts: { interactive: boolean }): Promise<void> {
		if (typeof opts.interactive !== 'boolean')
			throw new TypeError('run({ interactive }) must be boolean');
		if (running) throw new Error('cue alignment calibration is already running');
		running = true;
		abortController = new AbortController();
		calibration.error = null;
		calibration.master_latency_ms = null;
		calibration.cue_latency_ms = null;
		calibration.offset_ms = null;
		_resetDiagnostics();
		calibration.verify_residual_ms = null;
		activePreRunDelays = null;
		verifyDelaysApplied = false;
		_setStep('mic_access');
		let mic: MicHandle | null = null;
		let paused: DeckId[] = [];
		try {
			try {
				mic = await effects.getUserMedia();
			} catch (error) {
				throw new Error(
					`Microphone access failed: ${error instanceof Error ? error.message : String(error)}`
				);
			}
			_throwIfAborted();
			paused = await effects.pauseDecks();
			await _runBody(opts.interactive, mic);
		} catch (error) {
			// Any failure after the provisional apply puts the previous delays back.
			if (verifyDelaysApplied && activePreRunDelays !== null) {
				effects.setDelays(activePreRunDelays);
			}
			if (error instanceof _Aborted || abortController.signal.aborted) {
				calibration.error = null;
				calibration.verify_residual_ms = null;
				_setStep('idle');
			} else {
				calibration.error = error instanceof Error ? error.message : String(error);
				if (calibration.diagnostics.failure === null) {
					_recordFailure(
						calibration.step === 'mic_access' ? 'microphone_access' : 'route_or_operation'
					);
				}
				_setStep('failed');
			}
		} finally {
			mic?.stop();
			if (paused.length > 0) await effects.resumeDecks(paused);
			activePreRunDelays = null;
			verifyDelaysApplied = false;
			abortController = null;
			running = false;
		}
	}

	function continueCueCheck(): void {
		if (releaseCueCheck === null) throw new Error('nothing is waiting for the ear-cup check');
		releaseCueCheck();
	}

	function abort(): void {
		if (!running || abortController === null) return;
		abortController.abort();
		rejectCueCheck?.(new _Aborted());
	}

	return { run, continueCueCheck, abort, running: () => running };
}
