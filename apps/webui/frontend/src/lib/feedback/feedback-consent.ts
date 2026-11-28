/**
 * Feedback consent (#15276): a pin carries support metadata (app version and
 * support ID, both filled in by the daemon) only when the operator ticks the
 * box. Unticked is the default, and the request always says which it is.
 */

export const FEEDBACK_CONSENT_LABEL = 'Attach app version and support ID';

export function withFeedbackConsent<T extends object>(
	body: T,
	consent: boolean
): T & { feedback_consent: boolean } {
	return { ...body, feedback_consent: consent };
}
