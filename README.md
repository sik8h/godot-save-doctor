# godot-save-doctor

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md)

An offline CLI that inspects Godot save files: it checks them against a
schema, previews rule-based migrations, and ranks recovery candidates when
several save or backup files exist. It is meant for CI, customer support,
and debugging a player's save file without running the game.

This is an unofficial tool. It is not affiliated with or endorsed by the
Godot project.

## What it does not do

- **It does not automatically recover or repair saves.** `triage` only
  ranks candidate files and explains why; choosing and restoring a file
  is still your decision.
- **It never modifies the original file.** `check` and `triage` are
  read-only. `migrate` prints a preview by default and writes only to a
  new file you name with `--output`; writing over the original is refused
  even with `--force`.
- **It never prints save values.** Reports contain file paths, check
  codes, line numbers, and key paths only, so a report can be shared
  without leaking player data. (In a migration preview, values that come
  from your own rules file may be shown; values from the save file are
  not.)
- **Binary formats are not supported.** Only text formats are read:
  JSON, ConfigFile (`.cfg`), and text resources (`.tres`). Binary files
  such as `.res` are reported as unsupported instead of crashing.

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
godot-save-doctor migrate <file> --rules FILE [--output FILE] [--force] [--format text|json]
godot-save-doctor triage <path...> [--schema FILE] [--format text|json]
godot-save-doctor init-schema [path]
godot-save-doctor init-rules [path]
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

Checks one or more save files for corruption and, with `--schema`, for
schema violations.

| Option | Meaning |
| --- | --- |
| `--schema FILE` | Validate against a schema JSON file (see below) |
| `--input-format auto\|json\|config\|tres` | Input format; `auto` (default) decides from the file extension after stripping a backup suffix (`.bak`, `.old`, `.tmp`, `.corrupt.bak`), so `save.json.bak` is read as JSON |
| `--format text\|json` | Output format (default `text`) |
| `--fail-on error\|warning\|never` | Lowest severity that makes the exit code 1 (default `error`) |
| `--max-file-mb N` | Flag files larger than `N` MB (default `16`; over the limit is a warning and parsing continues, but files over 64 MB are an error and are not parsed) |
| `--project-root DIR` | For `.tres` files, verify that `res://` paths in `ext_resource` entries exist under `DIR` |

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

### `init-schema` and `init-rules`

Print a schema or migration-rules template to standard output, or write
it to the given path. Writing refuses to overwrite an existing file.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No findings at or above the `--fail-on` severity (for `triage`: at least one `viable` candidate) |
| 1 | Findings at or above the `--fail-on` severity; for `triage`, no `viable` candidate; for `migrate`, a version mismatch |
| 2 | Usage or I/O error, including a missing input file |

## What it checks

Findings carry a check code (`GSD001`–`GSD034`, table below; at 0.1.0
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
| `GSD033` | error | property outside any section |
| `GSD034` | warning | unknown ExtResource/SubResource reference |

With `--format json`, the report is a single JSON object:
`{tool, version, command, files: [{path, format, ok, findings: [{code,
severity, message, line?, key?}]}], summary: {files, errors, warnings,
infos}}`.

## Schema format

A schema is a JSON file describing the save layout you expect:

```json
{
  "root_type": "object",
  "version": {"path": "version", "expected": 2},
  "fields": {
    "player.name": {"type": "string", "required": true, "min_length": 1},
    "player.hp": {"type": "number", "min": 0, "max": 9999},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory"]
}
```

- `root_type` is the expected type of the save's top-level value
  (usually `object`); it takes the same type names listed below.
- Field paths use dot notation. For ConfigFile saves the path is
  `section.key`; for `.tres` saves it is `resource.<property>`.
- Types are `string`, `number`, `integer`, `boolean`, `array`, `object`,
  `null`, and `any`. A boolean is not accepted as a number.
- `version` names the field holding the save-format version and the
  value you expect; a mismatch is reported.
- Each entry in `fields` is required by default (`required` defaults to
  `true`); set `"required": false` for optional fields.
- `unknown_keys` accepts `"warn"` (warning), `"error"`, or `"ignore"`
  (the default when omitted). Together with `known_keys` it reports
  top-level keys that are not in the known list.

Run `godot-save-doctor init-schema` for a starting template.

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
`godot-save-doctor init-rules` for a starting template.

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

## Limitations

- Text formats only (JSON, ConfigFile `.cfg`, `.tres`). Binary saves
  (`.res`, Godot's binary Variant serialization, encrypted saves) are
  reported as unsupported; they are not parsed or converted.
- `triage` ranks candidates; it does not repair a corrupted file or
  merge data from several files.
- Schema and rules files describe your game's save layout; the tool
  cannot infer them from a save file.
- A file that passes every check can still be semantically wrong for
  your game (for example, a valid number in an impossible game state).
  The schema narrows this risk but does not remove it.
- Not yet verified on a real Windows machine.

## License

MIT. See [LICENSE](LICENSE).
