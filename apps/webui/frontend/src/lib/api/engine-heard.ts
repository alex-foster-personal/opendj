/**
 * When the engine last answered any typed API request (HEALTH-16486).
 *
 * The liveness dot reads this so a ping that waited behind the page's own
 * long requests (the browser opens at most six sockets per host) is not
 * painted as the engine being down while the engine is answering. Only a
 * 2xx response or an event socket frame counts: a 5xx can come from the dev
 * proxy with no engine behind it, or from the health route's own timeout.
 */

let lastAnswerAtMs: number | null = null;

export function noteEngineAnswered(nowMs: number): void {
	lastAnswerAtMs = nowMs;
}

/** Wall-clock ms of the last answer, or null before the first one. */
export function lastEngineAnswerAtMs(): number | null {
	return lastAnswerAtMs;
}
