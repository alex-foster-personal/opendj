/**
 * #8629: runtime export surface of the performance IPC barrel must stay stable
 * when types and parsers move to sibling modules (Object.keys only; type-only
 * re-exports are invisible here).
 * Issue #10580: `registerMidiLearnIpc` is an intentional barrel re-export.
 * PR #16134: the shared booth gate (`installPerformanceBoothGate`, `dispatchBoothAppliedCommand`,
 * `performanceBoothGateInstalled`, `BoothInputRefusedError`) and `registerPerformanceLinkController`
 * are intentional: the B2B Link panel and booth mirror drive the deck bus through them.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const EXPECTED = [
	'BoothInputRefusedError',
	'PERFORMANCE_PRESET_COMMAND_SCOPES',
	'PERFORMANCE_RESCUE_COMMAND_SCOPES',
	'abortPreparedPerformancePreset',
	'activePerformanceCommandSession',
	'applyShellWindowLabelsForTest',
	'claimPerformanceMount',
	'commitPerformanceLaunches',
	'currentPerformanceMount',
	'deckCommandDispatchCount',
	'deckFaderWriteCount',
	'deckLoadDispatchCount',
	'dismissPerformanceDeckError',
	'dispatchBoothAppliedCommand',
	'dispatchCallerFromStack',
	'dispatchPerformanceCommand',
	'getDeckState',
	'installLibraryCommandSession',
	'installPairingSnapshotForTest',
	'installPerformanceBoothGate',
	'installPerformanceBrowserIpc',
	'installPerformanceHotCueDriver',
	'installPerformanceHotCueDriverForTest',
	'installPerformanceQuantizedLaunchDriverForTest',
	'installRescueRingWriterHooks',
	'operatorMasterVolume',
	'pageJumpDeps',
	'parsePerformanceCommandForTest',
	'performanceBoothGateInstalled',
	'performanceCommandQueueScopes',
	'performanceCommandStatus',
	'performanceContextTimeNowSec',
	'performanceDecksAwaitingPresentation',
	'performanceForgetStep',
	'performancePositionAnchor',
	'performancePresetLifecycle',
	'performanceStepState',
	'preparePerformancePresetTransaction',
	'pushToast',
	'queryDeckRoll',
	'queryMasterMode',
	'queryPerformanceState',
	'queryQuantizedLaunchArmed',
	'queryWaveformSeekArmed',
	'recordDeckLoadRefusal',
	'registerAutoPlayNextController',
	'registerCmdkAdapter',
	'registerMidiLearnIpc',
	'registerPerformanceBrowserAdapter',
	'registerPerformanceLinkController',
	'registerPlaylistHistoryAdapter',
	'rescueRestoreLocksControls',
	'resetQuantizedLaunchArmedForTest',
	'retirePerformanceBrowserIpc',
	'runAudioIoTest',
	'runCoordinatedFromUi',
	'runPerformanceCommandFromUi',
	'runSyncScopedWork',
	'setRescueRestorePhaseForTest',
	'silencePreviewForUserLoad',
	'startPerformancePresetTransaction',
	'stopPerformancePresetTransaction',
	'uiPrefs',
	'uninstallRescueRingWriterHooks'
];

test('performance-ipc.svelte.ts runtime export names are unchanged', async () => {
	const ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	assert.deepEqual(Object.keys(ipc).sort(), EXPECTED);
});
