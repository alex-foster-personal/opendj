// MOD-ZONE: RED | private-path-redacted
import { registerWebAudioDeckStrips } from '$lib/rb/wave-eq-webaudio-source.svelte';
import { _controlSegmentAt, _emptyRuntime, createDeckReverseController, type _DeckProcessor, type _DeckRuntime, type DeckTransportClock } from '$lib/rb/deck-runtime';
import { truncateAtOutPoint } from '$lib/rb/edit-window-buffer';
export { installAutomaticRejoinRunner, type AutomaticRejoinRunner } from './automatic-handoff-runners';
import { SILENT_METER_READING, createMasterMeterSource, masterMeterReading, metersUnavailable, onMetersUnavailableChange, meterClockMs, releaseMasterMeterTap, readMeterTap, type MeterReading, type MeterTap, type MeterTapSource } from '$lib/rb/meter-tap';
/**
 * Client-side Web Audio engine for the /performance rekordbox-parity build
 * (build unit: audio-engine). Implements the AudioEngine contract from
 * $lib/rb/audio-engine-types and owns the per-deck DeckState rune stores.
 *
 * Graph per deck (COMPONENT-MAP 1.6):
 *   AudioBufferSourceNode -> TRIM gain -> lowshelf (250 Hz) ->
 *   peaking (1200 Hz) -> highshelf (5 kHz) -> channel fader gain ->
 *   crossfader gain -> master gain -> destination
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 load(): fetch audio and required analysis via api-rb ->
 *     decodeAudioData -> per-deck chain;
 *     backend 404 (AUDIO_FILE_MISSING etc) -> pushToast + deckLoadErrors set
 *     + reject. Never a silent fallback.
 *     [if] load() of a stable_id whose file is missing [then] toast shown,
 *       deckLoadErrors[deck] holds the code, promise rejects ⛔️
 *     [if] load() succeeds [then] DeckState title/bpm/key/duration populated
 *     [if] a second load() starts before the first resolves [then] the stale
 *       result never clobbers the newer one ⛔️
 *     [if] required analysis retrieval fails [then] load rejects and no
 *       unusable deck candidate is published ⛔️
 *   ✔︎ Reactive transport: position_ms advances via rAF clock math while
 *     playing; remaining time derivable from duration_ms - position_ms;
 *     deckEffectiveBpm() = PQTZ grid BPM * pitch (tag BPM only if no grid).
 *     [if] play() then 1s elapses [then] position_ms ~= 1000 * pitch
 *     [if] play() while paused at end-of-track [then] transport restarts at 0
 *   ✔︎ CUE semantics: pause() stores the cue at the pause position;
 *     pressCue() while playing returns-to-cue and pauses; while paused it
 *     jumps the playhead to the cue; play() resumes from there.
 *   ✔︎ ✅ 🎯 Loop: engageBeatLoop(beats) converts beats -> seconds from track bpm;
 *     seamless audio via buffer-source loopStart/loopEnd; UI clock wraps the
 *     position manually with the same bounds.
 *     [if] loop engaged and linear clock passes out point [then] position_ms
 *       wraps to in point, audio does not glitch
 *     [if] a requested loop end exceeds decoded duration [then] it clamps to
 *       decoded duration
 *     [if] a requested loop already fits [then] its endpoints stay exact
 *     [if] a requested loop starts at decoded duration [then ⛔️] RangeError
 *   ✔︎ Pitch: setPitch validates 0 < ratio and that it fits the selected
 *     +-6 / +-10 / +-16 / WIDE range; rebases the clock so position stays correct.
 *     [if] setPitch(1.2) while range is 16 [then ⛔️] RangeError
 *     [if] setPitchRange(6) while pitch is 1.12 [then] pitch clamps to 1.06
 *   ✔︎ Mixer: TRIM / 3-band EQ / channel fader / crossfader (A-B assign
 *     matrix with THRU bypass) / master all drive real AudioNodes.
 *   ✔︎ ✅ 🎯 Presented transport: active position/audible state comes from an
 *     acknowledged schedule mirror evaluated at getOutputTimestamp().
 *     [if] render time leads output time [then] UI stays on presented audio
 *     [if] an old schedule/timestamp arrives [then] it cannot rewind state
 *     [if] output reports {0,0} or repeats a timestamp [then] pending state
 *       remains intact and the repeated timestamp is accepted
 *     [if] an existing boundary enters the unsafe horizon [then] a newer
 *       command queues at a fresh safe boundary without losing the old one
 *     [if] 10,000 revisions are presented [then] obsolete schedule history
 *       is pruned while the effective current and future revisions remain
 *     [if] play or seek follows a pending pause [then] the pause is
 *       superseded through the processor schedule instead of moving a live
 *       frozen cursor ⛔️
 *     [if] Beat Sync or sync mode changes during a pending start [then] the
 *       desired playing deck is rescheduled before it becomes audible
 *     [if] AudioContext time stalls or sync state changes while waiting
 *       [then] the wait rejects within a bounded interval ⛔️
 *   ✔︎ Route teardown owns the complete audio lifetime: cancel the clock,
 *     disconnect processors/nodes, close AudioContext, and reset state.
 *     [if] /performance unmounts while audio is live [then] no sound remains
 *     [if] one disconnect fails [then] every later resource is still silenced ⛔️
 *     [if] an old schedule rejects after unmount [then] it cannot poison a
 *       newly mounted route's processor or deck state ⛔️
 *
 * Rune module: this file MUST stay .svelte.ts (rune_outside_svelte
 * otherwise - RECON-FRONTEND 10.1, same bug class as stores.svelte.ts fix).
 */

import { pushToast } from '$lib/stores.svelte';
import { noteAudioPresentationTick } from '$lib/rb/audio-health.svelte';
import { decodeDeckLoadAudio, deckLoadAudio } from '$lib/rb/audio-prefetch-cache.svelte';
import {
	registerAudioContext,
	unregisterAudioContext
} from '$lib/rb/audio-context-registry';
import { detachProcessorForDisposal, disposeAudioResources } from '$lib/rb/audio-resource-disposal';
import {
	beginDeckLoad,
	failedDeckLoadMessage,
	publishDeckLoadKpiWhenWon,
	recordDeckLoad,
	recordDeckLoadKpiWhenToken,
	rethrowLibraryTrackLookupError,
	reportDeckLoadFailure,
	warnShortDurationOnLoad
} from '$lib/rb/deck-load-context';
import { recordPerfEvent, recordPerfTiming, stageTimer } from '$lib/rb/perf-event-log';
import { beatSyncReenableAction, createSyncDriftMonitor, gridBarPhaseTrusted, isSyncDrifting, measureSyncDrift, resnapOutcomeFields, SYNC_DRIFT_CHECK_INTERVAL_MS, SYNC_DRIFT_TAG, SYNC_RESNAP_TAG, syncDriftFields, type SyncDriftMeasure, type SyncLogValue } from '$lib/rb/sync-drift';
import { emitSyncLog } from '$lib/rb/sync-log-sink';
import { awaitPresentedStop, bindAudioEngineSilenceProbes, createFrameBackstop, PresentedStopTimeoutError, noteMasterSilence, armIdleMasterMeter, notePositionSample, notePresentationClock, notePresentationTickFailure, presentedSampleAtMs, readOutputTimestamp as _readOutputTimestamp, resetMasterSilenceWatch, resetPresentationClockStall, ScheduledSteps, validAnchor, type PositionAnchor, type RecordedAnchor, presentationTickFailure } from '$lib/rb/engine-clock-reports';
import {
	armAudioContextWatchdog,
	armDeckMeters,
	armXrunSentinel,
	disarmContextInstrumentation, handleAudioContextStateChange,
	resumeAudioContextOrReportDead,
	stampContextDeviceFloors
} from '$lib/rb/audio-context-instrumentation';
import {
	notePlayingFallingEdge,
	readPauseOrigin,
	recordDeckStopOf,
	recordUnexpectedPause,
	setPlayingPositionReader,
	withPauseOrigin
} from '$lib/rb/unexpected-pause-report';
import { notifyPerformanceArmedContextReset } from '$lib/rb/performance-armed-context-reset';
import { registerTrimRangeApplier } from '$lib/rb/trim-law';
import { buildDeckChannelGraph, recreateFromEngineAccess, createGraphRebuildRetryController, type DeckChannelNodes as _ChannelNodes, masterSilenceIsCommanded, masterBusSilenceIsCommanded, masterBusPathGain, autoGainLinear, parseDjOutputProfile, resolveDjOutputProfile, resolveEngineAudioRouting, applyAudioOutputMode, resolveOutputTopologyPrecedence, wireAudioOutputTopology, type DjOutputProfile, clearDjOutputResolution, publishDjOutputResolution, publishPerformanceAudioRouting, ENGINE_RECOVERED_PRESS_PLAY, markEngineRecoveryStop, applyColorKnob, applyTrimStage, publishDeckAutoGain, registerAutoGainApplier, settleTrackAutoGain , setDeckAutoGainUserOffset , setAutoGainLiveGuard, deckAutoGain, freshTrackAutoGain, registerEqVoicingApplier, attachRoomSpeakersNode } from '$lib/rb/deck-channel-graph';
import { FILTER_APPLY_KIND, FADER_APPLY_KIND, XFADER_APPLY_KIND, STEM_MUTE_APPLY_KIND, STEM_SOLO_APPLY_KIND, applyEqRamp, armSeekPresentedFromPressMark, logEqApply, logMixerApply, measurePressToScheduleMs, outputLatencyIfDevice, scheduleRowFacts, watchOutputDevice } from '$lib/rb/press-stamp';
import {
	fetchAnlz,
	fetchAnlzBypassingHttpCache,
	fetchAudioArrayBuffer,
	fetchHotCueSlots,
	getTrack,
	RbApiError
} from '$lib/rb/api-rb';
import { normalizeRating } from '$lib/rating';
import { retryDeckStems, stemsBlockedState } from '$lib/rb/stem-hydrate-wait';
import { planBeatLoop, type BeatLoopRange } from '$lib/player/transport/beat-loop-plan';
import { SCHEDULER_IDLE, applySchedulerCommandEffects, step as stepScheduler } from '$lib/player/transport/scheduler-machine';
import type { AnlzWithVocals, DemucsStemPart, HotCueSlotState, Track } from '$lib/rb/api-rb';
import {
	anlzMatchesConfirmedSource,
	anlzTrackRevision,
	currentAnlzFetchGeneration,
	fetchAnlzForDeckLoad,
	fetchAnlzUntilTrackCurrent,
	getAnlzEntry,
	installAuthoritativeAnlzGridSink,
	installAuthoritativeAnlzErrorSink,
	installAuthoritativeAnlzVocalsSink,
	invalidateAnlzCacheEntry,
	isAnlzEntryUsable,
	revalidateAnlz,
	reinstallAcrossHotUpdates,
	refreshAnlzCacheEntry,
	upgradeDeckBeatgrid,
	createBeatgridResyncGuards,
	createBeatgridResyncTracking,
	analysisSourceState,
	reconcileLoopForAuthoritativeGrid,
	requireBeatGrid,
	requirePhaseCapableBeatGrid,
	resolvePublishedAnlz,
	rawAnlz,
	type BeatgridResyncPorts
} from '$lib/components/rb/wave/anlz-cache.svelte';
import {
	beatJumpSeekPlan,
	computeFollowerSyncPlan,
	displayLoopFrom,
	computeQuantizedLaunchArm,
	ownedReanchorTempoTarget,
	planPhaseCompensatedReanchor,
	REANCHOR_RAMP_DURATION_SEC,
	playbackBpm,
	quantizeToNearestBeat,
	quantizeToNearestGridBeat,
	QUANTIZED_LAUNCH,
	phaseKeepingLandingSec,
	planArm
} from '$lib/rb/beat-sync-math';
import { beatSyncOutcomeNotices, TempoOutOfSyncRangeError, type ArmAtPosition, type ScheduleWhen, type TempoRampStep } from '$lib/rb/beat-sync-math';
import {
	BeatSyncPhaseLockError,
	beatSyncClockMaster,
	canPhaseLockTo,
	deckHasRealBeatGrid,
	deckHasTrustedBeatGrid,
	effectiveBeatSync,
	handoverMixesWithoutBeatSync,
	mixWithoutBeatSync as _mixWithoutBeatSync,
	effectiveQuantize,
	gridFeatureInertTip,
	gridFeaturesInert,
	beatSyncFeaturesInert,
	beatSyncInertTip,
	hasRealBeatGrid,
	hasTrustedBeatGrid,
	hasPhaseCapableBeatGrid,
	joinPhaseOrStartUnsynced,
	planDeckGridJump,
	unlockedFollowerNotice
} from '$lib/player/grid-features';
import { planSectionJump, type SectionJumpDirection, type SectionJumpPlan } from '$lib/rb/section-jump';
import {
	beatSyncMaxFollowers,
	planSeekSync,
	seekSyncMaster,
	syncChangeRequiresReschedule,
	syncMayWriteTempo,
	syncModeForBeatSyncMax,
	type SeekSyncPlan
} from '$lib/rb/sync-seek-blend';
import { scheduleFollowerBackwardBlend } from '$lib/rb/follower-backward-blend';
import { prepareSlipReturnBlend, type SlipReturnBlendOutcome } from '$lib/rb/slip-return-blend';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import {
	StretchDeckProcessor,
	ensureStretchWorkletReady,
	injectStretchAddModuleFailures,
	resetStretchAddModuleTimeoutMs,
	setStretchAddModuleTimeoutMs,
	type StretchScheduleChange
} from '$lib/rb/stretch-adapter';
import {
	AlignedStemDeckProcessor,
	DEMUCS_PARTS,
	loadingStemDeckState,
	playingStemsIntentionallySilent,
	STEM_CONTROLS,
	unavailableStemDeckState,
	connectStemFxSend, type StemBuffers
} from '$lib/rb/stem-graph';
import { applyStemControl, applyStemEqMode, scheduleStemGain } from '$lib/rb/stem-engine-controls';
import { createFidelityGuard, startFidelityGuardLoop } from '$lib/rb/fidelity-guard-runtime';
import { createMasterStereoTap, sampleFidelity, type GuardDeckView, type MasterStereoTap } from '$lib/rb/fidelity-guard-tap';
import { reportClientError } from '$lib/client-error-reporting';
import { applyTrackLoadChannelReset, captureStemCarry } from '$lib/rb/track-load-reset';
import { clearLoadedTrackFields } from '$lib/rb/loaded-track-fields';
import type { AnlzBeat, AnlzData } from '$lib/rb/anlz-types';
import type { AudioEngine, DeckLoadOptions, MasterMode, MasterReason } from '$lib/rb/audio-engine-types';
import { markSyncJoinPress, type DeckId } from '$lib/rb/deck-slots';
import { clearExternalRoutingLive, extrouteQueryFor, resolveExternalRouting, setExternalRoutingLive } from '$lib/rb/external-routing-live';
import { buildDeckAudioSnapshot, estimateDeckPcmBytes } from '$lib/rb/deck-audio-snapshot';
import type { DeckAudioSnapshot, DeckState, LoopState, QuantizeGrid, SyncMode } from '$lib/rb/deck-state-types';
import type { HotCueSlot } from '$lib/rb/hot-cue-types';
import { planMemoryCueCall, type MemoryCueCallDirection, type MemoryCueCallPlan } from '$lib/rb/memory-cue-call';
import { hotCuesFromSlots as _hotCuesFromSlots } from '$lib/rb/hot-cue-from-anlz';
import { holdStoredHotCues, visibleHotCueSlots } from '$lib/rb/hot-cue-auto-load';
import { REAL_CONTEXT_WAIT_CLOCK, waitForAdvancingContextTime, type ContextTimeSource, type ContextWaitClock } from '$lib/player/transport/context-time-wait';
import type { CrossfaderAssign, EqBand, MixerChannelState, MixerState, PerformanceAudioOutputMode } from '$lib/rb/mixer-types';
import { liveCrossfaderGainFor, onCrossfaderCurveLawChange } from '$lib/rb/crossfader-gain-law';
import { liveChannelFaderGainFor, onChannelFaderCurveLawChange } from '$lib/rb/channel-fader-gain-law';
import { bindEngineTempoTrim } from '$lib/rb/engine-tempo-trim';
import type { StemControl, StemDeckState } from '$lib/rb/stem-types';
import {
	assertUnitRange,
	AUDIO_CONTEXT_OPTIONS,
	DECK_IDS,
	ENGINE_DECK_IDS,
	SHADOW_DECK_IDS,
	eqDbFromKnob,
	masterDelaySeconds,
	PARAM_SMOOTH_S,
	PITCH_RANGES, clampRatioToPitchRange
} from '$lib/player/constants';
import type { PitchRange } from '$lib/player/constants';
import {
	_defaultChannel,
	_defaultBooth, _defaultHeadphones, recordMasterWrite,
	_emptyDeckState,
	_hotCueRevisionsFrom,
	deckEffectiveBpm,
	deckLoadErrors,
	deckRemainingMs,
	deckStates,
	getDeckState,
	mixerState,
	pitchRanges
} from '$lib/player/state.svelte';
import { attachMasterMuteNode, isMasterMuted, setMasterMuted } from '$lib/player/master-mute.svelte';
import { handoverCurves } from './deck-move';
import {
	acquireHeadphoneOutput as acquireMonitorOutput,
	applyHeadphoneMix,
	createMasterDelayNode,
	disposeHeadphoneMonitor,
	ensureHeadphoneGraph,
	refreshHeadphoneOutputs as refreshMonitorOutputs,
	restoreSavedOutputsAtLaunch as restoreMonitorOutputsAtLaunch,
	undoLaunchOutputRestore as undoMonitorLaunchRestore,
	requestIoDeviceNames as requestMonitorDeviceNames,
	releaseHeadphoneGraphOfFailedBuild,
	selectAudioInput as selectMonitorAudioInput,
	selectHeadphoneOutput as selectMonitorOutput,
	selectBoothOutput as selectMonitorBoothOutput,
	selectMasterOutput as selectMonitorMasterOutput,
	setBoothLevel as setMonitorBoothLevel,
	setBoothSignalMode as setMonitorBoothSignalMode,
	reapplyBoothGainFromMaster,
	setAlignmentMode as setMonitorAlignmentMode,
	setHeadDelayMs as setMonitorHeadDelay,
	setHeadphoneOutputMode as setMonitorOutputMode,
	setMasterDelayMs as setMonitorMasterDelay,
	setMultichannelMonitorActive,
	splitCueChosenByOperator,
	wirePracticeBlendIntoMasterPath,
	wireSplitCableIntoMasterPath
} from '$lib/player/headphones';
import {
	_assertKeyShift,
	assertKeyShiftPitch,
	camelotKeysAreCompatible,
	composeStretchSemitones,
	deriveKeySyncNudge,
	deriveKeySyncSemitones,
	deriveKeySyncStatus,
	deriveKeySyncTargetManualShift,
	effectiveCamelotKey,
	isKeySyncMode,
	keySyncAudibleCamelotKey,
	keySyncKey,
	keySyncKeyIsGuess,
	keySyncLeaderDeck,
	keySyncModeMismatch,
	keyShiftLadder,
	masterTempoSemitones,
	parseCamelotKey,
	refineKeySyncStatus
} from '$lib/player/key/camelot';
import type { CamelotKey, KeyLadderRow, KeySyncMode, KeySyncStatus } from '$lib/player/key/camelot';
import { abandonDeckRoll, clearDeckRoll, executeDeckRoll } from '$lib/rb/deck-roll-commands';
import { clearDeckSlipHold, createDeckSlipHoldPortForAudioEngine, deckSlipHoldKind, executeSetSlip, notePauseHold, pauseHoldExitsLoop, pressSlipHotCue, recordSlipTempoBoundary, releaseSlipHotCue, slipHiddenPositionAt, takePauseHold } from '$lib/rb/deck-slip-hold';
import { createDeckRollPortForAudioEngine, type DeckRollPort } from '$lib/rb/deck-roll-engine-port';
import { masterCeilingMultiplier, setMasterCeiling } from '$lib/rb/master-attenuator';
import { dropMasterStages, wireMasterStages } from '$lib/rb/master-stages';
import {
	disarmSafetyLoopOnExplicitExit,
	exactBeatLoopRangeMs,
	loopEndpointsWithinDurationMs,
	activeLoopSafetySlot,
	safetyLoopToEngage,
	playbackReachedSafetyLoopOut,
	quantizedLoopEndpointsMs,
	gridSeekDecisionMs, loopGridBeats,
	quantizedPositionMs,
	rememberedLoop,
	replaceMatchingSafetyLoopSnapshot,
	resolvedLoopState,
	shiftLiveBeatLoopRangeMs,
	snappedPositionMs,
	targetWithinShiftedLiveLoopMs
} from '$lib/player/transport/loops';
import {
	_positionForSegment,
	pausedSeekClock,
	clampSeekTargetMs,
	commonSyncScheduleTimes,
	deckReachedEnd,
	decodedTransportDurationMs,
	normalizeEngagedLoopPositionSec,
	normalizeScheduledTransportEntrySec,
	pendingSyncWaitTarget,
	playResumePositionSec,
	processorOnsetLeadSec,
	projectedLoopAwareTransportPosition,
	projectedTransportPosition,
	safeSyncScheduleTime,
	safeTransportScheduleTime,
	scheduleOffsetStages,
	autoCueRestartSec, stretchScheduleChange,
	supersedingScheduleTime
} from '$lib/player/transport/schedule-math';
export { stretchScheduleChange };
import { createWebAudioPhaseLock } from './phase-lock-webaudio';
import { rustMode } from '$lib/audio-engine/rust-mode.svelte';
import {
	acknowledgePresentedTransportSchedule,
	createPresentedTransportTimeline,
	createSlipAnchor,
	keySyncEffectiveAudibleSemitones,
	keySyncManualShiftBaseline,
	keySyncPreviewAvailable,
	observePresentedTransportTimeline,
	presentedKeyShiftSemitonesAt,
	presentedSlipAnchor,
	rebaseSlipAnchor,
	setPausedTransportTimelineCursor,
	shouldActivateSlip,
	slipAnchorAtProjection,
	slipHiddenPositionSec,
	slipHiddenPositionWithTempoBoundaries,
	slipTempoBoundariesAfterAnchor
} from '$lib/player/transport/presentation';
import type {
	KeySyncEffectiveOffsetSource,
	PresentedTransportObservation,
	PresentedTransportSchedule,
	PresentedTransportTimeline,
	SlipAnchor,
	SlipTempoBoundary
} from '$lib/player/transport/presentation';

import {
	bindAudioEngineStemRouting,
	_deferredStemsWaiting, _drainPendingStemUpgrade, _useDeferredStems,
	_engageHeldNeutralStems,
	_heldOrEngagingStems,
	_landHeldStems,
	_releasePendingStemUpgrade,
	_upgradeDeckStems,
	_withDeckSwap,
	setStemRoutingEngineContext,
	upgradeDeckStemsForTest
} from './audio-engine-stem-routing';
import { deckPlaysOriginalFile } from '$lib/rb/stem-neutral-bypass';

export { upgradeDeckStemsForTest };

// ---------------------------------------------------- extracted re-exports
// T4 S1. The DSP constants moved to player/constants.ts and the Camelot
// algebra to player/key/camelot.ts. Everything they used to export from here
// is re-exported below, so every existing importer of
// $lib/rb/audio-engine.svelte keeps working unchanged.

export { DECK_IDS, ENGINE_DECK_IDS, SHADOW_DECK_IDS, PITCH_RANGES, detachProcessorForDisposal };
export { query, rateDeckTrack, type EngineAddressingRow } from './audio-engine-deck-reads';
export { beatSyncMaxFollowers, planSeekSync, seekSyncMaster, syncChangeRequiresReschedule, syncMayWriteTempo, type SeekSyncPlan };
export type { PitchRange };
export {
	camelotKeysAreCompatible, composeStretchSemitones, deriveKeySyncNudge, deriveKeySyncSemitones, deriveKeySyncTargetManualShift,
	effectiveCamelotKey, keySyncAudibleCamelotKey, masterTempoSemitones, parseCamelotKey
};
export type { CamelotKey, KeyLadderRow, KeySyncMode };
export { keySyncEffectiveAudibleSemitones, keySyncManualShiftBaseline, presentedKeyShiftSemitonesAt };
export { exactBeatLoopRangeMs, loopEndpointsWithinDurationMs, quantizedLoopEndpointsMs, quantizedPositionMs };
export {
	commonSyncScheduleTimes, deckReachedEnd, decodedTransportDurationMs, normalizeEngagedLoopPositionSec, normalizeScheduledTransportEntrySec,
	pendingSyncWaitTarget, playResumePositionSec, processorOnsetLeadSec, projectedLoopAwareTransportPosition, projectedTransportPosition,
	safeSyncScheduleTime, safeTransportScheduleTime, scheduleOffsetStages, supersedingScheduleTime
};
export { pausedSeekClock, clampSeekTargetMs, REAL_CONTEXT_WAIT_CLOCK, waitForAdvancingContextTime, type ContextTimeSource, type ContextWaitClock, presentationTickFailure };
// Headphones live in player/headphones.ts; not re-exported here (avoids pass-through coupling).
export {
	acknowledgePresentedTransportSchedule, createPresentedTransportTimeline, observePresentedTransportTimeline,
	setPausedTransportTimelineCursor
};
export {
	createSlipAnchor, presentedSlipAnchor, rebaseSlipAnchor, shouldActivateSlip, slipHiddenPositionSec, slipHiddenPositionWithTempoBoundaries,
	slipTempoBoundariesAfterAnchor
};
export type { SlipAnchor, SlipTempoBoundary };
export type { PresentedTransportObservation, PresentedTransportSchedule, PresentedTransportTimeline };

// ------------------------------------------------------------ rune stores
// T4 S4: PerformanceState now lives in player/state.svelte.ts; re-exported here for stable imports.

export { deckEffectiveBpm, deckLoadErrors, deckRemainingMs, deckStates, getDeckState, mixerState, pitchRanges };

// Opt-in startup master mute (`?muted=1`), re-exported at the engine barrel so
// the topbar toggle and any test agent reach it on the same import as the rest
// of the player surface. See player/master-mute.svelte.ts.
export { isMasterMuted, setMasterMuted, setAutoGainLiveGuard, deckAutoGain };

// -------------------------------------------- non-reactive audio runtime
// AudioNodes and AudioBuffers stay OUT of $state on purpose: proxying
// native audio objects breaks identity checks and buys nothing reactive.

export type { DeckTransportClock } from '$lib/rb/deck-runtime';

let _ctx: AudioContext | null = null;
let _masterGain: GainNode | null = null;
let _masterAnalyser: AnalyserNode | null = null;
/** AUDFID-03: the live fidelity guard's stereo tap, after the split-cable stage. */
let _fidelityTap: MasterStereoTap | null = null;
let _fidelityLoopStop: (() => void) | null = null;
/** Opt-in startup mute, after every tap and before the room delay. Never bypassed. */
let _masterMuteGain: GainNode | null = null;
/** CUEOUT-14 room delay line: THE last node before the destination, after the
 * mute, so the monitor tap, the meters and the silence belt all sit upstream
 * of it and the phones never pay it. Created by player/headphones.ts, which
 * owns its delayTime; the engine only wires it. */
let _masterDelay: DelayNode | null = null;
let _externalMerger: ChannelMergerNode | null = null, _externalRouteAnalyser: AnalyserNode | null = null; // #1642: taps _externalMerger, which bypasses _masterGain
let _externalRouting: ReadonlyMap<DeckId, number> | null = null, _externalMixerWired = false; // the live deck map, for the silence check; #11690: post-stem USB pairs past every software stage
let _djOutputNodes: AudioNode[] = [];
let _djOutputProfileActive: DjOutputProfile | null = null;
let _rafId: number | null = null;
let _masterDeck: DeckId | null = null;
const _quantizedLaunchAt: Record<DeckId, number | null> = { 1: null, 2: null, 3: null, 4: null };
// $state so a narrow `queryMasterMode()` derived updates on lock/unlock
// without riding every transport tick (PERF-GRID-03).
let _masterMode: MasterMode = $state('auto');
let _masterReason: MasterReason = null;
/** Everything under the master volume: the #1475 ceiling and the issue #10098 master attenuator (master-attenuator.ts). */
function _ceilingGainMultiplier(): number {
	return masterCeilingMultiplier(uiPrefs.master_attenuator_db);
}
/** Monotonic engine-session id, bumped by dispose(). Deck loadTokens cannot
 * carry a guard across a route remount: dispose() installs a fresh
 * `_emptyRuntime()` per deck whose loadToken restarts at 0, so a token
 * captured before disposal compares equal again after the same number of
 * loads in the NEW session (discussion_r3919692507 P1 BLOCKING). This counter
 * never repeats a value, so anything that captures it at entry can tell
 * "still my session" from "a different session that happens to look like
 * mine" after any await. */
let _engineSession = 0;

/** The actual AudioContext state, not a transport-state inference. */
export function audioContextState(): AudioContextState | 'uninitialized' {
	return _ctx?.state ?? 'uninitialized';
}
const _rt: Record<DeckId, _DeckRuntime> = {
	1: _emptyRuntime(),
	2: _emptyRuntime(),
	3: _emptyRuntime(),
	4: _emptyRuntime()
};

function _abandonRoll(deck: DeckId): void { abandonDeckRoll(_deckRollPort, deck); }

let _deckRollPort: DeckRollPort;

/**
 * Channel level meter reading, taken POST-TRIM, POST-EQ, POST-FADER (issue
 * #3529) through an AudioWorklet tap: level, peak, segment count, clip latch.
 *
 * REPLACED `peekDeckMeter`, which returned `Math.min(1, rms * 5.5)`: linear
 * amplitude against a magic constant, no dB scale, no ballistics, and tapped
 * BEFORE `trim`, so it responded to neither the trim knob nor the EQ and
 * could never show clipping. Every number now comes from `meter-math`.
 *
 * The AnalyserNode itself stays where it is: `captureDeckAudio` wants raw
 * deck output for its diagnostic FFT snapshot, a legitimate use of it.
 */
/** Deck id to its channel meter tap. This module owns the deck mapping so
 * meter-tap stays deck-agnostic and reusable for a master meter. */
const _meterTaps: Record<DeckId, MeterTap | null> = { 1: null, 2: null, 3: null, 4: null };

export function peekDeckMeterReading(deck: DeckId): MeterReading {
	const tap = _meterTaps[deck];
	if (_rt[deck].nodes === null || tap === null) return SILENT_METER_READING;
	return readMeterTap(tap, meterClockMs());
}

/** True when this deck plays through a ?extroute= output, past the crossfader. */
export function isDeckExternallyRouted(deck: DeckId): boolean {
	return _externalRouting?.has(deck) ?? false;
}

/** Commanded gain from this deck to the internal master bus, with the live
 * ?extroute= map and master ceiling (0 for a routed deck). The trim stage also
 * multiplies in the deck's auto gain (`trimStageGain`), so this does too, or
 * the watchdog's source gate would expect more signal than the bus carries
 * (Codex P1, PR #6829). */
export function deckMasterBusGain(deck: DeckId): number {
	return masterBusPathGain(mixerState, deck, _externalRouting, _ceilingGainMultiplier(), _externalMixerWired, uiPrefs.trim_range_db) * autoGainLinear(deck);
}

/** Test seam: live channel-fader gain after setFader, null when the graph is absent. */
export function peekDeckFaderGain(deck: DeckId): number | null {
	const nodes = _rt[deck].nodes;
	if (nodes === null) return null;
	return nodes.fader.gain.value;
}
/** Test seam: post-fader gain node for sidechain keying (echo-out tail duck). */
export const peekDeckChannelFader = (deck: DeckId): GainNode | null => _rt[deck].nodes?.fader ?? null;
/** BASSCLASH-17102: the deck's pre-EQ trim output, tapped by the live bass clash detector; null with no web graph. */
export const peekDeckTrimTap = (deck: DeckId): { context: AudioContext; node: GainNode } | null => { const node = _rt[deck].nodes?.trim; return _ctx === null || node === undefined ? null : { context: _ctx, node }; };
registerWebAudioDeckStrips((deck) => _rt[deck].nodes); // WAVE-EQ-16447: waveforms follow this engine's real strip (getFrequencyResponse)

/** Master output level. The tap, the silent fallback and the "what does red
 * mean here" contract all live in meter-tap.ts; the engine supplies only the
 * clock, so the barrel stays the one import edge a meter component needs. */
export function peekMasterMeterReading(): MeterReading {
	return masterMeterReading(meterClockMs());
}

/** SET-12 / CUEOUT-14: set-recorder tap or room delay line (player/headphones.ts owns delayTime). */
export function masterMixTapPoint(build: boolean): { context: AudioContext; node: GainNode } | null {
	if (build) _ensureGraph();
	return _ctx && _masterGain && { context: _ctx, node: _masterGain };
}

export function masterDelayNode(): DelayNode | null {
	return _masterDelay;
}

/** Re-exported so a meter component can tell a genuinely broken meter
 * (worklet failed to arm) apart from a genuinely silent bus. See
 * meter-tap.ts's metersUnavailable/UNAVAILABLE_METER_READING. */
export { metersUnavailable, onMetersUnavailableChange };

export function deckTransportClock(deck: DeckId): DeckTransportClock {
	const presentation = _rt[deck].presentation;
	return {
		source: presentation.presented_active ? 'audio_output' : 'paused_cursor',
		presentation_context_time_s: presentation.last_presentation_context_time_s,
		desired_revision: presentation.desired_revision,
		presented_revision: presentation.presented_revision
	};
}

/** See {@link estimateDeckPcmBytes} in deck-audio-snapshot.ts for the accounting. */
export function deckPcmEstimatedBytes(): number {
	return estimateDeckPcmBytes(
		DECK_IDS.map((deck) => ({
			audioBuffer: _rt[deck].audioBuffer,
			stemsReady: deckStates[deck].stems.status === 'ready' && !_deferredStemsWaiting(deck), // PERFMODE-17229
			mixWorkletCopy:
				_rt[deck].audioBuffer !== null && deckStates[deck].stems.playback !== 'stems',
			pendingStemUpgrade: _rt[deck].pendingStemUpgrade !== null
		}))
	);
}
export const deckMixBuffer = (deck: DeckId): AudioBuffer | null => _rt[deck].audioBuffer; // read-only, for the silence watchdog's source-PCM gate (#4030)
bindAudioEngineSilenceProbes({
	deckRuntime: (deck) => _rt[deck],
	graph: () => ({
		ctx: _ctx,
		masterAnalyser: _masterAnalyser,
		externalRouteAnalyser: _externalRouteAnalyser,
		profile: _djOutputProfileActive,
		externallyRouted: _externalRouting,
		masterCeilingGain: _ceilingGainMultiplier(), externalMixerWired: _externalMixerWired
	})
});

// ---------------------------------------------------------------- _helpers

/** AGENT-30: each deck's presented playhead with the AudioContext time it was presented at; steps set ahead on that clock. */
const _positionAnchor: Record<DeckId, RecordedAnchor | null> = { 1: null, 2: null, 3: null, 4: null };
const _steps = new ScheduledSteps(() => _ctx?.currentTime ?? null);
const _applyTrimGain = (deck: DeckId): void => applyTrimStage(_rt[deck].nodes, mixerState.channels[deck].trim, deck, _setParam);
registerAutoGainApplier(_applyTrimGain); // AUTOGAIN-02: a published auto gain reaches this deck's trim stage
registerTrimRangeApplier(() => DECK_IDS.forEach(_applyTrimGain)); // #10108: a TRIM range change re-applies every trim stage

function _setParam(param: AudioParam, value: number): void {
	if (_ctx === null) throw new Error('audio graph not initialised');
	param.setTargetAtTime(value, _ctx.currentTime, PARAM_SMOOTH_S);
}

// -------------------------------------------- external mixer routing
// Opt-in via URL query `?extroute=1:1,2:7` -- comma-separated `deck:usbLeft`
// pairs, where usbLeft is the 1-based LEFT channel of a stereo pair on the
// selected multichannel output device (e.g. DJM mixer over USB: 1 -> USB 1/2
// -> mixer CH1, 7 -> USB 7/8 -> mixer CH4). Routed decks keep trim/EQ/fader
// but bypass the in-app crossfader and master bus: summing and crossfading
// belong to the hardware mixer. Unrouted decks stay on the internal master,
// which in this mode feeds ONLY the headphone monitor.

/** Bug #58: one controller owns the retry chain for this engine lifetime. */
const _graphRebuildRetryController = createGraphRebuildRetryController({
	deckIds: DECK_IDS,
	runtime: (deck) => _rt[deck],
	state: (deck) => deckStates[deck],
	contextState: () => _ctx?.state ?? 'uninitialized',
	autoPlayEnabled: () => uiPrefs.auto_play_enabled,
	setStretchAddModuleTimeoutMs,
	resetStretchAddModuleTimeoutMs,
	injectStretchAddModuleFailures,
	recreateGraphKeepingDecks: _recreateGraphKeepingDecks,
	resumeContext: async () => {
		await _resumeContext();
	},
	createPresentedTransportTimeline,
	recordUnexpectedPause,
	withPauseOrigin,
	recordDeckStopOf,
	recordPerfEvent,
	recordProcessorFailure: _recordProcessorFailure,
	markEngineRecoveryStop,
	play: (deck) => engine.play(deck)
});

/** Issue #2155: new AudioContext plus re-attached decks after output position stall. */
function rebuildAudioGraphKeepingDecks(): Promise<void> {
	return _graphRebuildRetryController.rebuildAudioGraphKeepingDecks();
}

/** Bug #58 fault drill (agent parity: IPC `drillGraphRebuild`). */
export function drillGraphRebuild(input: { fail_add_module: number }): Promise<void> {
	return _graphRebuildRetryController.drillGraphRebuild(input);
}

/** Bug #58: which decks are waiting on a rebuild retry. */
export function reattachingDecks(): DeckId[] {
	return _graphRebuildRetryController.reattachingDecks();
}

/** TEST-ONLY: shorten or control the retry schedule. Returns the restore. */
export function _configureGraphRebuildRetriesForTests(input: {
	delaysMs?: readonly number[];
	sleep?: (ms: number) => Promise<void>;
}): () => void {
	return _graphRebuildRetryController.configureRetryPolicy(input);
}

/** TEST-ONLY: read the AUDFID-03 master tap handle (iopin-12-fidelity-tap-teardown). */
export function _fidelityTapForTests(): MasterStereoTap | null {
	return _fidelityTap;
}

async function _recreateGraphKeepingDecks(): Promise<void> {
	await recreateFromEngineAccess({
		decks: DECK_IDS,
		runtime: (deck) => _rt[deck],
		state: (deck) => deckStates[deck],
		releasePendingStemUpgrade: (deck) => _releasePendingStemUpgrade(_rt[deck]),
		detachProcessor: (deck) => detachProcessorForDisposal(_rt[deck]),
		disarmInstrumentation: () => disarmContextInstrumentation(),
		muteNode: () => _masterMuteGain,
		disposeResources: ({ processors, nodes }) =>
			disposeAudioResources({
				rafId: _rafId,
				processors,
				nodes: [...nodes, ..._djOutputNodes],
				masterGain: _masterGain,
				context: _ctx
			}),
		resetGraphState: () => _resetGraphState(disposeHeadphoneMonitor),
		ensureGraph: () => _ensureGraph(),
		resetPresentation: (deck, positionSec) => {
			_rt[deck].presentation = createPresentedTransportTimeline(positionSec);
			_rt[deck].scheduler = SCHEDULER_IDLE;
		},
		attachProcessor: (deck, processor, buffer, latencySec) => {
			const rt = _rt[deck];
			rt.processor = processor;
			rt.audioBuffer = buffer;
			rt.latencySec = latencySec;
		},
		processorFailed: (deck, processor, error) => {
			if (_rt[deck].processor === processor) _recordProcessorFailure(deck, error);
		},
		schedulePlayingDeck: async (snap, ctx) => {
			await _scheduleDeck(
				snap.deck,
				ctx.currentTime,
				snap.positionSec,
				true,
				snap.tempoRatio,
				snap.masterTempoEnabled,
				snap.loop,
				snap.keyShiftSemitones,
				undefined
			);
		},
		maybeUpgradeStems: (snap, buffer, ctx) => {
			if ((snap.stemsReady || snap.stemsLoading) && snap.stableId.length > 0) {
				void _upgradeDeckStems(snap.deck, snap.stableId, _rt[snap.deck].loadToken, ctx, buffer);
			}
		}
	});
}

/** Drop graph-scoped handles before the next `_ensureGraph()`; unregister dropped context (PERFMODE-14). Rebuild: disposeHeadphoneMonitor; failed build: not (IOPIN-12). */
function _resetGraphState(releaseHeadphones: () => void): void {
	releaseHeadphones();
	if (_ctx !== null) unregisterAudioContext(_ctx);
	_rafId = null;
	_masterGain = null; dropMasterStages(mixerState); registerEqVoicingApplier(null);
	_fidelityTap?.disconnect();
	_fidelityTap = null;
	void (_fidelityLoopStop?.(), _fidelityLoopStop = null);
	releaseMasterMeterTap();
	attachMasterMuteNode(null);
	_masterMuteGain = _masterDelay = null;
	_externalMerger = _externalRouteAnalyser = _externalRouting = null; _externalMixerWired = false; clearExternalRoutingLive();
	_djOutputNodes = [];
	_djOutputProfileActive = null;
	clearDjOutputResolution();
	_ctx = null; _steps.cancelAll(); for (const deck of DECK_IDS) _positionAnchor[deck] = null; // a retired context takes its steps and its clock pairings with it (Codex + Sol #7594)
	setStemRoutingEngineContext(_ctx);
	notifyPerformanceArmedContextReset();
	resetMasterSilenceWatch();
	resetPresentationClockStall();
}

/** Page query string for IOPIN-12 / level handoff; safe under node unit bundles (no bare `location`). */
function _pageLocationSearch(): string {
	// Node unit bundles use platform `node`: only `globalThis.window` / `globalThis.location`
	// exist (installWindow, real-engine-rig). Prefer window over a stale globalThis.location
	// object tests may have seeded before installWindow runs.
	const g = globalThis as {
		window?: { location?: { search?: string } };
		location?: { search?: string };
	};
	if (typeof g.window?.location?.search === 'string') return g.window.location.search;
	if (typeof g.location?.search === 'string') return g.location.search;
	return '';
}

/** IOPIN-12: release whatever a throwing `_ensureGraph()` built, deck nodes included,
 * and close its context. Loaded processors are untouched: none exists before a graph. */
function _discardFailedGraph(): void {
	const failed = _ctx;
	const nodes: AudioNode[] = [..._djOutputNodes];
	for (const deck of DECK_IDS) {
		const deckNodes = _rt[deck].nodes;
		if (deckNodes !== null) nodes.push(...Object.values(deckNodes).filter((node): node is AudioNode => node !== null));
		_rt[deck].nodes = null;
		_meterTaps[deck] = null;
	}
	if (_masterMuteGain !== null) nodes.push(_masterMuteGain);
	if (_masterDelay !== null) nodes.push(_masterDelay);
	disarmContextInstrumentation();
	const closing = disposeAudioResources({ rafId: _rafId, processors: [], nodes, masterGain: _masterGain, context: failed });
	_resetGraphState(releaseHeadphoneGraphOfFailedBuild);
	void closing.catch((error: unknown) => recordPerfEvent('audio-graph-discard-failed', `failed graph teardown: ${String(error)}`, null, 'error'));
}

function _ensureGraph(): AudioContext {
	if (typeof window === 'undefined') {
		throw new Error('AudioEngine requires a browser AudioContext (no SSR usage)');
	}
	if (_ctx !== null) return _ctx;
	try {
		// Construction options travel through ONE named constant so a future
		// user-facing buffer/latency setting has a single place to write to.
		_ctx = new AudioContext(AUDIO_CONTEXT_OPTIONS);
		setStemRoutingEngineContext(_ctx);
		registerAudioContext(_ctx);
		stampContextDeviceFloors(_ctx);
		watchOutputDevice(); // off the press path; rows read the remembered answer
		// A context that is allowed to start running immediately never fires
		// statechange, so the build stamp above already caught it; one that starts
		// suspended is re-stamped the moment it runs, whichever path resumed it.
		// The watchdog owns that re-stamp AND every non-running state: suspended,
		// interrupted and closed used to fall through in silence, which is how
		// Wed 2 Sep 2026 cost ~24 minutes of audio with nothing on screen.
		armAudioContextWatchdog(
			_ctx,
			() => DECK_IDS.some((deck) => deckStates[deck].playing),
			rebuildAudioGraphKeepingDecks,
			(state) => handleAudioContextStateChange(state, DECK_IDS.map((deck) => deckStates[deck]), _ensureRaf)
		);
		setPlayingPositionReader(() =>
			DECK_IDS.filter((d) => deckStates[d].playing).map((d) => ({
				deck: d,
				position_ms: deckStates[d].position_ms,
				decoded_duration_ms: deckStates[d].duration_ms,
				metadata_duration_ms: _rt[d].metadataDurationMs
			}))
		);
		_masterGain = _ctx.createGain();
		_masterGain.gain.value = mixerState.master * _ceilingGainMultiplier();
		// Silence watchdog tap: an AnalyserNode with nothing downstream is a pure
		// observer, and it sits BEFORE _masterMuteGain so `?muted=1` is not a dropout.
		_masterGain.connect((_masterAnalyser = _ctx.createAnalyser()));
		// Issues #10095 / #10098 / #10113 (master-stages.ts): the speakers and meter take `masterOut` (MONO / STEREO), the decks feed the TALK OVER duck.
		const { masterOut, deckInput } = wireMasterStages({ ctx: _ctx, masterGain: _masterGain, mixer: mixerState, prefs: uiPrefs, reapplyMasterGain: () => _masterGain !== null && _setParam(_masterGain.gain, mixerState.master * _ceilingGainMultiplier()) });
		resetMasterSilenceWatch(); resetPresentationClockStall();
		// Silence belt for headless test agents (`?muted=1`): the LAST node before
		// the destination, so a mute is one gain value and every node upstream --
		// decks, EQ, crossfader, analysers, headphone monitor -- keeps running
		// identically. See player/master-mute.svelte.ts.
		_masterMuteGain = _ctx.createGain();
		attachMasterMuteNode(_masterMuteGain);
		_masterDelay = createMasterDelayNode(_ctx);
		const ext = resolveExternalRouting({ search: _pageLocationSearch(), mode: uiPrefs.mixer_mode, outputs: uiPrefs.external_outputs }); const { resolved: perfRouting, routing: perfMap, mirror: perfRoutingMirror } = resolveEngineAudioRouting(mixerState.audio_output_mode, _ctx.destination.maxChannelCount, ext.source === 'url' && ext.routing !== null ? new Map(ext.routing) : null); _externalMixerWired = perfRouting.external_mixer_wired;
		// IOPIN-12: a djio request on an output with < 4 channels plays stereo master.
		const djio = resolveDjOutputProfile(parseDjOutputProfile(_pageLocationSearch()), _ctx.destination.maxChannelCount);
		// Issue #16021: a URL ?djio= beats the saved external map for this load (URL ?extroute= + ?djio= still throws below).
		const { routing, source, profile: djioProfile, saved_routing_yielded_to_djio: yieldedToDjio } = resolveOutputTopologyPrecedence({ external: { routing: perfMap ?? ext.routing, source: ext.source ?? (perfMap === null ? null : 'saved') }, profile: djio.profile });
		if (yieldedToDjio) console.warn('[audio-engine] saved external Mixer Mode map not wired: this page load uses ?djio=');
		_djOutputProfileActive = djioProfile;
		const headphones = ensureHeadphoneGraph(_ctx, _masterGain);
		const output = wireAudioOutputTopology({
			context: _ctx,
			routing,
			profile: _djOutputProfileActive,
			masterGain: masterOut,
			masterMuteGain: _masterMuteGain,
			masterDelay: _masterDelay,
			headphoneDelay: headphones.delay
		});
		_externalMerger = output.externalMerger; _externalRouteAnalyser = output.externalRouteAnalyser; _externalRouting = routing; setExternalRoutingLive({ routing, source, output_channels: _ctx.destination.maxChannelCount, yielded_to_djio: yieldedToDjio });
		_djOutputNodes = output.ownedNodes;
		attachRoomSpeakersNode(output.roomGain, output.roomTopology); // B2BROOM-01 (#16199)
		setMultichannelMonitorActive(output.multichannelMonitorActive); publishPerformanceAudioRouting(perfRoutingMirror);
		if (routing === null && _djOutputProfileActive === null) {
			wirePracticeBlendIntoMasterPath(masterOut, _masterMuteGain, headphones);
			wireSplitCableIntoMasterPath(_masterGain, _masterMuteGain, headphones);
		}
		_fidelityTap = createMasterStereoTap(_ctx, _masterMuteGain);
		_fidelityLoopStop ??= startFidelityGuardLoop(_fidelityGuard, _reportFidelityGuardFailure);
		// Post-fader channel tap points, one per deck, PLUS one master tap sourced
		// from `_masterGain` itself (post master gain, so the master volume
		// control genuinely moves it - pin 5a5c3b8033d8's still-open half).
		// Collected here and armed after the loop because addModule is async and
		// the graph build is not.
		const meterSources: MeterTapSource[] = [];
		meterSources.push(createMasterMeterSource(masterOut));
		meterSources.push(
			...buildDeckChannelGraph({
				ctx: _ctx,
				mixerState,
				masterGain: deckInput,
				externalMerger: _externalMerger,
				routing, externalMixerBypass: _externalMixerWired, eqVoicing: uiPrefs.eq_voicing,
				cueSum: headphones.cueSum,
				xfGainFor: liveCrossfaderGainFor,
				onDeck: (deck, nodes, tap) => {
					_rt[deck].nodes = nodes;
					_meterTaps[deck] = tap;
				}
			})
		);
		void ensureStretchWorkletReady(_ctx).catch((error: unknown) => {
			recordPerfEvent(
				'stretch-worklet-preload-failed',
				`Signalsmith worklet did not become ready during graph build: ${String(error)}`
			);
		});
		armXrunSentinel(_ctx);
		armDeckMeters(_ctx, meterSources);
		publishDjOutputResolution(djio, (message, dismissMs, groupKey) => pushToast(message, 'warn', dismissMs, undefined, {}, groupKey));
		return _ctx;
	} catch (error) {
		// IOPIN-12: `_ctx !== null` is the early return above, so a half-built graph
		// kept here hands every later load a context with no deck nodes ("load: deck
		// N audio graph is missing") for the rest of the page session.
		_discardFailedGraph();
		throw error;
	}
}
function _applyCrossfader(x = mixerState.crossfader, at: number | null = null): void {
	for (const deck of DECK_IDS) {
		const nodes = _rt[deck].nodes; if (nodes === null) continue;
		const gain = liveCrossfaderGainFor(mixerState.channels[deck].assign, x); if (at === null) _setParam(nodes.xf.gain, gain); else nodes.xf.gain.setTargetAtTime(gain, at, PARAM_SMOOTH_S); // AGENT-30: a step starts on `at`
	}
}
onCrossfaderCurveLawChange(() => _applyCrossfader()); // Issue #9771: a curve change re-applies at once
function _applyChannelFaders(): void { for (const deck of DECK_IDS) { const nodes = _rt[deck].nodes; if (nodes !== null && _ctx !== null && _ctx.currentTime >= _handoverUntilSec[deck]) _setParam(nodes.fader.gain, liveChannelFaderGainFor(mixerState.channels[deck].fader)); } }
onChannelFaderCurveLawChange(() => _applyChannelFaders()); // Issue #9773: preserve an active handover, re-apply every other fader.
/** Listener-facing KEY SYNC plan for UI, agents and the follow pass, from the
 * exact control and presented-audio sources, never a possibly stale deck field.
 * `masterDeck` is the LEADER: the deck's KEY SYNC target, else MASTER (KEYSYNC-01). */
export interface KeySyncPreview {
	masterDeck: DeckId;
	targetManualShiftSemitones: number;
	deltaSemitones: number;
}

/** DECKUX-34: 'following' only once the PRESENTED shift sits on the current target. */
export function keySyncStatus(deck: DeckId): KeySyncStatus {
	return refineKeySyncStatus(deriveKeySyncStatus(deck, deckStates), keySyncPreview(deck)?.deltaSemitones ?? null);
}

/** KEYSYNC-01 ladder: every shift -6..+6 for `deck` against `target`'s
 * audible key, or null when either deck has no loaded parseable key. Shared
 * by the chevron menu and the agent snapshot (`key_options`). */
export function keyShiftOptions(deck: DeckId, target: DeckId): KeyLadderRow[] | null {
	if (deck === target) throw new RangeError(`key options: deck ${deck} cannot target itself`);
	const source = deckStates[deck];
	const leader = deckStates[target];
	const leaderKey = keySyncAudibleCamelotKey(
		keySyncKey(leader),
		leader.pitch,
		leader.master_tempo_enabled,
		leader.key_shift_semitones
	);
	if (source.stable_id === null || leader.stable_id === null || parseCamelotKey(keySyncKey(source)) === null || parseCamelotKey(leaderKey) === null) return null;
	return keyShiftLadder(keySyncKey(source), leaderKey);
}

/** Return null only when an input or output-presented plan is unavailable. */
export function keySyncPreview(deck: DeckId): KeySyncPreview | null {
	if (!DECK_IDS.includes(deck)) throw new RangeError(`KEY SYNC deck must be within 1..4, got ${deck}`);
	const source = deckStates[deck];
	const masterDeck = source.key_sync_target ?? (rustMode.enabled ? (DECK_IDS.find((d) => deckStates[d].is_master) ?? null) : _masterDeck);
	if (masterDeck === null || masterDeck === deck) return null;
	const master = deckStates[masterDeck];
	const sourceKey = keySyncKey(source);
	const masterKey = keySyncKey(master);
	if (
		source.stable_id === null ||
		master.stable_id === null ||
		parseCamelotKey(sourceKey) === null ||
		parseCamelotKey(masterKey) === null ||
		keySyncModeMismatch(sourceKey, masterKey, source.key_sync_mode)
	) {
		return null;
	}
	const sourceInput = _keySyncSource(deck);
	const masterInput = _keySyncSource(masterDeck);
	if (!keySyncPreviewAvailable(sourceInput) || !keySyncPreviewAvailable(masterInput)) return null;
	const baseline = keySyncManualShiftBaseline(sourceInput);
	const masterAudibleRounded = Math.round(keySyncEffectiveAudibleSemitones(masterInput));
	const targetManualShiftSemitones = deriveKeySyncTargetManualShift(
		sourceKey,
		masterKey,
		keySyncEffectiveAudibleSemitones(sourceInput),
		masterAudibleRounded,
		baseline,
		source.key_sync_mode
	);
	return { masterDeck, targetManualShiftSemitones, deltaSemitones: targetManualShiftSemitones - baseline };
}

/** True while the rAF-driven presentation clock has not caught up to the last
 * acknowledged schedule. Read this, never `st.transport_pending`, when gating a
 * transport mutation: the state flag also folds in reanchor ramps. */
function _presentationPending(rt: _DeckRuntime): boolean {
	return rt.presentation.desired_revision !== rt.presentation.presented_revision;
}

// ./audio-engine-guards (pure functions, no engine state) - re-exported here
// so external importers and the bundled unit tests keep one import site.
import {
	nextPlayingMaster,
	assertDeckLoadConsistency,
	type DeckReplacementActivity,
	assertDeckReplacementAllowed,
	DeckReplacementBlockedError,
	loadCandidateCanPublish,
	assertPausedMasterSelectionAllowed,
	pausedMasterSelectionBlockers,
	masterSwitchFollowers,
	naturalEndNeedsRevisionedStop,
	transportNeedsScheduledMutation,
	type TransportMutationActivity,
	KEY_SHIFT_RAMP_DURATION_SEC,
	KEY_SHIFT_RAMP_STEP_SEC,
	KEY_SHIFT_RAMP_MAX_CENTS,
	planKeyShiftRamp,
	type KeyShiftRampStep,
	planKeyShiftMutation,
	type KeyShiftMutationPlan,
	applyPausedDeckControlSettings,
	type DeckControlSettings,
	type PausedDeckControlUpdate
} from './audio-engine-guards';
import { createDeckVocalsSink } from './deck-vocals-sink';
import { applyTrackKeyFields } from './deck-key-fields';
import { runAutomaticMasterElection, runAutomaticRejoin as _automaticRejoinRunner } from './automatic-handoff-runners';
import {
	AUTOMATIC_HANDOFF_REASONS,
	electMaster,
	HANDOFF_TICK_MS,
	LEVEL_HANDOFF_IDLE,
	masterHandoffMessage,
	automaticElectionHeld,
	autoPlayYieldsNow,
	stepLiveLevelHandoff,
	reportLevelHandoffFailure,
	type LevelHandoffState,
	type LevelHandoffStep,
	type MasterElectionInput
} from './master-election';
export {
	nextPlayingMaster,
	assertDeckLoadConsistency,
	type DeckReplacementActivity,
	assertDeckReplacementAllowed,
	DeckReplacementBlockedError,
	loadCandidateCanPublish,
	assertPausedMasterSelectionAllowed,
	pausedMasterSelectionBlockers,
	masterSwitchFollowers,
	naturalEndNeedsRevisionedStop,
	transportNeedsScheduledMutation,
	type TransportMutationActivity,
	KEY_SHIFT_RAMP_DURATION_SEC,
	KEY_SHIFT_RAMP_STEP_SEC,
	KEY_SHIFT_RAMP_MAX_CENTS,
	planKeyShiftRamp,
	type KeyShiftRampStep,
	planKeyShiftMutation,
	type KeyShiftMutationPlan,
	applyPausedDeckControlSettings,
	type DeckControlSettings,
	type PausedDeckControlUpdate
};

/** The synchronous refusal engine.load starts with, for a caller that must
 * know a load will be refused before it does anything irreversible (the
 * dispatcher silences a sounding audition only for a load this accepts). */
export function assertDeckLoadAllowed(deck: DeckId): void {
	_assertCurrentDeckReplacementAllowed(deck);
}

function _assertCurrentDeckReplacementAllowed(deck: DeckId): void {
	const st = deckStates[deck];
	const rt = _rt[deck];
	assertDeckReplacementAllowed(deck, {
		playing: st.playing,
		audible: st.audible,
		transportPending: st.transport_pending,
		controlActive: rt.controlActive,
		pendingScheduleCount: rt.pending.length,
		scheduleIntentCount: rt.scheduleIntentCount
	});
}

/** CUES-9967: arm the active memory loop into the deck's safety slot. A track
 * with no active loop leaves the slot untouched. */
function _armActiveLoop(st: DeckState, durationMs: number): boolean {
	const slot = activeLoopSafetySlot(st.anlz?.cues, durationMs);
	if (slot === null) return false;
	st.safety_loop = slot;
	return true;
}

function _requireLoaded(deck: DeckId, op: string): { st: DeckState; rt: _DeckRuntime } {
	const rt = _rt[deck];
	const st = deckStates[deck];
	if (rt.processor === null && _graphRebuildRetryController.isReattaching(deck)) {
		throw new Error(`${op}: deck ${deck} is re-attaching after an audio engine restart; try again shortly`);
	}
	if (rt.processor === null || rt.durationSec <= 0 || st.stable_id === null) {
		throw new Error(`${op}: no track loaded on deck ${deck}`);
	}
	return { st, rt };
}

function _durationSec(deck: DeckId): number {
	const rt = _rt[deck];
	if (rt.processor === null || rt.durationSec <= 0) {
		throw new Error(`deck ${deck} has no decoded processor buffers`);
	}
	return rt.durationSec;
}

function _setPausedPosition(deck: DeckId, positionMs: number): void {
	const { st, rt } = _requireLoaded(deck, '_setPausedPosition');
	if (st.playing || st.audible || rt.controlActive || rt.pending.length > 0) {
		throw new Error(`_setPausedPosition: deck ${deck} transport is not paused`);
	}
	if (deckSlipHoldKind(deck) === 'pause') _clearSlip(deck); // #9970: an explicit move beats the hidden head
	const clock = pausedSeekClock(positionMs, rt.durationSec * 1000);
	setPausedTransportTimelineCursor(rt.presentation, clock.start_offset_sec, rt.durationSec);
	st.position_ms = clock.position_ms; notePositionSample(deck, st, performance.now());
	rt.startOffsetSec = clock.start_offset_sec;
	rt.startCtxTime = _ctx?.currentTime ?? 0;
}

function _quantizeGrid(st: DeckState): readonly AnlzBeat[] | null {
	const beats = st.anlz?.beatgrid?.beats;
	return effectiveQuantize(st) && beats !== undefined ? beats : null;
}

function _assignMaster(deck: DeckId | null, reason?: MasterReason, levels?: { masterDb: number; toDb: number | null }): void {
	// Every master change is a performance event (the maintainer, Tue 27 Oct 2026), the level handoff with its levels.
	if (deck !== _masterDeck) {
		recordPerfEvent('master-handoff', masterHandoffMessage(_masterDeck, deck, reason ?? 'restore', levels), deck, 'info');
		_levelHandoff = LEVEL_HANDOFF_IDLE; // a new master earns its own unbroken beat of quiet
	}
	_masterDeck = deck;
	if (reason !== undefined) _masterReason = reason;
	for (const candidate of DECK_IDS) deckStates[candidate].is_master = candidate === deck;
	_queueKeySyncFollow();
}

// KEY SYNC follow (DECKUX-34): one coalesced, diff-gated pass per master/control/presented change.
let _keySyncFollowQueued = false;
function _queueKeySyncFollow(): void {
	if (_keySyncFollowQueued) return;
	_keySyncFollowQueued = true;
	queueMicrotask(() => {
		_keySyncFollowQueued = false;
		for (const deck of DECK_IDS.filter((d) => deriveKeySyncStatus(d, deckStates) === 'following')) {
			void _applyKeySyncFollow(deck).catch((error: unknown) => {
				_disarmKeySync(deck);
				pushToast(`KEY SYNC deck ${deck} turned off - could not follow the master: ${error instanceof Error ? error.message : String(error)}`, 'error');
			});
		}
	});
}

/** No plan yet (live deck before presentation) waits for the next presented revision. */
async function _applyKeySyncFollow(deck: DeckId): Promise<void> {
	if (_rt[deck].keyShiftRampTargetSemitones !== null) return;
	const plan = keySyncPreview(deck);
	if (plan !== null && plan.targetManualShiftSemitones !== _desiredKeyShiftSemitones(deck)) await _setDeckKeyShift(deck, plan.targetManualShiftSemitones);
}

function _disarmKeySync(deck: DeckId): void {
	deckStates[deck].key_sync_enabled = false;
	_rt[deck].keySyncBaselineSemitones = null;
}

function _ownedMaster(): DeckId | null {
	return _masterDeck;
}

/** Master that can actually drive Beat Sync phase. */
function _syncClockMaster(): DeckId | null {
	return _masterDeck !== null && deckStates[_masterDeck].playing ? _masterDeck : null;
}

function _syncMaster(): DeckId | null {
	return _syncClockMaster();
}

/** Playing master that can phase-lock. A gridless one is none, so later tempo and seek stay on free transport. */
export { _beatSyncMaster as beatSyncMasterDeck };
function _beatSyncMaster(): DeckId | null {
	const master = _syncClockMaster();
	return master === null ? null : beatSyncClockMaster(master, deckStates[master]);
}

function _clearSyncError(deck: DeckId): void {
	deckStates[deck].sync_error = null;
}

function _electionInput(): MasterElectionInput {
	return {
		crossfader: mixerState.crossfader,
		master: mixerState.master,
		decks: DECK_IDS.map((id) => {
			const st = deckStates[id];
			const ch = mixerState.channels[id];
			return {
				id,
				loaded: st.stable_id !== null,
				playing: st.playing,
				beat_sync_enabled: effectiveBeatSync(st),
				fader: ch.fader,
				trim: ch.trim,
				assign: ch.assign
			};
		})
	};
}

function _electPlayingMaster(options?: { force?: boolean; reason?: MasterReason; to?: DeckId; levels?: { masterDb: number; toDb: number | null } }): DeckId | null {
	if (automaticElectionHeld({ locked: _masterMode === 'locked', force: options?.force === true, planOwnsDecks: autoPlayYieldsNow() })) return _masterDeck;
	const previous = _masterDeck, next = options?.to ?? electMaster(_electionInput()), reason = options?.reason ?? 'master-left';
	_assignMaster(next, reason, options?.levels);
	// Automatic handoff re-joins playing followers (same as setDeckMaster). Queued
	// on the shared sync claim so a later load/seek/tempo is not overwritten.
	if (AUTOMATIC_HANDOFF_REASONS.has(reason) && previous !== null && next !== null && next !== previous && deckStates[next].playing) {
		_bumpReanchorOperation(next);
		void _automaticRejoinRunner(async () => {
			if (_masterDeck !== next || !deckStates[next].playing) return;
			const followers = masterSwitchFollowers(next, deckStates).filter((d) => effectiveBeatSync(deckStates[d]));
			if (handoverMixesWithoutBeatSync(deckStates[next], followers.length)) return _mixWithoutBeatSync(next, followers, pushToast, recordPerfEvent, _clearSyncError); // PLAY-28
			await _synchronizeFollowers(next, followers, { reanchorDecks: new Set(followers), quietPlanRefusal: true });
		}).catch((e: unknown) => e instanceof BeatSyncPhaseLockError ? _toastUnlocked(e) : pushToast(`Beat Sync re-join to deck ${next} failed: ${e instanceof Error ? e.message : String(e)}`, 'error')); // PLAY-27
	}
	return next;
}

/** Level handoff (master-handoff.ts): the master stays below -30 dB for one beat
 * while another playing deck is above -20 dB, measured after EQ, filter and stems.
 * Runs on every mixer change, play/pause and a 100 ms tick; a locked master never moves here. */
let _levelHandoff: LevelHandoffState = LEVEL_HANDOFF_IDLE, _lastHandoffCheckMs = -Infinity, _levelHandoffQueued = false;
// Bumped by every manual MASTER command; a queued level election from an older generation stands down.
let _levelHandoffGeneration = 0;
function _maybeHandoffOnAir(nowMs: number = performance.now()): void {
	_lastHandoffCheckMs = nowMs;
	const master = _masterDeck;
	const step = _stepLevelHandoff(nowMs);
	if (step.handoffTo === null || master === null || _levelHandoffQueued) return;
	// The election itself waits its turn under the all-deck + sync claim and is decided
	// again there from the live levels and the unbroken hold (a recovery while queued
	// cancels it; the loudest deck at that moment wins), so a MASTER/lock command in
	// flight is never overtaken by the frame loop.
	_levelHandoffQueued = true;
	const generation = _levelHandoffGeneration;
	void runAutomaticMasterElection(async () => {
		_levelHandoffQueued = false;
		if (generation !== _levelHandoffGeneration || _masterDeck !== master || _masterMode === 'locked') return;
		const due = _stepLevelHandoff(performance.now());
		if (due.handoffTo !== null) _electPlayingMaster({ reason: 'master-left', to: due.handoffTo, levels: due });
	}).catch((e: unknown) => { _levelHandoffQueued = false; reportLevelHandoffFailure(master, e, recordPerfEvent, pushToast); });
}

/** One step of the level hold from the live mixer, stored as the current hold. */
function _stepLevelHandoff(nowMs: number): LevelHandoffStep {
	// The page URL is the boundary; tests that drive the engine stand in a page with an empty query.
	const extrouteQuery = extrouteQueryFor(_externalRouting); // issue #10119: URL or saved Mixer Mode map
	const live = { master: _masterDeck, locked: _masterMode === 'locked', state: { decks: deckStates, mixer: mixerState }, masterMuted: isMasterMuted(), extrouteQuery };
	const step = stepLiveLevelHandoff(_levelHandoff, live, DECK_IDS, nowMs);
	_levelHandoff = step.state;
	return step;
}

/** A master that stops, plays out or unloads always hands off, locked or not, and the lock goes with it. */
function _handOffStoppedMaster(reason: MasterReason): void {
	if (_masterMode === 'locked') _masterMode = 'auto';
	_electPlayingMaster({ force: true, reason });
}

/** `syncMayWriteTempo` against LIVE state, for the writes that outlive the
 * command that planned them. Deliberately reads `_masterDeck` and the deck's
 * BEAT SYNC flag at the moment of the call: a captured copy is exactly the bug
 * this guards (issue #1134). Effective, not raw, so a lit-but-inert BEAT SYNC
 * on a gridless deck, or a gridless master, does not count as sync ownership. */
function _syncOwnsFollowerTempo(deck: DeckId): boolean {
	const master = _masterDeck;
	return syncMayWriteTempo(deck, effectiveBeatSync(deckStates[deck]), master === null ? null : beatSyncClockMaster(master, deckStates[master]));
}

function _reanchorRampPending(rt: _DeckRuntime): boolean {
	return (
		rt.reanchorRampOwnerGeneration !== null &&
		rt.reanchorRampOwnerGeneration === rt.reanchorOperationGeneration
	);
}

function _bumpReanchorOperation(deck: DeckId): number {
	const rt = _rt[deck];
	const previous = rt.reanchorOperationGeneration;
	rt.reanchorOperationGeneration = previous + 1;
	if (rt.reanchorRampOwnerGeneration !== null && rt.reanchorRampOwnerGeneration <= previous) {
		rt.reanchorRampOwnerGeneration = null;
	}
	return rt.reanchorOperationGeneration;
}

function _reanchorOperationIsCurrent(deck: DeckId, generation: number): boolean {
	return _rt[deck].reanchorOperationGeneration === generation;
}

function _claimReanchorRampOwner(deck: DeckId, generation: number): void {
	_rt[deck].reanchorRampOwnerGeneration = generation;
}

function _releaseReanchorRampOwner(deck: DeckId, generation: number): void {
	const rt = _rt[deck];
	if (rt.reanchorRampOwnerGeneration === generation) rt.reanchorRampOwnerGeneration = null;
}

function _bumpKeyShiftRampOperation(deck: DeckId): number {
	const rt = _rt[deck];
	rt.keyShiftRampGeneration += 1;
	return rt.keyShiftRampGeneration;
}

function _keyShiftRampOperationIsCurrent(deck: DeckId, generation: number): boolean {
	return _rt[deck].keyShiftRampGeneration === generation;
}

function _handleAudibleTransition(deck: DeckId, wasAudible: boolean, audible: boolean): void {
	void wasAudible;
	void audible;
	const st = deckStates[deck];
	if (_masterDeck === deck && !st.playing) {
		_handOffStoppedMaster('master-left');
	} else if (_masterMode === 'auto' && _masterDeck === null && st.playing) {
		_electPlayingMaster({ reason: 'first-claim' });
	}
	_maybeHandoffOnAir();
}

/** Disconnect for synchronous silence, then let the worklet transfer its
 * retained PCM back and mark itself finished (see StretchDeckProcessor.dispose's
 * docstring). Every path that retires a processor must call this, not just
 * `.disconnect()`: `.disconnect()` alone leaves the retired worklet and its
 * PCM alive until the whole AudioContext is torn down. */
function _retireProcessor(processor: _DeckProcessor): void {
	processor.disconnect();
	void processor.dispose().catch(() => {
		// Retirement already proceeds regardless of outcome; dispose() still
		// closes the MessagePort in its finally block even on rejection.
	});
}

function _recordProcessorFailure(deck: DeckId, error: unknown): void {
	const st = deckStates[deck];
	const rt = _rt[deck];
	const message = error instanceof Error ? error.message : String(error);
	const positionMs = st.position_ms;
	const decodedDurationMs = st.duration_ms;
	const metadataDurationMs = rt.metadataDurationMs;
	const failedProcessor = rt.processor;
	rt.processor = null;
	if (failedProcessor !== null) _retireProcessor(failedProcessor);
	_releasePendingStemUpgrade(rt); // STEM-4756: the cleared deck is at rest, so a held bundle would otherwise land on a deck with no track
	rt.audioBuffer = null;
	rt.durationSec = 0;
	rt.latencySec = 0;
	rt.pending = [];
	rt.scheduleIntentCount = 0; // STEM-4806: an in-flight load must still swap after processor failure
	rt.scheduleIntentEpoch += 1; // ...and the intents that reset zeroed must not decrement again when they unwind
	rt.controlActive = false;
	rt.controlLoop = null;
	rt.controlTempoRatio = 1;
	rt.controlMasterTempoEnabled = true;
	rt.controlKeyShiftSemitones = 0;
	rt.presentation = createPresentedTransportTimeline(0);
	rt.scheduler = SCHEDULER_IDLE;
	if (rt.desiredActive || st.playing) recordDeckStopOf(st, 'engine'); // PLAY-18
	rt.desiredActive = false;
	recordUnexpectedPause({
		cause: 'worklet-error',
		deck,
		position_ms: positionMs,
		context_state: _ctx?.state ?? 'uninitialized',
		decoded_duration_ms: decodedDurationMs,
		metadata_duration_ms: metadataDurationMs,
		cause_error: error
	});
	withPauseOrigin('worklet', () => {
		_clearLoadedTrackState(st);
		st.processor_error = message;
		st.sync_error = message;
	});
}

/** Q1: `_scheduleDeck` from a press path - the stamp rides, nothing else moves.
 * `keep` = the tempo/loop/key arguments a press never overrides, so each one
 * stays the deck's standing intent. */
function _schedulePress(
	deck: DeckId,
	when: ScheduleWhen,
	inputSec: number | ((effectiveWhen: number) => number),
	active: boolean,
	pressT0Ms: number | undefined
): Promise<number> {
	const keep = undefined;
	return _scheduleDeck(deck, when, inputSec, active, keep, keep, keep, keep, pressT0Ms);
}

async function _scheduleDeck(
	deck: DeckId,
	when: ScheduleWhen,
	inputSec: number | ((effectiveWhen: number) => number),
	active: boolean,
	tempoRatio?: number,
	masterTempoEnabled?: boolean,
	loop?: LoopState | null,
	keyShiftSemitones?: number,
	pressT0Ms?: number,
	reanchorGeneration?: number,
	keyRampGeneration?: number
): Promise<number> {
	const scheduleSession = _engineSession;
	const isCurrent = (): boolean => scheduleSession === _engineSession;
	if (!isCurrent()) throw new Error(`_scheduleDeck: engine session changed before deck ${deck} scheduled`);
	_reverse.assertScheduleAllowed(deck); // DECKUX-16907: a forward schedule while REV plays is refused by name
	const rt = _rt[deck];
	const expectedLoadToken = rt.loadToken;
	const expectedProcessor = rt.processor;
	const predecessor = rt.scheduleTail;
	let release!: () => void;
	if (!active) {
		const st = deckStates[deck];
		notePlayingFallingEdge({
			was_active: rt.desiredActive, origin: readPauseOrigin(),
			deck,
			position_ms: st.position_ms,
			duration_ms: st.duration_ms,
			metadata_duration_ms: rt.metadataDurationMs,
			processor_error: st.processor_error,
			context_state: _ctx?.state ?? 'uninitialized'
		});
	}
	if (!active && rt.desiredActive) recordDeckStopOf(deckStates[deck]); // PLAY-18: the same falling edge, with its cause
	rt.desiredActive = active;
	// LATENCY-01: optimistic play glyph; LATENCY-02 armed launch keeps triangle until commit.
	deckStates[deck].playing = _quantizedLaunchAt[deck] !== null && active ? false : active;
	rt.scheduleIntentCount += 1;
	const intentEpoch = rt.scheduleIntentEpoch;
	rt.scheduleTail = new Promise<void>((resolve) => {
		release = resolve;
	});
	await predecessor;
	try {
		if (!isCurrent()) throw new Error(`_scheduleDeck: engine session changed before deck ${deck} was scheduled`);
		if (rt.loadToken !== expectedLoadToken || rt.processor !== expectedProcessor) {
			throw new Error(`_scheduleDeck: deck ${deck} changed while the command was queued`);
		}
		return await _scheduleDeckSerial(
			deck,
			when,
			inputSec,
			active,
			tempoRatio,
			masterTempoEnabled,
			loop,
			keyShiftSemitones,
			pressT0Ms,
			reanchorGeneration,
			keyRampGeneration
		);
	} catch (error) {
		// Reconcile the optimistic write to the STANDING intent, not to the value
		// it had before: a newer command may already have superseded this one, and
		// rolling back to a stale value would clobber it. A processor failure and
		// a mid-queue reload both reset desiredActive to false first, so this
		// lands on "not playing" for a genuinely failed start.
		if (isCurrent()) {
			deckStates[deck].playing =
				_quantizedLaunchAt[deck] !== null && rt.desiredActive ? false : rt.desiredActive;
		}
		throw error;
	} finally {
		if (rt.scheduleIntentEpoch === intentEpoch) rt.scheduleIntentCount -= 1; // a processor failure already zeroed this intent (PRRT_kwDOSEvNd861fh4r)
		release();
	}
}

async function _observeLiveProcessorLatency(
	deck: DeckId,
	processor: _DeckProcessor
): Promise<void> {
	let liveLatencySec: number;
	try {
		liveLatencySec = await processor.latencySec();
	} catch (error) {
		// The deck was unloaded or the processor torn down while a diagnostic
		// query was in flight. Recorded, never swallowed - a read that keeps
		// failing means the instrument has gone blind.
		recordPerfEvent('processor-latency-read-failed', String(error), deck);
		return;
	}
	const rt = _rt[deck];
	if (rt.processor !== processor) return; // deck moved on; this reading is not its
	if (Math.abs(liveLatencySec - rt.latencySec) <= 1e-9) return;
	recordPerfEvent(
		'processor-latency-drift',
		`deck ${deck} processor latency moved ${rt.latencySec}s -> ${liveLatencySec}s; ` +
			'schedules and logged offsets before this point used the stale value',
		deck
	);
	rt.latencySec = liveLatencySec;
}

async function _scheduleDeckSerial(
	deck: DeckId,
	when: ScheduleWhen,
	inputSec: number | ((effectiveWhen: number) => number),
	active: boolean,
	tempoRatio: number | undefined,
	masterTempoEnabled: boolean | undefined,
	loop: LoopState | null | undefined,
	keyShiftSemitones: number | undefined,
	pressT0Ms: number | undefined,
	reanchorGeneration?: number,
	keyRampGeneration?: number
): Promise<number> {
	const scheduleSession = _engineSession;
	const isCurrent = (): boolean => scheduleSession === _engineSession;
	if (!isCurrent()) throw new Error(`_scheduleDeck: engine session changed before deck ${deck} was scheduled`);
	const { st, rt } = _requireLoaded(deck, '_scheduleDeck');
	_commitPendingIfDue(deck);
	const processor = rt.processor;
	if (processor === null) throw new Error(`_scheduleDeck: deck ${deck} processor is missing`);
	if (_ctx === null) throw new Error('_scheduleDeck: audio graph not initialised');
	const scheduleContextTime = _ctx.currentTime;
	// Q1: the SAME clock read the row reports, so both halves of
	// input_to_audible_ms meet at one instant instead of overlapping.
	const pressToScheduleMs = measurePressToScheduleMs(pressT0Ms, deck);
	const processorLeadSec = _transportLeadSec(deck);
	const minimumSafeWhen = safeTransportScheduleTime(scheduleContextTime, processorLeadSec);
	const latestPending = rt.pending[rt.pending.length - 1] ?? null;
	const latestPendingStart = latestPending?.startContextTime ?? null;
	const earliestWhen = supersedingScheduleTime(minimumSafeWhen, latestPendingStart, minimumSafeWhen);
	const requestedWhen = typeof when === 'function' ? when(earliestWhen) : when;
	const safeRequestedWhen = Math.max(requestedWhen, minimumSafeWhen);
	// Re-anchor and key-shift ramps are sequences of future DSP steps. Treating each tail
	// step as a superseding command pulls it back onto the first step's time
	// (min(requested, pending)), so every step fires at once, the
	// phase-compensation shortfall is never consumed, and a 1.00 -> 1.10
	// master rate leaves the ~10 ms offset LATENCY-06 exists to remove
	// (issue #5993 / #4071). A later ramp step has no earlier pending to
	// replace: pass null so the requested offset stands.
	const pendingBoundary =
		(reanchorGeneration !== undefined || keyRampGeneration !== undefined) &&
		latestPendingStart !== null &&
		safeRequestedWhen > latestPendingStart
			? null
			: latestPendingStart;
	const effectiveWhen = supersedingScheduleTime(
		safeRequestedWhen,
		pendingBoundary,
		minimumSafeWhen
	);
	// LATENCY-03: scheduled_offset_ms is THE number the Class A budget turns on,
	// and it is a value this function never returns to a caller. Captured HERE,
	// downstream of both clamps (the minimumSafeWhen floor and the superseding
	// pending boundary), from the same const handed to processor.schedule below.
	// Emitted after the ack, so the log write never sits on the path it measures.
	const scheduleStages = scheduleOffsetStages({
		contextTimeSec: scheduleContextTime,
		requestedWhenSec: requestedWhen,
		effectiveWhenSec: effectiveWhen,
		processorLeadSec,
		processorLatencySec: rt.latencySec,
		baseLatencySec: _ctx.baseLatency,
		outputLatencySec: outputLatencyIfDevice(_ctx.outputLatency),
		masterDelayMs: mixerState.headphones.master_delay_ms,
		active,
		...(pressToScheduleMs === undefined ? {} : { pressToScheduleMs })
	});
	const row = scheduleRowFacts(scheduleStages, _ctx.state, pressT0Ms);
	const scheduledTempoRatio = tempoRatio ?? latestPending?.tempoRatio ?? rt.controlTempoRatio;
	const scheduledMasterTempoEnabled =
		masterTempoEnabled ?? latestPending?.masterTempoEnabled ?? rt.controlMasterTempoEnabled;
	const scheduledKeyShiftSemitones =
		keyShiftSemitones ?? latestPending?.keyShiftSemitones ?? rt.controlKeyShiftSemitones;
	assertKeyShiftPitch(scheduledKeyShiftSemitones);
	const scheduledLoop = loop === undefined ? st.loop : loop;
	const requestedInputSec =
		typeof inputSec === 'function' ? inputSec(effectiveWhen) : inputSec;
	const scheduledInputSec = normalizeScheduledTransportEntrySec(
		requestedInputSec,
		rt.durationSec,
		scheduledLoop,
		active
	);
	const transition = stepScheduler(rt.scheduler, { type: 'command', command: active ? { kind: 'play', positionSec: scheduledInputSec, tempoRatio: scheduledTempoRatio } : { kind: 'pause', positionSec: scheduledInputSec }, nowContextTime: scheduleContextTime, processorLeadSec, requestedContextTime: safeRequestedWhen, resolvedContextTime: effectiveWhen });
	rt.scheduler = transition.state;
	const revision = applySchedulerCommandEffects(transition.effects, `_scheduleDeck: deck ${deck}`).revision;
	try {
		await processor.schedule(
			effectiveWhen,
			stretchScheduleChange(
				scheduledInputSec,
				active,
				scheduledTempoRatio,
				scheduledMasterTempoEnabled,
				scheduledKeyShiftSemitones,
				scheduledLoop
			)
		);
	} catch (error) {
		if (isCurrent() && rt.processor === processor) _recordProcessorFailure(deck, error);
		throw error;
	}
	if (!isCurrent()) throw new Error(`_scheduleDeck: engine session changed before deck ${deck} acknowledged`);
	if (rt.processor !== processor) {
		throw new Error(`_scheduleDeck: deck ${deck} processor was replaced before acknowledgement`);
	}
	if (
		reanchorGeneration !== undefined &&
		!_reanchorOperationIsCurrent(deck, reanchorGeneration)
	) {
		return scheduledInputSec;
	}
	if (
		keyRampGeneration !== undefined &&
		!_keyShiftRampOperationIsCurrent(deck, keyRampGeneration)
	) {
		return scheduledInputSec;
	}
	recordPerfTiming(row.kind, scheduleStages, deck, row.labels);
	// LATENCY-03: rt.latencySec is a snapshot taken once at load, but Signalsmith
	// re-reads both latency terms from WASM at the end of every configure() and
	// latency() returns their live sum - so the library self-tracks and our copy
	// does not. Nothing reconfigures today; the point is that when something
	// does, the instrument must not keep quoting a dead number. Fire-and-forget
	// so it costs the transport path nothing: the row above carries the value
	// this schedule actually used, and the check that follows heals the snapshot
	// for the next one and shouts if it moved.
	void _observeLiveProcessorLatency(deck, processor);
	acknowledgePresentedTransportSchedule(rt.presentation, {
		revision,
		active,
		loop: scheduledLoop,
		startContextTime: effectiveWhen,
		startPositionSec: scheduledInputSec,
		tempoRatio: scheduledTempoRatio,
		masterTempoEnabled: scheduledMasterTempoEnabled,
		keyShiftSemitones: rt.keyShiftRampTargetSemitones ?? scheduledKeyShiftSemitones
	});
	st.pitch = scheduledTempoRatio;
	st.master_tempo_enabled = scheduledMasterTempoEnabled;
	st.loop = scheduledLoop === null ? null : { ...scheduledLoop };
	st.last_loop = rememberedLoop(scheduledLoop, st.last_loop);
	st.playing = _quantizedLaunchAt[deck] !== null ? false : rt.desiredActive;
	recordSlipTempoBoundary(rt, effectiveWhen, scheduledTempoRatio);
	rt.pending = rt.pending.filter((pending) => pending.startContextTime < effectiveWhen);
	rt.pending.push({
		active,
		loop: scheduledLoop === null ? null : { ...scheduledLoop },
		startContextTime: effectiveWhen,
		startPositionSec: scheduledInputSec,
		tempoRatio: scheduledTempoRatio,
		masterTempoEnabled: scheduledMasterTempoEnabled,
		keyShiftSemitones: scheduledKeyShiftSemitones
	});
	st.transport_pending =
		rt.presentation.presented_revision !== rt.presentation.desired_revision ||
		_reanchorRampPending(rt);
	_commitPendingIfDue(deck);
	_ensureRaf();
	_frameBackstop.wake(_ctx, effectiveWhen + masterDelaySeconds(mixerState.headphones.master_delay_ms));
	return scheduledInputSec;
}

function _applyPausedDeckControlSettings(
	st: DeckState,
	rt: _DeckRuntime,
	update: PausedDeckControlUpdate
): DeckControlSettings {
	const next = applyPausedDeckControlSettings(
		{
			tempoRatio: rt.controlTempoRatio,
			masterTempoEnabled: rt.controlMasterTempoEnabled,
			keyShiftSemitones: rt.controlKeyShiftSemitones
		},
		update
	);
	rt.controlTempoRatio = next.tempoRatio;
	rt.controlMasterTempoEnabled = next.masterTempoEnabled;
	rt.controlKeyShiftSemitones = next.keyShiftSemitones;
	st.pitch = next.tempoRatio;
	st.master_tempo_enabled = next.masterTempoEnabled;
	_queueKeySyncFollow();
	return next;
}

/** Apply a validated key transposition through the same revisioned Signalsmith
 * schedule path as tempo and Master Tempo. A paused deck stores the next DSP
 * value; a live deck preserves its presented transport projection. */
async function _setDeckKeyShift(deck: DeckId, keyShiftSemitones: number): Promise<void> {
	const { st, rt } = _requireLoaded(deck, 'set key shift');
	_assertKeyShift(keyShiftSemitones);
	const plan = planKeyShiftMutation(
		{
			playing: st.playing,
			audible: st.audible,
			controlActive: rt.controlActive,
			presentationPending: _presentationPending(rt),
			pendingScheduleCount: rt.pending.length,
			scheduleIntentCount: rt.scheduleIntentCount
		},
		rt.desiredActive,
		keyShiftSemitones
	);
	if (plan.kind === 'immediate') {
		if (plan.publishedKeyShiftSemitones === null) {
			throw new Error('immediate key shift plan omitted its public value');
		}
		st.key_shift_semitones = plan.publishedKeyShiftSemitones;
		_applyPausedDeckControlSettings(st, rt, {
			keyShiftSemitones: plan.publishedKeyShiftSemitones
		});
		return;
	}
	if (_ctx === null) throw new Error('set key shift: audio graph not initialised');
	const fromSemitones =
		rt.pending[rt.pending.length - 1]?.keyShiftSemitones ?? rt.controlKeyShiftSemitones;
	const steps = planKeyShiftRamp(fromSemitones, keyShiftSemitones);
	const generation = _bumpKeyShiftRampOperation(deck);
	rt.keyShiftRampTargetSemitones = keyShiftSemitones;
	st.key_shift_semitones = keyShiftSemitones;
	const rampStart = _futureScheduleTime(deck);
	try {
		for (const step of steps) {
			if (!_keyShiftRampOperationIsCurrent(deck, generation)) return;
			await _scheduleDeck(
				deck,
				rampStart + step.offsetSec,
				(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
				plan.active,
				undefined,
				undefined,
				undefined,
				step.keyShiftSemitones,
				undefined,
				undefined,
				generation
			);
		}
	} finally {
		if (_keyShiftRampOperationIsCurrent(deck, generation)) {
			rt.keyShiftRampTargetSemitones = null;
		}
	}
}

function _desiredKeyShiftSemitones(deck: DeckId): number {
	const rt = _rt[deck];
	return (
		rt.keyShiftRampTargetSemitones ??
		rt.pending[rt.pending.length - 1]?.keyShiftSemitones ??
		rt.controlKeyShiftSemitones
	);
}

function _keySyncSource(deck: DeckId): KeySyncEffectiveOffsetSource {
	const st = deckStates[deck];
	if (rustMode.enabled) {
		return {
			audible: false,
			transportPending: false,
			pendingMutation: false,
			control: {
				tempoRatio: st.pitch,
				masterTempoEnabled: st.master_tempo_enabled,
				keyShiftSemitones: st.key_shift_semitones
			},
			presentation: createPresentedTransportTimeline(0)
		};
	}
	const rt = _rt[deck];
	return {
		audible: st.audible,
		transportPending: st.transport_pending,
		pendingMutation: rt.pending.length > 0 || rt.scheduleIntentCount > 0,
		control: {
			tempoRatio: rt.controlTempoRatio,
			masterTempoEnabled: rt.controlMasterTempoEnabled,
			keyShiftSemitones: rt.controlKeyShiftSemitones
		},
		presentation: rt.presentation
	};
}

function _clearSlip(deck: DeckId): void {
	const st = deckStates[deck];
	st.slip_active = false;
	st.slip_position_ms = null;
	_rt[deck].slipAnchor = null;
	_rt[deck].slipTempoBoundaries = [];
	clearDeckSlipHold(deck);
	_abandonRoll(deck);
}

function _activateSlip(
	deck: DeckId,
	anchor: SlipAnchor,
	boundaries: readonly SlipTempoBoundary[] = [],
	{ allowPaused = false }: { allowPaused?: boolean } = {}
): void {
	const { st, rt } = _requireLoaded(deck, 'activate SLIP');
	if (!shouldActivateSlip(st.playing || allowPaused, st.slip_enabled)) {
		throw new Error('SLIP can only activate on a playing deck with SLIP enabled');
	}
	rt.slipAnchor = createSlipAnchor(anchor);
	rt.slipTempoBoundaries = boundaries.map((boundary) => ({ ...boundary }));
	st.slip_active = true;
	st.slip_position_ms = rt.slipAnchor.startPositionSec * 1000;
}

function _updateSlipPosition(deck: DeckId): void {
	const st = deckStates[deck];
	const anchor = _rt[deck].slipAnchor;
	if (!st.slip_active || anchor === null || _reverse.isReversing(deck)) return;
	if (!st.playing && deckSlipHoldKind(deck) === 'pause' && _ctx !== null) {
		st.slip_position_ms = slipHiddenPositionAt(_rt[deck], _ctx.currentTime) * 1000; // #9970: the hidden head runs on while slip-paused
		return;
	}
	if (!st.playing) {
		_clearSlip(deck);
		return;
	}
	const presentedAt = _rt[deck].presentation.last_presentation_context_time_s;
	if (presentedAt === null) return;
	st.slip_position_ms = slipHiddenPositionAt(_rt[deck], presentedAt) * 1000;
}

/** Resume an active SLIP loop through the same acknowledged processor and
 * revision timeline used by ordinary transport mutations. */
async function _resumeSlip(deck: DeckId): Promise<void> {
	const { st, rt } = _requireLoaded(deck, 'resume SLIP');
	const anchor = rt.slipAnchor;
	if (!st.slip_active || anchor === null) throw new Error('resume SLIP requires an active hidden playhead');
	if (!st.playing) throw new Error('resume SLIP requires a playing deck');
	if (_ctx === null) throw new Error('resume SLIP: audio graph not initialised');
	const blend = prepareSlipReturnBlend({ context: _ctx, runtime: rt, isStemProcessor: rt.processor instanceof AlignedStemDeckProcessor, processorCrossfadesSeeks: rt.processor instanceof StretchDeckProcessor, oldPositionSecAt: (t) => _projectPositionAt(deck, t), loop: st.loop?.engaged ? { startSec: st.loop.in_ms / 1000, endSec: st.loop.out_ms / 1000 } : null, tempoRatio: rt.controlTempoRatio });
	let blendOutcome: SlipReturnBlendOutcome | null = null;
	await _scheduleDeck(
		deck,
		_futureScheduleTime(deck),
		(effectiveWhen) => ((blendOutcome = blend.arm(effectiveWhen)), slipHiddenPositionAt(rt, effectiveWhen)),
		true,
		undefined,
		undefined,
		null
	);
	if (blendOutcome !== 'blended' && blendOutcome !== 'hard:processor-crossfades') console.warn(`deck ${deck} slip return hard seek: ${String(blendOutcome)}`);
	_clearSlip(deck);
}

const _deckSlipHoldPort = createDeckSlipHoldPortForAudioEngine({ deckStates, futureScheduleTime: _futureScheduleTime, projectPositionAt: _projectPositionAt, tempoAt: _tempoAt, durationSec: _durationSec, activateSlip: (deck, anchor, boundaries) => _activateSlip(deck, anchor, boundaries), resumeSlip: _resumeSlip, clearSlip: _clearSlip, abandonRoll: _abandonRoll, requireLoaded: _requireLoaded, log: console.info });
const _reverse = createDeckReverseController({ deckState: (deck) => deckStates[deck], context: () => _ctx, media: (deck) => { const { rt } = _requireLoaded(deck, 'setReverse'); if (rt.audioBuffer === null || rt.nodes === null) throw new Error(`REV: deck ${deck} has no decoded mix`); return { audioBuffer: rt.audioBuffer, durationSec: rt.durationSec, tempoRatio: rt.controlTempoRatio, output: rt.nodes.analyser }; }, scheduleTime: _futureScheduleTime, projectPositionAt: _projectPositionAt, scheduleForward: (deck, at, positionSec, active) => withPauseOrigin('command', () => _scheduleDeck(deck, at, positionSec, active)), parkAt: _setPausedPosition, notePosition: (deck) => notePositionSample(deck, deckStates[deck], performance.now()), ensureFrames: _ensureRaf, slip: { activate: _activateSlip, hiddenPositionAt: (deck, at) => slipHiddenPositionAt(_rt[deck], at), recordTempo: (deck, at, ratio) => recordSlipTempoBoundary(_rt[deck], at, ratio), clear: _clearSlip } }); // DECKUX-16907: REV voice (deck-reverse.ts)
_deckRollPort = createDeckRollPortForAudioEngine({ deckStates, requireLoaded: _requireLoaded, phaseGrid: requirePhaseCapableBeatGrid, currentPosSec: _currentPosSec, getCtx: () => _ctx, futureScheduleTime: _futureScheduleTime, scheduleDeck: _scheduleDeck, slipHiddenPositionAt: (rt, t) => slipHiddenPositionAt(rt as _DeckRuntime, t), clearSlip: _clearSlip, resumeSlip: _resumeSlip });

function _commitPendingIfDue(deck: DeckId): void {
	if (_ctx === null) return;
	const rt = _rt[deck];
	while (
		rt.pending.length > 0 &&
		_ctx.currentTime >= rt.pending[0].startContextTime
	) {
		const pending = rt.pending.shift();
		if (pending === undefined) throw new Error(`deck ${deck} pending schedule queue underflow`);
		rt.startCtxTime = pending.startContextTime;
		rt.startOffsetSec = pending.startPositionSec;
		rt.controlActive = pending.active;
		rt.controlLoop = pending.loop === null ? null : { ...pending.loop };
		rt.controlTempoRatio = pending.tempoRatio;
		rt.controlMasterTempoEnabled = pending.masterTempoEnabled ?? true;
		rt.controlKeyShiftSemitones = pending.keyShiftSemitones ?? 0;
		if (pending.active && _quantizedLaunchAt[deck] !== null) {
			deckStates[deck].playing = true;
			_quantizedLaunchAt[deck] = null;
		}
	}
}

function _projectPositionAt(deck: DeckId, when: number): number {
	if (_ctx === null) throw new Error('_projectPositionAt: audio graph not initialised');
	const rt = _rt[deck];
	_commitPendingIfDue(deck);
	return _positionForSegment(_controlSegmentAt(rt, when), when, rt.durationSec);
}

function _transportLeadSec(deck: DeckId): number {
	return processorOnsetLeadSec(_rt[deck].latencySec);
}

bindAudioEngineStemRouting({
	deckRuntime: _rt,
	getContext: () => _ctx,
	retireProcessor: _retireProcessor,
	recordProcessorFailure: _recordProcessorFailure,
	transportLeadSec: _transportLeadSec,
	commitPendingIfDue: _commitPendingIfDue,
	reanchorRampPending: _reanchorRampPending,
	launchArmed: (deck) => _quantizedLaunchAt[deck] !== null
});
setStemRoutingEngineContext(_ctx);

function _assertUniformProcessorBlock(
	deck: DeckId,
	latencySec: number,
	sampleRateHz: number
): void {
	if (!Number.isFinite(sampleRateHz) || sampleRateHz <= 0) {
		throw new RangeError(`sampleRateHz must be finite and positive, got ${sampleRateHz}`);
	}
	const toleranceSec = 1 / sampleRateHz;
	for (const other of DECK_IDS) {
		if (other === deck) continue;
		const otherRuntime = _rt[other];
		if (otherRuntime.processor === null) continue;
		if (Math.abs(otherRuntime.latencySec - latencySec) <= toleranceSec) continue;
		throw new Error(
			`deck ${deck} processor reports ${latencySec}s latency but loaded deck ${other} ` +
				`reports ${otherRuntime.latencySec}s. latency() equals the STFT block for this ` +
				'processor, so a mixed fleet means mixed onset ramps, and a beat-sync group ' +
				'launched at one shared instant would smear its first beat. Block configuration ' +
				'must be global (see STRETCH_BLOCK_MS), never per deck.'
		);
	}
}

function _futureScheduleTime(deck: DeckId): number {
	if (_ctx === null) throw new Error('_futureScheduleTime: audio graph not initialised');
	const minimumSafeWhen = safeTransportScheduleTime(_ctx.currentTime, _transportLeadSec(deck));
	const rt = _rt[deck];
	const latestPending = rt.pending[rt.pending.length - 1] ?? null;
	return supersedingScheduleTime(
		minimumSafeWhen,
		latestPending?.startContextTime ?? null,
		minimumSafeWhen
	);
}

function _tempoAt(deck: DeckId, contextTime: number): number {
	return _controlSegmentAt(_rt[deck], contextTime).tempoRatio;
}

/**
 * Commit every quantized launch whose time has come. A launch only flips `playing` when something reads its deck's clock,
 * which is the rAF tick while the tab is visible. In a hidden tab nothing does, so the armed flag lapses with `playing`
 * still false and the plan runner reads a launched deck as stopped. Decisions that run in the background call this first.
 */
export function commitDueQuantizedLaunches(): void {
	for (const deck of DECK_IDS) _commitPendingIfDue(deck);
}

/**
 * Transport position read from the AUDIO CLOCK rather than the rAF-published
 * mirror in `deckStates[deck].position_ms`.
 *
 * That mirror only advances inside `_tick`, which runs on requestAnimationFrame
 * and which the browser stops entirely while the tab is in the background. Any
 * decision that must keep being made while the user is on another tab has to
 * read the clock directly, or it silently stalls: the mirror freezes at
 * whatever it last published, so derived remaining-time never enters its
 * trigger window and nothing ever fires. AutoPlay's end-of-track handoff is
 * exactly that shape, and stopped the set dead at the current track whenever
 * the user tabbed away.
 *
 * This is a READ for decisions only. `_currentPosSec` stays unpublished to
 * DeckState while audio is active, per its own contract: the UI must keep
 * showing the PRESENTED position, which trails this one by output latency.
 * A paused deck has no running clock, so its published cursor is the truth -
 * the same split `_scheduleSeek` already makes.
 */
export function deckAudioClockPositionMs(deck: DeckId): number {
	const st = deckStates[deck];
	if (!st.playing) return st.position_ms;
	return _currentPosSec(deck) * 1000;
}

/** The control clock's now, in context seconds, or null before the graph exists. */
export function audioContextNowSec(): number | null {
	return _ctx?.currentTime ?? null;
}

/**
 * Where a deck's transport will be at context instant `when`, and its rate
 * there, read through the same segment schedule the deck's own sync uses. A
 * linear extrapolation from now is wrong across a fractional loop or a seek
 * already queued inside the lead, so a preview that must land on the master's
 * beat reads the schedule at its own start instant instead.
 */
export function deckMasterAtContextSec(
	deck: DeckId,
	when: number
): { positionSec: number; tempoRatio: number } {
	if (_ctx === null) throw new Error('deckMasterAtContextSec: audio graph not initialised');
	return { positionSec: _projectPositionAt(deck, when), tempoRatio: _tempoAt(deck, when) };
}

/** DECKMOVE-01 deck move: the instant each deck's fader handover automation ends (0 = none). */
const _handoverUntilSec: Record<DeckId, number> = { 1: 0, 2: 0, 3: 0, 4: 0 };
/** Bumps on each `scheduleDeckHandover`; both affected decks share the same value until the next schedule. */
let _handoverGeneration = 0;
const _handoverToken: Record<DeckId, number> = { 1: 0, 2: 0, 3: 0, 4: 0 };

/**
 * DECKMOVE-01 deck move: start a paused, loaded `deck` on the audio clock at the
 * position `source` itself will be at on that instant. The position is read
 * through the source's own segment schedule inside the scheduler, so it is
 * exact for the instant the schedule actually lands (a loop wrap or a queued
 * seek included), never a rAF mirror plus a timer. Returns that instant.
 */
export async function startDeckAlignedTo(deck: DeckId, source: DeckId): Promise<number> {
	const { st } = _requireLoaded(deck, 'startDeckAlignedTo');
	_requireLoaded(source, 'startDeckAlignedTo');
	if (!deckStates[source].playing) throw new Error(`startDeckAlignedTo: source deck ${source} is not playing`);
	if (st.playing) throw new Error(`startDeckAlignedTo: deck ${deck} is already playing`);
	const ctx = await _resumeContext();
	const when = Math.max(safeTransportScheduleTime(ctx.currentTime, _transportLeadSec(deck)), _futureScheduleTime(source));
	let startedAt: number | null = null;
	await _schedulePress(deck, when, (effectiveWhen) => {
		startedAt = effectiveWhen;
		return _projectPositionAt(source, effectiveWhen);
	}, true, undefined);
	if (startedAt === null) throw new Error(`startDeckAlignedTo: deck ${deck} schedule never resolved its start instant`);
	return startedAt;
}

/** DECKMOVE-01: a handover whose start the await chain already passed begins this far ahead of now. */
const HANDOVER_LATE_LEAD_SEC = 0.01;

/**
 * DECKMOVE-01 deck move: fader automation on both channels from `startSec`, the
 * source falling from `level` to 0 while the target rises from 0 to `level`
 * (deck-move.ts handoverCurves: amplitudes sum to `level`, no bump on the
 * identical, sample-aligned audio). A zero duration is a cut. The decks are
 * already phase-locked, so a start the await chain has passed moves to just
 * ahead of now instead of failing half-way; returns the instant it starts.
 */
export function scheduleDeckHandover(from: DeckId, to: DeckId, startSec: number, durationSec: number, level: number): number {
	assertUnitRange('scheduleDeckHandover level', level);
	if (_ctx === null) throw new Error('scheduleDeckHandover: audio graph not initialised');
	const source = _rt[from].nodes, target = _rt[to].nodes;
	if (source === null || target === null) throw new Error(`no_audio_param: deck ${source === null ? from : to} has no fader to hand over`);
	if (!(durationSec >= 0) || !Number.isFinite(startSec)) {
		throw new RangeError(`scheduleDeckHandover: start ${startSec} must be finite and duration ${durationSec} >= 0`);
	}
	const at = Math.max(startSec, _ctx.currentTime + HANDOVER_LATE_LEAD_SEC);
	const gain = liveChannelFaderGainFor(level); // Issue #9773: the curve maps the handover level once
	source.fader.gain.cancelScheduledValues(at);
	target.fader.gain.cancelScheduledValues(at);
	if (durationSec === 0) {
		source.fader.gain.setValueAtTime(0, at);
		target.fader.gain.setValueAtTime(gain, at);
	} else {
		const curves = handoverCurves(gain);
		source.fader.gain.setValueCurveAtTime(curves.source, at, durationSec);
		target.fader.gain.setValueCurveAtTime(curves.target, at, durationSec);
	}
	_handoverUntilSec[from] = _handoverUntilSec[to] = at + durationSec;
	_handoverGeneration += 1;
	_handoverToken[from] = _handoverToken[to] = _handoverGeneration;
	return at;
}

/** Resolve once the audio clock reaches `sec` (cleanup gating only; audio is already scheduled). */
export async function waitForContextSec(sec: number, pollMs = 20): Promise<void> {
	if (_ctx === null) throw new Error('waitForContextSec: audio graph not initialised');
	const ctx = _ctx;
	while (ctx.currentTime < sec) {
		if (ctx.state === 'closed' || _ctx !== ctx) throw new Error('waitForContextSec: the audio context ended before the handover finished');
		await new Promise((resolve) => setTimeout(resolve, pollMs));
	}
}

/** DECKMOVE-01: last audio-clock second covered by fader handover automation (0 = none / cancelled). */
export function deckHandoverUntilSec(deck: DeckId): number {
	return _handoverUntilSec[deck];
}

/** DECKMOVE-01: which `scheduleDeckHandover` batch last touched `deck` (0 = never). */
export function deckHandoverToken(deck: DeckId): number {
	return _handoverToken[deck];
}

/** Render/control-clock position in seconds, with manual loop wrap. This is
 * never published directly to DeckState while audio is active. */
function _currentPosSec(deck: DeckId): number {
	const st = deckStates[deck];
	const rt = _rt[deck];
	if (_ctx === null) return st.position_ms / 1000;
	_commitPendingIfDue(deck);
	return _positionForSegment(
		_controlSegmentAt(rt, _ctx.currentTime),
		_ctx.currentTime,
		rt.durationSec
	);
}

function _publishPresentedTransport(
	deck: DeckId,
	outputTimestamp: { contextTime: number; performanceTime: number }
): PresentedTransportObservation | null {
	const rt = _rt[deck];
	if (rt.processor === null || rt.durationSec <= 0) return null;
	// The sample clock is handed over so a stalled HAL output position falls back
	// to it rather than freezing the waveform. See
	// private-path-redacted.
	// CUEOUT-14: the room hears everything master_delay_ms later than the
	// render clock, so the playhead and PLAY light lag by exactly that.
	const presentedRevisionBefore = rt.presentation.presented_revision;
	const observation = observePresentedTransportTimeline(
		rt.presentation,
		outputTimestamp,
		rt.durationSec,
		_ctx === null ? undefined : _ctx.currentTime,
		masterDelaySeconds(mixerState.headphones.master_delay_ms)
	);
	notePresentationClock(deck, observation.clock_stalled);
	if (!observation.accepted) return observation;
	if (rt.presentation.presented_revision !== presentedRevisionBefore) _queueKeySyncFollow();
	const st = deckStates[deck];
	const wasAudible = st.audible;
	st.position_ms = observation.position_sec * 1000;
	// AGENT-30: one observation at its render time (fader/EQ are upstream of the CUEOUT-14 delay); a sample-clock fallback has no true pairing, so no anchor (Codex #7594)
	const delayMs = mixerState.headphones.master_delay_ms;
	_positionAnchor[deck] = observation.clock_source === 'sample' ? null : {
		position_ms: st.position_ms,
		context_sec: outputTimestamp.contextTime - masterDelaySeconds(delayMs),
		pitch: st.pitch,
		basis: { timeline: rt.presentation, revision: rt.presentation.presented_revision, master_delay_ms: delayMs }
	};
	st.audible = observation.audible;
	notePositionSample(deck, st, presentedSampleAtMs(observation, outputTimestamp)); // every playhead projects from this instant (ANIM-CLOCK-01)
	st.transport_pending = observation.transport_pending || _reanchorRampPending(rt);
	if (_reverse.tick(deck, outputTimestamp.contextTime)) { _positionAnchor[deck] = null; return observation; } // DECKUX-16907: REV publishes its own playhead over the parked processor
	const presentedKeyShift = presentedKeyShiftSemitonesAt(
		rt.presentation,
		outputTimestamp.contextTime
	);
	if (presentedKeyShift !== null) st.key_shift_semitones = presentedKeyShift;
	if (wasAudible !== observation.audible) {
		_handleAudibleTransition(deck, wasAudible, observation.audible);
	}
	if (_ctx !== null) {
		const segment = _controlSegmentAt(rt, _ctx.currentTime);
		const safety = st.safety_loop;
		if (
			playbackReachedSafetyLoopOut({
				active: segment.active,
				startPositionSec: segment.startPositionSec,
				startContextTime: segment.startContextTime,
				tempoRatio: segment.tempoRatio,
				atContextTime: _ctx.currentTime,
				safety,
				liveLoop: st.loop
			})
		) {
			const nextLoop = safetyLoopToEngage(
				st.anlz?.beatgrid?.beats ?? [],
				safety!,
				rt.durationSec * 1000
			);
			if (nextLoop !== null) {
				void _scheduleDeck(
					deck,
					safeTransportScheduleTime(_ctx.currentTime, _transportLeadSec(deck)),
					nextLoop.in_ms / 1000,
					true,
					undefined,
					undefined,
					nextLoop
				).catch((error: unknown) => {
					if (rt.processor !== null) _recordProcessorFailure(deck, error);
				});
				return observation;
			}
		}
	}
	if (naturalEndNeedsRevisionedStop(st.playing, observation, rt.durationSec, rt.scheduleIntentCount)) {
		if (_ctx === null) throw new Error('natural-end cleanup requires an AudioContext');
		const ctx = _ctx;
		void withPauseOrigin('natural-end', () =>
			_scheduleDeck(
				deck,
				safeTransportScheduleTime(ctx.currentTime, _transportLeadSec(deck)),
				rt.durationSec,
				false
			)
		)
			.then(() => {
				if (_masterDeck === deck && !st.playing) _handOffStoppedMaster('natural-end');
			})
			.catch((error: unknown) => {
				if (rt.processor !== null) _recordProcessorFailure(deck, error);
			});
	}
	return observation;
}

/**
 * One frame of presentation, guarded. `_rafId` is nulled FIRST, so before this
 * guard any throw left no pending frame and no handler, and the only re-arm was
 * `_ensureRaf()` in `_scheduleDeck` - which free-running playback never calls.
 * One throw killed the waveform for the session while audio played on. A
 * failing frame is RE-ARMED rather than abandoned, because a frozen playhead is
 * the defect being fixed; the error row is rate-limited by perf-event-log.
 */
function _tick(): void {
	_rafId = null;
	if (_ctx === null) return;
	let anyTransport = false;
	try {
		const outputTimestamp = _readOutputTimestamp(_ctx);
		for (const deck of DECK_IDS) {
			_commitPendingIfDue(deck);
			const observation = _publishPresentedTransport(deck, outputTimestamp);
			_drainPendingStemUpgrade(deck); // STEM-4756: only this frame publishes audible/transport_pending, so only here can a held bundle find its deck at rest
			const stHeld = deckStates[deck];
			if (_rt[deck].heldNeutralStems !== null && !deckPlaysOriginalFile(stHeld.stems.controls)) {
				_engageHeldNeutralStems(deck);
			}
			_updateSlipPosition(deck);
			if (observation?.audible || observation?.transport_pending || deckStates[deck].playing || deckStates[deck].audible || deckStates[deck].slip_active) anyTransport = true;
		}
		_phaseLock.tick(_ctx.currentTime); // NAE-19: keep Beat Sync followers on phase (throttled to 30 Hz)
		const nowMs = performance.now(); if (nowMs - _lastHandoffCheckMs >= HANDOFF_TICK_MS) _maybeHandoffOnAir(nowMs);
		// Feed TopBar audio-Hz meter (presentation publish rate ~= game FPS).
		const stemsSilent = playingStemsIntentionallySilent(Object.values(deckStates));
		const intentionalSilence = masterSilenceIsCommanded(_djOutputProfileActive, mixerState, deckStates, _externalRouting, _ceilingGainMultiplier(), _externalMixerWired, uiPrefs.trim_range_db) || stemsSilent;
		const busSilence = masterBusSilenceIsCommanded(_djOutputProfileActive, mixerState, deckStates, _externalRouting, _ceilingGainMultiplier(), _externalMixerWired, uiPrefs.trim_range_db) || stemsSilent;
		noteMasterSilence(_masterAnalyser, _externalRouteAnalyser, anyTransport, Date.now(), intentionalSilence, busSilence);
		if (anyTransport && !_offFrame) noteAudioPresentationTick(); // a paint-rate meter: a backstop run is not a painted frame
		_checkSyncDrift(nowMs); // SYNCLOG-9650: SYNC_DRIFT lines, 4 Hz; last, so a fault here costs no other step
	} catch (error: unknown) {
		notePresentationTickFailure(error);
		// Unconditional, and through the guarded entry point: the throw may have
		// happened before anyTransport was known, and a deck that IS playing must
		// not lose its clock to one bad frame.
		_ensureRaf();
		return;
	}
	if (anyTransport) _rafId = requestAnimationFrame(_tick); else armIdleMasterMeter(() => (_ctx !== null && _rafId === null ? _masterAnalyser : undefined)); // AGENT-17240
}

function _ensureRaf(): void {
	if (_rafId === null) _rafId = requestAnimationFrame(_tick);
	_frameBackstop.arm();
}

/** `_tick` off the frame clock (AUDIOLIVE-11): a hidden tab delivers no frames, and deck state must not wait for one. The pending frame is cancelled first so the loop cannot double up. */
let _offFrame = false;
function _tickNow(): void {
	if (_rafId !== null) cancelAnimationFrame(_rafId);
	_offFrame = true; _tick(); _offFrame = false;
}
const _frameBackstop = createFrameBackstop(() => _rafId, _tickNow);

function _clearLoadedTrackState(st: DeckState): void {
	const deck = st.deck_id, wasMaster = _masterDeck === deck;
	_graphRebuildRetryController.clearReattaching(deck);
	// audible flips BEFORE re-election (excludes this deck as its own replacement) and election runs BEFORE reconciling (r3912339497); stranded is captured NOW, before clearForDeck wipes it and before the scoped continuation below starts (r3912339491, second pass).
	st.playing = false; st.audible = false; st.transport_pending = false;
	if (wasMaster) {
		if (_masterMode === 'locked') _masterMode = 'auto';
		_electPlayingMaster({ force: true, reason: 'unload' });
	}
	const stranded = _beatgridResyncPorts.takePending(deck); _resyncTracking.clearForDeck(deck);
	_beatgridGuards.beforeClear(deck, stranded, 'reload');
	clearLoadedTrackFields(st);
	_rt[st.deck_id].metadataDurationMs = null;
	st.stems = unavailableStemDeckState();
	clearDeckRoll(st.deck_id);
	clearDeckSlipHold(st.deck_id);
	_rt[st.deck_id].slipAnchor = null;
	_rt[st.deck_id].slipTempoBoundaries = [];
	_rt[st.deck_id].keySyncBaselineSemitones = null;
	_rt[st.deck_id].reanchorOperationGeneration = 0;
	_rt[st.deck_id].reanchorRampOwnerGeneration = null;
	st.has_rb_mapping = true;
}

function _tempoBounds(deck: DeckId): { min: number; max: number } {
	const range = pitchRanges[deck] / 100;
	return { min: Math.max(0.01, 1 - range), max: 1 + range };
}

async function _resumeContext(): Promise<AudioContext> {
	const ctx = _ensureGraph();
	if (ctx.state === 'suspended' || (ctx.state as string) === 'interrupted') await resumeAudioContextOrReportDead(ctx);
	if (ctx.state !== 'running') {
		throw new Error(`AudioContext did not enter running state; current state is ${ctx.state}`);
	}
	// Belt for the statechange listener; the device-floor row stays idempotent.
	stampContextDeviceFloors(ctx);
	return ctx;
}

interface _MasterSyncSchedule {
	tempoRatio: number;
	masterTempoEnabled: boolean;
	/** Relocate master via this fn of the group's sync instant (`phaseKeepingLandingSec`). */
	positionSec?: (syncAt: number) => number;
}

interface _SyncOptions {
	followerAnchorSec?: Partial<Record<DeckId, number>>;
	anchorOnBeat?: boolean; // a user seek: join on the clicked beat (FollowerSyncRequest.anchorOnBeat)
	masterSchedule?: _MasterSyncSchedule;
	/** Already-playing beat-synced followers to re-anchor via `_scheduleReanchoredFollower`. */
	reanchorDecks?: ReadonlySet<DeckId>;
	/** Q1: the press behind this sync. Set ONLY by `play` (one pressed follower);
	 * resync callers leave it unset so a background re-anchor files no press row. */
	pressT0Ms?: number;
	quietPlanRefusal?: boolean; // PLAY-27: the caller recovers from a plan refusal (unsynced start or free follower), so it is no deck error
}

/**
 * When a synced waveform seek snaps backwards, crossfade from the current bar
 * into beat 4 of the target bar so `landingSec` lands softer. Falls back to a
 * plain schedule with no buffer/lead-in, or where the mix buffer bypasses stems/pitch under Master Tempo.
 */
// `_scheduleDeck` for a sync path: explicit tempo/masterTempo (not `_schedulePress`'s "keep"), no loop/key, active always true.
function _scheduleSyncDeck(
	deck: DeckId,
	when: number,
	inputSec: number,
	tempoRatio: number,
	masterTempoEnabled: boolean,
	pressT0Ms?: number,
	reanchorGeneration?: number
): Promise<number> {
	return _scheduleDeck(
		deck,
		when,
		inputSec,
		true,
		tempoRatio,
		masterTempoEnabled,
		undefined,
		undefined,
		pressT0Ms,
		reanchorGeneration
	);
}

function _scheduleFollowerBackwardBlend(
	deck: DeckId,
	syncAt: number,
	landingSec: number,
	tempoRatio: number,
	masterTempoEnabled: boolean,
	currentSec: number,
	isScheduleCurrent?: () => boolean,
	pressT0Ms?: number
): Promise<number> {
	if (isScheduleCurrent !== undefined && !isScheduleCurrent()) {
		throw new Error(`sync seek blend: engine session changed before deck ${deck} scheduled`);
	}
	const { st, rt } = _requireLoaded(deck, 'sync seek blend');
	return scheduleFollowerBackwardBlend(
		{
			context: _ctx,
			state: st,
			runtime: rt,
			scheduleSync: (when, inputSec) =>
				_scheduleSyncDeck(deck, when, inputSec, tempoRatio, masterTempoEnabled, pressT0Ms)
		},
		{ syncAt, landingSec, tempoRatio, masterTempoEnabled, currentSec }
	);
}

/**
 * Re-anchoring an already-playing, already-synced follower can recompute a
 * different followerTempoRatio purely from grid noise near the new anchor
 * (`_windowedIntervalBpm`'s window shifts by a few beats). Landing on it in
 * one step turns that noise into an audible tempo jump, so the RATE eases via
 * `planTempoRatioRamp`'s small steps on the real AudioContext clock (never a
 * JS timer racing the audio graph). A rate-only ramp leaves phase behind by
 * its rate shortfall for good (LATENCY-06), so the start is shifted by exactly
 * that sum (`planPhaseCompensatedReanchor`) and phase lands on the last step.
 *
 * Every step is awaited while the shared `sync` command scope is claimed.
 * A later master update must not observe an intermediate desired revision
 * while this follower's own schedule tail is still registering its ramp.
 *
 * `reanchorRampOwnerGeneration` holds `transport_pending` true for this deck
 * across the whole ramp. Each step's own schedule revision becomes "presented"
 * as soon as real playback reaches it - which can happen before the *next*
 * step's own worklet round-trip finishes registering - so without this
 * override a caller polling `!transport_pending` could catch that gap and
 * read/measure position while the rate is still mid-transition.
 */
async function _scheduleReanchoredFollower(
	deck: DeckId,
	syncAt: number,
	inputSec: number,
	toTempoRatio: number,
	masterTempoEnabled: boolean,
	isScheduleCurrent?: () => boolean,
	pressT0Ms?: number
): Promise<number> {
	if (isScheduleCurrent !== undefined && !isScheduleCurrent()) {
		throw new Error(`sync re-anchor: engine session changed before deck ${deck} scheduled`);
	}
	const fromTempoRatio = _tempoAt(deck, syncAt);
	const bounds = _tempoBounds(deck);
	const ownedTarget = ownedReanchorTempoTarget(toTempoRatio, bounds.min, bounds.max);
	const { startPositionSec, steps: ramp } = planPhaseCompensatedReanchor(
		inputSec,
		fromTempoRatio,
		ownedTarget
	);
	const generation = _bumpReanchorOperation(deck);
	_claimReanchorRampOwner(deck, generation);
	let scheduledInputSec: number;
	try {
		scheduledInputSec = await _scheduleSyncDeck(
			deck,
			syncAt,
			startPositionSec,
			ramp[0].tempoRatio,
			masterTempoEnabled,
			pressT0Ms,
			generation
		);
	} catch (error) {
		_releaseReanchorRampOwner(deck, generation);
		throw error;
	}
	await _continueTempoRamp(deck, syncAt, ramp.slice(1), masterTempoEnabled, generation);
	if (
		_reanchorOperationIsCurrent(deck, generation) &&
		_syncOwnsFollowerTempo(deck) &&
		Math.abs(deckStates[deck].pitch - ownedTarget) > 1e-9
	) {
		await _scheduleDeck(
			deck,
			syncAt + REANCHOR_RAMP_DURATION_SEC,
			(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
			true,
			ownedTarget,
			masterTempoEnabled,
			undefined,
			undefined,
			undefined,
			generation
		);
	}
	return scheduledInputSec;
}

/** Lands an interrupted re-anchor on its owned queue target before master role changes. */
async function _settleInterruptedOwnedTempoRamp(deck: DeckId): Promise<void> {
	const rt = _rt[deck];
	const st = deckStates[deck];
	if (!st.playing || _ctx === null) return;
	const target = rt.pending.at(-1)?.tempoRatio ?? rt.controlTempoRatio;
	if (Math.abs(st.pitch - target) <= 1e-9) return;
	await _scheduleDeck(
		deck,
		_futureScheduleTime(deck),
		(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
		true,
		target,
		st.master_tempo_enabled
	);
}

/** Remaining tail of an awaited re-anchor ramp. Position is deliberately left to
 * `_projectPositionAt` (the same projection every other tempo-only mutation
 * here uses) rather than re-stated from the plan, since only the rate is
 * changing at each step. Owner-aware finalization clears `transport_pending`
 * only for the generation that claimed it. */
async function _continueTempoRamp(
	deck: DeckId,
	syncAt: number,
	remainingSteps: readonly TempoRampStep[],
	masterTempoEnabled: boolean,
	generation: number
): Promise<void> {
	try {
		for (const step of remainingSteps) {
			// Re-read ownership before EVERY step, never once at plan time. The
			// DJ can dim BEAT SYNC or promote this deck to master mid-ramp, and
			// from that instant the remaining steps would be sync moving a
			// tempo it no longer owns - issue #1134's "the master's BPM keeps
			// changing with both toggles off". Stop, do not fight the operator.
			// #1112 made this tail awaited and its failures loud; ownership is
			// the orthogonal half, so the schedule below stays exactly as it is.
			if (!_reanchorOperationIsCurrent(deck, generation) || !_syncOwnsFollowerTempo(deck)) return;
			await _scheduleDeck(
				deck,
				syncAt + step.offsetSec,
				(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
				true,
				step.tempoRatio,
				masterTempoEnabled,
				undefined,
				undefined,
				undefined,
				generation
			);
			if (!_reanchorOperationIsCurrent(deck, generation)) return;
		}
	} finally {
		_releaseReanchorRampOwner(deck, generation);
	}
}

async function _synchronizeFollowers(
	master: DeckId,
	followers: readonly DeckId[],
	options: _SyncOptions = {}
): Promise<void> {
	if (followers.length === 0 && options.masterSchedule === undefined) return;
	if (options.pressT0Ms !== undefined) markSyncJoinPress(options.pressT0Ms); // LATENCY-10437
	for (const deck of followers) _phaseLock.clear(deck); // no trim between this plan and its lock
	// Every guard the two beatgrid-resync callers apply to their PORTS is asked
	// before this function is entered; none of them survives the awaits INSIDE
	// it. `_resumeContext()` alone is an open-ended wait, and everything below
	// reads and writes the module-global `_rt` / `deckStates` by deck id - so a
	// dispose() plus route remount landing in that window let this continuation
	// schedule transport on a brand new session's decks
	// (discussion_r3919692507 P1 BLOCKING). The session id is captured once
	// here and re-asked after each await, which abandons the whole call rather
	// than threading a cancellation token through every port.
	const session = _engineSession;
	const scheduleSessionIsCurrent = (): boolean => session === _engineSession;
	let succeededDecks: readonly DeckId[] = [];
	// Invariant, not a defensive nicety: the master is never one of its own
	// followers. Every call site already filters it out, so reaching here means
	// a caller inverted the roles - fail loudly rather than schedule the master
	// a follower's tempo and leave the DJ wondering why nothing locks (#1134).
	if (followers.includes(master)) {
		throw new RangeError(
			`Beat Sync: master deck ${master} cannot be one of its own followers ` +
				`(followers=[${followers.join(',')}])`
		);
	}
	try {
		const ctx = await _resumeContext();
		if (session !== _engineSession) return;
		_commitPendingIfDue(master);
		for (const deck of followers) _commitPendingIfDue(deck);
		const masterState = deckStates[master];
		const masterRuntime = _requireLoaded(master, 'Beat Sync master').rt;
		if (!masterRuntime.desiredActive) {
			throw new Error(`Beat Sync master deck ${master} is neither audible nor scheduled to play`);
		}
		const masterGrid = requirePhaseCapableBeatGrid(masterState, 'Beat Sync');
		// Only clear stale pending-membership once the master's own grid
		// precondition is confirmed - clearing it BEFORE this point (the
		// original ordering) discarded a follower's pending record on a
		// synchronization attempt that itself turns out to be against a
		// gridless master, so a later grid landing never retried it and the
		// follower stayed enabled with every future PLAY rejecting the same
		// way (discussion_r3914557002). Once the master's grid is confirmed,
		// any pending record naming this master IS stale (it can only have
		// been recorded while the master had no grid), so it is safe to drop
		// for both master and followers regardless of whether a later plan
		// or schedule stage in this same call still fails for an unrelated
		// (tempo/BAR) reason.
		_resyncTracking.clearPendingMembership(master);
		for (const deck of followers) _resyncTracking.clearPendingMembership(deck);
		const now = ctx.currentTime;
		// Deliberately the RAW self-report, not the round-2 onset lead. A group
		// launch has a constraint a single deck does not: the shared instant must
		// clear the WORST participant's onset ramp, or one deck is still ramping
		// while another is at level and the group's first beat smears. Keeping
		// maxLatency here leaves the sync lead at latency + 100ms, i.e. ~2.7x the
		// ramp, so that constraint holds with margin and holds automatically at
		// any block size. Shrinking it is a separate, gated change.
		const maxLatency = Math.max(
			masterRuntime.latencySec,
			...followers.map((deck) => _requireLoaded(deck, 'Beat Sync follower').rt.latencySec)
		);
		const projectionContextTime = Math.max(
			now,
			masterRuntime.pending[masterRuntime.pending.length - 1]?.startContextTime ??
				masterRuntime.startCtxTime
		);
		const requestedSyncAt = safeSyncScheduleTime(
			now,
			maxLatency,
			projectionContextTime
		);
		const supersededDecks =
			options.masterSchedule === undefined ? followers : [master, ...followers];
		const pendingWaitTarget = pendingSyncWaitTarget(
			requestedSyncAt,
			supersededDecks.flatMap((deck) =>
				_rt[deck].pending.map((pending) => pending.startContextTime)
			)
		);
		if (pendingWaitTarget !== null) {
			const waitState = supersededDecks.map((deck) => ({
				deck,
				loadToken: _rt[deck].loadToken,
				desiredRevision: _rt[deck].presentation.desired_revision,
				desiredActive: _rt[deck].desiredActive,
				beatSyncEnabled: deckStates[deck].beat_sync_enabled,
				syncMode: deckStates[deck].sync_mode
			}));
			await waitForAdvancingContextTime(ctx, pendingWaitTarget, () =>
				waitState.every(
					(snapshot) =>
						_rt[snapshot.deck].loadToken === snapshot.loadToken &&
						_rt[snapshot.deck].presentation.desired_revision === snapshot.desiredRevision &&
						_rt[snapshot.deck].desiredActive === snapshot.desiredActive &&
						deckStates[snapshot.deck].beat_sync_enabled === snapshot.beatSyncEnabled &&
						deckStates[snapshot.deck].sync_mode === snapshot.syncMode
				)
			);
			if (session !== _engineSession) return;
			for (const deck of supersededDecks) _commitPendingIfDue(deck);
			return _synchronizeFollowers(master, followers, options);
		}
		const syncAt = requestedSyncAt;
		const projectedMasterSec = _projectPositionAt(master, syncAt);
		const masterPositionSec = options.masterSchedule?.positionSec?.(syncAt) ?? projectedMasterSec;
		const masterTempoRatio = options.masterSchedule?.tempoRatio ?? _tempoAt(master, syncAt);
		// Plan per follower independently. One unsyncable deck (e.g. BAR tempo
		// out of range) must not abort BeatSyncMax for the rest - that left
		// CH1/CH3 desynced when CH2 could not lock.
		type _PlannedFollower = {
			deck: DeckId;
			st: DeckState;
			plan: ReturnType<typeof computeFollowerSyncPlan>;
			rawFollowerPositionSec: number;
		};
		const planned: _PlannedFollower[] = [];
		const planFailed: { deck: DeckId; message: string; notice: string; outOfRange: boolean }[] = [];
		// Ownership is re-read HERE, downstream of every await above (context
		// resume, and the superseded-pending wait that can park this call for a
		// scheduled instant). A deck whose BEAT SYNC went dark inside that
		// window owns its own tempo again: withdrawing it is the correct
		// outcome, not a phase-lock failure, so it carries no sync_error.
		if (session !== _engineSession) return;
		const owned = followers.filter((deck) => _syncOwnsFollowerTempo(deck));
		if (owned.length === 0 && options.masterSchedule === undefined) return;
		for (const deck of owned) {
			try {
				const { st } = _requireLoaded(deck, 'Beat Sync follower');
				const followerGrid = requirePhaseCapableBeatGrid(st, 'Beat Sync');
				const bounds = _tempoBounds(deck);
				const rawFollowerPositionSec = _currentPosSec(deck);
				const requestedAnchorSec = options.followerAnchorSec?.[deck];
				const followerPositionSec =
					requestedAnchorSec ??
					(_rt[deck].controlActive
						? _projectPositionAt(deck, syncAt)
						: quantizeToNearestBeat(followerGrid, rawFollowerPositionSec));
				const plan = computeFollowerSyncPlan({
					masterGrid,
					followerGrid,
					masterPositionAtSyncSec: masterPositionSec,
					masterTempoRatio,
					followerPositionSec,
					currentContextTimeSec: now,
					syncAtContextTimeSec: syncAt,
					minFollowerTempoRatio: bounds.min,
					maxFollowerTempoRatio: bounds.max,
					mode: syncModeForBeatSyncMax(uiPrefs.beat_sync_max, st.sync_mode), anchorOnBeat: options.anchorOnBeat && requestedAnchorSec !== undefined
				});
				planned.push({ deck, st, plan, rawFollowerPositionSec });
			} catch (error) {
				const message = error instanceof Error ? error.message : String(error);
				planFailed.push({ deck, message, notice: unlockedFollowerNotice(deck, deckStates[deck], masterState, pitchRanges[deck], message), outOfRange: error instanceof TempoOutOfSyncRangeError });
				if (options.quietPlanRefusal !== true) deckStates[deck].sync_error = message;
			}
		}
		if (planned.length === 0 && options.masterSchedule === undefined) {
			const detail = planFailed.length > 0 ? planFailed.map((f) => `deck ${f.deck}: ${f.message}`).join('; ') : 'no followers';
			throw new BeatSyncPhaseLockError(`Beat Sync: no followers could phase-lock (${detail})`, planFailed);
		}
		if (options.quietPlanRefusal === true) for (const f of planFailed) deckStates[f.deck].sync_error = f.message; // PLAY-27: only an all-failed refusal is quiet
		const schedules = [
			...(options.masterSchedule === undefined
				? []
				: [
						{
							deck: master,
							st: masterState,
							inputSec: masterPositionSec,
							tempoRatio: options.masterSchedule.tempoRatio,
							masterTempoEnabled: options.masterSchedule.masterTempoEnabled,
							blendFromSec:
								options.masterSchedule.positionSec !== undefined &&
								masterPositionSec < projectedMasterSec - 0.08
									? projectedMasterSec
									: (null as number | null)
						}
					]),
			...planned.map((item) => ({
				deck: item.deck,
				st: item.st,
				inputSec: item.plan.followerPositionSec,
				tempoRatio: item.plan.followerTempoRatio,
				masterTempoEnabled: item.st.master_tempo_enabled,
				blendFromSec:
					options.followerAnchorSec?.[item.deck] !== undefined &&
					item.plan.followerPositionSec < item.rawFollowerPositionSec - 0.08
						? item.rawFollowerPositionSec
						: null
			}))
		];
		const scheduleTimes = commonSyncScheduleTimes(syncAt, schedules.length);
		const scheduleOperations = schedules.map((item, index) => {
				if (item.blendFromSec !== null) {
					return _scheduleFollowerBackwardBlend(
						item.deck,
						scheduleTimes[index],
						item.inputSec,
						item.tempoRatio,
						item.masterTempoEnabled,
						item.blendFromSec,
						scheduleSessionIsCurrent,
						options.pressT0Ms
					);
				}
				if (options.reanchorDecks?.has(item.deck) === true) {
					// 'master-max' fills reanchorDecks with the OTHER followers, never
					// the pressed master, so withhold whenever masterSchedule is set.
					return _scheduleReanchoredFollower(
						item.deck,
						scheduleTimes[index],
						item.inputSec,
						item.tempoRatio,
						item.masterTempoEnabled,
						scheduleSessionIsCurrent,
						options.masterSchedule === undefined ? options.pressT0Ms : undefined
					);
				}
				if (!scheduleSessionIsCurrent()) {
					throw new Error(`Beat Sync: engine session changed before deck ${item.deck} scheduled`);
				}
				return _scheduleDeck(
					item.deck,
					scheduleTimes[index],
					item.inputSec,
					true,
					item.tempoRatio,
					item.masterTempoEnabled,
					undefined,
					undefined,
					options.pressT0Ms
				);
			});
		const outcomes = await Promise.allSettled(scheduleOperations);
		if (session !== _engineSession) return;
		const failedDecks = outcomes.flatMap((outcome, index) =>
			outcome.status === 'rejected' ? [schedules[index].deck] : []
		);
		// Lock followers that synced; a failed master schedule has no tempo to lock.
		for (const item of planned) {
			if (failedDecks.includes(item.deck) || failedDecks.includes(master)) continue;
			item.st.sync_error = null;
			_phaseLock.record(item.deck, { master, masterTempo: masterTempoRatio, base: item.plan.followerTempoRatio, normalization: item.plan.tempoNormalization });
		}
		if (failedDecks.length > 0) {
			succeededDecks = schedules.map((item) => item.deck).filter((deck) => !failedDecks.includes(deck));
			const message =
				`Beat Sync partial failure: succeeded [${succeededDecks.join(',')}], ` +
				`failed [${failedDecks.join(',')}]`;
			for (const item of schedules) {
				item.st.sync_error = failedDecks.includes(item.deck) ? message : null;
			}
			throw new Error(message, {
				cause: outcomes.find((outcome) => outcome.status === 'rejected')
			});
		}
		// What a completed sync tells the DJ is decided in beat-sync-math.ts as
		// a pure function; the engine only performs the effects it returns.
		for (const notice of beatSyncOutcomeNotices(planned, planFailed, master)) {
			pushToast(notice.message, notice.kind, undefined, undefined, {}, notice.groupKey);
			for (const event of notice.events) {
				recordPerfEvent(event.kind, event.detail, event.deck, notice.kind);
			}
		}
	} catch (error) {
		// Same session gate as the awaits above: a rejection that surfaces only
		// after disposal must not brand a remounted session's decks with an
		// error raised against the decks they replaced.
		if (session !== _engineSession) throw error;
		if (options.quietPlanRefusal === true && error instanceof BeatSyncPhaseLockError) throw error;
		for (const deck of followers) {
			if (!succeededDecks.includes(deck) && deckStates[deck].sync_error === null) deckStates[deck].sync_error = String(error);
		}
		if (options.masterSchedule !== undefined && !succeededDecks.includes(master)) deckStates[master].sync_error = String(error);
		throw error;
	}
}
const _toastUnlocked = (e: BeatSyncPhaseLockError): void => { for (const f of e.failed) { console.info(`[beat-sync] ${f.notice}`); pushToast(f.notice, 'error'); } }; // PLAY-27: red, the pitch bound stays hard
const _resyncTracking = createBeatgridResyncTracking(); // pending/gridless tracking; cleared per deck below, unload() and dispose() - see beatgrid-resync.ts
const _beatgridResyncPorts: BeatgridResyncPorts = {
	deckIds: DECK_IDS, syncMaster: _beatSyncMaster, playing: (deck) => deckStates[deck].playing && !_reverse.isReversing(deck),
	beatSyncEnabled: (deck) => deckStates[deck].beat_sync_enabled, setBeatSyncEnabled: (deck, enabled) => (deckStates[deck].beat_sync_enabled = enabled),
	hasRealBeatGrid: (deck) => deckHasRealBeatGrid(deckStates[deck]), hasSyncError: (deck) => deckStates[deck].sync_error !== null,
	setSyncError: (deck, message) => (deckStates[deck].sync_error = message), requiresReschedule: syncChangeRequiresReschedule,
	synchronizeFollowers: _synchronizeFollowers, ..._resyncTracking
};
// ----- SYNCLOG-9650: greppable SYNC_DRIFT / SYNC_RESNAP lines (sync-drift.ts) -----
const _syncDriftMonitor = createSyncDriftMonitor();
let _lastSyncDriftCheckMs = -Infinity;

/** `follower` against `master` at context time `when`, or null with no real grid on either. */
function _syncDriftMeasure(master: DeckId, follower: DeckId, when: number): SyncDriftMeasure | null {
	const m = deckStates[master], f = deckStates[follower];
	const masterBeats = m.anlz?.beatgrid.beats ?? [], followerBeats = f.anlz?.beatgrid.beats ?? [];
	if (!hasRealBeatGrid(masterBeats) || !hasRealBeatGrid(followerBeats)) return null;
	return measureSyncDrift(
		{ beats: masterBeats, positionSec: _projectPositionAt(master, when), tempo: _tempoAt(master, when) },
		{ beats: followerBeats, positionSec: _projectPositionAt(follower, when), tempo: _tempoAt(follower, when) },
		{ normalization: _phaseLock.normalizationOf(follower) ?? 1, barPhaseTrusted: gridBarPhaseTrusted(m.anlz?.beatgrid) && gridBarPhaseTrusted(f.anlz?.beatgrid) }
	);
}

/** Why a synced deck may be off: the grid trust and lock facts a reader needs first. */
function _syncDriftReason(master: DeckId, follower: DeckId): string {
	if (!deckHasTrustedBeatGrid(deckStates[master])) return 'master_grid_untrusted';
	if (!deckHasTrustedBeatGrid(deckStates[follower])) return 'follower_grid_untrusted';
	if (deckStates[follower].sync_error !== null) return 'sync_error';
	if (deckStates[follower].loop?.engaged === true) return 'follower_loop';
	return _phaseLock.normalizationOf(follower) === null ? 'unlocked' : 'locked';
}

function _syncLogFields(master: DeckId, follower: DeckId, measure: SyncDriftMeasure | null, prefix = ''): Record<string, SyncLogValue> {
	const fields: Record<string, SyncLogValue> = {
		follower,
		master,
		mode: syncModeForBeatSyncMax(uiPrefs.beat_sync_max, deckStates[follower].sync_mode),
		locked: _phaseLock.normalizationOf(follower) !== null
	};
	if (measure !== null) {
		for (const [key, value] of Object.entries(syncDriftFields(measure))) fields[`${prefix}${key}`] = value;
	}
	fields.master_track = deckStates[master].stable_id;
	fields.follower_track = deckStates[follower].stable_id;
	return fields;
}

/** SYNC_DRIFT: every playing Beat Sync deck against the playing master, 4 Hz,
 * locked or not (an unlocked deck under a lit SYNC is the case to find). */
function _checkSyncDrift(nowMs: number): void {
	if (_ctx === null || nowMs - _lastSyncDriftCheckMs < SYNC_DRIFT_CHECK_INTERVAL_MS) return;
	_lastSyncDriftCheckMs = nowMs;
	const master = _syncClockMaster();
	for (const deck of DECK_IDS) {
		const st = deckStates[deck];
		const measure =
			master !== null && deck !== master && st.playing && st.beat_sync_enabled && st.stable_id !== null
				? _syncDriftMeasure(master, deck, _ctx.currentTime)
				: null;
		if (master === null || measure === null) {
			_syncDriftMonitor.forget(deck);
			continue;
		}
		const mode = syncModeForBeatSyncMax(uiPrefs.beat_sync_max, st.sync_mode);
		const state = _syncDriftMonitor.observe(deck, isSyncDrifting(measure, mode), nowMs);
		// Fields are built only on a line: the 4 Hz check itself allocates no strings.
		if (state !== null) emitSyncLog(SYNC_DRIFT_TAG, deck, { state, ..._syncLogFields(master, deck, measure), reason: _syncDriftReason(master, deck) });
	}
}

/** SYNCLOG-9650: Beat Sync re-enabled on the playing master re-snaps every playing
 * synced follower to it, tempo and bar, as a master switch does (reanchor). */
async function _resnapFollowersOfMaster(master: DeckId): Promise<void> {
	const followers = masterSwitchFollowers(master, deckStates).filter((d) => effectiveBeatSync(deckStates[d]));
	if (followers.length === 0) {
		emitSyncLog(SYNC_RESNAP_TAG, master, { outcome: 'skipped', reason: 'no_followers', trigger: 'master_reenable', master });
		return;
	}
	const when = _ctx?.currentTime ?? null;
	const before = new Map(followers.map((f) => [f, when === null ? null : _syncDriftMeasure(master, f, when)]));
	try {
		await _synchronizeFollowers(master, followers, { reanchorDecks: new Set(followers), quietPlanRefusal: true });
	} catch (error) {
		for (const f of followers) {
			emitSyncLog(SYNC_RESNAP_TAG, f, { outcome: 'failed', trigger: 'master_reenable', ..._syncLogFields(master, f, before.get(f) ?? null, 'before_') });
		}
		if (error instanceof BeatSyncPhaseLockError) return _toastUnlocked(error);
		throw error;
	}
	for (const f of followers) {
		emitSyncLog(SYNC_RESNAP_TAG, f, { ...resnapOutcomeFields(deckStates[f].sync_error), trigger: 'master_reenable', ..._syncLogFields(master, f, before.get(f) ?? null, 'before_') });
	}
}

/** SYNCLOG-9650: a follower re-enable joins the master; logged with the drift it fixed. */
async function _resnapFollowerToMaster(master: DeckId, deck: DeckId): Promise<void> {
	const before = _ctx === null ? null : _syncDriftMeasure(master, deck, _ctx.currentTime);
	try {
		await _synchronizeFollowers(master, [deck]);
	} catch (error) {
		emitSyncLog(SYNC_RESNAP_TAG, deck, { outcome: 'failed', trigger: 'follower_reenable', ..._syncLogFields(master, deck, before, 'before_') });
		throw error;
	}
	emitSyncLog(SYNC_RESNAP_TAG, deck, { outcome: 'snapped', trigger: 'follower_reenable', ..._syncLogFields(master, deck, before, 'before_') });
}

const _phaseLock = createWebAudioPhaseLock({ // NAE-19; bookkeeping lives in phase-lock-webaudio.ts
	deckIds: DECK_IDS, syncMaster: _syncMaster, masterDeck: _ownedMaster, ownsTempo: _syncOwnsFollowerTempo, playing: (deck) => deckStates[deck].playing && !_reverse.isReversing(deck),
	loadToken: (deck) => _rt[deck].loadToken, stableId: (deck) => deckStates[deck].stable_id,
	settled: (deck) => { const rt = _rt[deck]; return rt.pending.length === 0 && rt.scheduleIntentCount === 0 && !_presentationPending(rt) && !_reanchorRampPending(rt) && _quantizedLaunchAt[deck] === null; },
	desiredTempo: (deck) => _rt[deck].pending.at(-1)?.tempoRatio ?? _rt[deck].controlTempoRatio,
	beats: (deck) => deckStates[deck].anlz?.beatgrid?.beats ?? [], positionSec: _projectPositionAt,
	pitchRangePct: (deck) => pitchRanges[deck], loopEngaged: (deck) => deckStates[deck].loop?.engaged === true,
	keyLocked: (deck) => _rt[deck].pending.at(-1)?.masterTempoEnabled ?? _rt[deck].controlMasterTempoEnabled,
	scheduleTempo: (deck, ratio) => _scheduleDeck(deck, _futureScheduleTime(deck), (when) => _projectPositionAt(deck, when), true, ratio),
	resync: (master, deck) => _synchronizeFollowers(master, [deck]), reportError: (deck, message) => (deckStates[deck].sync_error = message) });
export const beatSyncFold = _phaseLock.normalizationOf; // TOPVIEW-02/03: Beat Sync's tempo fold for a deck, null with no lock (Sol P1 4301847502, 4349021851)

bindEngineTempoTrim({ // LINK-15/16, B2BBOOTH-29/32: the B2B Link and shared booth trims live in engine-tempo-trim.ts
	context: () => _ctx, playing: (deck) => deckStates[deck].playing, channelNodes: (deck) => _rt[deck].nodes,
	desiredTempoRatio: (deck) => _rt[deck].pending.at(-1)?.tempoRatio ?? _rt[deck].controlTempoRatio,
	scheduleTempo: (deck, ratio) => _scheduleDeck(deck, _futureScheduleTime(deck), (when) => _projectPositionAt(deck, when), true, ratio),
	positionAt: _projectPositionAt, tempoAt: _tempoAt, transportLeadSec: _transportLeadSec, futureScheduleTime: _futureScheduleTime });
const _beatgridGuards = createBeatgridResyncGuards({
	ports: _beatgridResyncPorts,
	deckRuntime: (deck) => _rt[deck],
	deckLoadToken: (deck) => _rt[deck].loadToken,
	deckStableId: (deck) => deckStates[deck].stable_id,
	deckAnlz: (deck) => deckStates[deck].anlz,
	publishDeckAnlz: (deck, anlz) => (deckStates[deck].anlz = rawAnlz(anlz)),
	publishDeckBpm: (deck, bpm) => (deckStates[deck].bpm = bpm),
	setDeckAnlzError: (deck, code) => (deckStates[deck].anlz_error = code),
	reconcileDeckLoop: (deck, anlz) => reconcileLoopForAuthoritativeGrid(deckStates[deck], anlz),
	reportError: (message) => pushToast(message, 'error'),
	desiredBeatgridSource: () => analysisSourceState.features.beatgrid
});
// A dev hot update re-runs this module while anlz-cache keeps its sinks;
// reinstallAcrossHotUpdates releases the old ones first (no-op in prod).
reinstallAcrossHotUpdates(import.meta.hot, 'authoritativeAnlzGridSink', () =>
	installAuthoritativeAnlzGridSink(_beatgridGuards.adoptAuthoritativeGrid)
);
reinstallAcrossHotUpdates(import.meta.hot, 'authoritativeAnlzErrorSink', () =>
	installAuthoritativeAnlzErrorSink(_beatgridGuards.adoptAuthoritativeError)
);
reinstallAcrossHotUpdates(import.meta.hot, 'authoritativeAnlzVocalsSink', () =>
	installAuthoritativeAnlzVocalsSink(
		createDeckVocalsSink({
			deckIds: DECK_IDS,
			deckLoadToken: (deck) => _rt[deck].loadToken,
			deckStableId: (deck) => deckStates[deck].stable_id,
			deckAnlz: (deck) => deckStates[deck].anlz,
			publishDeckAnlz: (deck, anlz) => (deckStates[deck].anlz = rawAnlz(anlz))
		})
	)
);
export const installScopedSyncRunner = _beatgridGuards.installScopedSyncRunner; // rationale for [deck]-then-widen: performance-ipc.svelte.ts's installScopedSyncRunner

/** STEM-4806, PARITY-4832. `load` bumps the token before it knows it will publish, which ends the stem and grid upgrades of the track already on the deck for good. A load that FAILS leaves that track there, so start them again. Only unsettled work is owed: stems still `loading`, a grid not yet settled gridless (`upgradeDeckBeatgrid` returns at once on a deck that has one). A settled answer is never redone. */
function _restartStrandedUpgrades(deck: DeckId, st = deckStates[deck], rt = _rt[deck]): void {
	if (st.stable_id !== null && st.stems.status === 'loading' && rt.audioBuffer !== null && _ctx !== null) void _upgradeDeckStems(deck, st.stable_id, rt.loadToken, _ctx, rt.audioBuffer);
	if (st.stable_id !== null && !_beatgridResyncPorts.hasSettledGridless(deck)) void _upgradeDeckBeatgrid(deck, st.stable_id, st, rt, rt.loadToken);
}
/** PARITY-10: the deferred grid upgrade, stale once another load takes `token`, exactly as _upgradeDeckStems is; its settlement re-checks the same predicate. Errors are handled inside, no unhandled rejection. */
const _upgradeDeckBeatgrid = (deck: DeckId, stableId: string, st: DeckState, rt: _DeckRuntime, token: number): Promise<void> => upgradeDeckBeatgrid(deck, stableId, st, () => token !== rt.loadToken, (d, landed, publish) => _beatgridGuards.afterBeatgridUpgrade(d, landed, publish, () => token !== rt.loadToken));

/** CUEOUT-15: build and resume the graph for a non-deck source (the library
 * preview), which must work before any deck has loaded. Rejects, never silent. */
export async function ensureAudioGraphForCue(): Promise<void> {
	await _resumeContext();
}

/**
 * The monitor's tap into the engine graph, handed to the headphone module as a
 * thunk. Resolved lazily on purpose: a headphone selection must still build the
 * graph at the point INSIDE its try block where it always did, so a graph-build
 * failure is still reported as `headphone output selection failed`.
 */
function _monitorSource(): { context: AudioContext; masterGain: GainNode } {
	const context = _ensureGraph();
	if (_masterGain === null) throw new Error('headphone monitor master gain is missing');
	return { context, masterGain: _masterGain };
}

/** AUDFID-03: the live fidelity guard over this engine's decks and master tap. */
function _fidelityDeckViews(): GuardDeckView[] {
	const ctx = _ctx;
	return DECK_IDS.map((deck) => {
		const rt = _rt[deck];
		const st = deckStates[deck];
		const channel = mixerState.channels[deck];
		return {
			playing: st.playing,
			audible: channel.fader > 0,
			stems: st.stems,
			channel,
			tempoRatio: rt.controlTempoRatio,
			keyShiftSemitones: rt.controlKeyShiftSemitones,
			buffer: rt.audioBuffer,
			positionSec: ctx === null || !st.playing ? 0 : _projectPositionAt(deck, ctx.currentTime)
		};
	});
}
const _fidelityGuard = createFidelityGuard({
	sample: () =>
		sampleFidelity({
			decks: _fidelityDeckViews(),
			tap: _fidelityTap,
			contextSampleRate: _ctx?.sampleRate ?? 0,
			operatorSplit: splitCueChosenByOperator(),
			cueBlendOnMain: mixerState.headphones.output_mode === 'practice' && DECK_IDS.some((d) => mixerState.channels[d].cue_enabled)
		}),
	toast: (text) => pushToast(text, 'warn', 15_000, undefined, {}, 'fidelity-guard'),
	reportClientError: (reason, verdict) =>
		void reportClientError(new Error(`playback degraded vs original: ${reason}`), { source: 'fidelity-guard', verdict: verdict.kind, output_mode: mixerState.headphones.output_mode }),
	publish: (state) => {
		mixerState.headphones.fidelity_guard = state;
	},
	now: () => Date.now()
});
let _fidelityGuardLastError: string | null = null;
function _reportFidelityGuardFailure(error: unknown): void {
	const message = error instanceof Error ? error.message : String(error);
	if (message === _fidelityGuardLastError) return;
	_fidelityGuardLastError = message;
	recordPerfEvent('fidelity-guard-failed', message, null, 'error');
}

/** Stem control wiring (AUDFID-02: the first touch engages held stems). */
const _stemControlDeps = {
	requireLoaded: _requireLoaded,
	getChannel: (d: DeckId) => mixerState.channels[d],
	heldStems: _heldOrEngagingStems, // #16009: a touch while the first-touch engage is in flight lands on the engaging stems
	engageHeldStems: _engageHeldNeutralStems, cancelStemStep: (d: DeckId, stem: StemControl) => _steps.cancelPlain(`stem:${d}:${stem}`, null), // #14376: a manual gain write wins over a waiting step
	deferredStems: _deferredStemsWaiting, useDeferredStems: (d: DeckId) => _useDeferredStems(d, true) // PERFMODE-17229: Practice builds stems on first use
};

/** #14043: a plan stem_gain step on the bar's sample; the deck's stem mirror takes it when it lands. */
function _scheduleStemStep(deck: DeckId, stem: StemControl, value: number, atContextSec: number, stepId: string): void {
	let land: (() => void) | null = null;
	_steps.schedule(stepId, `stem:${deck}:${stem}`, atContextSec, (at) => { land = scheduleStemGain(deck, stem, value, at, _stemControlDeps); }, () => { land?.(); _maybeHandoffOnAir(); });
}
// ------------------------------------------------------------- the engine

/** Singleton Web Audio engine implementing the AudioEngine contract, plus
 * the extras the topbar/deck units need (setMaster, pressCue, beat loops,
 * pitch ranges). All methods fail fast: invalid input or a missing backing
 * track throws; backend 404s reject with their explicit code. */
class RbAudioEngine implements AudioEngine {
	/**
	 * Tear down every resource owned by the /performance route. In-flight
	 * loads are invalidated before state is reset, so a stale candidate cannot
	 * publish after navigation.
	 */
	async dispose(): Promise<void> {
		const processors: _DeckProcessor[] = [];
		const nodes: AudioNode[] = [];
		_engineSession += 1;
		_steps.cancelAll(); // a deferred mirror write never lands on the next session (Codex #7594)
		_phaseLock.clearAll(); _reverse.reset();
		for (const deck of DECK_IDS) {
			const rt = _rt[deck];
			if (rt.desiredActive || deckStates[deck].playing) recordDeckStopOf(deckStates[deck], 'reload'); // PLAY-18
			rt.loadToken += 1; publishDeckAutoGain(deck, { state: 'empty' }); // AUTOGAIN: no stale AG on a remount
			_releasePendingStemUpgrade(rt);
			const processor = detachProcessorForDisposal(rt);
			if (processor !== null) processors.push(processor);
			if (rt.nodes !== null) {
				nodes.push(...Object.values(rt.nodes).filter((node): node is AudioNode => node !== null));
			}
		}
		disposeHeadphoneMonitor();
		disarmContextInstrumentation();
		if (_masterMuteGain !== null) nodes.push(_masterMuteGain);
		if (_masterDelay !== null) nodes.push(_masterDelay);
		nodes.push(..._djOutputNodes);
		const closingContext = _ctx;
		const closing = disposeAudioResources({
			rafId: _rafId,
			processors,
			nodes,
			masterGain: _masterGain,
			context: closingContext
		});

		_rafId = null;
		_masterGain = null; dropMasterStages(mixerState); registerEqVoicingApplier(null);
		_fidelityTap?.disconnect();
		_fidelityTap = null;
		_fidelityLoopStop?.();
		_fidelityLoopStop = null;
		releaseMasterMeterTap();
		// The mute VALUE survives teardown on purpose: a route remount must not
		// hand a headless agent its audio back. Only the node is released.
		attachMasterMuteNode(null);
		_masterMuteGain = _masterDelay = null;
		_externalMerger = _externalRouteAnalyser = _externalRouting = null; _externalMixerWired = false; clearExternalRoutingLive();
		_djOutputNodes = [];
		_djOutputProfileActive = null;
		clearDjOutputResolution();
		if (closingContext !== null) unregisterAudioContext(closingContext);
		_ctx = null;
		setStemRoutingEngineContext(_ctx);
		notifyPerformanceArmedContextReset();
		_masterDeck = null;
		_masterMode = 'auto';
		_masterReason = 'dispose';
		for (const deck of DECK_IDS) {
			_rt[deck] = _emptyRuntime();
			deckStates[deck] = _emptyDeckState(deck);
			deckLoadErrors[deck] = null; pitchRanges[deck] = 16;
			mixerState.channels[deck] = _defaultChannel(deck); _resyncTracking.clearForDeck(deck); // singleton - reused ids must not inherit stale state (r3912757819)
		}
		mixerState.crossfader = 0.5;
		mixerState.master = 1; mixerState.audio_output_mode = 'internal';
		mixerState.headphones = _defaultHeadphones();
		mixerState.booth = _defaultBooth();
		await closing;
	}

	async load(deck: DeckId, stable_id: string, options: DeckLoadOptions = {}): Promise<void> {
		if (stable_id.length === 0) throw new Error('load: stable_id must be non-empty');
		if (options.stems !== undefined && typeof options.stems !== 'boolean') {
			throw new TypeError('load: options.stems must be boolean when provided');
		}
		if (
			(options.in_ms !== undefined || options.out_ms !== undefined) &&
			(options.in_ms === undefined || options.out_ms === undefined || options.in_ms < 0 || options.in_ms >= options.out_ms)
		) {
			throw new RangeError('load: edit window must satisfy 0 <= in_ms < out_ms');
		}
		const loadStems = options.stems ?? true;
		const st = deckStates[deck];
		const rt = _rt[deck];
		_assertCurrentDeckReplacementAllowed(deck);
		const token = ++rt.loadToken;
		const replacingMaster = _masterDeck === deck;
		deckLoadErrors[deck] = null;
		let track: Track | null = null, trackRequest: ReturnType<typeof getTrack> | null = null;
		let buffer: AudioBuffer | null = null;
		let anlz: DeckState['anlz'] = null;
		let hotCueSlots: HotCueSlotState[] | null = null;
		let latencySec = 0;
		let processor: _DeckProcessor | null = null;
		let candidateStemState: StemDeckState = unavailableStemDeckState();
		let candidateAutoGain: Awaited<ReturnType<typeof settleTrackAutoGain>> = { state: 'empty' };
		// Hoisted so the deferred stem upgrade decodes into the SAME context the
		// mix decoded into; re-resolving it after the swap could hand the stems a
		// rebuilt graph and a silent sample-rate mismatch.
		let loadCtx: AudioContext | null = null;
		// Stage timings + load conditions for DevTools `[perf]`; spanId binds every recordDeckLoad below to THIS load's own span (#1658).
		const { clock: perfMs, spanId } = beginDeckLoad(deck);
		const stages: Record<string, number> = {};
		const time = stageTimer(stages);
		try {
			// SPIKE-PERF: reuse a ready FE anlz cache entry (select prefetch / prior load).
			const cachedAnlz = getAnlzEntry(stable_id);
			const anlzCached = isAnlzEntryUsable(cachedAnlz);
			// A cache hit stays on the critical path but is no longer TRUSTED for
			// the session - see `revalidateAnlz`'s own doc for why.
			if (anlzCached) revalidateAnlz(stable_id);
			// A direct (uncached) fetch never blocks the load out waiting on a
			// momentarily saturated decoder (Codex finding, issue #735 follow-up,
			// discussion_r3907610439): `anlz` below must be non-null for this
			// load to publish at all, so accepting even a retryable reject here
			// is required to finish the load. WaveRow's own effect keeps asking
			// for a fetch while the published anlz is still the retryable class
			// (deckAnlzNeedsFetch), and resolveDisplayedAnlz picks up the
			// eventual terminal answer from the shared cache once it lands.
			const anlzPromise: Promise<AnlzWithVocals> = anlzCached
				? Promise.resolve(cachedAnlz.data as AnlzWithVocals)
				: (fetchAnlzForDeckLoad(stable_id) as Promise<AnlzWithVocals>);
			const audio = deckLoadAudio(stable_id, _ctx?.sampleRate ?? null, fetchAudioArrayBuffer);
			// LAZY-STEMS: the critical path fetches ONLY what first playback needs.
			// `probeStem` used to ride here as a fifth request and, being last in
			// the list behind a multi-MB audio download on a single-worker engine,
			// it held the fetch wall on its own (PR #601 measured 47% of it for a
			// 1-9ms endpoint). It now runs after the swap, in _upgradeDeckStems.
			const processorOptions = {
				onProcessorError: (error: unknown) => {
					if (_rt[deck].processor === processor) _recordProcessorFailure(deck, error);
				}
			};
			// LAZY-STEMS: EVERY load takes the mix path; the mix buffer is what first playback needs.
			// PERF win #3: decode and the worklet create start the moment the audio bytes land, overlapping
			// the track, ANLZ and hot-cue fetches instead of waiting for the slowest of the four.
			const bytesStage = time(audio.fetchStage, audio.bytes);
			// Set when a metadata fetch fails: bytes landing after that must not build a graph for a dead load.
			let abandoned = false;
			const mix = bytesStage.then((landed) => {
				// A failed sibling fetch, a newer load or engine.dispose() (which swaps _rt[deck]) ends this load first.
				if (abandoned || _rt[deck] !== rt || token !== rt.loadToken) throw new Error('load: abandoned before the mix decode started');
				const graph = (loadCtx = _ensureGraph());
				return Promise.all([landed, graph, time(audio.decodeStage, decodeDeckLoadAudio(graph, stable_id, audio, landed)), time('stretchCreate', StretchDeckProcessor.create(graph, processorOptions))] as const);
			});
			const metadata = [time('getTrack', (trackRequest = getTrack(stable_id)).catch(rethrowLibraryTrackLookupError)), time(anlzCached ? 'anlzCacheHit' : 'fetchAnlz', anlzPromise), time('fetchHotCues', fetchHotCueSlots(stable_id)), time('fetchAutoGain', settleTrackAutoGain(stable_id).then((settled) => { candidateAutoGain = settled; }))] as const;
			// As before, the first of the four fetches to fail is the error the DJ sees, a fetch failure
			// beats any decode or graph failure, and a load that fails never leaks the worklet.
			const mixSettled = mix.then((ready) => ({ ready }), (error: unknown) => ({ error }));
			const [, trackRes, requiredAnlz, requiredHotCueSlots] = await Promise.all([bytesStage, ...metadata]).catch((exc: unknown) => {
				abandoned = true;
				// A dispose that rejects (worklet ack timeout after the context closed) is logged, never left
				// unhandled, and never replaces the metadata error the DJ sees.
				void mix
					.then(([, , , orphan]) => orphan.dispose(), () => undefined)
					.catch((disposeError: unknown) => console.warn('[deck-load] orphan mix processor dispose failed', disposeError));
				throw exc;
			});
			stages.fetchWall = perfMs();
			const settled = await mixSettled;
			if ('error' in settled) throw settled.error;
			const [audioBytes, ctx, decodedMix, mixProcessor] = settled.ready;
			Object.assign(stages, audio.stats(audioBytes));
			track = trackRes.track;
			anlz = requiredAnlz;
			hotCueSlots = requiredHotCueSlots;
			buffer = truncateAtOutPoint(ctx, decodedMix, options.out_ms ?? null);
			await time('stretchLoad', mixProcessor.load(buffer));
			processor = mixProcessor;
			// `loading`, not `unavailable`: the probe has not run yet and _upgradeDeckStems settles it. A stems-off load
			// (Trackify, #3975) never runs that upgrade, so it publishes its settled answer now (PERFMODE-15).
			candidateStemState = loadStems ? loadingStemDeckState() : (stemsBlockedState() ?? unavailableStemDeckState('stems disabled for this load'));
			latencySec = await time('processorLatency', processor.latencySec()); candidateAutoGain = await freshTrackAutoGain(candidateAutoGain); // AUTOGAIN: never commit a superseded gain
			_assertUniformProcessorBlock(deck, latencySec, ctx.sampleRate);
			stages.totalBeforeSwap = perfMs();
		} catch (exc) {
			stages.failedAt = perfMs();
			recordDeckLoadKpiWhenToken(token, rt.loadToken, st, stages, 'deck-load-fail', deck, candidateStemState, spanId);
			if (processor !== null) {
				try {
					await processor.dispose();
				} catch {
					// Preserve the load failure; dispose() closes the port in finally.
				}
			}
			// RbApiError's message already reads `CODE: detail`; the title falls back to this load's own getTrack request.
			const msg = await failedDeckLoadMessage(exc, track?.title ?? trackRequest, stable_id, exc instanceof RbApiError ? exc.message : String(exc));
			if (token !== rt.loadToken) throw exc;
			deckLoadErrors[deck] = msg;
			reportDeckLoadFailure(deck, msg, exc, stages, options);
			_restartStrandedUpgrades(deck);
			throw exc;
		}
		if (
			processor === null || track === null || buffer === null || anlz === null ||
			hotCueSlots === null
		) {
			throw new Error('load: candidate deck transaction is incomplete');
		}
		const candidateProcessor = processor;
		const candidateTrack = track;
		const candidateBuffer = buffer;
		const candidateAnlz = anlz;
		await _withDeckSwap(rt, async () => {
			// Winner check through state publication is one synchronous JS turn.
			// Do not insert an await before rt.processor receives the candidate.
			if (!loadCandidateCanPublish(token, rt.loadToken)) {
				await candidateProcessor.dispose();
				return;
			}
			try {
				_assertCurrentDeckReplacementAllowed(deck);
			} catch (error) {
				await candidateProcessor.dispose();
				throw error;
			}
			if (rt.nodes === null || _ctx === null) {
				await candidateProcessor.dispose();
				throw new Error(`load: deck ${deck} audio graph is missing`);
			}
			const context = _ctx;
			const incumbentProcessor = rt.processor;
			try {
				candidateProcessor.connect(rt.nodes.analyser);
				connectStemFxSend(candidateProcessor, rt.nodes);
			} catch (error) {
				await candidateProcessor.dispose();
				if (loadCandidateCanPublish(token, rt.loadToken)) {
					const message = String(error);
					deckLoadErrors[deck] = message;
					stages.failedAt = perfMs();
					reportDeckLoadFailure(deck, message, error, stages, options);
				}
				throw error;
			}
			// LAZY-STEMS: the outgoing track may have had a stem bundle waiting for a stop that will now never come for it.
			_releasePendingStemUpgrade(rt);
			captureStemCarry(deck, token, st.stems.controls); // DECKGAP-7691: the outgoing stem mix, before it is cleared
			_clearLoadedTrackState(st);
			rt.processor = candidateProcessor;
			rt.durationSec = candidateBuffer.duration;
			rt.audioBuffer = candidateBuffer;
			rt.latencySec = latencySec;
			rt.controlActive = false;
			rt.controlLoop = null;
			rt.controlTempoRatio = 1;
			rt.controlMasterTempoEnabled = true;
			rt.controlKeyShiftSemitones = 0;
			rt.startCtxTime = 0;
			rt.startOffsetSec = 0;
			rt.pending = [];
			rt.presentation = createPresentedTransportTimeline(0);
			rt.scheduler = SCHEDULER_IDLE;
			rt.desiredActive = false;
			st.stable_id = stable_id;
			publishDeckAutoGain(deck, candidateAutoGain);
			st.edit_id = options.edit_id ?? null;
			st.edit_in_ms = options.in_ms ?? null;
			st.edit_out_ms = options.out_ms ?? null;
			st.source_path =
				typeof candidateTrack.file_path === 'string' && candidateTrack.file_path.length > 0
					? candidateTrack.file_path
					: null;
			// TrackOut spells every nullable field optional (a pydantic default
			// becomes a not-required property), so absent and null both land as
			// the deck's "unknown" null.
			st.title = candidateTrack.title ?? null;
			st.artist = candidateTrack.artist ?? null;
			st.rating = normalizeRating(candidateTrack.rating ?? null);
			applyTrackKeyFields(st, candidateTrack); // DECK-KEY-01: key, guess and the row's key_source
			_queueKeySyncFollow(); // KEYSYNC-01: a follower targeting this deck re-follows its new key
			// The decoded buffer is the audio actually scheduled. Metadata can
			// differ, so it must not define waveform bounds or transport truth.
			st.duration_ms = decodedTransportDurationMs(rt.durationSec);
			rt.metadataDurationMs = candidateTrack.duration_ms ?? null;
			const latestAnlzEntry = getAnlzEntry(stable_id);
			const usableAnlz = isAnlzEntryUsable(latestAnlzEntry) ? (latestAnlzEntry.data as AnlzWithVocals) : null;
			const latestAnlzError = latestAnlzEntry?.status === 'error' ? latestAnlzEntry.code : null;
			const { anlz: publishedAnlz, anlzError: publishedAnlzError, bpm: publishedBpm } = resolvePublishedAnlz(usableAnlz, latestAnlzError, candidateAnlz, candidateTrack.bpm ?? null);
			st.anlz = rawAnlz(publishedAnlz);
			st.anlz_error = publishedAnlzError;
			// Kept in lockstep with publishedAnlz - see `resolvePublishedAnlz`'s own doc.
			st.bpm = publishedBpm;
			st.processor_error = null;
			_graphRebuildRetryController.clearReattaching(deck);
			st.sync_error = null;
			st.stems = candidateStemState;
			st.hot_cues = _hotCuesFromSlots(holdStoredHotCues(deck, hotCueSlots, uiPrefs.hot_cue_auto_load)); // DECKCTL-9769
			st.hot_cue_revisions = _hotCueRevisionsFrom(hotCueSlots);
			st.has_rb_mapping = candidateTrack.has_rb_mapping;
			st.loop = displayLoopFrom(publishedAnlz.cues, publishedAnlz.beatgrid.beats);
			// CUES-9967: the track's active memory loop arms the safety slot on load.
			_armActiveLoop(st, rt.durationSec * 1000);
			if (replacingMaster) {
				if (_masterMode === 'locked') _masterMode = 'auto';
				_electPlayingMaster({ force: true, reason: 'unload' });
			}
			assertDeckLoadConsistency(st.stable_id, rt.durationSec, rt.processor !== null);
			if (incumbentProcessor !== null) {
				incumbentProcessor.disconnect();
				try {
					await incumbentProcessor.stop(context.currentTime);
					await incumbentProcessor.dispose();
				} catch (error) {
					try {
						await incumbentProcessor.dispose();
					} catch {
						// The original cleanup error remains the useful diagnostic.
					}
					const message = error instanceof Error ? error.message : String(error);
					pushToast(`Deck ${deck} retired processor cleanup failed - ${message}`, 'error');
				}
			}
		}).catch((exc: unknown) => {
			// A swap failure is still a load that STARTED; without this the span
			// beginDeckLoad opened never closes and later rows report stale solo=0 (#1658 review).
			stages.total = perfMs();
			recordDeckLoadKpiWhenToken(token, rt.loadToken, st, stages, 'deck-load-fail-swap', deck, candidateStemState, spanId);
			if (token === rt.loadToken) _restartStrandedUpgrades(deck); // same rule as the catch above: a superseded load leaves this to its successor
			throw exc;
		});
		stages.total = perfMs();
		if (!publishDeckLoadKpiWhenWon(token, rt.loadToken, st, stable_id, stages)) return;
		st.load_generation += 1;
		if (rt.loadToken === token && st.stable_id === stable_id) applyTrackLoadChannelReset(mixerState.channels[deck], { setFader: (v) => this.setFader(deck, v), setTrim: (v) => this.setTrim(deck, v), setFilter: (v) => this.setFilter(deck, v), setEq: (band, v) => this.setEq(deck, band, v) }); // DECKGAP-7691: only for the load that won
		recordDeckLoad(`deck-load sid=${stable_id.slice(0, 12)}`, stages, deck, candidateStemState, spanId);
		warnShortDurationOnLoad(deck, candidateTrack, candidateAnlz, candidateBuffer);
		// LAZY-STEMS, PARITY-10: deliberately NOT awaited. `load` resolves as soon
		// as the deck can play; the stem bundle (moving st.stems off `loading`) and
		// the grid land afterwards on their own. Errors are handled inside, so no rejection escapes.
		if (loadCtx === null) throw new Error('load: audio context was never resolved');
		if (loadStems) void _upgradeDeckStems(deck, stable_id, token, loadCtx, candidateBuffer);
		void _upgradeDeckBeatgrid(deck, stable_id, st, rt, token);
	}

	/** Re-read hot cues + display loop after a SAVE/CLEAR, without touching
	 * the audio graph/buffer/transport a full load() would disturb. Forces
	 * past the /anlz 1h HTTP cache and syncs the shared anlz-cache module
	 * fetchAnlz bypasses, so a later load() sees the mutation (#877) - on a
	 * partial failure that shared entry is evicted, not left stale. */
	async refreshHotCues(deck: DeckId): Promise<void> {
		const { st } = _requireLoaded(deck, 'refreshHotCues');
		const stableId = st.stable_id;
		if (stableId === null) throw new Error('refreshHotCues: deck has no stable_id');
		const generation = currentAnlzFetchGeneration();
		const revision = anlzTrackRevision(stableId);
		const [initialFresh, slots] = await Promise.all([
			fetchAnlzBypassingHttpCache(stableId),
			fetchHotCueSlots(stableId)
		]).catch((err: unknown) => {
			invalidateAnlzCacheEntry(stableId);
			throw err;
		});
		// A source switch (PARITY-02) mid-flight can supersede the fetch above;
		// re-run it under the shared guard (fetchAnlzUntilSourceConfirmed,
		// anlz-cache.svelte.ts) rather than publish a superseded grid
		// (discussion_r3973991964 P1 BLOCKING). Also re-checked here on the fast
		// path (anlzMatchesConfirmedSource): the generation counter alone misses
		// an EXTERNAL client's direct source toggle, which never bumps it
		// (discussion_r3978049099 P1 BLOCKING). Hot-cue slots are not
		// source-dependent, so the ones already fetched stay valid either way.
		// A grid edit mid-flight supersedes it too (fetchAnlzUntilTrackCurrent),
		// which installs in the same synchronous step as its revision check.
		const install = (fresh: AnlzData): void => {
			if (st.stable_id !== stableId) return; // deck was swapped mid-request
			refreshAnlzCacheEntry(stableId, fresh);
			st.anlz = rawAnlz(fresh);
			st.hot_cues = _hotCuesFromSlots(visibleHotCueSlots(deck, slots));
			st.hot_cue_revisions = _hotCueRevisionsFrom(slots);
			// A cue save mid-loop must not drop the loop that is playing (HOTCUE-LOOP-01).
			st.loop = st.loop !== null && st.loop.engaged ? st.loop : displayLoopFrom(fresh.cues, fresh.beatgrid.beats);
		};
		const current = generation === currentAnlzFetchGeneration() && revision === anlzTrackRevision(stableId);
		if (current && anlzMatchesConfirmedSource(initialFresh)) install(initialFresh);
		else await fetchAnlzUntilTrackCurrent(stableId, () => fetchAnlzBypassingHttpCache(stableId), install);
	}

	/** Q1: `pressT0Ms` is the operator's input stamp - see `$lib/rb/press-stamp`. */
	async play(deck: DeckId, pressT0Ms?: number, startAtContextSec?: number): Promise<void> {
		const { st, rt } = _requireLoaded(deck, 'play');
		if (st.processor_error === ENGINE_RECOVERED_PRESS_PLAY) st.processor_error = null;
		if (rt.desiredActive || _reverse.play(deck)) return; // transport already running (or REV took PLAY, DECKUX-16907) is a valid state
		// NOT st.beat_sync_enabled: the flag defaults ON, and a track with no
		// real grid has nothing to phase-lock with. Reading the effective flag
		// routes such a deck down the plain-transport branch instead of
		// refusing to start it at all.
		const syncActive = effectiveBeatSync(st);
		const needsScheduledMutation = transportNeedsScheduledMutation({
			playing: st.playing,
			audible: st.audible,
			controlActive: rt.controlActive,
			presentationPending: _presentationPending(rt),
			pendingScheduleCount: rt.pending.length,
			scheduleIntentCount: rt.scheduleIntentCount
		});
		// Finished tracks restart from 0 (DECKCTL-6235: from the cue with AU on) via
		// the paused-seek cursor; schedule then publishes presentation.
		const restartSec = autoCueRestartSec(uiPrefs.deck_autocue, st.cue_ms, rt.durationSec);
		// #9970: a slip pause resumes from the hidden head, which kept advancing.
		const exitsLoop = pauseHoldExitsLoop(deck);
		const slipAnchor = takePauseHold(_deckSlipHoldPort, deck) && st.slip_active ? rt.slipAnchor : null, slipBounds = [...rt.slipTempoBoundaries];
		if (slipAnchor !== null && exitsLoop) st.loop = null; // the return leaves a SLIP loop, as _resumeSlip does
		const slipAt = slipAnchor === null || _ctx === null ? null : (t: number): number => playResumePositionSec(slipHiddenPositionWithTempoBoundaries(slipAnchor, slipBounds, t), rt.durationSec, st.loop, restartSec);
		const resumeSec = slipAt !== null && _ctx !== null ? slipAt(_ctx.currentTime) : playResumePositionSec(st.position_ms / 1000, rt.durationSec, st.loop, restartSec);
		if (!needsScheduledMutation) _setPausedPosition(deck, resumeSec * 1000);
		const ctx = await _resumeContext();
		const startSec: number | ((effectiveWhen: number) => number) = slipAt !== null
			? slipAt
			: needsScheduledMutation
			? (effectiveWhen) => playResumePositionSec(
				_projectPositionAt(deck, effectiveWhen), rt.durationSec, st.loop, restartSec)
			: resumeSec;
		if (slipAt !== null) _clearSlip(deck);
		const syncClock = _syncClockMaster();
		const owned = _ownedMaster();
		if (syncActive && syncClock !== null && syncClock !== deck && !deckHasTrustedBeatGrid(deckStates[syncClock])) {
			// PLAY-25: a gridless master is a reason to start unsynced, never to refuse.
			console.info(`[beat-sync] deck ${deck} starts unsynced: master deck ${syncClock} has no usable beat grid`);
		}
		const schedulePlainTransport = async (forcedWhen?: number): Promise<void> => {
			const minimumWhen = safeTransportScheduleTime(ctx.currentTime, _transportLeadSec(deck));
			const when =
				forcedWhen === undefined ? minimumWhen : Math.max(minimumWhen, forcedWhen);
			await _schedulePress(deck, when, startSec, true, pressT0Ms);
			st.sync_error = null;
		};
		if (startAtContextSec !== undefined) {
			await schedulePlainTransport(startAtContextSec);
			// RESCUE-07: the shared-instant start (Gig rescue resume) must still
			// claim a master, or the page plays with none and AutoPlay, which
			// only arms off the playing master, never queues the next track.
			if (_masterMode === 'auto' && _masterDeck === null) {
				_electPlayingMaster({ reason: 'play-claim' });
			}
			return;
		}
		// PLAY-27: a plan the follower cannot satisfy starts it unsynced, never aborts play.
		const joinPhase = (master: DeckId, unsynced: () => Promise<void> = () => schedulePlainTransport()) =>
			joinPhaseOrStartUnsynced(deck, () => _synchronizeFollowers(master, [deck], { quietPlanRefusal: true, ...(pressT0Ms === undefined ? {} : { pressT0Ms }) }), unsynced, console.info, _toastUnlocked, (d, reason) => (deckStates[d as DeckId].sync_error = reason)); // DECKGAP-7691c: the glow's reason
		if (_masterMode === 'locked' && owned !== null && owned !== deck) {
			if (syncClock !== null && canPhaseLockTo(st, deckStates[syncClock])) {
				await joinPhase(syncClock);
			} else {
				await schedulePlainTransport();
			}
		} else if (_masterMode === 'auto' && syncClock === null) {
			await schedulePlainTransport();
			_electPlayingMaster({ reason: 'play-claim' });
			const elected = _masterDeck;
			if (elected !== null && elected !== deck && canPhaseLockTo(st, deckStates[elected])) {
				await joinPhase(elected, async () => {}); // already playing on plain transport
			}
		} else if (_masterMode === 'locked' && owned === deck && syncClock === null) {
			await schedulePlainTransport();
		} else if (syncClock === deck || !syncActive || (syncClock !== null && !canPhaseLockTo(st, deckStates[syncClock]))) {
			await schedulePlainTransport();
		} else if (syncClock !== null) {
			await joinPhase(syncClock);
		}
	}

	/** Q1: see `play` for the `pressT0Ms` contract. */
	async pause(deck: DeckId, pressT0Ms?: number): Promise<void> {
		return withPauseOrigin('command', async () => {
			this.clearQuantizedLaunch(deck);
			const rt = _rt[deck], st = deckStates[deck];
			if (rt.processor === null || rt.durationSec <= 0 || st.stable_id === null) {
				if (rt.desiredActive || st.playing) recordDeckStopOf(st); // PLAY-18: no schedule runs on this path
				rt.desiredActive = st.playing = st.audible = st.transport_pending = false;
				return;
			}
			if (_reverse.pause(deck) || !rt.desiredActive) return; // already paused is a valid state; REV pauses its own voice (DECKUX-16907)
			_bumpReanchorOperation(deck);
			const keyRampTarget = rt.keyShiftRampTargetSemitones;
			const keyRampGeneration = _bumpKeyShiftRampOperation(deck);
			if (_ctx === null) throw new Error('pause: audio graph not initialised');
			const pauseBeats = _quantizeGrid(st);
			const when = _futureScheduleTime(deck);
			const slipPause = st.slip_enabled && !st.slip_active; // #9970: anchor the hidden head at the pause instant
			let slipAnchor: SlipAnchor | null = null;
			const slipLoop = !slipPause && st.loop?.engaged === true; // this loop runs over the hidden head
			if (st.slip_enabled && st.slip_active) notePauseHold(_deckSlipHoldPort, deck, slipLoop); // before the await: a frame that sees the deck stopped keeps the hidden head
			let positionSec: number;
			try {
				positionSec = await _scheduleDeck(
					deck,
					when,
					(effectiveWhen) => {
						const projectedSec = _projectPositionAt(deck, effectiveWhen);
						if (slipPause) slipAnchor = slipAnchorAtProjection(effectiveWhen, projectedSec, _tempoAt(deck, effectiveWhen), _durationSec(deck));
						return projectedSec;
					},
					false,
					undefined,
					undefined,
					undefined,
					keyRampTarget ?? undefined,
					pressT0Ms
				);
			} catch (error: unknown) {
				clearDeckSlipHold(deck);
				throw error;
			} finally {
				if (_keyShiftRampOperationIsCurrent(deck, keyRampGeneration)) {
					rt.keyShiftRampTargetSemitones = null;
				}
			}
			const cueMs = pauseBeats !== null
				? snappedPositionMs(pauseBeats, st.anlz?.phrases, positionSec * 1000, st.quantize_grid_beats)
				: positionSec * 1000;
			st.cue_ms = cueMs;
			_abandonRoll(deck); // a roll's forced SLIP ends with the pause, as before
			if (slipAnchor !== null) _activateSlip(deck, slipAnchor, [], { allowPaused: true });
			if (st.slip_enabled && st.slip_active) notePauseHold(_deckSlipHoldPort, deck, slipLoop);
			else if (st.slip_active) _clearSlip(deck);
			// LAZY-STEMS: rest is the window a mid-play stem decode can land.
			_drainPendingStemUpgrade(deck);
		});
	}

	async cueJump(deck: DeckId, ms: number): Promise<void> {
		await this.quantizedSeek(deck, ms);
	}

	async quantizedSeek(deck: DeckId, ms: number, skipGridQuantize = false, pressT0Ms?: number, jumpBeats?: number | null): Promise<void> {
		const { st, rt } = _requireLoaded(deck, 'cueJump');
		const durMs = _durationSec(deck) * 1000;
		ms = clampSeekTargetMs(ms, durMs, 'cueJump');
		const seekBeats = _quantizeGrid(st);
		const { targetMs, exitLoop } = gridSeekDecisionMs(seekBeats, st.anlz?.phrases, ms, st.quantize_grid_beats, skipGridQuantize, st.loop); armSeekPresentedFromPressMark(deck, targetMs);
		if (targetMs > durMs) {
			throw new RangeError(`cueJump: quantized target ${targetMs} exceeds duration ${durMs}`);
		}
		// Rekordbox: seeking outside an engaged loop exits the loop and plays
		// from the clicked point. Keep modulo wrap only for in-loop transport.
		// Clear the loop BEFORE phase sync so the shared schedule path does not
		// wrap the target back into the old loop (BeatSyncMax / follower sync).
		if (exitLoop) st.loop = null;
		const scheduleLoop: LoopState | null | undefined = exitLoop ? null : undefined;
		const needsScheduledMutation = transportNeedsScheduledMutation({
			playing: rt.desiredActive,
			audible: st.audible,
			controlActive: rt.controlActive,
			presentationPending: _presentationPending(rt),
			pendingScheduleCount: rt.pending.length,
			scheduleIntentCount: rt.scheduleIntentCount
		});
		if (needsScheduledMutation) {
			if (!rt.desiredActive && deckSlipHoldKind(deck) === 'pause') _clearSlip(deck); // #9970: as _setPausedPosition
			const when = _ctx === null ? 0 : _futureScheduleTime(deck); // phase at the effective time
			const grid = !rt.desiredActive ? null : jumpBeats != null ? (st.anlz?.beatgrid?.beats ?? null) : skipGridQuantize ? null : seekBeats; // never throws on a gridless deck
			const landing = (at: number): number => phaseKeepingLandingSec(grid, _projectPositionAt(deck, at), jumpBeats ?? null, targetMs / 1000, durMs / 1000);
			const activeMaster = _beatSyncMaster();
			const syncPlan = planSeekSync({
				deck,
				transportActive: rt.desiredActive,
				beatSyncEnabled: effectiveBeatSync(st),
				activeMaster,
				beatSyncMax: uiPrefs.beat_sync_max,
				candidates: DECK_IDS.map((id) => ({
					id,
					// desiredActive covers the schedule-ack window where playing
					// lags; otherwise BeatSyncMax can miss a just-started follower.
					playing: deckStates[id].playing || _rt[id].desiredActive,
					// Effective, not raw: a gridless deck dragged into a
					// BeatSyncMax re-anchor would fail the plan and turn one
					// operator's seek into another deck's sync error.
					beatSyncEnabled: effectiveBeatSync(deckStates[id])
				}))
			});
			if (syncPlan.kind === 'follower') {
				// seekSyncMaster only returns this kind for a deck already
				// playing and already beat-synced - a re-anchor, not a join.
				await _synchronizeFollowers(syncPlan.master, [deck], {
					followerAnchorSec: { [deck]: targetMs / 1000 }, anchorOnBeat: !skipGridQuantize, // a beat jump's target is already exact (F3)
					reanchorDecks: new Set([deck]),
					...(pressT0Ms === undefined ? {} : { pressT0Ms })
				});
			} else if (syncPlan.kind === 'master-max') {
				// beatSyncMaxFollowers only returns already playing,
				// already beat-synced followers - same re-anchor contract.
				await _synchronizeFollowers(deck, syncPlan.followers, {
					masterSchedule: {
						tempoRatio: st.pitch,
						masterTempoEnabled: st.master_tempo_enabled,
						positionSec: landing
					},
					reanchorDecks: new Set(syncPlan.followers),
					...(pressT0Ms === undefined ? {} : { pressT0Ms })
				});
			} else {
				if (_ctx === null) throw new Error('cueJump: audio graph not initialised');
				await _scheduleDeck(
					deck,
					when,
					landing,
					rt.desiredActive,
					undefined,
					undefined,
					scheduleLoop,
					undefined,
					pressT0Ms
				);
			}
		} else {
			_setPausedPosition(deck, targetMs);
		}
	}

	/** DECKCTL-6235: AU parks a fresh, paused load at `ms` as its cue (a playing deck stays put). */
	parkAtCue(deck: DeckId, ms: number): void {
		const { st, rt } = _requireLoaded(deck, 'parkAtCue');
		if (st.playing || st.audible || rt.controlActive || rt.pending.length > 0) return;
		st.cue_ms = ms;
		_setPausedPosition(deck, ms);
	}

	/** The physical CUE button. Playing: return to the cue point and pause.
	 * Paused with a cue set: jump the playhead to it. Paused with no cue:
	 * set the cue at the current position. Q1: see `play` for the stamp; the
	 * seek branch also carries it through `quantizedSeek`. */
	async pressCue(deck: DeckId, pressT0Ms?: number): Promise<void> {
		const { st } = _requireLoaded(deck, 'pressCue');
		if (st.playing) {
			const target = st.cue_ms ?? 0;
			if (_ctx === null) throw new Error('pressCue: audio graph not initialised');
			await withPauseOrigin('command', () => _schedulePress(deck, _futureScheduleTime(deck), target / 1000, false, pressT0Ms));
			return;
		}
		if (st.cue_ms === null) {
			const cueBeats = _quantizeGrid(st);
			st.cue_ms =
				cueBeats !== null
					? snappedPositionMs(cueBeats, st.anlz?.phrases, st.position_ms, st.quantize_grid_beats)
					: st.position_ms;
		} else {
			await this.quantizedSeek(deck, st.cue_ms, undefined, pressT0Ms);
		}
	}

	/** CUES-10013: CALL < / > moves the cue point and playhead to the previous or
	 * next memory cue; a paused deck stays paused, a playing deck keeps playing
	 * from it. None in that direction moves nothing and returns the reason. */
	async callMemoryCue(deck: DeckId, direction: MemoryCueCallDirection, pressT0Ms?: number): Promise<MemoryCueCallPlan> {
		const { st } = _requireLoaded(deck, 'callMemoryCue');
		const plan = planMemoryCueCall(st.anlz?.cues ?? [], st.position_ms, direction);
		if (plan.kind === 'refused') return plan;
		st.cue_ms = plan.cueMs;
		await this.quantizedSeek(deck, plan.cueMs, true, pressT0Ms);
		return plan;
	}

	/**
	 * DECKUX-09: schedule `targetPositionMs` to land at `armAtPositionSec` on
	 * this deck's OWN transport clock, via the graph's normal pending-segment
	 * queue - no timer needed, since a pending segment leaves the reported
	 * position and audible playback untouched until its own startContextTime
	 * (`_commitPendingIfDue`). Returns the absolute AudioContext time the
	 * schedule lands at, for the dispatcher's armed/countdown IPC projection.
	 *
	 * Self-referential only: unlike `quantizedSeek`'s syncPlan branch, this
	 * does not additionally re-plan cross-deck follower phase (#884 scope -
	 * that is the other, unrelated meaning of BeatSyncMax, for seek).
	 * A resolver `armAt` runs inside the deck's serialized schedule, at its first possible landing.
	 */
	async armHotCueTrigger(deck: DeckId, targetPositionMs: number, armAt: ArmAtPosition, pressT0Ms?: number): Promise<number> {
		const { rt } = _requireLoaded(deck, 'armHotCueTrigger');
		if (_ctx === null) throw new Error('armHotCueTrigger: audio graph not initialised');
		// Plan at the serialized schedule's first landing (Codex P1s, PR #6834; see ScheduleWhen); return the clamped time sent.
		let landedContextTime: number | null = null;
		const armWhen = (earliestContextTime: number): number => {
			const anchor = { contextTime: earliestContextTime, positionSec: _projectPositionAt(deck, earliestContextTime), tempoRatio: _tempoAt(deck, earliestContextTime) };
			return planArm(armAt, anchor, rt.pending[rt.pending.length - 1]?.startContextTime ?? null).contextTime;
		};
		const landAt = (effectiveWhen: number): number => { landedContextTime = effectiveWhen; return targetPositionMs / 1000; };
		await _schedulePress(deck, armWhen, landAt, rt.desiredActive, pressT0Ms);
		if (landedContextTime === null) throw new Error(`armHotCueTrigger: deck ${deck} scheduled without a landing time`);
		return landedContextTime;
	}

	clearQuantizedLaunch(deck: DeckId): void {
		const rt = _rt[deck];
		const launchAt = _quantizedLaunchAt[deck];
		if (launchAt !== null) {
			rt.pending = rt.pending.filter((pending) => !(pending.active && pending.startContextTime >= launchAt));
			_quantizedLaunchAt[deck] = null;
		}
		if (!rt.controlActive) {
			if (deckStates[deck].playing) recordDeckStopOf(deckStates[deck]); // PLAY-18: a start not yet landed (an armed launch shows paused)
			rt.desiredActive = false;
			deckStates[deck].playing = false;
		}
	}

	async armQuantizedLaunch(deck: DeckId, pressT0Ms?: number): Promise<number> {
		const { st, rt } = _requireLoaded(deck, 'armQuantizedLaunch');
		const master = _syncClockMaster();
		const ctx = await _resumeContext();
		const masterState = master === null ? null : deckStates[master];
		if (master !== null && masterState === null) {
			throw new Error(`armQuantizedLaunch: deck ${master} has no state despite being the sync clock master`);
		}
		const { launchAtContextSec, followerStartSec } = computeQuantizedLaunchArm({
			followerPlaying: st.playing,
			followerDesiredActive: rt.desiredActive,
			followerTrustedGrid: st.anlz !== null && hasPhaseCapableBeatGrid(st.anlz),
			masterDeck: master,
			masterSameAsFollower: master === deck,
			masterPlaying: masterState?.playing === true,
			masterTrustedGrid:
				masterState !== null && masterState.anlz !== null && masterState.anlz !== undefined && hasPhaseCapableBeatGrid(masterState.anlz),
			nowContextTimeSec: ctx.currentTime,
			processorLeadSec: _transportLeadSec(deck),
			masterBeats: masterState === null ? [] : requirePhaseCapableBeatGrid(masterState, QUANTIZED_LAUNCH),
			masterPositionSec: master === null ? 0 : _projectPositionAt(master, ctx.currentTime),
			masterTempoRatio: master === null ? 1 : _tempoAt(master, ctx.currentTime),
			followerBeats: requirePhaseCapableBeatGrid(st, QUANTIZED_LAUNCH),
			followerPositionSec: st.position_ms / 1000
		});
		this.clearQuantizedLaunch(deck);
		rt.desiredActive = true;
		_quantizedLaunchAt[deck] = launchAtContextSec;
		const startSec = playResumePositionSec(followerStartSec, rt.durationSec, st.loop);
		await _schedulePress(deck, launchAtContextSec, startSec, true, pressT0Ms);
		return launchAtContextSec;
	}

	/** AGENT-30: the deck's presented playhead and the AudioContext time it was presented at, while still valid. */
	positionAnchor(deck: DeckId): PositionAnchor | null {
		const p = _rt[deck].presentation, st = deckStates[deck], delayMs = mixerState.headphones.master_delay_ms;
		return validAnchor(_positionAnchor[deck], { timeline: p, desired_revision: p.desired_revision, presented_revision: p.presented_revision, playing: st.playing, loop_active: st.loop?.engaged === true, master_delay_ms: delayMs });
	}

	/** The engine's AudioContext clock, for projecting an armed hot-cue
	 * trigger's remaining wait without exposing the context itself. */
	contextTimeNowSec(): number {
		// IPC query reads armed snapshots inside `$derived` before the graph
		// exists; a throw becomes a window-error flood (#6649). No graph means
		// no audio clock yet: act as "now" is infinitely far ahead so every
		// armed target_context_time / launch_at_context_sec reads as expired.
		if (_ctx === null) return Number.POSITIVE_INFINITY;
		return _ctx.currentTime;
	}
	stepState(stepId: string): 'waiting' | 'landed' | 'cancelled' | 'lost' | null { return _steps.state(stepId); } forgetStep(stepId: string): void { _steps.forget(stepId); } // AGENT-30: owned here, never inferred; kept until its runner forgets it

	async setPitch(deck: DeckId, ratio: number): Promise<void> {
		await this.setTempoRatio(deck, ratio);
	}

	async setTempoRatio(deck: DeckId, ratio: number): Promise<void> {
		const { st, rt } = _requireLoaded(deck, 'setTempoRatio');
		if (!Number.isFinite(ratio) || ratio <= 0) {
			throw new RangeError(`setTempoRatio: ratio must be > 0, got ${ratio}`);
		}
		const rangePct = pitchRanges[deck];
		if (Math.abs(ratio - 1) * 100 > rangePct + 1e-9) {
			throw new RangeError(
				`setTempoRatio: ratio ${ratio} outside the selected +-${rangePct}% range on deck ${deck}`
			);
		}
		const activeMaster = _beatSyncMaster();
		// Effective, not raw: refusing a pitch move because a lit-but-inert
		// BEAT SYNC "owns" the tempo would strand a gridless deck's fader.
		// A gridless master is not a clock either, so this follower is free.
		if (st.playing && effectiveBeatSync(st) && activeMaster !== null && activeMaster !== deck) {
			throw new Error(`setTempoRatio: disable Beat Sync before changing follower deck ${deck}`);
		}
		if (_reverse.retime(deck, ratio)) _applyPausedDeckControlSettings(st, rt, { tempoRatio: ratio }); // DECKUX-16907: REV re-anchors its voice, the parked processor keeps the setting
		else if (st.playing) {
			if (_ctx === null) throw new Error('setTempoRatio: audio graph not initialised');
			const followers =
				activeMaster === deck
					? DECK_IDS.filter(
							(candidate) =>
								candidate !== deck &&
								deckStates[candidate].playing &&
								effectiveBeatSync(deckStates[candidate])
						)
					: [];
			if (followers.length > 0) {
				// followers above is already filtered to playing +
				// beat_sync_enabled decks - a re-anchor, not a fresh join.
				await _synchronizeFollowers(deck, followers, {
					masterSchedule: {
						tempoRatio: ratio,
						masterTempoEnabled: st.master_tempo_enabled
					},
					reanchorDecks: new Set(followers)
				});
			} else {
				const when = _futureScheduleTime(deck);
				await _scheduleDeck(
					deck,
					when,
					(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
					true,
					ratio
				);
			}
		} else {
			_applyPausedDeckControlSettings(st, rt, { tempoRatio: ratio });
		}
	}

	/** Select the pitch fader range (DECKCTL-16903). The tempo is kept and the fader moves to match;
	 * only a tempo outside the new range clamps to its edge (an empty deck has no schedule to move). */
	async setPitchRange(deck: DeckId, range: PitchRange): Promise<void> {
		if (!PITCH_RANGES.includes(range)) throw new RangeError(`setPitchRange: invalid range ${range}`);
		const st = deckStates[deck];
		if (Math.abs(st.pitch - 1) * 100 > range + 1e-9) {
			const clamped = clampRatioToPitchRange(st.pitch, range);
			if (st.stable_id === null) st.pitch = clamped;
			else await this.setTempoRatio(deck, clamped);
		}
		pitchRanges[deck] = range;
	}

	async setLoop(deck: DeckId, loop: { in_ms: number; out_ms: number } | null, quantize = true): Promise<void> {
		_abandonRoll(deck);
		await this._setLoop(deck, loop, null, quantize);
	}

	/** Beat-loop callers already resolved their endpoints, and a stored
	 * loop (quantize false, DECKCTL-6235d) is engaged as saved. Do not re-snap
	 * those to the manual loop grid: that would collapse fractional loops. */
	private async _setLoop(
		deck: DeckId, loop: BeatLoopRange | null, beatLength: number | null, quantize = true
	): Promise<void> {
		const { st } = _requireLoaded(deck, 'setLoop');
		const wasPlaying = st.playing;
		const scheduleAt = wasPlaying ? _futureScheduleTime(deck) : 0;
		if (loop === null) {
			st.safety_loop = disarmSafetyLoopOnExplicitExit(st.safety_loop);
			if (st.slip_active && wasPlaying) {
				await _resumeSlip(deck);
				return;
			}
			if (wasPlaying) {
				if (_ctx === null) throw new Error('setLoop: audio graph not initialised');
				await _scheduleDeck(
					deck,
					scheduleAt,
					(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
					true,
					undefined,
					undefined,
					null
				);
			} else {
				st.loop = null;
			}
			return;
		}
		const loopBeats = _quantizeGrid(st);
		const nextLoop = resolvedLoopState(
			loop, beatLength, _durationSec(deck) * 1000, loopBeats,
			loopBeats !== null && beatLength === null && quantize ? loopGridBeats(st.quantize_grid_beats) : null
		);
		if (wasPlaying) {
			if (_ctx === null) throw new Error('setLoop: audio graph not initialised');
			const activateSlip = shouldActivateSlip(st.playing, st.slip_enabled) && !st.slip_active;
			let slipAnchor: SlipAnchor | null = null;
			await _scheduleDeck(
				deck,
				scheduleAt,
				(effectiveWhen) => {
					const positionSec = _projectPositionAt(deck, effectiveWhen);
					if (activateSlip) {
						slipAnchor = slipAnchorAtProjection(effectiveWhen, positionSec, _tempoAt(deck, effectiveWhen), _durationSec(deck));
					}
					return positionSec;
				},
				true,
				undefined,
				undefined,
				nextLoop
			);
			if (activateSlip) {
				if (slipAnchor === null) throw new Error('SLIP loop schedule did not produce an anchor');
				_activateSlip(deck, slipAnchor);
			}
		} else {
			st.loop = nextLoop;
		}
		st.last_loop = rememberedLoop(nextLoop, st.last_loop);
	}

	/** DECKUX-10478 RELOOP: engage `loop` at its in point in one transaction. */
	async jumpIntoLoop(deck: DeckId, loop: LoopState, op = 'jumpIntoLoop'): Promise<void> {
		const { st } = _requireLoaded(deck, op);
		if (!st.playing) {
			st.loop = loop;
			_setPausedPosition(deck, loop.in_ms);
			return;
		}
		if (_ctx === null) throw new Error(`${op}: audio graph not initialised`);
		await _scheduleDeck(deck, _futureScheduleTime(deck), loop.in_ms / 1000, true, undefined, undefined, loop);
	}

	/** Measured or explicitly BPM-estimated beat loop; same range re-issue is RESTART. */
	async engageBeatLoop(deck: DeckId, beats: number, startMs?: number): Promise<void> {
		_abandonRoll(deck);
		const { st } = _requireLoaded(deck, 'engageBeatLoop');
		const plan = planBeatLoop(st, beats, startMs, true);
		if (plan.kind === 'refused') throw new Error(plan.reason);
		const range = plan.range;
		const isRestart =
			st.loop !== null &&
			st.loop.engaged &&
			st.loop.beat_length === beats &&
			st.loop.bpm_estimate?.bpm === range.bpm_estimate?.bpm &&
			st.loop.in_ms === range.in_ms &&
			st.loop.out_ms === range.out_ms;
		if (isRestart) {
			const retainedLoop = st.loop as LoopState;
			if (st.playing) {
				if (_ctx === null) throw new Error('engageBeatLoop: audio graph not initialised');
				await _scheduleDeck(
					deck,
					_futureScheduleTime(deck),
					range.in_ms / 1000,
					true,
					undefined,
					undefined,
					retainedLoop
				);
			} else {
				_setPausedPosition(deck, range.in_ms);
			}
			return;
		}
		const previousLoop = st.loop === null ? null : { ...st.loop };
		await this._setLoop(deck, range, beats);
		const pending = _rt[deck].pending;
		const pendingLoop = pending[pending.length - 1]?.loop;
		const nextLoop = pendingLoop ?? st.loop;
		if (previousLoop !== null && nextLoop !== null) {
			st.safety_loop = replaceMatchingSafetyLoopSnapshot(st.safety_loop, previousLoop, nextLoop);
		}
	}

	/** Jump whole PQTZ beats, anchored on the playhead projected to the next
	 * safe schedule time so back-to-back jumps compound, including when a
	 * pending mutation (e.g. a not-yet-presented pause) has not landed yet;
	 * math + duration clamp live in beat-sync-math.ts. */
	async beatJump(deck: DeckId, beats: number): Promise<void> {
		const { st } = _requireLoaded(deck, 'beatJump');
		const grid = requireBeatGrid(st, 'beatJump');
		const rt = _rt[deck];
		// Playing: anchor on the schedule-projected playhead so back-to-back jumps
		// compound (e09c63131832). Paused: the published cursor only
		// (PERF-12839 / PERF-14877), never a control-clock projection.
		const anchorMs = rt.desiredActive
			? _projectPositionAt(deck, _futureScheduleTime(deck)) * 1000
			: st.position_ms;
		await this._beatJumpFrom(deck, st, grid, anchorMs, beats);
	}

	/** DECKUX-6794: snapped jump on the fixed bar grid (grid-features.ts); a refusal moves nothing. */
	async gridJump(deck: DeckId, bars: number) {
		const { st } = _requireLoaded(deck, 'gridJump');
		const grid = requireBeatGrid(st, 'gridJump');
		const anchorMs = _projectPositionAt(deck, _futureScheduleTime(deck)) * 1000;
		const plan = planDeckGridJump(st, grid, anchorMs, bars, _rt[deck].desiredActive);
		if (plan.kind === 'seek') await this.quantizedSeek(deck, plan.targetMs, true);
		else if (plan.kind === 'jump') await this._beatJumpFrom(deck, st, grid, anchorMs, plan.deltaBeats, true);
		return plan;
	}

	/** Issue #10263: seek to the next or previous analysed section start on its
	 * downbeat (section-jump.ts). The target is already a downbeat, so the
	 * deck's coarser quantize grid is skipped; a refusal moves nothing. */
	async sectionJump(deck: DeckId, direction: SectionJumpDirection): Promise<SectionJumpPlan> {
		const { st } = _requireLoaded(deck, 'sectionJump');
		const positionSec = _projectPositionAt(deck, _futureScheduleTime(deck));
		const plan = planSectionJump({
			positionSec,
			direction,
			phrases: st.anlz?.phrases ?? [],
			beats: st.anlz?.beatgrid?.beats ?? []
		});
		if (plan.kind === 'seek') await this.quantizedSeek(deck, plan.targetMs, true);
		return plan;
	}

	private async _beatJumpFrom(
		deck: DeckId,
		st: DeckState,
		grid: readonly AnlzBeat[],
		anchorMs: number,
		beats: number,
		snapped = false
	): Promise<void> {
		const seek = beatJumpSeekPlan(grid, anchorMs, beats, _durationSec(deck) * 1000, _rt[deck].desiredActive);
		const { targetMs } = seek;
		// A snapped grid jump already chose its bar; the deck's coarser quantize
		// must not move that target back to the beat it was counted from.
		const skipGridQuantize = snapped || seek.skipGridQuantize;
		if (st.loop !== null && st.loop.engaged) {
			const previousLoop = st.loop;
			// quantizedSeek preserves an in-range loop. Shift its exact PQTZ
			// endpoints first, then pass skipGridQuantize=true (334a50710ef0
			// defect A): the deck's own coarser 1/4/8-beat grid must never
			// re-snap the already-safe exact-beat target onto the out bound.
			const shiftedLoop = shiftLiveBeatLoopRangeMs(
				grid,
				previousLoop,
				beats,
				_durationSec(deck) * 1000
			);
			st.loop = { ...previousLoop, ...shiftedLoop };
			try {
				await this.quantizedSeek(deck, targetWithinShiftedLiveLoopMs(grid, targetMs, shiftedLoop), true, undefined, beats);
			} catch (error) {
				st.loop = previousLoop;
				throw error;
			}
			return;
		}
		await this.quantizedSeek(deck, targetMs, skipGridQuantize, undefined, beats);
	}

	/** CUES-9967: write the track's active memory loop into the safety slot,
	 * armed. Returns false and leaves the slot untouched when there is none. */
	armActiveLoopFromCues(deck: DeckId): boolean {
		const { st, rt } = _requireLoaded(deck, 'armActiveLoopFromCues');
		return _armActiveLoop(st, rt.durationSec * 1000);
	}

	/** Capture the current engaged loop as the one-slot safety loop (armed). */
	saveSafetyLoop(deck: DeckId): void {
		const { st } = _requireLoaded(deck, 'saveSafetyLoop');
		if (st.loop === null || !st.loop.engaged) {
			throw new Error(`saveSafetyLoop: deck ${deck} has no engaged loop to save`);
		}
		st.safety_loop = {
			in_ms: st.loop.in_ms,
			out_ms: st.loop.out_ms,
			beat_length: st.loop.beat_length,
			...(st.loop.bpm_estimate === undefined ? {} : { bpm_estimate: st.loop.bpm_estimate }),
			armed: true
		};
	}

	setSafetyLoopArmed(deck: DeckId, armed: boolean): void {
		if (typeof armed !== 'boolean') {
			throw new TypeError('setSafetyLoopArmed: armed must be boolean');
		}
		const { st } = _requireLoaded(deck, 'setSafetyLoopArmed');
		if (st.safety_loop === null) {
			throw new Error(`setSafetyLoopArmed: deck ${deck} has no saved safety loop`);
		}
		st.safety_loop = { ...st.safety_loop, armed };
	}

	clearSafetyLoop(deck: DeckId): void {
		const { st } = _requireLoaded(deck, 'clearSafetyLoop');
		st.safety_loop = null;
	}

	setQuantize(deck: DeckId, enabled: boolean): void {
		if (typeof enabled !== 'boolean') throw new TypeError('setQuantize: enabled must be boolean');
		const st = deckStates[deck];
		st.quantize_enabled = enabled;
		// Inert, never refused. The UI already renders Q disabled with this
		// exact sentence; the toast is for the IPC and CLI paths, where there
		// is no hovered button to read and a silent no-op would be a lie.
		if (enabled && gridFeaturesInert(st)) {
			pushToast(`Deck ${deck} QUANTIZE ${gridFeatureInertTip(st)}`, 'info');
		}
	}

	setQuantizeGrid(deck: DeckId, beats: QuantizeGrid): void {
		if (beats !== 1 && beats !== 4 && beats !== 8 && beats !== 'phase') {
			throw new TypeError("setQuantizeGrid: beats must be 1, 4, 8, or 'phase'");
		}
		const st = deckStates[deck];
		st.quantize_grid_beats = beats;
	}

	setBeatSync(deck: DeckId, enabled: boolean): Promise<void> {
		if (typeof enabled !== 'boolean') throw new TypeError('setBeatSync: enabled must be boolean');
		const st = deckStates[deck];
		st.beat_sync_enabled = enabled;
		if (!enabled) {
			_bumpReanchorOperation(deck);
			st.sync_error = null;
			// An explicit opt-out retires this deck's pending-follower records
			// too. Without this, a deck marked pending against a gridless
			// master kept that record after the DJ switched Beat Sync off, and
			// the master's later gridless settlement still processed it: with
			// no master elected (the master was paused first),
			// reconcileAfterBeatgridSettled's null-master branch abandons every
			// pending follower, which re-wrote a sync_error onto a deck that
			// had opted out, and flipped beat_sync_enabled back to false if the
			// DJ had since re-enabled it (discussion_r3919779327 P2 BLOCKING).
			// The record only ever existed to describe a wait this deck no
			// longer has, so opting out is exactly when it stops being true.
			_resyncTracking.clearPendingMembership(deck);
			return Promise.resolve();
		}
		// Same contract as setQuantize: the flag keeps the value the DJ chose,
		// the deck has nothing to lock to, and that is said out loud rather
		// than thrown into command_error.
		if (beatSyncFeaturesInert(st)) {
			pushToast(`Deck ${deck} BEAT SYNC ${beatSyncInertTip(st)}`, 'info');
			return Promise.resolve();
		}
		if (!_rt[deck].desiredActive) return Promise.resolve();
		const master = _syncClockMaster();
		if (master === null) {
			if (_masterMode === 'locked' && _ownedMaster() !== null) {
				return Promise.resolve();
			}
			_electPlayingMaster({ reason: 'beat-sync-enable' });
			const elected = _syncClockMaster();
			if (elected !== null && elected !== deck) {
				return _resnapFollowerToMaster(elected, deck).catch((error: unknown) => {
					st.beat_sync_enabled = false;
					const bounds = _tempoBounds(deck);
					const detail = error instanceof Error ? error.message : String(error);
					throw new Error(
						`cannot phase-lock within pitch [${bounds.min}, ${bounds.max}] (BAR): ${detail}`,
						{ cause: error instanceof Error ? error : undefined }
					);
				});
			}
			if (elected === null) emitSyncLog(SYNC_RESNAP_TAG, deck, { outcome: 'skipped', reason: 'no_playing_master', trigger: 'follower_reenable', follower: deck, master: null });
			return Promise.resolve();
		}
		// SYNCLOG-9650: an OFF -> ON press always re-snaps (tempo and BAR) or says why
		// not. It used to return silently when this deck was the master and when
		// the master's grid was untrusted, with SYNC lit and the decks apart.
		const action = beatSyncReenableAction({
			deck,
			playingMaster: master,
			masterGridTrusted: beatSyncClockMaster(master, deckStates[master]) !== null
		});
		switch (action.kind) {
			case 'resnap-followers':
				return _resnapFollowersOfMaster(deck);
			case 'skip': {
				if (action.reason === 'master_grid_untrusted') {
					pushToast(`Deck ${deck} BEAT SYNC: master deck ${master} has no trusted beat grid (${gridFeatureInertTip(deckStates[master])}), so there is nothing to snap to`, 'warn');
				}
				const measure = _ctx === null ? null : _syncDriftMeasure(master, deck, _ctx.currentTime);
				emitSyncLog(SYNC_RESNAP_TAG, deck, { outcome: 'skipped', reason: action.reason, trigger: 'follower_reenable', ..._syncLogFields(master, deck, measure, 'before_') });
				return Promise.resolve();
			}
			case 'join-master':
				break;
			default: {
				const _exhaustive: never = action;
				throw new Error(`Unhandled Beat Sync re-enable action: ${JSON.stringify(_exhaustive)}`);
			}
		}
		if (!syncChangeRequiresReschedule(deck, true, enabled, action.master)) {
			return Promise.resolve();
		}
		// Hard-reject impossible phase lock; never leave BEAT SYNC lit without a plan.
		// This is the FIRST lock for this deck (beat_sync_enabled just flipped
		// true above) - nothing audible was synced before, so no
		// reanchorDecks; engaging Beat Sync applies immediately.
		return _resnapFollowerToMaster(action.master, deck).catch((error: unknown) => {
			st.beat_sync_enabled = false;
			const bounds = _tempoBounds(deck);
			const detail = error instanceof Error ? error.message : String(error);
			throw new Error(
				`cannot phase-lock within pitch [${bounds.min}, ${bounds.max}] (BAR): ${detail}`,
				{ cause: error instanceof Error ? error : undefined }
			);
		});
	}

	async setMasterTempo(deck: DeckId, enabled: boolean): Promise<void> {
		if (typeof enabled !== 'boolean') throw new TypeError('setMasterTempo: enabled must be boolean');
		const st = deckStates[deck];
		if (!st.playing) {
			_applyPausedDeckControlSettings(st, _rt[deck], { masterTempoEnabled: enabled });
			return;
		}
		if (_ctx === null) throw new Error('setMasterTempo: audio graph not initialised');
		const when = _futureScheduleTime(deck);
		await _scheduleDeck(
			deck,
			when,
			(effectiveWhen) => _projectPositionAt(deck, effectiveWhen),
			true,
			undefined,
			enabled
		);
	}

	async roll(deck: DeckId, beats: number | null): Promise<void> {
		await executeDeckRoll(_deckRollPort, (d, loop, beatLength) => this._setLoop(d, loop, beatLength), deck, beats);
	}

	setReverse(deck: DeckId, enabled: boolean): Promise<void> { return _reverse.set(deck, enabled); } // DECKUX-16907: rekordbox REV (deck-reverse.ts)
	/** #9970: SLIP hot cue press (true: the hidden head took the hold) and release. */
	holdHotCueSlip(deck: DeckId, slot: HotCueSlot): boolean { return !_reverse.isReversing(deck) && pressSlipHotCue(_deckSlipHoldPort, deck, slot); }
	releaseHotCueSlip(deck: DeckId, slot: HotCueSlot): Promise<'returned' | 'ignored'> { return releaseSlipHotCue(_deckSlipHoldPort, deck, slot); }

	async setSlip(deck: DeckId, enabled: boolean): Promise<void> {
		await executeSetSlip(_deckSlipHoldPort, deck, enabled);
	}

	async nudgeKey(deck: DeckId, semitones: number): Promise<void> {
		if (!Number.isInteger(semitones) || semitones === 0 || Math.abs(semitones) > 12) throw new RangeError(`nudgeKey: semitones must be a non-zero integer from -12 to 12, got ${semitones}`);
		_requireLoaded(deck, 'nudgeKey');
		const next = _desiredKeyShiftSemitones(deck) + semitones;
		_assertKeyShift(next); // validate first: a refused nudge must not disarm KEY SYNC
		_disarmKeySync(deck); // the operator took the key back; a follow pass would undo it
		await _setDeckKeyShift(deck, next);
	}

	/** KEYSYNC-01 ladder pick or reset: put the deck at an absolute key shift
	 * (0 = original key). Key lock goes on as for KEY SYNC; the follow is
	 * disarmed so it cannot undo the pick. */
	async setKeyShift(deck: DeckId, semitones: number): Promise<void> {
		_assertKeyShift(semitones);
		const { st } = _requireLoaded(deck, 'setKeyShift');
		if (!st.master_tempo_enabled) {
			await this.setMasterTempo(deck, true);
			pushToast(`Key shift deck ${deck}: Master Tempo (key lock) turned on`, 'info');
		}
		_disarmKeySync(deck);
		if (_desiredKeyShiftSemitones(deck) !== semitones) await _setDeckKeyShift(deck, semitones);
	}

	/** KEYSYNC-01: `mode` and `target` (a deck, or 'master') update the deck's
	 * KEY SYNC settings; omitted, the deck keeps its current ones (exact, MASTER). */
	async setKeySync(deck: DeckId, enabled: boolean, options: { mode?: KeySyncMode; target?: DeckId | 'master' } = {}): Promise<void> {
		if (typeof enabled !== 'boolean') throw new TypeError('setKeySync: enabled must be boolean');
		const st = deckStates[deck];
		const rt = _rt[deck];
		if (options.mode !== undefined && !isKeySyncMode(options.mode)) throw new RangeError(`setKeySync: mode must be exact, relative or compatible, got ${String(options.mode)}`);
		if (options.target !== undefined && options.target !== 'master' && !DECK_IDS.includes(options.target)) throw new RangeError(`setKeySync: target must be a deck 1..4 or master, got ${String(options.target)}`);
		if (options.target === deck) throw new RangeError(`KEY SYNC deck ${deck} cannot follow itself`);
		if (options.mode !== undefined) st.key_sync_mode = options.mode;
		if (options.target !== undefined) st.key_sync_target = options.target === 'master' ? null : options.target;
		if (!enabled) {
			st.key_sync_enabled = false;
			const baseline = rt.keySyncBaselineSemitones;
			rt.keySyncBaselineSemitones = null;
			if (baseline !== null && st.stable_id !== null) {
				await _setDeckKeyShift(deck, baseline);
			}
			return;
		}
		_requireLoaded(deck, 'setKeySync');
		if (st.key_sync_target === null && _masterDeck === deck) throw new Error('KEY SYNC cannot be applied to the selected master deck');
		if (!st.master_tempo_enabled) { // KEYSYNC-01: a transposed deck needs key lock, or tempo moves its key again
			await this.setMasterTempo(deck, true);
			pushToast(`KEY SYNC deck ${deck}: Master Tempo (key lock) turned on`, 'info');
		}
		if (!st.key_sync_enabled) { // re-enabling keeps the operator's ORIGINAL baseline
			rt.keySyncBaselineSemitones = keySyncManualShiftBaseline(_keySyncSource(deck));
			st.key_sync_enabled = true;
		}
		const leader = keySyncLeaderDeck(deck, deckStates);
		const guessed = [deck, leader].filter((id): id is DeckId => id !== null && keySyncKeyIsGuess(deckStates[id]));
		if (guessed.length > 0) pushToast(`KEY SYNC deck ${deck} uses a guessed key (${guessed.map((id) => `deck ${id} ${deckStates[id].key_guess}?`).join(', ')})`, 'warn');
		// No usable master (restore runs before election) stays ARMED; the follow pass applies it later.
		if (deriveKeySyncStatus(deck, deckStates) === 'following') await _applyKeySyncFollow(deck).catch((error: unknown) => { _disarmKeySync(deck); throw error; });
	}

	async unload(deck: DeckId): Promise<void> {
		const st = deckStates[deck];
		const rt = _rt[deck];
		if (st.stable_id === null && rt.processor === null) return;
		if (rt.desiredActive || _reverse.isReversing(deck)) await this.pause(deck);
		const stopped = (): boolean => {
			_tickNow(); // publish from the audio clock: no frame is coming in a hidden tab
			try {
				assertDeckReplacementAllowed(deck, { playing: st.playing, audible: st.audible, transportPending: st.transport_pending, controlActive: rt.controlActive, pendingScheduleCount: rt.pending.length, scheduleIntentCount: rt.scheduleIntentCount });
				return true;
			} catch {
				return false;
			}
		};
		await awaitPresentedStop(stopped, _ctx).catch((error: unknown) => {
			if (!(error instanceof PresentedStopTimeoutError)) throw error;
			recordPerfEvent('deck-unload-stop-timeout', `deck ${deck}: ${error.message}; unloading anyway`, deck, 'error');
		});
		rt.loadToken += 1;
		_releasePendingStemUpgrade(rt);
		const processor = detachProcessorForDisposal(rt);
		if (processor !== null) {
			processor.disconnect();
			if (_ctx !== null) {
				try {
					await processor.stop(_ctx.currentTime);
				} catch (error: unknown) {
					const message = error instanceof Error ? error.message : String(error);
					pushToast(`Deck ${deck} unload cleanup failed - ${message}`, 'error');
				}
			}
			try {
				await processor.dispose();
			} catch (error: unknown) {
				const message = error instanceof Error ? error.message : String(error);
				pushToast(`Deck ${deck} processor disposal failed - ${message}`, 'error');
			}
		}
		const wasMaster = _masterDeck === deck; // elect BEFORE reconciling below, same shape as _clearLoadedTrackState (r3912339497)
		// audible/playing flip BEFORE election, same shape again: the 2s replacement wait above BREAKS on its deadline, so a pause that never reached presentation leaves st.audible true on a deck whose processor is already detached and stopped. nextPlayingMaster picks the lowest audible id, so deck 1 would re-elect ITSELF here and _reconcileStrandedFollowers' master === deck branch would then drop every stranded follower instead of handing them to the deck that is actually audible (PR #765 'Exclude the unloading deck before master election').
		st.playing = false; st.audible = false;
		if (wasMaster) {
			if (_masterMode === 'locked') _masterMode = 'auto';
			_electPlayingMaster({ force: true, reason: 'unload' });
		}
		const stranded = _beatgridResyncPorts.takePending(deck); _resyncTracking.clearForDeck(deck); // stranded captured before clearForDeck, same race as r3912339491
		_beatgridGuards.beforeClear(deck, stranded, 'unload'); // scoped, not fire-unscoped (r3912960726)
		publishDeckAutoGain(deck, { state: 'empty' });
		_rt[deck] = {
			..._emptyRuntime(),
			loadToken: rt.loadToken,
			nodes: rt.nodes,
			scheduleTail: Promise.resolve(),
			swapTail: Promise.resolve()
		};
		// The load generation is the ONE field an eject must not roll back. It
		// counts successful loads onto this slot for the life of the page, and
		// every consumer of it (the IPC snapshot, the e2e reload waits) reads
		// it as monotonic: "has a NEW load committed since the number I held?".
		// Resetting it to 0 here made that question unanswerable across the one
		// path that needs it most - a destructive replace, which unloads and
		// then loads, so a deck sitting on generation 1 went 1 -> 0 -> 1 and an
		// observer waiting for `> 1` waited for ever. Carried forward instead:
		// the slot is empty, but the count of loads it has served is history,
		// not state, and history does not un-happen.
		deckStates[deck] = { ..._emptyDeckState(deck), load_generation: st.load_generation };
		deckLoadErrors[deck] = null;
		recordPerfEvent('deck-unload', 'deck resources released', deck, 'info');
	}

	setSyncMode(deck: DeckId, mode: SyncMode): Promise<void> {
		if (mode !== 'beat' && mode !== 'bar') {
			const _exhaustive: never = mode;
			throw new TypeError(`setSyncMode: invalid sync mode ${String(_exhaustive)}`);
		}
		const st = deckStates[deck];
		st.sync_mode = mode;
		const master = _beatSyncMaster();
		if (
			!syncChangeRequiresReschedule(
				deck,
				_rt[deck].desiredActive,
				// Effective: a lit-but-inert BEAT SYNC has no schedule to
				// re-anchor, and asking for one would throw on the missing grid.
				effectiveBeatSync(st),
				master
			)
		) {
			return Promise.resolve();
		}
		if (master === null) {
			throw new Error('setSyncMode: reschedule invariant requires a selected master deck');
		}
		// syncChangeRequiresReschedule already required desiredActive and
		// beat_sync_enabled - this deck was already locked, now re-anchoring.
		return _synchronizeFollowers(master, [deck], { reanchorDecks: new Set([deck]) });
	}

	async setDeckMaster(deck: DeckId, options?: { lock?: boolean }): Promise<void> {
		const { st } = _requireLoaded(deck, 'setDeckMaster');
		// A manual pick, even of the current master, restarts the level hold and voids a queued handoff.
		_levelHandoff = LEVEL_HANDOFF_IDLE;
		_levelHandoffGeneration += 1;
		const previousMaster = _masterDeck;
		const previousMode = _masterMode;
		if (!st.audible) {
			if (options?.lock === false && _masterDeck === deck) {
				// A plain click on the paused master keeps it, in AUTO; re-electing would drop it.
				_masterMode = 'auto';
				return;
			}
			const blockers = pausedMasterSelectionBlockers(deck, deckStates);
			assertPausedMasterSelectionAllowed(deck, st.audible, blockers);
			_assignMaster(deck, 'manual');
			// A click picks a paused deck in AUTO; re-electing here would undo the pick at once.
			_masterMode = options?.lock === true ? 'locked' : options?.lock === false ? 'auto' : _masterMode;
			return;
		}
		const followers = masterSwitchFollowers(deck, deckStates).filter((candidate) =>
			effectiveBeatSync(deckStates[candidate])
		);
		const gridlessHandover = handoverMixesWithoutBeatSync(st, followers.length);
		if (gridlessHandover && !st.playing && !_rt[deck].desiredActive) return;
		if (previousMaster !== deck) {
			_bumpReanchorOperation(deck);
			await _settleInterruptedOwnedTempoRamp(deck);
		}
		_assignMaster(deck, 'manual');
		if (gridlessHandover) {
			_mixWithoutBeatSync(deck, followers, pushToast, recordPerfEvent, _clearSyncError); // PLAY-28: a gridless master stands too
		} else {
			try {
				await _synchronizeFollowers(deck, followers, { reanchorDecks: new Set(followers), quietPlanRefusal: true });
			} catch (error) {
				if (!(error instanceof BeatSyncPhaseLockError)) { _assignMaster(previousMaster); _masterMode = previousMode; throw error; }
				_toastUnlocked(error); // PLAY-27: the new master stands; unlockable followers play on unsynced
			}
		}
		if (options?.lock === true) {
			_masterMode = 'locked';
		} else if (options?.lock === false) {
			_masterMode = 'auto';
			if (!st.playing) _electPlayingMaster({ reason: 'unlock-reelect' });
		}
	}

	setStemMute(deck: DeckId, stem: StemControl, muted: boolean, pressT0Ms?: number): void {
		if (typeof muted !== 'boolean') throw new TypeError('setStemMute: muted must be boolean');
		applyStemControl(deck, stem, 'muted', muted, { ..._stemControlDeps }); _maybeHandoffOnAir();
		if (_ctx !== null) logMixerApply(STEM_MUTE_APPLY_KIND, deck, pressT0Ms, _ctx.currentTime);
	}

	setStemSolo(deck: DeckId, stem: StemControl, solo: boolean, pressT0Ms?: number, exclusive = false): void {
		if (typeof solo !== 'boolean') throw new TypeError('setStemSolo: solo must be boolean');
		applyStemControl(deck, stem, 'solo', solo, { ..._stemControlDeps, exclusive }); _maybeHandoffOnAir();
		if (_ctx !== null) logMixerApply(STEM_SOLO_APPLY_KIND, deck, pressT0Ms, _ctx.currentTime);
	}

	setStemGain(deck: DeckId, stem: StemControl, value: number): void { assertUnitRange('setStemGain', value); applyStemControl(deck, stem, 'gain', value, _stemControlDeps); }
	/** STEMPERF-11663: per-stem send (0..1 linear) into the channel's colour FX input. */
	setStemFxSend(deck: DeckId, stem: StemControl, value: number): void { assertUnitRange('setStemFxSend', value); applyStemControl(deck, stem, 'fx_send', value, _stemControlDeps); }

	setStemEqMode(deck: DeckId, enabled: boolean): void {
		applyStemEqMode(deck, enabled, (d) => mixerState.channels[d]);
	}

	/** STEM-46/47: get this deck's stems now (the decision is retryDeckStems, in stem-hydrate-wait.ts). */
	retryStems(deck: DeckId): Promise<void> {
		const { st, rt } = _requireLoaded(deck, 'retryStems');
		const held = rt.pendingStemUpgrade, ctx = _ctx, mix = rt.audioBuffer, sid = st.stable_id, token = rt.loadToken;
		return retryDeckStems(deck, sid, st.stems, {
			landHeld: held === null || ctx === null ? null : () => _landHeldStems(deck, held, ctx),
			reload: ctx === null || mix === null || sid === null ? null : () => { st.stems = loadingStemDeckState(); void _upgradeDeckStems(deck, sid, token, ctx, mix); },
			current: () => rt.loadToken === token && st.stable_id === sid
		});
	}

	captureDeckAudio(deck: DeckId): DeckAudioSnapshot {
		const st = deckStates[deck];
		if (st.processor_error !== null) {
			throw new Error(`captureDeckAudio: processor failed: ${st.processor_error}`);
		}
		const { rt } = _requireLoaded(deck, 'captureDeckAudio');
		if (_ctx === null || rt.nodes === null) {
			throw new Error('captureDeckAudio: audio graph not initialised');
		}
		_publishPresentedTransport(deck, _readOutputTimestamp(_ctx));
		if (_ctx.state !== 'running' || !st.audible) {
			throw new Error('captureDeckAudio: deck must be audible and AudioContext must be running');
		}
		const presentationContextTime = rt.presentation.last_presentation_context_time_s;
		if (presentationContextTime === null) {
			throw new Error('captureDeckAudio: audio output presentation clock has not started');
		}
		const analyser = rt.nodes.analyser;
		const frequencyDb = new Float32Array(analyser.frequencyBinCount);
		const timeDomain = new Float32Array(analyser.fftSize);
		analyser.getFloatFrequencyData(frequencyDb);
		analyser.getFloatTimeDomainData(timeDomain);
		const finiteFrequencyDb = Array.from(frequencyDb, (value) =>
			Number.isFinite(value) ? value : analyser.minDecibels
		);
		const finiteTimeDomain = Array.from(timeDomain);
		if (finiteTimeDomain.some((value) => !Number.isFinite(value))) {
			throw new Error('captureDeckAudio: analyser returned non-finite time-domain samples');
		}
		return buildDeckAudioSnapshot({
			renderContextTimeS: _ctx.currentTime,
			presentationContextTimeS: presentationContextTime,
			sampleRateHz: _ctx.sampleRate,
			fftSize: analyser.fftSize,
			frequencyDb: finiteFrequencyDb,
			timeDomain: finiteTimeDomain
		});
	}

	setAutoGainOffset(deck: DeckId, offsetDb: number | null, stableId: string): Promise<unknown> { return setDeckAutoGainUserOffset(deck, offsetDb, stableId); }
	setTrim(deck: DeckId, value: number): void {
		assertUnitRange('setTrim value', value);
		mixerState.channels[deck].trim = value;
		_applyTrimGain(deck);
		_maybeHandoffOnAir();
	}

	setEq(deck: DeckId, band: EqBand, value: number, pressT0Ms?: number): void {
		assertUnitRange('setEq value', value);
		const ch = mixerState.channels[deck], nodes = _rt[deck].nodes, db = eqDbFromKnob(value);
		_steps.cancelPlain(`eq:${deck}:${band}`, null); // the ramp below cancels the automation itself
		if (band === 'low') ch.eq_low = value;
		else if (band === 'mid') ch.eq_mid = value;
		else if (band === 'high') ch.eq_high = value;
		else { const _exhaustive: never = band; throw new Error(`Unhandled EQ band: ${_exhaustive}`); }
		if (nodes === null) return;
		if (_ctx === null) throw new Error('audio graph not initialised');
		const now = _ctx.currentTime;
		const gain = band === 'low' ? nodes.low.gain : band === 'mid' ? nodes.mid.gain : nodes.high.gain;
		applyEqRamp(gain, db, now, PARAM_SMOOTH_S); logEqApply(deck, pressT0Ms, now, PARAM_SMOOTH_S); _maybeHandoffOnAir();
	}

	setFilter(deck: DeckId, value: number, pressT0Ms?: number): void {
		assertUnitRange('setFilter value', value);
		mixerState.channels[deck].filter = value;
		const nodes = _rt[deck].nodes;
		if (nodes !== null) applyColorKnob(deck, nodes, value); // COLORFX-01: FILTER, SPACE or ECHO per channel
		if (_ctx !== null) logMixerApply(FILTER_APPLY_KIND, deck, pressT0Ms, _ctx.currentTime);
		_maybeHandoffOnAir();
	}

	setFader(deck: DeckId, value: number, pressT0Ms?: number): void {
		assertUnitRange('setFader value', value);
		mixerState.channels[deck].fader = value;
		const nodes = _rt[deck].nodes;
		_steps.cancelPlain(`fader:${deck}`, nodes === null ? null : nodes.fader.gain); // a plain set wins over a waiting step
		// A hand on the fader during a deck-move handover wins: drop the curve first (a curve and a target may not overlap).
		if (nodes !== null && _ctx !== null && _ctx.currentTime < _handoverUntilSec[deck]) { nodes.fader.gain.cancelScheduledValues(0); _handoverUntilSec[deck] = 0; }
		if (nodes !== null) _setParam(nodes.fader.gain, liveChannelFaderGainFor(value)); // Issue #9773: the channel fader curve
		_maybeHandoffOnAir();
		if (_ctx !== null) logMixerApply(FADER_APPLY_KIND, deck, pressT0Ms, _ctx.currentTime);
	}

	/** AGENT-30: a fader or EQ step that starts on `atContextSec`; the mirror (and the level handoff) take it when it lands. */
	scheduleStep(deck: DeckId, control: 'fader' | EqBand | { stem: StemControl }, value: number, atContextSec: number, stepId: string, nodes = _rt[deck].nodes, ch = mixerState.channels[deck]): void {
		assertUnitRange('scheduleStep value', value);
		if (typeof control === 'object') return _scheduleStemStep(deck, control.stem, value, atContextSec, stepId); // #14043
		const param = nodes === null ? null : control === 'fader' ? nodes.fader.gain : control === 'low' ? nodes.low.gain : control === 'mid' ? nodes.mid.gain : nodes.high.gain; if (param === null) throw new Error(`no_audio_param: deck ${deck} has no audio graph, so step ${stepId} has no ${control} AudioParam to automate`); // Sol P1 #7594: refused, never queued with no audio
		const key = control === 'fader' ? `fader:${deck}` : `eq:${deck}:${control}`;
		const startAudio = (at: number) => control === 'fader' ? param.setTargetAtTime(liveChannelFaderGainFor(value), at, PARAM_SMOOTH_S) : applyEqRamp(param, eqDbFromKnob(value), at, PARAM_SMOOTH_S);
		_steps.schedule(stepId, key, atContextSec, startAudio, () => { ch[control === 'fader' ? 'fader' : (`eq_${control}` as const)] = value; _maybeHandoffOnAir(); });
	}

	scheduleCrossfaderStep(value: number, atContextSec: number, stepId: string): void {
		assertUnitRange('scheduleCrossfaderStep value', value);
		_steps.schedule(stepId, 'crossfader', atContextSec, (at) => _applyCrossfader(value, at), () => { mixerState.crossfader = value; _maybeHandoffOnAir(); });
	}

	setCrossfader(value: number, pressT0Ms?: number): void {
		assertUnitRange('setCrossfader value', value);
		_steps.cancelPlain('crossfader', DECK_IDS.flatMap((deck) => _rt[deck].nodes?.xf.gain ?? [])); // a plain set wins over a waiting step
		mixerState.crossfader = value;
		if (_ctx !== null) { _applyCrossfader(); logMixerApply(XFADER_APPLY_KIND, null, pressT0Ms, _ctx.currentTime); }
		_maybeHandoffOnAir();
	}

	assignChannel(deck: DeckId, assign: CrossfaderAssign): void {
		if (assign !== 'A' && assign !== 'B' && assign !== 'THRU') {
			const _exhaustive: never = assign;
			throw new Error(`Unhandled crossfader assign: ${_exhaustive}`);
		}
		mixerState.channels[deck].assign = assign;
		if (_ctx !== null) _applyCrossfader();
		_maybeHandoffOnAir();
	}

	setChannelCue(deck: DeckId, enabled: boolean): void {
		if (typeof enabled !== 'boolean') throw new TypeError('channel cue enabled must be boolean');
		mixerState.channels[deck].cue_enabled = enabled;
		const nodes = _rt[deck].nodes;
		if (nodes !== null) _setParam(nodes.cue.gain, enabled ? 1 : 0);
	}

	setHeadphoneMix(value: number): void {
		assertUnitRange('setHeadphoneMix value', value);
		mixerState.headphones.mix = value;
		applyHeadphoneMix();
	}

	setHeadphoneLevel(value: number): void {
		assertUnitRange('setHeadphoneLevel value', value);
		mixerState.headphones.level = value;
		applyHeadphoneMix();
	}

	setBoothLevel = setMonitorBoothLevel;
	setBoothSignalMode = setMonitorBoothSignalMode;

	setHeadphoneOutputMode = setMonitorOutputMode; setAudioOutputMode = (mode: PerformanceAudioOutputMode): void => applyAudioOutputMode(mixerState, mode, rebuildAudioGraphKeepingDecks);
	setHeadDelayMs = setMonitorHeadDelay;
	/** CUEOUT-14: the room delay line and how a measured offset is split. */
	setMasterDelayMs = setMonitorMasterDelay;
	setHeadphoneAlignmentMode = setMonitorAlignmentMode;
	refreshHeadphoneOutputs = (): Promise<void> => refreshMonitorOutputs(_monitorSource);
	restoreSavedOutputsAtLaunch = (): Promise<void> => restoreMonitorOutputsAtLaunch(_monitorSource);
	undoLaunchOutputRestore = (): Promise<void> => undoMonitorLaunchRestore(_monitorSource);
	/** IOPIN-14: the I/O-open listing of a dev-server build; asks for device access once per origin. */
	requestIoDeviceNames = (): Promise<void> => requestMonitorDeviceNames(_monitorSource);
	/** Must be called from a visible user gesture. May briefly open the
	 * microphone to label output devices when selectAudioOutput is missing. */
	acquireHeadphoneOutput = (): Promise<void> => acquireMonitorOutput(_monitorSource);
	selectHeadphoneOutput = (deviceId: string): Promise<void> => selectMonitorOutput(deviceId, _monitorSource);
	selectBoothOutput = (deviceId: string): Promise<void> => selectMonitorBoothOutput(deviceId, _monitorSource);
	selectMasterOutput = (deviceId: string): Promise<void> => selectMonitorMasterOutput(deviceId, _monitorSource);
	selectAudioInput = (deviceId: string): Promise<void> => selectMonitorAudioInput(deviceId);

	/** Topbar master-volume slider -> master GainNode (COMPONENT-MAP 1.1). */
	setMaster(value: number): void {
		assertUnitRange('setMaster value', value);
		recordMasterWrite(); mixerState.master = value;
		if (_masterGain !== null) _setParam(_masterGain.gain, value * _ceilingGainMultiplier());
		reapplyBoothGainFromMaster();
	}

	/** #1475 M enforcement: primitives only, no prefs import here on purpose -
	 * audio-engine.svelte.ts is a hotspot file already at its fan-out ceiling,
	 * so the caller (Mixer.svelte, which already imports both this module and
	 * prefs.svelte) pushes the calibrated value in rather than this module
	 * pulling it. */
	setLevelCeiling(dbfs: number | null, enabled: boolean): void {
		setMasterCeiling(dbfs, enabled);
		if (_masterGain !== null) {
			_setParam(_masterGain.gain, mixerState.master * _ceilingGainMultiplier());
		}
	}

	/** RESCUE-02: batch resume with one shared schedule instant for every deck. */
	async rescueResumeTogether(
		plans: ReadonlyArray<{ deck: DeckId; positionSec: number }>,
		masterDeck: DeckId
	): Promise<void> {
		if (plans.length === 0) return;
		if (!plans.some((plan) => plan.deck === masterDeck)) {
			throw new RangeError(`rescueResumeTogether: master deck ${masterDeck} is not being resumed`);
		}
		const ctx = await _resumeContext();
		let sharedWhen = ctx.currentTime;
		for (const plan of plans) {
			const minimum = safeTransportScheduleTime(ctx.currentTime, _transportLeadSec(plan.deck));
			sharedWhen = Math.max(sharedWhen, minimum);
		}
		await Promise.all(
			plans.map((plan) => _scheduleDeck(plan.deck, sharedWhen, plan.positionSec, true))
		);
		// RESCUE-06: the shared schedule skips play's play-claim election, so a
		// rescued page otherwise plays with no master and AutoPlay (which only
		// arms off the playing master) never queues the next track.
		_assignMaster(masterDeck, 'play-claim');
	}

	/** RESCUE-02 Undo: stop every rescued deck at one shared schedule instant. */
	async rescueStopAllTogether(decks: readonly DeckId[]): Promise<void> {
		if (decks.length === 0) return;
		const ctx = await _resumeContext();
		let sharedWhen = ctx.currentTime;
		for (const deck of decks) {
			const minimum = safeTransportScheduleTime(ctx.currentTime, _transportLeadSec(deck));
			sharedWhen = Math.max(sharedWhen, minimum);
		}
		const stop = (deck: DeckId): Promise<number> =>
			_scheduleDeck(deck, sharedWhen, (effectiveWhen) => _projectPositionAt(deck, effectiveWhen), false);
		await withPauseOrigin('command', () => Promise.all(decks.map(stop)));
	}
}

/** The singleton engine every /performance unit imports. */
export const engine: RbAudioEngine = new RbAudioEngine();

/** PERFMODE-14: whether the Gig deck graph is still armed. */
export function gigDeckGraphIsPresent(): boolean {
	return _ctx !== null;
}

export function getMasterMode(): MasterMode {
	return _masterMode;
}

export function getMasterReason(): MasterReason {
	return _masterReason;
}

export type { MasterMode, MasterReason };
