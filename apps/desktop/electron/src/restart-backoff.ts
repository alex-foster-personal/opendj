// Engine restart pacing (ENGINE-SUPERVISE-BACKOFF).
//
// The supervisor never gives up on a dead engine: it retries with exponential
// backoff (1 s, 2 s, 4 s ... capped at 60 s), the same shape as systemd
// `RestartSec` with `RestartSteps`/`RestartMaxDelaySec` and supervisord's
// `startretries` backoff. The count resets only once a restarted engine has
// stayed healthy for a full stable window, so an engine that boots and then
// dies straight away (a crash loop) keeps backing off instead of thrashing.
// After `dialogAfterFailures` failed attempts in a row the user is told once,
// and retries carry on at the cap.
//
// Pure: no timers, no clock. The supervisor passes `now` in.

export interface RestartBackoffPolicy {
	initialMs: number;
	factor: number;
	maxMs: number;
	/** A restarted engine must stay healthy this long before the attempt count resets. */
	stableResetMs: number;
	/** Consecutive failed restart attempts before the user is told (retries continue). */
	dialogAfterFailures: number;
}

export const RESTART_BACKOFF: RestartBackoffPolicy = {
	initialMs: 1_000,
	factor: 2,
	maxMs: 60_000,
	stableResetMs: 60_000,
	dialogAfterFailures: 8
};

/** Delay before restart attempt `attempt` (0-based): 1 s, 2 s, 4 s ... capped at `maxMs`. */
export function restartDelayMs(attempt: number, policy: RestartBackoffPolicy = RESTART_BACKOFF): number {
	if (!Number.isInteger(attempt) || attempt < 0) throw new Error(`restart attempt must be a non-negative integer, got ${attempt}`);
	return Math.min(policy.maxMs, policy.initialMs * policy.factor ** attempt);
}

export class RestartBackoff {
	/** Restart attempts since the engine last ran stably. */
	attempts = 0;
	/** Failed restart attempts in a row. */
	failures = 0;
	nextAttemptAt: number | null = null;
	private healthySince: number | null = null;
	private told = false;

	constructor(readonly policy: RestartBackoffPolicy = RESTART_BACKOFF) {}

	/** The engine died: schedule the next attempt from the current count. */
	scheduleAfterDeath(now: number): void {
		this.healthySince = null;
		this.nextAttemptAt = now + restartDelayMs(this.attempts, this.policy);
	}

	due(now: number): boolean {
		return this.nextAttemptAt !== null && now >= this.nextAttemptAt;
	}

	/** An attempt is starting now. */
	recordAttempt(): void {
		this.attempts += 1;
		this.nextAttemptAt = null;
	}

	recordFailure(now: number): void {
		this.failures += 1;
		this.nextAttemptAt = now + restartDelayMs(this.attempts, this.policy);
	}

	recordSuccess(now: number): void {
		this.failures = 0;
		this.told = false;
		this.nextAttemptAt = null;
		this.healthySince = now;
	}

	/** A health probe passed. Resets the count once the engine has been up for the stable window. */
	noteHealthy(now: number): void {
		if (this.healthySince === null) this.healthySince = now;
		if (this.attempts > 0 && now - this.healthySince >= this.policy.stableResetMs) this.attempts = 0;
	}

	/** True exactly once per failure streak, when it reaches `dialogAfterFailures`. */
	shouldTellUser(): boolean {
		if (this.told || this.failures < this.policy.dialogAfterFailures) return false;
		this.told = true;
		return true;
	}

	/** User asked for a restart now: skip the wait, keep the count. */
	expedite(now: number): void {
		this.nextAttemptAt = now;
	}
}
