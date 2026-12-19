# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

### Changed

- Faster JSON nesting-depth scan: strings are stripped and bracket
  depth is computed with C-level operations instead of a
  character-by-character Python loop. Depth judgement is unchanged,
  including brackets inside strings, escaped quotes, unterminated
  strings, and the 100-level boundary.

### Added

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
