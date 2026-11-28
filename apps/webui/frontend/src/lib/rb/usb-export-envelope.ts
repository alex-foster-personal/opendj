import type {
	CheckedUsbPlan,
	UsbExportPlan,
	UsbExportReadback,
	UsbProblem
} from './usb-export-types';
import type { components } from '../api-types';

type UsbExportReceipt = components['schemas']['ReceiptModel'];

/** "1, 2,3" -> [1, 2, 3]. Anything that is not a whole positive number is
 * an error naming the bad entry, never silently dropped. Empty -> []. */
export function parseTrackIds(text: string): number[] | UsbProblem {
	const parts = text
		.split(/[\s,]+/)
		.map((p) => p.trim())
		.filter((p) => p !== '');
	const ids: number[] = [];
	for (const part of parts) {
		// Above MAX_SAFE_INTEGER, Number() rounds to a different id (Sol P2 4287654324).
		const id = /^\d+$/.test(part) ? Number(part) : NaN;
		if (!Number.isSafeInteger(id) || id <= 0) {
			return {
				code: 'track_ids_invalid',
				message: `"${part}" is not a track id: use whole numbers from the template, separated by commas`
			};
		}
		ids.push(id);
	}
	return ids;
}

/** The plan answer's own envelope: a plan the screen shows and Write sends
 * back must carry every field `PlanModel` requires, with the types it
 * declares. A missing or mistyped field is contract drift, so it is refused
 * here rather than rendered (an empty playlist) or armed for a Write the
 * daemon would refuse as malformed, again and again (Sol P1 4349545535,
 * Codex 4349817101). */
const PLAN_STRINGS = [
	'plan_id',
	'scope',
	'template_path',
	'template_sha256',
	'target_root',
	'volume_label',
	'volume_uuid',
	'authorization_id',
	'output_relative_path'
] as const;
const TRACK_UPDATE_INTS = ['rating', 'bpmx100', 'color_id'] as const;
const TRACK_UPDATE_STRINGS = ['title', 'dj_comment'] as const;

function isRecord(v: unknown): v is Record<string, unknown> {
	return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function isOptional(v: unknown, ok: (x: unknown) => boolean): boolean {
	return v === undefined || v === null || ok(v);
}

const isInt = (v: unknown) => Number.isSafeInteger(v);
const isString = (v: unknown) => typeof v === 'string';

export function checkPlanEnvelope(plan: unknown): CheckedUsbPlan | UsbProblem {
	const bad: string[] = [];
	if (!isRecord(plan)) {
		bad.push('the plan');
	} else {
		for (const key of PLAN_STRINGS) if (!isString(plan[key])) bad.push(key);
		if (!isInt(plan.schema_version)) bad.push('schema_version');
		if (!Array.isArray(plan.playlists)) {
			bad.push('playlists');
		} else {
			plan.playlists.forEach((pl: unknown, i: number) => {
				if (!isRecord(pl)) return void bad.push(`playlists[${i}]`);
				if (!isString(pl.name)) bad.push(`playlists[${i}].name`);
				if (!Array.isArray(pl.track_ids) || !pl.track_ids.every(isInt))
					bad.push(`playlists[${i}].track_ids`);
				if (!isOptional(pl.parent_id, isInt)) bad.push(`playlists[${i}].parent_id`);
			});
		}
		if (!Array.isArray(plan.track_updates)) {
			bad.push('track_updates');
		} else {
			plan.track_updates.forEach((u: unknown, i: number) => {
				if (!isRecord(u)) return void bad.push(`track_updates[${i}]`);
				if (!isInt(u.id)) bad.push(`track_updates[${i}].id`);
				for (const key of TRACK_UPDATE_INTS)
					if (!isOptional(u[key], isInt)) bad.push(`track_updates[${i}].${key}`);
				for (const key of TRACK_UPDATE_STRINGS)
					if (!isOptional(u[key], isString)) bad.push(`track_updates[${i}].${key}`);
			});
		}
	}
	if (bad.length === 0) return plan as CheckedUsbPlan;
	return {
		code: 'daemon_envelope_malformed',
		message: `the daemon's plan answer is missing or malformed: ${bad.join(', ')}`
	};
}

const isRecordList = (v: unknown) => Array.isArray(v) && v.every(isRecord);
const isIntList = (v: unknown) => Array.isArray(v) && v.every(isInt);
const isBoolean = (v: unknown) => typeof v === 'boolean';

/** The fields of the apply receipt (ReceiptModel) and the read-back
 * (ReadbackModel) the daemon always sends, each with its type check. */
const RECEIPT_FIELDS: Record<string, (v: unknown) => boolean> = {
	plan_id: isString,
	volume_uuid: isString,
	output_relative_path: isString,
	output_sha256: isString,
	playlist_ids: isIntList,
	verified: isBoolean
};
const READBACK_FIELDS: Record<string, (v: unknown) => boolean> = {
	plan_id: isString,
	volume_uuid: isString,
	output_relative_path: isString,
	output_sha256: isString,
	playlists: isRecordList,
	track_updates: isRecordList,
	verified: isBoolean
};
/** UsbEjectOut fields the daemon always sends; `ejected` must be the JSON literal
 * `true`, not a truthy string (Codex 4350837641). */
const EJECT_OUT_FIELDS: Record<string, (v: unknown) => boolean> = {
	ejected: (v) => v === true,
	name: isString,
	message: isString,
	mount_path: isString
};

function malformedFields(
	answer: unknown,
	fields: Record<string, (v: unknown) => boolean>,
	whole: string
): string[] {
	if (!isRecord(answer)) return [whole];
	return Object.entries(fields)
		.filter(([key, ok]) => !ok(answer[key]))
		.map(([key]) => key);
}

/** ReceiptModel's fields that are missing or mistyped, or [] when the apply
 * answer has the shape the daemon always sends. The receipt is sent back to
 * /readback as is, so a malformed one is never forwarded (Codex 4350964742). */
export function malformedReceiptFields(receipt: unknown): string[] {
	return malformedFields(receipt, RECEIPT_FIELDS, 'the receipt');
}

/** ReadbackModel's fields that are missing or mistyped, or [] when the answer
 * has the shape the daemon always sends. The done line renders
 * `playlists.length`, so a string there would count its characters as
 * playlists verified (Codex 4350837630). */
export function malformedReadbackFields(readback: unknown): string[] {
	return malformedFields(readback, READBACK_FIELDS, 'the read-back');
}

/** The read-back evidence that does not name the reviewed plan's write:
 * plan, stick and path must match the plan and the apply receipt, and the
 * hash the receipt's. A verified read-back of some other write is not this
 * write's proof (Codex 4351495306). */
export function mismatchedReadbackEvidence(
	plan: Pick<UsbExportPlan, 'plan_id' | 'volume_uuid' | 'output_relative_path'>,
	receipt: Pick<
		UsbExportReceipt,
		'plan_id' | 'volume_uuid' | 'output_relative_path' | 'output_sha256'
	>,
	readback: Pick<
		UsbExportReadback,
		'plan_id' | 'volume_uuid' | 'output_relative_path' | 'output_sha256'
	>
): string[] {
	const fromPlan = (['plan_id', 'volume_uuid', 'output_relative_path'] as const).filter(
		(key) => receipt[key] !== plan[key] || readback[key] !== plan[key]
	);
	return readback.output_sha256 === receipt.output_sha256
		? fromPlan
		: [...fromPlan, 'output_sha256'];
}

/** A daemon error that names a code but carries no sentence is contract
 * drift, so it is shown as that, never as if the code were the sentence. */
function malformedEnvelope(daemonCode: string): UsbProblem {
	return {
		code: 'daemon_envelope_malformed',
		message: `the daemon answered ${daemonCode} without the sentence its error contract requires`
	};
}

function bodyShape(body: unknown): string {
	if (body === null || body === undefined) return 'none';
	if (Array.isArray(body)) return 'array';
	if (typeof body !== 'object') return typeof body;
	const keys = Object.keys(body);
	return keys.length === 0 ? 'empty object' : `object with ${keys.sort().join(', ')}`;
}

/** When a 200 eject answer is not a whole UsbEjectOut with `ejected: true` for the
 * mount asked, the stick stays plugged in and nothing says it is safe to pull. */
export function usbEjectUnconfirmedProblem(body: unknown, mountPath: string): UsbProblem | null {
	if (!isRecord(body)) {
		return {
			code: 'eject_unconfirmed',
			message: `The daemon did not confirm the eject (${bodyShape(body)}). Keep the stick plugged in.`
		};
	}
	const bad = Object.entries(EJECT_OUT_FIELDS)
		.filter(([key, ok]) => !ok(body[key]))
		.map(([key]) => key);
	if (bad.length > 0) {
		return {
			code: 'eject_unconfirmed',
			message: `The daemon did not confirm the eject (${bodyShape(body)}${body.ejected !== undefined ? `, ejected: ${JSON.stringify(body.ejected)}` : ''}). Keep the stick plugged in.`
		};
	}
	if (body.mount_path !== mountPath) {
		return {
			code: 'eject_unconfirmed',
			message: `The daemon confirmed ejecting ${body.mount_path}, not ${mountPath}. Keep the stick plugged in.`
		};
	}
	return null;
}

/** A code or sentence the error contract can show: a string with words in
 * it. A blank or whitespace-only one would render as nothing (Sol P1 4351562923). */
function isWords(value: unknown): value is string {
	return typeof value === 'string' && value.trim() !== '';
}

/** One sentence for any failure, from either error envelope the daemon uses:
 * `{"detail": {code, message}}` (USB routes) or `{"error", "message"}` (the
 * one-way import gate's 403). An HTTP answer with neither envelope, or an
 * envelope with a code and no sentence, is refused as malformed, never "". */
export function describeUsbProblem(exc: unknown): UsbProblem {
	if (exc !== null && typeof exc === 'object') {
		const e = exc as { name?: unknown; status?: unknown; message?: unknown; body?: unknown };
		const body = e.body as
			| {
					detail?: { code?: unknown; message?: unknown; reason?: unknown } | unknown;
					error?: unknown;
					message?: unknown;
			  }
			| null
			| undefined;
		const detail = body?.detail;
		if (detail !== null && typeof detail === 'object' && !Array.isArray(detail)) {
			const d = detail as { code?: unknown; message?: unknown; reason?: unknown };
			if (isWords(d.code)) {
				const message = isWords(d.message) ? d.message : isWords(d.reason) ? d.reason : null;
				return message === null ? malformedEnvelope(d.code) : { code: d.code, message };
			}
		}
		if (body && isWords(body.error)) {
			return isWords(body.message)
				? { code: body.error, message: body.message }
				: malformedEnvelope(body.error);
		}
		if (typeof e.status === 'number') {
			// An HTTP answer with neither envelope is contract drift, not a refusal
			// the daemon worded: name it, keeping the status and shape as context.
			return {
				code: 'daemon_envelope_malformed',
				message: `the daemon answered HTTP ${e.status} without an error envelope (body: ${bodyShape(body)})`
			};
		}
		if (typeof e.message === 'string' && e.message !== '') {
			return { code: 'daemon_unreachable', message: e.message };
		}
	}
	return { code: 'unknown_error', message: String(exc) };
}
