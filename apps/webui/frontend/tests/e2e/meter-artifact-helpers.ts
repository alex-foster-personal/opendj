/** Shared path helpers for the meter-artifact Playwright specs. */
import { readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { METER_ARTIFACT_BUILD_DIR } from './playwright.meter-artifact.config';

export const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));

/** Resolve the hashed worklet asset the build just emitted. */
export function meterProcessorAssetPath(): string {
	const assetsDir = `${METER_ARTIFACT_BUILD_DIR}/_app/immutable/assets`;
	const match = readdirSync(assetsDir).find(
		(name) => name.startsWith('meter-processor.') && name.endsWith('.js')
	);
	if (match === undefined) {
		throw new Error(
			`no meter-processor asset in ${assetsDir}. The ?url import did not emit, ` +
				`so the worklet cannot load in the installed app either.`
		);
	}
	return `/_app/immutable/assets/${match}`;
}
