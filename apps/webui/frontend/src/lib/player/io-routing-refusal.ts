/** A rejected audio I/O choice that the operator can correct in the panel. */
export type IoRoutingRefusalBus = 'master' | 'cue' | 'booth' | 'input';
export type IoRoutingRefusalCode = 'invalid' | 'unsupported';

export interface IoRoutingRefusal {
	bus: IoRoutingRefusalBus;
	device_id: string;
	message: string;
	code: IoRoutingRefusalCode;
}

export class IoRoutingRefusalError extends Error {
	readonly refusal: IoRoutingRefusal;
	readonly code: IoRoutingRefusalCode;

	constructor(refusal: IoRoutingRefusal) {
		super(refusal.message);
		this.name = 'IoRoutingRefusalError';
		this.refusal = { ...refusal };
		this.code = refusal.code;
	}
}

export function isIoRoutingRefusalError(error: unknown): error is IoRoutingRefusalError {
	return error instanceof IoRoutingRefusalError;
}
