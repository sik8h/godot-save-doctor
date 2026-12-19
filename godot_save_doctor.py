#!/usr/bin/env python3
"""godot-save-doctor: offline checks for Godot save files.

Checks JSON, ConfigFile (.cfg) and text resource (.tres) save files,
previews rule-based migrations, and ranks recovery candidates (triage).
No command ever modifies the original file, and save values are never
printed in reports (only key paths). Binary formats (.res etc.) are
reported as unsupported instead of being parsed.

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
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys

__version__ = "0.1.0"
TOOL = "godot-save-doctor"

MAX_DEPTH = 100
HARD_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_MB = 16.0
BACKUP_SUFFIXES = (".corrupt.bak", ".bak", ".old", ".tmp")
EXT_FORMATS = {".json": "json", ".cfg": "config", ".tres": "tres"}
SEVERITY_RANK = {"info": 0, "warning": 1, "error": 2}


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


def detect_format(path, input_format="auto"):
    if input_format != "auto":
        return input_format
    name = os.path.basename(path).lower()
    changed = True
    while changed:
        changed = False
        for suffix in BACKUP_SUFFIXES:
            if name.endswith(suffix) and len(name) > len(suffix):
                name = name[: -len(suffix)]
                changed = True
                break
    return EXT_FORMATS.get(os.path.splitext(name)[1], "unknown")


def is_tmp_name(path):
    return os.path.basename(path).lower().endswith(".tmp")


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
                    self.error("expected ',' or ')' in %s(...)" % word)
                return VariantValue(word, args)
            self.error("unknown bare word %r" % word)
        self.error("unexpected character %r" % ch)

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

def _json_depth(text):
    depth = 0
    max_depth = 0
    quote = False
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = False
        elif ch == '"':
            quote = True
        elif ch in "[{":
            depth += 1
            max_depth = max(max_depth, depth)
        elif ch in "]}":
            depth -= 1
        i += 1
    return max_depth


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
    return data, findings, {}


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
            raise VariantError("expected '=' after header attribute %s" % name)
        parser.pos += 1
        attrs[name] = parser.parse_value(0)


_TRES_HEADER_RE = re.compile(r"^\[([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*?))?\]\s*$")
_UID_RE = re.compile(r"^(uid://)?[a-z0-9_]+$")


def parse_tres_text(text, project_root=None):
    findings = []
    lines = text.splitlines()
    data = {"resource": {}}
    extra = {"lines": lines, "resource_spans": [],
             "resource_end": None, "resource_start": None}
    resource_ids = {}
    references = []
    ext_count = 0
    sub_count = 0
    header_seen = False
    load_steps = None
    current = None          # section kind
    current_keys = set()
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
            if kind == "gd_resource":
                if header_seen:
                    findings.append(finding(
                        "GSD015", "warning", "duplicate [gd_resource] header",
                        line=lineno))
                header_seen = True
                fmt = attrs.get("format")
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
                if rid is None:
                    findings.append(finding(
                        "GSD032", "warning",
                        "[%s] has no id attribute" % kind, line=lineno))
                elif str(rid) in resource_ids:
                    findings.append(finding(
                        "GSD017", "error",
                        "duplicate resource id", line=lineno))
                else:
                    resource_ids[str(rid)] = kind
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
                references.append((str(item.args[0]), lineno))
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
    for ref_id, lineno in references:
        if ref_id not in resource_ids:
            findings.append(finding(
                "GSD034", "warning",
                "reference to unknown resource id", line=lineno))
    if any(f["severity"] == "error" for f in findings):
        return None, findings, extra
    check_nonfinite(data, findings)
    return data, findings, extra


# ---------------------------------------------------------------------------
# File loading
# ---------------------------------------------------------------------------

def load_save(path, input_format="auto", max_mb=DEFAULT_MAX_MB,
              project_root=None):
    """Read and parse one save file. Raises UsageError for I/O problems."""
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
    if fmt == "unknown":
        findings.append(finding(
            "GSD006", "error",
            "unsupported file format; only JSON, ConfigFile (.cfg) and "
            ".tres text saves are supported (binary .res is not)"))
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
                "object", "null", "any")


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


def validate_schema_shape(schema):
    if not isinstance(schema, dict):
        raise UsageError("schema must be a JSON object")
    fields = schema.get("fields", {})
    if not isinstance(fields, dict):
        raise UsageError("schema 'fields' must be an object")
    for path, spec in fields.items():
        if not isinstance(spec, dict):
            raise UsageError("schema field %r must be an object" % path)
        ftype = spec.get("type", "any")
        if ftype not in SCHEMA_TYPES:
            raise UsageError("schema field %r has unknown type %r"
                             % (path, ftype))
        if "pattern" in spec:
            try:
                re.compile(spec["pattern"])
            except (re.error, TypeError) as exc:
                raise UsageError("schema field %r has invalid pattern: %s"
                                 % (path, exc))
    if schema.get("root_type", "object") not in SCHEMA_TYPES:
        raise UsageError("schema 'root_type' is not a known type")
    unknown = schema.get("unknown_keys", "ignore")
    if unknown not in ("warn", "warning", "error", "ignore"):
        raise UsageError("schema 'unknown_keys' must be warn, error or ignore")
    version = schema.get("version")
    if version is not None and not isinstance(version, dict):
        raise UsageError("schema 'version' must be an object")
    return schema


def _type_matches(value, ftype):
    if ftype == "any":
        return True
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


def apply_schema(data, schema, fmt):
    findings = []
    root_type = schema.get("root_type")
    if root_type and not _type_matches(data, root_type):
        findings.append(finding(
            "GSD026", "error",
            "root value is %s, schema expects %s"
            % (type_name(data), root_type)))
    version_spec = schema.get("version") or {}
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
        ftype = spec.get("type", "any")
        if not _type_matches(value, ftype):
            findings.append(finding(
                "GSD021", "error",
                "field is %s, schema expects %s" % (type_name(value), ftype),
                key=path))
            continue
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
            if spec.get("pattern") and len(value) <= 10000 \
                    and not re.search(spec["pattern"], value):
                findings.append(finding(
                    "GSD022", "error", "string does not match the pattern",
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
        if "enum" in spec and value not in spec["enum"]:
            findings.append(finding(
                "GSD023", "error", "field is not one of the allowed values",
                key=path))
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


def validate_rules_shape(rules):
    if not isinstance(rules, dict):
        raise UsageError("rules must be a JSON object")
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
                    changes.append({"op": name, "path": path,
                                    "status": "skipped",
                                    "note": "path not present"})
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


def serialize_save(data, fmt, extra=None):
    if fmt == "json":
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
    for result in results:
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
        if result["parse_ok"] and not errors and score >= 70:
            verdict = "viable"
        elif result["parse_ok"] and score >= 40:
            verdict = "questionable"
        else:
            verdict = "unusable"
        candidates.append({
            "path": result["path"], "format": result["format"],
            "score": score, "verdict": verdict, "reasons": reasons,
            "size": size, "mtime": result["mtime"],
            "findings": result["findings"],
        })
    candidates.sort(key=lambda c: (-c["score"], -c["mtime"], c["path"]))
    for idx, cand in enumerate(candidates, 1):
        cand["rank"] = idx
    return candidates


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def summarize(results):
    counts = {"files": len(results), "errors": 0, "warnings": 0, "infos": 0}
    for result in results:
        for item in result["findings"]:
            counts[item["severity"] + "s"] += 1
    return counts


def file_report(result):
    return {
        "path": result["path"],
        "format": result["format"],
        "ok": not any(f["severity"] == "error"
                      for f in result["findings"]),
        "findings": result["findings"],
    }


def print_findings(findings, indent="  "):
    for item in findings:
        where = ""
        if "line" in item:
            where += " line %d" % item["line"]
        if "key" in item:
            where += " key %s" % item["key"]
        print("%s%s %s%s: %s" % (indent, item["severity"].upper(),
                                  item["code"], where, item["message"]))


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


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_check(args):
    schema = None
    if args.schema:
        schema = validate_schema_shape(load_json_file(args.schema, "schema"))
    if args.project_root and not os.path.isdir(args.project_root):
        raise UsageError("project root is not a directory: %s"
                         % args.project_root)
    results = []
    for path in args.paths:
        result = load_save(path, args.input_format, args.max_file_mb,
                           args.project_root)
        if schema is not None and result["parse_ok"]:
            result["findings"].extend(
                apply_schema(result["data"], schema, result["format"]))
        results.append(result)
    summary = summarize(results)
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "check",
            "files": [file_report(r) for r in results],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    else:
        for result in results:
            status = "OK" if file_report(result)["ok"] else "PROBLEMS"
            print("%s [%s] %s" % (result["path"], result["format"], status))
            print_findings(result["findings"])
        print("summary: %d file(s), %d error(s), %d warning(s), "
              "%d info(s)" % (summary["files"], summary["errors"],
                              summary["warnings"], summary["infos"]))
    return 1 if fail_reached(results, args.fail_on) else 0


def cmd_migrate(args):
    rules = validate_rules_shape(load_json_file(args.rules, "rules"))
    result = load_save(args.file, args.input_format, DEFAULT_MAX_MB)
    findings = list(result["findings"])
    changes = []
    output_written = None
    fatal = not result["parse_ok"]
    if result["parse_ok"]:
        new_data, changes, mig_findings, fatal = apply_migration(
            result["data"], rules, result["format"])
        findings.extend(mig_findings)
    else:
        new_data = None
    if args.output and not fatal:
        out_abs = os.path.abspath(args.output)
        if out_abs == os.path.abspath(args.file):
            raise UsageError(
                "output path is the original file; the original is "
                "never modified, choose a different output path")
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
        tmp_path = out_abs + ".godot-save-doctor.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp_path, out_abs)
        except OSError as exc:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise UsageError("cannot write output %s: %s"
                             % (args.output, exc.strerror or exc))
        output_written = args.output
    elif args.output and fatal:
        # Validate the output path rules even when migration aborts, so a
        # same-path mistake is reported as usage error, but write nothing.
        if os.path.abspath(args.output) == os.path.abspath(args.file):
            raise UsageError(
                "output path is the original file; the original is "
                "never modified, choose a different output path")
    ok = not fatal and not any(f["severity"] == "error" for f in findings)
    summary = summarize([{"findings": findings}])
    summary["changes"] = len([c for c in changes
                              if c["status"] == "applied"])
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "migrate",
            "file": args.file, "format": result["format"], "ok": ok,
            "preview": output_written is None,
            "output": output_written,
            "changes": changes, "findings": findings,
            "files": [{"path": args.file, "format": result["format"],
                       "ok": ok, "findings": findings}],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    else:
        mode = "preview (nothing written)" if output_written is None \
            else "wrote %s" % output_written
        print("%s [%s] migrate %s" % (args.file, result["format"], mode))
        for change in changes:
            if change["op"] == "rename":
                line = "  %s rename %s -> %s" % (
                    change["status"], change["from"], change["to"])
            else:
                line = "  %s %s %s" % (change["status"], change["op"],
                                       change.get("path", ""))
                if "value" in change:
                    line += " = %s" % json.dumps(change["value"],
                                                 ensure_ascii=False)
                if change["op"] == "coerce":
                    line += " to %s" % change["to"]
                if change["op"] == "clamp":
                    bounds = []
                    if "min" in change:
                        bounds.append("min %s" % change["min"])
                    if "max" in change:
                        bounds.append("max %s" % change["max"])
                    line += " (%s)" % ", ".join(bounds)
            if change.get("note"):
                line += " [%s]" % change["note"]
            print(line)
        print_findings(findings)
        if not ok:
            print("migration aborted; no file was written")
    return 0 if ok else 1


def cmd_triage(args):
    schema = None
    if args.schema:
        schema = validate_schema_shape(load_json_file(args.schema, "schema"))
    results = []
    for path in args.paths:
        result = load_save(path, args.input_format, DEFAULT_MAX_MB)
        if schema is not None and result["parse_ok"]:
            result["findings"].extend(
                apply_schema(result["data"], schema, result["format"]))
        results.append(result)
    candidates = triage_candidates(results, schema)
    recommended = None
    if candidates and candidates[0]["verdict"] in ("viable", "questionable"):
        recommended = candidates[0]["path"]
    any_viable = any(c["verdict"] == "viable" for c in candidates)
    summary = summarize(results)
    if args.format == "json":
        print(json.dumps({
            "tool": TOOL, "version": __version__, "command": "triage",
            "candidates": candidates,
            "recommended": recommended,
            "files": [file_report(r) for r in results],
            "summary": summary,
        }, ensure_ascii=False, indent=2))
    else:
        for cand in candidates:
            print("#%d %s [%s] score %d %s" % (
                cand["rank"], cand["path"], cand["format"], cand["score"],
                cand["verdict"]))
            for reason in cand["reasons"]:
                print("    - %s" % reason)
            print_findings(cand["findings"], indent="    ")
        if recommended:
            print("recommended candidate: %s" % recommended)
            print("review it before replacing anything; triage does not "
                  "modify or restore files")
        else:
            print("no usable recovery candidate found")
    return 0 if any_viable else 1


def cmd_init(template):
    def run(args):
        text = json.dumps(template, ensure_ascii=False, indent=2) + "\n"
        if not args.path:
            sys.stdout.write(text)
            return 0
        if os.path.exists(args.path):
            raise UsageError("file already exists, not overwriting: %s"
                             % args.path)
        try:
            with open(args.path, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        except OSError as exc:
            raise UsageError("cannot write %s: %s"
                             % (args.path, exc.strerror or exc))
        print("wrote %s" % args.path)
        return 0
    return run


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
    p_check.add_argument("paths", nargs="+", metavar="path")
    p_check.add_argument("--schema", metavar="FILE")
    p_check.add_argument("--input-format", default="auto",
                         choices=("auto", "json", "config", "tres"))
    p_check.add_argument("--format", default="text",
                         choices=("text", "json"))
    p_check.add_argument("--fail-on", default="error",
                         choices=("error", "warning", "never"))
    p_check.add_argument("--max-file-mb", type=float,
                         default=DEFAULT_MAX_MB, metavar="N")
    p_check.add_argument("--project-root", metavar="DIR")
    p_check.set_defaults(func=cmd_check)

    p_mig = sub.add_parser(
        "migrate", help="preview or write a rule-based migration")
    p_mig.add_argument("file")
    p_mig.add_argument("--rules", required=True, metavar="FILE")
    p_mig.add_argument("--output", metavar="FILE",
                       help="write migrated copy here (default: preview "
                            "only, nothing written)")
    p_mig.add_argument("--force", action="store_true",
                       help="overwrite an existing output file (never "
                            "the original)")
    p_mig.add_argument("--input-format", default="auto",
                       choices=("auto", "json", "config", "tres"))
    p_mig.add_argument("--format", default="text", choices=("text", "json"))
    p_mig.set_defaults(func=cmd_migrate)

    p_tri = sub.add_parser(
        "triage", help="rank recovery candidates without modifying them")
    p_tri.add_argument("paths", nargs="+", metavar="path")
    p_tri.add_argument("--schema", metavar="FILE")
    p_tri.add_argument("--input-format", default="auto",
                       choices=("auto", "json", "config", "tres"))
    p_tri.add_argument("--format", default="text", choices=("text", "json"))
    p_tri.set_defaults(func=cmd_triage)

    p_schema = sub.add_parser("init-schema",
                              help="print or write a schema template")
    p_schema.add_argument("path", nargs="?")
    p_schema.set_defaults(func=cmd_init(SCHEMA_TEMPLATE))

    p_rules = sub.add_parser("init-rules",
                             help="print or write a migration rules "
                                  "template")
    p_rules.add_argument("path", nargs="?")
    p_rules.set_defaults(func=cmd_init(RULES_TEMPLATE))
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    if getattr(args, "max_file_mb", None) is not None:
        value = args.max_file_mb
        if not math.isfinite(value) or value <= 0:
            parser.error("--max-file-mb must be a positive number")
    try:
        return args.func(args)
    except UsageError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2
    except Exception as exc:  # never show a traceback to save-file owners
        print("error: unexpected failure: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
