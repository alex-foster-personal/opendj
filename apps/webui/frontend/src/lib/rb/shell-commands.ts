/**
 * Desktop-shell command poll (issue #2924, ADR-0050).
 *
 * Only the installed shell (`OPENDJ_ENGINE_ORIGIN`) consumes
 * `GET /api/v1/commands/next?consumer=shell`; browser tabs must not install
 * updates. Two command types replace the bundle: `apply-update` (the release
 * channel) and `install-local-update` (a local build an agent flagged ready,
 * INSTALL-40, carrying the engine's loopback manifest URL). Two more save
 * what the window shows, `capture-still` and `capture-frames` (`opendj
 * capture`); the Electron main process checks and writes them.
 */
import { releaseBody } from '$lib/api/release-body';
import { API_BASE } from '$lib/api/base';
import { installLocalUpdate } from '$lib/rb/app-update';
import { applyUpdate, type ApplyOutcome } from '$lib/rb/update-channel';
import { electronCapture, electronSoundcloudBrowser } from '$lib/shell/native-shell';
import { detectSurface } from '$lib/rb/usage-heartbeat';

const NEXT_PATH = '/api/v1/commands/next?consumer=shell';
const POLL_MS = 1000;

export type ShellCommandDeps = {
	applyUpdate: (
		onProgress?: (progress: import('$lib/rb/update-channel').ApplyProgress) => void
	) => Promise<ApplyOutcome>;
	installLocalUpdate: (manifestUrl: string) => Promise<ApplyOutcome>;
	/** Window capture in the shell's main process; null when no Electron shell hosts the page. */
	capture: (request: unknown) => Promise<unknown> | null;
	/** One step in OJ's SoundCloud window (SC-16798); null when no Electron shell hosts the page. */
	soundcloudBrowser: (request: unknown) => Promise<unknown> | null;
	/** The pad controls share the store's UI/agent setters and return actual state. */
	setNotesPad: (
		command:
			| { type: 'set-notes-pad-open'; open: boolean }
			| { type: 'set-notes-dark-paper'; dark: boolean }
	) => Promise<{ open: boolean; dark: boolean }>;
};

const defaultDeps = (): ShellCommandDeps => ({
	applyUpdate,
	installLocalUpdate,
	capture: (request) => electronCapture(request),
	soundcloudBrowser: (request) => electronSoundcloudBrowser(request),
	setNotesPad: async (command) => {
		const store = await import('$lib/set-notes/store.svelte');
		return store.applySetNotesPadCommand(command);
	}
});

/** `opendj capture still|frames` (apps/webui/server/shell_capture.py). */
const CAPTURE_TYPES = new Set(['capture-still', 'capture-frames']);

type ShellResult = {
	status: 'succeeded' | 'failed';
	outcome: string;
	error?: string;
	capture?: Record<string, unknown>;
	browser?: Record<string, unknown>;
	applied?: { open: boolean; dark: boolean };
};

/** The main process answers {kind: 'captured', ...} or {kind: 'refused', reason}. */
async function runCapture(
	command: Record<string, unknown>,
	deps: ShellCommandDeps
): Promise<ShellResult> {
	const refused = (error: string): ShellResult => ({
		status: 'failed',
		outcome: 'refused',
		error
	});
	let answer: unknown;
	try {
		const pending = deps.capture(command);
		if (pending === null) {
			return refused('window capture needs the Open DJ Electron app');
		}
		answer = await pending;
	} catch (error) {
		return refused(error instanceof Error ? error.message : String(error));
	}
	const record = answer as { kind?: unknown; reason?: unknown } | null;
	if (record !== null && typeof record === 'object' && record.kind === 'captured') {
		return {
			status: 'succeeded',
			outcome: 'captured',
			capture: record as Record<string, unknown>
		};
	}
	return refused(
		record !== null && typeof record?.reason === 'string'
			? record.reason
			: 'the shell gave no capture result'
	);
}

/** The main process answers {kind: 'browsed', ...} or {kind: 'refused', reason} (SC-16798). */
async function runSoundcloudBrowser(
	command: Record<string, unknown>,
	deps: ShellCommandDeps
): Promise<ShellResult> {
	const refused = (error: string): ShellResult => ({ status: 'failed', outcome: 'refused', error });
	let answer: unknown;
	try {
		const pending = deps.soundcloudBrowser(command);
		if (pending === null) return refused('the SoundCloud browser needs the Open DJ Electron app');
		answer = await pending;
	} catch (error) {
		return refused(error instanceof Error ? error.message : String(error));
	}
	const record = answer as { kind?: unknown; reason?: unknown } | null;
	if (record !== null && typeof record === 'object' && record.kind === 'browsed') {
		return { status: 'succeeded', outcome: 'browsed', browser: record as Record<string, unknown> };
	}
	return refused(
		record !== null && typeof record?.reason === 'string'
			? record.reason
			: 'the shell gave no SoundCloud browser result'
	);
}

type ShellNextBody = {
	id?: string;
	kind?: string;
	command?: {
		type?: string;
		available_version?: string;
		manifest_url?: string;
		open?: unknown;
		dark?: unknown;
	};
};

function shellResultFromOutcome(outcome: ApplyOutcome): {
	status: 'succeeded' | 'failed';
	outcome: ApplyOutcome['kind'];
	error?: string;
} {
	if (outcome.kind === 'installed') {
		return { status: 'succeeded', outcome: 'installed' };
	}
	if (outcome.kind === 'no-update') {
		return {
			status: 'failed',
			outcome: 'no-update',
			error: 'the Tauri updater reported no update after apply was requested'
		};
	}
	return { status: 'failed', outcome: 'refused', error: outcome.reason };
}

export async function dispatchShellCommand(
	body: ShellNextBody,
	deps: ShellCommandDeps = defaultDeps()
): Promise<ShellResult> {
	const command = body.command;
	if (command == null || typeof command.type !== 'string') {
		return {
			status: 'failed',
			outcome: 'refused',
			error: 'shell command missing type'
		};
	}
	if (CAPTURE_TYPES.has(command.type)) {
		return runCapture(command as Record<string, unknown>, deps);
	}
	if (command.type === 'sc-browser') {
		return runSoundcloudBrowser(command as Record<string, unknown>, deps);
	}
	if (command.type === 'apply-update') {
		return shellResultFromOutcome(await deps.applyUpdate());
	}
	if (command.type === 'install-local-update') {
		if (typeof command.manifest_url !== 'string' || command.manifest_url === '') {
			return {
				status: 'failed',
				outcome: 'refused',
				error: 'install-local-update missing manifest_url'
			};
		}
		return shellResultFromOutcome(await deps.installLocalUpdate(command.manifest_url));
	}
	if (command.type === 'set-notes-pad-open' || command.type === 'set-notes-dark-paper') {
		const expectedKey = command.type === 'set-notes-pad-open' ? 'open' : 'dark';
		const keys = Object.keys(command);
		if (
			keys.length !== 2 ||
			!keys.includes('type') ||
			!keys.includes(expectedKey) ||
			typeof command[expectedKey] !== 'boolean'
		) {
			return {
				status: 'failed',
				outcome: 'refused',
				error: `${command.type} requires a boolean ${expectedKey} field`
			};
		}
		try {
			const applied = await deps.setNotesPad(
				command.type === 'set-notes-pad-open'
					? { type: command.type, open: command.open as boolean }
					: { type: command.type, dark: command.dark as boolean }
			);
			return { status: 'succeeded', outcome: 'applied', applied };
		} catch (error) {
			return {
				status: 'failed',
				outcome: 'refused',
				error: error instanceof Error ? error.message : String(error)
			};
		}
	}
	return {
		status: 'failed',
		outcome: 'refused',
		error: `unknown shell command type: ${command.type}`
	};
}

export function installShellCommandPoll(deps: ShellCommandDeps = defaultDeps()): () => void {
	if (typeof window === 'undefined') {
		return () => {};
	}
	if (detectSurface(window as Window & { OPENDJ_ENGINE_ORIGIN?: unknown }) !== 'desktop-shell') {
		return () => {};
	}

	let handling = false;

	const tick = async (): Promise<void> => {
		if (handling) return;
		handling = true;
		try {
			let response: Response;
			try {
				response = await fetch(`${API_BASE}${NEXT_PATH}`);
			} catch {
				// Engine unreachable: same class as usage-heartbeat, not an
				// unhandledrejection (Safari `Load failed`).
				return;
			}
			if (!response.ok) {
				releaseBody(response);
				return;
			}
			const body = (await response.json()) as ShellNextBody | null;
			if (body == null || typeof body.id !== 'string' || body.kind !== 'shell') {
				return;
			}
			const result = await dispatchShellCommand(body, deps);
			try {
				releaseBody(
					await fetch(`${API_BASE}/api/v1/commands/${body.id}/result`, {
						method: 'POST',
						headers: { 'content-type': 'application/json' },
						body: JSON.stringify(result)
					})
				);
			} catch {
				return;
			}
		} finally {
			handling = false;
		}
	};

	const intervalId = setInterval(() => {
		void tick();
	}, POLL_MS);
	void tick();
	return () => clearInterval(intervalId);
}
