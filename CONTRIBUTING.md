# Contributing

Thanks for your interest in godot-save-doctor.

## Ground rules

- Python 3.9 or newer, standard library only. Please do not add
  third-party dependencies.
- The original save file is sacred: no command may modify it. `migrate`
  writes only to a new `--output` file, and writing over the original
  stays refused even with `--force`.
- Never print save values. Reports contain file paths, check codes, line
  numbers, and key paths only. The only exceptions are explicit opt-ins:
  a migration preview showing values from the user's own rules file,
  `diff --show-values`, and `init-rules --copy-values`. None of these
  may be enabled by a config file or become a default.
- Do not oversell recovery. `triage` ranks candidates and explains why;
  it does not repair, merge, or restore files, and documentation must
  not claim otherwise.
- Text formats only (JSON, ConfigFile `.cfg`, `.tres`). Binary `.res`
  files get bounded header diagnostics only (`GSD006`/`GSD040`/`GSD041`,
  `binary_resource` metadata); the body is never parsed. Other binary
  formats are reported as unsupported. Parsing a binary body needs an
  issue first, with sample files and a parsing plan.
- Keep the five READMEs (`README.md`, `README.ko.md`, `README.ja.md`,
  `README.zh-CN.md`, `README.es.md`) in sync: same structure, same
  facts, same numbers. If you cannot translate a change into every
  language, say so in the pull request instead of leaving silent drift.

## Making a change

1. Open an issue first for new checks, so the check's severity (error
   vs. warning) and false-positive risk can be discussed.
2. Add or update tests for the behavior you change, and make sure the
   full test suite passes. Include a corrupted or edge-case save fixture
   for parser changes; never commit a real player's save file.
3. Update `CHANGELOG.md` under an "Unreleased" heading, following the
   Keep a Changelog format already in the file.
4. Keep pull requests focused: one check or one fix per pull request is
   easier to review than a bundle.

## Reporting false positives

A check that fires on a legitimate save file is a bug. When reporting
one, please include the finding output, the save format (JSON, `.cfg`,
or `.tres`), and a minimal synthetic file that reproduces it. Never
paste a real player's save contents, tokens, or personal data into an
issue; the tool's reports are designed so you do not have to.

## License

By contributing, you agree that your contributions will be licensed under
the MIT License that covers this project. See [LICENSE](LICENSE).
