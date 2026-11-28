// midi-map-doc-rules.mjs -- the daemon's MidiMapDoc binding rules, in Node, for
// the fields a built-in DeviceMap and an installed map document share.
//
// The daemon refuses an installed map that breaks these
// (apps/webui/server/routes/midi_maps.py: MidiSource ch 1..16, a pitchbend id
// of 0, and MidiMapDoc._no_duplicate_sources), so a built-in map that drifts
// into one of them would only fail once a user installs it.
// `export-midi-maps.mjs --check` runs them over every built-in map instead.
// The messages follow the daemon's own wording.

/** Every rule a map document breaks, one message per problem; [] when clean. */
export function docProblems(doc) {
	const problems = [];
	const seen = new Map();
	(doc?.bindings ?? []).forEach((binding, at) => {
		const source = binding?.source ?? {};
		if (!Number.isInteger(source.ch) || source.ch < 1 || source.ch > 16) {
			problems.push(`bindings[${at}].source.ch: channel ${source.ch} is outside 1..16`);
		}
		if (source.kind === 'pitchbend' && source.id !== 0) {
			problems.push(
				`bindings[${at}].source.id: pitchbend carries no id byte, so id must be 0 (got ${source.id})`
			);
		}
		// The daemon's key: (shift, ch, kind, id). A shifted twin is a different source.
		const key = JSON.stringify([Boolean(binding?.shift), source.ch, source.kind, source.id]);
		if (seen.has(key)) {
			problems.push(
				`bindings[${at}]: duplicate source, already bound by bindings[${seen.get(key)}]`
			);
		} else {
			seen.set(key, at);
		}
	});
	return problems;
}
