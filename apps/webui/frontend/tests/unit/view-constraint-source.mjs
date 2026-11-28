import assert from 'node:assert/strict';
import path from 'node:path';
import ts from 'typescript';
import { parse as parseSvelte } from 'svelte/compiler';

const CANONICAL_IPC = 'src/lib/rb/performance-ipc.svelte.ts';
const ALLOWED_ENGINE_READS = new Set([
	'beatSyncFold',
	'deckEffectiveBpm',
	'getDeckState',
	'DECK_IDS',
	'deckStates',
	'mixerState'
]);
const VIEW_COMMANDS = new Set([
	'wave_zoom_step',
	'seek',
	'fader',
	'unload',
	'stem_mute',
	'stem_solo',
	'set_perf_view',
	'set_skin'
]);

function sourceLocation(source, position) {
	const before = source.slice(0, Math.max(0, position));
	return { line: before.split('\n').length, column: position - before.lastIndexOf('\n') };
}

function addViolation(out, source, id, node, origin = 0) {
	if (out.some((item) => item.id === id)) return;
	const nodeStart =
		typeof node?.getStart === 'function' ? node.getStart() : Number(node?.start ?? 0);
	out.push({ id, ...sourceLocation(source, origin + nodeStart) });
}

function parseTypeScript(source, fileName, expression = false) {
	const prefix = expression ? 'const __viewExpression = (' : '';
	const text = expression ? `${prefix}${source});` : source;
	const file = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
	if (file.parseDiagnostics.length > 0) {
		const message = ts.flattenDiagnosticMessageText(file.parseDiagnostics[0].messageText, '\n');
		throw new SyntaxError(`${fileName}: ${message}`);
	}
	return { file, origin: expression ? -prefix.length : 0 };
}

function resolveImport(module, fileName) {
	if (!module.startsWith('.') && !module.startsWith('$lib/')) return module;
	const relative = module.startsWith('$lib/')
		? `src/lib/${module.slice('$lib/'.length)}`
		: path.posix.join(path.posix.dirname(fileName), module);
	const normalized = path.posix.normalize(relative).replace(/^\.\//, '');
	if (normalized.endsWith('.svelte')) return `${normalized}.ts`;
	if (!normalized.endsWith('.ts')) return `${normalized}.ts`;
	return normalized;
}

function isCanonicalIpc(resolved) {
	return resolved === CANONICAL_IPC || resolved === CANONICAL_IPC.replace(/\.ts$/, '');
}

function importInfo(file, fileName) {
	const imports = new Map();
	ts.forEachChild(file, (node) => {
		if (!ts.isImportDeclaration(node) || !ts.isStringLiteral(node.moduleSpecifier)) return;
		const module = node.moduleSpecifier.text;
		const resolved = resolveImport(module, fileName);
		const clause = node.importClause;
		if (!clause) return;
		if (clause.name) {
			imports.set(clause.name.text, {
				module,
				resolved,
				imported: 'default',
				typeOnly: clause.isTypeOnly,
				node
			});
		}
		const bindings = clause.namedBindings;
		if (!bindings) return;
		if (ts.isNamespaceImport(bindings)) {
			imports.set(bindings.name.text, {
				module,
				resolved,
				imported: '*',
				typeOnly: clause.isTypeOnly,
				node
			});
			return;
		}
		if (!ts.isNamedImports(bindings)) return;
		for (const specifier of bindings.elements) {
			imports.set(specifier.name.text, {
				module,
				resolved,
				imported: (specifier.propertyName ?? specifier.name).text,
				typeOnly: clause.isTypeOnly || specifier.isTypeOnly,
				node
			});
		}
	});
	return imports;
}

function collectStringConstants(file, constants) {
	const visit = (node) => {
		if (
			ts.isVariableDeclaration(node) &&
			ts.isIdentifier(node.name) &&
			ts.isStringLiteral(node.initializer)
		) {
			constants.set(node.name.text, node.initializer.text);
		}
		ts.forEachChild(node, visit);
	};
	visit(file);
}

function baseIdentifier(node) {
	let current = node;
	while (ts.isElementAccessExpression(current) || ts.isPropertyAccessExpression(current))
		current = current.expression;
	return ts.isIdentifier(current) ? current : null;
}

function propertyName(node) {
	if (ts.isPropertyAccessExpression(node)) return node.name.text;
	if (ts.isElementAccessExpression(node) && ts.isStringLiteral(node.argumentExpression))
		return node.argumentExpression.text;
	return null;
}

function addImportBindings(context, imports, source, origin, violations) {
	for (const [local, binding] of imports) {
		context.imports.set(local, binding);
		const { imported, resolved } = binding;
		if (imported === '_parseCommand')
			addViolation(violations, source, 'parse-command-fork', binding.node, origin);
		if (
			resolved.includes('performance-ipc-guards') ||
			(resolved.includes('performance-ipc') && !isCanonicalIpc(resolved))
		) {
			addViolation(violations, source, 'performance-ipc-fork', binding.node, origin);
		}
		if (isCanonicalIpc(resolved)) {
			if (imported === 'PerformanceCommand') context.typedTypeNames.add(local);
			if (imported === 'dispatchPerformanceCommand') context.dispatchBindings.add(local);
			if (imported === '*') context.dispatchNamespaces.add(local);
		}
		if (resolved.endsWith('wave-scrub.ts') || resolved.endsWith('wave-scrub')) {
			if (imported === 'waveSeekCommand') context.waveBuilderBindings.add(local);
		}
		const isEngine =
			resolved === 'src/lib/rb/audio-engine.svelte.ts' ||
			resolved === 'src/lib/rb/audio-engine.svelte';
		const isAccessor = resolved.endsWith('src/lib/components/rb/wave/engine-accessor.ts');
		if (isEngine || isAccessor) {
			if (imported === '*') {
				context.engineNamespaces.add(local);
			} else if (binding.typeOnly) {
				// Type-only engine imports carry no runtime mutation surface.
			} else if (!ALLOWED_ENGINE_READS.has(imported)) {
				addViolation(violations, source, 'engine-mutation', binding.node, origin);
			} else {
				context.engineReadBindings.add(local);
				if (imported === 'getDeckState') context.engineStateAccessors.add(local);
				if (imported === 'deckStates' || imported === 'mixerState')
					context.engineStateBindings.add(local);
			}
		}
	}
}

function commandTypeFromObject(node) {
	if (!ts.isObjectLiteralExpression(node)) return null;
	for (const property of node.properties) {
		if (!ts.isPropertyAssignment(property)) continue;
		const name = property.name;
		if (
			(ts.isIdentifier(name) || ts.isStringLiteral(name)) &&
			name.text === 'type' &&
			ts.isStringLiteral(property.initializer)
		) {
			return property.initializer.text;
		}
	}
	return null;
}

function isTypedCommand(node, context) {
	if (ts.isAsExpression(node) || ts.isTypeAssertionExpression(node)) return false;
	if (ts.isSatisfiesExpression(node)) return isTypedCommand(node.expression, context);
	if (ts.isIdentifier(node)) return context.typedValueNames.has(node.text);
	if (ts.isCallExpression(node)) {
		return (
			ts.isIdentifier(node.expression) && context.waveBuilderBindings.has(node.expression.text)
		);
	}
	const type = commandTypeFromObject(node);
	return type !== null && VIEW_COMMANDS.has(type);
}

function isEngineStateExpression(node, context) {
	if (ts.isIdentifier(node))
		return context.engineStateBindings.has(node.text) || context.engineStateAliases.has(node.text);
	if (ts.isCallExpression(node)) {
		if (ts.isIdentifier(node.expression))
			return context.engineStateAccessors.has(node.expression.text);
		if (
			ts.isPropertyAccessExpression(node.expression) &&
			ts.isIdentifier(node.expression.expression)
		) {
			return (
				context.engineNamespaces.has(node.expression.expression.text) &&
				node.expression.name.text === 'getDeckState'
			);
		}
	}
	if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) {
		if (isEngineStateExpression(node.expression, context)) return true;
		const owner = baseIdentifier(node);
		return (
			owner !== null &&
			(context.engineStateBindings.has(owner.text) || context.engineStateAliases.has(owner.text))
		);
	}
	return false;
}

function isEngineNamespaceCall(node, context) {
	if (!ts.isPropertyAccessExpression(node) && !ts.isElementAccessExpression(node)) return false;
	const owner = baseIdentifier(node);
	if (!owner || !context.engineNamespaces.has(owner.text)) return false;
	const name = propertyName(node);
	return name === null || !ALLOWED_ENGINE_READS.has(name);
}

function collectLocalBindings(file, context) {
	const visit = (node) => {
		if (ts.isFunctionDeclaration(node) && node.name?.text === '_parseCommand')
			context.localParserDefinitions.add(node.name.text);
		if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
			if (node.name.text === '_parseCommand') context.localParserDefinitions.add(node.name.text);
			if (node.type && context.typedTypeNames.has(node.type.getText(file).trim()))
				context.typedValueNames.add(node.name.text);
			const initializer = node.initializer;
			if (initializer && ts.isIdentifier(initializer)) {
				if (context.dispatchBindings.has(initializer.text))
					context.dispatchBindings.add(node.name.text);
				if (context.engineNamespaces.has(initializer.text))
					context.engineNamespaces.add(node.name.text);
				if (context.engineStateAliases.has(initializer.text))
					context.engineStateAliases.add(node.name.text);
			}
			if (initializer && isEngineStateExpression(initializer, context))
				context.engineStateAliases.add(node.name.text);
			if (
				initializer &&
				ts.isCallExpression(initializer) &&
				ts.isIdentifier(initializer.expression) &&
				context.waveBuilderBindings.has(initializer.expression.text)
			) {
				context.typedValueNames.add(node.name.text);
			}
		}
		if (
			ts.isParameter(node) &&
			node.name &&
			ts.isIdentifier(node.name) &&
			node.type &&
			context.typedTypeNames.has(node.type.getText(file).trim())
		) {
			context.typedValueNames.add(node.name.text);
		}
		ts.forEachChild(node, visit);
	};
	visit(file);
}

function scanAst(source, file, origin, context, violations) {
	const visit = (node) => {
		if (ts.isFunctionDeclaration(node) && node.name?.text === '_parseCommand')
			addViolation(violations, source, 'parse-command-fork', node, origin);
		if (
			ts.isVariableDeclaration(node) &&
			ts.isIdentifier(node.name) &&
			node.name.text === '_parseCommand'
		)
			addViolation(violations, source, 'parse-command-fork', node, origin);
		if (ts.isCallExpression(node)) {
			const expression = node.expression;
			const callee = ts.isIdentifier(expression) ? expression.text : null;
			const memberText = expression.getText(file).replaceAll(' ', '');
			if (
				expression.kind === ts.SyntaxKind.ImportKeyword &&
				node.arguments[0] &&
				ts.isStringLiteral(node.arguments[0]) &&
				node.arguments[0].text.includes('performance-ipc')
			) {
				addViolation(violations, source, 'performance-ipc-fork', node, origin);
			}
			if (
				callee === 'fetch' ||
				memberText === 'window.fetch' ||
				memberText === 'globalThis.fetch'
			) {
				const first = node.arguments[0];
				const endpoint = ts.isStringLiteral(first)
					? first.text
					: ts.isIdentifier(first)
						? context.constants.get(first.text)
						: null;
				if (endpoint === '/api/v1/commands' || endpoint?.endsWith('/api/v1/commands'))
					addViolation(violations, source, 'commands-post', node, origin);
			}
			if (
				(callee && context.dispatchBindings.has(callee)) ||
				(ts.isPropertyAccessExpression(expression) &&
					ts.isIdentifier(expression.expression) &&
					context.dispatchNamespaces.has(expression.expression.text) &&
					expression.name.text === 'dispatchPerformanceCommand')
			) {
				if (!node.arguments[0] || !isTypedCommand(node.arguments[0], context))
					addViolation(violations, source, 'untyped-dispatch', node, origin);
			}
			if (callee === '_parseCommand' || (callee && context.localParserDefinitions.has(callee)))
				addViolation(violations, source, 'parse-command-fork', node, origin);
			if (ts.isPropertyAccessExpression(expression) && expression.name.text === 'setProperty') {
				const first = node.arguments[0];
				const token = ts.isStringLiteral(first)
					? first.text
					: ts.isIdentifier(first)
						? context.constants.get(first.text)
						: null;
				if (token === '--rb-red') addViolation(violations, source, 'rb-red-restyle', node, origin);
			}
			if (
				memberText.includes('musicDjToolsPerformance.dispatch') ||
				memberText.includes('ipcRenderer.invoke') ||
				memberText.endsWith('.postMessage')
			)
				addViolation(violations, source, 'performance-ipc-fork', node, origin);
			if (
				isEngineNamespaceCall(expression, context) ||
				(ts.isPropertyAccessExpression(expression) &&
					isEngineStateExpression(expression.expression, context))
			)
				addViolation(violations, source, 'engine-mutation', node, origin);
		}
		if (
			ts.isBinaryExpression(node) &&
			[
				ts.SyntaxKind.EqualsToken,
				ts.SyntaxKind.PlusEqualsToken,
				ts.SyntaxKind.MinusEqualsToken
			].includes(node.operatorToken.kind)
		) {
			if (
				isEngineStateExpression(node.left, context) ||
				(ts.isIdentifier(node.left) && context.engineStateAliases.has(node.left.text))
			)
				addViolation(violations, source, 'engine-mutation', node, origin);
		}
		if (
			(ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node)) &&
			[ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(node.operator)
		) {
			if (isEngineStateExpression(node.operand, context))
				addViolation(violations, source, 'engine-mutation', node, origin);
		}
		ts.forEachChild(node, visit);
	};
	visit(file);
}

function scriptAndMarkup(source, fileName) {
	if (!fileName.endsWith('.svelte'))
		return { files: [parseTypeScript(source, fileName)], expressions: [], styles: [] };
	let parsed;
	try {
		parsed = parseSvelte(source);
	} catch (error) {
		throw new SyntaxError(`${fileName}: ${error.message}`);
	}
	const files = [];
	for (const match of source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
		const contentOffset = match.index + match[0].indexOf(match[1]);
		files.push({ ...parseTypeScript(match[1], `${fileName}#script`), origin: contentOffset });
	}
	const styles = [...source.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)].map((match) => ({
		text: match[1],
		start: match.index + match[0].indexOf(match[1])
	}));
	const expressions = [];
	const seen = new Set();
	const visit = (node) => {
		if (node === null || typeof node !== 'object') return;
		if (
			node.expression &&
			typeof node.expression.start === 'number' &&
			typeof node.expression.end === 'number'
		) {
			const text = source.slice(node.expression.start, node.expression.end);
			if (!seen.has(`${node.expression.start}:${node.expression.end}`)) {
				seen.add(`${node.expression.start}:${node.expression.end}`);
				expressions.push({ text, start: node.expression.start });
			}
		}
		if (node.type === 'Attribute' && (node.name === 'style' || node.name.startsWith('style:'))) {
			const value = Array.isArray(node.value)
				? node.value.map((part) => part.data ?? '').join('')
				: node.value;
			if (typeof value === 'string' && !seen.has(`style:${node.start}`)) {
				seen.add(`style:${node.start}`);
				expressions.push({ text: value, start: node.start, style: true, styleName: node.name });
			}
		}
		for (const [key, value] of Object.entries(node)) {
			if (key === 'parent' || key === 'instance' || key === 'module' || key === 'css') continue;
			if (Array.isArray(value)) value.forEach(visit);
			else if (value && typeof value === 'object') visit(value);
		}
	};
	visit(parsed.html);
	return { files, expressions, styles };
}

function analyze(source, fileName) {
	const normalized = source.replaceAll('\r\n', '\n');
	const { files, expressions, styles } = scriptAndMarkup(normalized, fileName);
	const context = {
		imports: new Map(),
		constants: new Map(),
		typedTypeNames: new Set(),
		typedValueNames: new Set(),
		dispatchBindings: new Set(),
		dispatchNamespaces: new Set(),
		waveBuilderBindings: new Set(),
		engineNamespaces: new Set(),
		engineReadBindings: new Set(),
		engineStateAccessors: new Set(),
		engineStateBindings: new Set(),
		engineStateAliases: new Set(),
		localParserDefinitions: new Set()
	};
	const violations = [];
	for (const entry of files) {
		addImportBindings(
			context,
			importInfo(entry.file, fileName),
			normalized,
			entry.origin,
			violations
		);
		collectStringConstants(entry.file, context.constants);
	}
	for (const entry of files) collectLocalBindings(entry.file, context);
	for (const entry of files) scanAst(normalized, entry.file, entry.origin, context, violations);
	for (const expression of expressions) {
		if (expression.style) continue;
		const parsed = parseTypeScript(expression.text, `${fileName}#template-expression`, true);
		scanAst(normalized, parsed.file, expression.start + parsed.origin, context, violations);
	}
	return { violations, styles, expressions };
}

function scanRedefinitions(source, styles, expressions, violations) {
	for (const style of styles) {
		const clean = style.text.replace(/\/\*[\s\S]*?\*\//g, '');
		if (/--rb-red\s*:/.test(clean))
			addViolation(violations, source, 'rb-red-restyle', { start: style.start });
	}
	for (const expression of expressions) {
		if (
			expression.style &&
			(expression.styleName === 'style:--rb-red' || /--rb-red\s*:/.test(expression.text))
		)
			addViolation(violations, source, 'rb-red-restyle', { start: expression.start });
	}
}

/** Return stable rule IDs for executable view-source violations. */
export function auditViewSource(source, fileName = 'view.ts') {
	assert.equal(typeof source, 'string', 'view source must be text');
	assert.ok(source.trim().length > 0, `${fileName} is empty`);
	return auditViewSourceDetails(source, fileName).map(({ id }) => id);
}

/** Return stable IDs plus source-relative locations for useful test failures. */
export function auditViewSourceDetails(source, fileName = 'view.ts') {
	assert.equal(typeof source, 'string', 'view source must be text');
	assert.ok(source.trim().length > 0, `${fileName} is empty`);
	const { violations, styles, expressions } = analyze(source, fileName);
	scanRedefinitions(source.replaceAll('\r\n', '\n'), styles, expressions, violations);
	return violations.map((violation) => ({ fileName, ...violation }));
}

export const auditPerfViewSource = auditViewSource;

/** Validate registry metadata and every declared source through one live path. */
export function auditPerfViewDescriptor(entry, parseCommand, readSource, samples = {}) {
	const errors = validatePerfViewDescriptor(entry, parseCommand, samples);
	for (const relativePath of entry.sourceModules ?? []) {
		try {
			const violations = auditViewSourceDetails(readSource(relativePath), relativePath);
			for (const violation of violations)
				errors.push(`source:${relativePath}:${violation.id}@${violation.line}:${violation.column}`);
		} catch (error) {
			errors.push(`source:${relativePath}:${error.message}`);
		}
	}
	return errors;
}

/** Validate registry metadata through the same path as live descriptors. */
export function validatePerfViewDescriptor(entry, parseCommand, samples = {}) {
	const errors = [];
	if (!Array.isArray(entry.sourceModules)) errors.push('source-modules');
	if (!Array.isArray(entry.commandTypes)) errors.push('command-types');
	if (entry.flags?.allowsForkPerformanceIpc !== false) errors.push('allows-fork-performance-ipc');
	if (Array.isArray(entry.sourceModules) && entry.sourceModules.length === 0) {
		if (typeof entry.noSourceModuleReason !== 'string' || entry.noSourceModuleReason.trim() === '')
			errors.push('no-source-module-reason');
	} else if (entry.noSourceModuleReason !== null) errors.push('unexpected-source-module-reason');
	for (const type of entry.commandTypes ?? []) {
		try {
			parseCommand(samples[type] ?? { type });
		} catch {
			errors.push(`command:${type}`);
		}
	}
	return errors;
}
