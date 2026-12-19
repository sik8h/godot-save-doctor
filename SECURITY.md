# Security Policy

## Supported versions

Only the latest release receives security fixes. There are no
backports to older versions; please upgrade before reporting.

| Version | Supported |
|---|---|
| Latest release (currently 0.4.x) | Yes |
| Older releases | No |

## Reporting a vulnerability

Please report security issues privately through GitHub:
open the repository's **Security** tab and choose
**Report a vulnerability** (private vulnerability reporting).
Do not open a public issue for a suspected vulnerability.

There is no email contact for security reports; the GitHub
private reporting route is the only channel.

## What to include

- The tool version (`godot-save-doctor --version`), Python
  version, and operating system.
- The exact command line and the finding output, including the
  exit code.
- A minimal synthetic input that reproduces the problem, with
  every value replaced by a fake of the same type.

**Never attach an original save file or real save values.**
This tool is built on the principle that reports contain file
paths, check codes, line numbers, and key paths only — never
save values — so a report should never need real player data.
The only value-printing paths are explicit opt-ins
(`diff --show-values`, `init-rules --copy-values`, and
rules-file values in a migration preview); if you found a way
to make values print without one of those opt-ins, that is
exactly the kind of issue to report here.

Issues especially in scope:

- Save values, checksum digests, or `.res` header identifiers
  (UID, script class, paths) appearing in output without an
  explicit opt-in.
- Any command modifying the original save file, or writing
  outside the file the user named.
- Config files enabling write actions or value printing.
- Hangs or excessive memory use on crafted input (for example
  schema `pattern` values, deeply nested files, or oversized
  `.res` headers).
- Terminal or markup injection through file names, keys, or
  messages in text, HTML, or GitHub annotation output.

## Response

Reports are handled on a best-effort basis by a single
maintainer. A fix, when one is needed, ships in the next
release; the changelog entry will describe the issue class
without reproducing private report contents.
