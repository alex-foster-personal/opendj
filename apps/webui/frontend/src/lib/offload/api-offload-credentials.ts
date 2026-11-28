/**
 * Cloud offload credentials client (OFFLOAD-16557): the Settings > Cloud offload
 * row and `opendj cloud configure|test|credentials` call the same three routes.
 * The secret is sent on PUT only and never comes back: GET says set or unset.
 */
import { api, unwrap } from '../api/client';

export type CredentialSource = 'settings' | 'keychain' | 'env' | 'unset';

export interface CredentialField {
	source: CredentialSource;
	set: boolean;
	value?: string | null;
}

export interface OffloadCredentials {
	fields: Record<string, CredentialField>;
	keychain_available: boolean;
	settings_path: string;
}

export interface OffloadCredentialsPatch {
	account_id?: string;
	access_key_id?: string;
	bucket?: string;
	secret_access_key?: string;
}

export interface OffloadCredentialsTest {
	ok: boolean;
	bucket?: string | null;
	error?: string | null;
	/** Required fields no source has, by variable name; empty when the test reached R2. */
	missing?: string[];
}

/** The on-screen label of each field, keyed by both its variable and its PUT body name. */
const FIELD_LABELS: Record<string, string> = {
	R2_ACCOUNT_ID: 'Account ID',
	account_id: 'Account ID',
	R2_ACCESS_KEY_ID: 'Access key ID',
	access_key_id: 'Access key ID',
	R2_SECRET_ACCESS_KEY: 'Secret access key',
	secret_access_key: 'Secret access key',
	MUSIC_DJ_AUDIO_BUCKET: 'Bucket',
	bucket: 'Bucket'
};

function fieldLabel(name: string): string {
	return FIELD_LABELS[name] ?? name;
}

function joinLabels(labels: string[]): string {
	return labels.length < 2
		? (labels[0] ?? '')
		: `${labels.slice(0, -1).join(', ')} and ${labels[labels.length - 1]}`;
}

type ValidationIssue = { loc?: unknown[]; msg?: string };

/** One line for a failed GET/PUT: a 422 names each field by label with its reason. */
export function credentialsErrorLine(err: unknown): string {
	const detail = (err as { body?: { detail?: unknown } } | null)?.body?.detail;
	if (Array.isArray(detail) && detail.length > 0) {
		return (detail as ValidationIssue[])
			.map((issue) => {
				const field = String(issue.loc?.[issue.loc.length - 1] ?? '');
				return `${fieldLabel(field)}: ${issue.msg ?? 'invalid'}`;
			})
			.join('; ');
	}
	return err instanceof Error ? err.message : String(err);
}

type SeededFields = { accountId: string; keyId: string; bucket: string };

/** Whether Save would change anything: a typed secret, or a non-secret field that differs from the stored one. */
export function saveChanges(
	form: SeededFields & { secret: string },
	stored: SeededFields
): boolean {
	return (
		form.secret.trim() !== '' ||
		form.accountId.trim() !== stored.accountId ||
		form.keyId.trim() !== stored.keyId ||
		form.bucket.trim() !== stored.bucket
	);
}

/** The line under Save; says what happened to the secret when its field was left blank. */
export function saveResultLine(
	changed: boolean,
	form: { secret: string; secretSet: boolean }
): string {
	if (!changed) return 'Nothing to save.';
	if (form.secret.trim() !== '') return 'Saved.';
	if (form.secretSet) return 'Saved. Secret kept.';
	return 'Saved. No secret access key is set yet.';
}

export async function getOffloadCredentials(): Promise<OffloadCredentials> {
	return (await unwrap(api.GET('/api/v1/offload/credentials'))) as unknown as OffloadCredentials;
}

export async function putOffloadCredentials(
	patch: OffloadCredentialsPatch
): Promise<OffloadCredentials> {
	return (await unwrap(
		api.PUT('/api/v1/offload/credentials', { body: patch })
	)) as unknown as OffloadCredentials;
}

export async function testOffloadCredentials(): Promise<OffloadCredentialsTest> {
	return (await unwrap(api.POST('/api/v1/offload/credentials/test'))) as OffloadCredentialsTest;
}

/**
 * The PUT body for a form: blank secret means "keep the stored one" and is
 * omitted, so the value never round-trips; non-secret fields are sent as typed.
 */
export function credentialsPatch(form: {
	accountId: string;
	keyId: string;
	bucket: string;
	secret: string;
}): OffloadCredentialsPatch {
	const patch: OffloadCredentialsPatch = {
		account_id: form.accountId.trim(),
		access_key_id: form.keyId.trim(),
		bucket: form.bucket.trim()
	};
	if (form.secret.trim() !== '') patch.secret_access_key = form.secret.trim();
	return patch;
}

/** One line per test result, for the row under the Test connection button. */
export function testResultLine(result: OffloadCredentialsTest): string {
	if (result.ok) return `Connected: bucket ${result.bucket ?? ''} answered.`.replace('  ', ' ');
	const missing = result.missing ?? [];
	if (missing.length > 0) {
		const verb = missing.length === 1 ? 'is' : 'are';
		return `Failed: ${joinLabels(missing.map(fieldLabel))} ${verb} not set.`;
	}
	return `Failed: ${result.error ?? 'unknown error'}`;
}

/** Test connection reads the saved values, so edits still in the form are saved first. */
export function testConnectionNeedsSave(
	form: SeededFields & { secret: string },
	stored: SeededFields
): boolean {
	return saveChanges(form, stored);
}

/** The line under Test connection, saying the edits were saved when the test saved them. */
export function testAfterSaveLine(saved: boolean, result: OffloadCredentialsTest): string {
	const line = testResultLine(result);
	return saved ? `Saved. ${line}` : line;
}
