<!--
Thanks for contributing to godot-save-doctor.

Privacy first: never include an original save file, real save values,
tokens, or other private data in this pull request, its tests, or its
fixtures. Use fake values of the same type.
-->

## Summary

<!-- What does this change, and why? Link the issue if there is one. -->

## Type of change

- [ ] Bug fix (wrong finding, crash, incorrect exit code)
- [ ] New check or finding code
- [ ] Migration rule or preview change
- [ ] Triage scoring or verdict change
- [ ] Documentation only
- [ ] Tests only

## Safety invariants

Confirm each item still holds after your change:

- [ ] No command modifies the original save file. `migrate --output`
      still refuses the original path, even with `--force`.
- [ ] Reports print key paths only, never save values. The only
      exceptions are explicit opt-ins: values from the user's own
      rules file in a migration preview, `diff --show-values`, and
      `init-rules --copy-values` — none enabled by config or default.
- [ ] Binary or unsupported input is reported as a finding, not a crash
      or traceback. `.res` gets header diagnostics only
      (`GSD006`/`GSD040`/`GSD041`); the body is never parsed.
- [ ] Nothing here claims automatic repair. `triage` ranks candidates
      with reasons; the decision stays with the user.
- [ ] No original save files, real values, or secrets in code, tests,
      fixtures, or this description.

## Verification

<!-- Paste the exact commands and their results. -->

- [ ] `python3 -m unittest discover -s tests -v` passes
      (`python -m unittest discover -s tests -v` on Windows)
      (state the test count: ___ tests)
- [ ] New behavior has a test that fails without this change
- [ ] Example files under `example/` still behave as documented

## Documentation

- [ ] README.md updated, and the other four languages
      (README.ko.md, README.ja.md, README.zh-CN.md, README.es.md)
      updated to match — or the mismatch is called out below
- [ ] CHANGELOG.md entry added under the unreleased section
- [ ] Finding codes, exit codes, and JSON output shape are unchanged,
      or the change is described below

## Notes for the reviewer

<!-- Anything intentionally left out, known limitations, or follow-ups. -->
