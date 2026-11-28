import { writeFileSync } from 'node:fs';
import { kpiCaptureTimeoutS } from './kpi-capture-timeouts.mjs';

export const RESULT_PATH = process.env.KPI_CAPTURE_RESULT;
export const FRONTEND_ORIGIN = (
	process.env.KPI_CAPTURE_FRONTEND ??
	process.env.PERFORMANCE_E2E_BASE_URL ??
	'http://127.0.0.1:5273'
).replace(/\/$/, '');
export const TIMEOUT_S = kpiCaptureTimeoutS(process.env.KPI_CAPTURE_TIMEOUT_S);
export const LOGIN_SUBMIT_KEY = 'mdt.loginSubmitAt';
export const AUTH_ME_PATH = '/api/v1/auth/me';
export const CLIENT_EVENTS_PATH = '/api/v1/client-events';
export const AUTH_LOGIN_PATH = '/api/v1/auth/login';
/** A click that really submitted produces this POST within a second or two. */
export const LOGIN_POST_WAIT_MS = 20_000;
/** One retry is enough for the bauble race; more would mask a real fault. */
export const SIGN_IN_CLICK_ATTEMPTS = 2;

export interface CaptureResult {
	ok: boolean;
	span: Record<string, unknown> | null;
	reason: string | null;
}

let resultWritten = false;

export function isResultWritten(): boolean {
	return resultWritten;
}

export function writeResult(result: CaptureResult): void {
	if (!RESULT_PATH) {
		throw new Error('KPI_CAPTURE_RESULT is required');
	}
	writeFileSync(RESULT_PATH, JSON.stringify(result), 'utf-8');
	resultWritten = true;
}

export function sleep(ms: number): Promise<void> {
	return new Promise((resolve) => setTimeout(resolve, ms));
}
