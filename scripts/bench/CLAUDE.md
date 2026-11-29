# bench/ - agent instructions

Quality benchmarking for stem separation: listening sets, SI-SDR scoring, the KPI ledger, and the
human rating page. The lyrics sibling ledger is `lyrics_kpi_ledger.json`, appended via
`lyrics_kpi_append.py`.

## Large files are off-machine

Listening clips and reference audio are gitignored and archived on a Windows GPU machine. See
an internal file for the index and the pull commands. Do not regenerate a
clip set before checking whether it is already archived.

## Non-obvious things that have burned people here

- **Serve with `uv run scripts/bench/serve.py <port>`, never `python -m http.server`.** The latter
  is single-threaded with no HTTP range support, so audio will not seek and later clips silently
  fail to load.
- **Evicted-file pool is non-renewable.** an internal file lists
  iCloud-evicted tracks; READING one materialises it permanently. `input_pipeline_bench.py`
  refuses to run without an explicit flag for this reason.
- **Test tracks must pass `stem_content_gate.py`.** A stem can be present, active, and still
  unratable if it sits far below the loudest stem in the same window. Absolute level is not enough.
- **MUSDB does not represent the maintainer's library.** Per-stem energy ordering inverts between them, so a
  four-stem conclusion measured on MUSDB may not transfer.
- Method rules, and the failures that produced them, are in
  `~/.claude/skills/scientific-iteration-hat/` and `.planning/strategy-brain/`.
