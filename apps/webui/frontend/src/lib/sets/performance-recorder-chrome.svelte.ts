/** Shared /performance REC chrome: status polling, master tap, picker open/stop. */

import { onDestroy } from 'svelte';
import { getRecorderStatus, type RecorderStatus } from '../../routes/sets/sets-api';
import {
	captureFailureMessage,
	recordRailState,
	stopPerformanceRecorder,
	updateRetainedCaptureFailure,
	type RetainedCaptureFailure
} from './performance-recorder';
import { pushToast } from '$lib/stores.svelte';
import {
	REC_STATUS_UNREACHABLE_GROUP,
	REC_STATUS_UNREACHABLE_LIMIT,
	recorderStatusRetryMs,
	recorderStatusUnreachable,
	recorderStatusUnreachableMessage
} from './recorder-status-retry';
import {
	loadRecordInputPicker,
	type RecordInputPickerComponent
} from './record-input-picker-loader';

const idleStatus: RecorderStatus = {
	active: false,
	session_id: null,
	pid: null,
	owned: false,
	recoverable: false,
	capture: 'none',
	capture_error: null
};

let sharedChrome: ReturnType<typeof createPerformanceRecorderChrome> | null = null;
let consumers = $state<(() => boolean)[]>([]);
let stopPolling: (() => void) | null = null;

/** One chrome per page: the top-bar REC and browser rail share status and master tap.
 *  The status polling lives in an effect root owned by the chrome, not by whichever
 *  component created it first, so a Gig -> Library -> Gig remount keeps following
 *  the server; it runs while any mounted consumer is recordable and stops with the last. */
export function usePerformanceRecorderChrome(recordable: () => boolean) {
	if (sharedChrome === null) {
		// Created in its own root so its $derived rail is not owned (and frozen) by
		// the first component that asked for it.
		$effect.root(() => {
			sharedChrome = createPerformanceRecorderChrome(() => consumers.some((gate) => gate()));
		});
	}
	const chrome = sharedChrome!;
	consumers = [...consumers, recordable];
	if (stopPolling === null) stopPolling = $effect.root(() => chrome.watchStatus());
	onDestroy(() => {
		consumers = consumers.filter((gate) => gate !== recordable);
		if (consumers.length === 0) {
			stopPolling?.();
			stopPolling = null;
		}
	});
	return chrome;
}

export function createPerformanceRecorderChrome(recordable: () => boolean) {
	let recorder = $state<RecorderStatus>({ ...idleStatus });
	let retainedFailure = $state<RetainedCaptureFailure | null>(null);
	const rail = $derived(recordRailState(recorder, retainedFailure));
	let recorderBusy = $state(false);
	let RecordInputPicker = $state<RecordInputPickerComponent | null>(null);
	let pickerVariant = $state<'modal' | 'popover'>('modal');
	let tapSession: string | null = null;
	let stopping = false;
	let reconciliationGeneration = 0;
	let tapAttempt = 0;
	let statusRetry = $state<{ after: number } | null>(null);
	let unreachableReads = 0;
	let failureShown = false;

	/** The status poll, retry and failure-toast effects, run inside the caller's effect root. */
	function watchStatus(): void {
		$effect(() => {
			if (statusRetry !== null) return;
			const after = rail.poll;
			if (after === null || !recordable()) return;
			const timer = setTimeout(() => void refreshRecorderStatus(), after);
			return () => clearTimeout(timer);
		});

		$effect(() => {
			const retry = statusRetry;
			if (retry === null || !recordable()) return;
			const timer = setTimeout(() => refreshRecorderStatus(), retry.after);
			return () => clearTimeout(timer);
		});

		$effect(() => {
			const failure = captureFailureMessage(recorder);
			if (failure !== null && !failureShown) pushToast(failure, 'error');
			failureShown = failure !== null;
		});
	}

	function desiredMasterSession(status: RecorderStatus): string | null {
		return status.active && status.owned && status.capture_source === 'master'
			? status.session_id
			: null;
	}

	async function syncMasterTap(status: RecorderStatus): Promise<void> {
		const generation = ++reconciliationGeneration;
		const id = desiredMasterSession(status);
		if (tapSession !== id) {
			tapSession = null;
			tapAttempt += 1;
		}
		const m = await import('$lib/sets/master-mix-capture');
		if (generation !== reconciliationGeneration) return;
		m.reconcileMasterMixCaptureOwnership(id);
		if (
			generation !== reconciliationGeneration ||
			desiredMasterSession(recorder) !== id ||
			stopping ||
			id === null
		)
			return;
		if (tapSession === id) return;
		const attempt = ++tapAttempt;
		tapSession = id;
		try {
			await m.ensureMasterMixCapture(id, (why) => pushToast(`Set recording: ${why}`, 'error'));
		} catch (error: unknown) {
			const stillCurrent =
				tapSession === id && tapAttempt === attempt && desiredMasterSession(recorder) === id;
			if (!stillCurrent) return;
			tapSession = null;
			if (error instanceof m.MasterMixCancelled) {
				console.info(`master mix: ${error.message}`);
				return;
			}
			throw error;
		}
	}

	async function stopMasterTap(): Promise<void> {
		tapSession = null;
		await (await import('$lib/sets/master-mix-capture')).stopMasterMixCapture();
	}

	function setRecorder(status: RecorderStatus): void {
		retainedFailure = updateRetainedCaptureFailure(retainedFailure, status);
		recorder = status;
		void syncMasterTap(status).catch((error: unknown) => {
			if (desiredMasterSession(recorder) !== desiredMasterSession(status)) return;
			pushToast(`REC failed: the master mix could not be recorded: ${String(error)}`, 'error');
		});
	}

	async function refreshRecorderStatus(): Promise<void> {
		if (!recordable()) return;
		try {
			setRecorder(await getRecorderStatus());
			unreachableReads = 0;
			statusRetry = null;
		} catch (error) {
			if (!recorderStatusUnreachable(error)) {
				unreachableReads = 0;
				statusRetry = null;
				pushToast(`REC status failed: ${String(error)}`, 'error', undefined, error);
				return;
			}
			unreachableReads += 1;
			statusRetry = { after: recorderStatusRetryMs(unreachableReads) };
			if (unreachableReads === REC_STATUS_UNREACHABLE_LIMIT) {
				pushToast(
					recorderStatusUnreachableMessage(unreachableReads, error),
					'error',
					undefined,
					error,
					{},
					REC_STATUS_UNREACHABLE_GROUP
				);
			}
		}
	}

	function mount(): void {
		if (recordable()) void refreshRecorderStatus();
	}

	async function openPicker(variant: 'modal' | 'popover'): Promise<void> {
		pickerVariant = variant;
		RecordInputPicker = await loadRecordInputPicker();
	}

	function closePicker(): void {
		RecordInputPicker = null;
	}

	async function togglePerformanceRecording(): Promise<void> {
		recorderBusy = true;
		try {
			const status = await getRecorderStatus();
			if (status.active && status.owned) {
				stopping = true;
				try {
					setRecorder(status);
					await stopMasterTap();
					setRecorder(await stopPerformanceRecorder(status));
				} finally {
					stopping = false;
				}
				pushToast('Recording stopped and session finalized.', 'info');
				closePicker();
				return;
			}
			setRecorder(status);
			if (status.active) return;
			await openPicker('modal');
		} catch (error) {
			pushToast(`REC failed: ${String(error)}`, 'error');
		} finally {
			recorderBusy = false;
		}
	}

	async function openRecordPanel(): Promise<void> {
		if (recorderBusy) return;
		recorderBusy = true;
		try {
			const status = await getRecorderStatus();
			if (status.active && status.owned) {
				stopping = true;
				try {
					setRecorder(status);
					await stopMasterTap();
					setRecorder(await stopPerformanceRecorder(status));
				} finally {
					stopping = false;
				}
				pushToast('Recording stopped and session finalized.', 'info');
				closePicker();
				return;
			}
			setRecorder(status);
			if (status.active) return;
			await openPicker('popover');
		} catch (error) {
			pushToast(`REC failed: ${String(error)}`, 'error');
		} finally {
			recorderBusy = false;
		}
	}

	function onPickerStarted(status: RecorderStatus): void {
		setRecorder(status);
		closePicker();
	}

	return {
		mount,
		watchStatus,
		get recorder() {
			return recorder;
		},
		get rail() {
			return rail;
		},
		get recorderBusy() {
			return recorderBusy;
		},
		get RecordInputPicker() {
			return RecordInputPicker;
		},
		get pickerVariant() {
			return pickerVariant;
		},
		refreshRecorderStatus,
		togglePerformanceRecording,
		openRecordPanel,
		closePicker,
		onPickerStarted
	};
}
