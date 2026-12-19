# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - Unreleased

### Added

- First version (0.1.0, not yet published): an offline CLI for Godot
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
