# godot-save-doctor

[English](https://github.com/sik8h/godot-save-doctor/blob/main/README.md) · [한국어](https://github.com/sik8h/godot-save-doctor/blob/main/README.ko.md) · [日本語](https://github.com/sik8h/godot-save-doctor/blob/main/README.ja.md) · [简体中文](https://github.com/sik8h/godot-save-doctor/blob/main/README.zh-CN.md) · [Español](https://github.com/sik8h/godot-save-doctor/blob/main/README.es.md)

An offline CLI that inspects Godot save files: it checks them against a
schema, previews rule-based migrations, ranks recovery candidates when
several save or backup files exist, summarizes save slots in a
`report`, diffs two saves by key path, and diagnoses local-vs-cloud
save conflicts with `cloud-check` (for example a Steam Cloud conflict,
without syncing anything). It is meant for CI, customer support,
and debugging a player's save file without running the game.

This is an unofficial tool. It is not affiliated with or endorsed by the
Godot project.

## What it does not do

- **It does not automatically recover or repair saves.** `triage` only
  ranks candidate files and explains why; choosing and restoring a file
  is still your decision.
- **It never modifies the original file.** `check`, `triage`, `report`,
  `cloud-check`, and `diff` are read-only; `cloud-check` also never
  syncs, uploads, downloads, or deletes. `migrate` prints a preview by default and writes only to a
  new file you name with `--output`; writing over the original is refused
  even with `--force`.
- **It never prints save values.** Reports contain file paths, check
  codes, line numbers, and key paths only, so a report can be shared
  without leaking player data. (In a migration preview, values that come
  from your own rules file may be shown; values from the save file are
  not. The one opt-in is `diff --show-values`, which cannot be set
  from a config file.) Plain-text output also escapes control
  characters in paths, key names, and messages, so a crafted key
  cannot repaint the terminal or forge report lines.
- **Binary formats are mostly not supported.** Text formats are read:
  JSON, ConfigFile (`.cfg`), and text resources (`.tres`). The one
  exception is Godot 4 `FileAccess.store_var` frames, read
  structurally by `check --input-format store-var` on explicitly
  named files only (never auto-detected or directory-scanned).
  Other binary files such as `.res` are reported as unsupported
  instead of crashing.
  An explicitly named `.res` file (backup suffixes included) still
  gets bounded header diagnostics — container (`RSRC`/`RSCC`),
  engine and binary-format versions, and root type, or the `RSCC`
  compression wrapper arithmetic — but the body is never parsed or
  decompressed, the file stays unsupported (`GSD006`), directory
  scans skip `.res`, and there is no `--input-format res`. A
  malformed header adds `GSD040` (error); a header beyond the
  known range adds `GSD041` (warning). Header UIDs and paths are
  never printed.
  Both `.tres` layouts are supported: `format=2` (Godot 3.x,
  integer resource ids) and `format=3` (Godot 4.x, string ids);
  mixing the id styles is reported as `GSD039` (warning).

## Requirements

- Python 3.9 or newer
- No third-party dependencies (Python standard library only)

## Install and run

Clone the repository and run it directly:

```bash
python3 godot_save_doctor.py check save.json
```

Or install it and use the console command:

```bash
pip install .
godot-save-doctor check save.json
```

## Usage

```text
godot-save-doctor check <path...> [options]
godot-save-doctor migrate <file> [--rules FILE] [--to-version N] [--schema FILE] [--output FILE] [--force] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE]
godot-save-doctor migrate-batch <path...> [--rules FILE] [--to-version N] [--schema FILE] [--expect-versions N,N,...] [--determinism-check] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor triage <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N] [--top N]
godot-save-doctor report <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor cloud-check <local> <cloud> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor diff <old> <new> [--format text|json] [--show-values] [--ignore PATH] [--max-changes N] [--stat] [--exit-zero] [--input-format auto|json|config|tres] [--input-format-old auto|json|config|tres] [--input-format-new auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--strict-number-types] [--array-mode index|sequence] [--config FILE]
godot-save-doctor init-schema [path] [--from FILE ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--infer-enums] [--unknown-keys warn|error|ignore]
godot-save-doctor init-rules [path] [--from-diff OLD NEW ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--copy-values]
godot-save-doctor init-config [path]
godot-save-doctor completion bash|zsh|fish
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

Checks one or more save files for corruption and, with `--schema`, for
schema violations.

| Option | Meaning |
| --- | --- |
| `--schema FILE` | Validate against a schema JSON file (see below) |
| `--input-format auto\|json\|config\|tres\|store-var` | Input format; `auto` (default) decides from the file extension after stripping a backup suffix (`.bak`, `.old`, `.tmp`, `.corrupt.bak`), so `save.json.bak` is read as JSON. `store-var` (`check` only) reads Godot 4 `FileAccess.store_var` frames from explicitly named files; it is never auto-detected and directories are not scanned for it |
| `--format text\|json\|github\|sarif\|html` | Output format (default `text`); `github` prints GitHub Actions annotations (`::error file=...,line=...,title=GSD...::...`), one per finding, for CI; `sarif` prints a pure SARIF 2.1.0 JSON report (ruleId = GSD code, summary in `runs[0].properties.summary`) for code-scanning upload; `html` prints a single-file HTML report (see below). Save values are never included |
| `--fail-on error\|warning\|never` | Lowest severity that makes the exit code 1 (default `error`) |
| `--max-file-mb N` | Flag files larger than `N` MB (default `16`; over the limit is a warning and parsing continues, but files over 64 MB are an error and are not parsed) |
| `--project-root DIR` | For `.tres` files, verify that `res://` paths in `ext_resource` entries exist under `DIR` |
| `--checksum auto\|off` | Verify checksum sidecars (`<file>.sha256` / `<file>.md5`) when present (default `auto`); also available on `migrate`, `triage`, `report`, `diff`, `init-schema`, and `init-rules` |
| `--config FILE` | Read settings from a config JSON file (see below; also on `migrate`, `triage`, `report`, and `diff`) |
| `--baseline FILE` | Suppress known findings recorded in baseline `FILE` (`check` only; see below) |
| `--write-baseline FILE` | Record current findings to baseline `FILE` (active + suppressed; exit code still reflects active findings; existing file that is not a baseline is refused unless `--force` is given) |
| `--force` | Let `--write-baseline` overwrite an existing file that is not a baseline of this tool (an input file is always refused) |
| `--exclude GLOB` | Exclude discovered paths matching `GLOB` when scanning directories (repeatable; also on `triage` and `report`; see Directory scanning) |
| `--include-hidden` | Include hidden files/directories when scanning directories (also on `triage` and `report`) |
| `--max-files N` | Maximum save files to process (default `10000` for `check`, `1000` for `triage`, `100` for `report`; exceeding it is a usage error) |
| `--max-total-mb N` | Maximum total size in MB of files discovered in directories (default `512`) |
| `--watch` | Keep checking: poll the inputs (files and/or directories; schema/baseline files count too) and re-run whenever they change. A change must stay stable for one poll interval first, so half-written saves are not reported; a deleted input is reported and watching continues. Ctrl-C stops with exit code 0. Command-line only (never from `--config`); cannot be combined with `--write-baseline` or `--format sarif`/`html` |
| `--watch-interval SECONDS` | Poll interval for `--watch` (default `1`) |
| `--watch-max-runs N` | Stop `--watch` after `N` runs including the first (default `0`: until Ctrl-C; the exit code is the last run's) |

### `migrate`

Previews a rule-based migration of one save file. Without `--output`
nothing is written; the preview lists each change (operation and key
path). With `--output FILE` the migrated result is written to that new
file. The output path must differ from the original (refused even with
`--force`), and an existing output file is refused unless `--force` is
given. If the save's version does not match the rules' `from_version`,
the command warns, writes nothing, and exits with code 1.

Serialization: JSON and ConfigFile results are rewritten in full; for
`.tres`, only the property lines in the `[resource]` section are
replaced and every other line is preserved verbatim.

Migration chains: the rules file may instead hold
`{"version_path": "version", "steps": [{"from": 1, "to": 2,
"operations": [...]}, {"from": 2, "to": 3, "operations": [...]}]}`.
The save's version selects the starting step, steps apply in memory
in order, and only the final result is written to `--output`.
`--to-version N` stops at version `N` (default: the latest reachable
version; already there is a no-op success). Gaps, branches (two steps
from one version), downgrade steps, and a `--to-version` below the
save version are usage errors (exit code 2); a missing or non-numeric
version field aborts with exit code 1. The preview prints a per-step
summary (applied/skipped counts) and never save values; JSON adds a
`chain` object. `--schema FILE` validates the migrated result before
anything is written, and schema errors abort the write. Existing
single-step rules files keep working unchanged.

### `migrate-batch`

Previews the same migration over many saves at once — named files
and/or directories (scanned recursively, default `--max-files`
1000) — and never writes anything: there is no `--output` option.
Each file is previewed independently and reported with its format,
version before/after, applied/skipped operation counts, and any
findings; a file that does not parse, a version the rules do not
cover, a failed operation, or a schema error marks only that file
failed and the rest of the batch still runs. `--rules`,
`--to-version`, and `--schema` work as in `migrate`, as do
`--config` (keys: the common keys, `rules`, `schema`, `to_version`,
and the directory-scan keys) and checksum sidecars (shown, never
blocking). Exit code 0 only when every file previews cleanly, 1
when any file fails, 2 for usage errors before any preview runs.
Use it to check a new migration chain against a whole folder of
player saves before shipping it.

For a release fixture gate in CI, add `--expect-versions 1,2,3`
(fail with exit code 1 unless at least one fixture save is present
at each listed version; present/missing/unexpected versions and
per-version counts are reported), `--determinism-check` (preview
every file twice from a fresh read and fail if any result differs;
the comparison fingerprint is internal and never printed), and
`--schema` (per-file `schema_status` plus passed/failed/not-checked
counts). JSON reports carry the same data under `summary.gate`;
text output ends with `gate: PASS` or `gate: FAIL`. The config
keys are `expect_versions` (a list of numbers) and
`determinism_check` (true/false).

### `triage`

Ranks several candidate files (for example `save.json`, `save.json.bak`,
and an autosave) as recovery candidates. Each candidate gets a score, a
verdict (`viable`, `questionable`, or `unusable`), and the reasons behind
both. Nothing is modified or restored; the ranking is advice for a human
or a support script. Exit code is 1 when no candidate is `viable`.

Scoring is deterministic:

| Signal | Points |
| --- | --- |
| Parses successfully | 40 |
| Passes the schema (with `--schema`); without a schema, structural completeness is used instead and the report says so | 25 |
| Non-empty and of a plausible size | 15 |
| Recency, ranked relative to the other candidates (newer files score higher) | 10 |
| File name is not a temporary (`.tmp`) file; backup names such as `.bak` are not penalized | 10 |

Ties are broken in favor of the newer file. Verdicts: `viable` means the
file parses, has no errors, and scores at least 70; `questionable` means it
parses and scores at least 40; anything else is `unusable`.

### `report`

One overview of every save slot in a folder (or named files): per-slot
status (parses or not, error/warning counts, save version, size,
modified time, checksum status, schema pass/fail with `--schema`, and
the triage score and verdict), the recommended slot (the `triage`
ranking reused), and a pairwise matrix of total changed key paths
between slots (the `diff` comparison reused, counts only — added /
removed / changed / type-changed counts per pair are in the JSON
`pairs` list, and a slot that does not parse shows `-` / `null`).
Save values are never printed; the version number is metadata and is
shown. Nothing is modified or restored. Exit code matches `triage`:
1 when no slot is `viable`. Because every pair is compared,
`--max-files` defaults to `100` for `report`. Options mirror
`triage`: `--schema`, `--format text|json|html`, the directory-scan
options, and `--config` (keys: the common keys, `schema`, and the
directory-scan keys).

### `cloud-check`

Diagnoses a local-vs-cloud save conflict — for example Steam Cloud
asking which copy to keep — without syncing anything:

```bash
godot-save-doctor cloud-check saves-local/ saves-cloud-download/ --schema schema.json
```

Both arguments are folders, or both are single files; mixed, identical,
or nested folders are usage errors (exit code 2). Folder contents are
paired by relative path and **every** file is inventoried, including
binary saves, screenshots, and checksum sidecars (hidden entries and
`.godot`/`.git`/`.hg`/`.svn` below the root are skipped as in directory
scanning; `--exclude`, `--include-hidden`, `--max-files` — default
1000 pairs — and `--max-total-mb` apply, and a schema/config file inside
a folder is excluded). Symlinks are recorded but never followed.

Per pair the report shows presence (`identical`, `differs`,
`local_only`, `cloud_only`), size, modified time, whether the contents
hash-match (digests are compared internally and never printed),
parse status, schema pass/fail with `--schema`, save version, checksum
status, and error/warning counts. Unsupported files are hash-compared
but not parsed. When both sides parse, changed-key-path counts
(local -> cloud) are included, and the report warns what keeping each
side would overwrite: whole-file loss for one-sided or unparseable
pairs, otherwise the number of key paths that exist only on the other
side plus those that differ. Save values are never printed.

Each pair also gets a `safer_side` judgement (`local`, `cloud`,
`either`, `unclear`) with its reasons, plus an overall side when every
conflict leans the same way. It is evidence, not a verdict: a copy that
parses with no errors (schema/checksum included) beats a newer corrupt
one, but a higher version against a newer modified time, or a file that
exists on one side only (it may have been deleted on purpose), is
reported `unclear`. Modified times can be skewed by clock differences
between machines. Paths differing only by letter case are flagged,
because they collide on case-insensitive filesystems. Nothing is
synced, uploaded, downloaded, deleted, or modified. Exit code is 0
only when every pair is identical and neither side has error findings
(identical corrupt copies still exit 1); any difference, one-sided
file, or error exits 1. Options mirror `report`, including
`--format text|json|html` and `--config`.

### `diff`

Compares two save files by key path, for example a backup against the
current save:

```bash
godot-save-doctor diff save.json.bak save.json
```

The comparison is semantic: whitespace, comments, key order, and
number spelling are not differences. Each change is `added`,
`removed`, `changed`, or `type_changed`, reported at its key path
(`player.hp`, `inventory[2]`); an added or removed subtree is folded
into one entry at its root, with its container size. Arrays compare
by index by default (`--array-mode index`), so inserting in the
middle shifts the following entries. With `--array-mode sequence`,
equal elements align in place instead: an insertion or deletion is
one `added`/`removed` entry, a replaced block pairs its elements in
order and recurses (so a modified object still reports its changed
leaves), and paths use the new index for added/changed entries and
the old index for removed ones. Very large arrays — over 100,000
elements on either side, an old×new size product over 1,000,000, or
the total sequence work budget of 4,000,000 exceeded — fall back to
index comparison for that array and say so in a note (text `note:`
line; JSON `notes` plus `summary.sequence_fallbacks`), never
silently. Element fingerprints used for alignment are internal only
and are never printed. `true` vs `1` is a type change; `1` vs `1.0`
is no difference unless
`--strict-number-types` is given. ConfigFile sections align with
JSON objects (`[player] hp=80` is `player.hp`), `.tres` properties
keep their `resource.` prefix, and Variant values such as
`Vector2(12, 34)` compare argument by argument
(`player.position[1]`). `.tres` `[ext_resource]` and
`[sub_resource]` sections compare too, as
`ext_resource.<id>.<attribute>` and
`sub_resource.<id>.<attribute>` (header attributes such as `type`
and `path`, plus the section's property lines; the `id` itself is
the path segment, and a section without an `id` — a `GSD032`
warning — compares under a positional `"#0"`-style key). This is a
diff-only view: check schemas, schema inference, and migrate keep
the `resource.`-only model. Note that Godot may renumber resource
ids when it re-saves a file, so an unchanged file can still show
one `removed` plus one `added` section (and a changed
`resource.script[0]`-style reference argument); if that churn is
noise for you, ignore it with `--ignore ext_resource
--ignore sub_resource` (plus the reference property, for example
`--ignore resource.script`), or narrow it per attribute, for
example `--ignore 'ext_resource.*.path'`.

**Values are not printed by default** — only paths, change kinds, and
types (plus container sizes), so a diff report can be shared like
any other report. `--show-values` is the explicit opt-in that
includes old/new values (text output truncates each value at 200
characters; JSON includes them in full, with Variant and non-finite
numbers encoded as `{"$variant": ...}` / `{"$number": ...}`), and it
is command-line only: a config file cannot enable it. Key names
themselves are printed, as in every report.

Options: `--format text|json` (default `text`), `--ignore PATH`
(repeatable; ignores that path and its subtree, `*` matches one
segment — for timestamps and play time; the ignored count is always
reported), `--max-changes N` (display limit, default `1000`, `0`
shows all; the summary always counts every change), `--stat`
(summary line only), `--exit-zero` (exit 0 despite differences),
`--input-format` for both files or `--input-format-old` /
`--input-format-new` per side, `--array-mode index|sequence`
(default `index`), and the usual `--max-file-mb`,
`--project-root`, `--checksum`, and `--config`. Directories are not
accepted (exit code 2). If either file does not parse, both files'
findings are reported with `comparable: false` and exit code 1
(even with `--exit-zero`); warnings and checksum mismatches are
shown but do not block the comparison. Rename detection is not
attempted: a renamed key appears as one removal plus one addition.

### Directory scanning

`check`, `triage`, and `report` accept directories as positional paths and scan
them recursively; files and directories may be mixed, and no
`--recursive` flag is needed. `migrate` still takes a single file.
Discovered candidates are `.json`, `.cfg`, and `.tres` files plus
their backup-suffix forms (`save.json.bak`, `save.json.corrupt.bak`),
case-insensitively; checksum sidecars and unsupported files found in
a scan are skipped silently (an explicitly named unsupported file
still reports `GSD006`). `--input-format` narrows discovery to that
format. Schema, config, and baseline files inside a scanned
directory are auto-excluded. Hidden entries, `.godot`/`.git`/`.hg`/
`.svn` below the root, symlinks below the root, and non-regular
files are skipped; `--include-hidden` includes hidden entries, and
an explicitly named hidden or `.godot` root is scanned as given.
`--exclude GLOB` (repeatable) prunes matches: a pattern without `/`
matches basenames at any depth, otherwise it matches the path
relative to the scanned directory (for example `cache/**`);
negation patterns are not supported. Discovery order is
deterministic, duplicates across overlapping inputs are removed,
and limits abort before parsing instead of truncating:
`--max-files` (default `10000` for `check`, `1000` for `triage`, `100` for `report`)
and `--max-total-mb` (default `512`, discovered files only). A
directory with no candidates, an unreadable sub-directory, nesting
deeper than 64 levels, or a directory cycle is a usage error
(exit code 2) with no partial report. JSON summaries add
`directories_scanned`, `discovered_files`, and `skipped_symlinks`.

For `triage`, `--top N` limits how many candidates are displayed
(default `50` when a directory is scanned, unlimited for named
files; `--top 0` shows all). The recommendation and exit code
always use every candidate, and the JSON summary reports
`candidates_total`, `candidates_shown`, and `candidates_omitted`.
If different kinds of saves share one folder they are ranked
together; narrow the candidates with `--schema` and `--exclude`.
Recency is scored relative to all candidates.

### Checksum sidecars

If a save has a checksum sidecar — the full file name plus `.sha256`
or `.md5`, such as `save.json.sha256` — `check`, `migrate`,
`triage`, `report`, and `diff` verify it automatically
(`--checksum off` skips this). `init-schema` and `init-rules`
verify sample sidecars too and reject a sample whose checksum
mismatches, unless `--checksum off` is given. Both
coreutils lines (`<hex>  save.json`) and a bare hex digest are
accepted, and the hash covers the file bytes exactly as on disk. A
missing sidecar is not a finding, and an extension-replaced name such
as `save.sha256` is ignored; a backup is checked only against its own
sidecar (`save.json.bak.sha256`). A mismatch is an error (`GSD035`):
the save may be corrupted, or the sidecar may simply be stale (for
example after cloud sync). A checksum proves integrity, not
authenticity — whoever edits the save can edit the sidecar too.
Digest values are never printed. In `triage` the score table is
unchanged, but a mismatch blocks the `viable` verdict and breaks
score ties (match, then no sidecar, then malformed, then mismatch).
`migrate` only displays checksum findings; it never creates or
updates a sidecar for the output file.

### Baseline suppression

For CI fixtures and legacy saves, `check` can record known findings
in a baseline file and later suppress exactly those, so only new
findings fail the run:

```bash
godot-save-doctor check save.json --schema schema.json --write-baseline baseline.json || true
godot-save-doctor check save.json --schema schema.json --baseline baseline.json
```

The suppression key is (normalized path, code, key) as a multiset —
line and message are excluded because save contents change often, and
each entry suppresses one finding. Paths under the working directory
are stored relative. If a finding's severity rises above the recorded
one (for example a schema policy change from warning to error), it is
not suppressed and reappears. Entries that match nothing are reported
once as `GSD038` (info); regenerate with `--baseline baseline.json
--write-baseline baseline.json` to drop them. The suppressed count is
always shown: in the text/github summary, as `summary.suppressed`
plus a per-file `suppressed` array in JSON, as a collapsed section in
HTML (expanded when printing), and as SARIF `suppressions`
(`external`/`accepted`). `--write-baseline` writes atomically, refuses
to overwrite an input save or schema file, and its exit code still
reflects active findings (hence `|| true` when generating in CI).
Baseline files contain only path, code, key, and severity — never save
values, messages, or digests.

Warning: a baseline hides the findings it records. Use it for CI
fixtures and known legacy issues only; running a player's real save
against a baseline can hide genuine corruption, including a checksum
mismatch (`GSD035`) whose sidecar may not merely be stale. `triage`
and `migrate` have no baseline, so triage verdicts are unaffected.

### HTML reports

`check --format html`, `triage --format html`,
`report --format html`, and `cloud-check --format html` print one
self-contained HTML report to stdout; redirect it to a file to keep
or share it:

```bash
godot-save-doctor check save.json save.json.bak --format html > report.html
godot-save-doctor triage save.json save.json.bak --format html > report.html
godot-save-doctor report saves/ --format html > report.html
godot-save-doctor cloud-check saves-local/ saves-cloud/ --format html > report.html
```

The report has no JavaScript and no external resources (inline CSS
only, with a `default-src 'none'` Content-Security-Policy), follows
the system light/dark preference, fits narrow screens without
horizontal scrolling, and is print-friendly. Save values and checksum
digests are never included. File paths are shown as given on the
command line, so check them before sharing a report. `migrate`
rejects the `html` format (exit code 2), and `diff` has no `html`
choice at all (only `text` and `json`), so asking for it is a
usage error (exit code 2).

### Config file

`check`, `migrate`, `triage`, `report`, `cloud-check`, and `diff` accept `--config FILE`, a JSON object
with settings so CI and support scripts do not repeat long option
lists. Command-line options win over config values. Relative paths in
the config resolve against the config file's folder, not the working
directory. Unknown keys, keys that do not belong to the command, and
wrong types are usage errors (exit code 2). Write actions
(`--output`, `--force`, `--write-baseline`), `diff`
`--show-values`, and the `check --watch` options are command-line only and cannot be set from a
config file.

Keys: common `input_format`, `format`, `checksum`, `max_file_mb`,
`project_root`; `check` adds `schema`, `fail_on`, `baseline`;
`triage`, `report`, and `cloud-check` add `schema`; `migrate` adds `rules`, `schema`, `to_version` (so `--rules` may be
omitted when the config provides it); `diff` adds
`input_format_old`, `input_format_new`, `ignore` (list of paths),
`max_changes`, `stat`, `exit_zero`, `strict_number_types`, and
`array_mode`. Values use the same choices as
the matching options. `init-config` prints a template with the common
keys, or writes it to a path without overwriting an existing file.

Directory-scan keys for `check`, `triage`, `report`, and `cloud-check`: `exclude` (list of
glob strings; a CLI `--exclude` replaces the config list),
`include_hidden` (boolean), `max_files` (positive integer), and
`max_total_mb` (positive number); `triage` adds `top` (integer,
0 or more).

### `init-schema` and `init-rules`, `init-config`

Print a schema or migration-rules template to standard output, or write
it to the given path. Writing refuses to overwrite an existing file.

With `--from FILE` (repeatable), `init-schema` instead infers a draft
schema from known-good sample saves of one format (at most 100 samples,
64 MB in total; directories are not accepted). Inference is structure
only: root and field types, `required` for fields present in every
sample, top-level `known_keys`, `unknown_keys` (`warn` by default), and
a version field when exactly one known candidate (`version`,
`save_version`, `meta.version`, `resource.version`, and similar) is
present in every sample — or the path given with `--version-field`;
`--no-version` disables detection. Ranges, lengths, and patterns are
never inferred, and enums only with the explicit `--infer-enums`
opt-in, so by default observed save values are not copied (the
version value itself is). `--infer-enums` needs at least 3 samples
and infers an `enum` only for string fields with 2-8 distinct short
identifier values (a letter, then letters, digits, `_`, or `-`, at
most 32 characters); fields whose last path segment names identity
or secret-ish data (`name`, `id`, `token`, `secret`, `password`,
`email`, `path`, `url`, `locale`, `language`, `player`, `user`,
`account`, including forms like `player_name` or `userId`) are
always excluded, and numeric or boolean enums are never inferred.
When enums are inferred, a warning on standard error reports how
many fields copied observed values into the schema (never the
values themselves); review them before sharing the schema. Array elements get an inferred `items` spec only when their structure is consistent across every observed element (mixed element types get none); object elements infer relative `fields`, where `required` means present in every element. Dynamic-key objects (more than 64 children,
or mostly identifier-like keys) collapse to their parent field —
their keys are never copied — but get an inferred `values` spec
when the structure of every observed map value is consistent
(mixed value types get none), and keys containing a dot are
skipped because they cannot appear in a dotted path. Variant values infer as type `variant`, pinning the
constructor name (for example `"variant": "Vector2"`) when every
sample uses the same one and leaving it unnamed when constructors
differ; a field that is a Variant in some samples and a plain value
in others widens to `any`. Samples with errors or
warnings (including a checksum mismatch, unless `--checksum off`) are
rejected with exit code 2, as are mixed formats; the inferred schema
is self-validated against every sample before anything is written,
and the output path must not be an existing file or one of the
samples. Treat the result as a draft: review `required` fields (a
single sample marks everything required) and add ranges from your
game rules.

With `--from-diff OLD NEW` (repeatable for pairs of the same
version step), `init-rules` instead infers draft migration rules
from known-good old/new save pairs of one format. Only structural
changes become operations: a `rename` only under strict rules
(same parent and type category, equal values and a unique match
in one pair, or the same removed/added correspondence in every
pair), added leaves as `set_default` with a null placeholder to
fill in during review (observed values are copied only with the
explicit `--copy-values` opt-in, which warns how many values it
copied), removed paths as `remove`, and a type change as
`coerce` only when coercing the old value reproduces the new
one. Same-type changes are treated as play data and ignored;
`set` and `clamp` are never inferred. Changes under array
indexes, keys containing a dot, and `.tres` ext/sub resource
sections are excluded and counted on standard error, as are
unadopted rename/coerce candidates. The version step is detected
like schema inference (`--version-field` / `--no-version`
override it); reversed versions, mixed steps, dirty samples, and
mixed formats are rejected with exit code 2. The result is
self-validated against every old save and marked `"draft": true`:
`migrate` refuses draft rules with exit code 2 (there is no
bypass flag), so review every operation, fill in placeholders,
and remove the draft field before relying on them. This is a
draft for review, not automatic migration.

### `completion`

Prints a shell completion script for `bash`, `zsh`, or `fish`, for
example `godot-save-doctor completion bash`. For bash, save the output
where bash-completion loads it or source it. For zsh, save it as
`_godot-save-doctor` in a directory on `fpath` before `compinit` runs,
or source it after `compinit`. For fish, save it as
`~/.config/fish/completions/godot-save-doctor.fish`. In bash and zsh,
choice options also complete in equals form (for example
`--format=json`), and numeric or pattern options do not suggest file
names.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No findings at or above the `--fail-on` severity (for `triage`/`report`: at least one `viable` candidate/slot; for `diff`: no differences, or differences with `--exit-zero`; for `cloud-check`: every pair identical with no error findings; for `check --watch`: stopped with Ctrl-C) |
| 1 | Findings at or above the `--fail-on` severity; for `triage`/`report`, no `viable` candidate/slot; for `migrate`, a version mismatch, a migration operation failure (`GSD027`), or a schema-validation abort before writing; for `diff`, differences found or a file that did not parse; for `cloud-check`, any differing or one-sided file, or error findings on either side |
| 2 | Usage or I/O error, including a missing input file |

## What it checks

JSON saves written with Godot 4.4+ `JSON.from_native()` are recognised when the document root is a `{"type": ..., "args": [...]}` wrapper: Dictionary/Array wrappers become objects/arrays, Variant wrappers (for example `Vector2`) are validated for arg count and type and take part in schema `variant` checks and `diff` as Variant values, `s:`-prefixed strings lose the prefix, and non-string dictionary keys appear as their constructor text. Malformed wrappers are `GSD042` errors and objects are never instantiated. Plain JSON that merely has `type`/`args` fields is not rewritten, and `migrate --output` re-encodes the wrapper form.

Godot 4 `FileAccess.store_var` saves are checked structurally with
`check --input-format store-var`: each length-prefixed frame's Variant
packet is decoded (Dictionary/Array become objects/arrays, math and
packed values become Variant values for schema checks, several frames
decode as a list), declared lengths and counts are verified against
the bytes present, nesting is capped at 100 levels, and save values
are never printed (non-string dictionary keys appear as type-only
placeholders). Malformed frames or packets are `GSD043` errors.
Object/Callable/Signal/RID content is reported as `GSD044`
(warning): objects are never instantiated and identities, class
names, and script paths are discarded unread. Godot 3 packets,
`var_to_bytes` packets without the `store_var` length prefix, and
encrypted/compressed wrappers are not read. Other commands do not
accept `store-var` yet.

Findings carry a check code (`GSD001`–`GSD044`, table below; at 0.5.1
the table may still change) and a severity of `error`, `warning`, or
`info`. Categories include:

- Empty files, binary content / NUL bytes, invalid UTF-8, a UTF-8 BOM,
  files over the `--max-file-mb` limit, and unsupported extensions.
- JSON: syntax errors with line and column (including a hint when the
  file looks truncated), duplicate keys, `NaN` / `Infinity` literals,
  and excessive nesting depth.
- ConfigFile (`.cfg`): syntax errors, duplicate sections or keys, and
  invalid Variant literals.
- Text resources (`.tres`): a missing `gd_resource` header, an unexpected
  `format` value, duplicate `ext_resource` ids, duplicate properties,
  and — with `--project-root` — `res://` paths that do not exist.
- Schema violations: missing required fields, wrong types, values
  outside `min`/`max`, strings shorter than `min_length`, values not in
  `enum`, arrays with fewer than `min_items`, unknown top-level keys,
  and a save version that does not match the schema.

Duplicate keys and sections are warnings, and the later value wins
(JSON duplicate keys, ConfigFile duplicate sections/keys, and duplicate
`.tres` properties).

| Code | Severity | Meaning |
| --- | --- | --- |
| `GSD001` | error | empty file |
| `GSD002` | error | binary content / NUL bytes |
| `GSD003` | error | invalid UTF-8 |
| `GSD004` | warning | UTF-8 BOM present |
| `GSD005` | warning / error | file size over the limit (error over 64 MB, parsing refused) |
| `GSD006` | error | unsupported format |
| `GSD007` | error | JSON syntax error |
| `GSD008` | warning | JSON duplicate key |
| `GSD009` | error | NaN / Infinity literal |
| `GSD010` | error | nesting too deep |
| `GSD011` | error / warning | ConfigFile syntax error |
| `GSD012` | warning | duplicate section |
| `GSD013` | warning | duplicate key |
| `GSD014` | error | invalid Variant literal |
| `GSD015` | error / warning | missing or duplicate `.tres` header |
| `GSD016` | warning | unexpected `.tres` format value |
| `GSD017` | error | duplicate resource id |
| `GSD018` | warning / error | `res://` path missing or escaping the project root |
| `GSD019` | warning | duplicate `.tres` property |
| `GSD020` | error | schema: required field missing |
| `GSD021` | error | schema: type mismatch |
| `GSD022` | error | schema: range/length violation |
| `GSD023` | error | schema: enum violation |
| `GSD024` | warning / error | schema: unknown key |
| `GSD025` | error | schema: version mismatch |
| `GSD026` | error | schema: root type mismatch |
| `GSD027` | error | migration operation failed |
| `GSD028` | warning | unknown `.tres` section |
| `GSD029` | warning | load_steps mismatch |
| `GSD030` | warning | malformed uid |
| `GSD031` | error / warning | no `[resource]` section (or duplicate) |
| `GSD032` | warning | ext/sub resource missing id |
| `GSD033` | error | property outside any section, or under a `[gd_resource]`/`[ext_resource]` header (those headings have no property body) |
| `GSD034` | warning | unknown ExtResource/SubResource reference |
| `GSD035` | error | checksum mismatch with sidecar (save may be corrupted, or sidecar stale) |
| `GSD036` | warning | checksum sidecar malformed; not verified |
| `GSD037` | warning | checksum sidecar unreadable or oversized; not verified |
| `GSD038` | info | stale baseline entries that matched no finding; regenerate the baseline |
| `GSD039` | warning | `.tres` format/id style mismatch (e.g. string id or `uid` in `format=2`, integer id in `format=3`) |
| `GSD040` | error | `.res` header malformed (bad magic, truncated, implausible string length, or `RSCC` size arithmetic mismatch) |
| `GSD041` | warning | `.res` header beyond the known range (newer engine/binary format or unknown header flags) |
| `GSD042` | error | malformed `JSON.from_native` wrapper (unknown type, wrong arg count/type, odd Dictionary args) |
| `GSD043` | error | malformed `store_var` frame / Variant packet (truncated, unknown type/flags, count overrunning the frame, duplicate Dictionary key) |
| `GSD044` | warning | `store_var` identity/object content present; not instantiated or inspected, identities not reported |

With `--format json`, the report is a single JSON object:
`{tool, version, command, files: [{path, format, ok,
checksum: {status, sidecars: [{file, algorithm, status}]},
findings: [{code, severity, message, line?, key?}], suppressed: [...],
binary_resource?: {container, header_ok, ...},
store_var?: {frames, root_types, values, packed_elements,
identity_values}}],
summary: {files, errors, warnings, infos, suppressed}}`.

## Schema format

A schema is a JSON file describing the save layout you expect:

```json
{
  "root_type": "object",
  "version": {"path": "version", "expected": 2},
  "fields": {
    "player.name": {"type": "string", "required": true, "min_length": 1},
    "player.hp": {"type": "number", "min": 0, "max": 9999},
    "player.position": {"type": "variant", "variant": "Vector2"},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0,
                  "items": {"type": "object",
                            "fields": {
                              "id": {"type": "string"},
                              "count": {"type": "integer", "min": 1,
                                        "required": false}},
                            "unknown_keys": "warn",
                            "known_keys": ["id", "count"]}},
    "slots": {"type": "object",
              "values": {"type": "object",
                         "fields": {
                           "count": {"type": "integer", "min": 0}}}}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory", "slots"]
}
```

- `root_type` is the expected type of the save's top-level value
  (usually `object`); it takes the same type names listed below.
- Field paths use dot notation. For ConfigFile saves the path is
  `section.key`; for `.tres` saves it is `resource.<property>`.
- Types are `string`, `number`, `integer`, `boolean`, `array`, `object`,
  `null`, `any`, and `variant`. A boolean is not accepted as a number.
  `variant` matches Godot Variant constructor values such as
  `Vector2(12, 34)` in ConfigFile and `.tres` saves, including
  `ExtResource(...)` and `SubResource(...)` references; add
  `"variant": "Vector2"` to require one constructor, or omit the name
  to accept any Variant value. For compatibility, `object` also still
  accepts Variant values, as it did before the `variant` type existed.
- `version` names the field holding the save-format version. Use
  `expected` for one exact value, or `min`/`max` to accept a version
  range; a value outside is reported.
- Each entry in `fields` is required by default (`required` defaults to
  `true`); set `"required": false` for optional fields.
- Field constraints: numbers take `min`/`max`; strings take
  `min_length`/`max_length` and `pattern` (a regular expression the
  value must match); arrays take `min_items`/`max_items`; any field
  may take `enum`. A `pattern` is capped at 512 characters with
  repeat bounds up to 10000, and shapes prone to catastrophic
  backtracking (nested quantifiers such as `(a+)+`, ambiguous
  quantified alternation such as `(a|aa)+`) are refused as a
  schema usage error (exit code 2) instead of being executed.
  A string longer than 10000 characters is not matched against
  `pattern` (to bound matching time); instead it is reported as
  a `GSD022` error stating the pattern was not checked, so an
  over-long value cannot silently bypass the constraint.
- `unknown_keys` accepts `"warn"` (warning), `"error"`, or `"ignore"`
  (the default when omitted). Together with `known_keys` it reports
  top-level keys that are not in the known list.
- An `array` field may take an `items` sub-spec that is checked
  against every element; it takes the same types and constraints
  as a field. Object elements take relative `fields` (each with
  its own `required`, default `true`) plus `unknown_keys` /
  `known_keys` with the same meaning as at the top level, and
  nested arrays nest `items` again. A schema whose `root_type` is
  `array` may take a top-level `items` for the root elements.
  Violations use element paths such as `inventory[2].id`.
  `items` requires type `array` and `fields` requires type
  `object`; anything else, and nesting deeper than 32 levels, is
  a schema usage error (exit code 2).
- An `object` field may take a `values` sub-spec that is checked
  against every value of a dynamic-key map, with the same types
  and constraints as a field: scalar constraints, object `fields`,
  and nested `items`/`values` all recurse. A schema whose
  `root_type` is `object` may take a top-level `values` for the
  root map. Violations use map paths such as `slots.alpha.count`
  (keys a dot path cannot hold are quoted: `slots["a.b"].count`),
  findings from one map are capped at 1000 with an omission note,
  and values themselves are never printed. The version entry
  inside a map is exempt from its `values` spec. `values`
  requires type `object`; anything else, and nesting deeper than
  32 levels, is a schema usage error (exit code 2).

Run `godot-save-doctor init-schema` for a starting template.
A worked `items`/`values` example ships in the repository:
`example/schema_items_values.json` checks `example/save_slots.json`
(inventory array elements and a dynamic-key slots map).

## Migration rules format

A rules file describes one version step:

```json
{
  "from_version": 1,
  "to_version": 2,
  "version_path": "version",
  "operations": [
    {"op": "rename", "from": "gold", "to": "coins"},
    {"op": "set_default", "path": "settings.volume", "value": 0.8},
    {"op": "set", "path": "mode", "value": "story"},
    {"op": "remove", "path": "legacy_flag"},
    {"op": "clamp", "path": "player.hp", "min": 0, "max": 9999},
    {"op": "coerce", "path": "level", "to": "integer"}
  ]
}
```

Operations: `rename` (move a value to a new key path), `set_default`
(set only when absent), `set` (set unconditionally), `remove`, `clamp`
(limit a number to `min`/`max`), and `coerce` (convert a value's type;
`to` is one of `integer`, `number`, `string`, or `boolean`). Paths use
the same dot notation as schemas. Run
`godot-save-doctor init-rules` for a starting template. Rules
marked `"draft": true` (inferred drafts) are refused by `migrate`
until they are reviewed and the field is removed.
`example/rules_draft.json` is such an inferred draft, generated
from `example/save_v1.json` and `example/save_v2.json`.

Example — preview first, then write to a new file:

```bash
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json --output save-v2.json
godot-save-doctor check save-v2.json --schema schema-v2.json
```

## CI example (GitHub Actions)

```yaml
- name: Check fixture saves
  run: |
    python3 godot_save_doctor.py check example/save_v2.json \
      --schema example/schema.json --format json
```

The exit code fails the job when findings reach the `--fail-on`
severity, which makes `check` usable as a regression gate for save
fixtures and migration rules.

### GitHub Action (`action.yml`)

The repository root also ships a composite GitHub Action that runs
`check --format github` for you:

```yaml
- uses: sik8h/godot-save-doctor@main
  with:
    paths: saves/ example/save_v2.json
    schema: example/schema.json
```

| Input | Meaning |
| --- | --- |
| `paths` | Required. Save file and/or directory paths to check, separated by whitespace; directories are scanned recursively. Glob patterns are not expanded, and paths containing spaces are not supported here |
| `schema` | Optional path to a schema JSON file |
| `fail-on` | Optional: `error`, `warning`, or `never`. Leave empty to use the config file value, or the tool default (`error`) |
| `baseline` | Optional path to a baseline JSON file; recorded findings are suppressed and counted in the summary |
| `config` | Optional path to a config JSON file; the inputs above take precedence over its values |

Inputs are passed through environment variables, never interpolated
into the shell script, and `paths` entries are handed to the tool
after a `--` separator, so a path that looks like an option (for
example `--fail-on`) is treated as a file path and cannot weaken
the check or write files. Even so, do not feed untrusted text
(such as a pull-request title) into these inputs.

### pre-commit

A pre-commit hook is also provided:

```yaml
- repo: https://github.com/sik8h/godot-save-doctor
  rev: main
  hooks:
    - id: godot-save-doctor
      args: [--schema, schema.json, --fail-on, warning]
      files: ^saves/
```

Extra `check` options go in `args`. By default the hook matches
every `.json`, `.cfg`, and `.tres` file (including backup
suffixes, case-insensitively), so narrow it with `files:` to your
save fixtures; unrelated JSON such as a commented tsconfig would
otherwise be reported as corrupt. Note the trade-off: because
`args` must stay usable, the hook cannot put a `--` separator
before the filenames pre-commit appends, so a committed file
whose name looks like an option (for example
`--config=evil.json`) would be parsed as an option. Do not run
this hook on untrusted filenames; use the GitHub Action above
(which does use `--`) for pull-request content.

## Limitations

- Text formats (JSON, ConfigFile `.cfg`, `.tres`), plus Godot 4
  `store_var` frames in `check` only. Other binary saves (`.res`,
  Godot 3 binary Variant packets, encrypted/compressed saves) are
  reported as unsupported; they are not parsed or converted. For an
  explicitly named `.res`, only the bounded header diagnostics
  above run; a sound header does not mean the body is intact.
- `triage` ranks candidates; it does not repair a corrupted file or
  merge data from several files.
- Schema and rules files describe your game's save layout.
  `init-schema --from` can infer a draft schema from known-good
  sample saves (review it before use), and `init-rules --from-diff` can infer draft migration rules
  from old/new pairs (marked `"draft": true` and refused by
  `migrate` until reviewed).
- A file that passes every check can still be semantically wrong for
  your game (for example, a valid number in an impossible game state).
  The schema narrows this risk but does not remove it.
- On Windows, paths longer than the classic 260-character limit
  may fail to open unless long-path support is enabled for Python;
  shorten the path or enable long paths if a deep save folder
  reports a usage error. Migration output always uses LF line
  endings, even when the original `.tres` (or JSON/ConfigFile)
  used CRLF.
- Not yet verified on a real Windows machine.

## License

MIT. See [LICENSE](https://github.com/sik8h/godot-save-doctor/blob/main/LICENSE).
