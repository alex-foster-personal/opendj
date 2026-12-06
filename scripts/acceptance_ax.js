// RESCUE-17257 / acceptance ax_named_controls: read and press the app's controls by accessible name
// through the macOS accessibility API directly (no System Events, so no Automation grant is needed).
//
// osascript -l JavaScript scripts/acceptance_ax.js <pid> find '<json list of names>'
// osascript -l JavaScript scripts/acceptance_ax.js <pid> press '<name>'
//
// Prints one JSON object. `trusted` false means this process has no Accessibility permission, and
// nothing below it can be measured. Walking the tree is also what makes Chromium build its web
// tree: Electron 44 answers AXManualAccessibility with kAXErrorFailure (-25200), and a System
// Events read alone sees only the window frame (11 elements), which is what the build-3 walk hit.
// A name matches an element whose AXTitle, AXDescription or AXValue equals it or starts with it
// followed by a space. -Claude
ObjC.import('ApplicationServices');

const MAX_ELEMENTS = 20000;
const WAKE_ATTEMPTS = 15;

function attr(el, name) {
	const ref = Ref();
	return $.AXUIElementCopyAttributeValue(el, $(name), ref) === 0 ? ref[0] : null;
}

function text(el, name) {
	const value = attr(el, name);
	if (value === null) return '';
	const unwrapped = ObjC.deepUnwrap(ObjC.castRefToObject(value));
	return typeof unwrapped === 'string' ? unwrapped.trim() : '';
}

function matches(el, wanted) {
	for (const field of ['AXTitle', 'AXDescription', 'AXValue']) {
		const t = text(el, field);
		if (t === wanted || t.startsWith(wanted + ' ')) return true;
	}
	return false;
}

function walk(app, visit) {
	const stack = [app];
	let count = 0;
	while (stack.length > 0 && count < MAX_ELEMENTS) {
		const el = stack.pop();
		count += 1;
		if (visit(el) === true) return count;
		const kids = attr(el, 'AXChildren');
		if (kids === null) continue;
		const arr = ObjC.castRefToObject(kids);
		for (let i = arr.count - 1; i >= 0; i -= 1) stack.push(arr.objectAtIndex(i));
	}
	return count;
}

/** True when the element offers AXPress: a card's own label text matches its name too, but only
 * the control around it presses (the build-4 acceptance pressed the label text, error 0, no click). */
function pressable(el) {
	const ref = Ref();
	if ($.AXUIElementCopyActionNames(el, ref) !== 0) return false;
	const names = ObjC.deepUnwrap(ObjC.castRefToObject(ref[0]));
	return Array.isArray(names) && names.includes('AXPress');
}

/** Walk until Chromium has built its web tree: the first walk is what makes it build one (the
 * build-4 acceptance's first walk saw 174 elements and no AXWebArea; the next saw 1953). */
function wokenWalk(app, visit) {
	let count = 0;
	let webAreas = 0;
	for (let attempt = 0; attempt < WAKE_ATTEMPTS; attempt += 1) {
		webAreas = 0;
		count = walk(app, (el) => {
			if (text(el, 'AXRole') === 'AXWebArea') webAreas += 1;
			return visit(el, attempt);
		});
		if (webAreas > 0) return { count, webAreas, attempts: attempt + 1 };
		delay(1);
	}
	return { count, webAreas, attempts: WAKE_ATTEMPTS };
}

function run(argv) {
	const pid = Number(argv[0]);
	const mode = argv[1];
	const trusted = $.AXIsProcessTrusted();
	if (!trusted) return JSON.stringify({ trusted, pid, mode });
	const app = $.AXUIElementCreateApplication(pid);
	if (mode === 'find') {
		const wanted = JSON.parse(argv[2]);
		let found = {};
		const walked = wokenWalk(app, (el, attempt) => {
			if (attempt !== (found.__attempt ?? attempt)) found = {};
			found.__attempt = attempt;
			for (const name of wanted) if (!found[name] && matches(el, name)) found[name] = text(el, 'AXRole');
			return false;
		});
		delete found.__attempt;
		return JSON.stringify({ trusted, pid, mode, elements: walked.count, web_areas: walked.webAreas, attempts: walked.attempts, found, missing: wanted.filter((n) => !found[n]) });
	}
	if (mode === 'press') {
		const wanted = argv[2];
		let pressed = null;
		const skipped = [];
		const walked = wokenWalk(app, (el) => {
			if (pressed !== null || !matches(el, wanted)) return pressed !== null;
			if (!pressable(el)) {
				if (skipped.length < 5) skipped.push(text(el, 'AXRole'));
				return false;
			}
			pressed = { role: text(el, 'AXRole'), error: $.AXUIElementPerformAction(el, $('AXPress')) };
			return true;
		});
		return JSON.stringify({ trusted, pid, mode, elements: walked.count, web_areas: walked.webAreas, name: wanted, pressed, skipped });
	}
	throw new Error(`mode must be find or press, got ${mode}`);
}
