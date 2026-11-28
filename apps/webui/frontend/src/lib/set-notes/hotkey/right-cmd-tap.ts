/**
 * SETNOTE-6340b: a lone TAP of the right Cmd (or right Ctrl) key.
 *
 * Arms on keydown of a right-hand modifier while no other key is down, fires
 * on its keyup. Any other keydown in between is a chord (right-Cmd+C) and
 * disarms, so copy/paste with the right hand never toggles the pad. The left
 * modifiers never arm: they are the ones every chord in the app is typed with.
 * A left+right pair of the same modifier (MetaLeft+MetaRight) is a chord too
 * (SETNOTE-9940): holding left Cmd and tapping right Cmd never toggles the pad.
 *
 * SETNOTE-17115: a lone right Option tap toggles the pad too, but never from a
 * text field. Option types characters on macOS (Opt+E, Opt+U), so a field is
 * where Option belongs to the typist; Cmd and Ctrl type nothing, which is why
 * their tap still works inside the pad's own editor. Left Option never arms: it
 * is the sampler and technically-working reveal key.
 */
import { isTextEntryTarget } from '$lib/keyboard/text-entry-target';

export const RIGHT_CMD_CODE = 'MetaRight';
export const RIGHT_CTRL_CODE = 'ControlRight';
export const RIGHT_OPT_CODE = 'AltRight';

function _isTapCode(code: string): boolean {
	return code === RIGHT_CMD_CODE || code === RIGHT_CTRL_CODE || code === RIGHT_OPT_CODE;
}

/** Right Option arms only outside text entry; the Cmd and Ctrl taps arm anywhere. */
function _canArm(e: TapKeyEvent): boolean {
	return e.code !== RIGHT_OPT_CODE || !isTextEntryTarget(e.target ?? null);
}

export interface TapKeyEvent {
	code: string;
	repeat?: boolean;
	target?: EventTarget | null;
}

export interface RightCmdTapDetector {
	keyDown(e: TapKeyEvent): void;
	/** Returns true when this keyup completes a tap. */
	keyUp(e: TapKeyEvent): boolean;
	blur(): void;
}

export function createRightCmdTapDetector(): RightCmdTapDetector {
	const down = new Set<string>();
	let armed: string | null = null;
	return {
		keyDown(e) {
			if (e.repeat) return;
			if (armed !== null && e.code !== armed) armed = null;
			else if (_isTapCode(e.code) && down.size === 0 && _canArm(e)) armed = e.code;
			down.add(e.code);
		},
		keyUp(e) {
			// macOS delivers no keyup for keys released while Cmd is held, so
			// anything still recorded as down is stale once Cmd lets go.
			if (e.code.startsWith('Meta')) down.clear();
			else down.delete(e.code);
			if (armed === null || e.code !== armed) return false;
			armed = null;
			return true;
		},
		blur() {
			down.clear();
			armed = null;
		}
	};
}
