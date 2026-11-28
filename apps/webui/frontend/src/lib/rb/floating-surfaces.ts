/** UX-FLOAT-01: floating surfaces settle after a changing viewport quiets. */

export interface FloatingViewport {
	width: number;
	height: number;
}

export interface FloatingViewportSettler {
	schedule: () => void;
	destroy: () => void;
}

const VIEWPORT_SETTLE_INTERVAL_MS = 25;
const QUIET_SAMPLES_REQUIRED = 4;

function copyViewport(viewport: FloatingViewport): FloatingViewport {
	return { width: viewport.width, height: viewport.height };
}

function sameViewport(left: FloatingViewport, right: FloatingViewport): boolean {
	return left.width === right.width && left.height === right.height;
}

/**
 * Poll a viewport after a resize until it has produced four quiet samples.
 * There is deliberately no idle interval: callers schedule only from an
 * observed viewport change and destroy the controller with the surface.
 */
export function createFloatingViewportSettler(
	readViewport: () => FloatingViewport,
	onSettled: (viewport: FloatingViewport) => void
): FloatingViewportSettler {
	let timeout: ReturnType<typeof setTimeout> | undefined;
	let destroyed = false;

	function stop(): void {
		if (timeout === undefined) return;
		clearTimeout(timeout);
		timeout = undefined;
	}

	function schedule(): void {
		if (destroyed) return;
		stop();

		let candidate = copyViewport(readViewport());
		let quietSamples = 0;
		function sample(): void {
			if (destroyed) {
				stop();
				return;
			}

			const current = copyViewport(readViewport());
			if (sameViewport(current, candidate)) {
				quietSamples += 1;
			} else {
				candidate = current;
				quietSamples = 0;
			}

			if (quietSamples < QUIET_SAMPLES_REQUIRED) {
				timeout = setTimeout(sample, VIEWPORT_SETTLE_INTERVAL_MS);
				return;
			}
			timeout = undefined;
			onSettled(candidate);
		}

		timeout = setTimeout(sample, VIEWPORT_SETTLE_INTERVAL_MS);
	}

	function destroy(): void {
		if (destroyed) return;
		destroyed = true;
		stop();
	}

	return { schedule, destroy };
}
