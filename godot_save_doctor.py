#!/usr/bin/env python3
"""godot-save-doctor: offline checks for Godot save files.

Checks JSON, ConfigFile (.cfg) and text resource (.tres) save files,
previews rule-based migrations, ranks recovery candidates (triage),
diffs two saves by key path, and diagnoses local-vs-cloud folder
conflicts (cloud-check) without syncing anything.  No command ever modifies the
original file, and save values are never printed in reports (only key
paths; ``diff --show-values`` is the one explicit opt-in).  Binary
formats (.res etc.) are reported as unsupported instead of being
parsed.

Finding codes:
  GSD001 empty file            GSD018 res:// path missing (project root)
  GSD002 binary content / NUL  GSD019 .tres property duplicated
  GSD003 invalid UTF-8         GSD020 schema: required field missing
  GSD004 UTF-8 BOM             GSD021 schema: type mismatch
  GSD005 file size over limit  GSD022 schema: range/length violation
  GSD006 unsupported format    GSD023 schema: enum violation
  GSD007 JSON syntax error     GSD024 schema: unknown key
  GSD008 JSON duplicate key    GSD025 schema: version mismatch
  GSD009 NaN / Infinity        GSD026 schema: root type mismatch
  GSD010 nesting too deep      GSD027 migration operation failed
  GSD011 ConfigFile syntax     GSD028 unknown .tres section
  GSD012 duplicate section     GSD029 load_steps mismatch
  GSD013 duplicate key         GSD030 malformed uid
  GSD014 Variant literal error GSD031 .tres has no [resource] section
  GSD015 .tres header missing  GSD032 ext/sub resource missing id
  GSD016 .tres format value    GSD033 property outside any section
  GSD017 duplicate resource id GSD034 unknown Ext/SubResource reference
  GSD035 checksum mismatch     GSD036 checksum sidecar malformed
  GSD037 checksum sidecar unreadable / oversized
  GSD038 stale baseline entries
  GSD039 .tres format/id style mismatch
  GSD040 .res header malformed
  GSD041 .res header beyond known range
  GSD042 malformed JSON.from_native wrapper
  GSD043 malformed store_var frame / Variant packet
  GSD044 store_var identity/object content not inspected
"""

from __future__ import annotations

import argparse
from array import array
import difflib
import copy
import datetime
import fnmatch
import hashlib
import html
from itertools import accumulate
import json
import math
import os
import re
import signal
import stat
import struct
import sys
import tempfile
import time
from urllib.parse import quote

__version__ = "0.5.1"
TOOL = "godot-save-doctor"

MAX_DEPTH = 100
HARD_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_MB = 16.0
BACKUP_SUFFIXES = (".corrupt.bak", ".bak", ".old", ".tmp")
EXT_FORMATS = {".json": "json", ".cfg": "config", ".tres": "tres"}
SEVERITY_RANK = {"info": 0, "warning": 1, "error": 2}
CHECKSUM_ALGOS = (("sha256", 64), ("md5", 32))
SIDECAR_MAX_BYTES = 64 * 1024
# Binary .res header diagnostics (explicitly named files only; the
# body is never parsed or decompressed).  Only a bounded head and
# the trailing magic are read, plus the RSCC block-size table in
# chunks when it extends past the head, so memory stays bounded
# regardless of the declared lengths.
RES_HEADER_MAX_BYTES = 64 * 1024
RES_STRING_MAX_BYTES = 4096
RES_KNOWN_BINARY_FORMAT_MAX = 6
RES_KNOWN_ENGINE_MAJOR_MAX = 4
RES_COMPRESSION_MODES = ("FastLZ", "Deflate", "Zstd", "Gzip", "Brotli")
# FileAccess.store_var (Godot 4) structural decoding, check only and
# only when explicitly selected with --input-format store-var: the
# format has no magic or version, so it is never auto-detected and
# directory scans never discover it.  Declared lengths/counts are
# checked against the bytes actually present before any allocation
# proportional to them, nesting is capped like JSON, and the total
# decoded value count is budgeted so a small file cannot expand
# into unbounded Python objects (packed numeric arrays stay in
# compact array/bytes form).  Object/Callable/Signal/RID identities
# and class/script names are discarded, never reported.
STORE_VAR_MAX_VALUES = 2000000
# Triage tie-break rank for checksum status (lower is better).
CHECKSUM_RANK = {"match": 0, "absent": 1, "off": 1, "malformed": 2,
                 "unreadable": 2, "mismatch": 3}
# Directory scanning (check/triage/report positional directories).
SCAN_SKIP_DIRS = frozenset((".godot", ".git", ".hg", ".svn"))
MAX_SCAN_DEPTH = 64
DEFAULT_MAX_FILES = {"check": 10000, "triage": 1000, "report": 100,
                     "cloud-check": 1000, "migrate-batch": 1000}
DEFAULT_MAX_TOTAL_MB = 512.0
DEFAULT_TRIAGE_TOP = 50
# Schema inference (init-schema --from): structure only by default,
# never ranges or lengths, so observed save values are not copied.
# String enums are inferred only with the explicit --infer-enums
# opt-in and only under the tight limits below.
INFER_MAX_SAMPLES = 100
INFER_ENUM_MIN_SAMPLES = 3
INFER_ENUM_MIN_VALUES = 2
INFER_ENUM_MAX_VALUES = 8
INFER_ENUM_VALUE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
# Last path segments naming identity/secret-ish data never get an
# inferred enum, even with --infer-enums: a repeated player name or
# token is not a closed value set.  Matched per name token, so
# player_name, userId, and account-id all count.
INFER_ENUM_EXCLUDED_SEGMENTS = frozenset((
    "name", "id", "token", "secret", "password", "email", "path",
    "url", "locale", "language", "player", "user", "account",
    "username", "userid", "playername", "accountid"))
INFER_MAX_TOTAL_BYTES = 64 * 1024 * 1024
INFER_MAX_FIELDS = 2000
INFER_DYNAMIC_CHILD_LIMIT = 64
# Array-element observations during inference are budgeted across
# all samples; over-budget arrays simply get no inferred "items"
# spec instead of unbounded work on element-heavy saves.  Map
# values held for a possible inferred "values" spec (dynamic-key
# objects only) are budgeted the same way; over-budget maps get
# no inferred "values" spec.  Only references are held, and the
# map keys themselves are never copied into the schema.
INFER_MAX_ITEM_OBSERVATIONS = 200000
INFER_MAX_VALUE_OBSERVATIONS = 200000
# Schema "items"/"values"/"fields" sub-specs nest recursively;
# cap the nesting so a hostile schema cannot exhaust the stack,
# and cap findings from one array's items or one map's values so
# a huge corrupt container cannot flood the report (the exit
# code is unaffected).
SCHEMA_MAX_SPEC_DEPTH = 32
SCHEMA_MAX_ITEM_FINDINGS = 1000
SCHEMA_MAX_VALUE_FINDINGS = 1000
# Diff array comparison.  Sequence mode is opt-in; the product cap
# bounds one SequenceMatcher run and the work budget bounds all of
# them in a single diff, so many medium arrays cannot add up to an
# unbounded comparison.  Over-cap arrays fall back to index mode.
DIFF_ARRAY_MODES = ("index", "sequence")
DIFF_SEQUENCE_MAX_ELEMENTS = 100000
DIFF_SEQUENCE_MAX_PRODUCT = 1000000
DIFF_SEQUENCE_WORK_BUDGET = 4000000
DIFF_FINGERPRINT_CACHE_LIMIT = 200000
# Schema "pattern" safety: patterns come from a schema file and run
# against save-controlled strings, so length and repeat bounds are
# capped and shapes known for catastrophic backtracking (nested
# quantifiers, ambiguous quantified alternation, long runs of
# overlapping variable-length segments) are refused as a schema
# usage error instead of being executed.
SCHEMA_PATTERN_MAX_LENGTH = 512
SCHEMA_PATTERN_MAX_VALUE_LENGTH = 10000
SCHEMA_PATTERN_MAX_REPEAT = 10000

INFER_VERSION_CANDIDATES = {
    "json": ("version", "save_version", "schema_version",
             "format_version", "meta.version", "metadata.version",
             "header.version"),
    "config": ("meta.version", "metadata.version", "header.version",
               "save.version"),
    "tres": ("resource.version", "resource.save_version",
             "resource.schema_version", "resource.format_version"),
}

RULE_DESCRIPTIONS = {
    "GSD001": "empty file",
    "GSD002": "binary content / NUL",
    "GSD003": "invalid UTF-8",
    "GSD004": "UTF-8 BOM",
    "GSD005": "file size over limit",
    "GSD006": "unsupported format",
    "GSD007": "JSON syntax error",
    "GSD008": "JSON duplicate key",
    "GSD009": "NaN / Infinity",
    "GSD010": "nesting too deep",
    "GSD011": "ConfigFile syntax",
    "GSD012": "duplicate section",
    "GSD013": "duplicate key",
    "GSD014": "Variant literal error",
    "GSD015": ".tres header missing",
    "GSD016": ".tres format value",
    "GSD017": "duplicate resource id",
    "GSD018": "res:// path missing (project root)",
    "GSD019": ".tres property duplicated",
    "GSD020": "schema: required field missing",
    "GSD021": "schema: type mismatch",
    "GSD022": "schema: range/length violation",
    "GSD023": "schema: enum violation",
    "GSD024": "schema: unknown key",
    "GSD025": "schema: version mismatch",
    "GSD026": "schema: root type mismatch",
    "GSD027": "migration operation failed",
    "GSD028": "unknown .tres section",
    "GSD029": "load_steps mismatch",
    "GSD030": "malformed uid",
    "GSD031": ".tres has no [resource] section",
    "GSD032": "ext/sub resource missing id",
    "GSD033": "property outside any section or under a "
              "[gd_resource]/[ext_resource] header",
    "GSD034": "unknown Ext/SubResource reference",
    "GSD035": "checksum mismatch",
    "GSD036": "checksum sidecar malformed",
    "GSD037": "checksum sidecar unreadable / oversized",
    "GSD038": "stale baseline entries",
    "GSD039": ".tres format/id style mismatch",
    "GSD040": ".res header malformed",
    "GSD041": ".res header beyond known range",
    "GSD042": "malformed JSON.from_native wrapper",
    "GSD043": "malformed store_var frame / Variant packet",
    "GSD044": "store_var identity/object content not inspected",
}


class UsageError(Exception):
    """Usage or I/O problem; exit code 2."""


class VariantValue:
    """A Godot Variant constructor value such as Vector2(1, 2)."""

    __slots__ = ("name", "args")

    def __init__(self, name, args):
        self.name = name
        self.args = args

    def __repr__(self):
        return "VariantValue(%r, %r)" % (self.name, self.args)


def finding(code, severity, message, line=None, key=None):
    item = {"code": code, "severity": severity, "message": message}
    if line is not None:
        item["line"] = line
    if key is not None:
        item["key"] = key
    return item


_TEXT_SAFE_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t",
                      "\x1b": "\\x1b"}


def _text_safe(value, keep_crlf=False):
    """Escape control characters for plain-text output.

    Paths, key names, and messages can carry save- or
    filesystem-controlled text; printed raw, an ESC or newline in a
    key could repaint the terminal or forge extra report lines
    (e.g. a fake "summary:" line).  Text output therefore shows
    C0/C1 controls, DEL, bidi overrides, line/paragraph separators,
    and lone surrogates as visible escapes.  HTML and GitHub
    annotation output apply the same visible escaping (on top of
    their own markup/workflow-command escaping) so a raw ESC or
    bidi override cannot reach a CI log terminal or visually
    disguise text in a rendered report; JSON and SARIF keep the
    exact strings inside JSON string escaping.  ``keep_crlf``
    leaves CR/LF raw for callers that percent-encode them next
    (GitHub workflow commands).
    """
    text = str(value)
    out = []
    for ch in text:
        code = ord(ch)
        if keep_crlf and ch in ("\r", "\n"):
            out.append(ch)
        elif ch in _TEXT_SAFE_ESCAPES:
            out.append(_TEXT_SAFE_ESCAPES[ch])
        elif code < 0x20 or 0x7F <= code <= 0x9F \
                or 0x202A <= code <= 0x202E \
                or 0x2066 <= code <= 0x2069 \
                or code in (0x2028, 0x2029) \
                or 0xD800 <= code <= 0xDFFF:
            out.append("\\x%02x" % code if code <= 0xFF
                       else "\\u%04x" % code)
        else:
            out.append(ch)
    return "".join(out)


def _stripped_basename(path):
    """Lowercased basename with backup suffixes stripped repeatedly."""
    name = os.path.basename(path).lower()
    changed = True
    while changed:
        changed = False
        for suffix in BACKUP_SUFFIXES:
            if name.endswith(suffix) and len(name) > len(suffix):
                name = name[: -len(suffix)]
                changed = True
                break
    return name


def detect_format(path, input_format="auto"):
    if input_format != "auto":
        return input_format
    name = _stripped_basename(path)
    return EXT_FORMATS.get(os.path.splitext(name)[1], "unknown")


def _is_res_name(path):
    return _stripped_basename(path).endswith(".res")


def is_tmp_name(path):
    return os.path.basename(path).lower().endswith(".tmp")


# ---------------------------------------------------------------------------
# Directory scanning (check / triage)
#
# A positional directory is scanned recursively for supported save
# files; no --recursive flag is needed.  Expansion and validation of
# every input happen before any file is parsed, so a missing path, an
# unreadable sub-directory, an empty scan, or a limit breach aborts
# with exit code 2 instead of producing a partial report.  Discovered
# unsupported files are silently skipped (an explicitly named file
# still gets GSD006).  Hidden entries, .godot/.git/.hg/.svn, symlinks
# below the root, and non-regular files are skipped by default.
# ---------------------------------------------------------------------------

def _is_supported_candidate(name, input_format="auto"):
    fmt = detect_format(name)
    if fmt == "unknown":
        return False
    return input_format == "auto" or fmt == input_format


def _matches_exclude(rel_posix, patterns):
    """Match a root-relative POSIX path against --exclude globs.

    A pattern without a slash matches the basename at any depth; a
    pattern with a slash matches the relative path.  A trailing
    "/**" or "/*" also matches the directory itself, so the whole
    subtree is pruned.  Negation patterns are not supported.
    """
    basename = rel_posix.rsplit("/", 1)[-1]
    for pattern in patterns:
        pat = pattern.replace("\\", "/")
        if "/" not in pat:
            if fnmatch.fnmatchcase(basename, pat):
                return True
            continue
        if fnmatch.fnmatchcase(rel_posix, pat):
            return True
        for suffix in ("/**", "/*"):
            if pat.endswith(suffix) and fnmatch.fnmatchcase(
                    rel_posix, pat[: -len(suffix)]):
                return True
    return False


def _entry_is_link(entry):
    """True for symlinks and Windows reparse points (junctions)."""
    try:
        if entry.is_symlink():
            return True
    except OSError:
        return False
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _entry_is_hidden(entry):
    """True for dot names and Windows FILE_ATTRIBUTE_HIDDEN entries."""
    if entry.name.startswith("."):
        return True
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attrs & 0x2)  # FILE_ATTRIBUTE_HIDDEN


def _scan_directory(root, input_format, exclude, include_hidden):
    """Recursively collect supported candidates under one root.

    Returns (candidates, skipped_symlinks) where candidates is a
    deterministically sorted list of display paths (the root's given
    form is preserved).  Raises UsageError on unreadable directories,
    excessive depth, or directory cycles.
    """
    found = []  # (relative parts tuple, display path)
    skipped_symlinks = 0
    try:
        root_real = os.path.realpath(root)
    except OSError:
        root_real = root
    # Stack items: (display path, relative POSIX path, depth, ancestors)
    stack = [(root, "", 0, (root_real,))]
    while stack:
        display, rel, depth, ancestors = stack.pop()
        try:
            with os.scandir(display) as iterator:
                entries = list(iterator)
        except OSError as exc:
            raise UsageError("cannot read directory %s: %s"
                             % (display, exc.strerror or exc))
        entries.sort(key=lambda e: (e.name.casefold(), e.name))
        subdirs = []
        for entry in entries:
            name = entry.name
            child_rel = name if not rel else rel + "/" + name
            child_display = os.path.join(display, name)
            if not include_hidden and _entry_is_hidden(entry):
                continue
            if _matches_exclude(child_rel, exclude):
                continue
            if _entry_is_link(entry):
                skipped_symlinks += 1
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError as exc:
                raise UsageError("cannot access %s: %s"
                                 % (child_display, exc.strerror or exc))
            if is_dir:
                if name.casefold() in SCAN_SKIP_DIRS:
                    continue
                child_depth = depth + 1
                if child_depth > MAX_SCAN_DEPTH:
                    raise UsageError(
                        "directory nesting deeper than %d levels under "
                        "%s; scan a sub-directory instead"
                        % (MAX_SCAN_DEPTH, root))
                real = os.path.realpath(child_display)
                if real in ancestors:
                    raise UsageError(
                        "directory cycle detected at %s; refusing to "
                        "scan" % child_display)
                subdirs.append((child_display, child_rel, child_depth,
                                ancestors + (real,)))
            elif is_file:
                if _is_supported_candidate(name, input_format):
                    found.append((tuple(child_rel.split("/")),
                                  child_display))
            # Non-regular files (FIFO, socket, device) are skipped.
        # Push reversed so traversal order stays deterministic.
        stack.extend(reversed(subdirs))
    found.sort(key=lambda item: tuple(
        (part.casefold(), part) for part in item[0]))
    return [display for _parts, display in found], skipped_symlinks


def expand_input_paths(paths, command, input_format="auto", exclude=(),
                       include_hidden=False, max_files=None,
                       max_total_mb=DEFAULT_MAX_TOTAL_MB,
                       protected_paths=()):
    """Expand positional files/directories into the final file list.

    Files and directories may be mixed; positional order is kept and
    discovered files are inserted at their directory's position.
    Schema/config/baseline files found inside a scanned directory are
    auto-excluded (an explicitly named file is kept).  When any
    directory is present the list is de-duplicated by real path,
    keeping the first occurrence; explicit-only input keeps the
    historical behaviour (duplicates kept).  File-count and
    discovered-total-size limits abort before parsing.

    Returns a dict with paths, has_directory, and scan statistics.
    """
    for pattern in exclude:
        if not pattern or pattern.startswith("!"):
            raise UsageError(
                "invalid --exclude pattern %r (negation patterns are "
                "not supported)" % (pattern,))
    protected_real = set()
    protected_inodes = set()
    for protected in protected_paths:
        if not protected:
            continue
        protected_real.add(os.path.normcase(os.path.realpath(protected)))
        try:
            st = os.stat(protected)
        except OSError:
            continue
        protected_inodes.add((st.st_dev, st.st_ino))

    expanded = []  # (display path, discovered?)
    has_directory = False
    directories_scanned = 0
    skipped_symlinks = 0
    discovered_sizes = {}
    for path in paths:
        try:
            st = os.stat(path)
        except OSError as exc:
            raise UsageError("cannot access %s: %s"
                             % (path, exc.strerror or exc))
        if stat.S_ISDIR(st.st_mode):
            has_directory = True
            directories_scanned += 1
            candidates, skipped = _scan_directory(
                path, input_format, exclude, include_hidden)
            skipped_symlinks += skipped
            kept = 0
            for candidate in candidates:
                try:
                    cst = os.stat(candidate)
                except OSError as exc:
                    raise UsageError("cannot access %s: %s"
                                     % (candidate, exc.strerror or exc))
                real = os.path.normcase(os.path.realpath(candidate))
                if real in protected_real or \
                        (cst.st_dev, cst.st_ino) in protected_inodes:
                    continue
                expanded.append((candidate, True))
                discovered_sizes[candidate] = cst.st_size
                kept += 1
            if kept == 0:
                raise UsageError(
                    "no supported save files found under %s" % path)
        elif stat.S_ISREG(st.st_mode):
            expanded.append((path, False))
        else:
            raise UsageError("not a regular file: %s" % path)

    if has_directory:
        seen = set()
        deduped = []
        for display, discovered in expanded:
            key = os.path.normcase(os.path.realpath(display))
            if key in seen:
                continue
            seen.add(key)
            deduped.append((display, discovered))
        expanded = deduped

    if max_files is not None and len(expanded) > max_files:
        raise UsageError(
            "too many save files: %d found, limit is %d; raise "
            "--max-files or narrow the scan with --exclude"
            % (len(expanded), max_files))
    discovered = [display for display, flag in expanded if flag]
    total_bytes = sum(discovered_sizes.get(display, 0)
                      for display in discovered)
    if total_bytes > max_total_mb * 1024 * 1024:
        raise UsageError(
            "discovered save files total %.3g MB, over the %.3g MB "
            "limit; raise --max-total-mb or narrow the scan with "
            "--exclude" % (total_bytes / (1024 * 1024), max_total_mb))
    return {
        "paths": [display for display, _flag in expanded],
        "has_directory": has_directory,
        "directories_scanned": directories_scanned,
        "discovered_files": len(discovered),
        "skipped_symlinks": skipped_symlinks,
    }


def _scan_summary_fields(expansion):
    """Summary fields present only when a directory was scanned."""
    if not expansion["has_directory"]:
        return {}
    return {
        "directories_scanned": expansion["directories_scanned"],
        "discovered_files": expansion["discovered_files"],
        "skipped_symlinks": expansion["skipped_symlinks"],
    }


# ---------------------------------------------------------------------------
# Variant literal parser (ConfigFile values and .tres property values)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(
    r"[+-]?(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|"
    r"(?:\d[\d_]*)?(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?|\d[\d_]*\.?)"
)
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class VariantError(Exception):
    pass


class VariantParser:
    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.n = len(text)

    def error(self, msg):
        raise VariantError("%s (at offset %d)" % (msg, self.pos))

    def skip_ws(self):
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch in " \t\r\n":
                self.pos += 1
            elif ch == ";":
                while self.pos < self.n and self.text[self.pos] != "\n":
                    self.pos += 1
            else:
                break

    def peek(self):
        return self.text[self.pos] if self.pos < self.n else ""

    def parse(self):
        value = self.parse_value(0)
        self.skip_ws()
        if self.pos < self.n:
            self.error("unexpected trailing characters")
        return value

    def parse_value(self, depth):
        if depth > MAX_DEPTH:
            self.error("nesting too deep")
        self.skip_ws()
        if self.pos >= self.n:
            self.error("unexpected end of value")
        ch = self.peek()
        if ch in "\"'":
            return self.parse_string()
        if ch in "&^$" and self.pos + 1 < self.n and self.text[self.pos + 1] in "\"'":
            self.pos += 1
            return self.parse_string()
        if ch == "[":
            return self.parse_array(depth)
        if ch == "{":
            return self.parse_dict(depth)
        if ch.isdigit() or ch in "+-.":
            return self.parse_number()
        match = _IDENT_RE.match(self.text, self.pos)
        if match:
            word = match.group(0)
            self.pos = match.end()
            if word == "true":
                return True
            if word == "false":
                return False
            if word == "null":
                return None
            if word == "inf":
                return math.inf
            if word == "nan":
                return math.nan
            self.skip_ws()
            if self.peek() == "(":
                self.pos += 1
                args = []
                self.skip_ws()
                if self.peek() == ")":
                    self.pos += 1
                    return VariantValue(word, args)
                while True:
                    args.append(self.parse_value(depth + 1))
                    self.skip_ws()
                    ch2 = self.peek()
                    if ch2 == ",":
                        self.pos += 1
                        self.skip_ws()
                        if self.peek() == ")":
                            self.pos += 1
                            break
                        continue
                    if ch2 == ")":
                        self.pos += 1
                        break
                    self.error("expected ',' or ')' in constructor call")
                return VariantValue(word, args)
            self.error("unknown bare word (%d characters)" % len(word))
        self.error("unexpected character")

    def parse_string(self):
        quote = self.text[self.pos]
        self.pos += 1
        out = []
        escapes = {"n": "\n", "t": "\t", "r": "\r", "b": "\b",
                   "f": "\f", "v": "\v", "a": "\a", "0": "\0"}
        while self.pos < self.n:
            ch = self.text[self.pos]
            self.pos += 1
            if ch == quote:
                return "".join(out)
            if ch == "\n":
                self.error("unterminated string")
            if ch == "\\":
                if self.pos >= self.n:
                    break
                esc = self.text[self.pos]
                self.pos += 1
                if esc in escapes:
                    out.append(escapes[esc])
                elif esc in ("u", "U"):
                    digits = 4 if esc == "u" else 6
                    hexpart = self.text[self.pos:self.pos + digits]
                    if len(hexpart) != digits or not all(
                            c in "0123456789abcdefABCDEF" for c in hexpart):
                        self.error("invalid unicode escape")
                    out.append(chr(int(hexpart, 16)))
                    self.pos += digits
                else:
                    out.append(esc)
            else:
                out.append(ch)
        self.error("unterminated string")

    def parse_number(self):
        match = _NUMBER_RE.match(self.text, self.pos)
        if not match or match.group(0) in ("", "+", "-", ".", "+.", "-."):
            self.error("invalid number")
        raw = match.group(0)
        self.pos = match.end()
        cleaned = raw.replace("_", "")
        try:
            low = cleaned.lower().lstrip("+-")
            if low.startswith("0x"):
                return int(cleaned, 16)
            if low.startswith("0b"):
                sign = -1 if cleaned.startswith("-") else 1
                return sign * int(low[2:], 2)
            if any(c in cleaned for c in ".eE"):
                return float(cleaned)
            return int(cleaned)
        except ValueError:
            self.error("invalid number")

    def parse_array(self, depth):
        self.pos += 1
        items = []
        self.skip_ws()
        if self.peek() == "]":
            self.pos += 1
            return items
        while True:
            items.append(self.parse_value(depth + 1))
            self.skip_ws()
            ch = self.peek()
            if ch == ",":
                self.pos += 1
                self.skip_ws()
                if self.peek() == "]":
                    self.pos += 1
                    return items
                continue
            if ch == "]":
                self.pos += 1
                return items
            self.error("expected ',' or ']' in array")

    def parse_dict(self, depth):
        self.pos += 1
        result = {}
        self.skip_ws()
        if self.peek() == "}":
            self.pos += 1
            return result
        while True:
            key = self.parse_value(depth + 1)
            self.skip_ws()
            if self.peek() != ":":
                self.error("expected ':' in dictionary")
            self.pos += 1
            value = self.parse_value(depth + 1)
            if isinstance(key, bool) or key is None or isinstance(
                    key, (list, dict, VariantValue)):
                self.error("unsupported dictionary key type")
            result[str(key)] = value
            self.skip_ws()
            ch = self.peek()
            if ch == ",":
                self.pos += 1
                self.skip_ws()
                if self.peek() == "}":
                    self.pos += 1
                    return result
                continue
            if ch == "}":
                self.pos += 1
                return result
            self.error("expected ',' or '}' in dictionary")


def parse_variant(text):
    return VariantParser(text).parse()


def serialize_variant(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, VariantValue):
        return "%s(%s)" % (value.name,
                           ", ".join(serialize_variant(a) for a in value.args))
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, list):
        return "[%s]" % ", ".join(serialize_variant(v) for v in value)
    if isinstance(value, dict):
        return "{%s}" % ", ".join(
            "%s: %s" % (json.dumps(str(k), ensure_ascii=False),
                        serialize_variant(v))
            for k, v in value.items())
    return json.dumps(str(value), ensure_ascii=False)


def scan_balance(text):
    """Return (bracket depth, inside string) ignoring ; comments."""
    depth = 0
    quote = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == ";":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        i += 1
    return depth, quote is not None


def iter_values(value, depth=0):
    yield value
    if depth > MAX_DEPTH + 5:
        return
    if isinstance(value, dict):
        for item in value.values():
            yield from iter_values(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from iter_values(item, depth + 1)
    elif isinstance(value, VariantValue):
        for item in value.args:
            yield from iter_values(item, depth + 1)


def check_nonfinite(data, findings):
    for value in iter_values(data):
        if isinstance(value, float) and not math.isfinite(value):
            findings.append(finding(
                "GSD009", "error",
                "non-finite number (NaN or Infinity) in save data"))
            return


# ---------------------------------------------------------------------------
# Format parsers. Each returns (data or None, findings, extra dict).
# ---------------------------------------------------------------------------

# Byte translation for the depth scan: opening brackets become +1, closing
# brackets become 255 (read back as -1 through array('b')), and every
# other byte is deleted.
_BRACKET_TABLE = bytes(
    1 if byte in b"{[" else 255 if byte in b"}]" else byte
    for byte in range(256))
_NON_BRACKET_BYTES = bytes(
    byte for byte in range(256) if byte not in b"{}[]")
# Everything except string delimiters and brackets is deleted before the
# depth scan splits the text into outside-string segments.
_NON_DELIMITER_BYTES = bytes(
    byte for byte in range(256) if byte not in b'"{}[]')
# A backslash run directly before a quote: the only quotes whose
# delimiter status is in doubt. The string-literal regex is the
# fallback for escape-dense text where resolving these one by one
# would cost more than removing every string at once.
_ESCAPED_QUOTE_CANDIDATE_RE = re.compile(r'(?<!\\)\\+"')
_JSON_STRING_RE = re.compile(r'"(?:\\[\s\S]|[^"\\])*(?:"|\\?\Z)')


def _json_depth(text):
    """Maximum bracket nesting depth, ignoring brackets inside strings.

    Equivalent to a character-by-character scan (including malformed
    input: unterminated strings swallow the rest, stray closing brackets
    drive the depth negative without raising the maximum), but every
    step runs in C, which keeps large saves fast: a regex that removes
    each string literal costs far more than the byte filtering below
    when a save holds many small strings.

    Only unescaped quotes delimit strings. A quote preceded by a
    backslash run is string content only inside a string and only
    when the run is odd (outside a string a backslash is an ordinary
    character and the quote still opens one), so those candidate
    quotes are resolved in order, tracking the in-string state across
    the plain quotes between them, and the escaped ones are
    neutralized. Escape-dense text falls back to removing string
    literals with a regex. Non-ASCII characters become "?" rather
    than being dropped, keeping byte offsets aligned with the text
    and preventing a backslash that escapes one from ending up
    escaping the closing quote instead. After deleting every byte
    that is not a quote or a bracket, the even segments of a split
    on quotes are exactly the text outside strings (an unterminated
    string leaves its tail in an odd segment).
    """
    data = text.encode("ascii", "replace")
    if b'\\"' in data:
        # Resolving candidates one by one only pays while they are
        # sparse relative to the text; abort to the regex fallback
        # as soon as they turn out dense instead of listing them all.
        limit = max(256, len(text) // 512)
        candidates = []
        for match in _ESCAPED_QUOTE_CANDIDATE_RE.finditer(text):
            candidates.append(match)
            if len(candidates) > limit:
                stripped = _JSON_STRING_RE.sub("", text)
                steps = stripped.encode("ascii", "ignore").translate(
                    _BRACKET_TABLE, delete=_NON_BRACKET_BYTES)
                return max(
                    0, max(accumulate(array("b", steps)), default=0))
        mutable = bytearray(data)
        in_string = False
        pos = 0
        for match in candidates:
            if text.count('"', pos, match.start()) % 2:
                in_string = not in_string
            run = match.end() - match.start() - 1
            if in_string and run % 2:
                mutable[match.end() - 1] = 0
            else:
                in_string = not in_string
            pos = match.end()
        data = bytes(mutable)
    reduced = data.translate(None, delete=_NON_DELIMITER_BYTES)
    outside = b"".join(reduced.split(b'"')[0::2])
    steps = outside.translate(
        _BRACKET_TABLE, delete=_NON_BRACKET_BYTES)
    return max(0, max(accumulate(array("b", steps)), default=0))


def parse_json_text(text):
    findings = []
    if _json_depth(text) > MAX_DEPTH:
        findings.append(finding(
            "GSD010", "error",
            "JSON nesting deeper than %d levels" % MAX_DEPTH))
        return None, findings, {}
    duplicates = []

    def hook(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj and key not in duplicates:
                duplicates.append(key)
            obj[key] = value
        return obj

    def bad_constant(name):
        raise ValueError("constant:%s" % name)

    def parse_float(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("constant:Infinity")
        return value

    try:
        data = json.loads(text, object_pairs_hook=hook,
                          parse_constant=bad_constant,
                          parse_float=parse_float)
    except json.JSONDecodeError as exc:
        hint = ""
        stripped = text.rstrip()
        if (exc.pos >= len(stripped) - 1 or "Unterminated string" in exc.msg
                or exc.msg.startswith("Expecting value")
                and exc.pos >= len(text) - 2):
            hint = "; file may be truncated (partial write?)"
        findings.append(finding(
            "GSD007", "error",
            "JSON syntax error: %s%s" % (exc.msg, hint), line=exc.lineno))
        return None, findings, {}
    except (ValueError, RecursionError) as exc:
        msg = str(exc)
        if msg.startswith("constant:"):
            findings.append(finding(
                "GSD009", "error",
                "non-finite number (%s) is not valid JSON"
                % msg.split(":", 1)[1]))
        else:
            findings.append(finding(
                "GSD007", "error", "JSON syntax error: %s" % msg))
        return None, findings, {}
    for key in duplicates:
        findings.append(finding(
            "GSD008", "warning",
            "duplicate JSON key; later value wins", key=key))
    if _is_from_native_wrapper(data) \
            and data["type"] in _FROM_NATIVE_TYPES | {"Object"}:
        return _decode_from_native(data, findings), findings, \
            {"json_from_native": True}
    return data, findings, {}


# JSON.from_native() (Godot 4.4+) wraps every container and Variant
# value as {"type": <name>, "args": [...]} and prefixes strings with
# "s:", so a Dictionary save looks like
# {"type":"Dictionary","args":["s:pos",{"type":"Vector2","args":[1,2]}]}.
# Only a wrapper at the document root opts the file into decoding, so
# plain JSON that merely has "type"/"args" fields is never rewritten.
_FROM_NATIVE_NUMERIC = {
    "Vector2": (2, 2), "Vector3": (3, 3), "Vector4": (4, 4),
    "Rect2": (4, 4), "Color": (3, 4), "Quaternion": (4, 4),
    "Plane": (4, 4), "AABB": (6, 6), "Transform2D": (6, 6),
    "Basis": (9, 9), "Transform3D": (12, 12), "Projection": (16, 16),
}
_FROM_NATIVE_INTEGER = {
    "Vector2i": (2, 2), "Vector3i": (3, 3), "Vector4i": (4, 4),
    "Rect2i": (4, 4),
}
_FROM_NATIVE_PACKED = {
    "PackedByteArray": "int", "PackedInt32Array": "int",
    "PackedInt64Array": "int", "PackedFloat32Array": "num",
    "PackedFloat64Array": "num", "PackedStringArray": "str",
    "PackedVector2Array": "variant", "PackedVector3Array": "variant",
    "PackedColorArray": "variant", "PackedVector4Array": "variant",
}
_FROM_NATIVE_TYPES = (
    set(_FROM_NATIVE_NUMERIC) | set(_FROM_NATIVE_INTEGER)
    | set(_FROM_NATIVE_PACKED)
    | {"Dictionary", "Array", "StringName", "NodePath", "RID"})


def _is_from_native_wrapper(value):
    return isinstance(value, dict) and set(value) == {"type", "args"} \
        and isinstance(value.get("type"), str)


def _decode_from_native(data, findings):
    """Decode a from_native document into the internal data model.

    Dictionary/Array wrappers become dict/list, Variant wrappers
    become VariantValue (so schema variant checks and diff work as
    they do for ConfigFile/.tres), "s:" strings lose the prefix,
    and non-string dictionary keys become their constructor text
    (for example "Vector2i(2, 3)") as the key path.  Malformed
    wrappers are GSD042 errors; decoding continues leniently so the
    rest of the file can still be checked.  Values are never put in
    finding messages.
    """
    def bad(path, message):
        if len(findings) < 100:
            findings.append(finding(
                "GSD042", "error", message, key=path or None))

    def decode(value, path):
        if isinstance(value, str):
            return value[2:] if value.startswith("s:") else value
        if isinstance(value, list):
            return [decode(item, "%s[%d]" % (path, i))
                    for i, item in enumerate(value)]
        if not isinstance(value, dict):
            return value
        if not _is_from_native_wrapper(value):
            bad(path, "object inside a JSON.from_native document is "
                      "not a {\"type\", \"args\"} wrapper")
            return {k: decode(v, path + "." + k if path else k)
                    for k, v in value.items()}
        name, args = value["type"], value["args"]
        if not isinstance(args, list):
            bad(path, "JSON.from_native %s wrapper args is not an "
                      "array" % name)
            return VariantValue(name, [])
        if name == "Dictionary":
            if len(args) % 2:
                bad(path, "JSON.from_native Dictionary wrapper has an "
                          "odd number of args")
            out = {}
            for i in range(0, len(args) - 1, 2):
                raw_key = decode(args[i], path)
                if isinstance(raw_key, VariantValue):
                    key = serialize_variant(raw_key)
                elif isinstance(raw_key, str):
                    key = raw_key
                elif isinstance(raw_key, bool):
                    key = "true" if raw_key else "false"
                elif raw_key is None:
                    key = "null"
                else:
                    key = str(raw_key)
                if key in out:
                    findings.append(finding(
                        "GSD008", "warning",
                        "duplicate JSON key; later value wins",
                        key=path + "." + key if path else key))
                out[key] = decode(
                    args[i + 1], path + "." + key if path else key)
            return out
        if name == "Array":
            return [decode(item, "%s[%d]" % (path, i))
                    for i, item in enumerate(args)]
        decoded = [decode(arg, path) for arg in args]
        if name not in _FROM_NATIVE_TYPES:
            bad(path, "unknown JSON.from_native type %r; objects are "
                      "never instantiated" % name)
            return VariantValue(name, decoded)
        spec = _FROM_NATIVE_NUMERIC.get(name) \
            or _FROM_NATIVE_INTEGER.get(name)
        if spec is not None:
            lo, hi = spec
            integer = name in _FROM_NATIVE_INTEGER
            ok = lo <= len(decoded) <= hi and all(
                isinstance(a, int) and not isinstance(a, bool)
                if integer else
                isinstance(a, (int, float))
                and not isinstance(a, bool)
                for a in decoded)
            if not ok:
                bad(path, "JSON.from_native %s wrapper needs %s %s "
                          "args" % (name,
                                    str(lo) if lo == hi
                                    else "%d-%d" % (lo, hi),
                                    "integer" if integer
                                    else "numeric"))
        elif name in _FROM_NATIVE_PACKED:
            kind = _FROM_NATIVE_PACKED[name]
            checks = {
                "int": lambda a: isinstance(a, int)
                and not isinstance(a, bool),
                "num": lambda a: isinstance(a, (int, float))
                and not isinstance(a, bool),
                "str": lambda a: isinstance(a, str),
                "variant": lambda a: isinstance(a, VariantValue),
            }
            if not all(checks[kind](a) for a in decoded):
                bad(path, "JSON.from_native %s wrapper has args of "
                          "the wrong type" % name)
        elif name in ("StringName", "NodePath"):
            if len(decoded) != 1 or not isinstance(decoded[0], str):
                bad(path, "JSON.from_native %s wrapper needs one "
                          "string arg" % name)
        elif name == "RID":
            if len(decoded) != 1 or not isinstance(decoded[0], int) \
                    or isinstance(decoded[0], bool):
                bad(path, "JSON.from_native RID wrapper needs one "
                          "integer arg")
        return VariantValue(name, decoded)

    return decode(data, "")


def _encode_from_native(value):
    """Re-encode the internal model as a from_native document."""
    if isinstance(value, dict):
        args = []
        for key, item in value.items():
            args.append("s:" + str(key))
            args.append(_encode_from_native(item))
        return {"type": "Dictionary", "args": args}
    if isinstance(value, list):
        return {"type": "Array",
                "args": [_encode_from_native(item) for item in value]}
    if isinstance(value, VariantValue):
        return {"type": value.name,
                "args": [_encode_from_native(a)
                         if isinstance(a, (dict, list, VariantValue))
                         else a for a in value.args]}
    if isinstance(value, str):
        return "s:" + value
    return value



# ---------------------------------------------------------------------------
# FileAccess.store_var structural decoding (Godot 4, check only)
#
# A store_var file is a sequence of frames: a little-endian u32
# packet length followed by one Variant packet (4-byte header: type
# in byte 0, byte 1 unused, flags in the upper two bytes; payload
# little-endian, 4-byte aligned).  There is no magic or version, so
# this is reachable only through check --input-format store-var on
# explicitly named files; auto detection and directory scans never
# select it, and Godot 3 packets (a different type numbering) are
# not modelled.  Dictionary/Array decode to dict/list and math /
# packed / StringName / NodePath values to VariantValue, so schema
# checks work as they do for ConfigFile/.tres.  Values are held
# internally only and never printed; non-string dictionary keys
# become type-only placeholders, and Object/Callable/Signal/RID
# identities plus class/script names are discarded unread (GSD044).
# Objects are never instantiated.  Malformed frames/packets are
# GSD043 errors; nesting past MAX_DEPTH is GSD010, as for JSON.
# ---------------------------------------------------------------------------

_STORE_VAR_TYPES = (
    "Nil", "bool", "int", "float", "String",
    "Vector2", "Vector2i", "Rect2", "Rect2i", "Vector3", "Vector3i",
    "Transform2D", "Vector4", "Vector4i", "Plane", "Quaternion",
    "AABB", "Basis", "Transform3D", "Projection",
    "Color", "StringName", "NodePath", "RID", "Object", "Callable",
    "Signal", "Dictionary", "Array",
    "PackedByteArray", "PackedInt32Array", "PackedInt64Array",
    "PackedFloat32Array", "PackedFloat64Array", "PackedStringArray",
    "PackedVector2Array", "PackedVector3Array", "PackedColorArray",
    "PackedVector4Array",
)
# Math types: type id -> (components, integer?).  Float math uses
# f32 components, or f64 when flag bit 0 (ENCODE_FLAG_64) is set;
# integer math is always i32.  Color is always f32 x4.
_STORE_VAR_MATH = {
    5: (2, False), 6: (2, True), 7: (4, False), 8: (4, True),
    9: (3, False), 10: (3, True), 11: (6, False), 12: (4, False),
    13: (4, True), 14: (4, False), 15: (4, False), 16: (6, False),
    17: (9, False), 18: (12, False), 19: (16, False),
}
# Packed arrays with a fixed element size: type id -> (array
# typecode, element bytes).  PackedByteArray, PackedStringArray and
# the packed vector/color arrays are handled separately.
_STORE_VAR_PACKED_FIXED = {
    30: ("i", 4), 31: ("q", 8), 32: ("f", 4), 33: ("d", 8),
}
_STORE_VAR_PACKED_VECTOR = {35: 2, 36: 3, 38: 4}


class _StoreVarError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class _StoreVarDecoder:
    def __init__(self, raw):
        self.raw = raw
        self.pos = 0
        self.end = len(raw)
        self.values = 0
        self.packed_elements = 0
        self.identity = {}
        self.nonfinite = False
        self.key_ordinal = 0

    def fail(self, message, code="GSD043"):
        raise _StoreVarError(
            code, "%s (at byte %d)" % (message, self.pos))

    def remaining(self):
        return self.end - self.pos

    def ensure(self, count, what):
        if count < 0 or count > self.remaining():
            self.fail("store_var %s is truncated or declares more "
                      "bytes than the frame holds" % what)

    def take(self, count, what):
        self.ensure(count, what)
        chunk = self.raw[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def u32(self, what="value"):
        return struct.unpack("<I", self.take(4, what))[0]

    def i32(self, what="value"):
        return struct.unpack("<i", self.take(4, what))[0]

    def count_values(self, count=1):
        self.values += count
        if self.values > STORE_VAR_MAX_VALUES:
            self.fail("store_var file holds more than %d values; "
                      "refusing to decode further"
                      % STORE_VAR_MAX_VALUES)

    def note_identity(self, name):
        self.identity[name] = self.identity.get(name, 0) + 1

    def string(self, what="string"):
        length = self.u32(what + " length")
        if length > 0x7FFFFFFF:
            self.fail("store_var %s length is implausible" % what)
        padded = length + (-length % 4)
        chunk = self.take(padded, what)
        if any(chunk[length:]):
            self.fail("store_var %s padding is not zero" % what)
        try:
            return chunk[:length].decode("utf-8")
        except UnicodeDecodeError:
            self.fail("store_var %s is not valid UTF-8" % what)

    def container_type(self, kind):
        """Decode one typed-container descriptor.

        Returns the builtin Variant type id it declares, 24 for a
        class/script-typed (object) container, or None when the
        container is untyped.  Class and script names are read only
        to advance past them and are never kept or reported.
        """
        if kind == 0:
            return None
        if kind == 1:
            builtin = self.u32("typed container type")
            if builtin >= len(_STORE_VAR_TYPES):
                self.fail("store_var typed container declares unknown "
                          "Variant type %d" % builtin)
            if builtin == 24:
                self.note_identity("typed Object container")
            return builtin
        self.string("typed container class/script name")
        self.note_identity("typed Object container")
        return 24

    def check_typed(self, declared, actual, what):
        if declared is not None and declared != 0 \
                and actual != declared:
            self.fail("store_var typed %s holds a %s value"
                      % (what, _STORE_VAR_TYPES[actual]))

    def key_text(self, key, key_type):
        if key_type == 4:
            return key
        self.key_ordinal += 1
        return "<%s key #%d>" % (_STORE_VAR_TYPES[key_type],
                                 self.key_ordinal)

    def packed_array(self, type_id, flags):
        name = _STORE_VAR_TYPES[type_id]
        count = self.i32("packed array count")
        if count < 0:
            self.fail("store_var %s count is negative" % name)
        self.packed_elements += count
        if type_id == 29:  # PackedByteArray
            padded = count + (-count % 4)
            chunk = self.take(padded, name)
            if any(chunk[count:]):
                self.fail("store_var %s padding is not zero" % name)
            return VariantValue(name, [bytes(chunk[:count])])
        if type_id in _STORE_VAR_PACKED_FIXED:
            typecode, size = _STORE_VAR_PACKED_FIXED[type_id]
            if count > self.remaining() // size:
                self.fail("store_var %s count exceeds the frame"
                          % name)
            values = array(typecode)
            values.frombytes(self.take(count * size, name))
            if sys.byteorder == "big":
                values.byteswap()
            if typecode in ("f", "d") and any(
                    not math.isfinite(v) for v in values):
                self.nonfinite = True
            return VariantValue(name, [values])
        if type_id == 34:  # PackedStringArray
            if count > self.remaining() // 4:
                self.fail("store_var %s count exceeds the frame"
                          % name)
            self.count_values(count)
            return VariantValue(
                name, [[self.string("packed string")
                        for _ in range(count)]])
        # PackedVector2/3/4Array (flag bit 0 selects f64) and
        # PackedColorArray (always f32).
        components = _STORE_VAR_PACKED_VECTOR.get(type_id, 4)
        width = 8 if flags & 1 else 4
        if count > self.remaining() // (components * width):
            self.fail("store_var %s count exceeds the frame" % name)
        values = array("d" if width == 8 else "f")
        values.frombytes(
            self.take(count * components * width, name))
        if sys.byteorder == "big":
            values.byteswap()
        if any(not math.isfinite(v) for v in values):
            self.nonfinite = True
        return VariantValue(name, [values])

    def decode(self, depth, path):
        """Decode one Variant packet; returns (value, type id)."""
        if depth > MAX_DEPTH:
            self.fail("store_var nesting deeper than %d levels"
                      % MAX_DEPTH, code="GSD010")
        self.count_values()
        header = self.u32("Variant header")
        type_id = header & 0xFF
        flags = header >> 16
        if type_id >= len(_STORE_VAR_TYPES):
            self.fail("unknown store_var Variant type %d; this may "
                      "not be a Godot 4 store_var file" % type_id)
        if header & 0xFF00:
            self.fail("store_var Variant header has a non-zero "
                      "unused byte")
        name = _STORE_VAR_TYPES[type_id]
        # Flag bits each type may carry; anything else would change
        # how the payload is read, so it is malformed here rather
        # than guessed at.
        if type_id in (2, 3) or (
                type_id in _STORE_VAR_MATH
                and not _STORE_VAR_MATH[type_id][1]) or \
                type_id in _STORE_VAR_PACKED_VECTOR:
            allowed_flags = 0x1
        elif type_id == 24:
            allowed_flags = 0x1
        elif type_id == 28:
            allowed_flags = 0x3
        elif type_id == 27:
            allowed_flags = 0xF
        else:
            allowed_flags = 0
        if flags & ~allowed_flags:
            self.fail("store_var %s packet has unknown flag bits"
                      % name)
        if type_id == 0:
            return None, type_id
        if type_id == 1:
            payload = self.u32("bool payload")
            if payload not in (0, 1):
                self.fail("store_var bool payload is not 0 or 1")
            return bool(payload), type_id
        if type_id == 2:
            if flags & 1:
                return struct.unpack(
                    "<q", self.take(8, "int payload"))[0], type_id
            return self.i32("int payload"), type_id
        if type_id == 3:
            if flags & 1:
                value = struct.unpack(
                    "<d", self.take(8, "float payload"))[0]
            else:
                value = struct.unpack(
                    "<f", self.take(4, "float payload"))[0]
            if not math.isfinite(value):
                self.nonfinite = True
            return value, type_id
        if type_id == 4:
            return self.string(), type_id
        if type_id in _STORE_VAR_MATH or type_id == 20:
            components, integer = _STORE_VAR_MATH.get(
                type_id, (4, False))
            if integer:
                fmt = "<%di" % components
            elif flags & 1:
                fmt = "<%dd" % components
            else:
                fmt = "<%df" % components
            args = list(struct.unpack(
                fmt, self.take(struct.calcsize(fmt), name + " payload")))
            if not integer and any(
                    not math.isfinite(v) for v in args):
                self.nonfinite = True
            return VariantValue(name, args), type_id
        if type_id == 21:
            return VariantValue(
                name, [self.string("StringName")]), type_id
        if type_id == 22:
            first = self.u32("NodePath name count")
            if not first & 0x80000000:
                self.fail("store_var NodePath uses the obsolete "
                          "string format")
            name_count = first & 0x7FFFFFFF
            sub_count = self.u32("NodePath sub-name count")
            np_flags = self.u32("NodePath flags")
            if np_flags & ~0x3:
                self.fail("store_var NodePath has unknown flag bits")
            if np_flags & 0x2:
                sub_count += 1
            total = name_count + sub_count
            if total > self.remaining() // 4:
                self.fail("store_var NodePath name count exceeds "
                          "the frame")
            self.count_values(total)
            names = [self.string("NodePath name")
                     for _ in range(name_count)]
            subnames = [self.string("NodePath sub-name")
                        for _ in range(sub_count)]
            text = "/".join(names)
            if np_flags & 0x1:
                text = "/" + text
            if subnames:
                text += ":" + ":".join(subnames)
            return VariantValue(name, [text]), type_id
        if type_id == 23:
            self.take(8, "RID payload")
            self.note_identity("RID")
            return VariantValue(name, []), type_id
        if type_id == 24:
            self.note_identity("Object")
            if flags & 1:
                self.take(8, "Object instance id")
            else:
                class_name = self.string("Object class name")
                if class_name:
                    count = self.i32("Object property count")
                    if count < 0 or count > self.remaining() // 8:
                        self.fail("store_var Object property count "
                                  "exceeds the frame")
                    for _ in range(count):
                        self.string("Object property name")
                        self.decode(depth + 1, path)
            return VariantValue(name, []), type_id
        if type_id == 25:
            self.note_identity("Callable")
            return VariantValue(name, []), type_id
        if type_id == 26:
            self.string("Signal name")
            self.take(8, "Signal object id")
            self.note_identity("Signal")
            return VariantValue(name, []), type_id
        if type_id == 27:
            key_declared = self.container_type(flags & 0x3)
            value_declared = self.container_type((flags >> 2) & 0x3)
            count = self.u32("Dictionary count") & 0x7FFFFFFF
            if count > self.remaining() // 8:
                self.fail("store_var Dictionary count exceeds the "
                          "frame")
            out = {}
            for _ in range(count):
                key, key_type = self.decode(depth + 1, path)
                self.check_typed(key_declared, key_type,
                                 "Dictionary key")
                text = self.key_text(key, key_type)
                child = path + "." + text if path else text
                if text in out:
                    raise _StoreVarError(
                        "GSD043",
                        "store_var Dictionary repeats a key; a "
                        "Dictionary written by store_var cannot "
                        "hold duplicates")
                value, value_type = self.decode(depth + 1, child)
                self.check_typed(value_declared, value_type,
                                 "Dictionary value")
                out[text] = value
            return out, type_id
        if type_id == 28:
            declared = self.container_type(flags & 0x3)
            count = self.u32("Array count") & 0x7FFFFFFF
            if count > self.remaining() // 4:
                self.fail("store_var Array count exceeds the frame")
            out = []
            for index in range(count):
                value, value_type = self.decode(
                    depth + 1, "%s[%d]" % (path, index))
                self.check_typed(declared, value_type, "Array")
                out.append(value)
            return out, type_id
        return self.packed_array(type_id, flags), type_id


def parse_store_var(raw):
    """Decode a whole store_var file.

    Returns (data, findings, extra, parse_ok).  One frame decodes to
    its root value; several frames (repeated store_var calls) decode
    to a list of the frame values, with the frame count and root
    types in extra["store_var"].
    """
    decoder = _StoreVarDecoder(raw)
    findings = []
    frames = []
    root_types = []
    try:
        while decoder.pos < len(raw):
            if len(raw) - decoder.pos < 4:
                decoder.fail("store_var file ends with %d trailing "
                             "byte(s) that cannot hold a frame "
                             "length" % (len(raw) - decoder.pos))
            decoder.end = len(raw)
            length = decoder.u32("frame length")
            if length < 4:
                decoder.fail("store_var frame length %d cannot hold "
                             "a Variant packet" % length)
            if length > len(raw) - decoder.pos:
                decoder.fail("store_var frame declares %d bytes but "
                             "only %d remain"
                             % (length, len(raw) - decoder.pos))
            decoder.end = decoder.pos + length
            value, type_id = decoder.decode(1, "")
            if decoder.pos != decoder.end:
                decoder.fail("store_var frame has %d trailing "
                             "byte(s) after its Variant packet"
                             % (decoder.end - decoder.pos))
            frames.append(value)
            root_types.append(_STORE_VAR_TYPES[type_id])
    except _StoreVarError as exc:
        findings.append(finding(exc.code, "error", exc.message))
        return None, findings, {"store_var": {
            "frames": len(frames), "root_types": root_types,
            "values": decoder.values,
            "packed_elements": decoder.packed_elements,
            "identity_values": sum(decoder.identity.values()),
        }}, False
    if decoder.nonfinite:
        findings.append(finding(
            "GSD009", "error",
            "non-finite number (NaN or Infinity) in save data"))
    if decoder.identity:
        detail = ", ".join(
            "%s x%d" % (name, decoder.identity[name])
            for name in sorted(decoder.identity))
        findings.append(finding(
            "GSD044", "warning",
            "store_var file contains identity/object content (%s); "
            "objects were not instantiated and identities, class "
            "names and script paths were not reported" % detail))
    data = frames[0] if len(frames) == 1 else frames
    return data, findings, {"store_var": {
        "frames": len(frames), "root_types": root_types,
        "values": decoder.values,
        "packed_elements": decoder.packed_elements,
        "identity_values": sum(decoder.identity.values()),
    }}, True


def _split_key_value(line):
    """Split 'key = value'; return (key, value_text) or None."""
    in_quote = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in "\"'":
            in_quote = ch
        elif ch == "=":
            key = line[:i].strip()
            if not key:
                return None
            if len(key) >= 2 and key[0] in "\"'" and key[-1] == key[0]:
                try:
                    key = parse_variant(key)
                except VariantError:
                    return None
            return key, line[i + 1:].strip()
    return None


def _collect_value(lines, start, first_value):
    """Join continuation lines while brackets/strings are unbalanced.

    Returns (value_text, last_index)."""
    text = first_value
    idx = start
    while True:
        depth, in_string = scan_balance(text)
        if depth <= 0 and not in_string:
            return text, idx
        if idx + 1 >= len(lines):
            return text, idx
        idx += 1
        text += "\n" + lines[idx]


_SECTION_RE = re.compile(r"^\[([^\]]*)\]\s*(?:;.*)?$")


def parse_config_text(text):
    findings = []
    data = {}
    lines = text.splitlines()
    section = ""
    seen_sections = set()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        lineno = i + 1
        i += 1
        if not stripped or stripped.startswith(";"):
            continue
        section_match = _SECTION_RE.match(stripped)
        if section_match and "=" not in stripped.split("]")[0]:
            name = section_match.group(1).strip()
            if not name:
                findings.append(finding(
                    "GSD011", "error", "empty section name", line=lineno))
                continue
            if name in seen_sections:
                findings.append(finding(
                    "GSD012", "warning",
                    "duplicate section [%s]; entries are merged" % name,
                    line=lineno))
            seen_sections.add(name)
            section = name
            data.setdefault(section, {})
            continue
        split = _split_key_value(stripped)
        if split is None:
            findings.append(finding(
                "GSD011", "error",
                "expected 'key = value' or '[section]'", line=lineno))
            continue
        key, value_text = split
        value_text, last = _collect_value(lines, i - 1, value_text)
        i = last + 1
        if not section:
            findings.append(finding(
                "GSD011", "warning",
                "key outside any section; Godot ConfigFile expects a "
                "section first", line=lineno, key=key))
        bucket = data.setdefault(section, {})
        if key in bucket:
            findings.append(finding(
                "GSD013", "warning",
                "duplicate key; later value wins", line=lineno,
                key="%s.%s" % (section, key) if section else key))
        try:
            bucket[key] = parse_variant(value_text)
        except VariantError as exc:
            findings.append(finding(
                "GSD014", "error", "invalid value literal: %s" % exc,
                line=lineno,
                key="%s.%s" % (section, key) if section else key))
    if any(f["severity"] == "error" for f in findings):
        # Still return partial data for triage scoring? No: a file with
        # syntax errors is not a trustworthy candidate.
        return None, findings, {}
    check_nonfinite(data, findings)
    return data, findings, {}


def _parse_header_attrs(rest):
    attrs = {}
    parser = VariantParser(rest)
    while True:
        parser.skip_ws()
        if parser.pos >= parser.n:
            return attrs
        match = _IDENT_RE.match(rest, parser.pos)
        if not match:
            raise VariantError("invalid header attribute")
        name = match.group(0)
        parser.pos = match.end()
        parser.skip_ws()
        if parser.peek() != "=":
            raise VariantError("expected '=' after header attribute")
        parser.pos += 1
        attrs[name] = parser.parse_value(0)


_TRES_HEADER_RE = re.compile(r"^\[([A-Za-z_][A-Za-z0-9_]*)(?:\s+((?:\S.*?)?))?\]\s*$")
_UID_RE = re.compile(r"^(uid://)?[a-z0-9_]+$")


def parse_tres_text(text, project_root=None):
    findings = []
    lines = text.splitlines()
    data = {"resource": {}}
    extra = {"lines": lines, "resource_spans": [],
             "resource_end": None, "resource_start": None,
             # ext/sub section attributes by id, for diff only; the
             # data model (schema, inference, migrate) stays
             # resource-only.
             "tres_sections": {"ext_resource": {}, "sub_resource": {}}}
    # ext and sub resources have separate id namespaces in both
    # Godot 3.x (format=2, integer ids) and 4.x (format=3, string
    # ids): ext id=1 and sub id=1 may coexist.
    resource_ids = set()
    references = []
    tres_format = None
    # (style, lineno) for every section id / reference argument,
    # style in {"int", "str"}; checked against tres_format at the
    # end so header position does not matter.
    id_styles = []
    uid_lines = []
    ext_count = 0
    sub_count = 0
    header_seen = False
    load_steps = None
    current = None          # section kind
    current_keys = set()
    current_section = None  # ext/sub attribute dict being filled
    first_content = True
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        lineno = i + 1
        i += 1
        if not stripped or stripped.startswith(";"):
            continue
        header = _TRES_HEADER_RE.match(stripped)
        if header:
            kind = header.group(1)
            rest = header.group(2) or ""
            try:
                attrs = _parse_header_attrs(rest) if rest else {}
            except VariantError as exc:
                findings.append(finding(
                    "GSD014", "error",
                    "invalid [%s] header: %s" % (kind, exc), line=lineno))
                attrs = {}
            if first_content and kind != "gd_resource":
                findings.append(finding(
                    "GSD015", "error",
                    "first section is [%s], expected [gd_resource ...]"
                    % kind, line=lineno))
            first_content = False
            current = kind
            current_keys = set()
            current_section = None
            if kind == "gd_resource":
                if header_seen:
                    findings.append(finding(
                        "GSD015", "warning", "duplicate [gd_resource] header",
                        line=lineno))
                header_seen = True
                fmt = attrs.get("format")
                if fmt in (2, 3) and not isinstance(fmt, bool):
                    tres_format = fmt
                if fmt is None:
                    findings.append(finding(
                        "GSD016", "warning",
                        "[gd_resource] has no format attribute", line=lineno))
                elif fmt not in (2, 3):
                    findings.append(finding(
                        "GSD016", "warning",
                        "unusual gd_resource format value (expected 2 or 3)",
                        line=lineno))
                if "type" not in attrs:
                    findings.append(finding(
                        "GSD016", "warning",
                        "[gd_resource] has no type attribute", line=lineno))
                uid = attrs.get("uid")
                if uid is not None:
                    uid_lines.append(lineno)
                if uid is not None and not (
                        isinstance(uid, str) and _UID_RE.match(uid)):
                    findings.append(finding(
                        "GSD030", "warning", "malformed uid attribute",
                        line=lineno))
                if isinstance(attrs.get("load_steps"), int):
                    load_steps = attrs["load_steps"]
            elif kind in ("ext_resource", "sub_resource"):
                if kind == "ext_resource":
                    ext_count += 1
                else:
                    sub_count += 1
                rid = attrs.get("id")
                if isinstance(rid, bool):
                    pass
                elif isinstance(rid, int):
                    id_styles.append(("int", lineno))
                elif isinstance(rid, str):
                    id_styles.append(("str", lineno))
                if "uid" in attrs:
                    uid_lines.append(lineno)
                # Header attributes (type/path/uid) minus the id,
                # which becomes the path segment in diff.
                current_section = {k: v for k, v in attrs.items()
                                   if k != "id"}
                if rid is None:
                    findings.append(finding(
                        "GSD032", "warning",
                        "[%s] has no id attribute" % kind, line=lineno))
                    # No id to key on: compare under a positional
                    # "#N" key so changes are not silently dropped.
                    ordinal = (ext_count if kind == "ext_resource"
                               else sub_count) - 1
                    extra["tres_sections"][kind]["#%d" % ordinal] = \
                        current_section
                elif (kind, str(rid)) in resource_ids:
                    findings.append(finding(
                        "GSD017", "error",
                        "duplicate resource id", line=lineno))
                    current_section = None
                else:
                    resource_ids.add((kind, str(rid)))
                    extra["tres_sections"][kind][str(rid)] = \
                        current_section
                if kind == "ext_resource":
                    path = attrs.get("path")
                    if not isinstance(path, str):
                        findings.append(finding(
                            "GSD018", "warning",
                            "[ext_resource] has no path attribute",
                            line=lineno))
                    elif project_root and path.startswith("res://"):
                        rel = path[len("res://"):]
                        target = os.path.normpath(
                            os.path.join(project_root, rel))
                        root_abs = os.path.abspath(project_root)
                        if not (os.path.abspath(target) == root_abs or
                                os.path.abspath(target).startswith(
                                    root_abs + os.sep)):
                            findings.append(finding(
                                "GSD018", "error",
                                "ext_resource path escapes the project root",
                                line=lineno))
                        elif not os.path.isfile(target):
                            findings.append(finding(
                                "GSD018", "error",
                                "ext_resource path does not exist under "
                                "the project root: %s" % path, line=lineno))
            elif kind == "resource":
                if extra["resource_start"] is not None:
                    findings.append(finding(
                        "GSD031", "warning", "duplicate [resource] section",
                        line=lineno))
                else:
                    extra["resource_start"] = lineno - 1
            else:
                findings.append(finding(
                    "GSD028", "warning",
                    "unknown section [%s] in .tres file" % kind, line=lineno))
            continue
        # property line
        if current is None:
            findings.append(finding(
                "GSD033", "error", "property outside any section",
                line=lineno))
            if first_content:
                findings.append(finding(
                    "GSD015", "error",
                    "missing [gd_resource ...] header", line=lineno))
                first_content = False
            continue
        first_content = False
        split = _split_key_value(stripped)
        if split is None:
            findings.append(finding(
                "GSD011", "error", "expected 'key = value'", line=lineno))
            continue
        key, value_text = split
        value_text, last = _collect_value(lines, i - 1, value_text)
        start_idx = i - 1
        i = last + 1
        if current in ("gd_resource", "ext_resource"):
            # These headings carry attributes only and have no
            # property body in the .tres format; Godot never reads
            # a property written under one, so the value would be
            # silently lost.  Flag it instead of dropping it (the
            # multi-line value above is still consumed so following
            # lines parse normally).
            findings.append(finding(
                "GSD033", "error",
                "property under [%s] header; [%s] has no property "
                "body, properties belong in [resource] or "
                "[sub_resource]" % (current, current),
                line=lineno, key=key))
            continue
        if current in ("resource", "sub_resource"):
            if key in current_keys:
                findings.append(finding(
                    "GSD019", "warning",
                    "duplicate property; later value wins", line=lineno,
                    key="resource.%s" % key if current == "resource" else key))
            current_keys.add(key)
        try:
            value = parse_variant(value_text)
        except VariantError as exc:
            findings.append(finding(
                "GSD014", "error", "invalid value literal: %s" % exc,
                line=lineno,
                key="resource.%s" % key if current == "resource" else key))
            continue
        for item in iter_values(value):
            if isinstance(item, VariantValue) and item.name in (
                    "ExtResource", "SubResource") and item.args:
                ref_kind = ("ext_resource" if item.name == "ExtResource"
                            else "sub_resource")
                references.append((ref_kind, str(item.args[0]), lineno))
                arg = item.args[0]
                if isinstance(arg, bool):
                    pass
                elif isinstance(arg, int):
                    id_styles.append(("int", lineno))
                elif isinstance(arg, str):
                    id_styles.append(("str", lineno))
        if current == "sub_resource" and current_section is not None:
            current_section[key] = value
        if current == "resource":
            data["resource"][key] = value
            extra["resource_spans"].append(
                {"key": key, "start": start_idx, "end": last})
            extra["resource_end"] = last + 1
    if not header_seen and not any(f["code"] == "GSD015" for f in findings):
        findings.append(finding(
            "GSD015", "error", "missing [gd_resource ...] header"))
    if extra["resource_start"] is None:
        findings.append(finding(
            "GSD031", "error", "no [resource] section found"))
    elif extra["resource_end"] is None:
        extra["resource_end"] = extra["resource_start"] + 1
    if load_steps is not None and load_steps != ext_count + sub_count + 1:
        findings.append(finding(
            "GSD029", "warning",
            "load_steps does not match ext/sub resource count + 1"))
    for ref_kind, ref_id, lineno in references:
        if (ref_kind, ref_id) not in resource_ids:
            findings.append(finding(
                "GSD034", "warning",
                "reference to unknown resource id", line=lineno))
    if tres_format == 2:
        for style, lineno in id_styles:
            if style == "str":
                findings.append(finding(
                    "GSD039", "warning",
                    "string resource id in a format=2 (Godot 3.x) "
                    ".tres; integer ids are expected", line=lineno))
        for lineno in uid_lines:
            findings.append(finding(
                "GSD039", "warning",
                "uid attribute in a format=2 (Godot 3.x) .tres; "
                "uids are a Godot 4.x feature", line=lineno))
    elif tres_format == 3:
        for style, lineno in id_styles:
            if style == "int":
                findings.append(finding(
                    "GSD039", "warning",
                    "integer resource id in a format=3 (Godot 4.x) "
                    ".tres; string ids are expected", line=lineno))
    if any(f["severity"] == "error" for f in findings):
        return None, findings, extra
    check_nonfinite(data, findings)
    return data, findings, extra


# ---------------------------------------------------------------------------
# File loading
# ---------------------------------------------------------------------------

def _parse_sidecar(text, hex_len, basename):
    """Return the expected digest from sidecar text, or None if malformed.

    Accepts coreutils lines (``<hex>  <name>`` / ``<hex> *<name>``) and a
    bare hex digest.  With several lines, the line naming this file wins;
    a single line is used even if it names something else.
    """
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) > 2:
            return None
        digest = parts[0].lower()
        if len(digest) != hex_len or any(
                c not in "0123456789abcdef" for c in digest):
            return None
        name = parts[1].lstrip("*") if len(parts) == 2 else None
        entries.append((digest, name))
    if not entries:
        return None
    for digest, name in entries:
        if name is not None and (
                name == basename
                or name.endswith("/" + basename)
                or name.endswith("\\" + basename)):
            return digest
    if len(entries) == 1:
        return entries[0][0]
    return None


def verify_checksum_sidecars(path, findings):
    """Verify ``<path>.sha256`` / ``<path>.md5`` sidecars if present.

    Absence is not a finding.  Only the full file name plus the checksum
    extension is recognised, so ``save.json.bak`` is checked against
    ``save.json.bak.sha256`` only, never ``save.json.sha256``.  Digest
    values are never included in findings or the returned report.
    """
    present = []
    for algo, hex_len in CHECKSUM_ALGOS:
        sidecar = path + "." + algo
        if os.path.lexists(sidecar):
            present.append((algo, hex_len, sidecar))
    if not present:
        return {"status": "absent", "sidecars": []}
    # Hash the original bytes (BOM included), streaming so oversized
    # files that are refused for parsing are still verified.
    hashers = {algo: hashlib.new(algo) for algo, _, _ in present}
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                for hasher in hashers.values():
                    hasher.update(chunk)
    except OSError:
        hashers = {}
    basename = os.path.basename(path)
    sidecars = []
    for algo, hex_len, sidecar in present:
        entry = {"file": os.path.basename(sidecar), "algorithm": algo}
        try:
            size = os.path.getsize(sidecar)
            if not os.path.isfile(sidecar) or size > SIDECAR_MAX_BYTES:
                raise OSError("oversized or not a regular file")
            with open(sidecar, "rb") as handle:
                raw = handle.read(SIDECAR_MAX_BYTES + 1)
            if len(raw) > SIDECAR_MAX_BYTES:
                raise OSError("oversized")
        except OSError:
            entry["status"] = "unreadable"
            findings.append(finding(
                "GSD037", "warning",
                "checksum sidecar %s cannot be read or exceeds %d KiB; "
                "checksum not verified"
                % (entry["file"], SIDECAR_MAX_BYTES // 1024)))
            sidecars.append(entry)
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        expected = (_parse_sidecar(text, hex_len, basename)
                    if text is not None else None)
        if expected is None or algo not in hashers:
            entry["status"] = "malformed"
            findings.append(finding(
                "GSD036", "warning",
                "checksum sidecar %s is malformed; checksum not verified"
                % entry["file"]))
        elif expected == hashers[algo].hexdigest():
            entry["status"] = "match"
        else:
            entry["status"] = "mismatch"
            findings.append(finding(
                "GSD035", "error",
                "checksum mismatch with sidecar %s; the save may be "
                "corrupted or the sidecar may be stale" % entry["file"]))
        sidecars.append(entry)
    statuses = [entry["status"] for entry in sidecars]
    if "mismatch" in statuses:
        status = "mismatch"
    elif "malformed" in statuses:
        status = "malformed"
    elif "unreadable" in statuses:
        status = "unreadable"
    else:
        status = "match"
    return {"status": status, "sidecars": sidecars}


# ---------------------------------------------------------------------------
# Binary .res header diagnostics
#
# An explicitly named .res file (backup suffixes included) gets a
# bounded header inspection only: the RSRC/RSCC magic, engine and
# binary-format versions, root type, and the RSCC wrapper arithmetic.
# The body is never parsed and RSCC payloads are never decompressed,
# so the file stays unsupported (GSD006, parse_ok=False) even when the
# header looks fine; a malformed header adds GSD040 and a header
# beyond the known range adds GSD041.  Directory scans never discover
# .res files, and there is no --input-format res.  Declared lengths
# are never trusted for allocation: only a bounded head and the
# trailing magic are read (the RSCC block-size table is summed in
# chunks when it extends past the head).  UID and path values from
# the header are never reported.
# ---------------------------------------------------------------------------

def _res_header_string(head, offset, endian, size, label,
                       allow_empty=False):
    """Read one length-prefixed header string.

    Returns (text, next_offset, error); exactly one of text/error is
    set.  The declared length includes the trailing NUL.
    """
    if offset + 4 > size or offset + 4 > len(head):
        return None, offset, "%s string is truncated" % label
    (length,) = struct.unpack_from(endian + "I", head, offset)
    if length < 1 or length > RES_STRING_MAX_BYTES + 1:
        return None, offset, "%s string length %d is implausible" % (
            label, length)
    end = offset + 4 + length
    if end > size:
        return None, offset, "%s string extends past the end of " \
            "the file" % label
    if end > len(head):
        return None, offset, "%s string extends past the inspected " \
            "header" % label
    raw = head[offset + 4:end]
    if raw[-1:] != b"\x00" or b"\x00" in raw[:-1]:
        return None, offset, "%s string is not NUL-terminated" % label
    try:
        text = raw[:-1].decode("utf-8")
    except UnicodeDecodeError:
        return None, offset, "%s string is not valid UTF-8" % label
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None, offset, "%s string contains control characters" \
            % label
    if not text and not allow_empty:
        return None, offset, "%s string is empty" % label
    return text, end, None


def _inspect_rsrc_header(head, size, metadata, errors, warnings):
    if size < 24:
        errors.append("RSRC header is truncated (%d bytes)" % size)
        return
    (endian_flag,) = struct.unpack_from("<I", head, 4)
    if endian_flag not in (0, 1):
        errors.append("RSRC endian flag %d is not 0 or 1" % endian_flag)
        return
    endian = "<" if endian_flag == 0 else ">"
    metadata["endian"] = "little" if endian_flag == 0 else "big"
    legacy, major, minor, fmtver = struct.unpack_from(
        endian + "IIII", head, 8)
    metadata["engine_major"] = major
    metadata["engine_minor"] = minor
    metadata["engine_version"] = "%d.%d" % (major, minor)
    metadata["binary_format"] = fmtver
    if major == 0 or fmtver == 0 or minor > 999:
        errors.append("RSRC version fields are implausible "
                      "(engine %d.%d, binary format %d)"
                      % (major, minor, fmtver))
        return
    if major > RES_KNOWN_ENGINE_MAJOR_MAX \
            or fmtver > RES_KNOWN_BINARY_FORMAT_MAX:
        warnings.append(
            "RSRC header (engine %d.%d, binary format %d) is newer "
            "than this tool knows (engine %d.x, binary format %d); "
            "the body was not inspected"
            % (major, minor, fmtver, RES_KNOWN_ENGINE_MAJOR_MAX,
               RES_KNOWN_BINARY_FORMAT_MAX))
    elif major < 3 or fmtver < 2:
        warnings.append(
            "RSRC header (engine %d.%d, binary format %d) is older "
            "than this tool knows; the body was not inspected"
            % (major, minor, fmtver))
    if legacy > 1:
        warnings.append("RSRC header has an unknown legacy field "
                        "value %d" % legacy)
    root_type, offset, error = _res_header_string(
        head, 24, endian, size, "root type")
    if error:
        errors.append(error)
        return
    metadata["root_type"] = root_type
    if major < 3:
        # The pre-3.x layout after the root type is not modelled;
        # the magic/version/root-type checks above are all we claim.
        return
    if offset + 8 > size or offset + 8 > len(head):
        errors.append("RSRC header is truncated after the root type")
        return
    (import_offset,) = struct.unpack_from(endian + "Q", head, offset)
    offset += 8
    if import_offset >= size and import_offset != 0:
        errors.append("RSRC import metadata offset %d is outside "
                      "the file" % import_offset)
        return
    if major >= 4:
        if offset + 12 > size or offset + 12 > len(head):
            errors.append("RSRC header is truncated in the "
                          "flags/UID area")
            return
        (flags,) = struct.unpack_from(endian + "I", head, offset)
        offset += 12  # flags + UID slot; the UID is never reported
        if flags & ~0xF:
            warnings.append("RSRC header has unknown flag bits "
                            "(flags %d)" % flags)
        if flags & 0x8:
            _script_class, offset, error = _res_header_string(
                head, offset, endian, size, "script class",
                allow_empty=True)
            if error:
                errors.append(error)
                return
        reserved = 11
    else:
        reserved = 14
    if offset + 4 * reserved > size \
            or offset + 4 * reserved > len(head):
        errors.append("RSRC header is truncated in the reserved area")
        return
    values = struct.unpack_from(endian + "%dI" % reserved, head, offset)
    offset += 4 * reserved
    if any(values):
        warnings.append("RSRC header reserved fields are not all zero")
    if offset > size - 4:
        errors.append("RSRC header overlaps the trailing magic; "
                      "the file is truncated")


def _inspect_rscc_header(path, head, size, metadata, errors, warnings):
    if size < 16:
        errors.append("RSCC header is truncated (%d bytes)" % size)
        return
    mode, block_size, total = struct.unpack_from("<III", head, 4)
    metadata["block_size"] = block_size
    metadata["uncompressed_size"] = total
    if mode >= len(RES_COMPRESSION_MODES):
        errors.append("RSCC compression mode %d is unknown" % mode)
        return
    metadata["compression"] = RES_COMPRESSION_MODES[mode]
    if block_size == 0:
        errors.append("RSCC block size is zero")
        return
    block_count = total // block_size + 1
    metadata["block_count"] = block_count
    table_end = 16 + 4 * block_count
    if table_end + 4 > size:
        errors.append(
            "RSCC block-size table (%d blocks) extends past the end "
            "of the file" % block_count)
        return
    # Sum the block-size table without holding it in memory: the
    # bounded head first, then the rest in chunks.
    payload = 0
    table = head[16:table_end]
    payload += sum(struct.unpack("<%dI" % (len(table) // 4), table))
    remaining = table_end - 16 - len(table)
    if remaining > 0:
        try:
            with open(path, "rb") as handle:
                handle.seek(16 + len(table))
                while remaining > 0:
                    want = min(remaining, 64 * 1024)
                    chunk = b""
                    while len(chunk) < want:
                        piece = handle.read(want - len(chunk))
                        if not piece:
                            break
                        chunk += piece
                    if len(chunk) < want:
                        errors.append("RSCC block-size table is "
                                      "truncated")
                        return
                    payload += sum(struct.unpack(
                        "<%dI" % (len(chunk) // 4), chunk))
                    remaining -= len(chunk)
        except OSError as exc:
            raise UsageError("cannot read %s: %s"
                             % (path, exc.strerror or exc))
    expected = table_end + payload + 4
    if expected != size:
        errors.append(
            "RSCC size arithmetic does not match the file size "
            "(header and blocks account for %d of %d bytes)"
            % (expected, size))


def inspect_res_header(path, size):
    """Bounded .res header inspection.

    Returns (metadata, findings, detail) where findings are the
    GSD040/GSD041 items (GSD006 is added by the caller) and detail
    describes the header for the GSD006 message.  The body is never
    parsed or decompressed.
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(min(size, RES_HEADER_MAX_BYTES))
            tail = b""
            if size >= 4:
                handle.seek(size - 4)
                tail = handle.read(4)
    except OSError as exc:
        raise UsageError("cannot read %s: %s"
                         % (path, exc.strerror or exc))
    metadata = {"container": None, "header_ok": False}
    errors = []
    warnings = []
    magic = head[:4]
    if magic not in (b"RSRC", b"RSCC"):
        errors.append("file does not start with the RSRC or RSCC "
                      "magic of a Godot binary resource")
    else:
        container = magic.decode("ascii")
        metadata["container"] = container
        if tail != magic:
            errors.append("trailing %s magic is missing; the file "
                          "may be truncated" % container)
        if container == "RSRC":
            _inspect_rsrc_header(head, size, metadata, errors,
                                 warnings)
        else:
            _inspect_rscc_header(path, head, size, metadata, errors,
                                 warnings)
    metadata["header_ok"] = not errors
    findings = [finding("GSD040", "error", message)
                for message in errors]
    findings.extend(finding("GSD041", "warning", message)
                    for message in warnings)
    if metadata["header_ok"] and metadata["container"] == "RSRC":
        detail = ("header looks like RSRC (Godot %s, binary format "
                  "%d, root type %s) but the body was not inspected"
                  % (metadata["engine_version"],
                     metadata["binary_format"], metadata["root_type"]))
    elif metadata["header_ok"] and metadata["container"] == "RSCC":
        detail = ("header looks like RSCC (%s compression, %d "
                  "uncompressed bytes in %d blocks) but the body was "
                  "not decompressed or inspected"
                  % (metadata["compression"],
                     metadata["uncompressed_size"],
                     metadata["block_count"]))
    else:
        detail = "the .res header is malformed (see GSD040)"
    return metadata, findings, detail


def load_save(path, input_format="auto", max_mb=DEFAULT_MAX_MB,
              project_root=None, checksum="auto"):
    """Read and parse one save file. Raises UsageError for I/O problems."""
    result = _load_save_parse(path, input_format, max_mb, project_root)
    if checksum == "off":
        result["checksum"] = {"status": "off", "sidecars": []}
    else:
        result["checksum"] = verify_checksum_sidecars(
            path, result["findings"])
    return result


def _load_save_parse(path, input_format="auto", max_mb=DEFAULT_MAX_MB,
                     project_root=None):
    try:
        st = os.stat(path)
    except OSError as exc:
        raise UsageError("cannot access %s: %s" % (path, exc.strerror or exc))
    if not os.path.isfile(path):
        raise UsageError("not a regular file: %s" % path)
    fmt = detect_format(path, input_format)
    result = {"path": path, "format": fmt, "data": None, "findings": [],
              "size": st.st_size, "mtime": st.st_mtime, "extra": {},
              "parse_ok": False}
    findings = result["findings"]
    if st.st_size == 0:
        findings.append(finding("GSD001", "error", "file is empty"))
        return result
    if st.st_size > max_mb * 1024 * 1024:
        findings.append(finding(
            "GSD005", "warning",
            "file size %d bytes exceeds the %.3g MB limit"
            % (st.st_size, max_mb)))
    if st.st_size > HARD_MAX_BYTES:
        findings.append(finding(
            "GSD005", "error",
            "file is larger than %d MB; refusing to parse"
            % (HARD_MAX_BYTES // (1024 * 1024))))
        return result
    if fmt == "store-var":
        # Explicitly selected binary Variant frames (check only;
        # the parser/config/completion only offer it there).  The
        # text checks below (NUL, BOM, UTF-8) do not apply.
        try:
            with open(path, "rb") as handle:
                raw = handle.read(HARD_MAX_BYTES + 1)
        except OSError as exc:
            raise UsageError("cannot read %s: %s"
                             % (path, exc.strerror or exc))
        data, found, extra, parse_ok = parse_store_var(raw)
        findings.extend(found)
        result["data"] = data
        result["extra"] = extra
        result["parse_ok"] = parse_ok
        return result
    if fmt == "unknown":
        if _is_res_name(path):
            # Explicitly named .res: bounded header diagnostics only.
            # The file stays unsupported (parse_ok=False) even when
            # the header looks fine; directory scans never reach
            # here because .res is not a scan candidate.
            metadata, header_findings, detail = inspect_res_header(
                path, st.st_size)
            result["extra"]["binary_resource"] = metadata
            findings.append(finding(
                "GSD006", "error",
                "unsupported binary .res format; only JSON, "
                "ConfigFile (.cfg) and .tres text saves are "
                "supported (store_var only via check "
                "--input-format store-var); " + detail))
            findings.extend(header_findings)
        else:
            findings.append(finding(
                "GSD006", "error",
                "unsupported file format; only JSON, ConfigFile "
                "(.cfg) and .tres text saves are supported "
                "(binary .res is not; store_var only via check "
                "--input-format store-var)"))
        return result
    try:
        with open(path, "rb") as handle:
            raw = handle.read(HARD_MAX_BYTES + 1)
    except OSError as exc:
        raise UsageError("cannot read %s: %s" % (path, exc.strerror or exc))
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        findings.append(finding(
            "GSD003", "error",
            "file looks like UTF-16 text; Godot text saves are UTF-8"))
        return result
    if b"\x00" in raw:
        findings.append(finding(
            "GSD002", "error",
            "binary content (NUL bytes) found; this does not look like a "
            "text save file"))
        return result
    if raw.startswith(b"\xef\xbb\xbf"):
        findings.append(finding(
            "GSD004", "warning", "UTF-8 byte order mark present"))
        raw = raw[3:]
        if not raw.strip():
            findings.append(finding("GSD001", "error", "file is empty"))
            return result
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = raw[:exc.start].count(b"\n") + 1
        findings.append(finding(
            "GSD003", "error",
            "invalid UTF-8 at byte %d" % exc.start, line=line))
        return result
    if not text.strip():
        findings.append(finding(
            "GSD001", "error", "file contains only whitespace"))
        return result
    if fmt == "json":
        data, found, extra = parse_json_text(text)
    elif fmt == "config":
        data, found, extra = parse_config_text(text)
    else:
        data, found, extra = parse_tres_text(text, project_root)
    findings.extend(found)
    result["data"] = data
    result["extra"] = extra
    result["parse_ok"] = data is not None
    return result


# ---------------------------------------------------------------------------
# Dotted paths and schema validation
# ---------------------------------------------------------------------------

_MISSING = object()


def split_path(path):
    return [part for part in str(path).split(".") if part != ""]


def get_path(data, path):
    current = data
    for part in split_path(path):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() \
                and int(part) < len(current):
            current = current[int(part)]
        else:
            return _MISSING
    return current


def set_path(data, path, value):
    parts = split_path(path)
    if not parts:
        raise ValueError("empty path")
    current = data
    for part in parts[:-1]:
        if isinstance(current, dict):
            nxt = current.get(part, _MISSING)
            if nxt is _MISSING:
                nxt = {}
                current[part] = nxt
            elif not isinstance(nxt, (dict, list)):
                raise ValueError("path segment %r is not a container" % part)
            current = nxt
        elif isinstance(current, list) and part.isdigit() \
                and int(part) < len(current):
            current = current[int(part)]
        else:
            raise ValueError("cannot traverse path segment %r" % part)
    last = parts[-1]
    if isinstance(current, dict):
        current[last] = value
    elif isinstance(current, list) and last.isdigit() \
            and int(last) < len(current):
        current[int(last)] = value
    else:
        raise ValueError("cannot set path segment %r" % last)


def delete_path(data, path):
    parts = split_path(path)
    if not parts:
        return False
    parent = get_path(data, ".".join(parts[:-1])) if len(parts) > 1 else data
    if isinstance(parent, dict) and parts[-1] in parent:
        del parent[parts[-1]]
        return True
    if isinstance(parent, list) and parts[-1].isdigit() \
            and int(parts[-1]) < len(parent):
        del parent[int(parts[-1])]
        return True
    return False


def type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


SCHEMA_TYPES = ("string", "number", "integer", "boolean", "array",
                "object", "null", "any", "variant")

_VARIANT_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_json_file(path, what):
    try:
        with open(path, "rb") as handle:
            raw = handle.read(HARD_MAX_BYTES + 1)
    except OSError as exc:
        raise UsageError("cannot read %s %s: %s"
                         % (what, path, exc.strerror or exc))
    if len(raw) > HARD_MAX_BYTES:
        raise UsageError("%s file is too large: %s" % (what, path))
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UsageError("invalid %s file %s: %s" % (what, path, exc))


class _UnsafePattern(Exception):
    """Schema pattern shape refused before it can backtrack badly."""


def _pattern_charset_overlap(a, b):
    # None means "any/unknown", which overlaps everything.
    if a is None or b is None:
        return True
    return bool(a & b)


def _check_schema_pattern(pattern):
    """Refuse schema patterns prone to catastrophic backtracking.

    The pattern comes from a schema file and runs against
    save-controlled strings with Python's backtracking ``re``
    engine, which has no match timeout.  Length and repeat bounds
    are capped, and the shapes behind classic ReDoS examples are
    rejected statically: a repeating group whose body itself
    contains a quantifier (``(a+)+$``), a repeating group with
    ambiguous alternation branches (``(a|aa)+``), a quantified
    backreference, and runs of four or more adjacent overlapping
    variable-length segments (``a*a*a*a*``).  Ordinary patterns
    such as ``^[A-Za-z][A-Za-z0-9_]*$`` or ``^(story|hard)$``
    pass.  Raises _UnsafePattern with a short reason.
    """
    if not isinstance(pattern, str):
        raise _UnsafePattern("pattern is not a string")
    if len(pattern) > SCHEMA_PATTERN_MAX_LENGTH:
        raise _UnsafePattern(
            "pattern is longer than %d characters"
            % SCHEMA_PATTERN_MAX_LENGTH)
    pos = [0]
    end = len(pattern)
    digit_set = frozenset("0123456789")
    space_set = frozenset(" \t\n\r\f\v")

    def peek():
        return pattern[pos[0]] if pos[0] < end else ""

    def parse_escape(in_class=False):
        # pos is at the backslash.  Returns (charset, zero_width,
        # is_backreference); charset None means any/unknown.
        pos[0] += 1
        if pos[0] >= end:
            raise _UnsafePattern("trailing backslash")
        ch = pattern[pos[0]]
        pos[0] += 1
        if ch == "d":
            return digit_set, False, False
        if ch == "s":
            return space_set, False, False
        if ch in "DWS":
            return None, False, False
        if ch == "w":
            return None, False, False
        if not in_class and ch in "AbBZz":
            return frozenset(), True, False
        if not in_class and ch in "123456789":
            return None, False, True
        simple = {"n": "\n", "r": "\r", "t": "\t", "f": "\f",
                  "v": "\v", "a": "\a"}
        if ch in simple:
            return frozenset(simple[ch]), False, False
        if ch == "x":
            digits = pattern[pos[0]:pos[0] + 2]
            pos[0] += len(digits)
            try:
                return frozenset(chr(int(digits, 16))), False, False
            except ValueError:
                return None, False, False
        if ch in "uU":
            width = 4 if ch == "u" else 8
            digits = pattern[pos[0]:pos[0] + width]
            pos[0] += len(digits)
            try:
                return frozenset(chr(int(digits, 16))), False, False
            except (ValueError, OverflowError):
                return None, False, False
        if ch == "N" and peek() == "{":
            close = pattern.find("}", pos[0])
            pos[0] = end if close < 0 else close + 1
            return None, False, False
        if ch in "01234567":
            # Octal escape; consume up to two more octal digits.
            extra = 0
            while extra < 2 and peek() in "01234567" and peek():
                pos[0] += 1
                extra += 1
            return None, False, False
        return frozenset(ch), False, False

    def parse_class():
        # pos is at '['.  Returns a charset (None = any/unknown).
        pos[0] += 1
        negated = False
        if peek() == "^":
            negated = True
            pos[0] += 1
        chars = set()
        unknown = negated
        first = True
        while pos[0] < end:
            ch = peek()
            if ch == "]" and not first:
                pos[0] += 1
                return None if unknown else frozenset(chars)
            first = False
            if ch == "\\":
                charset, _zero, _backref = parse_escape(in_class=True)
                if charset is None:
                    unknown = True
                    lo = None
                else:
                    chars |= charset
                    lo = next(iter(charset)) if len(charset) == 1 \
                        else None
            else:
                pos[0] += 1
                lo = ch
                chars.add(ch)
            if peek() == "-" and pos[0] + 1 < end \
                    and pattern[pos[0] + 1] != "]":
                pos[0] += 1  # consume '-'
                if peek() == "\\":
                    charset, _zero, _backref = parse_escape(
                        in_class=True)
                    hi = next(iter(charset)) \
                        if charset and len(charset) == 1 else None
                    if charset is None:
                        unknown = True
                else:
                    hi = peek()
                    pos[0] += 1
                if lo is not None and hi is not None:
                    if ord(hi) - ord(lo) > 256:
                        unknown = True
                    else:
                        chars.update(chr(c) for c in
                                     range(ord(lo), ord(hi) + 1))
                else:
                    unknown = True
        raise _UnsafePattern("unterminated character class")

    def parse_quantifier():
        # Returns (min, max) with max None for unbounded, or None
        # when the next token is not a quantifier.
        ch = peek()
        if ch == "*":
            pos[0] += 1
            bounds = (0, None)
        elif ch == "+":
            pos[0] += 1
            bounds = (1, None)
        elif ch == "?":
            pos[0] += 1
            bounds = (0, 1)
        elif ch == "{":
            match = re.match(r"\{(\d*)(?:,(\d*))?\}",
                             pattern[pos[0]:])
            if not match or (not match.group(1)
                             and not match.group(2)):
                return None
            pos[0] += match.end()
            low = int(match.group(1)) if match.group(1) else 0
            if match.group(2) is None:
                high = low
            elif match.group(2) == "":
                high = None
            else:
                high = int(match.group(2))
            if low > SCHEMA_PATTERN_MAX_REPEAT or (
                    high is not None
                    and high > SCHEMA_PATTERN_MAX_REPEAT):
                raise _UnsafePattern(
                    "repeat bound over %d" % SCHEMA_PATTERN_MAX_REPEAT)
            bounds = (low, high)
        else:
            return None
        if peek() in ("?", "+"):  # lazy / possessive suffix
            pos[0] += 1
        return bounds

    def parse_atom(depth):
        # Returns an element dict describing one atom (no
        # quantifier applied yet).
        ch = peek()
        if ch == "(":
            return parse_group(depth)
        if ch == "[":
            charset = parse_class()
            return {"charset": charset, "variable": False,
                    "contains_quantifier": False, "nullable": False,
                    "ambiguous": False, "backreference": False,
                    "group": None}
        if ch == "\\":
            charset, zero_width, backref = parse_escape()
            return {"charset": charset, "variable": False,
                    "contains_quantifier": False,
                    "nullable": zero_width, "ambiguous": False,
                    "backreference": backref, "group": None}
        pos[0] += 1
        if ch == ".":
            charset = None
        elif ch in "^$":
            return {"charset": frozenset(), "variable": False,
                    "contains_quantifier": False, "nullable": True,
                    "ambiguous": False, "backreference": False,
                    "group": None}
        else:
            charset = frozenset(ch)
        return {"charset": charset, "variable": False,
                "contains_quantifier": False, "nullable": False,
                "ambiguous": False, "backreference": False,
                "group": None}

    def parse_group(depth):
        if depth > 64:
            raise _UnsafePattern("groups nested too deeply")
        pos[0] += 1  # consume '('
        if peek() == "?":
            rest = pattern[pos[0]:]
            if rest.startswith("?#"):
                close = pattern.find(")", pos[0])
                pos[0] = end if close < 0 else close + 1
                return {"charset": frozenset(), "variable": False,
                        "contains_quantifier": False, "nullable": True,
                        "ambiguous": False, "backreference": False,
                        "group": None}
            if rest.startswith("?P="):
                close = pattern.find(")", pos[0])
                pos[0] = end if close < 0 else close + 1
                return {"charset": None, "variable": False,
                        "contains_quantifier": False, "nullable": False,
                        "ambiguous": False, "backreference": True,
                        "group": None}
            if rest.startswith("?("):
                # Conditional: skip the (id) condition, then parse
                # the yes/no branches as a normal group body.
                close = pattern.find(")", pos[0] + 2)
                if close < 0:
                    raise _UnsafePattern("unterminated conditional")
                pos[0] = close + 1
            else:
                # Consume the whole group prefix: named groups
                # (?P<name>...), lookarounds (?= (?! (?<= (?<!,
                # atomic (?>...), non-capturing (?:...), and
                # inline flags (?i) / (?i:...).  Consuming only
                # "?P" would leave "<name>" to be parsed as a
                # literal separator, letting (?P<n>a+)+ slip past
                # the nested-quantifier check.
                match = re.match(
                    r"\?(?:P<[^>]+>|<=|<!|[:=!>]"
                    r"|[a-zA-Z]*(?:-[a-zA-Z]*)?[:)])", rest)
                if match:
                    pos[0] += match.end()
                    if match.group(0).endswith(")"):
                        # Inline flags only, e.g. (?i): zero width.
                        return {"charset": frozenset(),
                                "variable": False,
                                "contains_quantifier": False,
                                "nullable": True, "ambiguous": False,
                                "backreference": False, "group": None}
                else:
                    # Unknown (?...) form; re.compile has already
                    # accepted it, so treat the body as a group.
                    pos[0] += 1
        branches = parse_alternation(depth + 1)
        if peek() != ")":
            raise _UnsafePattern("unterminated group")
        pos[0] += 1
        first = set()
        any_first = False
        for branch in branches:
            if branch["first"] is None:
                any_first = True
            else:
                first |= branch["first"]
        ambiguous = any(branch["ambiguous"] for branch in branches)
        if len(branches) > 1:
            for i, branch in enumerate(branches):
                if branch["nullable"]:
                    ambiguous = True
                for other in branches[i + 1:]:
                    if _pattern_charset_overlap(branch["first"],
                                                other["first"]):
                        ambiguous = True
        return {
            "charset": None if any_first else frozenset(first),
            "variable": len(branches) > 1 or any(
                branch["variable"] for branch in branches),
            "contains_quantifier": any(
                branch["contains_quantifier"] for branch in branches),
            "nullable": any(branch["nullable"] for branch in branches),
            "ambiguous": ambiguous,
            "backreference": any(
                branch["backreference"] for branch in branches),
            "group": branches,
        }

    def parse_branch(depth):
        elements = []
        while pos[0] < end and peek() not in "|)":
            element = parse_atom(depth)
            bounds = parse_quantifier()
            if bounds is not None:
                low, high = bounds
                repeats = high is None or high > 1
                if element["backreference"]:
                    raise _UnsafePattern(
                        "quantified backreference")
                if repeats and element["group"] is not None:
                    if element["contains_quantifier"] and not all(
                            branch["separator_safe"]
                            for branch in element["group"]):
                        raise _UnsafePattern(
                            "nested quantifier in a repeating group")
                    if element["ambiguous"]:
                        raise _UnsafePattern(
                            "ambiguous alternation in a repeating "
                            "group")
                    if element["backreference"]:
                        raise _UnsafePattern(
                            "backreference in a repeating group")
                element = dict(element)
                element["contains_quantifier"] = True
                element["variable"] = element["variable"] or (
                    high is None or high != low)
                element["nullable"] = element["nullable"] or low == 0
            elements.append(element)
        # Long runs of adjacent overlapping variable-length
        # segments partition the same characters combinatorially.
        run = 0
        run_charset = frozenset()
        for element in elements:
            if not element["charset"] and element["nullable"] \
                    and not element["variable"]:
                continue  # zero-width: does not break a run
            if element["variable"] and (
                    run == 0 or _pattern_charset_overlap(
                        run_charset, element["charset"])):
                run += 1
                if run_charset is not None:
                    if element["charset"] is None:
                        run_charset = None
                    else:
                        run_charset = run_charset | element["charset"]
                if run >= 4:
                    raise _UnsafePattern(
                        "run of overlapping variable-length segments")
            elif element["variable"]:
                run = 1
                run_charset = element["charset"]
            else:
                run = 0
                run_charset = frozenset()
        first = set()
        any_first = False
        for element in elements:
            if element["charset"] is None:
                any_first = True
            else:
                first |= element["charset"]
            if not element["nullable"]:
                break
        # A repeating group whose every branch carries a required
        # separator disjoint from its variable-length parts (the
        # dot in (\.\d+)* or ([a-z]+\.)+) partitions
        # deterministically, so its inner quantifiers cannot
        # backtrack combinatorially.
        variable_charsets = [element["charset"]
                             for element in elements
                             if element["variable"]]
        separator_safe = not variable_charsets or any(
            not element["variable"] and not element["nullable"]
            and element["charset"]
            and all(not _pattern_charset_overlap(
                element["charset"], charset)
                for charset in variable_charsets)
            for element in elements)
        return {
            "first": None if any_first else frozenset(first),
            "separator_safe": separator_safe,
            "nullable": all(element["nullable"]
                            for element in elements),
            "variable": any(element["variable"]
                            for element in elements),
            "contains_quantifier": any(
                element["contains_quantifier"] for element in elements),
            "ambiguous": any(element["ambiguous"]
                             for element in elements),
            "backreference": any(element["backreference"]
                                 for element in elements),
        }

    def parse_alternation(depth):
        branches = [parse_branch(depth)]
        while peek() == "|":
            pos[0] += 1
            branches.append(parse_branch(depth))
        return branches

    parse_alternation(0)
    if pos[0] != end:
        # A stray ')' etc.: re.compile reports the syntax error;
        # nothing more to check here.
        return


def _validate_schema_spec(spec, label, depth=0):
    """Validate one field/items/values sub-spec, recursing.

    A spec is the same shape everywhere it appears: a top-level
    field, an array's "items", a map's "values", or an object
    element's "fields" entry.  "items" requires type "array";
    "values", "fields", "unknown_keys" and "known_keys" require
    type "object".
    """
    if depth > SCHEMA_MAX_SPEC_DEPTH:
        raise UsageError(
            "schema field %r nests items/values/fields deeper "
            "than %d levels" % (label, SCHEMA_MAX_SPEC_DEPTH))
    if not isinstance(spec, dict):
        raise UsageError("schema field %r must be an object" % label)
    ftype = spec.get("type", "any")
    if ftype not in SCHEMA_TYPES:
        raise UsageError("schema field %r has unknown type %r"
                         % (label, ftype))
    if "required" in spec and not isinstance(spec["required"], bool):
        raise UsageError(
            "schema field %r 'required' must be true or false" % label)
    if "variant" in spec:
        if ftype != "variant":
            raise UsageError(
                "schema field %r has 'variant' but its type is %r; "
                "'variant' requires type 'variant'" % (label, ftype))
        variant_name = spec["variant"]
        if not isinstance(variant_name, str) \
                or not _VARIANT_NAME_RE.match(variant_name):
            raise UsageError(
                "schema field %r has invalid variant constructor "
                "name %r" % (label, variant_name))
    for bound in ("min", "max"):
        if bound in spec and (isinstance(spec[bound], bool)
                              or not isinstance(spec[bound],
                                                (int, float))):
            raise UsageError(
                "schema field %r %r must be a number" % (label, bound))
    for bound in ("min_length", "max_length", "min_items",
                  "max_items"):
        if bound in spec and (isinstance(spec[bound], bool)
                              or not isinstance(spec[bound], int)
                              or spec[bound] < 0):
            raise UsageError(
                "schema field %r %r must be a non-negative integer"
                % (label, bound))
    if "enum" in spec and not isinstance(spec["enum"], list):
        raise UsageError(
            "schema field %r 'enum' must be an array" % label)
    if "pattern" in spec:
        if isinstance(spec["pattern"], str) and len(
                spec["pattern"]) > SCHEMA_PATTERN_MAX_LENGTH:
            raise UsageError(
                "schema field %r has an unsafe pattern (pattern "
                "is longer than %d characters); patterns prone "
                "to catastrophic backtracking are refused, "
                "simplify it" % (label, SCHEMA_PATTERN_MAX_LENGTH))
        try:
            re.compile(spec["pattern"])
        except (re.error, TypeError) as exc:
            raise UsageError("schema field %r has invalid pattern: %s"
                             % (label, exc))
        try:
            _check_schema_pattern(spec["pattern"])
        except _UnsafePattern as exc:
            raise UsageError(
                "schema field %r has an unsafe pattern (%s); "
                "patterns prone to catastrophic backtracking are "
                "refused, simplify it" % (label, exc))
    if "items" in spec:
        if ftype != "array":
            raise UsageError(
                "schema field %r has 'items' but its type is %r; "
                "'items' requires type 'array'" % (label, ftype))
        _validate_schema_spec(spec["items"], label + "[]", depth + 1)
    if "values" in spec:
        if ftype != "object":
            raise UsageError(
                "schema field %r has 'values' but its type is %r; "
                "'values' requires type 'object'" % (label, ftype))
        _validate_schema_spec(spec["values"], label + ".*", depth + 1)
    if "fields" in spec or "unknown_keys" in spec \
            or "known_keys" in spec:
        if ftype != "object":
            raise UsageError(
                "schema field %r has 'fields'/'unknown_keys'/"
                "'known_keys' but its type is %r; they require "
                "type 'object'" % (label, ftype))
        if spec.get("unknown_keys", "ignore") not in (
                "warn", "warning", "error", "ignore"):
            raise UsageError(
                "schema field %r 'unknown_keys' must be warn, "
                "error or ignore" % label)
        known = spec.get("known_keys")
        if known is not None and (not isinstance(known, list)
                                  or not all(isinstance(k, str)
                                             for k in known)):
            raise UsageError(
                "schema field %r 'known_keys' must be an array "
                "of strings" % label)
        subfields = spec.get("fields", {})
        if not isinstance(subfields, dict):
            raise UsageError(
                "schema field %r 'fields' must be an object" % label)
        for subpath, subspec in subfields.items():
            _validate_schema_spec(
                subspec, "%s.%s" % (label, subpath), depth + 1)


def validate_schema_shape(schema):
    if not isinstance(schema, dict):
        raise UsageError("schema must be a JSON object")
    fields = schema.get("fields", {})
    if not isinstance(fields, dict):
        raise UsageError("schema 'fields' must be an object")
    for path, spec in fields.items():
        _validate_schema_spec(spec, path)
    if schema.get("root_type", "object") not in SCHEMA_TYPES:
        raise UsageError("schema 'root_type' is not a known type")
    if "items" in schema:
        if schema.get("root_type") != "array":
            raise UsageError(
                "schema 'items' requires 'root_type' to be 'array'")
        _validate_schema_spec(schema["items"], "$[]")
    if "values" in schema:
        if schema.get("root_type") != "object":
            raise UsageError(
                "schema 'values' requires 'root_type' to be 'object'")
        _validate_schema_spec(schema["values"], "$.*")
    unknown = schema.get("unknown_keys", "ignore")
    if unknown not in ("warn", "warning", "error", "ignore"):
        raise UsageError("schema 'unknown_keys' must be warn, error or ignore")
    version = schema.get("version")
    if version is not None and not isinstance(version, dict):
        raise UsageError("schema 'version' must be an object")
    return schema


def _schema_type_name(value):
    """Type label for schema findings, naming Variant constructors."""
    if isinstance(value, VariantValue):
        return "variant:%s" % value.name
    return type_name(value)


def _schema_expected_name(ftype, variant_name=None):
    if ftype == "variant" and variant_name:
        return "variant:%s" % variant_name
    return ftype


def _type_matches(value, ftype, variant_name=None):
    if ftype == "any":
        return True
    if ftype == "variant":
        return isinstance(value, VariantValue) and (
            variant_name is None or value.name == variant_name)
    if ftype == "object":
        # Compatibility: before the variant type existed, a Variant
        # constructor value was reported (and matched) as "object",
        # so existing schemas keep passing.  Use type "variant" to
        # pin a field to Variant values specifically.
        return isinstance(value, (dict, VariantValue))
    if ftype == "number":
        return (isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value))
    if ftype == "integer":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and value.is_integer() \
            and math.isfinite(value)
    return type_name(value) == ftype


_SCHEMA_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _schema_child_path(path, key):
    """Path for a map entry, quoting keys a dot path cannot hold."""
    if isinstance(key, str) and _SCHEMA_IDENT_RE.match(key):
        return "%s.%s" % (path, key)
    return "%s[%s]" % (path, json.dumps(str(key),
                                         ensure_ascii=False))


def _check_schema_spec(value, spec, path, findings,
                       skip_value_key=None):
    """Check one value against a field/items/values sub-spec.

    Violation keys use the same path language as diff: array
    elements are "inventory[2]", object-element fields are
    "inventory[2].id", and map values are "slots.alpha.count"
    (keys a dot path cannot hold are quoted: 'slots["a.b"]').
    Values themselves are never reported.
    """
    ftype = spec.get("type", "any")
    variant_name = spec.get("variant") if ftype == "variant" else None
    if not _type_matches(value, ftype, variant_name) or (
            ("fields" in spec or "values" in spec)
            and not isinstance(value, dict)):
        # An object spec with "fields"/"values" needs a real
        # object even though bare "object" also accepts Variant
        # values for compatibility; a Variant has no entries
        # to check.
        findings.append(finding(
            "GSD021", "error",
            "field is %s, schema expects %s"
            % (_schema_type_name(value),
               _schema_expected_name(ftype, variant_name)),
            key=path))
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if spec.get("min") is not None and value < spec["min"]:
            findings.append(finding(
                "GSD022", "error", "field is below its minimum",
                key=path))
        if spec.get("max") is not None and value > spec["max"]:
            findings.append(finding(
                "GSD022", "error", "field is above its maximum",
                key=path))
    if isinstance(value, str):
        if spec.get("min_length") is not None \
                and len(value) < spec["min_length"]:
            findings.append(finding(
                "GSD022", "error", "string is shorter than min_length",
                key=path))
        if spec.get("max_length") is not None \
                and len(value) > spec["max_length"]:
            findings.append(finding(
                "GSD022", "error", "string is longer than max_length",
                key=path))
        if spec.get("pattern"):
            if len(value) > SCHEMA_PATTERN_MAX_VALUE_LENGTH:
                # Never skip silently: an over-long value could
                # otherwise bypass the pattern constraint.
                findings.append(finding(
                    "GSD022", "error",
                    "string is longer than %d characters; "
                    "pattern was not checked"
                    % SCHEMA_PATTERN_MAX_VALUE_LENGTH,
                    key=path))
            elif not re.search(spec["pattern"], value):
                findings.append(finding(
                    "GSD022", "error",
                    "string does not match the pattern",
                    key=path))
    if isinstance(value, list):
        if spec.get("min_items") is not None \
                and len(value) < spec["min_items"]:
            findings.append(finding(
                "GSD022", "error", "array has fewer than min_items",
                key=path))
        if spec.get("max_items") is not None \
                and len(value) > spec["max_items"]:
            findings.append(finding(
                "GSD022", "error", "array has more than max_items",
                key=path))
        items = spec.get("items")
        if items is not None:
            start = len(findings)
            for index, element in enumerate(value):
                _check_schema_spec(
                    element, items, "%s[%d]" % (path, index), findings)
                if len(findings) - start >= SCHEMA_MAX_ITEM_FINDINGS \
                        and index + 1 < len(value):
                    findings.append(finding(
                        "GSD022", "error",
                        "further array item violations omitted "
                        "(%d shown)" % SCHEMA_MAX_ITEM_FINDINGS,
                        key=path))
                    break
    if isinstance(value, dict) and "fields" in spec:
        for subpath, subspec in (spec.get("fields") or {}).items():
            subvalue = get_path(value, subpath)
            key = "%s.%s" % (path, subpath)
            if subvalue is _MISSING:
                if subspec.get("required", True):
                    findings.append(finding(
                        "GSD020", "error",
                        "required field is missing", key=key))
                continue
            _check_schema_spec(subvalue, subspec, key, findings)
        unknown_mode = spec.get("unknown_keys", "ignore")
        if unknown_mode in ("warn", "warning", "error"):
            known = spec.get("known_keys")
            if known is None:
                known = {split_path(subpath)[0]
                         for subpath in (spec.get("fields") or {})}
            else:
                known = set(known)
            severity = "error" if unknown_mode == "error" \
                else "warning"
            for key in value:
                if key not in known:
                    findings.append(finding(
                        "GSD024", severity, "unknown key",
                        key=_schema_child_path(path, key)))
    if isinstance(value, dict):
        values = spec.get("values")
        if values is not None:
            start = len(findings)
            entries = [(key, entry) for key, entry
                       in value.items() if key != skip_value_key]
            for index, (key, entry) in enumerate(entries):
                _check_schema_spec(
                    entry, values, _schema_child_path(path, key),
                    findings)
                if len(findings) - start \
                        >= SCHEMA_MAX_VALUE_FINDINGS \
                        and index + 1 < len(entries):
                    findings.append(finding(
                        "GSD022", "error",
                        "further map value violations omitted "
                        "(%d shown)" % SCHEMA_MAX_VALUE_FINDINGS,
                        key=path))
                    break
    if "enum" in spec and value not in spec["enum"]:
        findings.append(finding(
            "GSD023", "error", "field is not one of the allowed values",
            key=path))


def apply_schema(data, schema, fmt):
    findings = []
    root_type = schema.get("root_type")
    if root_type and not _type_matches(data, root_type):
        findings.append(finding(
            "GSD026", "error",
            "root value is %s, schema expects %s"
            % (_schema_type_name(data), root_type)))
    if isinstance(data, list) and schema.get("items") is not None:
        _check_schema_spec(data, {"type": "array",
                                  "items": schema["items"]},
                           "$", findings)
    version_spec = schema.get("version") or {}
    version_segments = split_path(
        version_spec.get("path", "version")) if version_spec else []
    if isinstance(data, dict) and schema.get("values") is not None:
        # The version entry is metadata, not a map value: a
        # root map carrying "version": 1 beside object values
        # must not fail its own values spec.
        _check_schema_spec(
            data, {"type": "object", "values": schema["values"]},
            "$", findings,
            skip_value_key=version_segments[0]
            if len(version_segments) == 1 else None)
    if version_spec:
        vpath = version_spec.get("path", "version")
        value = get_path(data, vpath)
        if value is _MISSING:
            findings.append(finding(
                "GSD025", "error", "version field is missing", key=vpath))
        elif isinstance(value, bool) or not isinstance(value, (int, float)):
            findings.append(finding(
                "GSD025", "error", "version field is not a number",
                key=vpath))
        else:
            expected = version_spec.get("expected")
            if expected is not None and value != expected:
                findings.append(finding(
                    "GSD025", "error",
                    "save version does not match the expected version",
                    key=vpath))
            if version_spec.get("min") is not None \
                    and value < version_spec["min"]:
                findings.append(finding(
                    "GSD025", "error",
                    "save version is below the supported minimum", key=vpath))
            if version_spec.get("max") is not None \
                    and value > version_spec["max"]:
                findings.append(finding(
                    "GSD025", "error",
                    "save version is above the supported maximum", key=vpath))
    for path, spec in (schema.get("fields") or {}).items():
        value = get_path(data, path)
        if value is _MISSING:
            if spec.get("required", True):
                findings.append(finding(
                    "GSD020", "error", "required field is missing", key=path))
            continue
        # Same version-entry exemption when the version field
        # lives directly inside a map field.
        field_segments = split_path(path)
        skip_key = version_segments[-1] if (
            len(version_segments) == len(field_segments) + 1
            and version_segments[:-1] == field_segments) else None
        _check_schema_spec(value, spec, path, findings,
                           skip_value_key=skip_key)
    unknown_mode = schema.get("unknown_keys", "ignore")
    if unknown_mode in ("warn", "warning", "error"):
        known = schema.get("known_keys")
        if known is None:
            known = set()
            for path in (schema.get("fields") or {}):
                known.add(split_path(path)[0])
            if version_spec:
                known.add(split_path(version_spec.get("path", "version"))[0])
        else:
            known = set(known)
        container = data
        prefix = ""
        if fmt == "tres" and isinstance(data, dict) \
                and "resource" not in known:
            container = data.get("resource", {})
            prefix = "resource."
        if isinstance(container, dict):
            severity = "error" if unknown_mode == "error" else "warning"
            for key in container:
                if key not in known:
                    findings.append(finding(
                        "GSD024", severity, "unknown key",
                        key=prefix + str(key)))
    return findings


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

MIGRATION_OPS = ("rename", "set_default", "set", "remove", "clamp", "coerce")


def _is_version_number(value):
    return not isinstance(value, bool) \
        and isinstance(value, (int, float)) and math.isfinite(value)


def validate_chain_shape(rules):
    """Validate a migration-chain rules object; return its steps.

    A chain is {"version_path": ..., "steps": [{"from": 1, "to": 2,
    "operations": [...]}, ...]}.  Each step must move forward
    (downgrade steps are refused), and two steps may not share a
    "from" version, so the path from any save version is never
    ambiguous.  Forward-only steps also make cycles impossible.
    """
    if "operations" in rules or "from_version" in rules \
            or "to_version" in rules:
        raise UsageError(
            "chain rules must not also carry 'operations', "
            "'from_version' or 'to_version'; put operations inside "
            "each step")
    _reject_draft_rules(rules)
    steps = rules.get("steps")
    if not isinstance(steps, list) or not steps:
        raise UsageError("chain rules 'steps' must be a non-empty array")
    seen_from = {}
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            raise UsageError("chain step #%d must be an object" % idx)
        if not _is_version_number(step.get("from")) \
                or not _is_version_number(step.get("to")):
            raise UsageError(
                "chain step #%d needs numeric 'from' and 'to' "
                "versions" % idx)
        if step["to"] <= step["from"]:
            raise UsageError(
                "chain step #%d does not move forward (%s -> %s); "
                "downgrade steps are not supported"
                % (idx, step["from"], step["to"]))
        if step["from"] in seen_from:
            raise UsageError(
                "chain has two steps from version %s (steps #%d and "
                "#%d); the migration path would be ambiguous"
                % (step["from"], seen_from[step["from"]], idx))
        seen_from[step["from"]] = idx
        _reject_draft_rules(step)
        # Reuse the single-step operation validation.
        validate_rules_shape({"operations": step.get("operations", [])})
    return steps


def _reject_draft_rules(rules):
    """Refuse inferred draft rules until a human reviews them.

    ``init-rules --from-diff`` marks its output ``"draft": true``;
    removing that field after review is the approval act, so there
    is deliberately no flag to bypass this.
    """
    if "draft" not in rules:
        return
    if rules["draft"] is True:
        raise UsageError(
            "rules are marked \"draft\": true (inferred by "
            "init-rules --from-diff); review every operation, fill "
            "in placeholder values, then remove the draft field "
            "before migrating")
    if rules["draft"] is not False:
        raise UsageError("rules 'draft' must be true or false")


def validate_rules_shape(rules):
    if not isinstance(rules, dict):
        raise UsageError("rules must be a JSON object")
    _reject_draft_rules(rules)
    if "steps" in rules:
        validate_chain_shape(rules)
        return rules
    operations = rules.get("operations", [])
    if not isinstance(operations, list):
        raise UsageError("rules 'operations' must be an array")
    for idx, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("op") not in MIGRATION_OPS:
            raise UsageError(
                "rules operation #%d has an unknown or missing 'op'" % idx)
        name = op["op"]
        if name == "rename" and not (op.get("from") and op.get("to")):
            raise UsageError("rename operation needs 'from' and 'to'")
        if name in ("set_default", "set", "remove", "clamp", "coerce") \
                and not op.get("path"):
            raise UsageError("%s operation needs 'path'" % name)
        if name in ("set_default", "set") and "value" not in op:
            raise UsageError("%s operation needs 'value'" % name)
        if name == "clamp" and op.get("min") is None \
                and op.get("max") is None:
            raise UsageError("clamp operation needs 'min' and/or 'max'")
        if name == "coerce" and op.get("to") not in (
                "integer", "number", "string", "boolean"):
            raise UsageError(
                "coerce operation 'to' must be integer, number, string "
                "or boolean")
    return rules


def _normalize_path(path, fmt):
    if fmt == "tres":
        parts = split_path(path)
        if parts and parts[0] != "resource":
            return "resource." + str(path)
    return str(path)


def _coerce(value, target):
    if target == "integer":
        if isinstance(value, bool):
            raise ValueError("boolean cannot be coerced to integer")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and math.isfinite(value):
            return int(value)
        if isinstance(value, str):
            return int(value.strip(), 10)
    elif target == "number":
        if isinstance(value, bool):
            raise ValueError("boolean cannot be coerced to number")
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            result = float(value.strip())
            if not math.isfinite(result):
                raise ValueError("coerced number is not finite")
            return result
    elif target == "string":
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return repr(value) if isinstance(value, float) else str(value)
    elif target == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in (
                "true", "false"):
            return value.strip().lower() == "true"
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value in (0, 1):
            return bool(value)
    raise ValueError("cannot coerce %s to %s" % (type_name(value), target))


def apply_migration(data, rules, fmt):
    """Return (new_data, changes, findings, fatal). Original untouched."""
    new_data = copy.deepcopy(data)
    changes = []
    findings = []
    fatal = False
    version_path = _normalize_path(rules.get("version_path", "version"), fmt)
    from_version = rules.get("from_version")
    to_version = rules.get("to_version")
    if from_version is not None:
        current = get_path(new_data, version_path)
        if current is _MISSING or isinstance(current, bool) \
                or current != from_version:
            findings.append(finding(
                "GSD025", "error",
                "save version does not match rules from_version; "
                "migration aborted", key=version_path))
            return new_data, changes, findings, True
    for op in rules.get("operations", []):
        name = op["op"]
        try:
            if name == "rename":
                src = _normalize_path(op["from"], fmt)
                dst = _normalize_path(op["to"], fmt)
                value = get_path(new_data, src)
                if value is _MISSING:
                    changes.append({"op": name, "from": src, "to": dst,
                                    "status": "skipped",
                                    "note": "source path not present"})
                    continue
                if get_path(new_data, dst) is not _MISSING:
                    raise ValueError("destination path already exists")
                set_path(new_data, dst, value)
                delete_path(new_data, src)
                changes.append({"op": name, "from": src, "to": dst,
                                "status": "applied"})
            elif name in ("set", "set_default"):
                path = _normalize_path(op["path"], fmt)
                if name == "set_default" \
                        and get_path(new_data, path) is not _MISSING:
                    changes.append({"op": name, "path": path,
                                    "status": "skipped",
                                    "note": "path already present"})
                    continue
                set_path(new_data, path, copy.deepcopy(op["value"]))
                changes.append({"op": name, "path": path,
                                "value": op["value"], "status": "applied"})
            elif name == "remove":
                path = _normalize_path(op["path"], fmt)
                if delete_path(new_data, path):
                    changes.append({"op": name, "path": path,
                                    "status": "applied"})
                else:
                    changes.append({"op": name, "path": path,
                                    "status": "skipped",
                                    "note": "path not present"})
            elif name == "clamp":
                path = _normalize_path(op["path"], fmt)
                value = get_path(new_data, path)
                if value is _MISSING:
                    entry = {"op": name, "path": path,
                             "status": "skipped",
                             "note": "path not present"}
                    if op.get("min") is not None:
                        entry["min"] = op["min"]
                    if op.get("max") is not None:
                        entry["max"] = op["max"]
                    changes.append(entry)
                    continue
                if isinstance(value, bool) \
                        or not isinstance(value, (int, float)):
                    raise ValueError("clamp target is not a number")
                clamped = value
                if op.get("min") is not None:
                    clamped = max(clamped, op["min"])
                if op.get("max") is not None:
                    clamped = min(clamped, op["max"])
                entry = {"op": name, "path": path, "status": "applied"}
                if op.get("min") is not None:
                    entry["min"] = op["min"]
                if op.get("max") is not None:
                    entry["max"] = op["max"]
                if clamped != value:
                    set_path(new_data, path, clamped)
                else:
                    entry["note"] = "already within bounds"
                changes.append(entry)
            elif name == "coerce":
                path = _normalize_path(op["path"], fmt)
                value = get_path(new_data, path)
                if value is _MISSING:
                    changes.append({"op": name, "path": path,
                                    "to": op["to"],
                                    "status": "skipped",
                                    "note": "path not present"})
                    continue
                set_path(new_data, path, _coerce(value, op["to"]))
                changes.append({"op": name, "path": path, "to": op["to"],
                                "status": "applied"})
        except (ValueError, TypeError) as exc:
            fatal = True
            key = op.get("path") or op.get("from")
            findings.append(finding(
                "GSD027", "error",
                "%s operation failed: %s" % (name, exc),
                key=_normalize_path(key, fmt) if key else None))
            break
    if not fatal and to_version is not None:
        current = get_path(new_data, version_path)
        if current is _MISSING or current != to_version:
            try:
                set_path(new_data, version_path, to_version)
                changes.append({"op": "set_version", "path": version_path,
                                "value": to_version, "status": "applied"})
            except ValueError as exc:
                fatal = True
                findings.append(finding(
                    "GSD027", "error",
                    "cannot set version field: %s" % exc, key=version_path))
    return new_data, changes, findings, fatal


def plan_chain(rules, current, target):
    """Return the ordered steps from current to target.

    target None means the latest version reachable from current.
    Gaps (no step leaves a needed version), downgrades and unknown
    starting versions are usage errors: the rules file does not
    describe a path for this save.
    """
    steps = rules["steps"]
    by_from = {step["from"]: step for step in steps}
    known = set(by_from) | {step["to"] for step in steps}
    if target is not None and target < current:
        raise UsageError(
            "--to-version %s is below the save version %s; "
            "downgrades are not supported" % (target, current))
    if current not in known:
        raise UsageError(
            "save version %s is not covered by the migration chain "
            "(known versions: %s)"
            % (current, ", ".join(str(v) for v in sorted(known))))
    planned = []
    version = current
    while target is None or version != target:
        step = by_from.get(version)
        if step is None:
            if target is None:
                break
            raise UsageError(
                "migration chain has a gap: no step leaves version "
                "%s on the way to %s" % (version, target))
        if target is not None and step["to"] > target:
            raise UsageError(
                "migration chain has a gap: step %s -> %s overshoots "
                "--to-version %s" % (step["from"], step["to"], target))
        planned.append(step)
        version = step["to"]
    return planned


def apply_chain(data, rules, fmt, target=None):
    """Apply chain steps in memory.

    Return (new_data, changes, findings, fatal, chain_report).
    chain_report is None when the save version cannot be read (a
    GSD025 finding, exit 1); graph problems raise UsageError.
    """
    version_path = _normalize_path(rules.get("version_path", "version"),
                                   fmt)
    current = get_path(data, version_path)
    if current is _MISSING or not _is_version_number(current):
        return copy.deepcopy(data), [], [finding(
            "GSD025", "error",
            "save version field is missing or not a number; "
            "migration chain aborted", key=version_path)], True, None
    planned = plan_chain(rules, current, target)
    new_data = copy.deepcopy(data)
    changes = []
    findings = []
    step_reports = []
    fatal = False
    for step in planned:
        step_rules = {
            "version_path": step.get(
                "version_path", rules.get("version_path", "version")),
            "from_version": step["from"],
            "to_version": step["to"],
            "operations": step.get("operations", []),
        }
        new_data, step_changes, step_findings, fatal = apply_migration(
            new_data, step_rules, fmt)
        for change in step_changes:
            change["step_from"] = step["from"]
            change["step_to"] = step["to"]
        changes.extend(step_changes)
        findings.extend(step_findings)
        step_reports.append({
            "from": step["from"], "to": step["to"],
            "applied": len([c for c in step_changes
                            if c["status"] == "applied"]),
            "skipped": len([c for c in step_changes
                            if c["status"] == "skipped"]),
        })
        if fatal:
            break
    reached = step_reports[-1]["to"] if step_reports else current
    chain_report = {
        "from_version": current,
        "to_version": target if target is not None else reached,
        "steps": step_reports,
    }
    return new_data, changes, findings, fatal, chain_report


def serialize_save(data, fmt, extra=None):
    if fmt == "json":
        if extra and extra.get("json_from_native"):
            data = _encode_from_native(data)
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if fmt == "config":
        chunks = []
        for section, bucket in data.items():
            if not isinstance(bucket, dict):
                continue
            lines = []
            if section:
                lines.append("[%s]" % section)
            for key, value in bucket.items():
                lines.append("%s = %s" % (key, serialize_variant(value)))
            chunks.append("\n".join(lines))
        return "\n\n".join(c for c in chunks if c) + "\n"
    if fmt == "tres":
        extra = extra or {}
        lines = list(extra.get("lines") or [])
        spans = extra.get("resource_spans") or []
        resource = data.get("resource", {}) if isinstance(data, dict) else {}
        span_by_key = {}
        for span in spans:
            span_by_key.setdefault(span["key"], []).append(span)
        replaced = {}
        removed = set()
        for key, key_spans in span_by_key.items():
            if key not in resource:
                for span in key_spans:
                    removed.update(range(span["start"], span["end"] + 1))
            else:
                first = key_spans[0]
                replaced[first["start"]] = "%s = %s" % (
                    key, serialize_variant(resource[key]))
                removed.update(range(first["start"] + 1, first["end"] + 1))
                for span in key_spans[1:]:
                    removed.update(range(span["start"], span["end"] + 1))
        out = []
        for idx, line in enumerate(lines):
            if idx in replaced:
                out.append(replaced[idx])
            elif idx in removed:
                continue
            else:
                out.append(line)
        new_keys = [k for k in resource if k not in span_by_key]
        if new_keys:
            insert_at = extra.get("resource_end")
            if insert_at is None:
                insert_at = len(out)
            else:
                # resource_end counts original lines; adjust for removals
                # before it.
                insert_at -= sum(1 for i in removed if i < insert_at)
                insert_at = max(0, min(insert_at, len(out)))
            additions = ["%s = %s" % (k, serialize_variant(resource[k]))
                         for k in new_keys]
            out[insert_at:insert_at] = additions
        return "\n".join(out) + "\n"
    raise UsageError("cannot serialize format %s" % fmt)


# ---------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------

def triage_candidates(results, schema):
    """Score candidates. Deterministic; see README for the rubric."""
    mtimes = [r["mtime"] for r in results]
    newest = max(mtimes) if mtimes else 0
    oldest = min(mtimes) if mtimes else 0
    candidates = []
    for index, result in enumerate(results):
        reasons = []
        score = 0
        errors = [f for f in result["findings"] if f["severity"] == "error"]
        schema_errors = [f for f in errors
                         if f["code"] in ("GSD020", "GSD021", "GSD022",
                                          "GSD023", "GSD024", "GSD025",
                                          "GSD026")]
        if result["parse_ok"]:
            score += 40
            reasons.append("parses cleanly (+40)")
        else:
            reasons.append("does not parse (+0)")
        if schema is not None:
            if result["parse_ok"] and not schema_errors:
                score += 25
                reasons.append("passes schema (+25)")
            elif result["parse_ok"]:
                score += 10
                reasons.append("parses but fails schema (+10)")
            else:
                reasons.append("schema not checked, parse failed (+0)")
        else:
            data = result["data"]
            if isinstance(data, dict) and data:
                score += 25
                reasons.append(
                    "structural completeness, no schema given (+25)")
            elif result["parse_ok"] and data not in (None, {}, [], ""):
                score += 15
                reasons.append(
                    "structural completeness, no schema given (+15)")
            elif result["parse_ok"]:
                score += 5
                reasons.append("parses but is nearly empty (+5)")
            else:
                reasons.append("no usable structure (+0)")
        size = result["size"]
        if size == 0:
            reasons.append("empty file (+0)")
        elif size < 2:
            score += 5
            reasons.append("suspiciously tiny file (+5)")
        elif size > DEFAULT_MAX_MB * 1024 * 1024:
            score += 5
            reasons.append("unusually large file (+5)")
        else:
            score += 15
            reasons.append("non-empty, plausible size (+15)")
        if newest == oldest:
            recency = 10
        else:
            recency = round(10 * (result["mtime"] - oldest)
                            / (newest - oldest))
        score += recency
        reasons.append("recency among candidates (+%d)" % recency)
        if is_tmp_name(result["path"]):
            reasons.append("temporary .tmp file, may be a partial "
                           "write (+0)")
        else:
            score += 10
            reasons.append("not a temporary file name (+10)")
        checksum_status = result.get("checksum", {}).get(
            "status", "absent")
        if checksum_status == "match":
            reasons.append("checksum sidecar matches (+0)")
        elif checksum_status == "mismatch":
            reasons.append("checksum mismatch with sidecar (+0)")
        elif checksum_status in ("malformed", "unreadable"):
            reasons.append("checksum sidecar could not be verified (+0)")
        if result["parse_ok"] and not errors and score >= 70:
            verdict = "viable"
        elif result["parse_ok"] and score >= 40:
            verdict = "questionable"
        else:
            verdict = "unusable"
        candidate = {
            "path": result["path"], "format": result["format"],
            "score": score, "verdict": verdict, "reasons": reasons,
            "size": size, "mtime": result["mtime"],
            "checksum": result.get("checksum",
                                   {"status": "absent", "sidecars": []}),
            "findings": result["findings"],
            "_index": index,
        }
        binary = (result.get("extra") or {}).get("binary_resource")
        if binary is not None:
            candidate["binary_resource"] = binary
        candidates.append(candidate)
    candidates.sort(key=lambda c: (
        -c["score"],
        CHECKSUM_RANK.get(c["checksum"]["status"], 1),
        -c["mtime"], c["path"]))
    for idx, cand in enumerate(candidates, 1):
        cand["rank"] = idx
    return candidates


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def summarize(results):
    counts = {"files": len(results), "errors": 0, "warnings": 0,
              "infos": 0, "suppressed": 0}
    for result in results:
        for item in result["findings"]:
            counts[item["severity"] + "s"] += 1
        counts["suppressed"] += len(result.get("suppressed", []))
    return counts


def _public_findings(findings):
    """Findings without internal bookkeeping keys (e.g. _order)."""
    return [{k: v for k, v in item.items() if not k.startswith("_")}
            for item in findings]


def file_report(result):
    report = {
        "path": result["path"],
        "format": result["format"],
        "ok": not any(f["severity"] == "error"
                      for f in result["findings"]),
        "checksum": result.get("checksum",
                               {"status": "absent", "sidecars": []}),
        "findings": _public_findings(result["findings"]),
        "suppressed": _public_findings(result.get("suppressed", [])),
    }
    binary = (result.get("extra") or {}).get("binary_resource")
    if binary is not None:
        report["binary_resource"] = binary
    store_var = (result.get("extra") or {}).get("store_var")
    if store_var is not None:
        report["store_var"] = store_var
    return report


# ---------------------------------------------------------------------------
# Baseline suppression (check only)
#
# A baseline records known findings so CI can fail only on new ones.  The
# suppression key is (normalized path, code, key) as a multiset: line and
# message are excluded because save contents change often.  An entry does
# not suppress a finding whose severity rose above the recorded one.
# Baseline files hold only path/code/key/severity — never save values,
# messages, or digests.  Intended for CI fixtures and legacy saves; using
# one on a real player's save can hide corruption (see README).
# ---------------------------------------------------------------------------

def _baseline_path(path):
    """Normalize a path for baseline storage/comparison.

    Paths under the working directory become relative POSIX paths (so an
    absolute invocation still matches a repository-relative baseline and
    no user name leaks into the baseline file); other paths keep their
    given form with POSIX separators.
    """
    text = str(path)
    if os.path.isabs(text):
        try:
            rel = os.path.relpath(text)
        except ValueError:
            rel = None
        if rel and rel != ".." and not rel.startswith(".." + os.sep):
            return os.path.normpath(rel).replace(os.sep, "/")
        return text.replace("\\", "/")
    return os.path.normpath(text).replace(os.sep, "/")


def _baseline_key(path):
    """Comparison key for a baseline path.

    ``os.path.normcase`` folds case (and separators) on Windows, so a
    baseline recorded as ``Save.json`` still matches a run naming
    ``save.json``; on POSIX it is the identity.  Only the comparison
    key is folded — the stored/displayed path keeps its given form.
    """
    return os.path.normcase(_baseline_path(path))


def load_baseline(path):
    """Load and strictly validate a baseline file; UsageError if bad."""
    data = load_json_file(path, "baseline")
    if not isinstance(data, dict):
        raise UsageError("baseline must be a JSON object: %s" % path)
    if set(data) - {"tool", "version", "findings"}:
        raise UsageError("baseline has unknown fields: %s" % path)
    if data.get("tool") != TOOL:
        raise UsageError("baseline tool is not %s: %s" % (TOOL, path))
    if not isinstance(data.get("version"), str) or not data["version"]:
        raise UsageError("baseline version must be a string: %s" % path)
    entries = data.get("findings")
    if not isinstance(entries, list):
        raise UsageError("baseline findings must be a list: %s" % path)
    cleaned = []
    for entry in entries:
        if not isinstance(entry, dict) \
                or set(entry) != {"path", "code", "key", "severity"}:
            raise UsageError(
                "baseline findings need path/code/key/severity: %s" % path)
        if not all(isinstance(entry[field], str)
                   for field in ("path", "code", "key", "severity")) \
                or not entry["path"] or not entry["code"] \
                or entry["severity"] not in SEVERITY_RANK:
            raise UsageError("invalid baseline finding entry: %s" % path)
        cleaned.append({
            "path": _baseline_path(entry["path"]),
            "code": entry["code"],
            "key": entry["key"],
            "severity": entry["severity"],
        })
    return cleaned


def apply_baseline(results, entries):
    """Split findings into active/suppressed; return stale entry count.

    Each entry suppresses at most one finding (multiset).  A finding
    whose severity rose above every matching entry stays active, but the
    entry still counts as matched (not stale).  GSD038 is never
    suppressed.  Original finding order is kept in ``_order`` so SARIF
    fingerprints do not depend on baseline use.
    """
    pool = {}
    for idx, entry in enumerate(entries):
        pool.setdefault((_baseline_key(entry["path"]), entry["code"],
                         entry["key"]), []).append(idx)
    used = [False] * len(entries)
    pending = []  # (result, finding) not suppressed in the first pass
    for result in results:
        result["suppressed"] = []
        active = []
        norm = _baseline_key(result["path"])
        for order, item in enumerate(result["findings"]):
            item["_order"] = order
            chosen = None
            if item["code"] != "GSD038":
                candidates = [i for i in pool.get(
                    (norm, item["code"], item.get("key", "")), [])
                    if not used[i]
                    and SEVERITY_RANK[entries[i]["severity"]]
                    >= SEVERITY_RANK[item["severity"]]]
                if candidates:
                    # Lowest sufficient severity, so a higher entry stays
                    # available for a later, more severe duplicate.
                    chosen = min(candidates, key=lambda i: (
                        SEVERITY_RANK[entries[i]["severity"]], i))
            if chosen is None:
                active.append(item)
                pending.append((norm, item))
            else:
                used[chosen] = True
                result["suppressed"].append(item)
        result["findings"] = active
    # Second pass: a severity-escalated match is not a stale entry.
    for norm, item in pending:
        if item["code"] == "GSD038":
            continue
        for idx in pool.get((norm, item["code"], item.get("key", "")), []):
            if not used[idx]:
                used[idx] = True
                break
    return used.count(False)


def _same_file(path_a, path_b):
    if os.path.abspath(path_a) == os.path.abspath(path_b):
        return True
    try:
        return os.path.exists(path_a) and os.path.exists(path_b) \
            and os.path.samefile(path_a, path_b)
    except OSError:
        return False


def _replace_with_retry(src, dst):
    """os.replace with a short retry on PermissionError.

    On Windows the destination can be transiently locked by the
    game, an antivirus scanner, or the search indexer; a few short
    retries ride that out instead of failing the whole write.  Other
    errors propagate immediately.
    """
    delay = 0.01
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(delay)
            delay *= 2


def _is_own_baseline(path):
    """True for a baseline written by any version of this tool."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return False
    return (isinstance(data, dict) and data.get("tool") == TOOL
            and isinstance(data.get("findings"), list))


def check_baseline_target(path, force=False):
    """Refuse to replace a file that is not an earlier baseline.

    A mistyped path could name any save or project file; only a new
    path, an empty file, or this tool's own baseline is written
    without --force.
    """
    if force or not os.path.isfile(path) or os.path.getsize(path) == 0:
        return
    if not _is_own_baseline(path):
        raise UsageError(
            "file already exists and is not a baseline of this tool "
            "(use --force to overwrite it): %s" % path)


def write_baseline(path, results, protected_paths):
    """Atomically write active+suppressed findings as a baseline.

    Refuses to overwrite an input save/schema file (including hard
    links), preserving the never-modify-originals rule.  GSD038 is
    never recorded.  Returns the number of recorded findings.
    """
    for protected in protected_paths:
        if protected and _same_file(path, protected):
            raise UsageError(
                "baseline output is an input file; originals are never "
                "modified, choose a different baseline path: %s" % path)
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise UsageError("baseline directory does not exist: %s" % parent)
    entries = []
    for result in results:
        norm = _baseline_path(result["path"])
        for item in result["findings"] + result.get("suppressed", []):
            if item["code"] == "GSD038":
                continue
            entries.append({
                "path": norm,
                "code": item["code"],
                "key": item.get("key", ""),
                "severity": item["severity"],
            })
    entries.sort(key=lambda e: (e["path"], e["code"], e["key"],
                                SEVERITY_RANK[e["severity"]]))
    payload = {"tool": TOOL, "version": __version__, "findings": entries}
    # ensure_ascii keeps surrogate paths round-trippable.
    text = json.dumps(payload, ensure_ascii=True, indent=2) + "\n"
    existed = os.path.exists(path)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", dir=parent,
                prefix=".godot-save-doctor-baseline-", delete=False) as fh:
            tmp_path = fh.name
            fh.write(text)
        _replace_with_retry(tmp_path, path)
        tmp_path = None
    except OSError as exc:
        raise UsageError("cannot write baseline %s: %s"
                         % (path, exc.strerror or exc))
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    print("note: %s %s (%d finding(s))" % (
        "overwrote" if existed else "wrote", _text_safe(path),
        len(entries)), file=sys.stderr)
    return len(entries)


def findings_lines(findings, indent="  "):
    lines = []
    for item in findings:
        where = ""
        if "line" in item:
            where += " line %d" % item["line"]
        if "key" in item:
            where += " key %s" % _text_safe(item["key"])
        lines.append("%s%s %s%s: %s" % (indent,
                                        item["severity"].upper(),
                                        item["code"], where,
                                        _text_safe(item["message"])))
    return lines


def print_findings(findings, indent="  "):
    for line in findings_lines(findings, indent):
        print(line)


def _github_escape(text, property_value=False):
    # Visible-escape controls/bidi first (CI logs are terminals);
    # CR/LF stay raw here so they become %0D/%0A below.
    text = (_text_safe(text, keep_crlf=True).replace("%", "%25")
            .replace("\r", "%0D").replace("\n", "%0A"))
    if property_value:
        text = text.replace(":", "%3A").replace(",", "%2C")
    return text


def print_github_annotations(results, summary, baseline=False,
                             discovered=None):
    """GitHub Actions workflow-command annotations, one per finding."""
    level = {"error": "error", "warning": "warning", "info": "notice"}
    for result in results:
        for item in result["findings"]:
            props = ["file=%s" % _github_escape(result["path"], True)]
            if "line" in item:
                props.append("line=%d" % item["line"])
            props.append("title=%s" % _github_escape(item["code"], True))
            message = item["message"]
            if "key" in item:
                message += " (key %s)" % item["key"]
            print("::%s %s::%s" % (level[item["severity"]],
                                   ",".join(props),
                                   _github_escape(message)))
    # Suppressed findings get no annotation (only new problems surface),
    # but their count is always shown when a baseline is in use.
    extra = ""
    if baseline or summary.get("suppressed"):
        extra = ", %d suppressed (baseline)" % summary.get("suppressed", 0)
    if discovered is not None:
        extra += ", %d discovered in directories" % discovered
    print("summary: %d file(s), %d error(s), %d warning(s), "
          "%d info(s)%s" % (summary["files"], summary["errors"],
                            summary["warnings"], summary["infos"], extra))


def _clean_text(text):
    """Replace lone surrogates so JSON output stays valid."""
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch
                   for ch in str(text))


def _sarif_uri(path):
    """Relative (when under cwd) percent-encoded URI for a save path.

    Absolute paths outside the working directory are kept as-is (still
    percent-encoded); no SRCROOT base is emitted, so a report does not
    leak a single absolute root for arbitrary save folders.
    """
    text = str(path).replace("\\", "/")
    if os.path.isabs(path):
        try:
            rel = os.path.relpath(path)
        except ValueError:
            rel = None
        if rel and not rel.startswith(".." + os.sep) and rel != "..":
            text = rel.replace(os.sep, "/")
    return quote(_clean_text(text), safe="/:._-~")


def render_sarif(results, summary):
    """SARIF 2.1.0 report for check findings. Save values never appear."""
    level = {"error": "error", "warning": "warning", "info": "note"}

    def combined(result):
        # Active+suppressed in original order, so fingerprints and rule
        # order do not depend on whether a baseline was applied.
        tagged = [(item, False) for item in result["findings"]]
        tagged += [(item, True)
                   for item in result.get("suppressed", [])]
        tagged.sort(key=lambda pair: pair[0].get("_order", 0))
        return tagged

    rule_order = []
    rule_level = {}
    for result in results:
        for item, _suppressed in combined(result):
            code = item["code"]
            if code not in rule_level:
                rule_order.append(code)
                rule_level[code] = item["severity"]
            elif SEVERITY_RANK[item["severity"]] > SEVERITY_RANK[rule_level[code]]:
                rule_level[code] = item["severity"]
    rules = []
    for code in rule_order:
        rules.append({
            "id": code,
            "name": code,
            "shortDescription": {
                "text": RULE_DESCRIPTIONS.get(code, code)},
            "defaultConfiguration": {"level": level[rule_level[code]]},
        })
    rule_index = {code: i for i, code in enumerate(rule_order)}
    sarif_results = []
    seen = {}
    for result in results:
        uri = _sarif_uri(result["path"])
        for item, suppressed in combined(result):
            key = item.get("key", "")
            ident = (item["code"], uri, key)
            seq = seen.get(ident, 0)
            seen[ident] = seq + 1
            fingerprint = hashlib.sha256(
                ("%s\0%s\0%s\0%d" % (item["code"], uri, key, seq))
                .encode("utf-8", "surrogatepass")).hexdigest()
            message = item["message"]
            if key:
                message += " (key %s)" % key
            line = item.get("line", 1)
            if not isinstance(line, int) or line < 1:
                line = 1
            entry = {
                "ruleId": item["code"],
                "ruleIndex": rule_index[item["code"]],
                "level": level[item["severity"]],
                "message": {"text": _clean_text(message)},
                "locations": [{
                    "physicalLocation": {
                        "artifactLocation": {"uri": uri},
                        "region": {"startLine": line},
                    },
                }],
                "partialFingerprints": {
                    "godotSaveDoctor/v1": fingerprint},
                "properties": {
                    "key": _clean_text(key),
                    "format": result["format"],
                },
            }
            if suppressed:
                entry["suppressions"] = [{
                    "kind": "external",
                    "status": "accepted",
                    "justification": "Suppressed by the %s baseline."
                                     % TOOL,
                }]
            sarif_results.append(entry)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": TOOL,
                "version": __version__,
                "informationUri":
                    "https://github.com/sik8h/godot-save-doctor",
                "rules": rules,
            }},
            "results": sarif_results,
            "properties": {"summary": summary},
        }],
    }


_HTML_CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--surface:#ffffff;
--surface-muted:#eceef2;--text:#1c1f24;--muted:#5b6270;--border:#c9ced8;
--error:#b3261e;--error-bg:#fbe9e7;--warning:#8a5a00;--warning-bg:#fff3d6;
--info:#175a9e;--info-bg:#e3eefb;--ok:#1e6b34;--ok-bg:#e2f2e5;
--accent:#175a9e}
@media (prefers-color-scheme:dark){:root{--bg:#14161a;--surface:#1e2127;
--surface-muted:#262a32;--text:#e8eaee;--muted:#a7adb9;--border:#3a404c;
--error:#ff9d94;--error-bg:#3d1d1a;--warning:#ffd479;--warning-bg:#3a2f14;
--info:#93c2f5;--info-bg:#1a2c42;--ok:#8fd6a2;--ok-bg:#17301f;
--accent:#93c2f5}}
*{box-sizing:border-box}
body{margin:0;padding:1.5rem 1rem 3rem;background:var(--bg);color:var(--text);
font-family:system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.5}
main{max-width:72rem;margin:0 auto}
h1{font-size:1.5rem;margin:0 0 .25rem;overflow-wrap:anywhere}
h2{font-size:1.1rem;margin:0 0 .5rem;overflow-wrap:anywhere}
.sub{color:var(--muted);margin:0 0 1.25rem}
.cards{display:grid;gap:.75rem;margin:0 0 1.25rem;
grid-template-columns:repeat(auto-fit,minmax(min(10rem,100%),1fr))}
.card{background:var(--surface);border:1px solid var(--border);
border-radius:.5rem;padding:.75rem 1rem}
.card .num{display:block;font-size:1.6rem;font-weight:700}
.card .lbl{color:var(--muted)}
section.file,section.candidate{background:var(--surface);
border:1px solid var(--border);border-radius:.5rem;padding:1rem;
margin:0 0 1rem}
.meta{color:var(--muted);margin:0 0 .75rem;overflow-wrap:anywhere}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
overflow-wrap:anywhere}
.badge{display:inline-block;border:1px solid currentColor;border-radius:1rem;
padding:0 .55rem;font-size:.85em;font-weight:600;white-space:nowrap}
.badge.error{color:var(--error);background:var(--error-bg)}
.badge.warning{color:var(--warning);background:var(--warning-bg)}
.badge.info{color:var(--info);background:var(--info-bg)}
.badge.ok,.badge.viable{color:var(--ok);background:var(--ok-bg)}
.badge.questionable{color:var(--warning);background:var(--warning-bg)}
.badge.unusable{color:var(--error);background:var(--error-bg)}
.banner{border:1px solid var(--border);border-radius:.5rem;
background:var(--surface-muted);padding:1rem;margin:0 0 1.25rem;
overflow-wrap:anywhere}
.banner p{margin:.25rem 0}
table{border-collapse:collapse;width:100%}
caption{text-align:left;color:var(--muted);padding:0 0 .4rem}
th,td{border:1px solid var(--border);padding:.4rem .6rem;text-align:left;
vertical-align:top;overflow-wrap:anywhere}
thead th{background:var(--surface-muted)}
.none{color:var(--muted);margin:0}
.bar{height:.6rem;background:var(--surface-muted);border-radius:1rem;
overflow:hidden;margin:.4rem 0 .75rem}
.bar span{display:block;height:100%;background:var(--accent)}
ul.reasons{margin:.25rem 0 .75rem;padding-left:1.25rem}
details.suppressed{margin-top:.75rem}
.matrix-wrap{overflow-x:auto}
table.matrix{width:auto;min-width:100%}
details.suppressed summary{cursor:pointer;color:var(--muted)}
@media (max-width:40rem){
table,thead,tbody,tr,th,td{display:block}
thead{position:absolute;left:-9999px;top:-9999px}
tr{border:1px solid var(--border);margin:0 0 .6rem}
td{border:none;border-bottom:1px solid var(--border)}
td:last-child{border-bottom:none}
table.matrix{display:table}
table.matrix thead{display:table-header-group;position:static}
table.matrix tbody{display:table-row-group}
table.matrix tr{display:table-row;border:none}
table.matrix th,table.matrix td{display:table-cell;border:1px solid var(--border)}
table.matrix td::before{content:none}
td::before{content:attr(data-label);display:block;color:var(--muted);
font-size:.85em;font-weight:600}
}
@media print{
:root{--bg:#ffffff;--surface:#ffffff;--surface-muted:#ffffff;
--text:#000000;--muted:#333333;--border:#888888;--error:#000000;
--error-bg:#ffffff;--warning:#000000;--warning-bg:#ffffff;
--info:#000000;--info-bg:#ffffff;--ok:#000000;--ok-bg:#ffffff;
--accent:#000000}
body{padding:0}
section.file,section.candidate,.card,.banner{break-inside:avoid}
thead{display:table-header-group}
table{display:table}tbody{display:table-row-group}tr{display:table-row}
th,td{display:table-cell}
td::before{content:none}
.bar{border:1px solid var(--border)}
details.suppressed:not([open])>*:not(summary){display:block}
}
""".strip()

_BADGE_CLASSES = frozenset((
    "error", "warning", "info", "ok", "viable", "questionable",
    "unusable"))


def _esc(text):
    """Escape a dynamic string for HTML text/attribute contexts.

    Control characters, bidi overrides, and line/paragraph
    separators become visible escapes (as in text output) before
    markup escaping, so they cannot visually disguise report text.
    """
    return html.escape(_text_safe(text), quote=True)


def _badge(text, cls):
    if cls not in _BADGE_CLASSES:
        cls = "info"
    return '<span class="badge %s">%s</span>' % (cls, _esc(text))


def _checksum_text(checksum):
    """Human checksum status; digest values are never included."""
    status = checksum.get("status", "absent")
    sidecars = checksum.get("sidecars", [])
    if status == "absent":
        return "checksum: no sidecar"
    if status == "off":
        return "checksum: not checked (--checksum off)"
    detail = ", ".join(
        "%s (%s, %s)" % (entry.get("file", ""), entry.get("algorithm", ""),
                          entry.get("status", ""))
        for entry in sidecars)
    return "checksum: %s%s" % (status, (" — " + detail) if detail else "")


def _store_var_text(meta):
    """Human store_var frame summary; values are never included."""
    return ("store_var: %d frame(s), root %s, %d value(s)"
            % (meta.get("frames", 0),
               ", ".join(meta.get("root_types") or []) or "none",
               meta.get("values", 0)))


def _html_findings_table(findings, caption):
    if not findings:
        return '<p class="none">No findings.</p>'
    rows = []
    for item in findings:
        severity = item["severity"]
        rows.append(
            "<tr>"
            '<td data-label="Severity">%s</td>'
            '<td data-label="Code"><code>%s</code></td>'
            '<td data-label="Line">%s</td>'
            '<td data-label="Key"><code>%s</code></td>'
            '<td data-label="Message">%s</td>'
            "</tr>" % (
                _badge(severity, severity),
                _esc(item["code"]),
                _esc(item["line"]) if "line" in item else "—",
                _esc(item["key"]) if "key" in item else "—",
                _esc(item["message"])))
    return (
        "<table><caption>%s</caption><thead><tr>"
        '<th scope="col">Severity</th><th scope="col">Code</th>'
        '<th scope="col">Line</th><th scope="col">Key</th>'
        '<th scope="col">Message</th></tr></thead>'
        "<tbody>%s</tbody></table>" % (_esc(caption), "".join(rows)))


def _html_cards(items):
    cards = "".join(
        '<div class="card"><span class="num">%s</span>'
        '<span class="lbl">%s</span></div>' % (_esc(value), _esc(label))
        for label, value in items)
    return '<div class="cards">%s</div>' % cards


def _html_shell(title, body):
    """Single-file HTML report: no JavaScript, no external resources."""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, '
        'initial-scale=1">\n'
        '<meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; style-src \'unsafe-inline\'">\n'
        "<title>%s</title>\n<style>\n%s\n</style>\n</head>\n<body>\n"
        "<main>\n%s\n</main>\n</body>\n</html>" % (
            _esc(title), _HTML_CSS, body))


def _html_suppressed(result):
    """Collapsed suppressed-findings section (expanded when printing)."""
    suppressed = result.get("suppressed", [])
    if not suppressed:
        return ""
    return (
        '<details class="suppressed"><summary>%d suppressed '
        "(baseline)</summary>%s</details>" % (
            len(suppressed),
            _html_findings_table(
                suppressed,
                "Suppressed findings for %s" % result["path"])))


def render_check_html(results, summary, baseline=False):
    """HTML check report. Deterministic; save values never appear."""
    parts = [
        "<h1>%s check report</h1>" % _esc(TOOL),
        '<p class="sub">%s %s · save values are never included in '
        "this report.</p>" % (_esc(TOOL), _esc(__version__)),
        _html_cards((
            ("files", summary["files"]),
            ("errors", summary["errors"]),
            ("warnings", summary["warnings"]),
            ("infos", summary["infos"]),
        ) + ((("suppressed (baseline)",
               summary.get("suppressed", 0)),)
             if baseline or summary.get("suppressed") else ())
        + ((("discovered in directories",
              summary["discovered_files"]),)
           if "discovered_files" in summary else ())),
    ]
    for result in results:
        report = file_report(result)
        status = "OK" if report["ok"] else "PROBLEMS"
        parts.append(
            '<section class="file"><h2><code>%s</code> %s</h2>'
            '<p class="meta">format: %s · %s</p>%s</section>' % (
                _esc(result["path"]),
                _badge(status, "ok" if report["ok"] else "error"),
                _esc(result["format"] + (
                    " · " + _store_var_text(report["store_var"])
                    if report.get("store_var") else "")),
                _esc(_checksum_text(report["checksum"])),
                _html_findings_table(
                    result["findings"],
                    "Findings for %s" % result["path"])
                + _html_suppressed(result)))
    return _html_shell("%s check report" % TOOL, "\n".join(parts))


def render_triage_html(candidates, recommended, summary, shown=None):
    """HTML triage report. Ranking only; nothing is modified/restored.

    ``candidates`` is the full ranked list (verdict counts and the
    recommendation come from it); ``shown`` limits which candidate
    cards are rendered when --top truncates the display.
    """
    if shown is None:
        shown = candidates
    counts = {"viable": 0, "questionable": 0, "unusable": 0}
    for cand in candidates:
        if cand["verdict"] in counts:
            counts[cand["verdict"]] += 1
    if recommended:
        banner = ("<p>Recommended candidate: <code>%s</code></p>"
                  % _esc(recommended))
    else:
        banner = "<p>No usable recovery candidate found.</p>"
    banner += ("<p>triage does not modify or restore files; review "
               "before replacing anything.</p>")
    parts = [
        "<h1>%s triage report</h1>" % _esc(TOOL),
        '<p class="sub">%s %s · save values are never included in '
        "this report.</p>" % (_esc(TOOL), _esc(__version__)),
        _html_cards((
            ("candidates", summary.get("candidates_total",
                                       len(candidates))),
            ("viable", counts["viable"]),
            ("questionable", counts["questionable"]),
            ("unusable", counts["unusable"]),
        ) + ((("shown", summary["candidates_shown"]),
              ("omitted", summary["candidates_omitted"]))
             if summary.get("candidates_omitted") else ())),
        '<div class="banner">%s</div>' % banner,
    ]
    for cand in shown:
        score = max(0, min(100, int(cand["score"])))
        mtime = datetime.datetime.fromtimestamp(
            cand["mtime"], datetime.timezone.utc).isoformat()
        reasons = "".join("<li>%s</li>" % _esc(reason)
                          for reason in cand["reasons"])
        parts.append(
            '<section class="candidate"><h2>#%d <code>%s</code> %s</h2>'
            '<p class="meta">score: %d / 100 · format: %s · '
            "size: %d bytes · modified: %s · %s</p>"
            '<div class="bar" aria-hidden="true">'
            '<span style="width:%d%%"></span></div>'
            '<ul class="reasons">%s</ul>%s</section>' % (
                cand["rank"], _esc(cand["path"]),
                _badge(cand["verdict"], cand["verdict"]),
                cand["score"], _esc(cand["format"]), cand["size"],
                _esc(mtime), _esc(_checksum_text(cand["checksum"])),
                score, reasons,
                _html_findings_table(
                    cand["findings"],
                    "Findings for %s" % cand["path"])))
    return _html_shell("%s triage report" % TOOL, "\n".join(parts))


def fail_reached(results, fail_on):
    if fail_on == "never":
        return False
    threshold = SEVERITY_RANK[fail_on]
    return any(SEVERITY_RANK[f["severity"]] >= threshold
               for r in results for f in r["findings"])


SCHEMA_TEMPLATE = {
    "root_type": "object",
    "version": {"path": "version", "expected": 2},
    "fields": {
        "player.name": {"type": "string", "required": True,
                        "min_length": 1},
        "player.hp": {"type": "number", "min": 0, "max": 9999},
        "mode": {"type": "string", "enum": ["story", "hard"]},
        "inventory": {"type": "array", "min_items": 0},
    },
    "unknown_keys": "warn",
    "known_keys": ["version", "player", "mode", "inventory", "coins",
                   "settings", "level"],
}

RULES_TEMPLATE = {
    "from_version": 1,
    "to_version": 2,
    "version_path": "version",
    "operations": [
        {"op": "rename", "from": "gold", "to": "coins"},
        {"op": "set_default", "path": "settings.volume", "value": 0.8},
        {"op": "set", "path": "mode", "value": "story"},
        {"op": "remove", "path": "legacy_flag"},
        {"op": "clamp", "path": "player.hp", "min": 0, "max": 9999},
        {"op": "coerce", "path": "level", "to": "integer"},
    ],
}


# Only keys valid for every command, so the template works as-is with
# check, migrate and triage.  Command-specific keys (schema, fail_on,
# baseline, rules) are documented in the README.
CONFIG_TEMPLATE = {
    "input_format": "auto",
    "format": "text",
    "checksum": "auto",
    "max_file_mb": 16,
    "project_root": ".",
}

# Config key -> (args attribute, kind, choices).  Kinds: "path" (string,
# resolved relative to the config file), "enum", "number", "list"
# (list of non-empty strings), "bool", "pos_int", "nonneg_int".
_CONFIG_COMMON = {
    "input_format": ("input_format", "enum",
                     ("auto", "json", "config", "tres")),
    "checksum": ("checksum", "enum", ("auto", "off")),
    "max_file_mb": ("max_file_mb", "number", None),
    "project_root": ("project_root", "path", None),
}
# Directory-scan keys (check/triage/report; migrate takes one file).
_CONFIG_SCAN = {
    "exclude": ("exclude", "list", None),
    "include_hidden": ("include_hidden", "bool", None),
    "max_files": ("max_files", "pos_int", None),
    "max_total_mb": ("max_total_mb", "number", None),
}
CONFIG_SPECS = {
    # check: the --watch options are deliberately absent, so a
    # config file cannot start a long-running watch (unknown-key
    # usage error), the same rule that keeps write actions and
    # diff --show-values CLI-only.
    # check alone accepts store-var (stage 1); every other
    # command keeps the text formats, so a config file cannot
    # route binary Variant frames into migrate/diff/triage.
    "check": dict(_CONFIG_COMMON, **_CONFIG_SCAN,
                  input_format=("input_format", "enum",
                                ("auto", "json", "config", "tres",
                                 "store-var")),
                  schema=("schema", "path", None),
                  format=("format", "enum",
                          ("text", "json", "github", "sarif", "html")),
                  fail_on=("fail_on", "enum",
                           ("error", "warning", "never")),
                  baseline=("baseline", "path", None)),
    "migrate": dict(_CONFIG_COMMON,
                    rules=("rules", "path", None),
                    schema=("schema", "path", None),
                    to_version=("to_version", "version", None),
                    format=("format", "enum", ("text", "json"))),
    "triage": dict(_CONFIG_COMMON, **_CONFIG_SCAN,
                   schema=("schema", "path", None),
                   format=("format", "enum", ("text", "json", "html")),
                   top=("top", "nonneg_int", None)),
    "report": dict(_CONFIG_COMMON, **_CONFIG_SCAN,
                   schema=("schema", "path", None),
                   format=("format", "enum", ("text", "json", "html"))),
    "cloud-check": dict(_CONFIG_COMMON, **_CONFIG_SCAN,
                        schema=("schema", "path", None),
                        format=("format", "enum",
                                ("text", "json", "html"))),
    # migrate-batch is preview-only: there is no output option at
    # all, so a config file cannot turn it into a write either.
    "migrate-batch": dict(_CONFIG_COMMON, **_CONFIG_SCAN,
                          rules=("rules", "path", None),
                          schema=("schema", "path", None),
                          to_version=("to_version", "version", None),
                          expect_versions=("expect_versions",
                                           "version_list", None),
                          determinism_check=("determinism_check",
                                             "bool", None),
                          format=("format", "enum",
                                  ("text", "json"))),
    # diff: --show-values is deliberately absent, so a config file
    # cannot enable value printing (unknown-key usage error), the
    # same rule that keeps write actions CLI-only.
    "diff": dict(_CONFIG_COMMON,
                 format=("format", "enum", ("text", "json")),
                 input_format_old=("input_format_old", "enum",
                                   ("auto", "json", "config", "tres")),
                 input_format_new=("input_format_new", "enum",
                                   ("auto", "json", "config", "tres")),
                 ignore=("ignore", "list", None),
                 max_changes=("max_changes", "nonneg_int", None),
                 stat=("stat", "bool", None),
                 exit_zero=("exit_zero", "bool", None),
                 strict_number_types=("strict_number_types", "bool",
                                      None),
                 array_mode=("array_mode", "enum", DIFF_ARRAY_MODES)),
}
_CONFIG_DEFAULTS = {"input_format": "auto", "format": "text",
                    "fail_on": "error", "max_file_mb": DEFAULT_MAX_MB,
                    "checksum": "auto"}


def apply_config(args):
    """Merge --config values under CLI options (CLI wins).

    Configurable argparse options default to None so an explicit CLI
    value is distinguishable from an absent one.  Unknown keys, keys
    that do not belong to the command, and wrong types are usage
    errors.  Relative paths resolve against the config file folder.
    Write actions (--output/--force/--write-baseline) are CLI-only and
    cannot be set from a config file.
    """
    specs = CONFIG_SPECS.get(getattr(args, "command", None))
    if specs is None:
        return
    config = {}
    if getattr(args, "config", None):
        config = load_json_file(args.config, "config")
        if not isinstance(config, dict):
            raise UsageError("config must be a JSON object: %s"
                             % args.config)
        base = os.path.dirname(os.path.abspath(args.config))
        for key, value in config.items():
            if key not in specs:
                raise UsageError(
                    "config key %r is not valid for %s (valid keys: %s)"
                    % (key, args.command, ", ".join(sorted(specs))))
            attr, kind, choices = specs[key]
            if kind == "path":
                if not isinstance(value, str) or not value:
                    raise UsageError(
                        "config key %r must be a non-empty string" % key)
                if not os.path.isabs(value):
                    value = os.path.normpath(os.path.join(base, value))
            elif kind == "enum":
                if value not in choices:
                    raise UsageError(
                        "config key %r must be one of: %s"
                        % (key, ", ".join(choices)))
            elif kind == "number":
                if isinstance(value, bool) or \
                        not isinstance(value, (int, float)) or \
                        not math.isfinite(value) or value <= 0:
                    raise UsageError(
                        "config key %r must be a positive number" % key)
                value = float(value)
            elif kind == "list":
                if not isinstance(value, list) or not all(
                        isinstance(item, str) and item
                        for item in value):
                    raise UsageError(
                        "config key %r must be a list of non-empty "
                        "strings" % key)
                value = list(value)
            elif kind == "bool":
                if not isinstance(value, bool):
                    raise UsageError(
                        "config key %r must be true or false" % key)
            elif kind == "version":
                if not _is_version_number(value):
                    raise UsageError(
                        "config key %r must be a finite number" % key)
            elif kind == "version_list":
                if not isinstance(value, list) or not all(
                        _is_version_number(item) for item in value):
                    raise UsageError(
                        "config key %r must be a list of finite "
                        "numbers" % key)
                value = list(value)
            elif kind in ("pos_int", "nonneg_int"):
                minimum = 1 if kind == "pos_int" else 0
                if isinstance(value, bool) or \
                        not isinstance(value, int) or value < minimum:
                    raise UsageError(
                        "config key %r must be an integer >= %d"
                        % (key, minimum))
            config[key] = value
    for key, (attr, _kind, _choices) in specs.items():
        if getattr(args, attr, None) is None and key in config:
            setattr(args, attr, config[key])
    for attr, default in _CONFIG_DEFAULTS.items():
        if hasattr(args, attr) and getattr(args, attr) is None:
            setattr(args, attr, default)
    # Directory-scan defaults (check/triage/report).  CLI --exclude
    # replaces the config list rather than appending to it, because
    # apply_config only fills attributes the CLI left as None.
    if args.command in DEFAULT_MAX_FILES:
        if getattr(args, "exclude", None) is None:
            args.exclude = []
        if getattr(args, "include_hidden", None) is None:
            args.include_hidden = False
        if getattr(args, "max_files", None) is None:
            args.max_files = DEFAULT_MAX_FILES[args.command]
        if getattr(args, "max_total_mb", None) is None:
            args.max_total_mb = DEFAULT_MAX_TOTAL_MB
    if args.command == "diff":
        if getattr(args, "ignore", None) is None:
            args.ignore = []
        if getattr(args, "max_changes", None) is None:
            args.max_changes = 1000
        for attr in ("stat", "exit_zero", "strict_number_types"):
            if getattr(args, attr, None) is None:
                setattr(args, attr, False)
        if getattr(args, "array_mode", None) is None:
            args.array_mode = "index"
    if args.command == "migrate-batch":
        if getattr(args, "expect_versions", None) is None:
            args.expect_versions = []
        if getattr(args, "determinism_check", None) is None:
            args.determinism_check = False
    if args.command in ("migrate", "migrate-batch") \
            and not args.rules:
        raise UsageError("--rules is required (or set 'rules' in "
                         "--config)")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _stat_entry(path):
    try:
        st = os.stat(path)
    except OSError:
        return (path, None, None)
    return (path, st.st_size, st.st_mtime_ns)


def _watch_signature(args):
    """Snapshot of everything a check run reads, for change polls.

    Candidate files (directory expansion included, so files added
    or removed in a scanned directory count), their checksum
    sidecars, and the schema/baseline files (both re-read on every
    run).  The config file is read once at startup, so it is not
    part of the signature.  Only sizes and mtimes are compared;
    save contents are never read for polling.
    """
    expansion = expand_input_paths(
        args.paths, "check", input_format=args.input_format,
        exclude=args.exclude, include_hidden=args.include_hidden,
        max_files=args.max_files, max_total_mb=args.max_total_mb,
        protected_paths=[args.schema, args.config, args.baseline])
    entries = []
    for path in expansion["paths"]:
        entries.append(_stat_entry(path))
        if args.checksum != "off":
            for algo, _length in CHECKSUM_ALGOS:
                entries.append(_stat_entry(path + "." + algo))
    for protected in (args.schema, args.baseline):
        if protected:
            entries.append(_stat_entry(protected))
    return tuple(entries)


def _watch_signature_or_error(args):
    try:
        return _watch_signature(args)
    except UsageError as exc:
        # A deleted save or an emptied directory is a state worth
        # reporting once and then watching through, not a reason
        # to stop: the file may come back (atomic-save renames).
        return (("__watch_error__", str(exc), None),)


def cmd_check(args):
    watch = getattr(args, "watch", False)
    if not watch:
        if getattr(args, "watch_interval", None) is not None or \
                getattr(args, "watch_max_runs", None) is not None:
            raise UsageError(
                "--watch-interval and --watch-max-runs require "
                "--watch")
        return _run_check(args)
    if args.write_baseline:
        raise UsageError(
            "--watch cannot be combined with --write-baseline "
            "(recording a baseline is a one-shot action)")
    if args.format in ("sarif", "html"):
        raise UsageError(
            "--watch supports --format text, json and github "
            "(sarif/html reports are single documents, not a "
            "stream of runs)")
    # A shell that started us in the background may have set
    # SIGINT to be ignored, and Python inherits that; install
    # the default handler explicitly so Ctrl-C always stops
    # the watch as documented.
    try:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    except (ValueError, OSError):
        pass
    interval = args.watch_interval
    if interval is None:
        interval = 1.0
    max_runs = args.watch_max_runs or 0
    runs = 0
    last_code = 0

    def do_run():
        nonlocal runs, last_code
        runs += 1
        if args.format in ("text", "github"):
            print("watch: run %d at %s (Ctrl-C to stop)"
                  % (runs, datetime.datetime.now().strftime("%H:%M:%S")),
                  flush=True)
        try:
            last_code = _run_check(args, watch_run=runs)
        except UsageError as exc:
            if runs == 1:
                raise
            # Inputs vanished or became invalid mid-watch: report
            # and keep watching; they may come back.
            print("watch: error: %s" % _text_safe(exc), file=sys.stderr,
                  flush=True)
            last_code = 2
        sys.stdout.flush()

    try:
        baseline_sig = _watch_signature_or_error(args)
        do_run()
        if max_runs and runs >= max_runs:
            return last_code
        pending = None
        while True:
            time.sleep(interval)
            sig = _watch_signature_or_error(args)
            if sig == baseline_sig:
                pending = None
                continue
            if sig != pending:
                # First sight of a change: wait one more interval
                # so a save still being written (size/mtime still
                # moving) is not checked half-written.
                pending = sig
                continue
            baseline_sig = sig
            pending = None
            do_run()
            if max_runs and runs >= max_runs:
                return last_code
    except KeyboardInterrupt:
        print("watch: stopped", file=sys.stderr, flush=True)
        return 0


def _run_check(args, watch_run=None):
    schema = None
    if args.schema:
        schema = validate_schema_shape(load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    baseline_entries = None
    if args.baseline:
        baseline_entries = load_baseline(args.baseline)
    # Expand directories (and validate every input) before parsing.
    # Schema/config/baseline files inside a scanned directory are
    # auto-excluded from the candidates.
    expansion = expand_input_paths(
        args.paths, "check", input_format=args.input_format,
        exclude=args.exclude, include_hidden=args.include_hidden,
        max_files=args.max_files, max_total_mb=args.max_total_mb,
        protected_paths=[args.schema, args.config, args.baseline,
                         args.write_baseline])
    input_paths = expansion["paths"]
    if args.write_baseline:
        # Validate the target before checking, so a same-file mistake is
        # a usage error and nothing is written.  Writing over the
        # --baseline file itself is allowed (regeneration).
        for protected in list(input_paths) + [args.schema, args.config]:
            if protected and _same_file(args.write_baseline, protected):
                raise UsageError(
                    "baseline output is an input file; originals are "
                    "never modified, choose a different baseline path: %s"
                    % args.write_baseline)
        parent = os.path.dirname(os.path.abspath(args.write_baseline))
        if not os.path.isdir(parent):
            raise UsageError(
                "baseline directory does not exist: %s" % parent)
        check_baseline_target(args.write_baseline, args.force)
    results = []
    for path in input_paths:
        result = load_save(path, args.input_format, args.max_file_mb,
                           args.project_root, checksum=args.checksum)
        if schema is not None and result["parse_ok"]:
            result["findings"].extend(
                apply_schema(result["data"], schema, result["format"]))
        result["suppressed"] = []
        results.append(result)
    input_files = len(results)
    if baseline_entries is not None:
        stale = apply_baseline(results, baseline_entries)
        if stale:
            results.append({
                "path": args.baseline,
                "format": "baseline",
                "parse_ok": True,
                "checksum": {"status": "absent", "sidecars": []},
                "findings": [finding(
                    "GSD038", "info",
                    "baseline has %d stale entr%s that matched no "
                    "finding; regenerate it with --write-baseline"
                    % (stale, "y" if stale == 1 else "ies"))],
                "suppressed": [],
            })
    if args.write_baseline:
        write_baseline(args.write_baseline, results,
                       list(input_paths) + [args.schema, args.config])
    summary = summarize(results)
    summary["files"] = input_files
    summary.update(_scan_summary_fields(expansion))
    if args.format == "json":
        payload = {
            "tool": TOOL, "version": __version__, "command": "check",
            "files": [file_report(r) for r in results],
            "summary": summary,
        }
        if watch_run is not None:
            payload["watch_run"] = watch_run
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.format == "github":
        print_github_annotations(
            results, summary, baseline=bool(args.baseline),
            discovered=(expansion["discovered_files"]
                        if expansion["has_directory"] else None))
    elif args.format == "sarif":
        print(json.dumps(render_sarif(results, summary),
                         ensure_ascii=False, indent=2))
    elif args.format == "html":
        print(render_check_html(results, summary,
                                baseline=bool(args.baseline)))
    else:
        for result in results:
            status = "OK" if file_report(result)["ok"] else "PROBLEMS"
            print("%s [%s] %s" % (_text_safe(result["path"]),
                                  result["format"], status))
            store_var = (result.get("extra") or {}).get("store_var")
            if store_var is not None:
                print("  " + _store_var_text(store_var))
            print_findings(result["findings"])
        extra = ""
        if args.baseline or summary.get("suppressed"):
            extra = (", %d suppressed (baseline)"
                     % summary.get("suppressed", 0))
        if expansion["has_directory"]:
            extra += (", %d discovered in directories"
                      % expansion["discovered_files"])
        print("summary: %d file(s), %d error(s), %d warning(s), "
              "%d info(s)%s" % (summary["files"], summary["errors"],
                                summary["warnings"], summary["infos"],
                                extra))
    return 1 if fail_reached(results, args.fail_on) else 0



def render_migrate_report(args, result, ok, output_written, chain_report,
                          changes, findings, summary):
    """Render the migrate report to a string without printing.

    cmd_migrate renders before writing the output file, so a
    rendering failure can never leave a written output behind a
    failure exit code.
    """
    if args.format == "json":
        return json.dumps({
            "tool": TOOL, "version": __version__, "command": "migrate",
            "file": args.file, "format": result["format"], "ok": ok,
            "preview": output_written is None,
            "output": output_written,
            "chain": chain_report,
            "changes": changes, "findings": findings,
            "checksum": result["checksum"],
            "files": [{"path": args.file, "format": result["format"],
                       "ok": ok, "checksum": result["checksum"],
                       "findings": findings}],
            "summary": summary,
        }, ensure_ascii=False, indent=2)
    lines = []
    mode = "preview (nothing written)" if output_written is None \
        else "wrote %s" % _text_safe(output_written)
    lines.append("%s [%s] migrate %s" % (_text_safe(args.file),
                                         result["format"], mode))
    if chain_report is not None:
        if chain_report["steps"]:
            for step in chain_report["steps"]:
                lines.append("  step %s -> %s: %d applied, %d skipped"
                             % (step["from"], step["to"],
                                step["applied"], step["skipped"]))
        else:
            lines.append("  already at version %s; no steps to apply"
                         % chain_report["from_version"])
    for change in changes:
        if change["op"] == "rename":
            line = "  %s rename %s -> %s" % (
                change["status"], change.get("from", ""),
                change.get("to", ""))
        else:
            line = "  %s %s %s" % (change["status"], change["op"],
                                   change.get("path", ""))
            if "value" in change:
                line += " = %s" % json.dumps(change["value"],
                                             ensure_ascii=False)
            if change["op"] == "coerce" and "to" in change:
                line += " to %s" % change["to"]
            if change["op"] == "clamp":
                bounds = []
                if "min" in change:
                    bounds.append("min %s" % change["min"])
                if "max" in change:
                    bounds.append("max %s" % change["max"])
                if bounds:
                    line += " (%s)" % ", ".join(bounds)
        if change.get("note"):
            line += " [%s]" % change["note"]
        lines.append(_text_safe(line))
    lines.extend(findings_lines(findings))
    if not ok:
        lines.append("migration aborted; no file was written")
    return "\n".join(lines)


def cmd_migrate(args):
    rules = validate_rules_shape(load_json_file(args.rules, "rules"))
    schema = None
    if getattr(args, "schema", None):
        schema = validate_schema_shape(
            load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    result = load_save(args.file, args.input_format, args.max_file_mb,
                       args.project_root, checksum=args.checksum)
    findings = list(result["findings"])
    changes = []
    chain_report = None
    output_written = None
    fatal = not result["parse_ok"]
    if result["parse_ok"]:
        if "steps" in rules:
            new_data, changes, mig_findings, fatal, chain_report = \
                apply_chain(result["data"], rules, result["format"],
                            target=getattr(args, "to_version", None))
        else:
            if getattr(args, "to_version", None) is not None \
                    and args.to_version != rules.get("to_version"):
                raise UsageError(
                    "--to-version only selects a target for chain "
                    "rules (with 'steps'); these rules migrate to %s"
                    % rules.get("to_version"))
            new_data, changes, mig_findings, fatal = apply_migration(
                result["data"], rules, result["format"])
        findings.extend(mig_findings)
        if schema is not None and not fatal:
            # Validate the migrated result before anything is
            # written; schema errors abort the write.
            schema_findings = apply_schema(new_data, schema,
                                           result["format"])
            findings.extend(schema_findings)
            if any(f["severity"] == "error" for f in schema_findings):
                fatal = True
    else:
        new_data = None
    # Checksum findings are shown but never block a migration, and no
    # sidecar is created or updated for the output file.
    ok = not fatal and not any(
        f["severity"] == "error"
        and f["code"] not in ("GSD035", "GSD036", "GSD037")
        for f in findings)
    summary = summarize([{"findings": findings}])
    summary["changes"] = len([c for c in changes
                              if c["status"] == "applied"])
    if chain_report is not None:
        summary["steps"] = len(chain_report["steps"])
    # Render the whole report before writing anything: if rendering
    # ever failed, the exit code and the output file must not
    # disagree about whether the migration happened.
    planned_output = args.output if args.output and not fatal else None
    report = render_migrate_report(args, result, ok, planned_output,
                                   chain_report, changes, findings,
                                   summary)
    if args.output and not fatal:
        out_abs = os.path.abspath(args.output)
        if out_abs == os.path.abspath(args.file):
            raise UsageError(
                "output path is the original file; the original is "
                "never modified, choose a different output path")
        for protected in (args.rules, args.config,
                          getattr(args, "schema", None)):
            if protected and _same_file(args.output, protected):
                raise UsageError(
                    "output path is an input file; inputs are never "
                    "modified, choose a different output path")
        if os.path.exists(args.output):
            try:
                same = os.path.samefile(args.output, args.file)
            except OSError:
                same = False
            if same:
                raise UsageError(
                    "output path is the original file; the original is "
                    "never modified, choose a different output path")
            if not args.force:
                raise UsageError(
                    "output file already exists (use --force to "
                    "overwrite it): %s" % args.output)
        parent = os.path.dirname(out_abs)
        if not os.path.isdir(parent):
            raise UsageError("output directory does not exist: %s" % parent)
        text = serialize_save(new_data, result["format"], result["extra"])
        # Random exclusive temp file in the output directory, like
        # write_baseline: a predictable temp path could be planted
        # as a symlink to the original (or any input) and the write
        # would follow it, breaking the never-modify-originals rule.
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                    "w", encoding="utf-8", newline="\n", dir=parent,
                    prefix=".godot-save-doctor-migrate-",
                    delete=False) as fh:
                tmp_path = fh.name
                fh.write(text)
            _replace_with_retry(tmp_path, out_abs)
            tmp_path = None
        except OSError as exc:
            raise UsageError("cannot write output %s: %s"
                             % (args.output, exc.strerror or exc))
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        output_written = args.output
    elif args.output and fatal:
        # Validate the output path rules even when migration aborts, so a
        # same-path mistake is reported as usage error, but write nothing.
        if os.path.abspath(args.output) == os.path.abspath(args.file):
            raise UsageError(
                "output path is the original file; the original is "
                "never modified, choose a different output path")
    print(report)
    return 0 if ok else 1


def _gate_fingerprint(value):
    """Internal canonical form for the determinism gate.

    Compared between two previews of the same file and never
    printed: it is derived from save values, so printing it (or a
    hash of it) would leak a value fingerprint.
    """
    if isinstance(value, VariantValue):
        return ("variant", value.name,
                tuple(_gate_fingerprint(a) for a in value.args))
    if isinstance(value, dict):
        return ("dict", tuple(sorted(
            ((_gate_fingerprint(k), _gate_fingerprint(v))
             for k, v in value.items()), key=repr)))
    if isinstance(value, (list, tuple)):
        return ("list", tuple(_gate_fingerprint(v) for v in value))
    if isinstance(value, float):
        if math.isnan(value):
            return ("float", "nan")
        if math.isinf(value):
            return ("float", "inf" if value > 0 else "-inf")
        return ("float", value + 0.0)  # normalise -0.0
    if isinstance(value, (bytes, bytearray)):
        return ("bytes", bytes(value))
    return (type(value).__name__, value)


def _migrate_batch_preview(path, args, rules, schema):
    """Preview one file; returns (entry, internal fingerprint)."""
    result = load_save(path, args.input_format, args.max_file_mb,
                       args.project_root, checksum=args.checksum)
    findings = list(result["findings"])
    changes = []
    chain_report = None
    error = None
    new_data = None
    schema_status = "not_checked"
    schema_warnings = 0
    fatal = not result["parse_ok"]
    actual_version = None
    if result["parse_ok"]:
        version_path = _normalize_path(
            rules.get("version_path", "version"), result["format"])
        current = get_path(result["data"], version_path)
        if _is_version_number(current):
            actual_version = current
        try:
            if "steps" in rules:
                new_data, changes, mig_findings, fatal, \
                    chain_report = apply_chain(
                        result["data"], rules, result["format"],
                        target=getattr(args, "to_version", None))
            else:
                new_data, changes, mig_findings, fatal = \
                    apply_migration(result["data"], rules,
                                    result["format"])
            findings.extend(mig_findings)
        except UsageError as exc:
            # A version the chain does not cover is this file's
            # failure, not a batch usage error: the other saves
            # still get their previews.
            fatal = True
            error = str(exc)
            new_data = None
        if schema is not None and not fatal:
            schema_findings = apply_schema(
                new_data, schema, result["format"])
            findings.extend(schema_findings)
            schema_warnings = len([f for f in schema_findings
                                   if f["severity"] == "warning"])
            if any(f["severity"] == "error"
                   for f in schema_findings):
                fatal = True
                schema_status = "failed"
            else:
                schema_status = "passed"
    ok = not fatal and not any(
        f["severity"] == "error"
        and f["code"] not in ("GSD035", "GSD036", "GSD037")
        for f in findings)
    if chain_report is not None:
        from_version = chain_report["from_version"]
        to_version = chain_report["to_version"]
    elif "steps" in rules:
        from_version = actual_version
        to_version = getattr(args, "to_version", None)
    else:
        from_version = rules.get("from_version")
        to_version = rules.get("to_version")
    entry = {
        "path": path, "format": result["format"], "ok": ok,
        "version": actual_version,
        "from_version": from_version, "to_version": to_version,
        "applied": len([c for c in changes
                        if c["status"] == "applied"]),
        "skipped": len([c for c in changes
                        if c["status"] == "skipped"]),
        "schema_status": schema_status,
        "schema_warnings": schema_warnings,
        "deterministic": None,
        "chain": chain_report, "changes": changes,
        "findings": findings, "error": error,
        "checksum": result["checksum"],
    }
    fingerprint = _gate_fingerprint((
        ok, actual_version, from_version, to_version,
        schema_status, error, new_data, changes,
        [(f["code"], f["severity"], f.get("key")) for f in findings]))
    return entry, fingerprint


def cmd_migrate_batch(args):
    """Preview one migration over many saves; never writes.

    Each file is previewed independently: a parse failure, a
    version the rules do not cover, or a failed operation marks
    that file not-ok but never stops the rest of the batch.
    Exit code 0 only when every file previews cleanly, 1 when
    any file fails, 2 for usage errors (bad rules, missing
    inputs, scan limits) before any preview runs.

    Release fixture gate options layer on top for CI: --schema
    reports a per-file schema status, --expect-versions fails
    the batch when no fixture save is present at a listed
    version, and --determinism-check previews every file twice
    from a fresh read and fails when any result differs (the
    comparison fingerprint is internal and never printed).
    """
    rules = validate_rules_shape(load_json_file(args.rules, "rules"))
    schema = None
    if getattr(args, "schema", None):
        schema = validate_schema_shape(
            load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    if "steps" not in rules and getattr(args, "to_version", None) \
            is not None and args.to_version != rules.get("to_version"):
        raise UsageError(
            "--to-version only selects a target for chain "
            "rules (with 'steps'); these rules migrate to %s"
            % rules.get("to_version"))
    expansion = expand_input_paths(
        args.paths, "migrate-batch", input_format=args.input_format,
        exclude=args.exclude, include_hidden=args.include_hidden,
        max_files=args.max_files, max_total_mb=args.max_total_mb,
        protected_paths=[args.rules, args.schema, args.config])
    entries = []
    fingerprints = []
    for path in expansion["paths"]:
        entry, fingerprint = _migrate_batch_preview(
            path, args, rules, schema)
        entries.append(entry)
        fingerprints.append(fingerprint)
    determinism = {"checked": bool(args.determinism_check),
                   "runs": 2 if args.determinism_check else 1,
                   "stable": None, "unstable": []}
    if args.determinism_check:
        for index, path in enumerate(expansion["paths"]):
            _entry2, fingerprint2 = _migrate_batch_preview(
                path, args, rules, schema)
            stable = fingerprint2 == fingerprints[index]
            entries[index]["deterministic"] = stable
            if not stable:
                determinism["unstable"].append(path)
        determinism["stable"] = not determinism["unstable"]
    expected = sorted(set(args.expect_versions or []))
    present = sorted({e["version"] for e in entries
                      if e["version"] is not None})
    coverage = {
        "checked": bool(expected),
        "expected": expected,
        "present": present,
        "missing": [v for v in expected if v not in present],
        "unexpected": [v for v in present if v not in expected] if expected else [],
        "by_version": {str(v): len([e for e in entries
                                    if e["version"] == v])
                       for v in present},
        "unknown_version": len([e for e in entries
                                if e["version"] is None]),
    }
    schema_report = {
        "checked": schema is not None,
        "passed": len([e for e in entries
                       if e["schema_status"] == "passed"]),
        "failed": len([e for e in entries
                       if e["schema_status"] == "failed"]),
        "not_checked": len([e for e in entries
                            if e["schema_status"] == "not_checked"]),
        "warnings": sum(e["schema_warnings"] for e in entries),
    }
    summary = {
        "files": len(entries),
        "ok": len([e for e in entries if e["ok"]]),
        "failed": len([e for e in entries if not e["ok"]]),
        "applied": sum(e["applied"] for e in entries),
        "skipped": sum(e["skipped"] for e in entries),
    }
    gate_passed = summary["failed"] == 0 \
        and not coverage["missing"] \
        and determinism["stable"] is not False
    summary["gate"] = {
        "passed": gate_passed,
        "coverage": coverage,
        "determinism": determinism,
        "schema": schema_report,
    }
    summary.update(_scan_summary_fields(expansion))
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__,
            "command": "migrate-batch", "preview": True,
            "files": entries, "summary": summary,
        }, ensure_ascii=False, indent=2))
    else:
        for entry in entries:
            version = ""
            if entry["from_version"] is not None or \
                    entry["to_version"] is not None:
                version = " version %s -> %s" % (
                    entry["from_version"], entry["to_version"])
            print("%s [%s] %s%s: %d applied, %d skipped" % (
                _text_safe(entry["path"]), entry["format"],
                "OK" if entry["ok"] else "FAILED", version,
                entry["applied"], entry["skipped"]))
            if entry["error"]:
                print("  error: %s" % _text_safe(entry["error"]))
            print_findings(entry["findings"], indent="  ")
        extra = ""
        if expansion["has_directory"]:
            extra = ", %d discovered in directories" % \
                expansion["discovered_files"]
        print("summary: %d file(s), %d ok, %d failed, "
              "%d applied, %d skipped%s (preview only, "
              "nothing written)" % (
                  summary["files"], summary["ok"],
                  summary["failed"], summary["applied"],
                  summary["skipped"], extra))
        if coverage["checked"] or determinism["checked"] \
                or schema_report["checked"]:
            if coverage["checked"]:
                print("gate coverage: expected %s, present %s, "
                      "missing %s" % (
                          coverage["expected"], coverage["present"],
                          coverage["missing"] or "none"))
            if determinism["checked"]:
                print("gate determinism: %d run(s), %s" % (
                    determinism["runs"],
                    "stable" if determinism["stable"] else
                    "unstable: %s" % ", ".join(
                        _text_safe(p)
                        for p in determinism["unstable"])))
            if schema_report["checked"]:
                print("gate schema: %d passed, %d failed, "
                      "%d not checked, %d warning(s)" % (
                          schema_report["passed"],
                          schema_report["failed"],
                          schema_report["not_checked"],
                          schema_report["warnings"]))
            print("gate: %s" % ("PASS" if gate_passed else "FAIL"))
    return 0 if gate_passed else 1


def cmd_triage(args):
    schema = None
    if args.schema:
        schema = validate_schema_shape(load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    expansion = expand_input_paths(
        args.paths, "triage", input_format=args.input_format,
        exclude=args.exclude, include_hidden=args.include_hidden,
        max_files=args.max_files, max_total_mb=args.max_total_mb,
        protected_paths=[args.schema, args.config])
    results = []
    for path in expansion["paths"]:
        result = load_save(path, args.input_format, args.max_file_mb,
                           args.project_root, checksum=args.checksum)
        if schema is not None and result["parse_ok"]:
            result["findings"].extend(
                apply_schema(result["data"], schema, result["format"]))
        results.append(result)
    candidates = triage_candidates(results, schema)
    # Recommendation and exit code always use every candidate; --top
    # only limits how many are displayed.
    recommended = None
    if candidates and candidates[0]["verdict"] in ("viable", "questionable"):
        recommended = candidates[0]["path"]
    any_viable = any(c["verdict"] == "viable" for c in candidates)
    if args.top is not None:
        top = args.top
    elif expansion["has_directory"]:
        top = DEFAULT_TRIAGE_TOP
    else:
        top = 0
    shown = candidates[:top] if top else list(candidates)
    shown_results = [results[cand["_index"]] for cand in shown]
    for cand in candidates:
        cand.pop("_index", None)
    summary = summarize(results)
    summary["candidates_total"] = len(candidates)
    summary["candidates_shown"] = len(shown)
    summary["candidates_omitted"] = len(candidates) - len(shown)
    summary.update(_scan_summary_fields(expansion))
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "triage",
            "candidates": shown,
            "recommended": recommended,
            "files": [file_report(r) for r in shown_results],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    elif args.format == "html":
        print(render_triage_html(candidates, recommended, summary,
                                 shown=shown))
    else:
        for cand in shown:
            print("#%d %s [%s] score %d %s" % (
                cand["rank"], _text_safe(cand["path"]), cand["format"],
                cand["score"], cand["verdict"]))
            for reason in cand["reasons"]:
                print("    - %s" % _text_safe(reason))
            print_findings(cand["findings"], indent="    ")
        if summary["candidates_omitted"]:
            print("showing %d of %d candidates (%d omitted; "
                  "--top 0 shows all)"
                  % (summary["candidates_shown"],
                     summary["candidates_total"],
                     summary["candidates_omitted"]))
        if recommended:
            print("recommended candidate: %s" % _text_safe(recommended))
            print("review it before replacing anything; triage does not "
                  "modify or restore files")
        else:
            print("no usable recovery candidate found")
    return 0 if any_viable else 1


# ---------------------------------------------------------------------------
# Diff (diff OLD NEW)
#
# Semantic comparison by key path: whitespace, comments, key order and
# number spelling are not differences.  Changes are added / removed /
# changed / type_changed, with an added or removed subtree folded into
# one entry at its root.  Save values are never printed by default —
# only the path, kind and types (plus container sizes); --show-values
# is the explicit CLI-only opt-in and cannot be set from a config
# file.  ConfigFile sections align with JSON objects (player.hp), and
# .tres properties keep their resource. prefix, and ext/sub
# resource sections compare as ext_resource.<id>.<attribute> /
# sub_resource.<id>.<attribute>.  Arrays compare by
# index by default; --array-mode sequence instead aligns equal
# elements by an internal fingerprint (never printed) so insertions
# and deletions are reported in place, with an index fallback note
# when an array is too large for the sequence work caps.
# ---------------------------------------------------------------------------

_DIFF_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _diff_type(value):
    if isinstance(value, VariantValue):
        return "variant:%s" % value.name
    return type_name(value)


def _diff_size(value):
    if isinstance(value, dict):
        return len(value)
    if isinstance(value, list):
        return len(value)
    if isinstance(value, VariantValue):
        return len(value.args)
    return None


def _diff_path_text(segments):
    if not segments:
        return "$"
    parts = []
    for segment in segments:
        if isinstance(segment, int):
            parts.append("[%d]" % segment)
        elif _DIFF_IDENT_RE.match(segment) or (
                len(parts) == 1
                and segments[0] in ("ext_resource", "sub_resource")
                and re.match(r"^[A-Za-z0-9_]+$", segment)):
            # .tres ids usually start with a digit (1_abcd); keep
            # them dotted: ext_resource.1_abcd.path
            parts.append(("." if parts else "") + segment)
        else:
            parts.append("[%s]" % json.dumps(segment,
                                             ensure_ascii=False))
    return "".join(parts)


def _parse_ignore_pattern(pattern):
    """Parse an --ignore path into segments ('*' = one segment).

    Accepts dotted paths (player.hp), array indexes (inventory[2]),
    quoted keys (["a.b"]) and a bare $ for the root.  Raises
    UsageError for anything else.
    """
    text = pattern.strip()
    if not text:
        raise UsageError("invalid --ignore path: %r" % pattern)
    if text == "$":
        return []
    segments = []
    i = 0
    n = len(text)
    expect_segment = True
    while i < n:
        ch = text[i]
        if ch == ".":
            if expect_segment:
                raise UsageError("invalid --ignore path: %r" % pattern)
            expect_segment = True
            i += 1
            continue
        if ch == "[":
            end = text.find("]", i)
            if end < 0:
                raise UsageError("invalid --ignore path: %r" % pattern)
            inner = text[i + 1:end].strip()
            if inner == "*":
                segments.append("*")
            elif inner.isdigit():
                segments.append(int(inner))
            else:
                try:
                    key = json.loads(inner)
                except ValueError:
                    raise UsageError(
                        "invalid --ignore path: %r" % pattern)
                if not isinstance(key, str):
                    raise UsageError(
                        "invalid --ignore path: %r" % pattern)
                segments.append(key)
            i = end + 1
            expect_segment = False
            continue
        if not expect_segment:
            raise UsageError("invalid --ignore path: %r" % pattern)
        start = i
        while i < n and text[i] not in ".[":
            i += 1
        segment = text[start:i]
        if not segment or "]" in segment:
            raise UsageError("invalid --ignore path: %r" % pattern)
        segments.append(segment)
        expect_segment = False
    if expect_segment or not segments:
        raise UsageError("invalid --ignore path: %r" % pattern)
    return segments


def _diff_ignored(segments, patterns):
    for pattern in patterns:
        if len(pattern) > len(segments):
            continue
        if all(p == "*" or p == s
               for p, s in zip(pattern, segments)):
            return True
    return False


def _numbers_equal(old, new):
    if math.isnan(old) and math.isnan(new):
        return True
    return old == new


def _diff_record(changes, counters, segments, kind,
                 old=_MISSING, new=_MISSING):
    counters[kind] += 1
    if changes is None:
        # Count-only mode (report pair matrix): no path text, no
        # entry dict, no retained old/new values.
        return
    entry = {"path": _diff_path_text(segments),
             "path_segments": list(segments), "kind": kind}
    if old is not _MISSING:
        entry["old_type"] = _diff_type(old)
        size = _diff_size(old)
        if size is not None:
            entry["old_size"] = size
    if new is not _MISSING:
        entry["new_type"] = _diff_type(new)
        size = _diff_size(new)
        if size is not None:
            entry["new_size"] = size
    # Values ride along internally only; they are stripped before
    # printing unless --show-values was given.
    entry["_old"] = old
    entry["_new"] = new
    changes.append(entry)


def _diff_child(segments, segment):
    # segments is None in count-only mode, where paths are never
    # built; --ignore cannot be active then (report passes none).
    return None if segments is None else segments + [segment]


def _diff_ignore_may_apply_below(segments, patterns):
    """True when an --ignore pattern could match below segments."""
    for pattern in patterns:
        if len(pattern) <= len(segments):
            continue
        if all(p == "*" or p == s
               for p, s in zip(pattern, segments)):
            return True
    return False


def _diff_number_token(value):
    """Canonical bytes for a number under diff equality rules."""
    if isinstance(value, float):
        if math.isnan(value):
            return b"nan"
        if math.isinf(value):
            return b"inf" if value > 0 else b"-inf"
        if value.is_integer():
            return b"i" + str(int(value)).encode("ascii")
        return b"f" + struct.pack(">d", value)
    return b"i" + str(value).encode("ascii")


def _diff_fingerprint(value, options, segments=None):
    """Internal element fingerprint for sequence array alignment.

    Returns (digest, leaf_count).  The digest is a fixed-size hash of
    a canonical encoding that follows diff equality: dict key order
    does not matter, bool is distinct from int, int/float compare by
    numeric value unless --strict-number-types, NaN equals NaN, and
    Variant constructor/arguments are part of the value.  It is used
    only to align array elements and is never printed (the same
    no-value-digest rule as checksum sidecars).  leaf_count matches
    the unchanged counter diff_values would produce for an equal
    subtree with no --ignore patterns below it.
    """
    cacheable = isinstance(value, (dict, list, VariantValue))
    cache = options.setdefault("_fingerprint_cache", {})
    # Ignore patterns are path-based, so the same container at a
    # different path can fingerprint differently.
    cache_key = (id(value),
                 tuple(segments) if segments is not None else None)
    if cacheable and cache_key in cache:
        return cache[cache_key]
    hasher = hashlib.blake2b(digest_size=16)
    if value is None:
        hasher.update(b"0")
        leaf_count = 1
    elif isinstance(value, bool):
        hasher.update(b"1\x01" if value else b"1\x00")
        leaf_count = 1
    elif isinstance(value, (int, float)):
        if options["strict_number_types"]:
            # 1 and 1.0 must differ; -0.0/0.0 and NaN/NaN must not.
            if isinstance(value, float):
                hasher.update(b"f")
                if math.isnan(value):
                    hasher.update(b"nan")
                elif value == 0:
                    hasher.update(struct.pack(">d", 0.0))
                else:
                    hasher.update(struct.pack(">d", value))
            else:
                hasher.update(b"i" + str(value).encode("ascii"))
        else:
            hasher.update(b"n" + _diff_number_token(value))
        leaf_count = 1
    elif isinstance(value, str):
        raw = value.encode("utf-8", "surrogatepass")
        hasher.update(b"s" + len(raw).to_bytes(8, "little") + raw)
        leaf_count = 1
    elif isinstance(value, dict):
        pairs = []
        leaf_count = 0
        for key, item in value.items():
            child = segments + [key] if segments is not None else None
            if child is not None and \
                    _diff_ignored(child, options["ignore"]):
                continue
            key_digest, _key_leaves = _diff_fingerprint(key, options)
            item_digest, item_leaves = _diff_fingerprint(
                item, options, child)
            pairs.append((key_digest, item_digest))
            leaf_count += item_leaves
        hasher.update(b"d" + len(pairs).to_bytes(8, "little"))
        for key_digest, item_digest in sorted(pairs):
            hasher.update(key_digest)
            hasher.update(item_digest)
        if not value:
            leaf_count = 1
    elif isinstance(value, list):
        digests = []
        leaf_count = 0
        for index, item in enumerate(value):
            child = segments + [index] \
                if segments is not None else None
            if child is not None and \
                    _diff_ignored(child, options["ignore"]):
                continue
            item_digest, item_leaves = _diff_fingerprint(
                item, options, child)
            digests.append(item_digest)
            leaf_count += item_leaves
        hasher.update(b"l" + len(digests).to_bytes(8, "little"))
        for item_digest in digests:
            hasher.update(item_digest)
        if not value:
            leaf_count = 1
    elif isinstance(value, VariantValue):
        raw = value.name.encode("utf-8", "surrogatepass")
        hasher.update(b"v" + len(raw).to_bytes(8, "little") + raw)
        digests = []
        leaf_count = 0
        for index, arg in enumerate(value.args):
            child = segments + [index] \
                if segments is not None else None
            if child is not None and \
                    _diff_ignored(child, options["ignore"]):
                continue
            arg_digest, arg_leaves = _diff_fingerprint(
                arg, options, child)
            digests.append(arg_digest)
            leaf_count += arg_leaves
        hasher.update(len(digests).to_bytes(8, "little"))
        for arg_digest in digests:
            hasher.update(arg_digest)
        if not value.args:
            leaf_count = 1
    else:  # pragma: no cover - parsers produce only the types above
        raw = repr(value).encode("utf-8", "surrogatepass")
        hasher.update(b"u" + len(raw).to_bytes(8, "little") + raw)
        leaf_count = 1
    result = (hasher.digest(), leaf_count)
    if cacheable and len(cache) < DIFF_FINGERPRINT_CACHE_LIMIT:
        # Values stay reachable from the two parsed roots for the
        # whole diff, so id() keys cannot be recycled mid-run.
        cache[cache_key] = result
    return result


def _diff_leaf_count(value):
    """Unchanged-leaf count of a subtree (empty container = 1)."""
    if isinstance(value, dict):
        if not value:
            return 1
        return sum(_diff_leaf_count(item) for item in value.values())
    if isinstance(value, list):
        if not value:
            return 1
        return sum(_diff_leaf_count(item) for item in value)
    if isinstance(value, VariantValue):
        if not value.args:
            return 1
        return sum(_diff_leaf_count(arg) for arg in value.args)
    return 1


def _diff_equal_leaf_count(old, new, strict_number_types):
    """Leaf count when old/new are equal under diff semantics.

    Returns None when they differ.  This is the strict counterpart
    of ``old == new``: bool never equals a number, int/float compare
    by value unless strict_number_types, NaN equals NaN, -0.0 equals
    0.0, dict key order does not matter, and Variant constructor
    and arguments are part of the value.  No --ignore handling:
    callers only use it when no ignore patterns are active, so the
    returned count is exactly the unchanged count diff_values
    would produce for the subtree.
    """
    if old is new:
        return _diff_leaf_count(old)
    old_type = type(old)
    new_type = type(new)
    if old_type is dict and new_type is dict:
        if len(old) != len(new):
            return None
        if not old:
            return 1
        total = 0
        for key, value in old.items():
            if key not in new:
                return None
            other = new[key]
            if value is other:
                total += _diff_leaf_count(value)
                continue
            value_type = type(value)
            if value_type is type(other) and value_type in (
                    str, int, float, bool, type(None)):
                if value == other or (
                        value_type is float
                        and value != value and other != other):
                    total += 1
                    continue
                return None
            leaves = _diff_equal_leaf_count(
                value, other, strict_number_types)
            if leaves is None:
                return None
            total += leaves
        return total
    if old_type is list and new_type is list:
        if len(old) != len(new):
            return None
        if not old:
            return 1
        total = 0
        for value, other in zip(old, new):
            if value is other:
                total += _diff_leaf_count(value)
                continue
            value_type = type(value)
            if value_type is type(other) and value_type in (
                    str, int, float, bool, type(None)):
                if value == other or (
                        value_type is float
                        and value != value and other != other):
                    total += 1
                    continue
                return None
            leaves = _diff_equal_leaf_count(
                value, other, strict_number_types)
            if leaves is None:
                return None
            total += leaves
        return total
    if isinstance(old, VariantValue) and isinstance(new, VariantValue):
        if old.name != new.name or len(old.args) != len(new.args):
            return None
        if not old.args:
            return 1
        total = 0
        for value, other in zip(old.args, new.args):
            leaves = _diff_equal_leaf_count(
                value, other, strict_number_types)
            if leaves is None:
                return None
            total += leaves
        return total
    old_number = old_type in (int, float)
    new_number = new_type in (int, float)
    if old_number and new_number:
        if strict_number_types and old_type is not new_type:
            return None
        return 1 if _numbers_equal(old, new) else None
    if old_type is not new_type:
        return None
    return 1 if old == new else None


def _diff_count_unchanged(value, segments, options, counters):
    """Count an equal subtree, honouring --ignore below it."""
    if _diff_ignored(segments, options["ignore"]):
        counters["ignored"] += 1
        return
    if isinstance(value, dict):
        if not value:
            counters["unchanged"] += 1
            return
        for key in sorted(value,
                          key=lambda k: (str(k).casefold(), str(k))):
            _diff_count_unchanged(value[key], segments + [key],
                                  options, counters)
        return
    if isinstance(value, list):
        if not value:
            counters["unchanged"] += 1
            return
        for index, item in enumerate(value):
            _diff_count_unchanged(item, segments + [index],
                                  options, counters)
        return
    if isinstance(value, VariantValue):
        if not value.args:
            counters["unchanged"] += 1
            return
        for index, arg in enumerate(value.args):
            _diff_count_unchanged(arg, segments + [index],
                                  options, counters)
        return
    counters["unchanged"] += 1


def _diff_array_index(old, new, segments, options, changes, counters):
    for index in range(max(len(old), len(new))):
        child = _diff_child(segments, index)
        if index >= len(old):
            if _diff_ignored(child, options["ignore"]):
                counters["ignored"] += 1
            else:
                _diff_record(changes, counters, child, "added", new=new[index])
        elif index >= len(new):
            if _diff_ignored(child, options["ignore"]):
                counters["ignored"] += 1
            else:
                _diff_record(changes, counters, child, "removed", old=old[index])
        else:
            diff_values(old[index], new[index], child, options,
                        changes, counters)


def _diff_normalize_opcodes(opcodes, old_digests, new_digests):
    """Slide insert/delete blocks forward over equal duplicates.

    SequenceMatcher reports a duplicated element inserted into a run
    at the start of the run; the end of the run is the position a
    reader expects (one more copy appended to the run).  Sliding is
    only over elements with the same fingerprint, so the alignment
    stays exact.
    """
    ops = [list(op) for op in opcodes]
    index = 0
    while index < len(ops):
        tag = ops[index][0]
        if tag not in ("insert", "delete") \
                or index + 1 >= len(ops) \
                or ops[index + 1][0] != "equal":
            index += 1
            continue
        while index + 1 < len(ops) and ops[index + 1][0] == "equal":
            op = ops[index]
            equal = ops[index + 1]
            if tag == "insert":
                slide = new_digests[op[3]] == old_digests[equal[1]]
            else:
                slide = old_digests[op[1]] == new_digests[equal[3]]
            if not slide:
                break
            if index > 0 and ops[index - 1][0] == "equal":
                ops[index - 1][2] += 1
                ops[index - 1][4] += 1
            else:
                ops.insert(index, ["equal", op[1], op[1] + 1,
                                   op[3], op[3] + 1])
                index += 1
                op = ops[index]
                equal = ops[index + 1]
            op[1] += 1
            op[2] += 1
            op[3] += 1
            op[4] += 1
            equal[1] += 1
            equal[3] += 1
            if equal[1] == equal[2]:
                del ops[index + 1]
        index += 1
    return [tuple(op) for op in ops]


def _diff_array_sequence(old, new, segments, options, changes,
                         counters):
    """Sequence-align one array; False means index fallback.

    Equal elements (by internal fingerprint) align in place, so an
    insertion or deletion is one added/removed entry instead of a
    shift of everything after it.  A replaced block pairs its
    elements in order and recurses, so a modified object inside the
    array still reports its changed leaves; excess elements of the
    longer side are added/removed.  Paths use the NEW index for
    added/changed entries and the OLD index for removed ones.
    """
    if not old or not new:
        _diff_array_index(old, new, segments, options, changes,
                          counters)
        return True
    work = len(old) * len(new)
    remaining = options.get("_sequence_work_remaining",
                            DIFF_SEQUENCE_WORK_BUDGET)
    if max(len(old), len(new)) > DIFF_SEQUENCE_MAX_ELEMENTS \
            or work > DIFF_SEQUENCE_MAX_PRODUCT:
        reason = ("array too large for sequence comparison; "
                  "compared by index")
    elif work > remaining:
        reason = ("sequence comparison work budget exceeded; "
                  "compared by index")
    else:
        reason = None
    if reason is not None:
        counters.setdefault("sequence_fallbacks", []).append({
            "path": _diff_path_text(segments),
            "path_segments": list(segments),
            "kind": "array_sequence_fallback",
            "message": reason,
        })
        return False
    options["_sequence_work_remaining"] = remaining - work
    # Path-aware fingerprints only when --ignore could filter inside
    # an element (for example items[*].seen); otherwise the cache is
    # shared across paths.
    path_aware = bool(options["ignore"])
    old_prints = [
        _diff_fingerprint(item, options,
                          segments + [index] if path_aware else None)
        for index, item in enumerate(old)]
    new_prints = [
        _diff_fingerprint(item, options,
                          segments + [index] if path_aware else None)
        for index, item in enumerate(new)]
    old_digests = [digest for digest, _leaves in old_prints]
    new_digests = [digest for digest, _leaves in new_prints]
    matcher = difflib.SequenceMatcher(None, old_digests, new_digests,
                                      autojunk=False)
    opcodes = _diff_normalize_opcodes(matcher.get_opcodes(),
                                      old_digests, new_digests)
    ignore_below = _diff_ignore_may_apply_below(segments,
                                                options["ignore"])
    for tag, old_lo, old_hi, new_lo, new_hi in opcodes:
        if tag == "equal":
            for offset in range(old_hi - old_lo):
                new_index = new_lo + offset
                if ignore_below:
                    _diff_count_unchanged(new[new_index],
                                          segments + [new_index],
                                          options, counters)
                else:
                    counters["unchanged"] += \
                        new_prints[new_index][1]
        elif tag == "delete":
            for old_index in range(old_lo, old_hi):
                child = segments + [old_index]
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "removed",
                                 old=old[old_index])
        elif tag == "insert":
            for new_index in range(new_lo, new_hi):
                child = segments + [new_index]
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "added",
                                 new=new[new_index])
        else:  # replace: pair in order, excess added/removed
            paired = min(old_hi - old_lo, new_hi - new_lo)
            for offset in range(paired):
                diff_values(old[old_lo + offset],
                            new[new_lo + offset],
                            segments + [new_lo + offset],
                            options, changes, counters)
            for old_index in range(old_lo + paired, old_hi):
                child = segments + [old_index]
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "removed",
                                 old=old[old_index])
            for new_index in range(new_lo + paired, new_hi):
                child = segments + [new_index]
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "added",
                                 new=new[new_index])
    return True


def diff_values(old, new, segments, options, changes, counters):
    """Recursively compare old/new, appending change entries.

    changes=None selects count-only mode (kind counters only, no
    entries); segments is then None and no --ignore patterns may
    be active.
    """
    if segments is not None and _diff_ignored(segments,
                                              options["ignore"]):
        counters["ignored"] += 1
        return
    if not options["ignore"] and isinstance(
            old, (dict, list, VariantValue)) and isinstance(
            new, (dict, list, VariantValue)):
        # Equal-subtree shortcut: one lean equality pass instead of
        # sorted keys, segment lists and per-leaf recursion.  When
        # it fails the normal walk below still runs, and equal
        # child containers shortcut there.
        leaves = _diff_equal_leaf_count(
            old, new, options["strict_number_types"])
        if leaves is not None:
            counters["unchanged"] += leaves
            return
    old_variant = isinstance(old, VariantValue)
    new_variant = isinstance(new, VariantValue)
    if old_variant or new_variant:
        if old_variant and new_variant and old.name == new.name:
            if not old.args and not new.args:
                counters["unchanged"] += 1
                return
            for index in range(max(len(old.args), len(new.args))):
                child = _diff_child(segments, index)
                if index >= len(old.args):
                    if _diff_ignored(child, options["ignore"]):
                        counters["ignored"] += 1
                    else:
                        _diff_record(changes, counters, child, "added",
                                     new=new.args[index])
                elif index >= len(new.args):
                    if _diff_ignored(child, options["ignore"]):
                        counters["ignored"] += 1
                    else:
                        _diff_record(changes, counters, child, "removed",
                                     old=old.args[index])
                else:
                    diff_values(old.args[index], new.args[index],
                                child, options, changes, counters)
            return
        _diff_record(changes, counters, segments, "type_changed",
                     old=old, new=new)
        return
    if isinstance(old, dict) and isinstance(new, dict):
        if not old and not new:
            counters["unchanged"] += 1
            return
        if changes is None:
            # Count-only mode: counters do not depend on visit
            # order, so skip sorting every dict's keys (the report
            # pair matrix runs this for every slot pair).
            keys = set(old) | set(new)
        else:
            keys = sorted(set(old) | set(new),
                          key=lambda k: (str(k).casefold(), str(k)))
        for key in keys:
            child = _diff_child(segments, key)
            if key not in old:
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "added", new=new[key])
            elif key not in new:
                if _diff_ignored(child, options["ignore"]):
                    counters["ignored"] += 1
                else:
                    _diff_record(changes, counters, child, "removed", old=old[key])
            else:
                diff_values(old[key], new[key], child, options,
                            changes, counters)
        return
    if isinstance(old, list) and isinstance(new, list):
        if not old and not new:
            counters["unchanged"] += 1
            return
        if segments is not None and \
                options.get("array_mode") == "sequence" and \
                _diff_array_sequence(old, new, segments, options,
                                     changes, counters):
            return
        _diff_array_index(old, new, segments, options, changes,
                          counters)
        return
    old_number = isinstance(old, (int, float)) \
        and not isinstance(old, bool)
    new_number = isinstance(new, (int, float)) \
        and not isinstance(new, bool)
    if old_number and new_number:
        if options["strict_number_types"] \
                and type(old) is not type(new):
            _diff_record(changes, counters, segments, "type_changed",
                         old=old, new=new)
        elif _numbers_equal(old, new):
            counters["unchanged"] += 1
        else:
            _diff_record(changes, counters, segments, "changed",
                         old=old, new=new)
        return
    if _diff_type(old) != _diff_type(new):
        _diff_record(changes, counters, segments, "type_changed",
                     old=old, new=new)
        return
    if isinstance(old, float) and _numbers_equal(old, new):
        counters["unchanged"] += 1
    elif old == new:
        counters["unchanged"] += 1
    else:
        _diff_record(changes, counters, segments, "changed", old=old, new=new)


def _json_safe_value(value):
    if isinstance(value, VariantValue):
        return {"$variant": value.name,
                "args": [_json_safe_value(a) for a in value.args]}
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return {"$number": "NaN"}
        return {"$number": "Infinity" if value > 0 else "-Infinity"}
    if isinstance(value, dict):
        return {str(k): _json_safe_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe_value(v) for v in value]
    return value


def _diff_public_change(entry, show_values):
    public = {k: v for k, v in entry.items() if not k.startswith("_")}
    if show_values:
        if entry["_old"] is not _MISSING:
            public["old"] = _json_safe_value(entry["_old"])
        if entry["_new"] is not _MISSING:
            public["new"] = _json_safe_value(entry["_new"])
    return public


def _diff_value_text(value):
    text = json.dumps(_json_safe_value(value), ensure_ascii=False)
    if len(text) > 200:
        text = text[:200] + "…(%d chars total)" % len(text)
    return text


def _diff_size_text(entry, side):
    size = entry.get(side + "_size")
    if size is None:
        return ""
    type_name_ = entry.get(side + "_type", "")
    if type_name_ == "object":
        unit = "key" if size == 1 else "keys"
    elif type_name_ == "array":
        unit = "item" if size == 1 else "items"
    else:
        unit = "arg" if size == 1 else "args"
    return ", %d %s" % (size, unit)


def render_diff_text(old_result, new_result, shown, summary,
                     comparable, show_values, stat, notes=()):
    summary_line = (
        "summary: %d added, %d removed, %d changed, %d type-changed, "
        "%d unchanged" % (summary["added"], summary["removed"],
                          summary["changed"], summary["type_changed"],
                          summary["unchanged"]))
    if summary["ignored"]:
        summary_line += ", %d ignored" % summary["ignored"]
    if summary.get("sequence_fallbacks"):
        summary_line += ", %d array sequence fallback%s" % (
            summary["sequence_fallbacks"],
            "" if summary["sequence_fallbacks"] == 1 else "s")
    if not comparable:
        summary_line = "summary: not comparable (a file did not parse)"
    if stat:
        return summary_line + "\n"
    lines = ["old: %s [%s]" % (_text_safe(old_result["path"]),
                               old_result["format"])]
    for item in old_result["findings"]:
        lines.append("  %s %s%s: %s" % (
            item["severity"].upper(), item["code"],
            " line %d" % item["line"] if "line" in item else "",
            _text_safe(item["message"])))
    lines.append("new: %s [%s]"
                 % (_text_safe(new_result["path"]),
                    new_result["format"]))
    for item in new_result["findings"]:
        lines.append("  %s %s%s: %s" % (
            item["severity"].upper(), item["code"],
            " line %d" % item["line"] if "line" in item else "",
            _text_safe(item["message"])))
    symbols = {"added": "+", "removed": "-", "changed": "~",
               "type_changed": "!"}
    for entry in shown:
        kind = entry["kind"]
        if kind == "added":
            detail = "(%s%s)" % (entry["new_type"],
                                 _diff_size_text(entry, "new"))
            if show_values:
                detail = ": %s" % _diff_value_text(entry["_new"])
        elif kind == "removed":
            detail = "(%s%s)" % (entry["old_type"],
                                 _diff_size_text(entry, "old"))
            if show_values:
                detail = ": %s" % _diff_value_text(entry["_old"])
        elif kind == "type_changed":
            detail = "(%s -> %s)" % (entry["old_type"],
                                     entry["new_type"])
            if show_values:
                detail += ": %s -> %s" % (
                    _diff_value_text(entry["_old"]),
                    _diff_value_text(entry["_new"]))
        else:
            if entry["old_type"] == entry["new_type"]:
                detail = "(%s)" % entry["old_type"]
            else:
                detail = "(%s -> %s)" % (entry["old_type"],
                                         entry["new_type"])
            if show_values:
                detail = ": %s -> %s" % (
                    _diff_value_text(entry["_old"]),
                    _diff_value_text(entry["_new"]))
        lines.append("%s %s %s" % (symbols[kind],
                                   _text_safe(entry["path"]),
                                   _text_safe(detail)))
    if summary["omitted"]:
        lines.append("… %d more changes omitted "
                     "(--max-changes 0 shows all)"
                     % summary["omitted"])
    for note in notes:
        lines.append("note: %s: %s" % (_text_safe(note["path"]),
                                       _text_safe(note["message"])))
    lines.append(summary_line)
    return "\n".join(lines) + "\n"


def _diff_normalize(result, tres_sections_always=False):
    """Data model for comparison.

    ConfigFile keys outside any section live in the "" bucket; they
    align with JSON root keys, so merge them into the root (a root
    key colliding with a section name stays under the "" key).
    .tres data already carries its resource. prefix; ext/sub
    resource sections join the comparison as
    ext_resource.<id>.<attribute> / sub_resource.<id>.<attribute>
    (header attributes plus property lines, id excluded).  When
    both sides are .tres both kinds are always present (possibly
    empty) so an added/removed section reports per id; against
    another format only non-empty kinds appear, so an ext-free
    .tres adds no noise.  This view is diff-only: check schemas,
    inference and migrate keep the resource-only data model.
    """
    data = result["data"]
    if result["format"] == "tres" and isinstance(data, dict):
        sections = (result.get("extra") or {}).get("tres_sections") \
            or {}
        merged = dict(data)
        for kind in ("ext_resource", "sub_resource"):
            entries = sections.get(kind) or {}
            if entries or tres_sections_always:
                merged[kind] = entries
        return merged
    if result["format"] == "config" and isinstance(data, dict) \
            and "" in data:
        merged = {k: v for k, v in data.items() if k != ""}
        for key, value in data[""].items():
            if key not in merged:
                merged[key] = value
            else:
                merged.setdefault("", {})[key] = value
        return merged
    return data


def cmd_diff(args):
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    patterns = [_parse_ignore_pattern(p) for p in args.ignore]
    old_format = args.input_format_old or args.input_format
    new_format = args.input_format_new or args.input_format
    # Directories and missing files are usage errors (exit 2) via
    # load_save; parse failures are reported, not raised.
    old_result = load_save(args.old, old_format, args.max_file_mb,
                           args.project_root, checksum=args.checksum)
    new_result = load_save(args.new, new_format, args.max_file_mb,
                           args.project_root, checksum=args.checksum)
    comparable = old_result["parse_ok"] and new_result["parse_ok"]
    changes = []
    counters = {"added": 0, "removed": 0, "changed": 0,
                "type_changed": 0, "unchanged": 0, "ignored": 0,
                "sequence_fallbacks": []}
    if comparable:
        options = {"ignore": patterns,
                   "strict_number_types": args.strict_number_types,
                   "array_mode": args.array_mode,
                   "_sequence_work_remaining":
                       DIFF_SEQUENCE_WORK_BUDGET,
                   "_fingerprint_cache": {}}
        both_tres = old_result["format"] == "tres" \
            and new_result["format"] == "tres"
        diff_values(_diff_normalize(old_result, both_tres),
                    _diff_normalize(new_result, both_tres), [],
                    options, changes, counters)
    total = len(changes)
    shown = changes[:args.max_changes] if args.max_changes else changes
    summary = {
        "added": counters["added"],
        "removed": counters["removed"],
        "changed": counters["changed"],
        "type_changed": counters["type_changed"],
        "unchanged": counters["unchanged"],
        "total_changes": total,
        "shown": len(shown),
        "omitted": total - len(shown),
        "ignored": counters["ignored"],
        "sequence_fallbacks": len(counters["sequence_fallbacks"]),
    }
    identical = comparable and total == 0
    if args.format == "json":
        def side(result):
            info = {
                "path": result["path"],
                "format": result["format"],
                "ok": result["parse_ok"] and not any(
                    f["severity"] == "error"
                    for f in result["findings"]),
                "checksum": result["checksum"],
                "findings": _public_findings(result["findings"]),
            }
            binary = (result.get("extra") or {}).get(
                "binary_resource")
            if binary is not None:
                info["binary_resource"] = binary
            return info
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "diff",
            "comparable": comparable, "identical": identical,
            "array_mode": args.array_mode,
            "old": side(old_result), "new": side(new_result),
            "changes": [_diff_public_change(c, args.show_values)
                        for c in shown],
            "notes": counters["sequence_fallbacks"],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(render_diff_text(
            old_result, new_result, shown, summary, comparable,
            args.show_values, args.stat,
            counters["sequence_fallbacks"]))
    if not comparable:
        return 1
    if total and not args.exit_zero:
        return 1
    return 0



# ---------------------------------------------------------------------------
# Slot report (report DIR|FILE...)
#
# One overview of every save slot in a folder: per-slot status
# (parse, error/warning counts, version, size, modified time,
# checksum, schema pass, triage score/verdict), the recommended
# slot (triage ranking reused), and a pairwise change-count matrix
# (diff reused, counts only).  Save values are never printed; the
# version number is metadata and is shown, as in migrate previews.
# Nothing is modified or restored.  Exit code matches triage:
# 1 when no slot is viable.
# ---------------------------------------------------------------------------

def _slot_version(result, schema):
    """Numeric save version, or None when absent/non-numeric.

    The schema's version path wins when a schema is given; otherwise
    the known candidate paths for the format are tried in order.
    """
    if not result["parse_ok"]:
        return None
    paths = []
    if schema is not None and isinstance(schema.get("version"), dict) \
            and schema["version"].get("path"):
        paths.append(schema["version"]["path"])
    paths.extend(INFER_VERSION_CANDIDATES.get(result["format"], ()))
    for path in paths:
        value = get_path(result["data"], path)
        if _is_version_number(value):
            return value
    return None


def _version_text(version):
    if version is None:
        return "-"
    if isinstance(version, float) and version.is_integer():
        return str(int(version))
    return str(version)


def _pair_counts(old_result, new_result):
    """Change-kind counts between two slots (diff semantics)."""
    if not (old_result["parse_ok"] and new_result["parse_ok"]):
        return None
    counters = {"added": 0, "removed": 0, "changed": 0,
                "type_changed": 0, "unchanged": 0, "ignored": 0,
                "sequence_fallbacks": []}
    options = {"ignore": [], "strict_number_types": False,
               "array_mode": "index",
               "_sequence_work_remaining": DIFF_SEQUENCE_WORK_BUDGET,
               "_fingerprint_cache": {}}
    both_tres = old_result["format"] == "tres" \
        and new_result["format"] == "tres"
    # Count-only: changes=None and segments=None, so no path text
    # or change entries are built for the pair matrix.
    diff_values(_diff_normalize(old_result, both_tres),
                _diff_normalize(new_result, both_tres), None,
                options, None, counters)
    return {
        "added": counters["added"],
        "removed": counters["removed"],
        "changed": counters["changed"],
        "type_changed": counters["type_changed"],
        "unchanged": counters["unchanged"],
        "total_changes": counters["added"] + counters["removed"]
        + counters["changed"] + counters["type_changed"],
    }


def _mtime_text(mtime):
    return datetime.datetime.fromtimestamp(
        mtime, datetime.timezone.utc).isoformat()


def render_report_text(slots, matrix, recommended, summary):
    lines = []
    for slot in slots:
        schema_text = ("schema -" if slot["schema_pass"] is None
                       else "schema %s" % ("pass" if slot["schema_pass"]
                                           else "fail"))
        lines.append(
            "S%d %s [%s] %s score %d version %s size %d modified %s "
            "%s %s errors %d warnings %d%s" % (
                slot["index"], _text_safe(slot["path"]),
                slot["format"],
                slot["verdict"], slot["score"],
                _version_text(slot["version"]), slot["size"],
                _mtime_text(slot["mtime"]),
                _checksum_text(slot["checksum"]), schema_text,
                slot["errors"], slot["warnings"],
                " (recommended)" if slot["recommended"] else ""))
        for item in slot["findings"]:
            lines.append("    %s %s%s: %s" % (
                item["severity"].upper(), item["code"],
                " line %d" % item["line"] if "line" in item else "",
                _text_safe(item["message"])))
    if len(slots) > 1:
        width = max(3, max(len(str(cell)) for row in matrix
                           for cell in row if cell is not None))
        header = "change counts (row -> column):"
        lines.append(header)
        lines.append("    " + " ".join(
            ("S%d" % slot["index"]).rjust(width) for slot in slots))
        for slot, row in zip(slots, matrix):
            cells = " ".join(
                ("-" if cell is None else str(cell)).rjust(width)
                for cell in row)
            lines.append("S%-3d%s" % (slot["index"], cells))
    if recommended:
        lines.append("recommended slot: %s" % _text_safe(recommended))
        lines.append("review it before replacing anything; report "
                     "does not modify or restore files")
    else:
        lines.append("no usable slot found")
    lines.append(
        "summary: %d slot(s), %d viable, %d questionable, "
        "%d unusable, %d error(s), %d warning(s)" % (
            summary["slots"], summary["viable"],
            summary["questionable"], summary["unusable"],
            summary["errors"], summary["warnings"]))
    return "\n".join(lines) + "\n"


def render_report_html(slots, matrix, recommended, summary):
    """HTML slot report. Deterministic; save values never appear."""
    if recommended:
        banner = ("<p>Recommended slot: <code>%s</code></p>"
                  % _esc(recommended))
    else:
        banner = "<p>No usable slot found.</p>"
    banner += ("<p>report does not modify or restore files; review "
               "before replacing anything.</p>")
    parts = [
        "<h1>%s slot report</h1>" % _esc(TOOL),
        '<p class="sub">%s %s · save values are never included in '
        "this report.</p>" % (_esc(TOOL), _esc(__version__)),
        _html_cards((
            ("slots", summary["slots"]),
            ("viable", summary["viable"]),
            ("questionable", summary["questionable"]),
            ("unusable", summary["unusable"]),
            ("errors", summary["errors"]),
            ("warnings", summary["warnings"]),
        )),
        '<div class="banner">%s</div>' % banner,
    ]
    for slot in slots:
        schema_text = ("schema: not checked"
                       if slot["schema_pass"] is None
                       else "schema: %s" % ("pass" if slot["schema_pass"]
                                            else "fail"))
        parts.append(
            '<section class="candidate"><h2>S%d <code>%s</code> %s%s</h2>'
            '<p class="meta">score: %d / 100 · format: %s · '
            "version: %s · size: %d bytes · modified: %s · %s · %s · "
            "errors: %d · warnings: %d</p>%s</section>" % (
                slot["index"], _esc(slot["path"]),
                _badge(slot["verdict"], slot["verdict"]),
                " (recommended)" if slot["recommended"] else "",
                slot["score"], _esc(slot["format"]),
                _esc(_version_text(slot["version"])), slot["size"],
                _esc(_mtime_text(slot["mtime"])),
                _esc(_checksum_text(slot["checksum"])),
                _esc(schema_text), slot["errors"], slot["warnings"],
                _html_findings_table(
                    slot["findings"],
                    "Findings for %s" % slot["path"])))
    if len(slots) > 1:
        head = "".join('<th scope="col">S%d</th>' % slot["index"]
                       for slot in slots)
        rows = []
        for slot, row in zip(slots, matrix):
            cells = "".join(
                "<td>%s</td>" % ("—" if cell is None else _esc(cell))
                for cell in row)
            rows.append('<tr><th scope="row">S%d</th>%s</tr>'
                        % (slot["index"], cells))
        parts.append(
            '<section class="candidate"><h2>Pairwise change counts</h2>'
            '<div class="matrix-wrap"><table class="matrix">'
            "<caption>Total changed key paths between slots "
            "(row to column); — means a slot did not parse.</caption>"
            "<thead><tr><th scope=\"col\"></th>%s</tr></thead>"
            "<tbody>%s</tbody></table></div></section>"
            % (head, "".join(rows)))
    return _html_shell("%s slot report" % TOOL, "\n".join(parts))


def cmd_report(args):
    schema = None
    if args.schema:
        schema = validate_schema_shape(load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    expansion = expand_input_paths(
        args.paths, "report", input_format=args.input_format,
        exclude=args.exclude, include_hidden=args.include_hidden,
        max_files=args.max_files, max_total_mb=args.max_total_mb,
        protected_paths=[args.schema, args.config])
    results = []
    schema_state = []  # (schema_pass or None, schema error count/None)
    for path in expansion["paths"]:
        result = load_save(path, args.input_format, args.max_file_mb,
                           args.project_root, checksum=args.checksum)
        if schema is not None and result["parse_ok"]:
            schema_findings = apply_schema(
                result["data"], schema, result["format"])
            schema_errors = sum(
                1 for f in schema_findings if f["severity"] == "error")
            schema_state.append((schema_errors == 0, schema_errors))
            result["findings"].extend(schema_findings)
        else:
            schema_state.append((None, None))
        results.append(result)
    candidates = triage_candidates(results, schema)
    by_index = {cand["_index"]: cand for cand in candidates}
    recommended = None
    if candidates and candidates[0]["verdict"] in ("viable",
                                                   "questionable"):
        recommended = candidates[0]["path"]
    recommended_index = (candidates[0]["_index"]
                         if recommended is not None else None)
    slots = []
    for index, result in enumerate(results):
        cand = by_index[index]
        counts = {"error": 0, "warning": 0, "info": 0}
        for item in result["findings"]:
            counts[item["severity"]] += 1
        schema_pass, schema_errors = schema_state[index]
        slots.append({
            "index": index + 1,
            "path": result["path"],
            "format": result["format"],
            "parse_ok": result["parse_ok"],
            "ok": counts["error"] == 0,
            "errors": counts["error"],
            "warnings": counts["warning"],
            "infos": counts["info"],
            "version": _slot_version(result, schema),
            "size": result["size"],
            "mtime": result["mtime"],
            "modified": _mtime_text(result["mtime"]),
            "checksum": result.get(
                "checksum", {"status": "absent", "sidecars": []}),
            "schema_pass": schema_pass,
            "schema_errors": schema_errors,
            "score": cand["score"],
            "verdict": cand["verdict"],
            "rank": cand["rank"],
            "recommended": index == recommended_index,
            "findings": _public_findings(result["findings"]),
        })
        binary = (result.get("extra") or {}).get("binary_resource")
        if binary is not None:
            slots[-1]["binary_resource"] = binary
    pairs = []
    matrix = [[None] * len(results) for _ in results]
    for i, result in enumerate(results):
        if result["parse_ok"]:
            matrix[i][i] = 0
    for i in range(len(results)):
        for j in range(i + 1, len(results)):
            counts = _pair_counts(results[i], results[j])
            pair = {"a": i + 1, "b": j + 1,
                    "a_path": results[i]["path"],
                    "b_path": results[j]["path"],
                    "comparable": counts is not None}
            if counts is None:
                pair.update({"identical": None, "added": None,
                             "removed": None, "changed": None,
                             "type_changed": None, "unchanged": None,
                             "total_changes": None})
            else:
                pair.update(counts)
                pair["identical"] = counts["total_changes"] == 0
                matrix[i][j] = counts["total_changes"]
                matrix[j][i] = counts["total_changes"]
            pairs.append(pair)
    summary = summarize(results)
    summary.pop("files", None)
    summary.pop("suppressed", None)
    summary["slots"] = len(slots)
    for verdict in ("viable", "questionable", "unusable"):
        summary[verdict] = sum(1 for s in slots
                               if s["verdict"] == verdict)
    summary["pairs_total"] = len(pairs)
    summary["pairs_comparable"] = sum(1 for p in pairs
                                      if p["comparable"])
    summary["pairs_identical"] = sum(1 for p in pairs
                                     if p["identical"])
    summary.update(_scan_summary_fields(expansion))
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "report",
            "slots": slots,
            "pairs": pairs,
            "matrix": matrix,
            "recommended": recommended,
            "files": [file_report(r) for r in results],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    elif args.format == "html":
        print(render_report_html(slots, matrix, recommended, summary))
    else:
        sys.stdout.write(render_report_text(
            slots, matrix, recommended, summary))
    return 0 if summary["viable"] else 1


# ---------------------------------------------------------------------------
# cloud-check: local-vs-cloud conflict diagnosis (Steam Cloud style)
#
# Two folders (a local save folder and a downloaded cloud copy), or two
# single files, are paired by relative path and compared file by file:
# presence, size, modified time, content-hash equality (digests are
# compared internally and never printed), parse/schema/version state,
# and -- when both sides parse -- changed-key-path counts.  The report
# says which side looks safer to keep and what keeping either side
# would overwrite, but it never syncs, uploads, downloads, deletes, or
# modifies anything, and it never declares a winner when the evidence
# conflicts (newer but corrupt, higher version but older, a file that
# exists on one side only and may have been deleted on purpose).
# Unsupported files (binary saves, screenshots, sidecars) are still
# inventoried and hash-compared; only their contents are not parsed.
# ---------------------------------------------------------------------------

def _cloud_inventory(root, exclude, include_hidden, protected_real,
                     protected_inodes):
    """All entries under one cloud-check root, keyed by relative path.

    Unlike the save scan, unsupported files are kept: a cloud conflict
    is about every synced file, not only parseable saves.  Hidden
    entries and .godot/.git/.hg/.svn below the root are skipped (the
    same defaults as directory scanning), symlinks and non-regular
    files are recorded but never followed or read, and schema/config
    files inside the root are excluded.  Returns (entries, stats).
    """
    entries = {}
    stats = {"hidden_skipped": 0, "excluded_skipped": 0,
             "protected_skipped": 0, "symlinks": 0}
    root_real = os.path.realpath(root)
    stack = [(root, "", 0, (root_real,))]
    while stack:
        display, rel, depth, ancestors = stack.pop()
        try:
            with os.scandir(display) as iterator:
                children = list(iterator)
        except OSError as exc:
            raise UsageError("cannot read directory %s: %s"
                             % (display, exc.strerror or exc))
        children.sort(key=lambda e: (e.name.casefold(), e.name))
        subdirs = []
        for entry in children:
            child_rel = entry.name if not rel else rel + "/" + entry.name
            child_display = os.path.join(display, entry.name)
            if not include_hidden and _entry_is_hidden(entry):
                stats["hidden_skipped"] += 1
                continue
            if _matches_exclude(child_rel, exclude):
                stats["excluded_skipped"] += 1
                continue
            try:
                lst = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise UsageError("cannot access %s: %s"
                                 % (child_display, exc.strerror or exc))
            if _entry_is_link(entry):
                entries[child_rel] = {
                    "path": child_display, "kind": "symlink",
                    "size": lst.st_size, "mtime": lst.st_mtime}
                stats["symlinks"] += 1
                continue
            if stat.S_ISDIR(lst.st_mode):
                if entry.name.casefold() in SCAN_SKIP_DIRS:
                    stats["excluded_skipped"] += 1
                    continue
                child_depth = depth + 1
                if child_depth > MAX_SCAN_DEPTH:
                    raise UsageError(
                        "directory nesting deeper than %d levels under "
                        "%s; check a sub-directory instead"
                        % (MAX_SCAN_DEPTH, root))
                real = os.path.realpath(child_display)
                if real in ancestors:
                    raise UsageError(
                        "directory cycle detected at %s; refusing to "
                        "scan" % child_display)
                subdirs.append((child_display, child_rel, child_depth,
                                ancestors + (real,)))
                continue
            real = os.path.normcase(os.path.realpath(child_display))
            if real in protected_real or \
                    (lst.st_dev, lst.st_ino) in protected_inodes:
                stats["protected_skipped"] += 1
                continue
            kind = "file" if stat.S_ISREG(lst.st_mode) else "other"
            entries[child_rel] = {
                "path": child_display, "kind": kind,
                "size": lst.st_size, "mtime": lst.st_mtime}
        stack.extend(reversed(subdirs))
    return entries, stats


def _sha256_file(path):
    """Streaming SHA-256 of one file; the digest is never printed."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise UsageError("cannot read %s: %s"
                         % (path, exc.strerror or exc))
    return digest.digest()


def _cloud_side(entry, args, schema):
    """Public per-side state plus the parsed result (or None).

    Save values and hash digests never enter the public dict; the
    version number is metadata and is shown, as in report.
    """
    if entry is None:
        return None, None
    side = {
        "path": entry["path"], "kind": entry["kind"],
        "size": entry["size"], "mtime": entry["mtime"],
        "modified": _mtime_text(entry["mtime"]),
        "format": "unknown", "parse_ok": False,
        "parse_status": "not_checked", "valid": False,
        "schema_pass": None, "schema_errors": None,
        "version": None,
        "checksum": {"status": "absent", "sidecars": []},
        "errors": 0, "warnings": 0, "findings": [],
    }
    if entry["kind"] != "file":
        return side, None
    fmt = detect_format(entry["path"], args.input_format)
    side["format"] = fmt
    result = None
    findings = []
    if fmt == "unknown" and not _is_res_name(entry["path"]):
        # Inventoried and hash-compared, but not parsed.  A checksum
        # sidecar, when present, is still verified.
        side["parse_status"] = "unsupported"
        if args.checksum == "off":
            side["checksum"] = {"status": "off", "sidecars": []}
        else:
            side["checksum"] = verify_checksum_sidecars(
                entry["path"], findings)
    else:
        result = load_save(entry["path"], args.input_format,
                           args.max_file_mb, args.project_root,
                           checksum=args.checksum)
        findings = result["findings"]
        side["format"] = result["format"]
        side["parse_ok"] = result["parse_ok"]
        side["parse_status"] = ("ok" if result["parse_ok"]
                                else "unsupported"
                                if result["format"] == "unknown"
                                else "failed")
        side["checksum"] = result.get(
            "checksum", {"status": "absent", "sidecars": []})
        binary = (result.get("extra") or {}).get("binary_resource")
        if binary is not None:
            side["binary_resource"] = binary
        if schema is not None and result["parse_ok"]:
            schema_findings = apply_schema(
                result["data"], schema, result["format"])
            schema_errors = sum(
                1 for f in schema_findings if f["severity"] == "error")
            side["schema_pass"] = schema_errors == 0
            side["schema_errors"] = schema_errors
            findings = findings + schema_findings
        side["version"] = _slot_version(result, schema)
    side["findings"] = _public_findings(findings)
    side["errors"] = sum(1 for f in findings
                         if f["severity"] == "error")
    side["warnings"] = sum(1 for f in findings
                           if f["severity"] == "warning")
    # "Valid" is the keep-this-side evidence bar: it parses and has
    # no error findings (schema and checksum included).  Unsupported
    # files are never valid or invalid here -- only unparsed.
    side["valid"] = bool(side["parse_ok"] and side["errors"] == 0)
    return side, result


def _cloud_overwrite(whole_file, key_paths, only_in_other, differing):
    return {"whole_file": whole_file, "key_paths": key_paths,
            "only_in_other": only_in_other, "differing": differing}


def _cloud_pair(rel, local_entry, cloud_entry, args, schema,
                case_variant, case_collision):
    local, local_result = _cloud_side(local_entry, args, schema)
    cloud, cloud_result = _cloud_side(cloud_entry, args, schema)
    reasons = []
    hash_equal = None
    if local_entry is not None and cloud_entry is not None \
            and local_entry["kind"] == "file" \
            and cloud_entry["kind"] == "file":
        hash_equal = _sha256_file(local_entry["path"]) == \
            _sha256_file(cloud_entry["path"])
    if local is None:
        status = "cloud_only"
    elif cloud is None:
        status = "local_only"
    elif hash_equal:
        status = "identical"
    else:
        status = "differs"
    newer = None
    mtime_delta = None
    if local is not None and cloud is not None:
        mtime_delta = cloud["mtime"] - local["mtime"]
        newer = ("cloud" if mtime_delta > 0
                 else "local" if mtime_delta < 0 else "same")
    version_delta = None
    if local is not None and cloud is not None \
            and local["version"] is not None \
            and cloud["version"] is not None:
        version_delta = cloud["version"] - local["version"]
    counts = None
    if local_result is not None and cloud_result is not None:
        counts = _pair_counts(local_result, cloud_result)
    # What keeping each side would overwrite.  Diff counts run
    # local -> cloud: "added" keys exist only in cloud, "removed"
    # only in local, changed/type_changed differ on both sides.
    if status == "identical":
        keep_local = _cloud_overwrite(False, 0, 0, 0)
        keep_cloud = _cloud_overwrite(False, 0, 0, 0)
    elif status == "local_only":
        keep_local = _cloud_overwrite(False, 0, 0, 0)
        keep_cloud = _cloud_overwrite(True, None, None, None)
    elif status == "cloud_only":
        keep_local = _cloud_overwrite(True, None, None, None)
        keep_cloud = _cloud_overwrite(False, 0, 0, 0)
    elif counts is not None:
        differing = counts["changed"] + counts["type_changed"]
        keep_local = _cloud_overwrite(
            False, counts["added"] + differing,
            counts["added"], differing)
        keep_cloud = _cloud_overwrite(
            False, counts["removed"] + differing,
            counts["removed"], differing)
    else:
        keep_local = _cloud_overwrite(True, None, None, None)
        keep_cloud = _cloud_overwrite(True, None, None, None)
    # Safer-side judgement: evidence only, never a declared winner
    # when signals conflict.  Modified times can be skewed by clock
    # or timezone differences between machines, so recency alone
    # never overrides a parse/schema/checksum failure.
    non_file_sides = [
        (label, side) for label, side in
        (("local", local), ("cloud", cloud))
        if side is not None and side["kind"] != "file"]
    if non_file_sides:
        # A symlink is never followed and a non-regular file is
        # never read, so its contents are unknown here.  It must
        # not be treated as a copy that failed to parse, and the
        # regular file opposite it must not win by default.
        safer = "unclear"
        for label, side in non_file_sides:
            if side["kind"] == "symlink":
                reasons.append(
                    "the %s side is a symlink, which is not "
                    "followed; its target contents were not "
                    "checked, so no safer side can be judged"
                    % label)
            else:
                reasons.append(
                    "the %s side is not a regular file (kind: "
                    "%s), which is not read; its contents were "
                    "not checked, so no safer side can be judged"
                    % (label, side["kind"]))
        if status in ("local_only", "cloud_only"):
            present = "local" if status == "local_only" else "cloud"
            reasons.append(
                "it exists only on the %s side and may have been "
                "deleted on purpose on the other side" % present)
    elif status == "identical":
        safer = "either"
        reasons.append("contents are byte-identical (hash match); "
                       "keeping either side loses nothing")
        if local["errors"] or cloud["errors"]:
            reasons.append("but both copies carry error findings; "
                           "identical does not mean healthy")
    elif status in ("local_only", "cloud_only"):
        present = "local" if status == "local_only" else "cloud"
        safer = "unclear"
        reasons.append(
            "exists only on the %s side; keeping the %s side would "
            "lose this file, but it may also have been deleted on "
            "purpose on the other side" % (present,
                                           "cloud" if present == "local"
                                           else "local"))
        side = local if present == "local" else cloud
        if side["valid"]:
            reasons.append("the %s copy parses and passes its checks"
                           % present)
        elif side["parse_status"] == "failed" or side["errors"]:
            reasons.append("the %s copy has error findings" % present)
    elif local["valid"] != cloud["valid"]:
        safer = "local" if local["valid"] else "cloud"
        other = "cloud" if safer == "local" else "local"
        reasons.append(
            "only the %s copy parses with no error findings "
            "(schema/checksum included); the %s copy does not"
            % (safer, other))
        if newer == other:
            reasons.append(
                "the %s copy is newer, but recency does not "
                "outweigh its errors; check for clock skew or a "
                "half-written sync" % other)
    elif not local["valid"] and not cloud["valid"] \
            and (local["parse_status"] != "unsupported"
                 or cloud["parse_status"] != "unsupported"):
        safer = "unclear"
        reasons.append("neither copy parses cleanly; compare the "
                       "findings and consider a backup instead of "
                       "choosing between these two")
    else:
        # Both valid, or both unsupported-but-hash-compared.
        version_side = None
        if version_delta:
            version_side = "cloud" if version_delta > 0 else "local"
        time_side = newer if newer in ("local", "cloud") else None
        if version_side and time_side and version_side != time_side:
            safer = "unclear"
            reasons.append(
                "the %s copy has the higher save version but the "
                "%s copy is newer; the signals conflict"
                % (version_side, time_side))
        elif version_side or time_side:
            safer = version_side or time_side
            if version_side:
                reasons.append("the %s copy has the higher save "
                               "version" % version_side)
            if time_side:
                reasons.append(
                    "the %s copy is newer (modified times can be "
                    "skewed by clock differences)" % time_side)
            reasons.append("keeping it still overwrites the other "
                           "side's differing progress; this is "
                           "evidence, not a verdict")
        else:
            safer = "unclear"
            reasons.append(
                "contents differ but version and modified time do "
                "not separate the copies")
    if case_variant:
        reasons.append(
            "a path differing only by letter case exists on the "
            "other side; case-insensitive filesystems (Windows) "
            "would treat them as the same file")
    if case_collision:
        reasons.append(
            "paths differing only by letter case exist within one "
            "side; they collide on case-insensitive filesystems")
    return {
        "relative_path": rel,
        "status": status,
        "hash_equal": hash_equal,
        "size_delta": (cloud["size"] - local["size"]
                       if local is not None and cloud is not None
                       else None),
        "mtime_delta_seconds": mtime_delta,
        "newer_side": newer,
        "version_delta": version_delta,
        "diff_counts": counts,
        "safer_side": safer,
        "reasons": reasons,
        "keep_local_overwrites": keep_local,
        "keep_cloud_overwrites": keep_cloud,
        "case_variant": case_variant,
        "case_collision": case_collision,
        "local": local,
        "cloud": cloud,
    }


def _cloud_overwrite_text(label, overwrite):
    if overwrite["whole_file"]:
        return ("keeping %s would lose the whole file on the other "
                "side" % label)
    if not overwrite["key_paths"]:
        return "keeping %s overwrites nothing" % label
    return ("keeping %s overwrites %d key path(s) on the other side "
            "(%d only there, %d differing)"
            % (label, overwrite["key_paths"],
               overwrite["only_in_other"], overwrite["differing"]))


def _cloud_side_text(label, side):
    if side is None:
        return "  %s: absent" % label
    schema_text = ("schema -" if side["schema_pass"] is None
                   else "schema %s" % ("pass" if side["schema_pass"]
                                       else "fail"))
    return ("  %s: %s [%s/%s] size %d modified %s version %s %s %s "
            "errors %d warnings %d" % (
                label, _text_safe(side["path"]), side["format"],
                side["parse_status"], side["size"], side["modified"],
                _version_text(side["version"]),
                _checksum_text(side["checksum"]), schema_text,
                side["errors"], side["warnings"]))


def render_cloud_text(pairs, summary, local_root, cloud_root):
    lines = [
        "cloud-check: local %s vs cloud %s"
        % (_text_safe(local_root), _text_safe(cloud_root)),
        "diagnosis only: nothing is synced, uploaded, downloaded, "
        "deleted, or modified; save values and hash digests are "
        "never printed",
    ]
    for pair in pairs:
        lines.append(
            "%s: %s hash %s newer %s safer %s" % (
                _text_safe(pair["relative_path"]), pair["status"],
                ("match" if pair["hash_equal"]
                 else "differ" if pair["hash_equal"] is not None
                 else "-"),
                pair["newer_side"] or "-", pair["safer_side"]))
        lines.append(_cloud_side_text("local", pair["local"]))
        lines.append(_cloud_side_text("cloud", pair["cloud"]))
        for label in ("local", "cloud"):
            side = pair[label]
            if side is None:
                continue
            for item in side["findings"]:
                lines.append("    %s %s %s%s: %s" % (
                    label, item["severity"].upper(), item["code"],
                    " line %d" % item["line"] if "line" in item else "",
                    _text_safe(item["message"])))
        if pair["diff_counts"] is not None \
                and pair["status"] == "differs":
            counts = pair["diff_counts"]
            lines.append(
                "  key paths local->cloud: %d only in cloud, %d "
                "only in local, %d changed, %d type-changed, %d "
                "unchanged" % (counts["added"], counts["removed"],
                               counts["changed"],
                               counts["type_changed"],
                               counts["unchanged"]))
        for reason in pair["reasons"]:
            lines.append("  reason: %s" % _text_safe(reason))
        if pair["status"] != "identical":
            lines.append("  warning: %s" % _cloud_overwrite_text(
                "local", pair["keep_local_overwrites"]))
            lines.append("  warning: %s" % _cloud_overwrite_text(
                "cloud", pair["keep_cloud_overwrites"]))
    if not pairs:
        lines.append("no files on either side")
    lines.append(
        "overall safer side: %s (evidence across all files, not a "
        "sync instruction)" % summary["overall_safer_side"])
    lines.append(
        "summary: %d pair(s), %d identical, %d differing, %d "
        "local-only, %d cloud-only, %d error(s), %d warning(s)"
        % (summary["pairs"], summary["identical"],
           summary["differs"], summary["local_only"],
           summary["cloud_only"], summary["errors"],
           summary["warnings"]))
    return "\n".join(lines) + "\n"


def render_cloud_html(pairs, summary, local_root, cloud_root):
    parts = [
        "<h1>%s cloud conflict report</h1>" % _esc(TOOL),
        '<p class="sub">%s %s · local <code>%s</code> vs cloud '
        "<code>%s</code> · diagnosis only: nothing is synced, "
        "deleted, or modified, and save values and hash digests are "
        "never included.</p>" % (
            _esc(TOOL), _esc(__version__), _esc(local_root),
            _esc(cloud_root)),
        _html_cards((
            ("pairs", summary["pairs"]),
            ("identical", summary["identical"]),
            ("differing", summary["differs"]),
            ("local-only", summary["local_only"]),
            ("cloud-only", summary["cloud_only"]),
            ("errors", summary["errors"]),
        )),
        '<div class="banner"><p>Overall safer side: %s (evidence '
        "across all files, not a sync instruction).</p></div>"
        % _esc(summary["overall_safer_side"]),
    ]
    for pair in pairs:
        rows = []
        for label in ("local", "cloud"):
            side = pair[label]
            if side is None:
                rows.append("<p class=\"meta\">%s: absent</p>" % label)
                continue
            schema_text = (
                "schema: not checked" if side["schema_pass"] is None
                else "schema: %s" % ("pass" if side["schema_pass"]
                                     else "fail"))
            rows.append(
                '<p class="meta">%s: <code>%s</code> · %s/%s · size '
                "%d bytes · modified %s · version %s · %s · %s · "
                "errors %d · warnings %d</p>%s" % (
                    label, _esc(side["path"]), _esc(side["format"]),
                    _esc(side["parse_status"]), side["size"],
                    _esc(side["modified"]),
                    _esc(_version_text(side["version"])),
                    _esc(_checksum_text(side["checksum"])),
                    _esc(schema_text), side["errors"],
                    side["warnings"],
                    _html_findings_table(
                        side["findings"],
                        "Findings for %s" % side["path"])))
        reasons = "".join("<li>%s</li>" % _esc(reason)
                          for reason in pair["reasons"])
        warnings = ""
        if pair["status"] != "identical":
            warnings = "<p>%s<br>%s</p>" % (
                _esc(_cloud_overwrite_text(
                    "local", pair["keep_local_overwrites"])),
                _esc(_cloud_overwrite_text(
                    "cloud", pair["keep_cloud_overwrites"])))
        parts.append(
            '<section class="candidate"><h2><code>%s</code> %s '
            "%s</h2>%s<ul>%s</ul>%s</section>" % (
                _esc(pair["relative_path"]),
                _badge(pair["status"], pair["status"]),
                _badge("safer: %s" % pair["safer_side"],
                       pair["safer_side"]),
                "".join(rows), reasons, warnings))
    return _html_shell("%s cloud conflict report" % TOOL,
                       "\n".join(parts))


def cmd_cloud_check(args):
    for pattern in args.exclude:
        if not pattern or pattern.startswith("!"):
            raise UsageError(
                "invalid --exclude pattern %r (negation patterns are "
                "not supported)" % (pattern,))
    schema = None
    if args.schema:
        schema = validate_schema_shape(
            load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    roots = {}
    for label, path in (("local", args.local), ("cloud", args.cloud)):
        try:
            st = os.stat(path)
        except OSError as exc:
            raise UsageError("cannot access %s: %s"
                             % (path, exc.strerror or exc))
        if stat.S_ISDIR(st.st_mode):
            roots[label] = "directory"
        elif stat.S_ISREG(st.st_mode):
            roots[label] = "file"
        else:
            raise UsageError("not a regular file or directory: %s"
                             % path)
    if roots["local"] != roots["cloud"]:
        raise UsageError(
            "local and cloud must both be directories or both be "
            "files (got %s and %s)"
            % (roots["local"], roots["cloud"]))
    local_real = os.path.realpath(args.local)
    cloud_real = os.path.realpath(args.cloud)
    if os.path.normcase(local_real) == os.path.normcase(cloud_real):
        raise UsageError(
            "local and cloud are the same %s; point cloud-check at "
            "two different copies" % roots["local"])
    if roots["local"] == "directory":
        for inner, outer in ((local_real, cloud_real),
                             (cloud_real, local_real)):
            try:
                common = os.path.commonpath((inner, outer))
            except ValueError:
                common = None
            if common is not None and \
                    os.path.normcase(common) == \
                    os.path.normcase(outer):
                raise UsageError(
                    "one folder is inside the other; cloud-check "
                    "needs two separate copies")
    protected_real = set()
    protected_inodes = set()
    for protected in (args.schema, args.config):
        if not protected:
            continue
        protected_real.add(
            os.path.normcase(os.path.realpath(protected)))
        try:
            st = os.stat(protected)
        except OSError:
            continue
        protected_inodes.add((st.st_dev, st.st_ino))
    inventories = {}
    scan_stats = {}
    if roots["local"] == "directory":
        for label, path in (("local", args.local),
                            ("cloud", args.cloud)):
            inventories[label], scan_stats[label] = \
                _cloud_inventory(path, args.exclude,
                                 args.include_hidden, protected_real,
                                 protected_inodes)
        total_bytes = sum(
            entry["size"] for inventory in inventories.values()
            for entry in inventory.values()
            if entry["kind"] == "file")
        if total_bytes > args.max_total_mb * 1024 * 1024:
            raise UsageError(
                "files on both sides total %.3g MB, over the %.3g "
                "MB limit; raise --max-total-mb or narrow the scan "
                "with --exclude"
                % (total_bytes / (1024 * 1024), args.max_total_mb))
    else:
        for label, path in (("local", args.local),
                            ("cloud", args.cloud)):
            st = os.stat(path)
            rel = os.path.basename(args.local)
            inventories[label] = {rel: {
                "path": path, "kind": "file",
                "size": st.st_size, "mtime": st.st_mtime}}
            scan_stats[label] = {"hidden_skipped": 0,
                                 "excluded_skipped": 0,
                                 "protected_skipped": 0,
                                 "symlinks": 0}
    rels = sorted(
        set(inventories["local"]) | set(inventories["cloud"]),
        key=lambda rel: tuple((part.casefold(), part)
                              for part in rel.split("/")))
    if len(rels) > args.max_files:
        raise UsageError(
            "too many files: %d pair(s) found, limit is %d; raise "
            "--max-files or narrow the scan with --exclude"
            % (len(rels), args.max_files))
    # Case-only path variants: exact pairing above, but flagged,
    # because Windows filesystems would merge them.
    casefold_owners = {}
    for label in ("local", "cloud"):
        for rel in inventories[label]:
            casefold_owners.setdefault(rel.casefold(), set()).add(
                (label, rel))
    pairs = []
    for rel in rels:
        owners = casefold_owners.get(rel.casefold(), set())
        exact = {(label, rel) for label in ("local", "cloud")}
        case_variant = bool(owners - exact) and not (
            rel in inventories["local"]
            and rel in inventories["cloud"])
        case_collision = any(
            sum(1 for owner_label, _r in owners
                if owner_label == label) > 1
            for label in ("local", "cloud"))
        pairs.append(_cloud_pair(
            rel, inventories["local"].get(rel),
            inventories["cloud"].get(rel), args, schema,
            case_variant, case_collision))
    summary = {
        "pairs": len(pairs),
        "identical": sum(1 for p in pairs
                         if p["status"] == "identical"),
        "differs": sum(1 for p in pairs if p["status"] == "differs"),
        "local_only": sum(1 for p in pairs
                          if p["status"] == "local_only"),
        "cloud_only": sum(1 for p in pairs
                          if p["status"] == "cloud_only"),
        "local_files": len(inventories["local"]),
        "cloud_files": len(inventories["cloud"]),
        "errors": sum((p["local"] or {}).get("errors", 0)
                      + (p["cloud"] or {}).get("errors", 0)
                      for p in pairs),
        "warnings": sum((p["local"] or {}).get("warnings", 0)
                        + (p["cloud"] or {}).get("warnings", 0)
                        for p in pairs),
        "unsupported": sum(
            1 for p in pairs for label in ("local", "cloud")
            if p[label] is not None
            and p[label]["parse_status"] == "unsupported"),
        "parse_failed": sum(
            1 for p in pairs for label in ("local", "cloud")
            if p[label] is not None
            and p[label]["parse_status"] == "failed"),
    }
    summary["conflicts"] = (summary["differs"]
                            + summary["local_only"]
                            + summary["cloud_only"])
    for safer in ("local", "cloud", "either", "unclear"):
        summary["safer_" + safer] = sum(
            1 for p in pairs if p["safer_side"] == safer)
    conflict_sides = {p["safer_side"] for p in pairs
                      if p["status"] != "identical"}
    if summary["conflicts"] == 0:
        summary["overall_safer_side"] = (
            "either" if summary["errors"] == 0 else "unclear")
    elif len(conflict_sides) == 1 and \
            conflict_sides <= {"local", "cloud"}:
        summary["overall_safer_side"] = next(iter(conflict_sides))
    else:
        summary["overall_safer_side"] = "unclear"
    if roots["local"] == "directory":
        summary["directories_scanned"] = 2
        for key in ("hidden_skipped", "excluded_skipped",
                    "protected_skipped", "symlinks"):
            summary[key] = sum(scan_stats[label][key]
                               for label in ("local", "cloud"))
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__,
            "command": "cloud-check",
            "local_root": args.local, "cloud_root": args.cloud,
            "pairs": pairs, "summary": summary,
        }, ensure_ascii=False, indent=2))
    elif args.format == "html":
        print(render_cloud_html(pairs, summary, args.local,
                                args.cloud))
    else:
        sys.stdout.write(render_cloud_text(
            pairs, summary, args.local, args.cloud))
    return 0 if summary["conflicts"] == 0 \
        and summary["errors"] == 0 else 1


_UUID_KEY_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_EMAIL_KEY_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LONG_HEX_KEY_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
_LONG_TOKEN_KEY_RE = re.compile(r"^[A-Za-z0-9+/=_-]{24,}$")


def _inferred_type(value):
    if isinstance(value, VariantValue):
        return "variant"
    return type_name(value)


def _merge_inferred_types(types):
    if len(types) == 1:
        return next(iter(types))
    if types == {"integer", "number"}:
        return "number"
    return "any"


def _is_representable_key(key):
    """True when a key can appear in a dotted schema path."""
    if not isinstance(key, str) or not key or "." in key:
        return False
    return all(0x20 <= ord(ch) != 0x7f
               and not 0xD800 <= ord(ch) <= 0xDFFF for ch in key)


def _is_dynamic_key(key):
    """True for identifier-like keys (ids, UUIDs, tokens, emails)."""
    if not isinstance(key, str):
        return True
    if key.isdigit() or _UUID_KEY_RE.match(key) \
            or _EMAIL_KEY_RE.match(key) or _LONG_HEX_KEY_RE.match(key):
        return True
    return bool(_LONG_TOKEN_KEY_RE.match(key)
                and any(ch.isdigit() for ch in key)
                and any(ch.isalpha() for ch in key))


def _is_dynamic_key_set(keys):
    if len(keys) > INFER_DYNAMIC_CHILD_LIMIT:
        return True
    if len(keys) < 4:
        return False
    dynamic = sum(1 for key in keys if _is_dynamic_key(key))
    return dynamic * 2 > len(keys)


def _is_version_value(value):
    return not isinstance(value, bool) \
        and isinstance(value, (int, float)) and math.isfinite(value)


def _enum_segment_excluded(segment):
    """True for identity/secret-ish last segments (player_name...)."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", segment)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    tokens = [tok.lower() for tok in re.split(r"[^A-Za-z0-9]+", spaced)
              if tok]
    return any(tok in INFER_ENUM_EXCLUDED_SEGMENTS for tok in tokens)


def infer_schema(results, version_field=None, no_version=False,
                 unknown_keys="warn", infer_enums=False):
    """Infer a draft schema from clean sample results.

    Structure only: root/field types, required (present in every
    sample), top-level known keys, and a detected version field.
    Ranges, lengths, and patterns are never inferred, and enums
    only with the explicit infer_enums opt-in (at least
    INFER_ENUM_MIN_SAMPLES samples, 2-8 distinct short identifier
    strings, identity/secret-ish field names excluded), so by
    default observed values are not copied (the version value
    itself is the one exception, as in a hand-written schema).
    Dynamic-key
    objects collapse to their parent field (their keys are never
    copied), but get a "values" spec when the structure of every
    observed map value is consistent (mixed value types get
    none), and keys that cannot appear in a dotted path are
    skipped.  Array elements get an "items" spec
    only when their structure is consistent across every observed
    element (mixed element types get none); object elements infer
    relative "fields" with required meaning present in every
    element, under the same dynamic-key collapse rule (a
    dynamic-key element object likewise gets "values" instead of
    "fields").  Returns
    (schema, notes); the schema
    is self-validated against every sample before it is returned.
    """
    fmt = results[0]["format"]
    total = len(results)
    # unknown_keys may be forced to "ignore" for a dynamic-key
    # top level; nested object specs keep the requested mode.
    spec_unknown_keys = unknown_keys
    notes = []
    root_types = set()
    known = set()
    # path -> {count, types, variant_names, child_keys, overflow}
    observations = {}
    collapsed = set()  # paths whose subtree is not expanded ("" = root)
    skipped = 0
    enum_fields = 0
    item_budget = [INFER_MAX_ITEM_OBSERVATIONS]
    item_overflow = [False]
    item_collapsed = [0]
    item_spec_nodes = [0]
    value_budget = [INFER_MAX_VALUE_OBSERVATIONS]
    value_overflow = [False]
    root_holder = {"item_node": None, "items_overflow": False,
                   "value_refs": [], "values_overflow": False}

    def collect_enum(obs, value, segment):
        if not infer_enums or total < INFER_ENUM_MIN_SAMPLES \
                or not segment or _enum_segment_excluded(segment):
            return
        # Opt-in only: the default mode never collects values.
        # The set is capped and dropped as soon as the field is
        # disqualified, so memory stays bounded.
        if not isinstance(value, str) \
                or not INFER_ENUM_VALUE_RE.match(value):
            obs["enum_values"] = False
        elif obs["enum_values"] is not False:
            values = obs["enum_values"]
            if values is None:
                values = obs["enum_values"] = set()
            values.add(value)
            if len(values) > INFER_ENUM_MAX_VALUES:
                obs["enum_values"] = False

    def new_item_node():
        return {"count": 0, "types": set(), "variant_names": set(),
                "enum_values": None, "children": {},
                "all_keys": set(), "overflow": False,
                "collapsed": False, "item_node": None,
                "items_overflow": False,
                "value_refs": [], "values_overflow": False}

    def hold_map_values(holder, mapping):
        # Keep references so a dynamic-key object can later
        # infer a "values" spec from every observed map value.
        # Keys ride along only to exempt a version entry inside
        # the map; they are never copied into the schema.
        # Budgeted: an over-budget holder simply gets no
        # values spec.
        for key, entry in mapping.items():
            if value_budget[0] <= 0:
                holder["values_overflow"] = True
                value_overflow[0] = True
                return
            value_budget[0] -= 1
            holder["value_refs"].append((key, entry))

    def observe_array_elements(values, holder, segment):
        for element in values:
            if item_budget[0] <= 0:
                holder["items_overflow"] = True
                item_overflow[0] = True
                return
            item_budget[0] -= 1
            if holder["item_node"] is None:
                holder["item_node"] = new_item_node()
            observe_item(element, holder["item_node"], segment)

    def observe_item(value, node, segment):
        nonlocal skipped
        node["count"] += 1
        node["types"].add(_inferred_type(value))
        collect_enum(node, value, segment)
        if isinstance(value, VariantValue):
            node["variant_names"].add(value.name)
        if isinstance(value, list):
            observe_array_elements(value, node, segment)
            return
        if not isinstance(value, dict):
            return
        hold_map_values(node, value)
        keys = list(value)
        for key in keys:
            if isinstance(key, str):
                if len(node["all_keys"]) > INFER_DYNAMIC_CHILD_LIMIT:
                    node["overflow"] = True
                else:
                    node["all_keys"].add(key)
        if _is_dynamic_key_set(keys):
            node["collapsed"] = True
            return
        for key, child in value.items():
            if not _is_representable_key(key):
                skipped += 1
                continue
            child_node = node["children"].get(key)
            if child_node is None:
                child_node = node["children"][key] = new_item_node()
            observe_item(child, child_node, key)

    def build_values_spec(holder, segment, depth=0, skip_key=None):
        """Infer a "values" spec from held map values, or None.

        None when there are no observed values, the observation
        budget ran out, or value structure is inconsistent
        (mixed types): a spec that checks nothing is worse than
        no spec.  Map keys are never copied; skip_key only
        exempts a version entry living inside the map, matching
        the check-time exemption.
        """
        entries = [entry for key, entry in holder["value_refs"]
                   if key != skip_key]
        if not entries or holder["values_overflow"]:
            return None
        node = new_item_node()
        for entry in entries:
            observe_item(entry, node, segment)
        return build_item_spec(node, segment, depth)

    def build_item_spec(node, segment, depth=0):
        nonlocal enum_fields
        if depth > SCHEMA_MAX_SPEC_DEPTH:
            return None
        ftype = _merge_inferred_types(node["types"])
        if ftype == "any":
            # Inconsistent element structure: no items spec at
            # all, rather than a spec that checks nothing.
            return None
        item_spec_nodes[0] += 1
        if item_spec_nodes[0] > INFER_MAX_FIELDS:
            raise UsageError(
                "too many fields to infer a schema (limit %d); "
                "write the schema by hand instead" % INFER_MAX_FIELDS)
        spec = {"type": ftype}
        if ftype == "variant" and len(node["variant_names"]) == 1:
            spec["variant"] = next(iter(node["variant_names"]))
        if ftype == "string" and node["enum_values"] \
                and INFER_ENUM_MIN_VALUES \
                <= len(node["enum_values"]) \
                <= INFER_ENUM_MAX_VALUES:
            spec["enum"] = sorted(node["enum_values"])
            enum_fields += 1
        if ftype == "array" and node["item_node"] is not None \
                and not node["items_overflow"]:
            sub = build_item_spec(node["item_node"], segment,
                                  depth + 1)
            if sub is not None:
                spec["items"] = sub
        if ftype == "object":
            if node["collapsed"] or node["overflow"] \
                    or _is_dynamic_key_set(node["all_keys"]):
                # Dynamic-key element object: keys are not
                # copied, but consistent map values still get
                # a "values" spec.
                values_spec = build_values_spec(
                    node, segment, depth + 1)
                if values_spec is not None:
                    spec["values"] = values_spec
                else:
                    item_collapsed[0] += 1
            else:
                subfields = {}
                for key in sorted(node["children"]):
                    child = node["children"][key]
                    cspec = build_item_spec(child, key, depth + 1)
                    if cspec is None:
                        cspec = {"type": "any"}
                    cspec["required"] = child["count"] == node["count"]
                    subfields[key] = cspec
                spec["fields"] = subfields
                spec["unknown_keys"] = spec_unknown_keys
                spec["known_keys"] = sorted(node["all_keys"])
        return spec

    def observe(value, segments):
        nonlocal skipped
        path = ".".join(segments)
        obs = observations.get(path)
        if obs is None:
            if len(observations) >= 50000:
                raise UsageError(
                    "too many fields to infer a schema (limit %d); "
                    "write the schema by hand instead"
                    % INFER_MAX_FIELDS)
            obs = {"count": 0, "types": set(), "variant_names": set(),
                   "child_keys": set(), "overflow": False,
                   "enum_values": None, "item_node": None,
                   "items_overflow": False,
                   "value_refs": [], "values_overflow": False}
            observations[path] = obs
        obs["count"] += 1
        obs["types"].add(_inferred_type(value))
        collect_enum(obs, value, segments[-1] if segments else "")
        if isinstance(value, VariantValue):
            obs["variant_names"].add(value.name)
        if isinstance(value, list):
            observe_array_elements(
                value, obs, segments[-1] if segments else "")
            return
        if not isinstance(value, dict):
            return
        hold_map_values(obs, value)
        keys = list(value)
        for key in keys:
            if _is_representable_key(key):
                if len(obs["child_keys"]) > INFER_DYNAMIC_CHILD_LIMIT:
                    obs["overflow"] = True
                else:
                    obs["child_keys"].add(key)
        if _is_dynamic_key_set(keys):
            collapsed.add(path)
            return
        for key, child in value.items():
            if not _is_representable_key(key):
                skipped += 1
                continue
            observe(child, segments + (key,))

    for result in results:
        data = result["data"]
        root_types.add(_inferred_type(data))
        if isinstance(data, list):
            observe_array_elements(data, root_holder, "")
            continue
        if not isinstance(data, dict):
            continue
        if fmt == "tres":
            resource = data.get("resource")
            if isinstance(resource, dict):
                known.update(k for k in resource if isinstance(k, str))
            observe(resource, ("resource",))
            continue
        known.update(k for k in data if isinstance(k, str))
        hold_map_values(root_holder, data)
        if _is_dynamic_key_set(list(data)):
            collapsed.add("")
            continue
        for key, child in data.items():
            if not _is_representable_key(key):
                skipped += 1
                continue
            observe(child, (key,))

    # Version field: explicit, disabled, or a single auto candidate.
    version_path = None
    version_values = None
    if version_field is not None:
        segments = split_path(version_field)
        if not segments or ".".join(segments) != version_field or \
                not all(_is_representable_key(s) for s in segments):
            raise UsageError(
                "invalid --version-field path: %r" % version_field)
        values = [get_path(r["data"], version_field) for r in results]
        if not all(_is_version_value(v) for v in values):
            raise UsageError(
                "--version-field %s is missing or not a number in "
                "every sample" % version_field)
        version_path, version_values = version_field, values
    elif not no_version:
        candidates = []
        for candidate in INFER_VERSION_CANDIDATES[fmt]:
            values = [get_path(r["data"], candidate) for r in results]
            if all(_is_version_value(v) for v in values):
                candidates.append((candidate, values))
        if len(candidates) == 1:
            version_path, version_values = candidates[0]
        elif len(candidates) > 1:
            notes.append(
                "note: several version-field candidates found (%s); "
                "none was adopted, pass --version-field to choose"
                % ", ".join(c for c, _v in candidates))

    root_type = _merge_inferred_types(root_types)
    fields = {}
    if root_types == {"object"}:
        # A parent whose child-key union is dynamic collapses too,
        # even when each single sample stayed under the limit.
        for path, obs in observations.items():
            if obs["overflow"] or _is_dynamic_key_set(obs["child_keys"]):
                collapsed.add(path)
        for path in sorted(observations):
            if path == version_path:
                continue
            segments = path.split(".")
            if "" in collapsed or any(
                    ".".join(segments[:i]) in collapsed
                    for i in range(1, len(segments))):
                continue
            obs = observations[path]
            ftype = _merge_inferred_types(obs["types"])
            # A numeric segment can also index into a list through
            # get_path, so do not pin a type when an ancestor was
            # ever an array.
            if segments[-1].isdigit() and any(
                    "array" in observations.get(
                        ".".join(segments[:i]), {}).get("types", ())
                    for i in range(1, len(segments))):
                ftype = "any"
            spec = {"type": ftype}
            if ftype == "variant" and len(obs["variant_names"]) == 1:
                # Every sample used the same constructor: pin it.
                # Differing constructors keep the bare "variant"
                # type, which accepts any Variant value.
                spec["variant"] = next(iter(obs["variant_names"]))
            if ftype == "string" and obs["enum_values"] \
                    and INFER_ENUM_MIN_VALUES \
                    <= len(obs["enum_values"]) \
                    <= INFER_ENUM_MAX_VALUES:
                spec["enum"] = sorted(obs["enum_values"])
                enum_fields += 1
            if ftype == "array" and obs["item_node"] is not None \
                    and not obs["items_overflow"]:
                items_spec = build_item_spec(
                    obs["item_node"], segments[-1])
                if items_spec is not None:
                    spec["items"] = items_spec
            if ftype == "object" and path in collapsed:
                # Dynamic-key map: keys are not copied, but
                # consistent map values get a "values" spec.
                version_segments = split_path(version_path) \
                    if version_path else []
                skip_key = version_segments[-1] if (
                    len(version_segments) == len(segments) + 1
                    and version_segments[:-1] == segments) else None
                values_spec = build_values_spec(
                    obs, segments[-1], depth=1, skip_key=skip_key)
                if values_spec is not None:
                    spec["values"] = values_spec
            spec["required"] = obs["count"] == total
            fields[path] = spec
        if len(fields) > INFER_MAX_FIELDS:
            raise UsageError(
                "too many fields to infer a schema (%d found, limit "
                "%d); write the schema by hand instead"
                % (len(fields), INFER_MAX_FIELDS))
        # A dynamic-key root (or .tres resource) must not copy
        # its keys into known_keys, and unknown-key warnings
        # would fire on every new key: drop both.
        dynamic_top = "" in collapsed or (
            fmt == "tres" and "resource" in collapsed)
        if dynamic_top:
            known_keys = []
            if unknown_keys != "ignore":
                unknown_keys = "ignore"
                notes.append(
                    "note: unknown_keys was set to ignore because "
                    "the top level is a dynamic-key map; its keys "
                    "were not copied")
        elif len(known) > INFER_MAX_FIELDS:
            raise UsageError(
                "too many top-level keys to infer a schema (%d found, "
                "limit %d); write the schema by hand instead"
                % (len(known), INFER_MAX_FIELDS))
        else:
            known_keys = sorted(known)
    else:
        if len(root_types) > 1:
            notes.append(
                "note: samples have different root types; only "
                "root_type was inferred")
            if unknown_keys != "ignore":
                unknown_keys = "ignore"
                notes.append(
                    "note: unknown_keys was set to ignore because "
                    "the root types differ")
        known_keys = []

    schema = {"root_type": root_type}
    if version_path is not None:
        if all(v == version_values[0] for v in version_values):
            schema["version"] = {"path": version_path,
                                 "expected": version_values[0]}
        else:
            schema["version"] = {"path": version_path,
                                 "min": min(version_values),
                                 "max": max(version_values)}
    schema["fields"] = fields
    schema["unknown_keys"] = unknown_keys
    schema["known_keys"] = known_keys
    if root_types == {"array"} and root_holder["item_node"] is not None \
            and not root_holder["items_overflow"]:
        items_spec = build_item_spec(root_holder["item_node"], "")
        if items_spec is not None:
            schema["items"] = items_spec
    if root_types == {"object"} and "" in collapsed \
            and fmt != "tres":
        version_segments = split_path(version_path) \
            if version_path else []
        values_spec = build_values_spec(
            root_holder, "", depth=1,
            skip_key=version_segments[0]
            if len(version_segments) == 1 else None)
        if values_spec is not None:
            schema["values"] = values_spec

    validate_schema_shape(schema)
    for result in results:
        problems = apply_schema(result["data"], schema, fmt)
        if problems:
            codes = ", ".join(sorted({f["code"] for f in problems}))
            raise UsageError(
                "inferred schema failed self-validation against %s "
                "(%s); no schema was written"
                % (result["path"], codes))
    if infer_enums and total < INFER_ENUM_MIN_SAMPLES:
        notes.append(
            "note: --infer-enums needs at least %d samples; no "
            "enums were inferred" % INFER_ENUM_MIN_SAMPLES)
    if enum_fields:
        notes.append(
            "warning: --infer-enums copied observed string values "
            "into enum lists for %d field(s); review them before "
            "sharing the schema" % enum_fields)
    if collapsed:
        notes.append(
            "note: %d dynamic-key object(s) were collapsed to their "
            "parent field (with a values spec when map value "
            "structure was consistent); their keys were not "
            "copied" % len(collapsed))
    if item_collapsed[0]:
        notes.append(
            "note: %d dynamic-key object(s) inside arrays were "
            "collapsed to their element type; their keys were "
            "not copied" % item_collapsed[0])
    if item_overflow[0]:
        notes.append(
            "note: the array-element observation budget (%d) was "
            "exceeded; some arrays got no inferred items spec"
            % INFER_MAX_ITEM_OBSERVATIONS)
    if value_overflow[0]:
        notes.append(
            "note: the map-value observation budget (%d) was "
            "exceeded; some dynamic-key objects got no inferred "
            "values spec" % INFER_MAX_VALUE_OBSERVATIONS)
    if skipped:
        notes.append(
            "note: %d field(s) with keys that cannot appear in a "
            "dotted path were skipped" % skipped)
    return schema, notes


def _rules_path_text(segments):
    return ".".join(segments)


def _get_segments(data, segments):
    current = data
    for segment in segments:
        if not isinstance(current, dict) or segment not in current:
            return _MISSING
        current = current[segment]
    return current


def _representable_segments(segments):
    return bool(segments) and all(
        _is_representable_key(segment) for segment in segments)


def _rename_category(value):
    if isinstance(value, VariantValue):
        return "variant:%s" % value.name
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return "number"
    return type_name(value)


def _copyable_value(value):
    """True when a value can be copied into a rules JSON file."""
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_copyable_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _copyable_value(item)
                   for key, item in value.items())
    return False


def _expand_added_leaves(value, segments, leaves, excluded):
    """Flatten an added subtree to set_default leaf paths.

    Non-empty objects recurse; arrays, scalars, Variants and empty
    containers are leaves.  Keys that cannot appear in a dotted
    path are counted as excluded instead of guessed at.
    """
    if isinstance(value, dict) and value:
        for key in sorted(value, key=lambda k: (str(k).casefold(),
                                                str(k))):
            if not _is_representable_key(key):
                excluded[0] += 1
                continue
            _expand_added_leaves(value[key], segments + (key,),
                                 leaves, excluded)
        return
    leaves.append((segments, value))


def _note_path_list(paths, cap=20):
    texts = sorted(_diff_path_text(path) for path in paths)
    if len(texts) > cap:
        return "%s, and %d more" % (", ".join(texts[:cap]),
                                    len(texts) - cap)
    return ", ".join(texts)


def _segments_overlap(first, second):
    shorter = min(len(first), len(second))
    return first[:shorter] == second[:shorter]


def infer_rules(pairs, version_field=None, no_version=False,
                copy_values=False):
    """Infer draft migration rules from old/new save pairs.

    ``pairs`` is a list of (old_result, new_result) clean load_save
    results of one format, all describing the same version step.
    Only structural changes become operations: strict renames
    (same parent and type category, equal values and a unique
    match in one pair, or the same correspondence in every pair),
    added leaves as set_default with a null placeholder (observed
    values are copied only with copy_values), removed paths as
    remove, and type changes as coerce when coercing the old value
    reproduces the new one.  Same-type changes are play data and
    are ignored; set and clamp are never inferred.  The result is
    marked ``"draft": true``, which migrate refuses until a human
    reviews it and removes the field.  Returns (rules, notes);
    save values never appear in the notes.
    """
    fmt = pairs[0][0]["format"]
    total = len(pairs)
    notes = []

    # --- version step -------------------------------------------------
    version_segments = None
    from_version = to_version = None

    def version_values(segments):
        olds = [_get_segments(old["data"], segments)
                for old, _new in pairs]
        news = [_get_segments(new["data"], segments)
                for _old, new in pairs]
        if all(_is_version_value(value) for value in olds + news):
            return olds, news
        return None

    def adopt_version(segments, olds, news):
        nonlocal version_segments, from_version, to_version
        if len(set(olds)) != 1 or len(set(news)) != 1:
            raise UsageError(
                "pairs do not describe one version step (old "
                "versions %s, new versions %s); infer one step at "
                "a time" % (", ".join(str(v) for v in sorted(set(olds))),
                            ", ".join(str(v) for v in sorted(set(news)))))
        if olds[0] >= news[0]:
            raise UsageError(
                "version does not move forward (%s -> %s); "
                "downgrade and same-version pairs cannot infer "
                "migration rules" % (olds[0], news[0]))
        version_segments = segments
        from_version, to_version = olds[0], news[0]

    if version_field is not None:
        segments = tuple(split_path(version_field))
        if not segments or ".".join(segments) != version_field \
                or not _representable_segments(segments):
            raise UsageError(
                "invalid --version-field path: %r" % version_field)
        if fmt == "tres" and segments[0] != "resource":
            segments = ("resource",) + segments
        values = version_values(segments)
        if values is None:
            raise UsageError(
                "--version-field %s is missing or not a number in "
                "every old and new save" % version_field)
        adopt_version(segments, values[0], values[1])
    elif not no_version:
        candidates = []
        for candidate in INFER_VERSION_CANDIDATES[fmt]:
            segments = tuple(split_path(candidate))
            values = version_values(segments)
            if values is not None:
                candidates.append((segments, values))
        if len(candidates) == 1:
            segments, values = candidates[0]
            adopt_version(segments, values[0], values[1])
        elif len(candidates) > 1:
            notes.append(
                "note: several version-field candidates found (%s); "
                "none was adopted, pass --version-field to choose"
                % ", ".join(_rules_path_text(c[0])
                            for c in candidates))
        else:
            notes.append(
                "note: no version field was detected; from_version "
                "and to_version were omitted")

    # --- per-pair diffs ------------------------------------------------
    excluded = 0
    tres_excluded = 0
    changed_count = 0
    changed_paths = set()
    pair_entries = []  # per pair: list of representable entries
    for old_result, new_result in pairs:
        changes = []
        counters = {"added": 0, "removed": 0, "changed": 0,
                    "type_changed": 0, "unchanged": 0, "ignored": 0,
                    "sequence_fallbacks": []}
        options = {"ignore": [], "strict_number_types": False,
                   "array_mode": "index",
                   "_sequence_work_remaining":
                       DIFF_SEQUENCE_WORK_BUDGET,
                   "_fingerprint_cache": {}}
        both_tres = fmt == "tres"
        diff_values(_diff_normalize(old_result, both_tres),
                    _diff_normalize(new_result, both_tres), [],
                    options, changes, counters)
        entries = []
        for entry in changes:
            segments = tuple(entry["path_segments"])
            if fmt == "tres" and segments and segments[0] in (
                    "ext_resource", "sub_resource"):
                tres_excluded += 1
                continue
            if version_segments is not None \
                    and segments == version_segments:
                continue
            if not _representable_segments(segments):
                excluded += 1
                continue
            if entry["kind"] == "changed":
                changed_count += 1
                changed_paths.add(segments)
                continue
            entries.append((segments, entry))
        pair_entries.append(entries)

    # --- rename candidates ---------------------------------------------
    edges = {}
    for pair_index, entries in enumerate(pair_entries):
        removed = [(seg, entry) for seg, entry in entries
                   if entry["kind"] == "removed"]
        added = [(seg, entry) for seg, entry in entries
                 if entry["kind"] == "added"]
        candidates = []
        for rseg, rentry in removed:
            for aseg, aentry in added:
                if rseg[:-1] != aseg[:-1]:
                    continue
                if _rename_category(rentry["_old"]) \
                        != _rename_category(aentry["_new"]):
                    continue
                equal = _diff_equal_leaf_count(
                    rentry["_old"], aentry["_new"], False) is not None
                candidates.append((rseg, aseg, equal))
        for rseg, aseg, equal in candidates:
            edge = edges.setdefault((rseg, aseg), {
                "present": set(), "equal_unique": set(),
                "candidate_unique": set()})
            edge["present"].add(pair_index)
            if sum(1 for c in candidates if c[0] == rseg) == 1 \
                    and sum(1 for c in candidates if c[1] == aseg) == 1:
                edge["candidate_unique"].add(pair_index)
            if equal and sum(
                    1 for c in candidates if c[2] and c[0] == rseg) == 1 \
                    and sum(
                        1 for c in candidates
                        if c[2] and c[1] == aseg) == 1:
                edge["equal_unique"].add(pair_index)
    adopted_renames = []
    for (rseg, aseg), edge in sorted(edges.items()):
        if len(edge["present"]) != total:
            continue
        if total == 1 and edge["equal_unique"]:
            adopted_renames.append((rseg, aseg))
        elif total >= 2 and (len(edge["candidate_unique"]) == total
                             or len(edge["equal_unique"]) == total):
            adopted_renames.append((rseg, aseg))
    # Defensive: never adopt two renames sharing an endpoint.
    endpoint_counts = {}
    for rseg, aseg in adopted_renames:
        endpoint_counts[rseg] = endpoint_counts.get(rseg, 0) + 1
        endpoint_counts[aseg] = endpoint_counts.get(aseg, 0) + 1
    adopted_renames = [
        (rseg, aseg) for rseg, aseg in adopted_renames
        if endpoint_counts[rseg] == 1 and endpoint_counts[aseg] == 1]
    rename_sources = {rseg for rseg, _a in adopted_renames}
    rename_destinations = {aseg for _r, aseg in adopted_renames}
    unadopted_renames = [
        edge for edge in sorted(edges)
        if edge not in adopted_renames
        and edge[0] not in rename_sources
        and edge[1] not in rename_destinations]

    # --- remaining added / removed / type-changed ----------------------
    added_leaves = {}   # segments -> [(pair_index, value)]
    removed_paths = {}  # segments -> set(pair_index)
    type_changed_paths = {}
    leaf_excluded = [0]
    for pair_index, entries in enumerate(pair_entries):
        for segments, entry in entries:
            if entry["kind"] == "added" \
                    and segments not in rename_destinations:
                leaves = []
                _expand_added_leaves(entry["_new"], segments, leaves,
                                     leaf_excluded)
                for leaf_segments, value in leaves:
                    added_leaves.setdefault(leaf_segments, []).append(
                        (pair_index, value))
            elif entry["kind"] == "removed" \
                    and segments not in rename_sources:
                removed_paths.setdefault(segments, set()).add(pair_index)
            elif entry["kind"] == "type_changed":
                type_changed_paths.setdefault(segments, set()).add(
                    pair_index)
    excluded += leaf_excluded[0]

    reserved = list(rename_sources | rename_destinations)
    conflicts = 0

    # --- coerce ---------------------------------------------------------
    coerce_ops = []
    unadopted_coerce = []
    for segments in sorted(type_changed_paths):
        if any(_segments_overlap(segments, other)
               for other in reserved):
            conflicts += 1
            unadopted_coerce.append(segments)
            continue
        targets = set()
        evidence = False
        ok = True
        for old_result, new_result in pairs:
            old_value = _get_segments(old_result["data"], segments)
            new_value = _get_segments(new_result["data"], segments)
            if old_value is _MISSING or new_value is _MISSING:
                ok = False
                break
            target = _diff_type(new_value)
            targets.add(target)
            if target not in ("integer", "number", "string",
                              "boolean"):
                ok = False
                break
            if _diff_type(old_value) == target:
                continue
            try:
                coerced = _coerce(old_value, target)
            except (ValueError, TypeError):
                ok = False
                break
            if _diff_equal_leaf_count(coerced, new_value,
                                      False) is None:
                ok = False
                break
            evidence = True
        if ok and evidence and len(targets) == 1:
            coerce_ops.append({"op": "coerce",
                               "path": _rules_path_text(segments),
                               "to": next(iter(targets))})
            reserved.append(segments)
        else:
            unadopted_coerce.append(segments)

    # --- set_default ------------------------------------------------------
    set_default_ops = []  # (segments, op, placeholder, copied)
    optional_added = []
    copy_skipped = 0
    for segments in sorted(added_leaves):
        new_values = [_get_segments(new["data"], segments)
                      for _old, new in pairs]
        if any(value is _MISSING for value in new_values):
            optional_added.append(segments)
            continue
        if any(_segments_overlap(segments, other)
               for other in reserved):
            conflicts += 1
            optional_added.append(segments)
            continue
        first = new_values[0]
        placeholder = False
        copied = False
        if (isinstance(first, (dict, list)) and not first
                and all(type(value) is type(first) and not value
                        for value in new_values)):
            # Empty containers are structure, not observed data.
            value = copy.deepcopy(first)
        elif copy_values and _copyable_value(first) and all(
                _diff_equal_leaf_count(first, value, False) is not None
                for value in new_values[1:]):
            value = copy.deepcopy(first)
            copied = True
        else:
            value = None
            placeholder = True
            if copy_values:
                copy_skipped += 1
        set_default_ops.append((segments, {
            "op": "set_default", "path": _rules_path_text(segments),
            "value": value}, placeholder, copied))
    # A placeholder ancestor would block its descendant leaves when
    # applied (null is not a container); drop the ancestor.
    kept_set_defaults = []
    for item in set_default_ops:
        segments, _op, placeholder, _copied = item
        if placeholder and any(
                other != segments and len(other) > len(segments)
                and other[:len(segments)] == segments
                for other, _o, _p, _c in set_default_ops):
            conflicts += 1
            continue
        kept_set_defaults.append(item)
    set_default_ops = kept_set_defaults

    # --- remove -----------------------------------------------------------
    remove_ops = []
    unadopted_remove = []
    set_default_paths = [segments for segments, _o, _p, _c
                         in set_default_ops]
    for segments in sorted(removed_paths,
                           key=lambda s: (len(s), s)):
        if any(_get_segments(new["data"], segments) is not _MISSING
               for _old, new in pairs):
            unadopted_remove.append(segments)
            continue
        if any(_segments_overlap(segments, other)
               for other in reserved + set_default_paths):
            conflicts += 1
            unadopted_remove.append(segments)
            continue
        if any(len(kept) < len(segments)
               and segments[:len(kept)] == kept
               for kept, _op in remove_ops):
            continue  # ancestor remove already covers it
        remove_ops.append((segments, {
            "op": "remove", "path": _rules_path_text(segments)}))

    operations = (
        [{"op": "rename", "from": _rules_path_text(rseg),
          "to": _rules_path_text(aseg)}
         for rseg, aseg in adopted_renames]
        + coerce_ops
        + [op for _seg, op, _p, _c in set_default_ops]
        + [op for _seg, op in remove_ops])

    rules = {"draft": True}
    if version_segments is not None:
        rules["from_version"] = from_version
        rules["to_version"] = to_version
        rules["version_path"] = _rules_path_text(version_segments)
    rules["operations"] = operations

    # --- self-validation --------------------------------------------------
    # Apply the draft (without the draft marker) to every old save;
    # an operation that fails is dropped with a note rather than
    # shipped broken, like schema inference self-validation.
    dropped = []
    while True:
        trial = {key: value for key, value in rules.items()
                 if key != "draft"}
        trial["operations"] = operations
        validate_rules_shape(trial)
        failure = None
        migrated = []
        for old_result, _new in pairs:
            new_data, changes, findings, fatal = apply_migration(
                old_result["data"], trial, fmt)
            migrated.append(new_data)
            if fatal:
                failure = (changes, findings)
                break
        if failure is None:
            break
        changes, findings = failure
        if len(changes) >= len(operations):
            codes = ", ".join(sorted({f["code"] for f in findings}))
            raise UsageError(
                "inferred rules failed self-validation (%s); no "
                "rules were written" % codes)
        dropped.append(operations.pop(len(changes)))
    residual = {"added": 0, "removed": 0, "changed": 0,
                "type_changed": 0}
    for (old_result, new_result), new_data in zip(pairs, migrated):
        changes = []
        counters = {"added": 0, "removed": 0, "changed": 0,
                    "type_changed": 0, "unchanged": 0, "ignored": 0,
                    "sequence_fallbacks": []}
        options = {"ignore": [], "strict_number_types": False,
                   "array_mode": "index",
                   "_sequence_work_remaining":
                       DIFF_SEQUENCE_WORK_BUDGET,
                   "_fingerprint_cache": {}}
        diff_values(new_data, new_result["data"], [], options,
                    changes, counters)
        for entry in changes:
            residual[entry["kind"]] += 1

    # --- notes (paths and counts only, never values) ----------------------
    if unadopted_renames:
        texts = ["%s -> %s" % (_diff_path_text(rseg),
                               _diff_path_text(aseg))
                 for rseg, aseg in unadopted_renames]
        shown = ", ".join(texts[:20])
        if len(texts) > 20:
            shown += ", and %d more" % (len(texts) - 20)
        notes.append(
            "note: %d possible rename candidate(s) were not adopted "
            "(not equal-valued and unique, or not consistent across "
            "every pair): %s" % (len(texts), shown))
    placeholder_paths = [segments for segments, op, placeholder, _c
                         in set_default_ops
                         if placeholder and op in operations]
    copied_count = sum(1 for _seg, op, _p, copied in set_default_ops
                       if copied and op in operations)
    if placeholder_paths:
        notes.append(
            "note: %d set_default operation(s) carry a null "
            "placeholder value to fill in during review: %s"
            % (len(placeholder_paths),
               _note_path_list(placeholder_paths)))
    if copied_count:
        notes.append(
            "warning: --copy-values copied observed values into %d "
            "set_default operation(s); review them before sharing "
            "the rules" % copied_count)
    if copy_skipped:
        notes.append(
            "note: %d added value(s) could not be copied (they "
            "differ between pairs or are not plain JSON values) "
            "and carry a null placeholder instead" % copy_skipped)
    if unadopted_coerce:
        notes.append(
            "note: %d type change(s) were not inferred as coerce "
            "(coercing the old value does not reproduce the new "
            "one): %s" % (len(unadopted_coerce),
                          _note_path_list(unadopted_coerce)))
    if optional_added:
        notes.append(
            "note: %d added path(s) were not inferred as "
            "set_default (absent from some new saves, or "
            "conflicting with another operation): %s"
            % (len(optional_added), _note_path_list(optional_added)))
    if unadopted_remove:
        notes.append(
            "note: %d removed path(s) were not inferred as remove "
            "(still present in some new saves, or conflicting "
            "with another operation): %s"
            % (len(unadopted_remove),
               _note_path_list(unadopted_remove)))
    if changed_count:
        notes.append(
            "note: %d changed path(s) were ignored as play data "
            "(set and clamp are never inferred): %s"
            % (changed_count, _note_path_list(changed_paths)))
    if excluded:
        notes.append(
            "note: %d change(s) under array indexes or keys that "
            "cannot appear in a dotted path were excluded"
            % excluded)
    if tres_excluded:
        notes.append(
            "note: %d ext_resource/sub_resource change(s) were "
            "excluded; rules only cover resource properties"
            % tres_excluded)
    if conflicts:
        notes.append(
            "note: %d candidate operation(s) conflicted with "
            "another inferred operation and were dropped" % conflicts)
    if dropped:
        notes.append(
            "note: %d operation(s) failed self-validation against "
            "the old saves and were dropped: %s"
            % (len(dropped), ", ".join(
                "%s %s" % (op["op"],
                           op.get("path") or op.get("from"))
                for op in dropped)))
    residual_total = sum(residual.values())
    if residual_total:
        notes.append(
            "note: self-validation residual differences across %d "
            "pair(s): %d added, %d removed, %d changed, %d "
            "type-changed (play data, placeholders and unadopted "
            "candidates remain for review)"
            % (total, residual["added"], residual["removed"],
               residual["changed"], residual["type_changed"]))
    return rules, notes



def _load_inference_samples(args, paths=None):
    if paths is None:
        paths = args.from_files
    if len(paths) > INFER_MAX_SAMPLES:
        raise UsageError(
            "too many samples: %d given, limit is %d"
            % (len(paths), INFER_MAX_SAMPLES))
    total_bytes = 0
    for path in paths:
        try:
            st = os.stat(path)
        except OSError as exc:
            raise UsageError("cannot access %s: %s"
                             % (path, exc.strerror or exc))
        if stat.S_ISDIR(st.st_mode):
            raise UsageError(
                "directories are not accepted as inference samples; "
                "name each sample file: %s" % path)
        if not stat.S_ISREG(st.st_mode):
            raise UsageError("not a regular file: %s" % path)
        total_bytes += st.st_size
        if total_bytes > INFER_MAX_TOTAL_BYTES:
            raise UsageError(
                "samples are too large in total (limit %d MB)"
                % (INFER_MAX_TOTAL_BYTES // (1024 * 1024)))
    results = []
    for path in paths:
        result = load_save(
            path, args.input_format or "auto",
            args.max_file_mb if args.max_file_mb is not None
            else DEFAULT_MAX_MB,
            args.project_root, checksum=args.checksum or "auto")
        if result["findings"] or not result["parse_ok"]:
            codes = ", ".join(sorted(
                {f["code"] for f in result["findings"]})) or "unparsed"
            raise UsageError(
                "sample %s is not clean (%s); inference needs "
                "known-good samples without errors or warnings"
                % (path, codes))
        results.append(result)
    formats = {r["format"] for r in results}
    if len(formats) > 1:
        raise UsageError(
            "samples mix formats (%s); infer from one format at a time"
            % ", ".join(sorted(formats)))
    return results


def _write_init_text(path, text, protected_paths=()):
    if not path:
        sys.stdout.write(text)
        return 0
    for protected in protected_paths:
        if protected and _same_file(path, protected):
            raise UsageError(
                "output is an input sample; originals are never "
                "modified, choose a different output path: %s" % path)
    if os.path.exists(path):
        raise UsageError("file already exists, not overwriting: %s"
                         % path)
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except OSError as exc:
        raise UsageError("cannot write %s: %s"
                         % (path, exc.strerror or exc))
    print("wrote %s" % _text_safe(path))
    return 0


def cmd_init_schema(args):
    if not args.from_files:
        if args.input_format is not None \
                or args.max_file_mb is not None \
                or args.project_root is not None \
                or args.checksum is not None \
                or args.version_field is not None \
                or args.no_version \
                or args.infer_enums \
                or args.unknown_keys is not None:
            raise UsageError(
                "inference options require --from FILE; without "
                "--from, init-schema prints the fixed template")
        text = json.dumps(SCHEMA_TEMPLATE, ensure_ascii=False,
                          indent=2) + "\n"
        return _write_init_text(args.path, text)
    if args.path:
        for sample in args.from_files:
            if _same_file(args.path, sample):
                raise UsageError(
                    "output is an input sample; originals are never "
                    "modified, choose a different output path: %s"
                    % args.path)
        if os.path.exists(args.path):
            raise UsageError("file already exists, not overwriting: %s"
                             % args.path)
    results = _load_inference_samples(args)
    schema, notes = infer_schema(
        results, version_field=args.version_field,
        no_version=args.no_version,
        unknown_keys=args.unknown_keys or "warn",
        infer_enums=args.infer_enums)
    # ensure_ascii keeps unusual key names round-trippable.
    text = json.dumps(schema, ensure_ascii=True, indent=2) + "\n"
    status = _write_init_text(args.path, text,
                              protected_paths=args.from_files)
    for note in notes:
        print(_text_safe(note), file=sys.stderr)
    print("note: inferred schema is a draft; review required fields "
          "and add ranges from your game rules before relying "
          "on it", file=sys.stderr)
    return status


def cmd_init_rules(args):
    if not args.from_diff:
        if args.input_format is not None \
                or args.max_file_mb is not None \
                or args.project_root is not None \
                or args.checksum is not None \
                or args.version_field is not None \
                or args.no_version \
                or args.copy_values:
            raise UsageError(
                "inference options require --from-diff OLD NEW; "
                "without it, init-rules prints the fixed template")
        text = json.dumps(RULES_TEMPLATE, ensure_ascii=False,
                          indent=2) + "\n"
        return _write_init_text(args.path, text)
    input_paths = [path for pair in args.from_diff for path in pair]
    if args.path:
        for sample in input_paths:
            if _same_file(args.path, sample):
                raise UsageError(
                    "output is an input sample; originals are never "
                    "modified, choose a different output path: %s"
                    % args.path)
        if os.path.exists(args.path):
            raise UsageError("file already exists, not overwriting: %s"
                             % args.path)
    results = _load_inference_samples(args, paths=input_paths)
    pairs = [(results[index], results[index + 1])
             for index in range(0, len(results), 2)]
    rules, notes = infer_rules(
        pairs, version_field=args.version_field,
        no_version=args.no_version, copy_values=args.copy_values)
    # ensure_ascii keeps unusual key names round-trippable.
    text = json.dumps(rules, ensure_ascii=True, indent=2) + "\n"
    status = _write_init_text(args.path, text,
                              protected_paths=input_paths)
    for note in notes:
        print(_text_safe(note), file=sys.stderr)
    print("note: inferred rules are a draft (\"draft\": true); "
          "migrate refuses draft rules, so review every operation, "
          "fill in placeholder values, and remove the draft field "
          "before relying on them", file=sys.stderr)
    return status


def cmd_init(template):
    def run(args):
        text = json.dumps(template, ensure_ascii=False, indent=2) + "\n"
        return _write_init_text(args.path, text)
    return run


COMPLETION_COMMANDS = ("check", "migrate", "migrate-batch",
                       "triage", "report",
                       "cloud-check", "diff",
                       "init-schema", "init-rules", "init-config",
                       "completion")
COMPLETION_SHELLS = ("bash", "zsh", "fish")
COMPLETION_OPTIONS = {
    "check": ("--config", "--schema", "--input-format", "--format",
              "--fail-on", "--max-file-mb", "--project-root",
              "--checksum", "--baseline", "--write-baseline",
              "--force", "--exclude", "--include-hidden", "--max-files",
              "--max-total-mb", "--watch", "--watch-interval",
              "--watch-max-runs", "--help", "-h"),
    "migrate": ("--config", "--rules", "--to-version", "--schema",
                "--output", "--force",
                "--input-format", "--format", "--max-file-mb",
                "--project-root", "--checksum", "--help", "-h"),
    "migrate-batch": ("--config", "--rules", "--to-version",
                      "--schema", "--expect-versions",
                      "--determinism-check",
                      "--input-format", "--format",
                      "--max-file-mb", "--project-root",
                      "--checksum", "--exclude", "--include-hidden",
                      "--max-files", "--max-total-mb",
                      "--help", "-h"),
    "triage": ("--config", "--schema", "--input-format", "--format",
               "--max-file-mb", "--project-root", "--checksum",
               "--exclude", "--include-hidden", "--max-files",
               "--max-total-mb", "--top", "--help", "-h"),
    "report": ("--config", "--schema", "--input-format", "--format",
               "--max-file-mb", "--project-root", "--checksum",
               "--exclude", "--include-hidden", "--max-files",
               "--max-total-mb", "--help", "-h"),
    "cloud-check": ("--config", "--schema", "--input-format",
                    "--format", "--max-file-mb", "--project-root",
                    "--checksum", "--exclude", "--include-hidden",
                    "--max-files", "--max-total-mb", "--help", "-h"),
    "diff": ("--config", "--format", "--show-values", "--ignore",
             "--max-changes", "--stat", "--exit-zero",
             "--input-format", "--input-format-old",
             "--input-format-new", "--max-file-mb", "--project-root",
             "--checksum", "--strict-number-types", "--array-mode",
             "--help", "-h"),
    "init-schema": ("--from", "--input-format", "--max-file-mb",
                    "--project-root", "--checksum", "--version-field",
                    "--no-version", "--infer-enums", "--unknown-keys",
                    "--help", "-h"),
    "init-rules": ("--from-diff", "--input-format", "--max-file-mb",
                   "--project-root", "--checksum", "--version-field",
                   "--no-version", "--copy-values", "--help", "-h"),
    "init-config": ("--help", "-h"),
    "completion": ("--help", "-h"),
}
COMPLETION_VALUE_OPTIONS = frozenset((
    "--schema", "--input-format", "--format", "--fail-on",
    "--max-file-mb", "--project-root", "--rules", "--output",
    "--checksum", "--baseline", "--write-baseline", "--config",
    "--exclude", "--max-files", "--max-total-mb", "--top",
    "--ignore", "--max-changes", "--input-format-old",
    "--input-format-new", "--from", "--from-diff", "--version-field",
    "--unknown-keys", "--array-mode", "--to-version",
    "--expect-versions",
    "--watch-interval", "--watch-max-runs",
))
COMPLETION_PATH_OPTIONS = (
    "--schema", "--project-root", "--rules", "--output",
    "--baseline", "--write-baseline", "--config", "--from",
    "--from-diff",
)
# Value options whose value is a number, a glob or a dotted path:
# completion must not offer file names for these.
COMPLETION_OTHER_VALUE_OPTIONS = (
    "--max-file-mb", "--exclude", "--max-files", "--max-total-mb",
    "--top", "--ignore", "--max-changes", "--version-field",
    "--to-version", "--watch-interval", "--watch-max-runs",
    "--expect-versions",
)
# --format choices differ per command: only check has github/sarif;
# migrate has neither github/sarif nor html.
COMPLETION_FORMATS = {
    "check": "text json github sarif html",
    "migrate": "text json",
    "migrate-batch": "text json",
    "triage": "text json html",
    "report": "text json html",
    "cloud-check": "text json html",
    "diff": "text json",
}
# --input-format choices differ per command: only check accepts
# store-var (stage 1), like --format choices above.
COMPLETION_INPUT_FORMATS = {
    "check": "auto json config tres store-var",
    "other": "auto json config tres",
}
COMPLETION_CHOICES = {
    "--fail-on": "error warning never",
    "--input-format-old": "auto json config tres",
    "--input-format-new": "auto json config tres",
    "--checksum": "auto off",
    "--unknown-keys": "warn error ignore",
    "--array-mode": "index sequence",
}


def render_completion(shell):
    """Return a shell completion script for bash, zsh or fish."""
    commands = " ".join(COMPLETION_COMMANDS)
    shells = " ".join(COMPLETION_SHELLS)
    path_pattern = "|".join(COMPLETION_PATH_OPTIONS)
    other_pattern = "|".join(COMPLETION_OTHER_VALUE_OPTIONS)
    if shell == "bash":
        lines = [
            "# bash completion for %s" % TOOL,
            "_godot_save_doctor() {",
            "    local cur prev cmd opts opt val i",
            "    COMPREPLY=()",
            "    cur=\"${COMP_WORDS[COMP_CWORD]}\"",
            "    prev=\"${COMP_WORDS[COMP_CWORD-1]}\"",
            "    cmd=\"${COMP_WORDS[1]}\"",
            "    # COMP_WORDBREAKS splits --format=json at the = sign:",
            "    # prev is \"=\" and the option is the word before it.",
            "    if [ \"$prev\" = \"=\" ] && [ \"$COMP_CWORD\" -ge 3 ]; then",
            "        opt=\"${COMP_WORDS[COMP_CWORD-2]}\"",
            "        case \"$opt\" in",
            "            --format)",
            "                if [ \"$cmd\" = \"check\" ]; then",
            "                    COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["check"],
            "                elif [ \"$cmd\" = \"triage\" ] || "
            "[ \"$cmd\" = \"report\" ] || "
                "[ \"$cmd\" = \"cloud-check\" ]; then",
            "                    COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["triage"],
            "                else",
            "                    COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["migrate"],
            "                fi",
            "                return 0 ;;",
        ]
        lines += [
            "            --input-format)",
            "                if [ \"$cmd\" = \"check\" ]; then",
            "                    COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_INPUT_FORMATS["check"],
            "                else",
            "                    COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_INPUT_FORMATS["other"],
            "                fi",
            "                return 0 ;;",
        ]
        for option, choices in COMPLETION_CHOICES.items():
            lines += [
                "            %s)" % option,
                "                COMPREPLY=( $(compgen -W "
                "\"%s\" -- \"$cur\") )" % choices,
                "                return 0 ;;",
            ]
        lines += [
            "            %s)" % path_pattern,
            "                return 0 ;;",
            "            %s)" % other_pattern,
            "                compopt +o default 2>/dev/null",
            "                return 0 ;;",
            "        esac",
            "    fi",
            "    case \"$prev\" in",
            "        --format)",
            "            if [ \"$cur\" = \"=\" ]; then",
            "                if [ \"$cmd\" = \"check\" ]; then",
            "                    COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("=" + c
                       for c in COMPLETION_FORMATS["check"].split()),
            "                elif [ \"$cmd\" = \"triage\" ] || "
            "[ \"$cmd\" = \"report\" ] || "
                "[ \"$cmd\" = \"cloud-check\" ]; then",
            "                    COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("=" + c
                       for c in COMPLETION_FORMATS["triage"].split()),
            "                else",
            "                    COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("=" + c
                       for c in COMPLETION_FORMATS["migrate"].split()),
            "                fi",
            "            elif [ \"$cmd\" = \"check\" ]; then",
            "                COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["check"],
            "            elif [ \"$cmd\" = \"triage\" ] || "
            "[ \"$cmd\" = \"report\" ] || "
                "[ \"$cmd\" = \"cloud-check\" ]; then",
            "                COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["triage"],
            "            else",
            "                COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_FORMATS["migrate"],
            "            fi",
            "            return 0 ;;",
        ]
        lines += [
            "        --input-format)",
            "            if [ \"$cur\" = \"=\" ]; then",
            "                if [ \"$cmd\" = \"check\" ]; then",
            "                    COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("=" + c
                       for c in COMPLETION_INPUT_FORMATS["check"].split()),
            "                else",
            "                    COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("=" + c
                       for c in COMPLETION_INPUT_FORMATS["other"].split()),
            "                fi",
            "            elif [ \"$cmd\" = \"check\" ]; then",
            "                COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_INPUT_FORMATS["check"],
            "            else",
            "                COMPREPLY=( $(compgen -W "
            "\"%s\" -- \"$cur\") )" % COMPLETION_INPUT_FORMATS["other"],
            "            fi",
            "            return 0 ;;",
        ]
        for option, choices in COMPLETION_CHOICES.items():
            lines += [
                "        %s)" % option,
                "            if [ \"$cur\" = \"=\" ]; then",
                "                COMPREPLY=( $(compgen -W \"%s\" "
                "-- \"$cur\") )"
                % " ".join("=" + c for c in choices.split()),
                "            else",
                "                COMPREPLY=( $(compgen -W "
                "\"%s\" -- \"$cur\") )" % choices,
                "            fi",
                "            return 0 ;;",
            ]
        lines += [
            "        %s)" % path_pattern,
            "            return 0 ;;",
            "        %s)" % other_pattern,
            "            compopt +o default 2>/dev/null",
            "            return 0 ;;",
            "    esac",
            "    # Equals form in one word (COMP_WORDBREAKS without =).",
            "    case \"$cur\" in",
            "        --format=*)",
            "            if [ \"$cmd\" = \"check\" ]; then",
            "                COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["check"].split()),
            "            elif [ \"$cmd\" = \"triage\" ] || "
            "[ \"$cmd\" = \"report\" ] || "
                "[ \"$cmd\" = \"cloud-check\" ]; then",
            "                COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["triage"].split()),
            "            else",
            "                COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["migrate"].split()),
            "            fi",
            "            return 0 ;;",
        ]
        lines += [
            "        --input-format=*)",
            "            if [ \"$cmd\" = \"check\" ]; then",
            "                COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("--input-format=" + c
                       for c in COMPLETION_INPUT_FORMATS["check"].split()),
            "            else",
            "                COMPREPLY=( $(compgen -W \"%s\" "
            "-- \"$cur\") )"
            % " ".join("--input-format=" + c
                       for c in COMPLETION_INPUT_FORMATS["other"].split()),
            "            fi",
            "            return 0 ;;",
        ]
        for option, choices in COMPLETION_CHOICES.items():
            lines += [
                "        %s=*)" % option,
                "            COMPREPLY=( $(compgen -W \"%s\" "
                "-- \"$cur\") )"
                % " ".join(option + "=" + c for c in choices.split()),
                "            return 0 ;;",
            ]
        lines += [
            "        %s)"
            % "|".join(o + "=*" for o in COMPLETION_PATH_OPTIONS),
            "            opt=\"${cur%%=*}\"",
            "            val=\"${cur#*=}\"",
            "            local IFS=$'\\n'",
            "            COMPREPLY=( $(compgen -f -- \"$val\") )",
            "            for i in \"${!COMPREPLY[@]}\"; do",
            "                if [ -d \"${COMPREPLY[i]}\" ]; then",
            "                    COMPREPLY[i]=\"$opt=${COMPREPLY[i]}/\"",
            "                else",
            "                    COMPREPLY[i]=\"$opt=${COMPREPLY[i]}\"",
            "                fi",
            "            done",
            "            if [ \"${#COMPREPLY[@]}\" -eq 1 ]; then",
            "                case \"${COMPREPLY[0]}\" in",
            "                    */) compopt -o nospace 2>/dev/null ;;",
            "                esac",
            "            fi",
            "            return 0 ;;",
            "        %s)"
            % "|".join(o + "=*"
                       for o in COMPLETION_OTHER_VALUE_OPTIONS),
            "            compopt +o default 2>/dev/null",
            "            return 0 ;;",
            "    esac",
            "    if [ \"$COMP_CWORD\" -eq 1 ]; then",
            "        COMPREPLY=( $(compgen -W \"%s --help -h --version\" "
            "-- \"$cur\") )" % commands,
            "        return 0",
            "    fi",
            "    if [ \"$cmd\" = \"completion\" ]; then",
            "        if [ \"$COMP_CWORD\" -eq 2 ]; then",
            "            COMPREPLY=( $(compgen -W \"%s --help -h\" "
            "-- \"$cur\") )" % shells,
            "        fi",
            "        return 0",
            "    fi",
            "    case \"$cur\" in",
            "        -*) ;;",
            "        *) return 0 ;;",
            "    esac",
            "    case \"$cmd\" in",
        ]
        for command in COMPLETION_COMMANDS:
            if command == "completion":
                continue
            lines.append(
                "        %s) opts=\"%s\" ;;"
                % (command, " ".join(COMPLETION_OPTIONS[command])))
        lines += [
            "        *) opts=\"--help -h --version\" ;;",
            "    esac",
            "    COMPREPLY=( $(compgen -W \"$opts\" -- \"$cur\") )",
            "    return 0",
            "}",
            "complete -o default -F _godot_save_doctor %s" % TOOL,
        ]
        return "\n".join(lines) + "\n"
    if shell == "zsh":
        lines = [
            "#compdef %s" % TOOL,
            "# zsh completion for %s" % TOOL,
            "_godot_save_doctor() {",
            "    local -a commands shells",
            "    commands=(%s)" % commands,
            "    shells=(%s)" % shells,
            "    if (( CURRENT == 2 )); then",
            "        compadd -- $commands --help -h --version",
            "        return",
            "    fi",
            "    case \"${words[CURRENT]}\" in",
            "        --format=*)",
            "            if [[ \"${words[2]}\" == \"check\" ]]; then",
            "                compadd -- %s"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["check"].split()),
            "            elif [[ \"${words[2]}\" == \"triage\" || "
            "\"${words[2]}\" == \"report\" || "
            "\"${words[2]}\" == \"cloud-check\" ]]; then",
            "                compadd -- %s"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["triage"].split()),
            "            else",
            "                compadd -- %s"
            % " ".join("--format=" + c
                       for c in COMPLETION_FORMATS["migrate"].split()),
            "            fi",
            "            return ;;",
        ]
        lines += [
            "        --input-format=*)",
            "            if [[ \"${words[2]}\" == \"check\" ]]; then",
            "                compadd -- %s"
            % " ".join("--input-format=" + c
                       for c in COMPLETION_INPUT_FORMATS["check"].split()),
            "            else",
            "                compadd -- %s"
            % " ".join("--input-format=" + c
                       for c in COMPLETION_INPUT_FORMATS["other"].split()),
            "            fi",
            "            return ;;",
        ]
        for option, choices in COMPLETION_CHOICES.items():
            lines.append(
                "        %s=*) compadd -- %s; return ;;"
                % (option,
                   " ".join(option + "=" + c
                            for c in choices.split())))
        lines += [
            "        %s)"
            % "|".join(o + "=*" for o in COMPLETION_PATH_OPTIONS),
            "            IPREFIX=\"${words[CURRENT]%%=*}=\"",
            "            PREFIX=\"${words[CURRENT]#*=}\"",
            "            _files",
            "            return ;;",
            "        %s)"
            % "|".join(o + "=*"
                       for o in COMPLETION_OTHER_VALUE_OPTIONS),
            "            return ;;",
            "    esac",
            "    case \"${words[CURRENT-1]}\" in",
            "        --format)",
            "            if [[ \"${words[2]}\" == \"check\" ]]; then",
            "                compadd -- %s" % COMPLETION_FORMATS["check"],
            "            elif [[ \"${words[2]}\" == \"triage\" || "
            "\"${words[2]}\" == \"report\" || "
            "\"${words[2]}\" == \"cloud-check\" ]]; then",
            "                compadd -- %s" % COMPLETION_FORMATS["triage"],
            "            else",
            "                compadd -- %s" % COMPLETION_FORMATS["migrate"],
            "            fi",
            "            return ;;",
        ]
        lines += [
            "        --input-format)",
            "            if [[ \"${words[2]}\" == \"check\" ]]; then",
            "                compadd -- %s" % COMPLETION_INPUT_FORMATS["check"],
            "            else",
            "                compadd -- %s" % COMPLETION_INPUT_FORMATS["other"],
            "            fi",
            "            return ;;",
        ]
        for option, choices in COMPLETION_CHOICES.items():
            lines.append(
                "        %s) compadd -- %s; return ;;"
                % (option, choices))
        lines += [
            "        %s)" % path_pattern,
            "            _files; return ;;",
            "        %s)" % other_pattern,
            "            return ;;",
            "    esac",
            "    if [[ \"${words[2]}\" == \"completion\" ]]; then",
            "        if (( CURRENT == 3 )); then",
            "            compadd -- $shells --help -h",
            "        fi",
            "        return",
            "    fi",
            "    if [[ \"${words[CURRENT]}\" != -* ]]; then",
            "        _files",
            "        return",
            "    fi",
            "    case \"${words[2]}\" in",
        ]
        for command in COMPLETION_COMMANDS:
            if command == "completion":
                continue
            lines.append(
                "        %s) compadd -- %s ;;"
                % (command, " ".join(COMPLETION_OPTIONS[command])))
        lines += [
            "        *) compadd -- --help -h --version ;;",
            "    esac",
            "}",
            "# Autoloaded by compinit (fpath): run the completion.",
            "# Sourced directly after compinit: register instead of",
            "# running outside a completion context (which fails).",
            "if [[ \"$ZSH_EVAL_CONTEXT\" == *:loadautofunc ]]; then",
            "    _godot_save_doctor \"$@\"",
            "elif (( $+functions[compdef] )); then",
            "    compdef _godot_save_doctor %s" % TOOL,
            "fi",
        ]
        return "\n".join(lines) + "\n"
    if shell == "fish":
        lines = [
            "# fish completion for %s" % TOOL,
            "complete -c %s -f" % TOOL,
            "complete -c %s -n '__fish_use_subcommand' -a '%s'"
            % (TOOL, commands),
            "complete -c %s -n '__fish_use_subcommand' -l help" % TOOL,
            "complete -c %s -n '__fish_use_subcommand' -s h" % TOOL,
            "complete -c %s -n '__fish_use_subcommand' -l version" % TOOL,
            "complete -c %s -n '__fish_seen_subcommand_from completion; "
            "and not __fish_seen_subcommand_from %s' -a '%s'"
            % (TOOL, shells, shells),
            "complete -c %s -n '__fish_seen_subcommand_from "
            "check migrate triage report cloud-check diff init-schema "
            "init-rules "
            "init-config' -F" % TOOL,
        ]
        for command in COMPLETION_COMMANDS:
            for option in COMPLETION_OPTIONS[command]:
                if option.startswith("--"):
                    flag = "-l %s" % option[2:]
                else:
                    flag = "-s %s" % option[1:]
                line = (
                    "complete -c %s -n '__fish_seen_subcommand_from %s' "
                    "%s" % (TOOL, command, flag))
                if option in COMPLETION_VALUE_OPTIONS:
                    line += " -r"
                    if option in COMPLETION_PATH_OPTIONS:
                        line += " -F"
                    if option == "--format":
                        line += " -a '%s'" % COMPLETION_FORMATS[command]
                    elif option == "--input-format":
                        line += " -a '%s'" % (
                            COMPLETION_INPUT_FORMATS["check"]
                            if command == "check" else
                            COMPLETION_INPUT_FORMATS["other"])
                    elif option in COMPLETION_CHOICES:
                        line += " -a '%s'" % COMPLETION_CHOICES[option]
                lines.append(line)
        return "\n".join(lines) + "\n"
    raise ValueError("unknown shell: %r" % (shell,))


def cmd_completion(args):
    sys.stdout.write(render_completion(args.shell))
    return 0


def _add_scan_arguments(parser, command):
    """Directory-scan options shared by check, triage and report."""
    parser.add_argument(
        "--exclude", action="append", default=None, metavar="GLOB",
        help="exclude discovered paths matching GLOB (repeatable; a "
             "pattern without '/' matches basenames at any depth, "
             "otherwise it matches the path relative to the scanned "
             "directory; negation is not supported)")
    parser.add_argument(
        "--include-hidden", action="store_true", default=None,
        help="include hidden files/directories when scanning "
             "directories (.godot/.git/.hg/.svn below the root stay "
             "excluded)")
    parser.add_argument(
        "--max-files", type=int, default=None, metavar="N",
        help="maximum number of save files to process (default %d; "
             "exceeding it is a usage error, nothing is truncated)"
             % DEFAULT_MAX_FILES[command])
    parser.add_argument(
        "--max-total-mb", type=float, default=None, metavar="N",
        help="maximum total size in MB of files discovered in "
             "directories (default %.3g)" % DEFAULT_MAX_TOTAL_MB)


def _version_arg(text):
    try:
        value = int(text, 10)
    except ValueError:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(
                "version must be a number: %s" % text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(
            "version must be a finite number: %s" % text)
    return value


def _expect_versions_arg(text):
    """Parse --expect-versions "1,2,3" into a list of numbers."""
    versions = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            raise argparse.ArgumentTypeError(
                "--expect-versions needs comma-separated version "
                "numbers, got %r" % text)
        try:
            value = float(part)
        except ValueError:
            raise argparse.ArgumentTypeError(
                "--expect-versions version is not a number: %r" % part)
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(
                "--expect-versions version is not finite: %r" % part)
        versions.append(int(value) if value.is_integer() else value)
    return versions


def build_parser():
    parser = argparse.ArgumentParser(
        prog=TOOL,
        description="Offline checks, migration preview and recovery "
                    "triage for Godot save files (JSON, ConfigFile .cfg, "
                    ".tres text). Originals are never modified.")
    parser.add_argument("--version", action="version",
                        version="%s %s" % (TOOL, __version__))
    sub = parser.add_subparsers(dest="command", metavar="command")

    p_check = sub.add_parser("check", help="check save files")
    p_check.add_argument("paths", nargs="+", metavar="path",
                         help="save files and/or directories "
                              "(directories are scanned recursively)")
    p_check.add_argument("--config", metavar="FILE",
                         help="read settings from config FILE (JSON; "
                              "CLI options win, relative paths resolve "
                              "against the config folder)")
    p_check.add_argument("--schema", metavar="FILE")
    p_check.add_argument("--input-format", default=None,
                         choices=("auto", "json", "config", "tres",
                                 "store-var"),
                         help="input format (default auto from "
                              "the extension; store-var reads "
                              "Godot 4 FileAccess.store_var "
                              "frames and must be named "
                              "explicitly, it is never "
                              "auto-detected or scanned)")
    p_check.add_argument("--format", default=None,
                         choices=("text", "json", "github", "sarif",
                                  "html"),
                         help="report format (default text; github prints "
                              "GitHub Actions annotations, sarif prints "
                              "a SARIF 2.1.0 report, html prints a "
                              "single-file HTML report)")
    p_check.add_argument("--fail-on", default=None,
                         choices=("error", "warning", "never"))
    p_check.add_argument("--max-file-mb", type=float,
                         default=None, metavar="N")
    p_check.add_argument("--project-root", metavar="DIR")
    p_check.add_argument("--checksum", default=None,
                     choices=("auto", "off"),
                     help="verify <file>.sha256/.md5 sidecars when "
                          "present (default auto; off skips them)")
    p_check.add_argument("--baseline", metavar="FILE",
                         help="suppress known findings recorded in "
                              "baseline FILE (check only; suppressed "
                              "count is always reported)")
    p_check.add_argument("--write-baseline", metavar="FILE",
                         help="record current findings to baseline FILE "
                              "(active+suppressed; exit code still "
                              "reflects active findings)")
    p_check.add_argument("--force", action="store_true",
                         help="let --write-baseline overwrite an "
                              "existing file that is not a baseline "
                              "(never an input file)")
    _add_scan_arguments(p_check, "check")
    p_check.add_argument(
        "--watch", action="store_true",
        help="keep checking: poll the inputs and re-run whenever "
             "they change (files and/or directories; schema and "
             "baseline files count too). Ctrl-C stops with exit "
             "code 0. CLI only, never from --config; cannot be "
             "combined with --write-baseline or --format "
             "sarif/html")
    p_check.add_argument(
        "--watch-interval", type=float, default=None, metavar="SECONDS",
        help="poll interval for --watch (default 1; a change must "
             "stay stable for one interval before the re-check, "
             "so half-written saves are not reported)")
    p_check.add_argument(
        "--watch-max-runs", type=int, default=None, metavar="N",
        help="stop --watch after N check runs including the first "
             "(default 0: run until Ctrl-C; the exit code is the "
             "last run's)")
    p_check.set_defaults(func=cmd_check)

    p_mig = sub.add_parser(
        "migrate", help="preview or write a rule-based migration")
    p_mig.add_argument("file")
    p_mig.add_argument("--config", metavar="FILE",
                       help="read settings from config FILE (JSON; "
                            "CLI options win, relative paths resolve "
                            "against the config folder)")
    p_mig.add_argument("--rules", metavar="FILE",
                       help="migration rules FILE (or 'rules' in "
                            "--config); either single-step rules or "
                            "chain rules with 'steps'")
    p_mig.add_argument("--to-version", type=_version_arg, default=None,
                       metavar="N",
                       help="chain rules only: migrate up to version "
                            "N (default: latest reachable version)")
    p_mig.add_argument("--schema", metavar="FILE",
                       help="validate the migrated result against "
                            "schema FILE before writing; schema "
                            "errors abort the write")
    p_mig.add_argument("--output", metavar="FILE",
                       help="write migrated copy here (default: preview "
                            "only, nothing written)")
    p_mig.add_argument("--force", action="store_true",
                       help="overwrite an existing output file (never "
                            "the original)")
    p_mig.add_argument("--input-format", default=None,
                       choices=("auto", "json", "config", "tres"))
    p_mig.add_argument("--format", default=None, choices=("text", "json"))
    p_mig.add_argument("--max-file-mb", type=float,
                       default=None, metavar="N")
    p_mig.add_argument("--project-root", metavar="DIR")
    p_mig.add_argument("--checksum", default=None,
                     choices=("auto", "off"),
                     help="verify <file>.sha256/.md5 sidecars when "
                          "present (default auto; off skips them)")
    p_mig.set_defaults(func=cmd_migrate)

    p_batch = sub.add_parser(
        "migrate-batch",
        help="preview a migration over many saves (files and/or "
             "directories); preview only, nothing is ever written")
    p_batch.add_argument("paths", nargs="+", metavar="path",
                         help="save files and/or directories "
                              "(directories are scanned "
                              "recursively)")
    p_batch.add_argument("--config", metavar="FILE",
                         help="read settings from config FILE "
                              "(JSON; CLI options win, relative "
                              "paths resolve against the config "
                              "folder)")
    p_batch.add_argument("--rules", metavar="FILE",
                         help="migration rules FILE (or 'rules' "
                              "in --config); either single-step "
                              "rules or chain rules with 'steps'")
    p_batch.add_argument("--to-version", type=_version_arg,
                         default=None, metavar="N",
                         help="chain rules only: migrate up to "
                              "version N (default: latest "
                              "reachable version)")
    p_batch.add_argument("--schema", metavar="FILE",
                         help="validate each migrated result "
                              "against schema FILE; schema "
                              "errors mark that file failed")
    p_batch.add_argument("--input-format", default=None,
                         choices=("auto", "json", "config", "tres"))
    p_batch.add_argument("--format", default=None,
                         choices=("text", "json"))
    p_batch.add_argument("--max-file-mb", type=float,
                         default=None, metavar="N")
    p_batch.add_argument("--project-root", metavar="DIR")
    p_batch.add_argument("--checksum", default=None,
                         choices=("auto", "off"),
                         help="verify <file>.sha256/.md5 "
                              "sidecars when present (default "
                              "auto; off skips them; a mismatch "
                              "is shown but does not fail the "
                              "preview)")
    p_batch.add_argument("--expect-versions", type=_expect_versions_arg,
                         default=None, metavar="N,N,...",
                         help="release fixture gate: fail (exit 1) "
                              "unless at least one fixture save is "
                              "present at each listed version")
    p_batch.add_argument("--determinism-check", action="store_true",
                         default=None,
                         help="release fixture gate: preview every "
                              "file twice from a fresh read and fail "
                              "(exit 1) if any result differs; the "
                              "comparison fingerprint is internal "
                              "and never printed")
    _add_scan_arguments(p_batch, "migrate-batch")
    p_batch.set_defaults(func=cmd_migrate_batch)

    p_tri = sub.add_parser(
        "triage", help="rank recovery candidates without modifying them")
    p_tri.add_argument("paths", nargs="+", metavar="path",
                       help="candidate files and/or directories "
                            "(directories are scanned recursively)")
    p_tri.add_argument("--config", metavar="FILE",
                       help="read settings from config FILE (JSON; "
                            "CLI options win, relative paths resolve "
                            "against the config folder)")
    p_tri.add_argument("--schema", metavar="FILE")
    p_tri.add_argument("--input-format", default=None,
                       choices=("auto", "json", "config", "tres"))
    p_tri.add_argument("--format", default=None,
                       choices=("text", "json", "html"),
                       help="report format (default text; html prints a "
                            "single-file HTML report)")
    p_tri.add_argument("--max-file-mb", type=float,
                       default=None, metavar="N")
    p_tri.add_argument("--project-root", metavar="DIR")
    p_tri.add_argument("--checksum", default=None,
                     choices=("auto", "off"),
                     help="verify <file>.sha256/.md5 sidecars when "
                          "present (default auto; off skips them)")
    _add_scan_arguments(p_tri, "triage")
    p_tri.add_argument("--top", type=int, default=None, metavar="N",
                       help="show only the top N candidates (0 shows "
                            "all; default %d when a directory is "
                            "scanned, unlimited for named files; the "
                            "recommendation and exit code always use "
                            "every candidate)" % DEFAULT_TRIAGE_TOP)
    p_tri.set_defaults(func=cmd_triage)

    p_rep = sub.add_parser(
        "report",
        help="slot overview: per-slot status, recommended slot and "
             "pairwise change counts")
    p_rep.add_argument("paths", nargs="+", metavar="path",
                       help="save slot files and/or directories "
                            "(directories are scanned recursively)")
    p_rep.add_argument("--config", metavar="FILE",
                       help="read settings from config FILE (JSON; "
                            "CLI options win, relative paths resolve "
                            "against the config folder)")
    p_rep.add_argument("--schema", metavar="FILE",
                       help="validate every slot against schema FILE "
                            "and report schema pass/fail per slot")
    p_rep.add_argument("--input-format", default=None,
                       choices=("auto", "json", "config", "tres"))
    p_rep.add_argument("--format", default=None,
                       choices=("text", "json", "html"),
                       help="report format (default text; html prints "
                            "a single-file HTML report)")
    p_rep.add_argument("--max-file-mb", type=float,
                       default=None, metavar="N")
    p_rep.add_argument("--project-root", metavar="DIR")
    p_rep.add_argument("--checksum", default=None,
                       choices=("auto", "off"),
                       help="verify <file>.sha256/.md5 sidecars when "
                            "present (default auto; off skips them)")
    _add_scan_arguments(p_rep, "report")
    p_rep.set_defaults(func=cmd_report)

    p_cloud = sub.add_parser(
        "cloud-check",
        help="diagnose a local-vs-cloud save conflict (two folders "
             "or two files) without syncing or modifying anything")
    p_cloud.add_argument("local",
                         help="local save folder (or single file)")
    p_cloud.add_argument("cloud",
                         help="cloud copy folder (or single file), "
                              "for example a downloaded Steam Cloud "
                              "snapshot")
    p_cloud.add_argument("--config", metavar="FILE",
                         help="read settings from config FILE (JSON; "
                              "CLI options win, relative paths "
                              "resolve against the config folder)")
    p_cloud.add_argument("--schema", metavar="FILE",
                         help="validate parseable saves on both "
                              "sides against schema FILE")
    p_cloud.add_argument("--input-format", default=None,
                         choices=("auto", "json", "config", "tres"))
    p_cloud.add_argument("--format", default=None,
                         choices=("text", "json", "html"),
                         help="report format (default text; html "
                              "prints a single-file HTML report)")
    p_cloud.add_argument("--max-file-mb", type=float,
                         default=None, metavar="N")
    p_cloud.add_argument("--project-root", metavar="DIR")
    p_cloud.add_argument("--checksum", default=None,
                         choices=("auto", "off"),
                         help="verify <file>.sha256/.md5 sidecars "
                              "when present (default auto; off "
                              "skips them)")
    _add_scan_arguments(p_cloud, "cloud-check")
    p_cloud.set_defaults(func=cmd_cloud_check)

    p_diff = sub.add_parser(
        "diff", help="compare two save files by key path")
    p_diff.add_argument("old", help="baseline save file")
    p_diff.add_argument("new", help="save file to compare against OLD")
    p_diff.add_argument("--config", metavar="FILE",
                        help="read settings from config FILE (JSON; "
                             "CLI options win, relative paths resolve "
                             "against the config folder; --show-values "
                             "cannot be set there)")
    p_diff.add_argument("--format", default=None,
                        choices=("text", "json"),
                        help="report format (default text)")
    p_diff.add_argument("--show-values", action="store_true",
                        help="include old/new values in the report "
                             "(default: paths, kinds and types only; "
                             "CLI only, never from --config)")
    p_diff.add_argument("--ignore", action="append", default=None,
                        metavar="PATH",
                        help="ignore this key path and its subtree "
                             "(repeatable; * matches one segment, "
                             "for example player.* or inventory[2])")
    p_diff.add_argument("--max-changes", type=int, default=None,
                        metavar="N",
                        help="show at most N changes (default 1000; "
                             "0 shows all; the summary always counts "
                             "every change)")
    p_diff.add_argument("--stat", action="store_true", default=None,
                        help="print only the summary line")
    p_diff.add_argument("--exit-zero", action="store_true",
                        default=None,
                        help="exit 0 even when differences are found "
                             "(a parse failure still exits 1)")
    p_diff.add_argument("--input-format", default=None,
                        choices=("auto", "json", "config", "tres"),
                        help="input format for both files")
    p_diff.add_argument("--input-format-old", default=None,
                        choices=("auto", "json", "config", "tres"),
                        help="input format for OLD (wins over "
                             "--input-format)")
    p_diff.add_argument("--input-format-new", default=None,
                        choices=("auto", "json", "config", "tres"),
                        help="input format for NEW (wins over "
                             "--input-format)")
    p_diff.add_argument("--max-file-mb", type=float,
                        default=None, metavar="N")
    p_diff.add_argument("--project-root", metavar="DIR")
    p_diff.add_argument("--checksum", default=None,
                        choices=("auto", "off"),
                        help="verify <file>.sha256/.md5 sidecars when "
                             "present (default auto; off skips them; "
                             "a mismatch is shown but does not block "
                             "the comparison)")
    p_diff.add_argument("--strict-number-types", action="store_true",
                        default=None,
                        help="report 1 -> 1.0 as a type change "
                             "(default: integer and number are one "
                             "numeric category)")
    p_diff.add_argument("--array-mode", default=None,
                        choices=DIFF_ARRAY_MODES,
                        help="array comparison: index (default; an "
                             "insertion shifts later entries) or "
                             "sequence (align equal elements so "
                             "insertions/deletions are reported in "
                             "place; very large arrays fall back to "
                             "index with a note)")
    p_diff.set_defaults(func=cmd_diff)

    p_schema = sub.add_parser(
        "init-schema",
        help="print or write a schema template, or infer a draft "
             "schema from sample saves with --from")
    p_schema.add_argument("path", nargs="?")
    p_schema.add_argument(
        "--from", dest="from_files", action="append", default=None,
        metavar="FILE",
        help="infer a draft schema from this known-good sample save "
             "(repeatable, up to %d samples of one format; structure "
             "only, observed values are not copied)"
             % INFER_MAX_SAMPLES)
    p_schema.add_argument("--input-format", default=None,
                          choices=("auto", "json", "config", "tres"))
    p_schema.add_argument("--max-file-mb", type=float,
                          default=None, metavar="N")
    p_schema.add_argument("--project-root", metavar="DIR")
    p_schema.add_argument("--checksum", default=None,
                          choices=("auto", "off"),
                          help="verify checksum sidecars of samples "
                               "(default auto; a mismatch rejects "
                               "the sample)")
    version_group = p_schema.add_mutually_exclusive_group()
    version_group.add_argument(
        "--version-field", metavar="PATH",
        help="version field path to adopt (default: adopt only when "
             "exactly one known candidate is present in every sample)")
    version_group.add_argument(
        "--no-version", action="store_true",
        help="do not infer a version field")
    p_schema.add_argument(
        "--infer-enums", action="store_true",
        help="also infer string enums (opt-in: needs at least %d "
             "samples and 2-%d distinct short identifier values; "
             "identity/secret-ish field names are excluded; the "
             "observed values are copied into the schema)"
             % (INFER_ENUM_MIN_SAMPLES, INFER_ENUM_MAX_VALUES))
    p_schema.add_argument("--unknown-keys", default=None,
                          choices=("warn", "error", "ignore"),
                          help="unknown_keys mode for the inferred "
                               "schema (default warn)")
    p_schema.set_defaults(func=cmd_init_schema)

    p_rules = sub.add_parser(
        "init-rules",
        help="print or write a migration rules template, or infer "
             "draft rules from old/new save pairs with --from-diff")
    p_rules.add_argument("path", nargs="?")
    p_rules.add_argument(
        "--from-diff", dest="from_diff", action="append", nargs=2,
        default=None, metavar=("OLD", "NEW"),
        help="infer draft migration rules from this old/new save "
             "pair (repeatable for pairs of the same version step; "
             "the result is marked draft and migrate refuses it "
             "until reviewed)")
    p_rules.add_argument("--input-format", default=None,
                         choices=("auto", "json", "config", "tres"))
    p_rules.add_argument("--max-file-mb", type=float,
                         default=None, metavar="N")
    p_rules.add_argument("--project-root", metavar="DIR")
    p_rules.add_argument("--checksum", default=None,
                         choices=("auto", "off"),
                         help="verify checksum sidecars of samples "
                              "(default auto; a mismatch rejects "
                              "the sample)")
    rules_version_group = p_rules.add_mutually_exclusive_group()
    rules_version_group.add_argument(
        "--version-field", metavar="PATH",
        help="version field path to adopt (default: adopt only "
             "when exactly one known candidate is present in "
             "every old and new save)")
    rules_version_group.add_argument(
        "--no-version", action="store_true",
        help="do not infer a version step")
    p_rules.add_argument(
        "--copy-values", action="store_true",
        help="copy observed values into set_default operations "
             "(opt-in; by default they carry a null placeholder "
             "to fill in during review)")
    p_rules.set_defaults(func=cmd_init_rules)

    p_config = sub.add_parser("init-config",
                              help="print or write a config template")
    p_config.add_argument("path", nargs="?")
    p_config.set_defaults(func=cmd_init(CONFIG_TEMPLATE))

    p_completion = sub.add_parser(
        "completion", help="print a shell completion script")
    p_completion.add_argument("shell", choices=COMPLETION_SHELLS)
    p_completion.set_defaults(func=cmd_completion)
    return parser


def _reconfigure_stdio():
    """Force UTF-8 stdout/stderr so legacy Windows code pages
    (cp949 etc.) cannot crash report printing with
    UnicodeEncodeError on paths/keys outside the code page.
    ``backslashreplace`` keeps lone surrogates printable, and
    redirected report files get a consistent UTF-8 encoding."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8",
                               errors="backslashreplace")
        except (AttributeError, OSError, ValueError):
            pass


def main(argv=None):
    _reconfigure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        apply_config(args)
        if getattr(args, "max_file_mb", None) is not None:
            value = args.max_file_mb
            if not math.isfinite(value) or value <= 0:
                parser.error("--max-file-mb must be a positive number")
        if getattr(args, "max_total_mb", None) is not None:
            value = args.max_total_mb
            if not math.isfinite(value) or value <= 0:
                parser.error("--max-total-mb must be a positive number")
        if getattr(args, "max_files", None) is not None \
                and args.max_files <= 0:
            parser.error("--max-files must be a positive integer")
        if getattr(args, "top", None) is not None and args.top < 0:
            parser.error("--top must be zero or a positive integer")
        if getattr(args, "max_changes", None) is not None \
                and args.max_changes < 0:
            parser.error("--max-changes must be zero or a positive "
                         "integer")
        if getattr(args, "watch_interval", None) is not None:
            value = args.watch_interval
            if not math.isfinite(value) or value <= 0:
                parser.error("--watch-interval must be a positive "
                             "number of seconds")
        if getattr(args, "watch_max_runs", None) is not None \
                and args.watch_max_runs < 0:
            parser.error("--watch-max-runs must be zero or a "
                         "positive integer")
        return args.func(args)
    except UsageError as exc:
        print("error: %s" % _text_safe(exc), file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2
    except Exception as exc:  # never show a traceback to save-file owners
        print("error: unexpected failure: %s" % _text_safe(exc),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
