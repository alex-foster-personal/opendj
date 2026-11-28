/** Idempotent detach for the master mix tap (SET-12).
 *
 * The audio engine can tear the master bus down under a live tap (the Gig to
 * Library handover past its grace): the bus's links are already gone, and
 * `disconnect(dest)` then throws InvalidAccessError. That one error means
 * "already detached", so it is ignored; anything else still throws. */

interface Disconnectable {
	disconnect(destination?: unknown): void;
}

export function disconnectIfConnected(source: Disconnectable, destination?: unknown): void {
	try {
		if (destination === undefined) source.disconnect();
		else source.disconnect(destination);
	} catch (error) {
		if ((error as { name?: string } | null)?.name !== 'InvalidAccessError') throw error;
	}
}

export interface DetachableTap {
	node: Disconnectable;
	worklet: Disconnectable & { port: { onmessage: unknown } };
	sink: Disconnectable;
}

/** Unhook every node of a tap; each step runs even when an earlier one throws. */
export function detachTap(tap: DetachableTap): void {
	tap.worklet.port.onmessage = null;
	try {
		disconnectIfConnected(tap.node, tap.worklet);
	} finally {
		try {
			disconnectIfConnected(tap.worklet);
		} finally {
			disconnectIfConnected(tap.sink);
		}
	}
}
