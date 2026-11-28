import type { components } from '../api-types';

export type UsbExportPlan = components['schemas']['PlanModel'];
/** A plan whose envelope was checked: every playlist carries its track ids,
 * which the daemon always sends (see `checkPlanEnvelope`). */
export type CheckedUsbPlan = Omit<UsbExportPlan, 'playlists'> & {
	playlists: (components['schemas']['PlaylistModel'] & { track_ids: number[] })[];
};
type UsbExportReceipt = components['schemas']['ReceiptModel'];
export type UsbExportReadback = components['schemas']['ReadbackModel'];
export type { UsbExportReceipt };

export interface UsbProblem {
	code: string;
	message: string;
}

/** What an eject notice is about: the ejected stick's listing id, the other
 * sticks listed when the eject was sent, the newest refresh started before it
 * was sent (`sinceSeq`) and the newest started when it answered (`afterSeq`).
 * A listing that shows a stick plugged in since (a same-label replacement or
 * another stick) ends the notice, so "you can pull it out" never sits beside
 * a mounted device (Codex P2 4301877384, 4301908865). That counts from any
 * listing requested after the eject was sent, since one requested while it
 * ran may already show the replacement (Sol P1 4349545524). The ejected stick
 * itself counts only in a listing requested after the eject answered: one
 * requested earlier may still show it before it was ejected. */
export interface EjectWatch {
	id: string;
	others: string[];
	sinceSeq: number;
	afterSeq: number;
}

export type UsbExportStep = 'edit' | 'planning' | 'planned' | 'writing' | 'done';

/** The one device operation in flight. A plan, a write and an eject all talk
 * to the stick, so only one runs at a time, and while it runs the screen can
 * be neither closed nor re-targeted: a user who closes during a write would
 * see no progress and could pull the stick, and a second entry point would
 * reset state the first operation's late answer then overwrites. */
export interface UsbBusy {
	token: number;
	kind: 'plan' | 'write' | 'eject';
	/** What the screen says while it runs, e.g. "Writing to GIG-A". */
	label: string;
}
