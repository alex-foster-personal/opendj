import path from 'node:path';
import { defineConfig } from 'vitest/config';

const target = process.env.REQHYG03_VITEST_FILE;
if (!target) {
	throw new Error('REQHYG03_VITEST_FILE must name the one test file to validate');
}

export default defineConfig({
	test: {
		include: [path.resolve(target)],
		globals: false
	}
});
