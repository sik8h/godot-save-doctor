# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- `check --write-baseline` refuses to overwrite an existing file that
  is not a baseline of this tool (exit 2, file untouched); the new
  `check --force` option overrides that. Input files are still always
  refused, and regenerating a baseline works as before.
- The GitHub Action uses `actions/setup-python@v7` (needs runner
  2.327.1 or newer on self-hosted runners).

### Fixed

- Very long backslash runs in JSON and very long blank runs in `.tres`
  section headers no longer take minutes to scan.
- `SECURITY.md` names 0.5.x as the supported release.

### Added

- CI runs the tests on Linux and Windows with Python 3.9 and 3.13.

## [0.5.1] - 2026-12-21

### Fixed

- Version expectation in tests and a Spanish README wording
  correction for the release fixture gate.

## [0.5.0] - 2026-12-20

### Added

- Release fixture gate on `migrate-batch`: `--expect-versions
  N,N,...` fails (exit 1) unless at least one fixture save is
  present at each listed version, reporting present/missing/
  unexpected versions and per-version counts; `--determinism-check`
  previews every file twice from a fresh read and fails if any
  result differs (the comparison fingerprint is internal and
  never printed); `--schema` now also reports a per-file
  `schema_status` and passed/failed/not-checked counts. JSON
  carries the gate under `summary.gate`, text ends with
  `gate: PASS`/`gate: FAIL`, and the config keys are
  `expect_versions` (list of numbers) and `determinism_check`.
  Documented in all five READMEs; shell completion included.
- `check --input-format store-var`: structural decoding of Godot 4
  `FileAccess.store_var` frames on explicitly named files only
  (never auto-detected, never directory-scanned, other commands
  refuse it). Each length-prefixed frame's Variant packet decodes
  into the internal model (Dictionary/Array, math and packed
  Variant values, typed containers, several frames as a list) so
  schema checks apply; declared lengths/counts are verified
  against the bytes present before allocation, nesting is capped
  at 100 levels (`GSD010`), the decoded value count is budgeted,
  and save values are never printed (non-string dictionary keys
  become type-only placeholders). Malformed frames/packets are the
  new `GSD043` error; Object/Callable/Signal/RID content is the
  new `GSD044` warning — objects are never instantiated and
  identities, class names, and script paths are discarded unread.
  JSON reports gain a `store_var` metadata object (frames, root
  types, value/packed-element/identity counts). `--config`
  (`check` only) and shell completion included; documented in all
  five READMEs. Godot 3 packets, raw `var_to_bytes` packets, and
  encrypted/compressed wrappers are not read.

- `JSON.from_native()` saves (Godot 4.4+) are recognised when the
  document root is a `{"type": ..., "args": [...]}` wrapper:
  Dictionary/Array wrappers decode to objects/arrays, Variant
  wrappers are arg-validated and join schema `variant` checks and
  `diff`, `s:` strings lose the prefix, non-string keys appear as
  constructor text, malformed wrappers are the new `GSD042` error,
  objects are never instantiated, plain JSON with `type`/`args`
  fields is untouched, and `migrate --output` re-encodes the
  wrapper form. Documented in all five READMEs.
- `migrate-batch <path...>`: preview one migration (single-step or
  chain rules) over many saves at once — named files and/or
  recursively scanned directories (default `--max-files` 1000) —
  without writing anything; there is no `--output` option. Each
  file is reported with format, version before/after,
  applied/skipped counts, and findings; a parse failure, an
  uncovered version, a failed operation, or a schema error fails
  only that file while the rest of the batch continues. Exit code
  0 only when every file previews cleanly, 1 when any file fails,
  2 for usage errors. `--config` (common keys, `rules`, `schema`,
  `to_version`, directory-scan keys) and shell completion included;
  documented in all five READMEs.
- `cloud-check LOCAL CLOUD`: local-vs-cloud save conflict diagnosis
  (for example a Steam Cloud conflict) without syncing anything.
  Two folders (or two single files) are paired by relative path and
  every file is inventoried, including binary saves and checksum
  sidecars; per pair the report shows presence, size, modified
  time, content-hash equality (digests compared internally, never
  printed), parse/schema/version/checksum state, changed-key-path
  counts when both sides parse, what keeping either side would
  overwrite, and a reasoned `safer_side` judgement that stays
  `unclear` when signals conflict (newer but corrupt, higher
  version but older, one-sided files that may have been deleted on
  purpose). Case-only path variants are flagged, symlinks are
  recorded but never followed, and nothing is synced, uploaded,
  downloaded, deleted, or modified. Exit code 0 only when every
  pair is identical with no error findings. Text/JSON/HTML output,
  `--config`, and shell completion included; documented in all five
  READMEs.


### Fixed

- Korean README wording for `--to-version` no-op success and same-format
  rule inference pairs, found by a DeepSeek free-tier contrast pass.

### Fixed

- Japanese, Simplified Chinese, and Spanish README wording in
  the GitHub Action, pre-commit, and Limitations sections now
  matches the English text (conditional phrasing, the
  `fail-on` fallback order, and "committed file" in the
  filename argument-injection note).

## [0.4.2] - 2026-12-20

### Changed

- Package metadata: the PyPI summary is now a single shorter
  sentence, keywords add `configfile`, `tres`, `diff`, and
  `triage` (matching the repository topics), and project URLs
  add Changelog and Security links.
- README language-switcher and `LICENSE` links in all five
  READMEs are now absolute GitHub URLs, so they keep working
  when the README is rendered outside the repository (for
  example on PyPI) as well as on GitHub.

### Fixed

- The pre-commit hook file pattern now matches
  case-insensitively and allows repeated backup suffixes
  (`save.JSON`, `save.json.bak.bak`), matching what the tool
  itself accepts. All five READMEs now document pre-commit
  usage, including narrowing with `files:` and the filename
  argument-injection trade-off (no `--` separator, so option
  shaped filenames are parsed as options; use the GitHub Action
  for untrusted content).
- The composite GitHub Action now passes `paths` entries after a
  `--` separator (options first), so a path that looks like an
  option (for example `--fail-on never` or `--write-baseline`)
  is treated as a file path and cannot weaken the CI gate or
  write files; CR characters are stripped so CRLF-separated
  paths work. All five READMEs document this.
- HTML and GitHub annotation output now show control
  characters, bidi overrides, and line/paragraph separators
  (including U+2028 and U+0085) in paths, keys, and messages as
  visible escapes, matching text output. Previously a raw ESC
  or bidi override in a key or filename reached CI logs and
  rendered HTML reports unchanged; GitHub CR/LF percent-encoding
  (`%0D`/`%0A`) is unchanged.

### Documentation

- Contribution docs now match the tool: `CONTRIBUTING.md` and the
  pull-request template list the explicit value-printing opt-ins
  (`diff --show-values`, `init-rules --copy-values`) alongside
  rules-file values, describe `.res` header diagnostics instead of
  plain "unsupported", and the bug-report template gained a `.res`
  input-format option. Added `SECURITY.md` with the reporting
  route, supported versions, and the no-save-values principle.

## [0.4.1] - 2026-12-20

### Added

- Examples: `example/save_slots.json` with
  `example/schema_items_values.json` (array `items` and map
  `values` sub-specs) and `example/rules_draft.json`, an
  inferred `init-rules --from-diff` draft that `migrate`
  refuses until reviewed; referenced from all five READMEs.

### Fixed

- A skipped `coerce` operation (path not present) no longer
  crashes the text migrate report with `KeyError: 'to'`; the
  skipped change record now carries its `to` target like an
  applied one (skipped `clamp` likewise carries its bounds).
  The migrate report is also rendered in full before the output
  file is written, so a rendering failure can never leave a
  written output behind a failure exit code.

- GSD014 messages no longer quote the offending bare-word or
  constructor token from a damaged value literal (length only),
  so save values cannot leak through parse-error messages.

- `.tres` properties written under a `[gd_resource]` or
  `[ext_resource]` header are now a `GSD033` error instead of
  passing silently. Those headings carry attributes only and
  have no property body, so Godot never reads such a property
  and the value would be lost without any sign; properties
  belong in `[resource]` or `[sub_resource]` (an unknown
  section still only warns `GSD028`, for forward compatibility).
  Documented in the README code table, all five languages.

- Shell completion: the zsh script no longer fails when sourced
  directly; it runs only when autoloaded by `compinit` from
  `fpath` and otherwise registers itself with `compdef` (the
  README now distinguishes the two install routes for all five
  languages). Bash and zsh complete choice options in equals
  form (`--format=json`, including bash's word-break split at
  `=`), complete file names after `--schema=`-style path
  options, and no longer suggest file names for numeric or
  pattern option values (`--max-file-mb`, `--exclude`, ...).

- Schema `pattern` safety: named groups are now parsed whole
  (`(?P<name>...)`), closing a ReDoS bypass where
  `(?P<n>a+)+$`-style patterns (nested quantifier, ambiguous
  alternation, `{2,}` repeats) slipped past the static check
  because `<name>` was misread as a literal separator and then
  hung matching on adversarial values; they are refused as a
  schema usage error (exit code 2) like their unnamed forms,
  while ordinary named-group patterns still match. Strings
  longer than 10000 characters are no longer silently exempt
  from `pattern` matching: the skip is reported as a `GSD022`
  error stating the pattern was not checked (documented in the
  README schema section, all five languages).

- Windows compatibility fixes from a static audit (real Windows
  hardware still unverified): stdout/stderr are reconfigured to
  UTF-8 with `backslashreplace` at startup, so legacy console code
  pages (cp949 etc.) can no longer crash report printing with
  `UnicodeEncodeError` on paths or keys outside the code page, and
  redirected reports get a consistent encoding. Directory scans
  now match the skipped VCS/Godot directory names
  case-insensitively (`.GODOT`, `.Git`) and treat the Windows
  hidden file attribute as hidden, not just dot-prefixed names.
  Baseline matching folds the comparison key with
  `os.path.normcase`, so a baseline recorded as `Save.json`
  matches a run naming `save.json` on Windows (the stored path
  form is unchanged). Atomic output writes (migrate `--output`,
  `--write-baseline`) retry `os.replace` briefly on
  `PermissionError`, riding out transient locks from the game,
  antivirus scanners, or the search indexer. The README
  limitations now state the Windows 260-character path limit and
  that migration output always uses LF line endings even for CRLF
  originals.

### Changed

- `report` pair-matrix counting no longer sorts every dict's keys:
  count-only diff counters do not depend on visit order, so the
  sort (with its case-folding key function) is skipped when no
  change entries are built. Output is unchanged; full `diff`
  keeps its sorted, deterministic entry order.

## [0.4.0] - 2026-12-19

### Added

- Schema map-value checks: an `object` field may carry a
  `values` sub-spec checked against every value of a
  dynamic-key map, with the same types and constraints as a
  field. Scalar constraints, object `fields`, and nested
  `items`/`values` all recurse, and a schema with
  `root_type: "object"` may carry a top-level `values` for the
  root map. Violations report map paths such as
  `slots.alpha.count` (keys a dot path cannot hold are quoted:
  `slots["a.b"].count`) and never print values; findings from
  one map are capped at 1000 with an omission note, and the
  version entry inside a map is exempt from its `values` spec.
  `values` requires type `object`; other combinations and
  nesting deeper than 32 levels are schema usage errors (exit
  code 2). Existing schemas are unchanged. `init-schema
  --from` now infers `values` for dynamic-key objects (field,
  array-element, and root maps) when map value structure is
  consistent across every observed value (mixed value types
  get none, empty maps get none), without copying map keys;
  a dynamic-key top level no longer copies its keys into
  `known_keys` and forces `unknown_keys` to `ignore` with a
  note. Map-value observation is budgeted so map-heavy saves
  stay bounded.

- Schema array-element checks: an `array` field may carry an
  `items` sub-spec checked against every element, with the same
  types and constraints as a field. Object elements take relative
  `fields` (each with its own `required`) plus `unknown_keys` /
  `known_keys` reusing the top-level meaning, nested arrays nest
  `items` again, and a schema with `root_type: "array"` may carry
  a top-level `items` for the root elements. Violations report
  element paths such as `inventory[2].id` and never print values;
  findings from one array are capped at 1000 with an omission
  note. `items` requires type `array` and `fields` requires type
  `object`; other combinations and nesting deeper than 32 levels
  are schema usage errors (exit code 2). Existing schemas are
  unchanged. `init-schema --from` now infers `items` when element
  structure is consistent across every observed element (mixed
  element types get none, empty arrays get none): object elements
  infer relative `fields` where `required` means present in every
  element, under the same dynamic-key collapse rule, with element
  observation budgeted so element-heavy saves stay bounded.

- `init-rules --from-diff OLD NEW` draft migration-rules inference
  from known-good old/new save pairs of one format (repeatable for
  pairs of the same version step; reversed versions, mixed steps,
  dirty samples, and mixed formats are refused with exit code 2).
  Only structural changes become operations: strict `rename`
  (same parent and type category, equal values and a unique match
  in one pair, or the same correspondence in every pair), added
  leaves as `set_default` with a null placeholder (observed values
  are copied only with the explicit `--copy-values` opt-in, which
  warns how many it copied), removed paths as `remove`, and type
  changes as `coerce` only when coercing the old value reproduces
  the new one. Same-type changes are ignored as play data; `set`
  and `clamp` are never inferred. Array-index, dotted-key, and
  `.tres` ext/sub-resource changes are excluded and counted on
  standard error, as are unadopted candidates. The result is
  self-validated against every old save (failing operations are
  dropped with a note) and marked `"draft": true`; `migrate` now
  refuses draft rules (including draft chain steps) with exit
  code 2 and no bypass flag, so inferred rules must be reviewed,
  placeholders filled in, and the draft field removed before use.

### Changed

- The JSON nesting-depth pre-scan (the `GSD010` check) no longer
  removes string literals with a regex, which dominated the parse
  time of large saves with many small strings. It now neutralizes
  escaped backslashes and quotes, deletes every byte that is not a
  quote or bracket, and keeps only the outside-string segments of a
  split on quotes — all C-level byte operations with the same
  result, including malformed input (unterminated strings, stray
  closing brackets, invalid escapes).

## [0.3.0] - 2026-12-19

### Added

- Bounded `.res` header diagnostics for explicitly named files
  (backup suffixes included): the `RSRC`/`RSCC` container, engine
  and binary-format versions, and root type — or the `RSCC`
  compression wrapper arithmetic — are reported in the `GSD006`
  message and a JSON `binary_resource` object, but the body is
  never parsed or decompressed and the file stays unsupported
  (`parse_ok` false, `triage`/`report` unusable, `diff`
  incomparable). Directory scans still skip `.res` and there is
  no `--input-format res`. A malformed header (bad magic,
  truncation, implausible string length, `RSCC` size arithmetic
  mismatch) adds the new error `GSD040`; a header beyond the
  known range (newer engine/binary format, unknown flags) adds
  the new warning `GSD041`. Only a bounded head and the trailing
  magic are read (the `RSCC` block-size table is summed in
  chunks), declared lengths are never trusted for allocation,
  and header UIDs and paths are never printed.

- Godot 3.x `.tres` (`format=2`) support is now explicit: integer
  resource ids, `ExtResource( 1 )` references, and `Pool*Array`
  values were already parsed, and `example/player_godot3.tres`
  covers them. Mixing id styles across layouts — a string id or
  a `uid` attribute in `format=2`, an integer id in `format=3` —
  is reported as the new warning `GSD039`; parsing continues.
- `check --watch`: keep checking while a game runs. The inputs
  (files and/or directories, plus the schema/baseline files) are
  polled every `--watch-interval` seconds (default 1) and the
  check re-runs whenever they change; a change must stay stable
  for one interval first, so half-written saves are not reported,
  and a deleted input is reported while watching continues (it
  may come back). Each run prints a `watch: run N` header (JSON
  runs carry a `watch_run` field instead); Ctrl-C stops with exit
  code 0, and `--watch-max-runs N` stops after N runs including
  the first, exiting with the last run's code. The watch options
  are command-line only (a config file cannot start a watch) and
  cannot be combined with `--write-baseline` or
  `--format sarif`/`html`. Save values are still never printed.
  Shell completion covers the new options.

- `report` command: one overview of every save slot in a folder
  (or named files). Per slot it shows parse status, error/warning
  counts, save version, size, modified time, checksum status,
  schema pass/fail with `--schema`, and the triage score/verdict;
  the recommended slot reuses the `triage` ranking, and a pairwise
  matrix shows total changed key paths between slots (the `diff`
  comparison reused, counts only; per-pair added/removed/changed/
  type-changed counts are in the JSON `pairs` list). Formats are
  `text`, `json`, and single-file `html`; directory scanning and
  config keys mirror `triage` (`--max-files` defaults to 100
  because every pair is compared). Save values are never printed
  (the version number is metadata), nothing is modified or
  restored, and the exit code matches `triage` (1 when no slot is
  viable). Shell completion covers the new command.

- Migration chains: `migrate` rules may hold `steps`
  (`[{"from": 1, "to": 2, "operations": [...]}, ...]`) instead of a
  single step. The save version selects the starting step, steps
  apply in memory in order, and only the final result is written.
  `--to-version N` stops at version `N` (default: latest reachable;
  already there is a no-op). Gaps, branches, downgrade steps, and a
  target below the save version are usage errors (exit 2); a missing
  or non-numeric version field aborts (exit 1). Text previews print
  a per-step applied/skipped summary, JSON adds a `chain` object,
  and save values are never printed. `--schema FILE` validates the
  migrated result before writing and aborts the write on schema
  errors. Config keys `schema` and `to_version` join `rules` for
  `migrate`; shell completion covers the new options. Single-step
  rules files are unchanged.

### Fixed

- Security audit fixes. `migrate --output` now writes through a
  randomly named, exclusively created temporary file in the output
  directory (like `--write-baseline`) instead of the predictable
  `<output>.godot-save-doctor.tmp` path, so a planted symlink at
  the old temp path can no longer redirect the write onto the
  original or another input file. Schema `pattern` values are
  capped at 512 characters with repeat bounds up to 10000, and
  shapes prone to catastrophic backtracking (nested quantifiers
  such as `(a+)+`, ambiguous quantified alternation such as
  `(a|aa)+`, quantified backreferences, long runs of overlapping
  variable-length segments) are refused as a schema usage error
  (exit code 2) instead of hanging the check; ordinary patterns
  are unaffected. Plain-text output now escapes control
  characters (ESC, newlines, bidi overrides, and similar) in
  paths, key names, and messages, so a crafted key cannot repaint
  the terminal or forge report lines; JSON, HTML, SARIF, and
  GitHub formats keep their existing escaping.

- `.tres` ext/sub resource ids are separate namespaces, as in
  Godot: an `[ext_resource]` and a `[sub_resource]` may now share
  the same id without a false `GSD017` error, and references are
  checked against their own kind, so `ExtResource(...)` pointing
  at a sub-resource id is reported as `GSD034`.

- Documentation consistency: the READMEs now list `report` among the
  read-only commands, name every command that accepts `--checksum`,
  `--config`, `--exclude`, and `--include-hidden`, cover the
  `migrate` schema-validation abort, `diff --exit-zero`, and
  `check --watch` Ctrl-C cases in the exit-code table, and state in
  Limitations that `init-schema --from` infers a draft schema while
  migration rules cannot be inferred. The package description now
  mentions `diff` and slot comparison reports.

### Changed

- Faster `diff` and `report`: equal subtrees are recognised by one
  strict equality pass (bool never equals a number, NaN equals
  NaN, `--strict-number-types` and `--ignore` semantics unchanged)
  instead of a sorted per-leaf walk, and the `report` pair matrix
  counts changes without building path text or change entries.
  Output and counts are unchanged.

## [0.2.1] - 2026-12-19

### Added

- `init-schema --from --infer-enums`: opt-in string enum inference.
  By default inference stays structure-only and observed values are
  never collected. With the flag, a string field gets an `enum`
  only from at least 3 samples with 2-8 distinct short identifier
  values (a letter, then letters, digits, `_`, or `-`, at most 32
  characters); fields whose last path segment names identity or
  secret-ish data (`name`, `id`, `token`, `secret`, `password`,
  `email`, `path`, `url`, `locale`, `language`, `player`, `user`,
  `account`, including `player_name`/`userId` forms) are always
  excluded, and numeric or boolean enums are never inferred. A
  standard-error warning reports how many fields copied observed
  values into the schema, never the values themselves. Shell
  completion covers the new option.

- `diff` now compares `.tres` `[ext_resource]` and
  `[sub_resource]` sections as `ext_resource.<id>.<attribute>` /
  `sub_resource.<id>.<attribute>` (header attributes such as
  `type` and `path`, plus property lines; the `id` is the path
  segment, and a section without an `id` compares under a
  positional `"#0"`-style key). Between two `.tres` files both
  kinds are always present, so an added or removed section
  reports per id; against another format only non-empty kinds
  appear. This is a diff-only view — check schemas, schema
  inference, and migrate keep the `resource.`-only model — and
  values stay hidden by default as everywhere in `diff`. Godot
  may renumber resource ids on re-save, which shows as one
  `removed` plus one `added` section; `--ignore ext_resource
  --ignore sub_resource` (plus the reference property) silences
  that churn.

- `diff --array-mode sequence`: arrays still compare by index by
  default, but sequence mode aligns equal elements in place (by an
  internal element fingerprint that is never printed), so an
  insertion or deletion is one `added`/`removed` entry instead of a
  shift of everything after it. Replaced blocks pair their elements
  in order and recurse, paths use the new index for added/changed
  entries and the old index for removed ones, and `--ignore`
  patterns below an array (for example `items[*].seen`) are honoured
  during alignment. Very large arrays (over 100,000 elements on
  either side, an old×new size product over 1,000,000, or the total
  sequence work budget of 4,000,000 exceeded) fall back to index
  comparison for that array with a note (text `note:` line; JSON
  `notes` plus `summary.sequence_fallbacks`; the JSON report also
  gains `array_mode`). Config key `array_mode` and shell completion
  cover the new option.

- Schema type `variant` for Godot Variant constructor values in
  ConfigFile and `.tres` saves, including `ExtResource(...)` and
  `SubResource(...)` references:
  `{"type": "variant", "variant": "Vector2"}` requires that
  constructor, while omitting the `variant` name accepts any Variant
  value. A `variant` name on a field of another type, or a name that
  is not a constructor identifier, is a schema usage error (exit
  code 2); type mismatches report both constructors, for example
  `field is variant:Vector3, schema expects variant:Vector2`.
  Existing schemas keep working: `object` still accepts Variant
  values, as it did before this type existed. Schema inference
  (`init-schema --from`) now infers Variant fields as `variant`,
  pinning the constructor name when every sample uses the same one,
  leaving it unnamed when constructors differ, and widening to `any`
  when a field is a Variant in some samples and a plain value in
  others (previously Variant fields inferred as `any`).

- Packaging preparation for a future PyPI release (not yet published
  there): `MANIFEST.in` so the source distribution includes all five
  READMEs, `LICENSE`, the changelog, examples, and tests, and the
  license metadata now uses the SPDX form (`license = "MIT"` with
  `license-files`, PEP 639) instead of the legacy table form.

## [0.2.0] - 2026-12-19

### Added

- `init-schema --from FILE` schema inference: repeat `--from` with
  known-good sample saves of one format (at most 100 samples, 64 MB
  total, no directories) to infer a draft schema. Inference is
  structure only — root/field types, `required` for fields present
  in every sample, top-level `known_keys`, `unknown_keys` (default
  `warn`, `--unknown-keys` to change), and a version field when
  exactly one known candidate is present in every sample
  (`--version-field` / `--no-version` to override). Ranges, lengths,
  patterns, and enums are never inferred, so observed save values
  are not copied (the version value itself is); dynamic-key objects
  collapse to their parent field, dotted keys are skipped, and
  Variant values infer as `any`. Samples with errors or warnings
  (including checksum mismatches) and mixed formats are rejected
  with exit code 2, the inferred schema is self-validated against
  every sample before writing, and the output must not be an
  existing file or one of the samples. Shell completion covers the
  new options.
- `diff OLD NEW` command: semantic comparison of two save files by
  key path (`added` / `removed` / `changed` / `type_changed`, added
  or removed subtrees folded into one entry with container size;
  arrays by index, ConfigFile sections aligned with JSON objects,
  `.tres` properties under `resource.`, Variant values compared
  argument by argument). Save values are never printed by default —
  only paths, kinds, and types; `--show-values` is the explicit
  CLI-only opt-in (a config file cannot enable it) with text
  truncation at 200 characters and `$variant` / `$number` JSON
  encoding. `--ignore PATH` (repeatable, `*` for one segment),
  `--max-changes` (default 1000), `--stat`, `--exit-zero`,
  `--input-format` / `--input-format-old` / `--input-format-new`,
  and `--strict-number-types` are supported, with config keys to
  match (except `--show-values`). Exit code 1 when differences are
  found or a file does not parse (`comparable: false`), 0 when
  identical, 2 for usage or I/O errors; directories are rejected.
  Shell completion covers the new command.
- Directory scanning for `check` and `triage`: a positional
  directory is scanned recursively (no `--recursive` flag; files
  and directories may be mixed, `migrate` still takes one file).
  Discovered candidates are `.json`/`.cfg`/`.tres` plus
  backup-suffix forms, case-insensitively; checksum sidecars and
  unsupported files found in a scan are skipped silently, and
  schema/config/baseline files inside a scanned directory are
  auto-excluded. Hidden entries, `.godot`/`.git`/`.hg`/`.svn`
  below the root, symlinks below the root, and non-regular files
  are skipped (`--include-hidden` includes hidden entries).
  `--exclude GLOB` (repeatable) prunes by basename or
  root-relative path. Discovery order is deterministic, overlapping
  inputs are de-duplicated, and `--max-files` (default 10000 for
  `check`, 1000 for `triage`) / `--max-total-mb` (default 512,
  discovered files only) abort before parsing instead of
  truncating. An empty scan, unreadable sub-directory, nesting
  over 64 levels, or a directory cycle exits 2 with no partial
  report. JSON summaries add `directories_scanned`,
  `discovered_files`, and `skipped_symlinks`. `triage --top N`
  limits display only (default 50 when scanning a directory,
  `--top 0` shows all); the recommendation and exit code always
  use every candidate, and the JSON summary reports
  `candidates_total`/`candidates_shown`/`candidates_omitted`.
  Config keys `exclude`, `include_hidden`, `max_files`,
  `max_total_mb` (and `top` for `triage`) are supported; a CLI
  `--exclude` replaces the config list.
- `completion` command printing bash, zsh, or fish completion scripts,
  and a `check --format github` output that emits GitHub Actions
  annotations (one per finding) for CI.
- `check --format sarif`: a pure SARIF 2.1.0 JSON report for
  code-scanning upload (ruleId is the GSD code, rules list only codes
  that occurred, summary under `runs[0].properties.summary`,
  percent-encoded relative URIs, `partialFingerprints` without save
  values). `migrate` and `triage` reject the `sarif` format.
- Checksum sidecar verification (`--checksum auto|off`, default
  `auto`) on `check`, `migrate`, and `triage`: a `<file>.sha256` or
  `<file>.md5` sidecar, when present, is verified against the file
  bytes as on disk. Absence is not a finding; a mismatch is `GSD035`
  (error; the save may be corrupted or the sidecar stale), a malformed
  sidecar `GSD036` and an unreadable/oversized one `GSD037` (warnings).
  Digest values are never printed. `triage` scores are unchanged, but
  a mismatch blocks `viable` and breaks ties; `migrate` only displays
  checksum findings and never creates or updates a sidecar.
- `check --format html` and `triage --format html`: a single
  self-contained HTML report on stdout (redirect to a file to keep
  it). No JavaScript and no external resources (inline CSS only, with
  a `default-src 'none'` Content-Security-Policy), light/dark via
  `prefers-color-scheme`, narrow-screen layout without horizontal
  scrolling, and print-friendly styles. Output is deterministic (no
  generation timestamp); save values and checksum digests are never
  included, and file paths are shown as given. `migrate` rejects the
  `html` format.
- Baseline suppression (`check --baseline FILE` /
  `--write-baseline FILE`): record known findings (normalized path,
  code, key, severity; line/message excluded, multiset matching) so CI
  fails only on new ones. A severity rise above the recorded entry is
  not suppressed, unmatched entries are reported once as `GSD038`
  (info), and the suppressed count is shown in every format (text and
  github summary, JSON `summary.suppressed` plus per-file `suppressed`
  arrays, collapsed HTML section expanded when printing, SARIF
  `suppressions` external/accepted with baseline-independent
  fingerprints). Writing is atomic, refuses to overwrite an input save
  or schema file, and the exit code still reflects active findings.
  Baseline files never contain save values, messages, or digests.
  `triage` and `migrate` have no baseline.
- Config file (`--config FILE` on `check`, `migrate`, and `triage`):
  a JSON object with per-command keys (common `input_format`,
  `format`, `checksum`, `max_file_mb`, `project_root`; `check` adds
  `schema`, `fail_on`, `baseline`; `triage` adds `schema`; `migrate`
  adds `rules`). CLI options win, relative paths resolve against the
  config folder, and unknown keys, wrong-command keys, and type
  errors exit 2. Write actions (`--output`, `--force`,
  `--write-baseline`) are CLI-only. `init-config` prints or writes a
  template without overwriting. `migrate` and `triage` also gained
  `--max-file-mb` and `--project-root`.

### Changed

- Faster JSON nesting-depth scan: strings are stripped and bracket
  depth is computed with C-level operations instead of a
  character-by-character Python loop. Depth judgement is unchanged,
  including brackets inside strings, escaped quotes, unterminated
  strings, and the 100-level boundary.

## [0.1.0] - 2026-12-19

### Added

- First published version: an offline CLI for Godot
  save files in text formats (JSON, ConfigFile `.cfg`, and text resources `.tres`). Binary formats
  such as `.res` are reported as unsupported instead of crashing.
- `check` command: corruption checks (empty files, binary/NUL content,
  invalid UTF-8, BOM, size limit, unsupported extensions; JSON syntax
  errors with line/column and a truncation hint, duplicate keys,
  `NaN`/`Infinity`, nesting depth; ConfigFile syntax, duplicate
  sections/keys, invalid Variant literals; `.tres` header, `format`
  value, duplicate `ext_resource` ids and properties, and optional
  `res://` existence checks with `--project-root`) plus optional schema
  validation (`--schema`). Format detection strips backup suffixes
  (`.bak`, `.old`, `.tmp`, `.corrupt.bak`) and uses the inner extension,
  so `save.json.bak` is read as JSON. Findings carry `GSD001`-series
  codes (the individual code table may still change at 0.1.0)
  and `error`/`warning`/`info` severities; output is text or JSON, and
  save values are never printed.
- `migrate` command: rule-based migration preview (`rename`,
  `set_default`, `set`, `remove`, `clamp`, `coerce`) that writes nothing
  by default. `--output` writes to a new file only; overwriting the
  original is refused even with `--force`, and a version mismatch
  against `from_version` warns, writes nothing, and exits 1. For
  `.tres`, only `[resource]` property lines are replaced and all other
  lines are preserved verbatim.
- `triage` command: deterministic recovery-candidate ranking (parse 40,
  schema or structural completeness 25, non-empty/plausible size 15,
  recency 10, non-temporary name 10 — only `.tmp` names lose those
  points; `.bak` backup names are not penalized) with `viable` /
  `questionable` / `unusable` verdicts and reasons. It ranks candidates only; it does
  not repair or restore files.
- `init-schema` and `init-rules` template commands that refuse to
  overwrite existing files.
- Exit-code contract: 0 pass, 1 findings at or above `--fail-on` (or no
  `viable` triage candidate, or a migration version mismatch), 2 usage
  or I/O error.
- Documentation in English, Korean, Japanese, Simplified Chinese, and
  Spanish.
