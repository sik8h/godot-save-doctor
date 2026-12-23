"""Black-box tests for godot-save-doctor.

The CLI is exercised only through subprocess, per the lane contract in
STATE.md.  No internal functions are imported, so these tests pin the
public behaviour (commands, exit codes, JSON report shape) rather than
the implementation.
"""

import hashlib
import json
import os
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "godot_save_doctor.py"
EXAMPLE = ROOT / "example"

VALID_SAVE = {
    "version": 2,
    "player": {"name": "Ada", "hp": 80},
    "coins": 150,
    "level": 3,
    "mode": "story",
    "inventory": ["potion", "key"],
    "settings": {"volume": 0.8},
}

SCHEMA = {
    "root_type": "object",
    "version": {"path": "version", "expected": 2},
    "fields": {
        "player.name": {"type": "string", "required": True, "min_length": 1},
        "player.hp": {"type": "number", "required": True, "min": 0, "max": 9999},
        "coins": {"type": "integer", "min": 0},
        "level": {"type": "integer", "min": 1},
        "mode": {"type": "string", "enum": ["story", "hard"]},
        "inventory": {"type": "array", "min_items": 0},
        "settings.volume": {"type": "number", "min": 0, "max": 1},
    },
    "unknown_keys": "warn",
    "known_keys": ["version", "player", "coins", "level", "mode",
                   "inventory", "settings"],
}

RULES = {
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

V1_SAVE = {
    "version": 1,
    "player": {"name": "Ada", "hp": 12000},
    "gold": 150,
    "level": "3",
    "mode": "story",
    "inventory": ["potion"],
    "legacy_flag": True,
}

VALID_CFG = """; comment line
[meta]

version=2

[player]

name="Ada"
hp=80
position=Vector2(12, 34)
inventory=["potion", "key"]
stats={"wins": 4, "losses": 1}
alive=true
nickname=null

[settings]

volume=0.8
"""

VALID_TRES = """[gd_resource type="Resource" load_steps=2 format=3 uid="uid://exampleplayersave"]

[ext_resource type="Script" path="res://scripts/player_save.gd" id="1_abcd"]

[resource]
script = ExtResource("1_abcd")
version = 2
player_name = "Ada"
hp = 80
inventory = ["potion", "key"]
"""


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(CLI), *[str(a) for a in args]],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


class DoctorTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, content):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def write_json(self, name, obj):
        return self.write(name, json.dumps(obj))

    def check_json(self, *args):
        proc = run_cli("check", "--format", "json", *args)
        report = json.loads(proc.stdout)
        return proc, report

    def findings(self, report, index=0):
        return report["files"][index]["findings"]

    def severities(self, report, index=0):
        return [f["severity"] for f in self.findings(report, index)]


class TestMeta(DoctorTestCase):
    def test_version(self):
        proc = run_cli("--version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("0.5.1", proc.stdout)

    def test_help_lists_commands(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for word in ("check", "migrate", "triage"):
            self.assertIn(word, proc.stdout)

    def test_unknown_command_is_usage_error(self):
        proc = run_cli("frobnicate")
        self.assertEqual(proc.returncode, 2)

    def test_missing_file_is_io_error(self):
        proc = run_cli("check", self.dir / "nope.json")
        self.assertEqual(proc.returncode, 2)


class TestCheckJson(DoctorTestCase):
    def test_valid_json_passes(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["tool"], "godot-save-doctor")
        self.assertEqual(report["command"], "check")
        self.assertIn("version", report)
        entry = report["files"][0]
        self.assertEqual(entry["format"], "json")
        self.assertTrue(entry["ok"])
        self.assertEqual(entry["findings"], [])
        self.assertEqual(report["summary"]["files"], 1)
        self.assertEqual(report["summary"]["errors"], 0)

    def test_corrupt_json_fails_with_error_finding(self):
        path = self.write("save.json", '{"version": 2, "player": ')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(report["files"][0]["ok"])
        self.assertIn("error", self.severities(report))
        for finding in self.findings(report):
            self.assertTrue(finding["code"].startswith("GSD"))
            self.assertIn("message", finding)

    def test_truncated_json_reported(self):
        path = self.write("save.json", '{"version": 2, "coins": 15')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("error", self.severities(report))

    def test_trailing_garbage_reported(self):
        path = self.write("save.json", '{"version": 2} garbage')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_duplicate_keys_reported(self):
        path = self.write("save.json", '{"version": 2, "coins": 1, "coins": 2}')
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_nan_and_infinity_rejected(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal):
                path = self.write("save.json", '{"hp": %s}' % literal)
                proc, report = self.check_json("--fail-on", "warning", path)
                self.assertEqual(proc.returncode, 1)
                self.assertTrue(self.findings(report))

    def test_deeply_nested_json_does_not_crash(self):
        path = self.write("save.json", "[" * 300 + "]" * 300)
        proc, report = self.check_json(path)
        self.assertIn(proc.returncode, (0, 1))
        self.assertTrue(self.findings(report))

    def test_depth_boundary_100_passes_101_fails(self):
        ok = self.write("ok.json", "[" * 100 + "]" * 100)
        proc, report = self.check_json(ok)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        deep = self.write("deep.json", "[" * 101 + "]" * 101)
        proc, report = self.check_json(deep)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD010",
                      [f["code"] for f in self.findings(report)])

    def test_brackets_inside_strings_do_not_count_as_depth(self):
        path = self.write_json(
            "save.json", {"note": "[" * 200 + "{" * 200 + "]" * 200})
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("GSD010",
                         [f["code"] for f in self.findings(report)])

    def test_escaped_quote_keeps_brackets_inside_string(self):
        # The \" escape must not end the string, so the brackets after it
        # are still string content, not nesting.
        path = self.write("save.json", '{"note": "a\\" ' + "[" * 200 + '"}')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("GSD010",
                         [f["code"] for f in self.findings(report)])

    def test_malformed_escape_before_non_ascii_keeps_string(self):
        # A backslash escaping a non-ASCII character must not end up
        # escaping the closing quote in the depth scan: the brackets
        # are string content, so this is a syntax error, not depth.
        path = self.write(
            "save.json", '{"note": "\\\u00e9 ' + "[" * 200 + '"}')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        codes = [f["code"] for f in self.findings(report)]
        self.assertIn("GSD007", codes)
        self.assertNotIn("GSD010", codes)

    def test_unterminated_string_brackets_are_not_depth(self):
        # Truncated save: brackets after the opening quote are string
        # content, so this is a syntax error, not a depth error.
        path = self.write("save.json", '{"note": "' + "[" * 200)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        codes = [f["code"] for f in self.findings(report)]
        self.assertIn("GSD007", codes)
        self.assertNotIn("GSD010", codes)

    def test_empty_file_reported(self):
        path = self.write("save.json", "")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_binary_nul_content_reported(self):
        path = self.write("save.json", b'{"version": 2}\x00\x01\x02')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_invalid_utf8_reported(self):
        path = self.write("save.json", b'{"name": "\xff\xfe"}')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_bom_reported_but_not_fatal_by_default(self):
        path = self.write("save.json", b'\xef\xbb\xbf{"version": 2}')
        proc, report = self.check_json("--fail-on", "never", path)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(self.findings(report))

    def test_unsupported_extension_reported_not_crash(self):
        path = self.write("save.res", b"RSRC\x00\x01binary")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_input_format_override(self):
        path = self.write("save.dat", json.dumps(VALID_SAVE))
        proc, report = self.check_json("--input-format", "json", path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "json")

    def test_max_file_size(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc, report = self.check_json(
            "--fail-on", "warning", "--max-file-mb", "0.000001", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_fail_on_never_suppresses_exit_code(self):
        path = self.write("save.json", "{broken")
        proc, report = self.check_json("--fail-on", "never", path)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(self.findings(report))

    def test_multiple_files_summary(self):
        good = self.write_json("a.json", VALID_SAVE)
        bad = self.write("b.json", "{broken")
        proc, report = self.check_json(good, bad)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["summary"]["files"], 2)
        self.assertGreaterEqual(report["summary"]["errors"], 1)
        self.assertTrue(report["files"][0]["ok"])
        self.assertFalse(report["files"][1]["ok"])

    def test_text_format_mentions_file(self):
        path = self.write("save.json", "{broken")
        proc = run_cli("check", path)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("save.json", proc.stdout + proc.stderr)

    def test_values_are_never_printed(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("save.json", save)
        schema = self.write_json("schema.json", SCHEMA)
        proc = run_cli("check", "--format", "json", "--schema", schema, path)
        self.assertNotIn(secret, proc.stdout)
        self.assertNotIn(secret, proc.stderr)


class TestBackupSuffixes(DoctorTestCase):
    """Auto format detection strips .bak/.old/.tmp/.corrupt.bak suffixes."""

    def test_valid_json_bak_passes_check(self):
        path = self.write_json("save.json.bak", VALID_SAVE)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "json")
        self.assertTrue(report["files"][0]["ok"])

    def test_valid_cfg_old_passes_check(self):
        path = self.write("settings.cfg.old", VALID_CFG)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "config")

    def test_valid_tres_tmp_passes_check(self):
        path = self.write("player.tres.tmp", VALID_TRES)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "tres")

    def test_corrupt_bak_suffix_detected_as_json(self):
        path = self.write_json("save.json.corrupt.bak", VALID_SAVE)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "json")

    def test_corrupted_bak_still_fails(self):
        path = self.write("save.json.bak", '{"version": 2, "coins":')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))


class TestCheckConfig(DoctorTestCase):
    def test_valid_config_passes(self):
        path = self.write("settings.cfg", VALID_CFG)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "config")
        self.assertTrue(report["files"][0]["ok"])

    def test_duplicate_key_reported(self):
        path = self.write("settings.cfg", "[player]\nhp=80\nhp=90\n")
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_duplicate_section_reported(self):
        path = self.write(
            "settings.cfg", "[player]\nhp=80\n[player]\ncoins=3\n")
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_missing_equals_is_syntax_error(self):
        path = self.write("settings.cfg", "[player]\nhp 80\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_unclosed_string_reported(self):
        path = self.write("settings.cfg", '[player]\nname="Ada\n')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_unclosed_array_reported(self):
        path = self.write("settings.cfg", '[player]\nitems=["a", "b"\n')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_bad_variant_literal_reported(self):
        path = self.write("settings.cfg", "[player]\nhp=Vector2(1, abc)\n")
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))


class TestCheckTres(DoctorTestCase):
    def test_valid_tres_passes(self):
        path = self.write("player.tres", VALID_TRES)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["format"], "tres")
        self.assertTrue(report["files"][0]["ok"])

    def test_bare_uid_without_prefix_passes(self):
        # Real-world .tres files may carry a bare uid without uid:// prefix.
        text = VALID_TRES.replace('uid="uid://exampleplayersave"',
                                  'uid="acg_714zwdgj"')
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["warnings"], 0)

    def test_missing_header_reported(self):
        path = self.write("player.tres", "[resource]\nhp = 80\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_unknown_format_value_reported(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" format=99]\n\n[resource]\nhp = 80\n')
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_duplicate_ext_resource_id_reported(self):
        text = VALID_TRES.replace(
            "[resource]",
            '[ext_resource type="Script" path="res://other.gd" id="1_abcd"]\n\n'
            "[resource]")
        path = self.write("player.tres", text)
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_duplicate_property_reported(self):
        path = self.write("player.tres", VALID_TRES + "hp = 90\n")
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_missing_res_path_with_project_root(self):
        path = self.write("player.tres", VALID_TRES)
        proc, report = self.check_json(
            "--fail-on", "warning", "--project-root", self.dir, path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_present_res_path_with_project_root_passes(self):
        self.write("scripts/player_save.gd", "extends Resource\n")
        path = self.write("player.tres", VALID_TRES)
        proc, report = self.check_json("--project-root", self.dir, path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    GODOT3_TRES = """[gd_resource type="Resource" load_steps=3 format=2]

[ext_resource path="res://scripts/player_save.gd" type="Script" id=1]

[sub_resource type="Resource" id=1]
damage = 5

[resource]
script = ExtResource( 1 )
helper = SubResource( 1 )
version = 2
hp = 80
inventory = PoolStringArray( "potion", "key" )
"""

    def codes(self, report):
        return [f["code"] for f in self.findings(report)]

    def test_godot3_format2_passes(self):
        # ext id=1 and sub id=1 coexist (separate namespaces).
        path = self.write("player.tres", self.GODOT3_TRES)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])

    def test_same_kind_duplicate_id_still_error(self):
        text = self.GODOT3_TRES.replace(
            "[resource]",
            '[sub_resource type="Resource" id=1]\n\n[resource]')
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD017", self.codes(report))

    def test_kind_mismatched_reference_warns(self):
        # ExtResource(2) where only sub id=2 exists: unknown ext id.
        text = self.GODOT3_TRES.replace("id=1]\ndamage", "id=2]\ndamage")
        text = text.replace("SubResource( 1 )", "SubResource( 2 )")
        text = text.replace("ExtResource( 1 )", "ExtResource( 2 )")
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report).count("GSD034"), 1)
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_format2_string_id_and_uid_warn_gsd039(self):
        text = self.GODOT3_TRES.replace(
            'format=2]', 'format=2 uid="uid://exampleplayersave"]')
        text = text.replace('id=1]\n\n[sub_resource',
                            'id="1_abcd"]\n\n[sub_resource')
        text = text.replace("ExtResource( 1 )", 'ExtResource("1_abcd")')
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # section id + reference + uid attribute
        self.assertEqual(self.codes(report).count("GSD039"), 3)
        self.assertNotIn("GSD034", self.codes(report))
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_format3_integer_id_warns_gsd039(self):
        text = VALID_TRES.replace('id="1_abcd"', "id=1")
        text = text.replace('ExtResource("1_abcd")', "ExtResource( 1 )")
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report).count("GSD039"), 2)
        self.assertNotIn("GSD034", self.codes(report))

    def test_example_godot3_tres_passes(self):
        proc = run_cli("check", EXAMPLE / "player_godot3.tres")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_unknown_section_warns_gsd028(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=1 format=3]\n\n'
            "[mystery]\nhp = 80\n\n[resource]\nhp = 80\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD028"])
        self.assertEqual(self.severities(report), ["warning"])
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_load_steps_mismatch_warns_gsd029(self):
        # VALID_TRES has one ext_resource, so load_steps must be 2.
        text = VALID_TRES.replace("load_steps=2", "load_steps=9")
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD029"])
        self.assertEqual(self.severities(report), ["warning"])
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_malformed_uid_warns_gsd030(self):
        text = VALID_TRES.replace('uid="uid://exampleplayersave"',
                                  'uid="not a uid!!"')
        path = self.write("player.tres", text)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD030"])
        self.assertEqual(self.severities(report), ["warning"])
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_missing_resource_section_is_gsd031_error(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=1 format=3]\n')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.codes(report), ["GSD031"])
        self.assertEqual(self.severities(report), ["error"])

    def test_duplicate_resource_section_warns_gsd031(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=1 format=3]\n\n'
            "[resource]\nhp = 80\n\n[resource]\nhp = 90\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD031"])
        self.assertEqual(self.severities(report), ["warning"])
        proc, report = self.check_json("--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1)

    def test_property_outside_any_section_is_gsd033_error(self):
        path = self.write(
            "player.tres",
            "hp = 80\n"
            '[gd_resource type="Resource" load_steps=1 format=3]\n\n'
            "[resource]\nhp = 80\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD033", self.codes(report))
        finding = self.findings(report)[self.codes(report).index("GSD033")]
        self.assertEqual(finding["severity"], "error")
        self.assertEqual(finding["line"], 1)

    def test_property_under_gd_resource_header_is_gsd033_error(self):
        # [gd_resource] carries attributes only; a property under it
        # is never read by Godot and must not pass silently.
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=1 format=3]\n'
            "hp = 80\n"
            "inventory = [\n"
            '"potion",\n'
            "]\n\n"
            "[resource]\nmp = 10\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD033", "GSD033"])
        self.assertEqual(self.severities(report), ["error", "error"])
        findings = self.findings(report)
        self.assertEqual([f["line"] for f in findings], [2, 3])
        self.assertEqual([f["key"] for f in findings],
                         ["hp", "inventory"])

    def test_property_under_ext_resource_header_is_gsd033_error(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=2 format=3]\n\n'
            '[ext_resource type="Script" '
            'path="res://scripts/player_save.gd" id="1_abcd"]\n'
            "hp = 80\n\n"
            "[resource]\n"
            'script = ExtResource("1_abcd")\nmp = 10\n')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), ["GSD033"])
        self.assertEqual(self.severities(report), ["error"])
        finding = self.findings(report)[0]
        self.assertEqual(finding["line"], 4)
        self.assertEqual(finding["key"], "hp")

    def test_sub_resource_properties_still_pass(self):
        path = self.write(
            "player.tres",
            '[gd_resource type="Resource" load_steps=2 format=3]\n\n'
            '[sub_resource type="Resource" id="Resource_1"]\n'
            "hp = 80\n\n"
            "[resource]\n"
            'inner = SubResource("Resource_1")\nmp = 10\n')
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.codes(report), [])



    def test_bare_word_value_not_quoted_in_finding(self):
        path = self.write("leak.tres", '[gd_resource type="Resource" format=3]\n\n'
                          '[resource]\nsecret_note = SENTINEL_SECRET_9f3k2\n')
        for fmt in ("text", "json"):
            proc = run_cli("check", "--format", fmt, path)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("GSD014", proc.stdout)
            self.assertNotIn("SENTINEL_SECRET_9f3k2", proc.stdout)
        path2 = self.write("leak2.tres", '[gd_resource type="Resource" format=3]\n\n'
                           '[resource]\nx = SENTINEL_SECRET_9f3k2(1 2)\n')
        proc = run_cli("check", path2)
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("SENTINEL_SECRET_9f3k2", proc.stdout)


class TestResHeader(DoctorTestCase):
    """Bounded .res header diagnostics: GSD006 always, body unread."""

    @staticmethod
    def rsrc(major=4, minor=3, fmt=6, root="Resource", flags=2,
             uid=987654321, script=None, body=b"BODYDATA",
             tail=b"RSRC", endian=0):
        e = "<" if endian == 0 else ">"
        out = b"RSRC" + struct.pack("<I", endian)
        out += struct.pack(e + "IIII", 0, major, minor, fmt)
        raw = root.encode() + b"\x00"
        out += struct.pack(e + "I", len(raw)) + raw
        out += struct.pack(e + "Q", 0)
        if major >= 4:
            out += struct.pack(e + "I", flags)
            out += struct.pack(e + "q", uid)
            if flags & 0x8:
                raw = (script or "").encode() + b"\x00"
                out += struct.pack(e + "I", len(raw)) + raw
            out += struct.pack(e + "11I", *([0] * 11))
        else:
            out += struct.pack(e + "14I", *([0] * 14))
        return out + body + tail

    @staticmethod
    def rscc(mode=2, block=4096, total=5000, sizes=(100, 50),
             payload=None, tail=b"RSCC"):
        if payload is None:
            payload = sum(sizes)
        return (b"RSCC" + struct.pack("<III", mode, block, total)
                + b"".join(struct.pack("<I", x) for x in sizes)
                + b"X" * payload + tail)

    def codes(self, report):
        return [f["code"] for f in self.findings(report)]

    def test_good_godot4_header_still_unsupported(self):
        path = self.write("save.res", self.rsrc())
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.codes(report), ["GSD006"])
        entry = report["files"][0]
        self.assertEqual(entry["format"], "unknown")
        self.assertFalse(entry["ok"])
        binary = entry["binary_resource"]
        self.assertEqual(binary["container"], "RSRC")
        self.assertTrue(binary["header_ok"])
        self.assertEqual(binary["engine_version"], "4.3")
        self.assertEqual(binary["binary_format"], 6)
        self.assertEqual(binary["root_type"], "Resource")
        message = self.findings(report)[0]["message"]
        self.assertIn("Godot 4.3", message)
        self.assertIn("body was not inspected", message)
        # The header UID is never reported.
        self.assertNotIn("987654321", proc.stdout)

    def test_godot3_backup_suffix_and_big_endian(self):
        path = self.write("save.res.bak",
                          self.rsrc(major=3, minor=5, fmt=3))
        proc, report = self.check_json(path)
        self.assertEqual(self.codes(report), ["GSD006"])
        binary = report["files"][0]["binary_resource"]
        self.assertEqual(binary["engine_version"], "3.5")
        self.assertEqual(binary["binary_format"], 3)
        path = self.write("big.res", self.rsrc(endian=1))
        proc, report = self.check_json(path)
        self.assertEqual(self.codes(report), ["GSD006"])
        self.assertEqual(
            report["files"][0]["binary_resource"]["endian"], "big")

    def test_script_class_validated_not_printed(self):
        path = self.write("save.res", self.rsrc(
            flags=0xA, script="SecretSaveClass"))
        proc, report = self.check_json(path)
        self.assertEqual(self.codes(report), ["GSD006"])
        self.assertNotIn("SecretSaveClass", proc.stdout)

    def test_future_header_warns_gsd041(self):
        path = self.write("save.res",
                          self.rsrc(major=5, minor=0, fmt=7))
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.codes(report), ["GSD006", "GSD041"])
        self.assertEqual(self.severities(report), ["error", "warning"])
        self.assertTrue(
            report["files"][0]["binary_resource"]["header_ok"])

    def test_malformed_headers_gsd040(self):
        cases = {
            "badmagic.res": b"NOPE" + b"x" * 100,
            "trunc.res": self.rsrc()[:30],
            "notail.res": self.rsrc(tail=b"XXXX"),
            "badstr.res": (
                b"RSRC" + struct.pack("<IIIII", 0, 0, 4, 3, 6)
                + struct.pack("<I", 999999) + b"Resource\x00"
                + b"x" * 80 + b"RSRC"),
            "badendian.res": (
                b"RSRC" + struct.pack("<I", 7) + b"x" * 100 + b"RSRC"),
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                path = self.write(name, data)
                proc, report = self.check_json(path)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(self.codes(report)[0], "GSD006")
                self.assertIn("GSD040", self.codes(report))
                self.assertFalse(
                    report["files"][0]["binary_resource"]["header_ok"])

    def test_rscc_wrapper_arithmetic(self):
        path = self.write("save.res", self.rscc())
        proc, report = self.check_json(path)
        self.assertEqual(self.codes(report), ["GSD006"])
        binary = report["files"][0]["binary_resource"]
        self.assertEqual(binary["container"], "RSCC")
        self.assertTrue(binary["header_ok"])
        self.assertEqual(binary["compression"], "Zstd")
        self.assertEqual(binary["uncompressed_size"], 5000)
        self.assertEqual(binary["block_count"], 2)
        self.assertIn("not decompressed",
                      self.findings(report)[0]["message"])
        bad = {
            "arith.res": self.rscc(payload=149),
            "mode.res": self.rscc(mode=9),
            "zero.res": self.rscc(block=0),
            "table.res": self.rscc(total=10 ** 9),
        }
        for name, data in bad.items():
            with self.subTest(name=name):
                path = self.write(name, data)
                proc, report = self.check_json(path)
                self.assertIn("GSD040", self.codes(report))
                self.assertFalse(
                    report["files"][0]["binary_resource"]["header_ok"])

    def test_rscc_large_block_table_streamed(self):
        # Block-size table larger than the bounded head: summed in
        # chunks, still header-only.
        count = 70001
        data = (b"RSCC" + struct.pack("<III", 1, 1, count - 1)
                + struct.pack("<%dI" % count, *([1] * count))
                + b"X" * count + b"RSCC")
        path = self.write("save.res", data)
        proc, report = self.check_json(path)
        self.assertEqual(self.codes(report), ["GSD006"])
        binary = report["files"][0]["binary_resource"]
        self.assertTrue(binary["header_ok"])
        self.assertEqual(binary["block_count"], count)

    def test_scan_excludes_and_no_input_format_res(self):
        self.write_json("saves/save.json", VALID_SAVE)
        self.write("saves/save.res", self.rsrc())
        proc, report = self.check_json(self.dir / "saves")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(
            [Path(f["path"]).name for f in report["files"]],
            ["save.json"])
        proc = run_cli("check", "--input-format", "res",
                       self.dir / "saves" / "save.res")
        self.assertEqual(proc.returncode, 2)

    def test_triage_diff_report_stay_unusable(self):
        path = self.write("save.res", self.rsrc())
        proc = run_cli("triage", "--format", "json", path)
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["candidates"][0]["verdict"],
                         "unusable")
        self.assertEqual(
            report["candidates"][0]["binary_resource"]["container"],
            "RSRC")
        good = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("diff", "--format", "json", path, good)
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertFalse(report["comparable"])
        self.assertEqual(
            report["old"]["binary_resource"]["root_type"], "Resource")
        proc = run_cli("report", "--format", "json", path, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        slot = [s for s in report["slots"]
                if s["path"].endswith("save.res")][0]
        self.assertEqual(slot["verdict"], "unusable")
        self.assertEqual(slot["binary_resource"]["container"], "RSRC")


class TestSchema(DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.schema = self.write_json("schema.json", SCHEMA)

    def check_save(self, save, *extra):
        path = self.write_json("save.json", save)
        return self.check_json("--schema", self.schema, *extra, path)

    def test_valid_save_passes_schema(self):
        proc, report = self.check_save(VALID_SAVE)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])

    def test_missing_required_field(self):
        save = json.loads(json.dumps(VALID_SAVE))
        del save["player"]["name"]
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_wrong_type(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["player"]["hp"] = "eighty"
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_boolean_is_not_a_number(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["player"]["hp"] = True
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_integer_rejects_fraction(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["coins"] = 1.5
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_range_min_and_max(self):
        for hp in (-1, 100000):
            with self.subTest(hp=hp):
                save = json.loads(json.dumps(VALID_SAVE))
                save["player"]["hp"] = hp
                proc, report = self.check_save(save)
                self.assertEqual(proc.returncode, 1)
                self.assertTrue(self.findings(report))

    def test_enum_violation(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["mode"] = "nightmare"
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_min_length_violation(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["player"]["name"] = ""
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_min_items_violation(self):
        schema = json.loads(json.dumps(SCHEMA))
        schema["fields"]["inventory"]["min_items"] = 2
        schema_path = self.write_json("schema2.json", schema)
        save = json.loads(json.dumps(VALID_SAVE))
        save["inventory"] = ["potion"]
        path = self.write_json("save.json", save)
        proc, report = self.check_json("--schema", schema_path, path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_unsafe_pattern_refused_as_usage_error(self):
        # Regression: "(a+)+$" against "a"*35 + "!" hung the check
        # (catastrophic backtracking).  Unsafe shapes, over-long
        # patterns, and huge repeat bounds are refused with exit 2
        # before any matching happens.
        save = self.write_json("save.json", {"name": "a" * 35 + "!"})
        for pattern in (r"(a+)+$", r"(a|aa)+$", r"a*a*a*a*$",
                        r"(\w+\s?)*$", r"a{10001}", "a" * 513,
                        # Named groups: the whole (?P<name> prefix
                        # must be consumed, or "<name>" reads as a
                        # literal separator and these slip through.
                        r"(?P<n>a+)+$", r"(?P<name>a+)+$",
                        r"(?P<n>a|aa)+$", r"(?P<n>a*)*b",
                        r"(?P<n>a+){2,}$"):
            with self.subTest(pattern=pattern[:24]):
                schema = self.write_json("pattern-schema.json", {
                    "fields": {"name": {"type": "string",
                                        "pattern": pattern}}})
                proc = run_cli("check", "--schema", schema, save)
                self.assertEqual(proc.returncode, 2,
                                 proc.stdout + proc.stderr)
                self.assertIn("unsafe pattern", proc.stderr)

    def test_ordinary_patterns_still_match(self):
        cases = [
            (r"^[A-Za-z][A-Za-z0-9_]*$", "abc_1"),
            (r"^(story|hard|easy)$", "hard"),
            (r"^\d{4}-\d{2}-\d{2}$", "2026-12-19"),
            (r"^(ab|cd)+$", "abcdab"),
            (r"^v?\d+(\.\d+)*$", "v1.2.3"),
            (r"^[^@\s]+@[^@\s]+\.[^@\s]+$", "a@b.co"),
            (r"^(?P<word>[A-Za-z]+)$", "abc"),
            (r"^(?P<date>\d{4})-(?P<month>\d{2})$", "2026-12"),
            (r"^(?P<n>ab|cd)+$", "abcd"),
            (r"^(?P<n>[a-z]+-)+$", "ab-cd-"),
        ]
        for pattern, value in cases:
            with self.subTest(pattern=pattern):
                save = self.write_json("save.json", {"name": value})
                schema = self.write_json("pattern-schema.json", {
                    "fields": {"name": {"type": "string",
                                        "pattern": pattern}}})
                proc = run_cli("check", "--schema", schema, save)
                self.assertEqual(proc.returncode, 0,
                                 proc.stdout + proc.stderr)

    def test_pattern_not_checked_for_overlong_string_is_reported(self):
        # Regression: values over 10000 characters silently
        # skipped the pattern check, so a non-matching value
        # passed with no finding.  The skip is now a GSD022
        # error; exactly 10000 characters is still checked.
        schema = self.write_json("pattern-schema.json", {
            "fields": {"name": {"type": "string",
                                "pattern": r"^z+$"}}})
        save = self.write_json("save.json", {"name": "z" * 10000})
        proc = run_cli("check", "--schema", schema, save)
        self.assertEqual(proc.returncode, 0,
                         proc.stdout + proc.stderr)
        for value in ("z" * 10001, "a" * 20000):
            save = self.write_json("save.json", {"name": value})
            proc = run_cli("check", "--schema", schema, save)
            self.assertEqual(proc.returncode, 1,
                             proc.stdout + proc.stderr)
            self.assertIn("GSD022", proc.stdout)
            self.assertIn("pattern was not checked", proc.stdout)

    def test_text_output_escapes_control_characters(self):
        # Regression: a key carrying ESC/newline was printed raw in
        # text output, repainting the terminal and forging a fake
        # "summary:" line.  Text output escapes controls; JSON
        # keeps the exact key.
        key = "\x1b[31mFAKE\nsummary: hacked"
        save = self.write_json("save.json", {key: 1})
        schema = self.write_json("schema2.json", {
            "unknown_keys": "warn", "known_keys": []})
        proc = run_cli("check", "--schema", schema, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("\x1b", proc.stdout)
        self.assertIn("\\x1b[31mFAKE\\nsummary: hacked", proc.stdout)
        summary_lines = [line for line in proc.stdout.splitlines()
                         if line.startswith("summary:")]
        self.assertEqual(len(summary_lines), 1)
        proc, report = self.check_json("--schema", schema, save)
        self.assertEqual(self.findings(report)[0]["key"], key)

    def test_unknown_key_warns(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["mystery"] = 1
        proc, report = self.check_save(save, "--fail-on", "warning")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_unknown_key_ignored_when_configured(self):
        schema = json.loads(json.dumps(SCHEMA))
        schema["unknown_keys"] = "ignore"
        schema_path = self.write_json("schema2.json", schema)
        save = json.loads(json.dumps(VALID_SAVE))
        save["mystery"] = 1
        path = self.write_json("save.json", save)
        proc, report = self.check_json("--schema", schema_path, path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_version_mismatch(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["version"] = 1
        proc, report = self.check_save(save)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_root_type_mismatch(self):
        path = self.write_json("save.json", [1, 2, 3])
        proc, report = self.check_json("--schema", self.schema, path)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_config_schema_uses_section_dot_key(self):
        schema = {
            "fields": {
                "player.hp": {"type": "integer", "required": True, "min": 0},
                "settings.volume": {"type": "number", "min": 0, "max": 1},
            }
        }
        schema_path = self.write_json("cfg-schema.json", schema)
        good = self.write("settings.cfg", VALID_CFG)
        proc, _ = self.check_json("--schema", schema_path, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        bad = self.write("bad.cfg", "[player]\nhp=-5\n")
        proc, report = self.check_json("--schema", schema_path, bad)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def test_tres_schema_uses_resource_prefix(self):
        schema = {
            "fields": {
                "resource.hp": {"type": "integer", "required": True, "min": 0},
            }
        }
        schema_path = self.write_json("tres-schema.json", schema)
        good = self.write("player.tres", VALID_TRES)
        proc, _ = self.check_json("--schema", schema_path, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        bad = self.write(
            "bad.tres", VALID_TRES.replace("hp = 80", "hp = -1"))
        proc, report = self.check_json("--schema", schema_path, bad)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(self.findings(report))

    def check_variant_field(self, spec, cfg_text):
        schema_path = self.write_json(
            "variant-schema.json",
            {"fields": {"player.position": spec}})
        path = self.write("settings.cfg", cfg_text)
        return self.check_json("--schema", schema_path, path)

    def test_variant_type_named_constructor(self):
        spec = {"type": "variant", "variant": "Vector2"}
        proc, _ = self.check_variant_field(
            spec, "[player]\nposition=Vector2(12, 34)\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc, report = self.check_variant_field(
            spec, "[player]\nposition=Vector3(1, 2, 3)\n")
        self.assertEqual(proc.returncode, 1)
        findings = self.findings(report)
        self.assertEqual([f["code"] for f in findings], ["GSD021"])
        self.assertIn("variant:Vector3", findings[0]["message"])
        self.assertIn("variant:Vector2", findings[0]["message"])
        proc, report = self.check_variant_field(
            spec, '[player]\nposition="here"\n')
        self.assertEqual(proc.returncode, 1)
        self.assertIn("field is string",
                      self.findings(report)[0]["message"])

    def test_variant_type_without_name_accepts_any_variant(self):
        spec = {"type": "variant"}
        for text in ("[player]\nposition=Vector2(1, 2)\n",
                     "[player]\nposition=Color(1, 0, 0)\n"):
            proc, _ = self.check_variant_field(spec, text)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
        proc, report = self.check_variant_field(
            spec, "[player]\nposition=[1, 2]\n")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual([f["code"] for f in self.findings(report)],
                         ["GSD021"])

    def test_variant_ext_and_sub_resource(self):
        for name in ("ExtResource", "SubResource"):
            schema_path = self.write_json(
                "tres-variant-schema.json",
                {"fields": {"resource.script":
                            {"type": "variant", "variant": name}}})
            proc, _ = self.check_json(
                "--schema", schema_path,
                self.write("player.tres", VALID_TRES))
            if name == "ExtResource":
                self.assertEqual(proc.returncode, 0,
                                 proc.stdout + proc.stderr)
            else:
                self.assertEqual(proc.returncode, 1)

    def test_object_type_still_accepts_variant(self):
        # Schemas written before the variant type existed matched
        # Variant values as "object"; that keeps working.
        proc, _ = self.check_variant_field(
            {"type": "object"}, "[player]\nposition=Vector2(1, 2)\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_variant_schema_shape_rejected(self):
        bad_specs = [
            {"type": "variant", "variant": "Vector 2"},
            {"type": "variant", "variant": ""},
            {"type": "variant", "variant": 2},
            {"type": "variant", "variant": None},
            {"type": "string", "variant": "Vector2"},
            {"variant": "Vector2"},
        ]
        for spec in bad_specs:
            with self.subTest(spec=spec):
                schema_path = self.write_json(
                    "bad-variant-schema.json",
                    {"fields": {"player.position": spec}})
                path = self.write(
                    "settings.cfg",
                    "[player]\nposition=Vector2(1, 2)\n")
                proc = run_cli("check", "--schema", schema_path, path)
                self.assertEqual(proc.returncode, 2, proc.stdout)

    def test_items_object_elements_and_paths(self):
        schema_path = self.write_json("items-schema.json", {
            "fields": {"inventory": {
                "type": "array",
                "items": {
                    "type": "object",
                    "fields": {
                        "id": {"type": "string", "required": True},
                        "count": {"type": "integer", "min": 1,
                                  "required": False},
                        "tags": {"type": "array",
                                 "items": {"type": "string"}},
                    },
                    "unknown_keys": "warn",
                    "known_keys": ["id", "count", "tags"],
                }}}})
        good = self.write_json("good.json", {"inventory": [
            {"id": "a", "count": 2, "tags": ["x"]},
            {"id": "b", "tags": []}]})
        proc, report = self.check_json("--schema", schema_path, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])
        secret = "s3cr3t-value"
        bad = self.write_json("bad.json", {"inventory": [
            {"id": "a", "count": 2, "tags": ["x"]},
            {"count": 0, "tags": ["y", 3], "extra": secret}]})
        proc, report = self.check_json("--schema", schema_path, bad)
        self.assertEqual(proc.returncode, 1)
        keys = {(f["code"], f["key"]) for f in self.findings(report)}
        self.assertEqual(keys, {
            ("GSD020", "inventory[1].id"),
            ("GSD022", "inventory[1].count"),
            ("GSD021", "inventory[1].tags[1]"),
            ("GSD024", "inventory[1].extra"),
        })
        self.assertNotIn(secret, proc.stdout)

    def test_items_scalar_constraints_and_root_items(self):
        schema_path = self.write_json("scalar-items.json", {
            "fields": {
                "scores": {"type": "array",
                           "items": {"type": "integer", "min": 0}},
                "modes": {"type": "array",
                          "items": {"type": "string",
                                    "enum": ["story", "hard"]}},
                "grid": {"type": "array",
                         "items": {"type": "array",
                                   "items": {"type": "number"}}},
            }})
        bad = self.write_json("bad.json", {
            "scores": [1, -2], "modes": ["story", "nightmare"],
            "grid": [[1.5], ["x"]]})
        proc, report = self.check_json("--schema", schema_path, bad)
        self.assertEqual(proc.returncode, 1)
        keys = {(f["code"], f["key"]) for f in self.findings(report)}
        self.assertEqual(keys, {
            ("GSD022", "scores[1]"),
            ("GSD023", "modes[1]"),
            ("GSD021", "grid[1][0]"),
        })
        root_schema = self.write_json("root-items.json", {
            "root_type": "array",
            "items": {"type": "object",
                      "fields": {"id": {"type": "string"}}}})
        root_save = self.write_json("root.json",
                                    [{"id": "a"}, {"id": 3}])
        proc, report = self.check_json("--schema", root_schema,
                                       root_save)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(
            [(f["code"], f["key"]) for f in self.findings(report)],
            [("GSD021", "$[1].id")])

    def test_items_unknown_keys_error_and_derived_known(self):
        schema_path = self.write_json("unknown-items.json", {
            "fields": {"inventory": {
                "type": "array",
                "items": {"type": "object",
                          "fields": {"id": {"type": "string"}},
                          "unknown_keys": "error"}}}})
        save = self.write_json("save.json", {"inventory": [
            {"id": "a", "mystery": 1}]})
        proc, report = self.check_json("--schema", schema_path, save)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(
            [(f["code"], f["severity"], f["key"])
             for f in self.findings(report)],
            [("GSD024", "error", "inventory[0].mystery")])

    def test_items_schema_shape_rejected(self):
        save = self.write_json("save.json", {"inventory": []})
        bad_schemas = [
            {"fields": {"inventory": {"type": "string",
                                      "items": {"type": "string"}}}},
            {"fields": {"inventory": {"type": "array",
                                      "items": {"type": "nope"}}}},
            {"fields": {"inventory": {"type": "array",
                                      "items": "string"}}},
            {"fields": {"inventory": {
                "type": "array",
                "items": {"type": "string",
                          "fields": {"id": {"type": "string"}}}}}},
            {"fields": {"inventory": {
                "type": "array",
                "items": {"type": "object",
                          "unknown_keys": "loud"}}}},
            {"root_type": "object", "items": {"type": "string"}},
        ]
        for schema in bad_schemas:
            with self.subTest(schema=schema):
                schema_path = self.write_json("bad-items.json", schema)
                proc = run_cli("check", "--schema", schema_path, save)
                self.assertEqual(proc.returncode, 2,
                                 proc.stdout + proc.stderr)
        # Nesting deeper than the spec cap is a usage error, not
        # a stack overflow.
        spec = {"type": "string"}
        for _ in range(40):
            spec = {"type": "array", "items": spec}
        schema_path = self.write_json(
            "deep-items.json", {"fields": {"inventory": spec}})
        proc = run_cli("check", "--schema", schema_path, save)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_values_object_scalar_nested_and_paths(self):
        schema_path = self.write_json("values-schema.json", {
            "fields": {
                "slots": {"type": "object", "values": {
                    "type": "object",
                    "fields": {
                        "count": {"type": "integer", "min": 1},
                        "tags": {"type": "array",
                                 "items": {"type": "string"},
                                 "required": False}},
                    "unknown_keys": "warn",
                    "known_keys": ["count", "tags"]}},
                "scores": {"type": "object",
                           "values": {"type": "integer", "min": 0}},
                "nested": {"type": "object", "values": {
                    "type": "object",
                    "values": {"type": "array",
                               "items": {"type": "integer"}}}},
            }})
        good = self.write_json("good.json", {
            "slots": {"alpha": {"count": 2, "tags": ["x"]},
                      "beta": {"count": 1}},
            "scores": {"a": 1, "b": 2},
            "nested": {"x": {"y": [1, 2]}}})
        proc, report = self.check_json("--schema", schema_path, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])
        secret = "s3cr3t-value"
        bad = self.write_json("bad.json", {
            "slots": {"alpha": {"count": 2, "tags": ["x"]},
                      "beta": {"tags": ["y", 3], "extra": secret},
                      "a.b": {"count": 0}},
            "scores": {"a": -1, "b": "bad"},
            "nested": {"x": {"y": [1, "s"]}}})
        proc, report = self.check_json("--schema", schema_path, bad)
        self.assertEqual(proc.returncode, 1)
        keys = {(f["code"], f["key"]) for f in self.findings(report)}
        self.assertEqual(keys, {
            ("GSD020", "slots.beta.count"),
            ("GSD021", "slots.beta.tags[1]"),
            ("GSD024", "slots.beta.extra"),
            ("GSD022", 'slots["a.b"].count'),
            ("GSD022", "scores.a"),
            ("GSD021", "scores.b"),
            ("GSD021", "nested.x.y[1]"),
        })
        self.assertNotIn(secret, proc.stdout)
        # Variant map values in a ConfigFile section.
        cfg_schema = self.write_json("cfg-values.json", {
            "fields": {"player": {"type": "object", "values": {
                "type": "variant", "variant": "Vector2"}}}})
        cfg = self.write(
            "settings.cfg",
            "[player]\na=Vector2(1, 2)\nb=Vector3(1, 2, 3)\n")
        proc, report = self.check_json("--schema", cfg_schema, cfg)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(
            [(f["code"], f["key"]) for f in self.findings(report)],
            [("GSD021", "player.b")])

    def test_values_root_cap_and_shape_rejected(self):
        root_schema = self.write_json("root-values.json", {
            "root_type": "object",
            "values": {"type": "object",
                       "fields": {"count": {"type": "integer"}}}})
        root_save = self.write_json("root.json", {
            "alpha": {"count": 1}, "beta": {"count": "bad"}})
        proc, report = self.check_json("--schema", root_schema,
                                       root_save)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(
            [(f["code"], f["key"]) for f in self.findings(report)],
            [("GSD021", "$.beta.count")])
        # Findings from one map are capped with an omission note.
        cap_schema = self.write_json("cap-values.json", {
            "fields": {"scores": {"type": "object", "values": {
                "type": "integer", "min": 0}}}})
        cap_save = self.write_json("cap.json", {
            "scores": {"k%04d" % i: -1 for i in range(1500)}})
        proc, report = self.check_json("--schema", cap_schema,
                                       cap_save)
        self.assertEqual(proc.returncode, 1)
        findings = self.findings(report)
        self.assertEqual(len(findings), 1001)
        self.assertIn("further map value violations omitted",
                      findings[-1]["message"])
        self.assertEqual(findings[-1]["key"], "scores")
        save = self.write_json("save.json", {"slots": {}})
        bad_schemas = [
            {"fields": {"slots": {"type": "string",
                                  "values": {"type": "string"}}}},
            {"fields": {"slots": {"type": "array",
                                  "values": {"type": "string"}}}},
            {"fields": {"slots": {"type": "object",
                                  "values": {"type": "nope"}}}},
            {"fields": {"slots": {"type": "object",
                                  "values": "string"}}},
            {"fields": {"slots": {"type": "object", "values": {
                "type": "string",
                "fields": {"id": {"type": "string"}}}}}},
            {"root_type": "array", "values": {"type": "string"}},
        ]
        for schema in bad_schemas:
            with self.subTest(schema=schema):
                schema_path = self.write_json("bad-values.json",
                                              schema)
                proc = run_cli("check", "--schema", schema_path, save)
                self.assertEqual(proc.returncode, 2,
                                 proc.stdout + proc.stderr)
        spec = {"type": "string"}
        for _ in range(40):
            spec = {"type": "object", "values": spec}
        schema_path = self.write_json(
            "deep-values.json", {"fields": {"slots": spec}})
        proc = run_cli("check", "--schema", schema_path, save)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)


class TestMigrate(DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.rules = self.write_json("rules.json", RULES)
        self.source = self.write_json("save.json", V1_SAVE)
        self.original_bytes = self.source.read_bytes()

    def test_preview_writes_nothing(self):
        proc = run_cli("migrate", self.source, "--rules", self.rules)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()),
            ["rules.json", "save.json"])
        self.assertIn("coins", proc.stdout)

    def test_preview_json_format(self):
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["command"], "migrate")
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_output_writes_new_file_and_keeps_original(self):
        out = self.dir / "save_v2.json"
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        migrated = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(migrated["version"], 2)
        self.assertEqual(migrated["coins"], 150)
        self.assertNotIn("gold", migrated)
        self.assertNotIn("legacy_flag", migrated)
        self.assertEqual(migrated["player"]["hp"], 9999)
        self.assertEqual(migrated["level"], 3)
        self.assertEqual(migrated["settings"]["volume"], 0.8)
        self.assertEqual(migrated["mode"], "story")

    def test_output_same_as_original_refused_even_with_force(self):
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", self.source, "--force")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_existing_output_refused_without_force(self):
        out = self.write("save_v2.json", "keep me")
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(out.read_text(encoding="utf-8"), "keep me")

    def test_existing_output_overwritten_with_force(self):
        out = self.write("save_v2.json", "replace me")
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", out, "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(
            json.loads(out.read_text(encoding="utf-8"))["version"], 2)

    def test_planted_temp_symlink_cannot_modify_original(self):
        # Regression: the temp path used to be the predictable
        # "<output>.godot-save-doctor.tmp", so planting it as a
        # symlink to the original made the write follow the link
        # and modify the original.  The temp file is now created
        # exclusively under a random name.
        out = self.dir / "save_v2.json"
        planted = self.dir / "save_v2.json.godot-save-doctor.tmp"
        try:
            planted.symlink_to(self.source)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.assertTrue(planted.is_symlink())
        self.assertEqual(
            json.loads(out.read_text(encoding="utf-8"))["version"], 2)
        leftovers = [p.name for p in self.dir.iterdir()
                     if p.name.startswith(".godot-save-doctor-migrate-")]
        self.assertEqual(leftovers, [])

    def test_version_mismatch_stops_without_writing(self):
        out = self.dir / "save_v3.json"
        proc = run_cli("migrate", self.source, "--rules", self.rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0)
        again = run_cli("migrate", out, "--rules", self.rules,
                        "--output", self.dir / "save_v4.json")
        self.assertEqual(again.returncode, 1)
        self.assertFalse((self.dir / "save_v4.json").exists())

    def test_corrupt_source_fails_without_writing(self):
        bad = self.write("bad.json", '{"version": 1, "gold":')
        out = self.dir / "out.json"
        proc = run_cli("migrate", bad, "--rules", self.rules,
                       "--output", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(out.exists())

    def test_config_migrate_round_trips(self):
        source = self.write(
            "settings.cfg",
            "[meta]\nversion=1\n\n[player]\ngold=150\nhp=80\n")
        rules = self.write_json("cfg-rules.json", {
            "from_version": 1, "to_version": 2, "version_path": "meta.version",
            "operations": [
                {"op": "rename", "from": "player.gold", "to": "player.coins"},
            ],
        })
        out = self.dir / "settings_v2.cfg"
        proc = run_cli("migrate", source, "--rules", rules, "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        check = run_cli("check", out)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("coins", out.read_text(encoding="utf-8"))

    def test_tres_migrate_preserves_other_lines(self):
        source = self.write("player.tres", VALID_TRES.replace(
            "version = 2", "version = 1"))
        rules = self.write_json("tres-rules.json", {
            "from_version": 1, "to_version": 2,
            "version_path": "resource.version",
            "operations": [
                {"op": "set", "path": "resource.hp", "value": 100},
                {"op": "set_default", "path": "resource.coins", "value": 0},
            ],
        })
        out = self.dir / "player_v2.tres"
        proc = run_cli("migrate", source, "--rules", rules, "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        text = out.read_text(encoding="utf-8")
        self.assertIn('path="res://scripts/player_save.gd"', text)
        self.assertIn("hp = 100", text)
        self.assertIn("coins", text)
        check = run_cli("check", out)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_preview_does_not_print_original_values(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = json.loads(json.dumps(V1_SAVE))
        save["player"]["name"] = secret
        source = self.write_json("secret.json", save)
        proc = run_cli("migrate", source, "--rules", self.rules)
        self.assertNotIn(secret, proc.stdout)
        self.assertNotIn(secret, proc.stderr)


    def test_operation_failure_is_gsd027_and_writes_nothing(self):
        save = self.write_json(
            "bad.json", {"version": 1, "player": {"hp": "full"}})
        rules = self.write_json("clamp_rules.json", {
            "from_version": 1, "to_version": 2, "version_path": "version",
            "operations": [{"op": "clamp", "path": "player.hp",
                            "min": 0, "max": 9999}],
        })
        out = self.dir / "bad_v2.json"
        proc = run_cli("migrate", save, "--rules", rules,
                       "--format", "json", "--output", out)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertFalse(report["ok"])
        codes = [f["code"] for f in report["findings"]]
        self.assertEqual(codes, ["GSD027"])
        self.assertEqual(report["findings"][0]["severity"], "error")
        self.assertEqual(report["findings"][0]["key"], "player.hp")
        self.assertFalse(out.exists())
        self.assertEqual(
            json.loads(save.read_text(encoding="utf-8"))["player"]["hp"],
            "full")


CHAIN = {
    "version_path": "version",
    "steps": [
        {"from": 2, "to": 3, "operations": [
            {"op": "set_default", "path": "settings.volume",
             "value": 0.8},
            {"op": "remove", "path": "legacy_flag"},
        ]},
        {"from": 1, "to": 2, "operations": [
            {"op": "rename", "from": "gold", "to": "coins"},
        ]},
    ],
}




class TestMigrateChain(DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.chain = self.write_json("chain.json", CHAIN)
        self.source = self.write_json("save.json", V1_SAVE)
        self.original_bytes = self.source.read_bytes()

    def test_chain_preview_to_latest(self):
        proc = run_cli("migrate", self.source, "--rules", self.chain)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("step 1 -> 2", proc.stdout)
        self.assertIn("step 2 -> 3", proc.stdout)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()),
            ["chain.json", "save.json"])

    def test_chain_output_writes_final_only(self):
        out = self.dir / "save_v3.json"
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        migrated = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(migrated["version"], 3)
        self.assertEqual(migrated["coins"], 150)
        self.assertNotIn("gold", migrated)
        self.assertNotIn("legacy_flag", migrated)
        self.assertEqual(migrated["settings"]["volume"], 0.8)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_chain_skipped_coerce_text_preview_and_output(self):
        # Regression: a skipped coerce change record lacked "to",
        # so the text renderer crashed with KeyError after the
        # output file had already been written (exit 2 with the
        # output in place). Preview and --output must both exit 0.
        rules = self.write_json("skip_coerce.json", {
            "version_path": "version",
            "steps": [{"from": 1, "to": 2, "operations": [
                {"op": "coerce", "path": "nope", "to": "integer"},
                {"op": "clamp", "path": "also_nope", "min": 0,
                 "max": 10},
            ]}],
        })
        proc = run_cli("migrate", self.source, "--rules", rules)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("skipped coerce nope to integer", proc.stdout)
        self.assertIn("skipped clamp also_nope (min 0, max 10)",
                      proc.stdout)
        out = self.dir / "skipped_out.json"
        proc = run_cli("migrate", self.source, "--rules", rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("skipped coerce nope to integer", proc.stdout)
        self.assertEqual(
            json.loads(out.read_text(encoding="utf-8"))["version"], 2)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        proc = run_cli("migrate", self.source, "--rules", rules,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        skipped = [c for c in json.loads(proc.stdout)["changes"]
                   if c["status"] == "skipped"]
        self.assertEqual(
            [(c["op"], c.get("to")) for c in skipped],
            [("coerce", "integer"), ("clamp", None)])

    def test_chain_to_version_stops_early(self):
        out = self.dir / "save_v2.json"
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--to-version", "2", "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        migrated = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(migrated["version"], 2)
        self.assertIn("legacy_flag", migrated)

    def test_chain_json_report(self):
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["chain"]["from_version"], 1)
        self.assertEqual(report["chain"]["to_version"], 3)
        self.assertEqual(
            [(s["from"], s["to"]) for s in report["chain"]["steps"]],
            [(1, 2), (2, 3)])
        self.assertEqual(report["summary"]["steps"], 2)
        self.assertTrue(all("step_from" in c
                            for c in report["changes"]))

    def test_chain_already_latest_is_noop(self):
        latest = self.write_json("latest.json",
                                 dict(V1_SAVE, version=3))
        proc = run_cli("migrate", latest, "--rules", self.chain)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("already at version 3", proc.stdout)

    def test_chain_gap_is_usage_error(self):
        gapped = self.write_json("gapped.json", {"steps": [
            {"from": 1, "to": 2, "operations": []},
            {"from": 3, "to": 4, "operations": []},
        ]})
        proc = run_cli("migrate", self.source, "--rules", gapped,
                       "--to-version", "4")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        # Without a target, the reachable latest (2) is used.
        proc = run_cli("migrate", self.source, "--rules", gapped)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_chain_branch_and_downgrade_refused(self):
        branch = self.write_json("branch.json", {"steps": [
            {"from": 1, "to": 2, "operations": []},
            {"from": 1, "to": 3, "operations": []},
        ]})
        proc = run_cli("migrate", self.source, "--rules", branch)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        down = self.write_json("down.json", {"steps": [
            {"from": 2, "to": 1, "operations": []},
        ]})
        proc = run_cli("migrate", self.source, "--rules", down)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--to-version", "0")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_chain_unknown_save_version_is_usage_error(self):
        future = self.write_json("future.json",
                                 dict(V1_SAVE, version=9))
        proc = run_cli("migrate", future, "--rules", self.chain)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_chain_missing_version_field_aborts(self):
        nover = self.write_json(
            "nover.json",
            {k: v for k, v in V1_SAVE.items() if k != "version"})
        out = self.dir / "out.json"
        proc = run_cli("migrate", nover, "--rules", self.chain,
                       "--output", out)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(out.exists())

    def test_chain_step_failure_writes_nothing(self):
        failing = self.write_json("failing.json", {"steps": [
            {"from": 1, "to": 2, "operations": [
                {"op": "rename", "from": "gold", "to": "coins"}]},
            {"from": 2, "to": 3, "operations": [
                {"op": "coerce", "path": "player.name",
                 "to": "integer"}]},
        ]})
        out = self.dir / "out.json"
        proc = run_cli("migrate", self.source, "--rules", failing,
                       "--output", out)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_migrate_schema_validates_result_before_write(self):
        schema = self.write_json("schema.json", {
            "version": {"path": "version", "expected": 3},
            "fields": {"coins": {"type": "integer"}},
        })
        out = self.dir / "save_v3.json"
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--schema", schema, "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(out.exists())
        bad_schema = self.write_json("bad-schema.json", {
            "fields": {"coins": {"type": "string"}},
        })
        out2 = self.dir / "save_bad.json"
        proc = run_cli("migrate", self.source, "--rules", self.chain,
                       "--schema", bad_schema, "--output", out2)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(out2.exists())

    def test_chain_config_keys(self):
        config = self.write_json("config.json", {
            "rules": "chain.json", "to_version": 2,
        })
        proc = run_cli("migrate", self.source, "--config", config,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["chain"]["to_version"], 2)
        # CLI wins over config.
        proc = run_cli("migrate", self.source, "--config", config,
                       "--to-version", "3", "--format", "json")
        report = json.loads(proc.stdout)
        self.assertEqual(report["chain"]["to_version"], 3)

    def test_to_version_with_single_rules_refused(self):
        rules = self.write_json("rules.json", RULES)
        proc = run_cli("migrate", self.source, "--rules", rules,
                       "--to-version", "3")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        proc = run_cli("migrate", self.source, "--rules", rules,
                       "--to-version", "2")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_chain_does_not_print_save_values(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = json.loads(json.dumps(V1_SAVE))
        save["player"]["name"] = secret
        source = self.write_json("secret.json", save)
        for extra in ([], ["--format", "json"]):
            proc = run_cli("migrate", source, "--rules", self.chain,
                           *extra)
            self.assertNotIn(secret, proc.stdout)
            self.assertNotIn(secret, proc.stderr)


class TestTriage(DoctorTestCase):
    def test_good_candidate_ranks_above_corrupt(self):
        good = self.write_json("save.json", VALID_SAVE)
        bad = self.write("save_old.json", '{"version": 2, "coins":')
        proc = run_cli("triage", bad, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = proc.stdout
        self.assertLess(out.index("save.json"), out.index("save_old.json"))
        self.assertIn("viable", out)

    def test_valid_bak_ranks_above_corrupt_main(self):
        # Supplement case: a healthy backup beats a corrupted main save.
        # The .bak gets no temp-file penalty; only .tmp is penalised.
        corrupt = self.write("save.json", '{"version": 2, "player": ')
        backup = self.write_json("save.json.bak", VALID_SAVE)
        now = time.time()
        os.utime(backup, (now - 3600, now - 3600))
        os.utime(corrupt, (now, now))
        proc = run_cli("triage", corrupt, backup)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = proc.stdout
        self.assertLess(out.index("save.json.bak"), out.rindex("save.json"))
        self.assertIn("viable", out)

    def test_no_viable_candidate_exits_1(self):
        bad1 = self.write("a.json", "{broken")
        bad2 = self.write("b.json", "")
        proc = run_cli("triage", bad1, bad2)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("unusable", proc.stdout)

    def test_triage_json_format(self):
        good = self.write_json("save.json", VALID_SAVE)
        bad = self.write("save_old.json", "{broken")
        proc = run_cli("triage", "--format", "json", good, bad)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["command"], "triage")
        self.assertIn("viable", proc.stdout)
        self.assertIn("unusable", proc.stdout)

    def test_triage_with_schema_prefers_passing_save(self):
        schema = self.write_json("schema.json", SCHEMA)
        good = self.write_json("good.json", VALID_SAVE)
        stale_save = json.loads(json.dumps(VALID_SAVE))
        stale_save["version"] = 1
        stale = self.write_json("stale.json", stale_save)
        now = time.time()
        os.utime(good, (now - 3600, now - 3600))
        os.utime(stale, (now, now))
        proc = run_cli("triage", "--schema", schema, stale, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertLess(proc.stdout.index("good.json"),
                        proc.stdout.index("stale.json"))

    def test_triage_never_modifies_candidates(self):
        good = self.write_json("save.json", VALID_SAVE)
        bad = self.write("save_old.json", "{broken")
        before = {p: p.read_bytes() for p in (good, bad)}
        proc = run_cli("triage", good, bad)
        self.assertEqual(proc.returncode, 0)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)


class TestInitTemplates(DoctorTestCase):
    def test_init_schema_stdout_is_json(self):
        proc = run_cli("init-schema")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        template = json.loads(proc.stdout)
        self.assertIn("fields", template)

    def test_init_rules_stdout_is_json(self):
        proc = run_cli("init-rules")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        template = json.loads(proc.stdout)
        self.assertIn("operations", template)

    def test_init_schema_to_file(self):
        out = self.dir / "schema.json"
        proc = run_cli("init-schema", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        json.loads(out.read_text(encoding="utf-8"))

    def test_init_refuses_to_overwrite(self):
        out = self.write("schema.json", "keep me")
        proc = run_cli("init-schema", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(out.read_text(encoding="utf-8"), "keep me")


class TestInitSchemaInference(DoctorTestCase):
    def infer(self, *args):
        proc = run_cli("init-schema", *args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc, json.loads(proc.stdout)

    def test_single_json_structure_only_no_values_copied(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": 80}
        path = self.write_json("save.json", save)
        proc, schema = self.infer("--from", path)
        self.assertEqual(schema["root_type"], "object")
        self.assertEqual(schema["version"],
                         {"path": "version", "expected": 2})
        self.assertEqual(schema["fields"]["coins"],
                         {"type": "integer", "required": True})
        self.assertEqual(schema["fields"]["player.hp"]["type"], "integer")
        self.assertEqual(schema["fields"]["settings.volume"]["type"],
                         "number")
        self.assertNotIn("version", schema["fields"])
        self.assertEqual(schema["unknown_keys"], "warn")
        self.assertEqual(schema["known_keys"], sorted(schema["known_keys"]))
        self.assertEqual(list(schema["fields"]), sorted(schema["fields"]))
        for leaked in (secret, "Ada", "story", "150", "potion"):
            self.assertNotIn(leaked, proc.stdout)
            self.assertNotIn(leaked, proc.stderr)
        for path, spec in schema["fields"].items():
            expected = {"type", "required"}
            if path == "inventory":
                expected.add("items")
            self.assertEqual(set(spec), expected, path)
        self.assertEqual(schema["fields"]["inventory"]["items"],
                         {"type": "string"})
        self.assertIn("draft", proc.stderr)

    def test_multi_sample_merge_required_types_and_version_range(self):
        first = self.write_json("a.json", {
            "version": 1, "hp": 80, "mode": "story",
            "opt": {"x": 1}, "mixed": "text"})
        second = self.write_json("b.json", {
            "version": 3, "hp": 80.5, "mode": "hard", "mixed": 7})
        _proc, schema = self.infer("--from", first, "--from", second)
        self.assertEqual(schema["version"],
                         {"path": "version", "min": 1, "max": 3})
        self.assertEqual(schema["fields"]["hp"],
                         {"type": "number", "required": True})
        self.assertEqual(schema["fields"]["opt"],
                         {"type": "object", "required": False})
        self.assertEqual(schema["fields"]["opt.x"],
                         {"type": "integer", "required": False})
        self.assertEqual(schema["fields"]["mixed"]["type"], "any")
        self.assertNotIn("enum", json.dumps(schema))
        self.assertNotIn("story", json.dumps(schema))

    def test_root_scalar_and_mixed_roots(self):
        scalar = self.write_json("scalar.json", [1, 2])
        _proc, schema = self.infer("--from", scalar)
        self.assertEqual(schema["root_type"], "array")
        self.assertEqual(schema["fields"], {})
        self.assertEqual(schema["known_keys"], [])
        self.assertEqual(schema["items"], {"type": "integer"})
        obj = self.write_json("obj.json", {"version": 1})
        proc, schema = self.infer("--from", scalar, "--from", obj)
        self.assertEqual(schema["root_type"], "any")
        self.assertEqual(schema["fields"], {})
        self.assertIn("different root types", proc.stderr)

    def test_config_and_tres_paths_and_variant_type(self):
        cfg = self.write("settings.cfg", VALID_CFG)
        _proc, schema = self.infer("--from", cfg)
        self.assertEqual(schema["version"],
                         {"path": "meta.version", "expected": 2})
        self.assertEqual(schema["known_keys"],
                         ["meta", "player", "settings"])
        self.assertEqual(schema["fields"]["player.position"],
                         {"type": "variant", "variant": "Vector2",
                          "required": True})
        self.assertEqual(schema["fields"]["player.stats.wins"]["type"],
                         "integer")
        tres = self.write("player.tres", VALID_TRES)
        _proc, schema = self.infer("--from", tres)
        self.assertEqual(schema["version"],
                         {"path": "resource.version", "expected": 2})
        self.assertIn("player_name", schema["known_keys"])
        self.assertNotIn("resource", schema["known_keys"])
        self.assertEqual(schema["fields"]["resource.script"],
                         {"type": "variant", "variant": "ExtResource",
                          "required": True})
        self.assertNotIn("1_abcd", json.dumps(schema))

    def test_variant_inference_merge_rules(self):
        first = self.write(
            "a.cfg", "[player]\nposition=Vector2(1, 2)\n"
                     "tint=Color(1, 0, 0)\nlabel=Vector2(0, 0)\n")
        second = self.write(
            "b.cfg", "[player]\nposition=Vector2(3, 4)\n"
                     "tint=Vector3(0, 1, 0)\n"
                     'label="origin"\n')
        _proc, schema = self.infer("--from", first, "--from", second)
        # Same constructor in every sample: the name is pinned.
        self.assertEqual(schema["fields"]["player.position"],
                         {"type": "variant", "variant": "Vector2",
                          "required": True})
        # Differing constructors: bare variant, any Variant accepted.
        self.assertEqual(schema["fields"]["player.tint"],
                         {"type": "variant", "required": True})
        # Variant mixed with a plain type widens to any.
        self.assertEqual(schema["fields"]["player.label"],
                         {"type": "any", "required": True})

    def test_dynamic_keys_collapse_and_dot_keys_skipped(self):
        items = {"item-%03d-secret" % i: {"count": i}
                 for i in range(80)}
        save = {"version": 1, "items": items,
                "a.b": {"hidden": 1}, "plain": True}
        path = self.write_json("save.json", save)
        proc, schema = self.infer("--from", path)
        self.assertEqual(schema["fields"]["items"], {
            "type": "object",
            "values": {
                "type": "object",
                "fields": {"count": {"type": "integer",
                                     "required": True}},
                "unknown_keys": "warn",
                "known_keys": ["count"]},
            "required": True})
        self.assertFalse(any(k.startswith("items.")
                             for k in schema["fields"]))
        self.assertNotIn("item-000-secret", proc.stdout)
        self.assertNotIn("a.b", schema["fields"])
        self.assertIn("collapsed", proc.stderr)
        self.assertIn("skipped", proc.stderr)

    def test_version_candidates_explicit_and_disabled(self):
        path = self.write_json("save.json", {
            "version": 2, "save_version": 5, "hp": 1})
        proc, schema = self.infer("--from", path)
        self.assertNotIn("version", schema)
        self.assertIn("version", schema["fields"])
        self.assertIn("candidates", proc.stderr)
        _proc, schema = self.infer("--from", path,
                                   "--version-field", "save_version")
        self.assertEqual(schema["version"],
                         {"path": "save_version", "expected": 5})
        single = self.write_json("single.json", {"version": 2})
        _proc, schema = self.infer("--from", single, "--no-version")
        self.assertNotIn("version", schema)
        proc = run_cli("init-schema", "--from", single,
                       "--version-field", "missing")
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("init-schema", "--from", single,
                       "--version-field", "version", "--no-version")
        self.assertEqual(proc.returncode, 2)

    def test_rejects_unclean_mixed_and_directory_samples(self):
        good = self.write_json("good.json", VALID_SAVE)
        cases = [
            ("broken.json", "{broken"),
            ("dup.json", '{"version": 2, "version": 2}'),
            ("bom.json", b"\xef\xbb\xbf{\"version\": 2}"),
        ]
        for name, content in cases:
            bad = self.write(name, content)
            out = self.dir / ("out-" + name)
            proc = run_cli("init-schema", out, "--from", bad)
            self.assertEqual(proc.returncode, 2, name)
            self.assertFalse(out.exists(), name)
        cfg = self.write("settings.cfg", VALID_CFG)
        proc = run_cli("init-schema", "--from", good, "--from", cfg)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("init-schema", "--from", self.dir)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("init-schema", "--from", self.dir / "nope.json")
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("init-schema", "--unknown-keys", "error")
        self.assertEqual(proc.returncode, 2)

    def test_checksum_mismatch_rejected_unless_off(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.write("save.json.sha256", "0" * 64 + "  save.json\n")
        proc = run_cli("init-schema", "--from", path)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("0" * 64, proc.stderr)
        proc, _schema = self.infer("--from", path, "--checksum", "off")
        self.assertEqual(proc.returncode, 0)

    def test_output_refuses_sample_links_and_overwrite(self):
        path = self.write_json("save.json", VALID_SAVE)
        before = path.read_bytes()
        proc = run_cli("init-schema", path, "--from", path)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(path.read_bytes(), before)
        hard = self.dir / "hard.json"
        try:
            os.link(path, hard)
        except OSError:
            hard = None
        if hard is not None:
            proc = run_cli("init-schema", hard, "--from", path)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(path.read_bytes(), before)
        out = self.dir / "schema.json"
        proc = run_cli("init-schema", out, "--from", path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        json.loads(out.read_text(encoding="utf-8"))
        proc = run_cli("init-schema", out, "--from", path)
        self.assertEqual(proc.returncode, 2)

    def test_unknown_keys_option_backup_suffix_and_determinism(self):
        path = self.write_json("save.json.bak", VALID_SAVE)
        first, schema = self.infer("--from", path,
                                   "--unknown-keys", "error")
        second, _schema = self.infer("--from", path,
                                     "--unknown-keys", "error")
        self.assertEqual(schema["unknown_keys"], "error")
        self.assertEqual(first.stdout, second.stdout)

    def test_inferred_schema_checks_samples_clean(self):
        first = self.write_json("a.json", VALID_SAVE)
        second_save = dict(VALID_SAVE)
        second_save["coins"] = 200
        second = self.write_json("b.json", second_save)
        out = self.dir / "inferred.json"
        proc = run_cli("init-schema", out, "--from", first,
                       "--from", second)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = run_cli("check", "--schema", out, first, second)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_sample_and_field_limits(self):
        path = self.write_json("save.json", VALID_SAVE)
        args = []
        for _ in range(101):
            args += ["--from", path]
        proc = run_cli("init-schema", *args)
        self.assertEqual(proc.returncode, 2)
        big = {"version": 1}
        for parent in range(32):
            big["group%02d" % parent] = {
                "field%02d" % i: i for i in range(64)}
        big_path = self.write_json("big.json", big)
        proc = run_cli("init-schema", "--from", big_path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("too many fields", proc.stderr)

    def _enum_samples(self, rows):
        paths = []
        for i, row in enumerate(rows):
            paths.append(self.write_json("enum%d.json" % i, row))
        args = []
        for path in paths:
            args += ["--from", path]
        return args

    def test_infer_enums_opt_in_only(self):
        rows = [{"version": 1, "mode": m, "difficulty": d}
                for m, d in (("story", "easy"), ("hard", "normal"),
                             ("story", "hard"))]
        args = self._enum_samples(rows)
        _proc, schema = self.infer(*args)
        self.assertNotIn("enum", json.dumps(schema))
        self.assertNotIn("story", json.dumps(schema))
        proc, schema = self.infer(*args, "--infer-enums")
        self.assertEqual(schema["fields"]["mode"]["enum"],
                         ["hard", "story"])
        self.assertEqual(schema["fields"]["difficulty"]["enum"],
                         ["easy", "hard", "normal"])
        # The warning names the count, never the copied values.
        self.assertIn("warning: --infer-enums copied", proc.stderr)
        self.assertIn("2 field(s)", proc.stderr)
        for value in ("story", "hard", "easy", "normal"):
            self.assertNotIn(value, proc.stderr)

    def test_infer_enums_limits_and_exclusions(self):
        rows = []
        for i in range(9):
            rows.append({
                "version": 1,
                "single": "only",
                "many": "value%d" % i,
                "spaced": "has space" if i == 0 else "plain",
                "long": "a" * 33 if i == 0 else "short",
                "digit_start": "9lives" if i == 0 else "alive",
                "player_name": "hero%d" % (i % 2),
                "userId": "user%d" % (i % 2),
                "account-id": "acct%d" % (i % 2),
                "auth_token": "tok%d" % (i % 2),
                "locale": "ko" if i % 2 else "en",
                "level": i % 3,
                "flag": bool(i % 2),
                "mixed": "text" if i % 2 else i,
                "nested": {"state": "open" if i % 2 else "closed"},
            })
        args = self._enum_samples(rows)
        proc, schema = self.infer(*args, "--infer-enums")
        fields = schema["fields"]
        self.assertEqual(fields["nested.state"]["enum"],
                         ["closed", "open"])
        for path in ("single", "many", "spaced", "long",
                     "digit_start", "player_name", "userId",
                     "account-id", "auth_token", "locale", "level",
                     "flag", "mixed"):
            self.assertNotIn("enum", fields[path], path)
        self.assertIn("1 field(s)", proc.stderr)
        dumped = json.dumps(schema)
        for leaked in ("hero0", "tok0", "has space", "9lives"):
            self.assertNotIn(leaked, dumped)
            self.assertNotIn(leaked, proc.stderr)

    def test_infer_enums_needs_three_samples_and_from(self):
        rows = [{"version": 1, "mode": "story"},
                {"version": 1, "mode": "hard"}]
        args = self._enum_samples(rows)
        proc, schema = self.infer(*args, "--infer-enums")
        self.assertNotIn("enum", schema["fields"]["mode"])
        self.assertIn("at least 3 samples", proc.stderr)
        self.assertNotIn("story", proc.stderr)
        proc = run_cli("init-schema", "--infer-enums")
        self.assertEqual(proc.returncode, 2)


    def test_infer_items_object_scalar_and_nested(self):
        first = self.write_json("a.json", {
            "version": 1,
            "inventory": [{"id": "a", "count": 2, "tags": ["x"]}],
            "nums": [1, 2.5], "empty": [], "mixed": [1, "s"]})
        second = self.write_json("b.json", {
            "version": 1,
            "inventory": [{"id": "b", "tags": []}],
            "nums": [], "empty": [], "mixed": [True]})
        proc, schema = self.infer("--from", first, "--from", second)
        fields = schema["fields"]
        self.assertEqual(fields["inventory"]["items"], {
            "type": "object",
            "fields": {
                "count": {"type": "integer", "required": False},
                "id": {"type": "string", "required": True},
                "tags": {"type": "array",
                         "items": {"type": "string"},
                         "required": True},
            },
            "unknown_keys": "warn",
            "known_keys": ["count", "id", "tags"],
        })
        # integer + number elements widen to number; empty arrays
        # and mixed-type elements get no items spec.
        self.assertEqual(fields["nums"]["items"], {"type": "number"})
        self.assertNotIn("items", fields["empty"])
        self.assertNotIn("items", fields["mixed"])
        for leaked in ('"a"', '"b"', '"x"'):
            self.assertNotIn(leaked, proc.stdout)
        # The inferred items spec actually gates later saves.
        out = self.dir / "inferred.json"
        proc = run_cli("init-schema", out, "--from", first,
                       "--from", second)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        bad = self.write_json("bad.json", {
            "version": 1, "inventory": [{"count": 1, "tags": []}],
            "nums": [], "empty": [], "mixed": []})
        proc = run_cli("check", "--schema", out, bad)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("inventory[0].id", proc.stdout)

    def test_infer_items_dynamic_keys_collapse(self):
        element = {"item-%03d-secret" % i: i for i in range(80)}
        path = self.write_json("save.json", {
            "version": 1, "slots": [element]})
        proc, schema = self.infer("--from", path)
        self.assertEqual(schema["fields"]["slots"]["items"],
                         {"type": "object",
                          "values": {"type": "integer"}})
        self.assertNotIn("item-000-secret", proc.stdout)

    def test_infer_items_variant_and_enum_opt_in(self):
        rows = []
        for i, mode in enumerate(("story", "hard", "story")):
            rows.append(self.write(
                "s%d.cfg" % i,
                "[meta]\nversion=2\n[player]\n"
                "points=[Vector2(1, 2), Vector2(3, 4)]\n"
                'modes=["%s"]\n' % mode))
        args = []
        for path in rows:
            args += ["--from", path]
        _proc, schema = self.infer(*args)
        self.assertEqual(schema["fields"]["player.points"]["items"],
                         {"type": "variant", "variant": "Vector2"})
        self.assertEqual(schema["fields"]["player.modes"]["items"],
                         {"type": "string"})
        proc, schema = self.infer(*args, "--infer-enums")
        self.assertEqual(schema["fields"]["player.modes"]["items"],
                         {"type": "string",
                          "enum": ["hard", "story"]})
        self.assertIn("1 field(s)", proc.stderr)
        self.assertNotIn("story", proc.stderr)

    def test_infer_values_dynamic_map_scalar_mixed_and_gate(self):
        def dynamic(values):
            return {"item-%03d-secret" % i: value
                    for i, value in enumerate(values)}
        first = self.write_json("a.json", {
            "version": 1,
            "slots": dynamic([{"count": i} for i in range(80)]),
            "scores": dynamic(list(range(80))),
            "mixed": dynamic([1, "s"] * 40),
            "empty": {}})
        second = self.write_json("b.json", {
            "version": 1,
            "slots": dynamic(
                [{"count": i, "tags": ["x"]} if i % 2
                 else {"count": i} for i in range(80)]),
            "scores": dynamic([i + 0.5 for i in range(80)]),
            "mixed": dynamic([True] * 80),
            "empty": {}})
        proc, schema = self.infer("--from", first, "--from", second)
        fields = schema["fields"]
        self.assertEqual(fields["slots"]["values"], {
            "type": "object",
            "fields": {
                "count": {"type": "integer", "required": True},
                "tags": {"type": "array",
                         "items": {"type": "string"},
                         "required": False}},
            "unknown_keys": "warn",
            "known_keys": ["count", "tags"]})
        # integer + number map values widen to number; mixed-type
        # values and empty maps get no values spec.
        self.assertEqual(fields["scores"]["values"],
                         {"type": "number"})
        self.assertNotIn("values", fields["mixed"])
        self.assertNotIn("values", fields["empty"])
        self.assertNotIn("item-000-secret", proc.stdout)
        self.assertNotIn("item-000-secret", proc.stderr)
        self.assertIn("collapsed", proc.stderr)
        # The inferred values spec actually gates later saves,
        # including keys never seen in the samples.
        out = self.dir / "inferred.json"
        proc = run_cli("init-schema", out, "--from", first,
                       "--from", second)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        bad = self.write_json("bad.json", {
            "version": 1,
            "slots": {"brand-new": {"tags": []}},
            "scores": {}, "mixed": {}, "empty": {}})
        proc = run_cli("check", "--schema", out, bad)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('slots["brand-new"].count', proc.stdout)

    def test_infer_values_root_dynamic_and_enum_opt_in(self):
        root = {"slot-%03d-secret" % i: {"count": i}
                for i in range(80)}
        root["version"] = 1
        path = self.write_json("root.json", root)
        proc, schema = self.infer("--from", path)
        self.assertEqual(schema["root_type"], "object")
        self.assertEqual(schema["values"], {
            "type": "object",
            "fields": {"count": {"type": "integer",
                                 "required": True}},
            "unknown_keys": "warn",
            "known_keys": ["count"]})
        # Dynamic root keys are not copied into known_keys, and
        # unknown-key warnings are off for the map.
        self.assertEqual(schema["known_keys"], [])
        self.assertEqual(schema["unknown_keys"], "ignore")
        self.assertNotIn("slot-000-secret", proc.stdout)
        self.assertNotIn("slot-000-secret", proc.stderr)
        # Map string values get an enum only with the opt-in.
        rows = []
        for index, mode in enumerate(("story", "hard", "story")):
            rows.append(self.write_json("m%d.json" % index, {
                "version": 1,
                "modes": {"slot-%03d" % i: mode
                          for i in range(80)}}))
        args = []
        for row in rows:
            args += ["--from", row]
        _proc, schema = self.infer(*args)
        self.assertEqual(schema["fields"]["modes"]["values"],
                         {"type": "string"})
        proc, schema = self.infer(*args, "--infer-enums")
        self.assertEqual(schema["fields"]["modes"]["values"],
                         {"type": "string",
                          "enum": ["hard", "story"]})
        self.assertIn("1 field(s)", proc.stderr)
        self.assertNotIn("story", proc.stderr)

    def test_completion_covers_inference_options(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            words = ("-l from", "-l version-field", "-l no-version",
                     "-l infer-enums",
                     "-l unknown-keys") if shell == "fish" else (
                         "--from", "--version-field", "--no-version",
                         "--infer-enums", "--unknown-keys")
            for word in words + ("warn error ignore",):
                self.assertIn(word, proc.stdout, shell)


class TestInitRulesInference(DoctorTestCase):
    def infer(self, *args):
        proc = run_cli("init-rules", *args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc, json.loads(proc.stdout)

    def pair(self, old, new, stem="save"):
        return (self.write_json(stem + "_old.json", old),
                self.write_json(stem + "_new.json", new))

    def test_example_pair_infers_draft_operations(self):
        proc, rules = self.infer(
            "--from-diff", EXAMPLE / "save_v1.json",
            EXAMPLE / "save_v2.json")
        self.assertIs(rules["draft"], True)
        self.assertEqual(rules["from_version"], 1)
        self.assertEqual(rules["to_version"], 2)
        self.assertEqual(rules["version_path"], "version")
        self.assertEqual(rules["operations"], [
            {"op": "rename", "from": "gold", "to": "coins"},
            {"op": "coerce", "path": "level", "to": "integer"},
            {"op": "set_default", "path": "settings.volume",
             "value": None},
            {"op": "remove", "path": "legacy_flag"},
        ])
        # player.hp changed 12000 -> 80: play data, never a clamp.
        self.assertIn("player.hp", proc.stderr)
        self.assertIn("placeholder", proc.stderr)
        self.assertIn("draft", proc.stderr)
        self.assertNotIn("12000", proc.stdout + proc.stderr)
        self.assertNotIn("Ada", proc.stdout + proc.stderr)

    def test_copy_values_opt_in_and_warning(self):
        proc, rules = self.infer(
            "--from-diff", EXAMPLE / "save_v1.json",
            EXAMPLE / "save_v2.json", "--copy-values")
        set_default = [op for op in rules["operations"]
                       if op["op"] == "set_default"]
        self.assertEqual(set_default, [{
            "op": "set_default", "path": "settings.volume",
            "value": 0.8}])
        self.assertIn("--copy-values copied", proc.stderr)
        proc = run_cli("init-rules", "--copy-values")
        self.assertEqual(proc.returncode, 2)

    def test_draft_rules_refused_until_reviewed(self):
        old, new = self.pair(
            {"version": 1, "gold": 10},
            {"version": 2, "coins": 10, "volume": 0.5})
        out = self.dir / "rules.json"
        proc = run_cli("init-rules", out, "--from-diff", old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        original = old.read_bytes()
        proc = run_cli("migrate", old, "--rules", out)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("draft", proc.stderr)
        self.assertEqual(old.read_bytes(), original)
        rules = json.loads(out.read_text(encoding="utf-8"))
        del rules["draft"]
        for op in rules["operations"]:
            if op["op"] == "set_default":
                op["value"] = 0.5
        reviewed = self.write_json("reviewed.json", rules)
        migrated = self.dir / "migrated.json"
        proc = run_cli("migrate", old, "--rules", reviewed,
                       "--output", migrated)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(
            migrated.read_text(encoding="utf-8")),
            {"version": 2, "coins": 10, "volume": 0.5})
        self.assertEqual(old.read_bytes(), original)
        # A draft chain step is refused too.
        chain = self.write_json("chain.json", {
            "version_path": "version",
            "steps": [{"from": 1, "to": 2, "draft": True,
                       "operations": []}]})
        proc = run_cli("migrate", old, "--rules", chain)
        self.assertEqual(proc.returncode, 2)

    def test_unequal_rename_single_pair_not_adopted(self):
        old, new = self.pair({"version": 1, "gold": 10},
                             {"version": 2, "coins": 99})
        proc, rules = self.infer("--from-diff", old, new)
        self.assertEqual([op["op"] for op in rules["operations"]],
                         ["set_default", "remove"])
        self.assertIn("gold -> coins", proc.stderr)
        self.assertIn("not adopted", proc.stderr)

    def test_unequal_rename_consistent_pairs_adopted(self):
        old1, new1 = self.pair({"version": 1, "gold": 10},
                               {"version": 2, "coins": 99}, "a")
        old2, new2 = self.pair({"version": 1, "gold": 20},
                               {"version": 2, "coins": 88}, "b")
        _proc, rules = self.infer("--from-diff", old1, new1,
                                  "--from-diff", old2, new2)
        self.assertEqual(rules["operations"], [
            {"op": "rename", "from": "gold", "to": "coins"}])

    def test_ambiguous_rename_not_adopted(self):
        old, new = self.pair({"version": 1, "a": 1, "b": 1},
                             {"version": 2, "c": 1, "d": 1})
        proc, rules = self.infer("--from-diff", old, new)
        self.assertNotIn("rename",
                         [op["op"] for op in rules["operations"]])
        self.assertIn("4 possible rename candidate(s)", proc.stderr)

    def test_coerce_only_when_result_matches(self):
        old, new = self.pair({"version": 1, "level": "3"},
                             {"version": 2, "level": 4})
        proc, rules = self.infer("--from-diff", old, new)
        self.assertEqual(rules["operations"], [])
        self.assertIn("not inferred as coerce", proc.stderr)

    def test_copy_values_differing_pairs_placeholder(self):
        old1, new1 = self.pair({"version": 1},
                               {"version": 2, "volume": 0.5}, "a")
        old2, new2 = self.pair({"version": 1},
                               {"version": 2, "volume": 0.9}, "b")
        proc, rules = self.infer("--from-diff", old1, new1,
                                  "--from-diff", old2, new2,
                                  "--copy-values")
        self.assertEqual(rules["operations"], [{
            "op": "set_default", "path": "volume", "value": None}])
        self.assertIn("could not be copied", proc.stderr)
        self.assertNotIn("0.5", proc.stderr)
        self.assertNotIn("0.9", proc.stderr)

    def test_version_reversed_and_mixed_steps_rejected(self):
        old, new = self.pair({"version": 2, "coins": 1},
                             {"version": 1, "gold": 1})
        proc = run_cli("init-rules", "--from-diff", old, new)
        self.assertEqual(proc.returncode, 2)
        old1, new1 = self.pair({"version": 1}, {"version": 2}, "a")
        old2, new2 = self.pair({"version": 2}, {"version": 3}, "b")
        proc = run_cli("init-rules", "--from-diff", old1, new1,
                       "--from-diff", old2, new2)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("one version step", proc.stderr)

    def test_array_and_dotted_keys_excluded(self):
        old, new = self.pair(
            {"version": 1, "items": [1, 2], "a.b": 1},
            {"version": 2, "items": [1, 3], "a.b": 2, "new.key": 5})
        proc, rules = self.infer("--from-diff", old, new)
        self.assertEqual(rules["operations"], [])
        self.assertIn("3 change(s)", proc.stderr)
        self.assertIn("excluded", proc.stderr)

    def test_dirty_mixed_and_output_input_rejected(self):
        dirty = self.write("dirty.json", '{"version": 1, "version": 1}')
        _old, new = self.pair({"version": 1}, {"version": 2})
        proc = run_cli("init-rules", "--from-diff", dirty, new)
        self.assertEqual(proc.returncode, 2)
        cfg = self.write("new.cfg", "[meta]\nversion=2\n")
        old, _new = self.pair({"version": 1}, {"version": 2}, "x")
        proc = run_cli("init-rules", "--from-diff", old, cfg)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("init-rules", old, "--from-diff", old, new)
        self.assertEqual(proc.returncode, 2)
        existing = self.write("rules.json", "keep me")
        proc = run_cli("init-rules", existing, "--from-diff", old, new)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep me")

    def test_config_and_tres_paths(self):
        old = self.write("old.cfg",
                         "[meta]\nversion=1\n\n[player]\ngold=150\n")
        new = self.write(
            "new.cfg",
            "[meta]\nversion=2\n\n[player]\ncoins=150\n\n"
            "[settings]\nvolume=0.8\n")
        _proc, rules = self.infer("--from-diff", old, new)
        self.assertEqual(rules["version_path"], "meta.version")
        self.assertEqual(rules["operations"][0], {
            "op": "rename", "from": "player.gold",
            "to": "player.coins"})
        old_tres = self.write("old.tres", VALID_TRES.replace(
            "version = 2", "version = 1").replace(
            "hp = 80", "gold = 150"))
        new_tres = self.write("new.tres", VALID_TRES.replace(
            "hp = 80", "coins = 150"))
        _proc, rules = self.infer("--from-diff", old_tres, new_tres)
        self.assertEqual(rules["version_path"], "resource.version")
        self.assertIn({"op": "rename", "from": "resource.gold",
                       "to": "resource.coins"}, rules["operations"])

    def test_deterministic_and_originals_unchanged(self):
        old, new = self.pair(
            {"version": 1, "gold": 10, "legacy": True},
            {"version": 2, "coins": 10})
        before = (old.read_bytes(), new.read_bytes())
        first = run_cli("init-rules", "--from-diff", old, new)
        second = run_cli("init-rules", "--from-diff", old, new)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual((old.read_bytes(), new.read_bytes()), before)

    def test_completion_covers_rules_inference_options(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            words = ("-l from-diff", "-l copy-values") \
                if shell == "fish" else ("--from-diff", "--copy-values")
            for word in words:
                self.assertIn(word, proc.stdout, shell)



class TestExamples(DoctorTestCase):
    def test_example_v2_passes_schema(self):
        proc = run_cli("check", "--schema", EXAMPLE / "schema.json",
                       EXAMPLE / "save_v2.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_example_backup_passes(self):
        proc = run_cli("check", "--schema", EXAMPLE / "schema.json",
                       EXAMPLE / "save_backup.json.bak")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_example_config_and_tres_pass(self):
        proc = run_cli("check", EXAMPLE / "settings.cfg",
                       EXAMPLE / "player.tres")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_example_corrupted_fails(self):
        proc = run_cli("check", EXAMPLE / "corrupted.json")
        self.assertEqual(proc.returncode, 1)

    def test_example_migrate_preview(self):
        proc = run_cli("migrate", EXAMPLE / "save_v1.json",
                       "--rules", EXAMPLE / "rules.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_example_items_values_schema_passes(self):
        proc = run_cli("check", "--schema",
                       EXAMPLE / "schema_items_values.json",
                       EXAMPLE / "save_slots.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_example_draft_rules_refused(self):
        proc = run_cli("migrate", EXAMPLE / "save_v1.json",
                       "--rules", EXAMPLE / "rules_draft.json")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_example_triage(self):
        proc = run_cli("triage", EXAMPLE / "corrupted.json",
                       EXAMPLE / "save_backup.json.bak")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class TestGithubFormat(DoctorTestCase):
    def test_error_annotation_with_line_and_title(self):
        path = self.write("save.json", '{\n  "version": 2,\n  "coins": 15')
        proc = run_cli("check", "--format", "github", path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("::error file=%s,line=" % str(path).replace(":", "%3A"),
                      proc.stdout)
        self.assertIn(",title=GSD", proc.stdout)
        self.assertIn("summary: 1 file(s), 1 error(s)", proc.stdout)

    def test_clean_file_has_no_annotations(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("check", "--format", "github", path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("::error", proc.stdout)
        self.assertNotIn("::warning", proc.stdout)
        self.assertIn("summary: 1 file(s), 0 error(s)", proc.stdout)

    def test_warning_annotation_and_fail_on(self):
        path = self.write("save.json", '{"version": 2, "version": 2}')
        proc = run_cli("check", "--format", "github", path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("::warning file=%s" % str(path).replace(":", "%3A"),
                      proc.stdout)
        proc = run_cli("check", "--format", "github",
                       "--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_annotation_escapes_path_and_hides_values(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("weird,name:save.json", save)
        schema = self.write_json("schema.json", SCHEMA)
        proc = run_cli("check", "--format", "github",
                       "--schema", schema, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn(secret, proc.stdout)
        self.assertIn("weird%2Cname%3Asave.json", proc.stdout)
        self.assertIn("(key player.hp)", proc.stdout)

    def test_github_format_only_for_check(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("triage", "--format", "github", path)
        self.assertEqual(proc.returncode, 2)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_annotation_escapes_control_and_bidi_characters(self):
        # Regression: ESC/bidi/U+2028/U+0085 in a key (and path)
        # reached CI logs raw; only CR/LF were percent-encoded.
        key = "\x1b[31mRED\u202eevil\u2028line\u0085next\nfake"
        path = self.write_json("\x1b[31m\u202esave.json", {key: 1})
        schema = self.write_json("schema.json", {
            "unknown_keys": "error", "known_keys": []})
        proc = run_cli("check", "--format", "github",
                       "--schema", schema, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        for raw in ("\x1b", "\u202e", "\u2028", "\u0085"):
            self.assertNotIn(raw, proc.stdout)
        self.assertIn("\\x1b[31mRED\\u202eevil\\u2028line\\x85next"
                      "%0Afake", proc.stdout)
        self.assertIn("file=", proc.stdout)
        self.assertIn("\\x1b[31m\\u202esave.json", proc.stdout)


class TestSarifFormat(DoctorTestCase):
    def check_sarif(self, *args):
        proc = run_cli("check", "--format", "sarif", *args)
        return proc, json.loads(proc.stdout)

    def run0(self, report):
        return report["runs"][0]

    def test_corrupted_json_rule_level_line(self):
        path = self.write("save.json", '{\n  "version": 2,\n  "coins": 15')
        proc, report = self.check_sarif(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(report["version"], "2.1.0")
        run = self.run0(report)
        self.assertEqual(run["tool"]["driver"]["name"], "godot-save-doctor")
        result = run["results"][0]
        self.assertEqual(result["level"], "error")
        self.assertTrue(result["ruleId"].startswith("GSD"))
        rule = run["tool"]["driver"]["rules"][result["ruleIndex"]]
        self.assertEqual(rule["id"], result["ruleId"])
        self.assertEqual(rule["defaultConfiguration"]["level"], "error")
        region = result["locations"][0]["physicalLocation"]["region"]
        self.assertGreaterEqual(region["startLine"], 1)
        self.assertEqual(run["properties"]["summary"]["errors"], 1)

    def test_clean_file_empty_results_and_rules(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc, report = self.check_sarif(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = self.run0(report)
        self.assertEqual(run["results"], [])
        self.assertEqual(run["tool"]["driver"]["rules"], [])

    def test_warning_level_and_fail_on(self):
        path = self.write("save.json", '{"version": 2, "version": 2}')
        proc, report = self.check_sarif(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.run0(report)["results"][0]["level"],
                         "warning")
        proc = run_cli("check", "--format", "sarif",
                       "--fail-on", "warning", path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)

    def test_schema_key_in_message_and_properties_no_values(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("save.json", save)
        schema = self.write_json("schema.json", SCHEMA)
        proc, report = self.check_sarif("--schema", schema, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn(secret, proc.stdout)
        hits = [r for r in self.run0(report)["results"]
                if r["properties"]["key"] == "player.hp"]
        self.assertTrue(hits)
        self.assertIn("(key player.hp)", hits[0]["message"]["text"])

    def test_same_code_one_rule_distinct_fingerprints(self):
        path = self.write_json("save.json", {"version": 2})
        schema = self.write_json("schema.json", {
            "fields": {"alpha": {"type": "integer"},
                       "beta": {"type": "integer"}}})
        proc, report = self.check_sarif("--schema", schema, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        run = self.run0(report)
        results = [r for r in run["results"] if r["ruleId"] == "GSD020"]
        self.assertEqual(len(results), 2)
        rules = [r for r in run["tool"]["driver"]["rules"]
                 if r["id"] == "GSD020"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(results[0]["ruleIndex"], results[1]["ruleIndex"])
        fps = [r["partialFingerprints"]["godotSaveDoctor/v1"]
               for r in results]
        self.assertNotEqual(fps[0], fps[1])

    def test_same_code_same_key_fingerprints_differ_by_sequence(self):
        path = self.write("settings.cfg",
                          "[s]\na=1\na=2\na=3\n")
        proc, report = self.check_sarif(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        results = [r for r in self.run0(report)["results"]
                   if r["ruleId"] == "GSD013"]
        self.assertEqual(len(results), 2)
        self.assertEqual({r["properties"]["key"] for r in results},
                         {"s.a"})
        fps = [r["partialFingerprints"]["godotSaveDoctor/v1"]
               for r in results]
        self.assertNotEqual(fps[0], fps[1])

    def test_line_less_finding_start_line_one(self):
        path = self.write_json("save.json", {"version": 2})
        schema = self.write_json("schema.json", {
            "fields": {"alpha": {"type": "integer"}}})
        proc, report = self.check_sarif("--schema", schema, path)
        result = self.run0(report)["results"][0]
        region = result["locations"][0]["physicalLocation"]["region"]
        self.assertEqual(region["startLine"], 1)
        self.assertNotIn("startColumn", region)

    def test_uri_percent_encoded(self):
        path = self.write("my save,\ud55c\uad6d.json", '{"version": 2,')
        proc, report = self.check_sarif(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        uri = (self.run0(report)["results"][0]["locations"][0]
               ["physicalLocation"]["artifactLocation"]["uri"])
        self.assertIn("%20", uri)
        self.assertIn("%2C", uri)
        self.assertNotIn(" ", uri)
        self.assertNotIn(",", uri)

    def test_absolute_path_under_cwd_becomes_relative(self):
        path = self.write("save.json", '{"version": 2,')
        proc = subprocess.run(
            [sys.executable, str(CLI), "check", "--format", "sarif",
             str(path)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            cwd=str(self.dir))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        uri = (self.run0(report)["results"][0]["locations"][0]
               ["physicalLocation"]["artifactLocation"]["uri"])
        self.assertEqual(uri, "save.json")
        self.assertEqual(
            self.run0(report)["properties"]["summary"]["files"], 1)

    def test_sarif_format_only_for_check(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("triage", "--format", "sarif", path)
        self.assertEqual(proc.returncode, 2)
        rules = self.write_json("rules.json", {"operations": []})
        proc = run_cli("migrate", "--format", "sarif",
                       "--rules", rules, path)
        self.assertEqual(proc.returncode, 2)

    def test_completion_offers_sarif_for_check_only(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("sarif", proc.stdout, shell)
        proc = run_cli("completion", "fish")
        self.assertEqual(proc.stdout.count("sarif"), 1)

    def test_multiple_files_order_and_rule_dedup(self):
        first = self.write("a.json", '{"version": 2,')
        second = self.write("b.json", '{"version": 2, "version": 2}')
        third = self.write("c.json", '{"version": 2,')
        proc, report = self.check_sarif(first, second, third)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        run = self.run0(report)
        uris = [r["locations"][0]["physicalLocation"]
                ["artifactLocation"]["uri"] for r in run["results"]]
        self.assertTrue(uris[0].endswith("a.json"), uris)
        self.assertTrue(uris[-1].endswith("c.json"), uris)
        ids = [r["id"] for r in run["tool"]["driver"]["rules"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(run["properties"]["summary"]["files"], 3)


class TestCompletion(DoctorTestCase):
    def test_bash_completion(self):
        proc = run_cli("completion", "bash")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("complete -o default -F _godot_save_doctor "
                      "godot-save-doctor", proc.stdout)
        for word in ("check", "migrate", "triage", "init-schema",
                     "init-rules", "completion", "--fail-on",
                     "text json github sarif html"):
            self.assertIn(word, proc.stdout)

    def test_zsh_completion(self):
        proc = run_cli("completion", "zsh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith("#compdef "
                                               "godot-save-doctor"))
        self.assertIn("_godot_save_doctor", proc.stdout)
        self.assertIn("text json github sarif html", proc.stdout)

    def test_fish_completion(self):
        proc = run_cli("completion", "fish")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("complete -c godot-save-doctor", proc.stdout)
        self.assertIn("__fish_seen_subcommand_from check", proc.stdout)
        self.assertIn("-a 'text json github sarif html'", proc.stdout)

    def test_unknown_shell_is_usage_error(self):
        proc = run_cli("completion", "tcsh")
        self.assertEqual(proc.returncode, 2)

    def test_missing_shell_is_usage_error(self):
        proc = run_cli("completion")
        self.assertEqual(proc.returncode, 2)

    def bash_complete(self, words, cword, cwd=None):
        if os.name == "nt":
            self.skipTest("bash on Windows may be the WSL launcher")
        proc = run_cli("completion", "bash")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        script = self.write("completion.bash", proc.stdout)
        driver = (
            'source "$1"; shift; COMP_CWORD="$1"; shift; '
            'COMP_WORDS=("$@"); _godot_save_doctor; '
            'printf "%s\\n" "${COMPREPLY[@]}"')
        try:
            done = subprocess.run(
                ["bash", "-c", driver, "bash", str(script),
                 str(cword)] + words,
                capture_output=True, text=True, encoding="utf-8",
                cwd=cwd, timeout=30)
        except FileNotFoundError:
            self.skipTest("bash not available")
        self.assertEqual(done.returncode, 0, done.stderr)
        return [line for line in done.stdout.splitlines() if line]

    def test_bash_completion_equals_form_choices(self):
        # COMP_WORDBREAKS splits --format=json at the = sign.
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "check", "--format", "=", "js"],
                4),
            ["json"])
        # One-word equals form (COMP_WORDBREAKS without =).
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "check", "--format=js"], 2),
            ["--format=json"])
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "triage", "--format=ht"], 2),
            ["--format=html"])
        # migrate has no html format, in either form.
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "migrate", "--format=ht"], 2),
            [])
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "check", "--checksum=o"], 2),
            ["--checksum=off"])

    def test_bash_completion_equals_form_paths_and_numbers(self):
        self.write("alpha.json", "{}")
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "check", "--schema=al"], 2,
                cwd=self.dir),
            ["--schema=alpha.json"])
        # Numeric/pattern values get no candidates, and the script
        # suppresses the -o default file-name fallback for them.
        self.assertEqual(
            self.bash_complete(
                ["godot-save-doctor", "check", "--max-file-mb", ""],
                3),
            [])
        proc = run_cli("completion", "bash")
        self.assertIn("compopt +o default", proc.stdout)
        for option in ("--max-file-mb", "--exclude", "--top",
                       "--ignore", "--watch-interval"):
            self.assertIn(option, proc.stdout)

    def test_zsh_completion_equals_form_and_value_kinds(self):
        proc = run_cli("completion", "zsh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--format=*)", proc.stdout)
        self.assertIn("--format=json", proc.stdout)
        self.assertIn("--checksum=off", proc.stdout)
        self.assertIn('IPREFIX="${words[CURRENT]%%=*}="', proc.stdout)
        # Numeric/pattern options return without offering _files.
        self.assertIn("--max-file-mb=*|--exclude=*", proc.stdout)
        self.assertIn("--max-file-mb|--exclude|", proc.stdout)

    def test_zsh_completion_source_does_not_run(self):
        proc = run_cli("completion", "zsh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # Guarded: runs only when autoloaded, registers otherwise.
        self.assertIn("*:loadautofunc", proc.stdout)
        self.assertIn(
            "compdef _godot_save_doctor godot-save-doctor",
            proc.stdout)
        self.assertNotIn('\n_godot_save_doctor "$@"', proc.stdout)
        script = self.write("_godot-save-doctor", proc.stdout)
        try:
            done = subprocess.run(
                ["zsh", "-f", "-c",
                 'source "$1"; echo sourced=$?', "zsh", str(script)],
                capture_output=True, text=True, encoding="utf-8", timeout=30)
        except FileNotFoundError:
            self.skipTest("zsh not available")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("sourced=0", done.stdout)
        self.assertEqual(done.stderr, "")
        # Sourced after compinit, it registers for completion.
        dump = Path(self.dir) / "zcompdump"
        done = subprocess.run(
            ["zsh", "-f", "-c",
             'autoload -Uz compinit; '
             'compinit -u -C -d "$2"; source "$1"; '
             'print "comps=${_comps[godot-save-doctor]}"',
             "zsh", str(script), str(dump)],
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("comps=_godot_save_doctor", done.stdout)


class TestChecksum(DoctorTestCase):
    def sidecar(self, path, algo="sha256", digest=None, style="coreutils"):
        if digest is None:
            digest = hashlib.new(algo, path.read_bytes()).hexdigest()
        if style == "coreutils":
            content = "%s  %s\n" % (digest, path.name)
        elif style == "binary":
            content = "%s *%s\n" % (digest, path.name)
        else:
            content = digest + "\n"
        return self.write(path.name + "." + algo, content), digest

    def test_matching_sha256_passes_and_reports_status(self):
        path = self.write_json("save.json", VALID_SAVE)
        _, digest = self.sidecar(path)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        checksum = report["files"][0]["checksum"]
        self.assertEqual(checksum["status"], "match")
        self.assertEqual(checksum["sidecars"][0]["algorithm"], "sha256")
        self.assertNotIn(digest, proc.stdout)

    def test_bare_and_binary_marker_sidecars_match(self):
        for style in ("bare", "binary"):
            path = self.write_json("save_%s.json" % style, VALID_SAVE)
            self.sidecar(path, style=style)
            proc, report = self.check_json(path)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(report["files"][0]["checksum"]["status"],
                             "match")

    def test_mismatch_is_gsd035_error_without_digest(self):
        path = self.write_json("save.json", VALID_SAVE)
        wrong = "0" * 64
        self.sidecar(path, digest=wrong)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        findings = self.findings(report)
        self.assertEqual([f["code"] for f in findings], ["GSD035"])
        self.assertEqual(findings[0]["severity"], "error")
        self.assertIn("stale", findings[0]["message"])
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "mismatch")
        self.assertNotIn(wrong, proc.stdout)
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertNotIn(actual, proc.stdout)

    def test_absent_sidecar_is_not_a_finding(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])
        self.assertEqual(report["files"][0]["checksum"],
                         {"status": "absent", "sidecars": []})

    def test_extension_replaced_sidecar_is_ignored(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.write("save.sha256", "0" * 64 + "  save.json\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "absent")

    def test_backup_uses_only_its_own_sidecar(self):
        backup = self.write_json("save.json.bak", VALID_SAVE)
        # The main save's sidecar must not be applied to the backup.
        self.write("save.json.sha256", "0" * 64 + "  save.json\n")
        proc, report = self.check_json(backup)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "absent")
        self.sidecar(backup, digest="0" * 64)
        proc, report = self.check_json(backup)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual([f["code"] for f in self.findings(report)],
                         ["GSD035"])

    def test_malformed_sidecar_is_gsd036_warning(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.write("save.json.sha256", "not a checksum\n")
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        findings = self.findings(report)
        self.assertEqual([f["code"] for f in findings], ["GSD036"])
        self.assertEqual(findings[0]["severity"], "warning")
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "malformed")

    def test_oversized_sidecar_is_gsd037_warning(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.write("save.json.sha256", "a" * (64 * 1024 + 1))
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([f["code"] for f in self.findings(report)],
                         ["GSD037"])
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "unreadable")

    def test_both_sidecars_are_verified(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.sidecar(path, "sha256")
        self.sidecar(path, "md5", digest="0" * 32)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 1)
        checksum = report["files"][0]["checksum"]
        self.assertEqual(checksum["status"], "mismatch")
        self.assertEqual(
            [(s["algorithm"], s["status"]) for s in checksum["sidecars"]],
            [("sha256", "match"), ("md5", "mismatch")])

    def test_checksum_off_skips_sidecars(self):
        path = self.write_json("save.json", VALID_SAVE)
        self.sidecar(path, digest="0" * 64)
        proc, report = self.check_json("--checksum", "off", path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.findings(report), [])
        self.assertEqual(report["files"][0]["checksum"]["status"], "off")

    def test_bom_bytes_are_hashed_as_on_disk(self):
        raw = b"\xef\xbb\xbf" + json.dumps(VALID_SAVE).encode("utf-8")
        path = self.write("save.json", raw)
        self.sidecar(path)
        proc, report = self.check_json(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "match")
        self.assertEqual([f["code"] for f in self.findings(report)],
                         ["GSD004"])

    def test_triage_mismatch_blocks_viable_and_loses_ties(self):
        good = self.write_json("good.json", VALID_SAVE)
        self.sidecar(good)
        stale = self.write_json("stale.json", VALID_SAVE)
        self.sidecar(stale, digest="0" * 64)
        now = time.time()
        # Same score and mtime: checksum status breaks the tie, and the
        # mismatching candidate cannot be viable despite its score.
        os.utime(good, (now, now))
        os.utime(stale, (now, now))
        proc = run_cli("triage", "--format", "json", stale, good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        candidates = json.loads(proc.stdout)["candidates"]
        self.assertEqual(candidates[0]["path"], str(good))
        self.assertEqual(candidates[0]["verdict"], "viable")
        self.assertEqual(candidates[1]["verdict"], "questionable")
        self.assertEqual(candidates[1]["checksum"]["status"],
                         "mismatch")
        self.assertIn("checksum mismatch with sidecar (+0)",
                      candidates[1]["reasons"])

    def test_migrate_shows_mismatch_but_writes_no_sidecar(self):
        source = self.write_json("save.json", V1_SAVE)
        self.sidecar(source, digest="0" * 64)
        rules = self.write_json("rules.json", RULES)
        out = self.dir / "save_v2.json"
        proc = run_cli("migrate", source, "--rules", rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("GSD035", proc.stdout)
        self.assertTrue(out.exists())
        self.assertFalse((self.dir / "save_v2.json.sha256").exists())
        self.assertFalse((self.dir / "save_v2.json.md5").exists())

    def test_example_sidecar_matches(self):
        proc, report = self.check_json(EXAMPLE / "save_v2.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["files"][0]["checksum"]["status"],
                         "match")


class TestHtmlFormat(DoctorTestCase):
    def check_html(self, *args):
        return run_cli("check", "--format", "html", *args)

    def triage_html(self, *args):
        return run_cli("triage", "--format", "html", *args)

    def test_clean_check_report_shell(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc = self.check_html(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(proc.stdout.startswith("<!DOCTYPE html>"))
        self.assertIn('name="viewport"', proc.stdout)
        self.assertIn("Content-Security-Policy", proc.stdout)
        self.assertIn("default-src 'none'", proc.stdout)
        self.assertIn("No findings.", proc.stdout)
        self.assertIn("godot-save-doctor check report", proc.stdout)

    def test_corrupted_check_shows_finding_and_summary(self):
        path = self.write("save.json", '{\n  "version": 2,\n  "coins": 15')
        proc = self.check_html(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("GSD007", proc.stdout)
        self.assertIn('data-label="Line"', proc.stdout)
        proc = run_cli("check", "--format", "html",
                       "--fail-on", "never", path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("GSD007", proc.stdout)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_xss_in_filename_and_key_is_escaped(self):
        path = self.write_json("<script>alert(1)</script>.json",
                               {"version": 2})
        schema = self.write_json("schema.json", {
            "fields": {"<script>key</script>": {"type": "integer"}}})
        proc = self.check_html("--schema", schema, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("<script>alert", proc.stdout)
        self.assertNotIn("<script>key", proc.stdout)
        self.assertIn("&lt;script&gt;", proc.stdout)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_control_and_bidi_characters_are_visible_escapes(self):
        # Regression: ESC/bidi/U+2028/U+0085 in a key or filename
        # were emitted raw into HTML, where a bidi override can
        # visually disguise report text.
        key = "\x1b[31mRED\u202eevil\u2028line\u0085next"
        path = self.write_json("\x1b[31m\u202esave.json", {key: 1})
        schema = self.write_json("schema.json", {
            "unknown_keys": "error", "known_keys": []})
        for proc in (self.check_html("--schema", schema, path),
                     self.triage_html("--schema", schema, path),
                     run_cli("report", "--format", "html",
                             "--schema", schema, path)):
            for raw in ("\x1b", "\u202e", "\u2028", "\u0085"):
                self.assertNotIn(raw, proc.stdout)
            self.assertIn("\\x1b[31mRED\\u202eevil\\u2028line\\x85next",
                          proc.stdout)
            self.assertIn("\\x1b[31m\\u202esave.json", proc.stdout)

    def test_values_never_printed_check_and_triage(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("save.json", save)
        schema = self.write_json("schema.json", SCHEMA)
        proc = self.check_html("--schema", schema, path)
        self.assertNotIn(secret, proc.stdout)
        self.assertIn("player.hp", proc.stdout)
        proc = self.triage_html("--schema", schema, path)
        self.assertNotIn(secret, proc.stdout)
        self.assertIn("player.hp", proc.stdout)

    def test_no_external_resources_or_scripts(self):
        path = self.write_json("save.json", VALID_SAVE)
        for proc in (self.check_html(path), self.triage_html(path)):
            self.assertNotIn("http://", proc.stdout)
            self.assertNotIn("https://", proc.stdout)
            self.assertNotIn("<script", proc.stdout)
            self.assertNotIn("<link", proc.stdout)
            self.assertNotIn("src=", proc.stdout)
            self.assertNotIn("@import", proc.stdout)
            self.assertNotIn("url(", proc.stdout)

    def test_dark_print_mobile_css_present(self):
        path = self.write_json("save.json", VALID_SAVE)
        proc = self.check_html(path)
        self.assertIn("prefers-color-scheme:dark", proc.stdout)
        self.assertIn("@media print", proc.stdout)
        self.assertIn("overflow-wrap:anywhere", proc.stdout)
        self.assertIn("@media (max-width:40rem)", proc.stdout)
        self.assertIn("attr(data-label)", proc.stdout)
        self.assertIn("color-scheme:light dark", proc.stdout)

    def test_triage_recommended_candidate(self):
        good = self.write_json("save.json", VALID_SAVE)
        bad = self.write("save.json.bak", '{"version": 2,')
        proc = self.triage_html(good, bad)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Recommended candidate:", proc.stdout)
        self.assertIn("viable", proc.stdout)
        self.assertIn("triage does not modify or restore files",
                      proc.stdout)
        self.assertIn("#1", proc.stdout)
        self.assertIn("score:", proc.stdout)

    def test_triage_no_usable_candidate(self):
        bad = self.write("save.json", '{"version": 2,')
        proc = self.triage_html(bad)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("No usable recovery candidate found", proc.stdout)
        self.assertIn("unusable", proc.stdout)

    def test_checksum_status_shown_digest_hidden(self):
        path = self.write_json("save.json", VALID_SAVE)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.write("save.json.sha256", "%s  save.json\n" % digest)
        proc = self.check_html(path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("checksum: match", proc.stdout)
        self.assertIn("save.json.sha256", proc.stdout)
        self.assertNotIn(digest, proc.stdout)
        self.write("save.json.sha256", "%s  save.json\n" % ("0" * 64))
        proc = self.check_html(path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("checksum: mismatch", proc.stdout)
        self.assertNotIn("0" * 64, proc.stdout)

    def test_migrate_html_is_usage_error(self):
        path = self.write_json("save.json", V1_SAVE)
        rules = self.write_json("rules.json", RULES)
        proc = run_cli("migrate", "--format", "html",
                       "--rules", rules, path)
        self.assertEqual(proc.returncode, 2)

    def test_completion_offers_html_for_check_and_triage(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("text json github sarif html", proc.stdout,
                          shell)
            self.assertIn("text json html", proc.stdout, shell)
        proc = run_cli("completion", "fish")
        # check + triage lines carry html; the migrate line must not.
        migrate_lines = [line for line in proc.stdout.splitlines()
                         if "__fish_seen_subcommand_from migrate' -l format"
                         in line]
        self.assertEqual(len(migrate_lines), 1)
        for line in migrate_lines:
            self.assertNotIn("html", line)

    def test_deterministic_output(self):
        path = self.write("save.json", '{"version": 2,')
        first = self.check_html(path)
        second = self.check_html(path)
        self.assertEqual(first.stdout, second.stdout)
        first = self.triage_html(path)
        second = self.triage_html(path)
        self.assertEqual(first.stdout, second.stdout)

    def test_multiple_files_order_and_long_korean_path(self):
        first = self.write("a.json", '{"version": 2,')
        second = self.write_json(
            "긴-한국어-경로-세이브-파일-이름이-아주-긴-경우.json",
            VALID_SAVE)
        proc = self.check_html(first, second)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertLess(proc.stdout.index("a.json"),
                        proc.stdout.index("긴-한국어"))
        self.assertIn("No findings.", proc.stdout)


class TestBaseline(DoctorTestCase):
    SECRET = "SECRET-TOKEN-9f27-do-not-print"

    def run_cwd(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8",
            timeout=60, cwd=self.dir)

    def bad_save(self, name="save.json", hp=-1):
        save = json.loads(json.dumps(VALID_SAVE))
        save["player"]["hp"] = hp
        save["player"]["name"] = self.SECRET
        return self.write_json(name, save)

    def schema_file(self, unknown="warn"):
        schema = json.loads(json.dumps(SCHEMA))
        schema["unknown_keys"] = unknown
        return self.write_json("schema.json", schema)

    def write_baseline(self, save, schema, name="base.json"):
        base = self.dir / name
        proc = run_cli("check", save, "--schema", schema,
                       "--write-baseline", base)
        return proc, base

    def test_roundtrip_suppresses_and_write_exit_is_active(self):
        save, schema = self.bad_save(), self.schema_file()
        proc, base = self.write_baseline(save, schema)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("note: wrote", proc.stderr)
        data = json.loads(base.read_text(encoding="utf-8"))
        self.assertEqual(data["tool"], "godot-save-doctor")
        self.assertEqual(data["findings"], [{
            "path": save.as_posix(), "code": "GSD022", "key": "player.hp",
            "severity": "error"}])
        self.assertNotIn(self.SECRET, base.read_text(encoding="utf-8"))
        proc, report = self.check_json(
            save, "--schema", schema, "--baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["suppressed"], 1)
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertEqual(self.findings(report), [])
        self.assertEqual(report["files"][0]["suppressed"][0]["code"],
                         "GSD022")
        self.assertNotIn(self.SECRET, proc.stdout)

    def test_new_finding_stays_active(self):
        save, schema = self.bad_save(), self.schema_file()
        _proc, base = self.write_baseline(save, schema)
        save = self.bad_save(hp=-2)
        data = json.loads(save.read_text(encoding="utf-8"))
        data["coins"] = -5
        save.write_text(json.dumps(data), encoding="utf-8")
        proc, report = self.check_json(
            save, "--schema", schema, "--baseline", base)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual([f["key"] for f in self.findings(report)],
                         ["coins"])
        self.assertEqual(report["summary"]["suppressed"], 1)

    def test_line_move_still_suppressed(self):
        save = self.write("dup.json", '{"a": 1, "a": 2}')
        base = self.dir / "base.json"
        proc = run_cli("check", save, "--write-baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        save.write_text('\n\n\n{"a": 1, "a": 2}', encoding="utf-8")
        proc = run_cli("check", save, "--baseline", base,
                       "--fail-on", "warning")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("1 suppressed (baseline)", proc.stdout)

    def test_multiset_one_entry_suppresses_one(self):
        save = self.write("dup.cfg", "[s]\nx=1\nx=2\nx=3\n")
        base = self.write_json("base.json", {
            "tool": "godot-save-doctor", "version": "0.1.0",
            "findings": [{"path": save.as_posix(), "code": "GSD013",
                          "key": "s.x", "severity": "warning"}]})
        proc, report = self.check_json(save, "--baseline", base)
        self.assertEqual(len(self.findings(report)), 1)
        self.assertEqual(report["summary"]["suppressed"], 1)
        self.assertEqual(report["summary"]["warnings"], 1)

    def test_severity_escalation_reappears_not_stale(self):
        save = self.write_json("save.json", dict(VALID_SAVE, extra=1))
        base = self.dir / "base.json"
        proc = run_cli("check", save, "--schema", self.schema_file("warn"),
                       "--write-baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc, report = self.check_json(
            save, "--schema", self.schema_file("error"),
            "--baseline", base)
        self.assertEqual(proc.returncode, 1)
        codes = [f["code"] for f in self.findings(report)]
        self.assertIn("GSD024", codes)
        self.assertNotIn("GSD038", codes)
        self.assertEqual(report["summary"]["suppressed"], 0)

    def test_stale_entry_gsd038_and_regeneration_excludes_it(self):
        save, schema = self.bad_save(), self.schema_file()
        _proc, base = self.write_baseline(save, schema)
        good = self.write_json("save.json", VALID_SAVE)
        proc, report = self.check_json(
            good, "--schema", schema, "--baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["infos"], 1)
        self.assertEqual(report["summary"]["files"], 1)
        stale = [f for entry in report["files"]
                 for f in entry["findings"] if f["code"] == "GSD038"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["severity"], "info")
        proc = run_cli("check", good, "--schema", schema,
                       "--baseline", base, "--write-baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("note: overwrote", proc.stderr)
        data = json.loads(base.read_text(encoding="utf-8"))
        self.assertEqual(data["findings"], [])

    def test_invalid_baseline_is_usage_error(self):
        save = self.write_json("save.json", VALID_SAVE)
        cases = [
            self.dir / "missing.json",
            self.write("bad.json", "{not json"),
            self.write_json("tool.json", {
                "tool": "other", "version": "0.1.0", "findings": []}),
            self.write_json("sev.json", {
                "tool": "godot-save-doctor", "version": "0.1.0",
                "findings": [{"path": "x", "code": "GSD001", "key": "",
                              "severity": "fatal"}]}),
            self.write_json("extra.json", {
                "tool": "godot-save-doctor", "version": "0.1.0",
                "findings": [], "surprise": True}),
            self.write_json("shape.json", {
                "tool": "godot-save-doctor", "version": "0.1.0",
                "findings": [{"path": "x", "code": "GSD001"}]}),
        ]
        for base in cases:
            proc = run_cli("check", save, "--baseline", base)
            self.assertEqual(proc.returncode, 2, (base, proc.stdout))

    def test_write_baseline_refuses_foreign_file(self):
        save, schema = self.bad_save(), self.schema_file()
        for content in ("notes", "[]", '{"tool": "other", "findings": []}',
                        '{"tool": "godot-save-doctor", "files": []}'):
            with self.subTest(content=content):
                other = self.write("other.json", content)
                before = other.read_bytes()
                proc, _ = self.write_baseline(save, schema, other.name)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("--force", proc.stderr)
                self.assertEqual(other.read_bytes(), before)
                proc = run_cli("check", save, "--schema", schema,
                               "--write-baseline", other, "--force")
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertTrue(json.loads(other.read_text(
                    encoding="utf-8"))["findings"])

    def test_write_baseline_regenerates_own_and_empty_file(self):
        save, schema = self.bad_save(), self.schema_file()
        base = self.write("base.json", "")
        for _ in range(2):
            proc, _ = self.write_baseline(save, schema)
            self.assertEqual(proc.returncode, 1, proc.stderr)
        data = json.loads(base.read_text(encoding="utf-8"))
        data["version"] = "0.1.0"
        base.write_text(json.dumps(data), encoding="utf-8")
        proc, _ = self.write_baseline(save, schema)
        self.assertEqual(proc.returncode, 1, proc.stderr)

    def test_force_never_overwrites_an_input(self):
        save, schema = self.bad_save(), self.schema_file()
        before = save.read_bytes()
        proc = run_cli("check", save, "--schema", schema,
                       "--write-baseline", save, "--force")
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertEqual(save.read_bytes(), before)

    def test_write_baseline_refuses_input_schema_and_hardlink(self):
        save, schema = self.bad_save(), self.schema_file()
        before = save.read_bytes()
        for target in (save, schema):
            proc = run_cli("check", save, "--schema", schema,
                           "--write-baseline", target)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        link = self.dir / "link.json"
        os.link(save, link)
        proc = run_cli("check", save, "--schema", schema,
                       "--write-baseline", link)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(save.read_bytes(), before)

    def test_absolute_invocation_matches_relative_baseline(self):
        save, schema = self.bad_save(), self.schema_file()
        proc = self.run_cwd("check", "save.json", "--schema",
                            "schema.json", "--write-baseline", "base.json")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        data = json.loads((self.dir / "base.json").read_text(
            encoding="utf-8"))
        self.assertEqual(data["findings"][0]["path"], "save.json")
        proc = self.run_cwd("check", save, "--schema", schema,
                            "--baseline", "base.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("1 suppressed (baseline)", proc.stdout)

    def test_all_formats_show_suppressed_count(self):
        save, schema = self.bad_save(), self.schema_file()
        _proc, base = self.write_baseline(save, schema)
        proc = run_cli("check", save, "--schema", schema,
                       "--baseline", base, "--format", "github")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("::error", proc.stdout)
        self.assertIn("1 suppressed (baseline)", proc.stdout)
        proc = run_cli("check", save, "--schema", schema,
                       "--baseline", base, "--format", "html")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("suppressed (baseline)", proc.stdout)
        self.assertIn('<details class="suppressed">', proc.stdout)
        self.assertIn("details.suppressed:not([open])", proc.stdout)
        self.assertNotIn(self.SECRET, proc.stdout)
        proc = run_cli("check", save, "--schema", schema,
                       "--baseline", base, "--format", "sarif")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = json.loads(proc.stdout)["runs"][0]
        self.assertEqual(run["properties"]["summary"]["suppressed"], 1)
        self.assertEqual(run["results"][0]["suppressions"], [{
            "kind": "external", "status": "accepted",
            "justification":
                "Suppressed by the godot-save-doctor baseline."}])
        self.assertNotIn(self.SECRET, proc.stdout)

    def test_sarif_fingerprint_stable_with_baseline(self):
        save, schema = self.bad_save(), self.schema_file()
        _proc, base = self.write_baseline(save, schema)
        prints = []
        for extra in ([], ["--baseline", base]):
            proc = run_cli("check", save, "--schema", schema,
                           "--format", "sarif", *extra)
            result = json.loads(proc.stdout)["runs"][0]["results"][0]
            prints.append(
                result["partialFingerprints"]["godotSaveDoctor/v1"])
        self.assertEqual(prints[0], prints[1])

    def test_checksum_mismatch_baseline_hides_digest(self):
        save = self.write_json("save.json", VALID_SAVE)
        digest = "0" * 64
        self.write("save.json.sha256", "%s  save.json\n" % digest)
        base = self.dir / "base.json"
        proc = run_cli("check", save, "--write-baseline", base)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn(digest, base.read_text(encoding="utf-8"))
        proc = run_cli("check", save, "--baseline", base)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn(digest, proc.stdout)
        self.assertIn("1 suppressed (baseline)", proc.stdout)

    def test_completion_check_only_and_other_commands_reject(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(
                "--baseline" in proc.stdout
                or "-l baseline" in proc.stdout, shell)
            self.assertTrue(
                "--write-baseline" in proc.stdout
                or "-l write-baseline" in proc.stdout, shell)
        proc = run_cli("completion", "fish")
        for command in ("migrate", "triage"):
            lines = [line for line in proc.stdout.splitlines()
                     if "__fish_seen_subcommand_from %s'" % command in line
                     and "baseline" in line]
            self.assertEqual(lines, [], command)
        save = self.write_json("save.json", VALID_SAVE)
        rules = self.write_json("rules.json", RULES)
        base = self.dir / "base.json"
        self.assertEqual(run_cli(
            "triage", save, "--baseline", base).returncode, 2)
        self.assertEqual(run_cli(
            "migrate", save, "--rules", rules,
            "--baseline", base).returncode, 2)

    def test_unused_baseline_regression_shape(self):
        save, schema = self.bad_save(), self.schema_file()
        proc, report = self.check_json(save, "--schema", schema)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["summary"]["suppressed"], 0)
        self.assertEqual(report["files"][0]["suppressed"], [])
        proc = run_cli("check", save, "--schema", schema)
        self.assertNotIn("suppressed", proc.stdout)
        proc = run_cli("check", save, "--schema", schema,
                       "--format", "github")
        self.assertNotIn("suppressed", proc.stdout)

class TestConfig(DoctorTestCase):
    def config(self, obj, name="cfg/doctor.json"):
        return self.write_json(name, obj)

    def test_config_applies_and_relative_schema(self):
        self.write_json("cfg/schema.json", SCHEMA)
        save = self.write_json("save.json", VALID_SAVE)
        cfg = self.config({"schema": "schema.json", "format": "json",
                           "fail_on": "warning"})
        proc = run_cli("check", "--config", cfg, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["command"], "check")

    def test_cli_wins_over_config(self):
        save = self.write("save.json", "{broken")
        cfg = self.config({"format": "json", "fail_on": "never"})
        proc = run_cli("check", "--config", cfg, "--format", "text",
                       "--fail-on", "error", save)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PROBLEMS", proc.stdout)

    def test_unknown_and_wrong_command_keys_rejected(self):
        save = self.write_json("save.json", VALID_SAVE)
        for obj, cmd in (({"nope": 1}, "check"),
                         ({"fail_on": "never"}, "triage"),
                         ({"baseline": "b.json"}, "migrate"),
                         ({"output": "x.json"}, "migrate"),
                         ({"write_baseline": "b.json"}, "check")):
            cfg = self.config(obj)
            proc = run_cli(cmd, "--config", cfg, save)
            self.assertEqual(proc.returncode, 2, (obj, proc.stdout))
            self.assertIn("not valid for", proc.stderr)

    def test_type_errors_rejected(self):
        save = self.write_json("save.json", VALID_SAVE)
        for obj in ({"format": "yaml"}, {"max_file_mb": "16"},
                    {"max_file_mb": True}, {"max_file_mb": 0},
                    {"max_file_mb": -1}, {"schema": 3},
                    {"checksum": "sha256"}, {"input_format": "xml"}):
            cfg = self.config(obj)
            proc = run_cli("check", "--config", cfg, save)
            self.assertEqual(proc.returncode, 2, (obj, proc.stdout))
        for raw in ("[1, 2]", "{broken"):
            cfg = self.write("cfg/doctor.json", raw)
            proc = run_cli("check", "--config", cfg, save)
            self.assertEqual(proc.returncode, 2, raw)
        proc = run_cli("check", "--config", self.dir / "missing.json",
                       save)
        self.assertEqual(proc.returncode, 2)

    def test_migrate_rules_from_config_relative(self):
        self.write_json("cfg/rules.json", RULES)
        save = self.write_json("save.json", V1_SAVE)
        cfg = self.config({"rules": "rules.json", "format": "json"})
        proc = run_cli("migrate", "--config", cfg, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["preview"])
        proc = run_cli("migrate", save)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--rules is required", proc.stderr)

    def test_triage_and_checksum_from_config(self):
        save = self.write_json("save.json", VALID_SAVE)
        self.write("save.json.sha256", "0" * 64 + "  save.json\n")
        cfg = self.config({"checksum": "off"})
        proc = run_cli("triage", "--config", cfg, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("viable", proc.stdout)
        cfg = self.config({"checksum": "auto"})
        proc = run_cli("check", "--config", cfg, save)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD035", proc.stdout)

    def test_baseline_from_config_relative(self):
        save = self.write("save.json", "{broken")
        base = self.dir / "cfg" / "base.json"
        base.parent.mkdir(parents=True, exist_ok=True)
        proc = run_cli("check", save, "--write-baseline", base)
        self.assertEqual(proc.returncode, 1)
        cfg = self.config({"baseline": "base.json"})
        proc = run_cli("check", "--config", cfg, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("1 suppressed (baseline)", proc.stdout)

    def test_init_config_stdout_file_and_no_overwrite(self):
        proc = run_cli("init-config")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        template = json.loads(proc.stdout)
        self.assertEqual(template["checksum"], "auto")
        out = self.dir / "doctor.json"
        proc = run_cli("init-config", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        save = self.write_json("save.json", VALID_SAVE)
        for cmd in ("check", "triage"):
            proc = run_cli(cmd, "--config", out, save)
            self.assertEqual(proc.returncode, 0,
                             cmd + proc.stdout + proc.stderr)
        proc = run_cli("init-config", out)
        self.assertEqual(proc.returncode, 2)

    def test_config_value_not_printed(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("save.json", save)
        self.write_json("cfg/schema.json", SCHEMA)
        cfg = self.config({"schema": "schema.json", "format": "json"})
        proc = run_cli("check", "--config", cfg, path)
        self.assertNotIn(secret, proc.stdout + proc.stderr)

    def test_completion_includes_config(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("init-config", proc.stdout, shell)
            self.assertIn("config", proc.stdout, shell)



    def test_project_root_from_config_relative(self):
        # project_root in config resolves relative to the config file.
        (self.dir / "proj" / "scripts").mkdir(parents=True)
        path = self.write("player.tres", VALID_TRES)
        cfg = self.config({"project_root": "../proj",
                           "fail_on": "warning"})
        proc = run_cli("check", "--config", cfg, path)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("GSD018", proc.stdout)
        self.write("proj/scripts/player_save.gd", "extends Resource\n")
        proc = run_cli("check", "--config", cfg, path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_diff_input_formats_from_config(self):
        old = self.write("old.dat", '{"hp": 80}')
        new = self.write("new.dat", "[player]\nhp=80\n")
        cfg = self.config({"input_format_old": "json",
                           "input_format_new": "config"})
        proc = run_cli("diff", "--config", cfg, old, new)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("[json]", proc.stdout)
        self.assertIn("[config]", proc.stdout)
        self.assertIn("player (object, 1 key)", proc.stdout)

    def test_diff_stat_from_config(self):
        old = self.write_json("old.json", {"hp": 1})
        new = self.write_json("new.json", {"hp": 2, "mp": 3})
        cfg = self.config({"stat": True})
        proc = run_cli("diff", "--config", cfg, old, new)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(
            proc.stdout.strip(),
            "summary: 1 added, 0 removed, 1 changed, "
            "0 type-changed, 0 unchanged")
        proc = run_cli("diff", old, new)
        self.assertIn("~ hp", proc.stdout)

    def test_diff_strict_number_types_from_config(self):
        old = self.write("old.json", '{"hp": 1}')
        new = self.write("new.json", '{"hp": 1.0}')
        proc = run_cli("diff", old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = self.config({"strict_number_types": True})
        proc = run_cli("diff", "--config", cfg, old, new)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("! hp (integer -> number)", proc.stdout)
        self.assertIn("1 type-changed", proc.stdout)

class TestDirectoryScan(DoctorTestCase):
    def paths(self, report):
        return [item["path"] for item in report["files"]]

    def names(self, report):
        return [Path(p).name for p in self.paths(report)]

    def test_recursive_discovery_and_summary(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write_json("saves/slots/a.JSON", VALID_SAVE)
        self.write("saves/slots/settings.Cfg", VALID_CFG)
        self.write("saves/deep/player.TRES", VALID_TRES)
        self.write_json("saves/save.json.bak", VALID_SAVE)
        self.write("saves/save.cfg.old", VALID_CFG)
        self.write_json("saves/save.json.corrupt.bak", VALID_SAVE)
        self.write_json("saves/save.json.bak.tmp", VALID_SAVE)
        proc, report = self.check_json(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["files"], 8)
        self.assertEqual(report["summary"]["directories_scanned"], 1)
        self.assertEqual(report["summary"]["discovered_files"], 8)
        self.assertEqual(report["summary"]["skipped_symlinks"], 0)
        # Deterministic order: relative-path components, case-folded.
        rel = [Path(p).relative_to(root).as_posix()
               for p in self.paths(report)]
        self.assertEqual(rel, sorted(
            rel, key=lambda r: tuple((part.casefold(), part)
                                     for part in r.split("/"))))

    def test_unsupported_and_sidecars_skipped_in_scan(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        for name in ("save.res", "save.scn", "save.import", "save.uid",
                     "save", "save.bak", "save.json.sha256",
                     "save.json.md5", "notes.txt"):
            self.write("saves/" + name, "x")
        proc, report = self.check_json(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.names(report), ["save.json"])
        # Explicitly naming an unsupported file still reports GSD006.
        proc, report = self.check_json(root / "save.res")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.findings(report)[0]["code"], "GSD006")

    def test_input_format_narrows_discovery(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write_json("saves/save.json.bak", VALID_SAVE)
        self.write("saves/settings.cfg", VALID_CFG)
        self.write("saves/player.tres", VALID_TRES)
        proc, report = self.check_json("--input-format", "json", root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(sorted(self.names(report)),
                         ["save.json", "save.json.bak"])

    def test_hidden_and_vcs_dirs_excluded(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write_json("saves/.hidden.json", VALID_SAVE)
        self.write_json("saves/.secret/inner.json", VALID_SAVE)
        for skip in (".godot", ".git", ".hg", ".svn"):
            self.write_json("saves/%s/inner.json" % skip, VALID_SAVE)
        proc, report = self.check_json(root)
        self.assertEqual(self.names(report), ["save.json"])
        proc, report = self.check_json("--include-hidden", root)
        self.assertEqual(sorted(self.names(report)),
                         [".hidden.json", "inner.json", "save.json"])
        # An explicitly named hidden/.godot root is scanned.
        proc, report = self.check_json(root / ".godot")
        self.assertEqual(self.names(report), ["inner.json"])
        proc, report = self.check_json(root / ".secret")
        self.assertEqual(self.names(report), ["inner.json"])

    def test_symlinks_not_followed_but_root_link_ok(self):
        root = self.dir / "saves"
        target = self.write_json("saves/save.json", VALID_SAVE)
        outside = self.write_json("outside.json", VALID_SAVE)
        try:
            os.symlink(outside, root / "link.json")
            os.symlink(self.dir, root / "linkdir")
            link_root = self.dir / "linkroot"
            os.symlink(root, link_root)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        proc, report = self.check_json(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.names(report), ["save.json"])
        self.assertEqual(report["summary"]["skipped_symlinks"], 2)
        proc, report = self.check_json(link_root)
        self.assertEqual(self.names(report), ["save.json"])
        self.assertTrue(self.paths(report)[0].startswith(str(link_root)))
        self.assertTrue(target.exists())

    def test_special_files_skipped(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        fifo = root / "pipe.json"
        try:
            os.mkfifo(fifo)
        except (OSError, AttributeError, NotImplementedError):
            self.skipTest("mkfifo unavailable")
        proc, report = self.check_json(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.names(report), ["save.json"])

    def test_mixed_inputs_order_and_dedupe(self):
        root = self.dir / "saves"
        first = self.write_json("first.json", VALID_SAVE)
        inside = self.write_json("saves/a.json", VALID_SAVE)
        self.write_json("saves/b.json", VALID_SAVE)
        last = self.write_json("last.json", VALID_SAVE)
        proc, report = self.check_json(first, root, inside, last, root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.names(report),
                         ["first.json", "a.json", "b.json", "last.json"])
        self.assertEqual(report["summary"]["directories_scanned"], 2)
        self.assertEqual(report["summary"]["discovered_files"], 2)
        # Explicit-only duplicates keep historical behaviour.
        proc, report = self.check_json(first, first)
        self.assertEqual(report["summary"]["files"], 2)
        self.assertNotIn("discovered_files", report["summary"])

    def test_empty_or_missing_directory_is_usage_error(self):
        (self.dir / "empty").mkdir()
        self.write("only/notes.txt", "x")
        for target in (self.dir / "empty", self.dir / "only",
                       self.dir / "missing"):
            proc = run_cli("check", target)
            self.assertEqual(proc.returncode, 2, target)
            self.assertEqual(proc.stdout, "")
        proc = run_cli("check", self.dir / "empty")
        self.assertIn("no supported save files", proc.stderr)

    def test_unreadable_subdir_and_depth_limit(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        locked = root / "locked"
        self.write_json("saves/locked/inner.json", VALID_SAVE)
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            locked.chmod(0)
            try:
                proc = run_cli("check", root)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
            finally:
                locked.chmod(0o755)
        deep = self.dir / "deep"
        path = deep
        for _ in range(65):
            path = path / "d"
        path.mkdir(parents=True)
        (path / "save.json").write_text(json.dumps(VALID_SAVE),
                                        encoding="utf-8")
        proc = run_cli("check", deep)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("deeper than 64", proc.stderr)

    def test_exclude_patterns(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write("saves/settings.cfg", VALID_CFG)
        self.write("saves/sub/settings2.cfg", VALID_CFG)
        self.write_json("saves/cache/old.json", VALID_SAVE)
        self.write_json("saves/slots/old/a.json", VALID_SAVE)
        self.write_json("saves/slots/new/b.json", VALID_SAVE)
        proc, report = self.check_json(
            "--exclude", "settings*.cfg", "--exclude", "cache/**",
            "--exclude", "slots/old/*", root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(sorted(self.names(report)),
                         ["b.json", "save.json"])
        proc = run_cli("check", "--exclude", "!save.json", root)
        self.assertEqual(proc.returncode, 2)

    def test_protected_files_auto_excluded(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        schema = self.write_json("saves/schema.json", SCHEMA)
        proc, report = self.check_json("--schema", schema, root)
        self.assertEqual(self.names(report), ["save.json"])
        config = self.write_json("saves/doctor.json",
                                 {"format": "json"})
        proc = run_cli("check", "--config", config, root)
        report = json.loads(proc.stdout)
        self.assertNotIn("doctor.json", self.names(report))
        baseline = self.write_json("saves/baseline.json", {
            "tool": "godot-save-doctor", "version": "0.1.0",
            "findings": []})
        proc, report = self.check_json("--baseline", baseline, root)
        self.assertNotIn("baseline.json", self.names(report))
        # Explicitly naming the schema keeps it as an input.
        proc, report = self.check_json(schema, root)
        self.assertIn("schema.json", self.names(report))

    def test_write_baseline_inside_scanned_dir(self):
        root = self.dir / "saves"
        self.write("saves/save.json", "{broken")
        baseline = root / "baseline.json"
        proc = run_cli("check", root, "--write-baseline", baseline)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue(baseline.exists())
        # Regeneration: existing baseline in the scan dir is excluded.
        proc = run_cli("check", root, "--baseline", baseline,
                       "--write-baseline", baseline)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Explicitly naming the write target as input is refused.
        proc = run_cli("check", baseline, root,
                       "--write-baseline", baseline)
        self.assertEqual(proc.returncode, 2)

    def test_max_files_and_total_limits(self):
        root = self.dir / "saves"
        for idx in range(3):
            self.write_json("saves/save%d.json" % idx, VALID_SAVE)
        proc = run_cli("check", "--max-files", "2", root)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--max-files", proc.stderr)
        self.assertEqual(proc.stdout, "")
        proc = run_cli("check", "--max-total-mb", "0.000001", root)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--max-total-mb", proc.stderr)
        for bad in (("--max-files", "0"), ("--max-files", "-1"),
                    ("--max-total-mb", "0"), ("--max-total-mb", "nan")):
            proc = run_cli("check", bad[0], bad[1], root)
            self.assertEqual(proc.returncode, 2, bad)

    def test_check_formats_with_directory(self):
        root = self.dir / "saves"
        self.write("saves/save.json", "{broken")
        proc = run_cli("check", "--format", "github", root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("1 discovered in directories", proc.stdout)
        proc = run_cli("check", "--format", "sarif", root)
        sarif = json.loads(proc.stdout)
        summary = sarif["runs"][0]["properties"]["summary"]
        self.assertEqual(summary["discovered_files"], 1)
        proc = run_cli("check", "--format", "html", root)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("discovered in directories", proc.stdout)
        proc = run_cli("check", root)
        self.assertIn("1 discovered in directories", proc.stdout)

    def test_triage_directory_bak_beats_corrupt(self):
        root = self.dir / "saves"
        corrupt = self.write("saves/save.json", '{"version": 2, "player": ')
        backup = self.write_json("saves/save.json.bak", VALID_SAVE)
        now = time.time()
        os.utime(backup, (now - 3600, now - 3600))
        os.utime(corrupt, (now, now))
        proc = run_cli("triage", "--format", "json", root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(Path(report["candidates"][0]["path"]).name,
                         "save.json.bak")
        self.assertEqual(report["summary"]["candidates_total"], 2)
        self.assertEqual(report["summary"]["discovered_files"], 2)
        self.assertEqual(report["summary"]["files"], 2)

    def test_triage_top_limits_display_not_judgement(self):
        root = self.dir / "saves"
        for idx in range(55):
            self.write_json("saves/save%02d.json" % idx, VALID_SAVE)
        proc = run_cli("triage", "--format", "json", root)
        report = json.loads(proc.stdout)
        self.assertEqual(report["summary"]["candidates_total"], 55)
        self.assertEqual(report["summary"]["candidates_shown"], 50)
        self.assertEqual(report["summary"]["candidates_omitted"], 5)
        self.assertEqual(len(report["candidates"]), 50)
        self.assertEqual(len(report["files"]), 50)
        self.assertEqual(report["summary"]["files"], 55)
        proc = run_cli("triage", "--format", "json", "--top", "0", root)
        report = json.loads(proc.stdout)
        self.assertEqual(len(report["candidates"]), 55)
        proc = run_cli("triage", "--top", "2", root)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("showing 2 of 55 candidates", proc.stdout)
        # Judgement uses all candidates: the only viable one is hidden
        # behind --top 1 by score order? All are viable here, so use a
        # corrupt majority plus one good file instead.
        root2 = self.dir / "mixed"
        for idx in range(3):
            self.write("mixed/bad%d.json" % idx, "{broken")
        self.write_json("mixed/good.json", VALID_SAVE)
        proc = run_cli("triage", "--top", "1", root2)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("recommended candidate", proc.stdout)
        proc = run_cli("triage", "--top", "-1", root2)
        self.assertEqual(proc.returncode, 2)

    def test_config_scan_keys_and_cli_override(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write("saves/settings.cfg", VALID_CFG)
        self.write_json("saves/.hidden.json", VALID_SAVE)
        cfg = self.write_json("doctor.json", {
            "exclude": ["settings.cfg"], "include_hidden": True,
            "max_files": 10, "max_total_mb": 10, "format": "json"})
        proc = run_cli("check", "--config", cfg, root)
        report = json.loads(proc.stdout)
        self.assertEqual(sorted(self.names(report)),
                         [".hidden.json", "save.json"])
        # CLI --exclude replaces the config list.
        proc = run_cli("check", "--config", cfg, "--exclude",
                       ".hidden.json", root)
        report = json.loads(proc.stdout)
        self.assertEqual(sorted(self.names(report)),
                         ["save.json", "settings.cfg"])
        cfg = self.write_json("doctor2.json", {"top": 1})
        proc = run_cli("triage", "--config", cfg, "--format", "json",
                       root)
        report = json.loads(proc.stdout)
        self.assertEqual(report["summary"]["candidates_shown"], 1)
        # Wrong-command and type errors exit 2.
        for obj, cmd in (({"exclude": []}, "migrate"),
                         ({"top": 1}, "check"),
                         ({"exclude": "x"}, "check"),
                         ({"include_hidden": "yes"}, "check"),
                         ({"max_files": 0}, "check"),
                         ({"max_files": True}, "check"),
                         ({"top": -1}, "triage")):
            bad = self.write_json("bad.json", obj)
            proc = run_cli(cmd, "--config", bad, root)
            self.assertEqual(proc.returncode, 2, (obj, proc.stdout))

    def test_migrate_directory_and_scan_options_rejected(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", V1_SAVE)
        rules = self.write_json("rules.json", RULES)
        proc = run_cli("migrate", "--rules", rules, root)
        self.assertEqual(proc.returncode, 2)
        for option in ("--exclude", "--max-files", "--top"):
            proc = run_cli("migrate", "--rules", rules, option, "x",
                           root / "save.json")
            self.assertEqual(proc.returncode, 2, option)
        proc = run_cli("check", "--top", "1", root)
        self.assertEqual(proc.returncode, 2)

    def test_scan_never_modifies_and_hides_values(self):
        root = self.dir / "saves"
        secret = "SECRET-TOKEN-9f27-do-not-print"
        save = dict(VALID_SAVE)
        save["player"] = {"name": secret, "hp": "not-a-number"}
        path = self.write_json("saves/save.json", save)
        schema = self.write_json("schema.json", SCHEMA)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        for fmt in ("text", "json", "github", "sarif", "html"):
            proc = run_cli("check", "--format", fmt, "--schema",
                           schema, root)
            self.assertNotIn(secret, proc.stdout + proc.stderr, fmt)
        proc = run_cli("triage", "--schema", schema, root)
        self.assertNotIn(secret, proc.stdout + proc.stderr)
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_completion_scan_options(self):
        for shell in ("bash", "zsh"):
            proc = run_cli("completion", shell)
            for word in ("--exclude", "--include-hidden",
                         "--max-files", "--max-total-mb", "--top"):
                self.assertIn(word, proc.stdout, (shell, word))
        proc = run_cli("completion", "fish")
        for word in ("-l exclude", "-l include-hidden", "-l max-files",
                     "-l max-total-mb", "-l top"):
            self.assertIn(word, proc.stdout, word)
        # --top belongs to triage only in fish completion lines.
        top_lines = [line for line in proc.stdout.splitlines()
                     if "-l top" in line]
        self.assertTrue(top_lines)
        self.assertTrue(all("triage" in line for line in top_lines))


class TestDiff(DoctorTestCase):
    def diff_json(self, *args):
        proc = run_cli("diff", "--format", "json", *args)
        return proc, json.loads(proc.stdout)

    def test_identical_and_key_order(self):
        old = self.write("old.json", '{"a": 1, "b": {"c": [1, 2]}}')
        new = self.write("new.json", '{"b": {"c": [1, 2]}, "a": 1}')
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(report["comparable"])
        self.assertTrue(report["identical"])
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["summary"]["unchanged"], 3)
        proc = run_cli("diff", old, old)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_four_kinds_and_direction(self):
        old = self.write_json("old.json", {
            "keep": 1, "gone": True, "hp": 80, "level": "3"})
        new = self.write_json("new.json", {
            "keep": 1, "fresh": "x", "hp": 75, "level": 3})
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 1)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"fresh": "added", "gone": "removed",
                                 "hp": "changed",
                                 "level": "type_changed"})
        self.assertEqual(report["summary"]["total_changes"], 4)
        self.assertEqual(report["summary"]["unchanged"], 1)
        proc, back = self.diff_json(new, old)
        kinds = {c["path"]: c["kind"] for c in back["changes"]}
        self.assertEqual(kinds["fresh"], "removed")
        self.assertEqual(kinds["gone"], "added")
        proc = run_cli("diff", old, new)
        for line in ("+ fresh (string)", "- gone (boolean)",
                     "~ hp (integer)", "! level (string -> integer)"):
            self.assertIn(line, proc.stdout)

    def test_subtree_folding_and_sizes(self):
        old = self.write_json("old.json", {"a": 1})
        new = self.write_json("new.json", {
            "a": 1, "settings": {"volume": 0.8, "mute": False},
            "bag": [1, 2, 3]})
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 1)
        by_path = {c["path"]: c for c in report["changes"]}
        self.assertEqual(set(by_path), {"settings", "bag"})
        self.assertEqual(by_path["settings"]["new_size"], 2)
        self.assertEqual(by_path["bag"]["new_size"], 3)
        self.assertNotIn("settings.volume", by_path)

    def test_null_vs_missing_and_empty_container(self):
        old = self.write_json("old.json", {"a": None})
        new = self.write_json("new.json", {"b": {}, "c": []})
        proc, report = self.diff_json(old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"a": "removed", "b": "added",
                                 "c": "added"})
        self.assertEqual(report["summary"]["unchanged"], 0)

    def test_number_semantics(self):
        old = self.write_json("old.json", {
            "a": True, "b": 1, "c": 1, "d": -0.0})
        new = self.write_json("new.json", {
            "a": 1, "b": 1.0, "c": 1.5, "d": 0.0})
        proc, report = self.diff_json(old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"a": "type_changed", "c": "changed"})
        proc, report = self.diff_json("--strict-number-types", old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds["b"], "type_changed")
        self.assertEqual(kinds["c"], "type_changed")

    def test_arrays_index_based(self):
        old = self.write_json("old.json", {
            "items": [{"id": 1}, {"id": 2}], "tail": [1, 2, 3]})
        new = self.write_json("new.json", {
            "items": [{"id": 1}, {"id": 9}, {"id": 3}],
            "tail": [1, 2]})
        proc, report = self.diff_json(old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"items[1].id": "changed",
                                 "items[2]": "added",
                                 "tail[2]": "removed"})
        seg = [c for c in report["changes"]
               if c["path"] == "items[1].id"][0]
        self.assertEqual(seg["path_segments"], ["items", 1, "id"])

    def test_array_mode_sequence_insert_delete(self):
        old = self.write_json("old.json", {
            "items": [{"id": 1}, {"id": 2}, {"id": 3}],
            "tail": [1, 2, 3]})
        new = self.write_json("new.json", {
            "items": [{"id": 1}, {"id": 99}, {"id": 2}, {"id": 3}],
            "tail": [1, 3]})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["array_mode"], "sequence")
        self.assertEqual(report["notes"], [])
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        # Insertion/deletion in place; nothing after them shifts.
        self.assertEqual(kinds, {"items[1]": "added",
                                 "tail[1]": "removed"})
        self.assertEqual(report["summary"]["unchanged"], 5)
        self.assertEqual(report["summary"]["sequence_fallbacks"], 0)
        # Default stays index mode and reports the shift.
        proc, report = self.diff_json(old, new)
        self.assertEqual(report["array_mode"], "index")
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds["items[1].id"], "changed")
        self.assertEqual(kinds["items[3]"], "added")
        proc = run_cli("diff", "--array-mode", "bogus", old, new)
        self.assertEqual(proc.returncode, 2)

    def test_array_mode_sequence_replace_pairs(self):
        old = self.write_json("old.json", {
            "items": [{"id": 1, "hp": 10}, {"id": 2}, {"id": 3}],
            "gone": [1, 2, 3]})
        new = self.write_json("new.json", {
            "items": [{"id": 1, "hp": 7}, {"id": 2}, {"id": 3},
                      {"id": 4}],
            "gone": [9]})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        # Replaced block pairs in order and recurses to the leaf;
        # excess elements of the longer side are added/removed.
        self.assertEqual(kinds, {"items[0].hp": "changed",
                                 "items[3]": "added",
                                 "gone[0]": "changed",
                                 "gone[1]": "removed",
                                 "gone[2]": "removed"})
        self.assertEqual(report["summary"]["unchanged"], 3)

    def test_array_mode_sequence_duplicates_and_move(self):
        old = self.write_json("old.json", {"a": [1, 1, 2],
                                           "b": ["x", "y", "z"]})
        new = self.write_json("new.json", {"a": [1, 1, 1, 2],
                                           "b": ["y", "z", "x"]})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        kinds = [(c["path"], c["kind"]) for c in report["changes"]]
        self.assertEqual(kinds, [("a[2]", "added"),
                                 ("b[0]", "removed"),
                                 ("b[2]", "added")])
        self.assertEqual(report["summary"]["unchanged"], 5)
        # Root arrays align the same way.
        old = self.write_json("root-old.json", [1, 2, 3])
        new = self.write_json("root-new.json", [0, 1, 2, 3])
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual([(c["path"], c["kind"])
                          for c in report["changes"]],
                         [("[0]", "added")])
        self.assertEqual(report["summary"]["unchanged"], 3)

    def test_array_mode_sequence_equality_rules(self):
        # Key order, 1 vs 1.0: equal elements align as unchanged.
        old = self.write_json("old.json",
                              {"a": [{"x": 1, "y": 2}, 1, True]})
        new = self.write_json("new.json",
                              {"a": [0, {"y": 2, "x": 1}, 1.0, True]})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual([(c["path"], c["kind"])
                          for c in report["changes"]],
                         [("a[0]", "added")])
        self.assertEqual(report["summary"]["unchanged"], 4)
        # Strict number types: 1 -> 1.0 no longer aligns as equal.
        proc, report = self.diff_json("--array-mode", "sequence",
                                      "--strict-number-types",
                                      old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"a[0]": "added",
                                 "a[2]": "type_changed"})
        # true vs 1 stays a type change, never an equal match.
        old = self.write_json("b-old.json", {"a": [True, 2]})
        new = self.write_json("b-new.json", {"a": [1, 2]})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual([(c["path"], c["kind"])
                          for c in report["changes"]],
                         [("a[0]", "type_changed")])
        # Variant elements align by constructor and arguments.
        old = self.write("v-old.cfg",
                         "[p]\npoints=[Vector2(1, 2), Vector2(3, 4)]\n")
        new = self.write(
            "v-new.cfg",
            "[p]\npoints=[Vector2(9, 9), Vector2(1, 2), "
            "Vector2(3, 5)]\n")
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"p.points[0]": "added",
                                 "p.points[2][1]": "changed"})
        self.assertEqual(report["summary"]["unchanged"], 3)

    def test_array_mode_sequence_nested_and_ignore(self):
        old = self.write_json("old.json", {
            "grid": [[1, 2], [3, 4]],
            "items": [{"id": 1, "seen": 1}, {"id": 2, "seen": 2}]})
        new = self.write_json("new.json", {
            "grid": [[1, 9, 2], [3, 4]],
            "items": [{"id": 0, "seen": 0}, {"id": 1, "seen": 100},
                      {"id": 2, "seen": 200}]})
        proc, report = self.diff_json(
            "--array-mode", "sequence",
            "--ignore", "items[*].seen", old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"grid[0][1]": "added",
                                 "items[0]": "added"})
        # Ignored leaves inside aligned elements are counted, not
        # silently treated as unchanged.
        self.assertEqual(report["summary"]["ignored"], 2)
        self.assertEqual(report["summary"]["unchanged"], 6)

    def test_array_mode_sequence_values_hidden(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        old = self.write_json("old.json", {"a": [secret, 1]})
        new = self.write_json("new.json", {"a": [0, secret, 1]})
        for fmt in ("text", "json"):
            proc = run_cli("diff", "--array-mode", "sequence",
                           "--format", fmt, old, new)
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn(secret, proc.stdout + proc.stderr, fmt)
            self.assertNotIn("fingerprint",
                             proc.stdout.lower(), fmt)

    def test_array_mode_sequence_fallback_note(self):
        old = self.write_json("old.json",
                              {"items": list(range(1001))})
        new = self.write_json("new.json",
                              {"items": [999999] + list(range(1001))})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual(proc.returncode, 1)
        # Product over the cap: index fallback, noted, not silent.
        self.assertEqual(report["summary"]["sequence_fallbacks"], 1)
        self.assertEqual(len(report["notes"]), 1)
        note = report["notes"][0]
        self.assertEqual(note["path"], "items")
        self.assertEqual(note["path_segments"], ["items"])
        self.assertEqual(note["kind"], "array_sequence_fallback")
        self.assertIn("compared by index", note["message"])
        self.assertEqual(report["summary"]["changed"], 1001)
        self.assertEqual(report["summary"]["added"], 1)
        proc = run_cli("diff", "--array-mode", "sequence", old, new)
        self.assertIn("note: items: array too large for sequence "
                      "comparison; compared by index", proc.stdout)
        self.assertIn("1 array sequence fallback", proc.stdout)
        proc = run_cli("diff", "--array-mode", "sequence",
                       "--stat", old, new)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
        self.assertIn("1 array sequence fallback", proc.stdout)

    def test_array_mode_sequence_work_budget(self):
        old = self.write_json("old.json", {
            "a%d" % i: list(range(999)) for i in range(5)})
        new = self.write_json("new.json", {
            "a%d" % i: [999999] + list(range(999)) for i in range(5)})
        proc, report = self.diff_json("--array-mode", "sequence",
                                      old, new)
        self.assertEqual(proc.returncode, 1)
        # Four arrays fit the total work budget; the fifth falls
        # back to index with a note instead of running unbounded.
        self.assertEqual(report["summary"]["sequence_fallbacks"], 1)
        self.assertEqual(report["notes"][0]["path"], "a4")
        self.assertIn("work budget", report["notes"][0]["message"])
        self.assertEqual(report["summary"]["added"], 5)
        self.assertEqual(report["summary"]["changed"], 999)

    def test_variant_values(self):
        old = self.write("old.cfg",
                         "[player]\nposition=Vector2(12, 34)\n")
        new = self.write("new.cfg",
                         "[player]\nposition=Vector2(12, 40)\n")
        proc, report = self.diff_json(old, new)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ["player.position[1]"])
        newer = self.write("newer.cfg",
                           "[player]\nposition=Vector3(12, 34, 0)\n")
        proc, report = self.diff_json(old, newer)
        change = report["changes"][0]
        self.assertEqual(change["kind"], "type_changed")
        self.assertEqual(change["old_type"], "variant:Vector2")
        self.assertEqual(change["new_type"], "variant:Vector3")
        as_json = self.write_json("pos.json",
                                  {"player": {"position": [12, 34]}})
        proc, report = self.diff_json(old, as_json)
        self.assertEqual(report["changes"][0]["kind"], "type_changed")

    def test_cross_format_alignment(self):
        cfg = self.write("save.cfg",
                         "[player]\nname=\"Ada\"\nhp=80\n")
        js = self.write_json("save.json",
                             {"player": {"name": "Ada", "hp": 75}})
        proc, report = self.diff_json(cfg, js)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ["player.hp"])
        tres = self.write("player.tres", VALID_TRES)
        tres2 = self.write(
            "player2.tres", VALID_TRES.replace("hp = 80", "hp = 70"))
        proc, report = self.diff_json(tres, tres2)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ["resource.hp"])
        backup = self.write_json("save.json.bak", VALID_SAVE)
        current = self.write_json("save.json", dict(VALID_SAVE,
                                                    coins=200))
        proc, report = self.diff_json(backup, current)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ["coins"])
        self.assertEqual(report["old"]["format"], "json")

    def test_values_hidden_by_default(self):
        secret = "SECRET-TOKEN-9f27-do-not-print"
        old = self.write_json("old.json", {"name": secret, "hp": 80})
        new = self.write_json("new.json", {"name": "other", "hp": 80})
        for fmt in ("text", "json"):
            proc = run_cli("diff", "--format", fmt, old, new)
            self.assertNotIn(secret, proc.stdout + proc.stderr, fmt)
            self.assertNotIn("other", proc.stdout, fmt)
        proc = run_cli("diff", "--show-values", old, new)
        self.assertIn(secret, proc.stdout)
        proc, report = self.diff_json("--show-values", old, new)
        self.assertEqual(report["changes"][0]["old"], secret)
        self.assertEqual(report["changes"][0]["new"], "other")

    def test_show_values_truncation_and_encoding(self):
        long_text = "x" * 500
        old = self.write_json("old.json", {"blob": long_text})
        new = self.write_json("new.json", {"blob": "y"})
        proc = run_cli("diff", "--show-values", old, new)
        self.assertIn("502 chars total", proc.stdout)
        self.assertNotIn(long_text, proc.stdout)
        cfg_old = self.write("a.cfg", "[p]\npos=Vector2(1, 2)\n"
                                      "ratio=nan\n")
        cfg_new = self.write("b.cfg", "[p]\npos=Vector2(1, 3)\n"
                                      "ratio=inf\n")
        proc, report = self.diff_json("--show-values", cfg_old, cfg_new)
        by_path = {c["path"]: c for c in report["changes"]}
        self.assertEqual(by_path["p.ratio"]["old"],
                         {"$number": "NaN"})
        self.assertEqual(by_path["p.ratio"]["new"],
                         {"$number": "Infinity"})
        proc, report = self.diff_json(
            "--show-values",
            self.write("c.cfg", "[p]\n"),
            self.write("d.cfg", "[p]\npos=Vector2(1, 2)\n"))
        self.assertEqual(report["changes"][0]["new"],
                         {"$variant": "Vector2", "args": [1, 2]})

    def test_ignore_paths(self):
        old = self.write_json("old.json", {
            "player": {"hp": 80, "mp": 10}, "playtime": 100,
            "items": [1, 2]})
        new = self.write_json("new.json", {
            "player": {"hp": 70, "mp": 5}, "playtime": 200,
            "items": [1, 3]})
        proc, report = self.diff_json(
            "--ignore", "playtime", "--ignore", "player.*",
            "--ignore", "items[1]", old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(report["identical"])
        self.assertEqual(report["summary"]["ignored"], 4)
        proc = run_cli("diff", "--ignore", "player..hp", old, new)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("diff", "--ignore", "", old, new)
        self.assertEqual(proc.returncode, 2)

    def test_max_changes_and_stat(self):
        old = self.write_json("old.json",
                              {"k%d" % i: i for i in range(10)})
        new = self.write_json("new.json",
                              {"k%d" % i: i + 100 for i in range(10)})
        proc, report = self.diff_json("--max-changes", "3", old, new)
        self.assertEqual(len(report["changes"]), 3)
        self.assertEqual(report["summary"]["total_changes"], 10)
        self.assertEqual(report["summary"]["omitted"], 7)
        proc = run_cli("diff", "--max-changes", "3", old, new)
        self.assertIn("7 more changes omitted", proc.stdout)
        proc, report = self.diff_json("--max-changes", "0", old, new)
        self.assertEqual(len(report["changes"]), 10)
        proc = run_cli("diff", "--stat", old, new)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
        self.assertIn("summary:", proc.stdout)
        proc = run_cli("diff", "--max-changes", "-1", old, new)
        self.assertEqual(proc.returncode, 2)

    def test_parse_failure_not_comparable(self):
        broken = self.write("broken.json", '{"a": 1')
        good = self.write_json("good.json", {"a": 1})
        proc, report = self.diff_json(broken, good)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(report["comparable"])
        self.assertEqual(report["changes"], [])
        self.assertTrue(report["old"]["findings"])
        proc = run_cli("diff", "--exit-zero", broken, good)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not comparable", proc.stdout)
        proc, report = self.diff_json(broken, broken)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(report["comparable"])

    def test_warnings_still_compare(self):
        dup = self.write("dup.json", '{"a": 1, "a": 2}')
        good = self.write_json("good.json", {"a": 2})
        proc, report = self.diff_json(dup, good)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(report["identical"])
        self.assertTrue(report["old"]["findings"])

    def test_checksum_mismatch_shown_not_blocking(self):
        old = self.write_json("old.json", {"a": 1})
        new = self.write_json("new.json", {"a": 1})
        digest = hashlib.sha256(b"not the file").hexdigest()
        self.write("new.json.sha256", digest + "  new.json\n")
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(report["new"]["checksum"]["status"],
                         "mismatch")
        self.assertNotIn(digest, proc.stdout)
        codes = [f["code"] for f in report["new"]["findings"]]
        self.assertIn("GSD035", codes)

    def test_usage_errors(self):
        good = self.write_json("good.json", {"a": 1})
        proc = run_cli("diff", self.dir / "missing.json", good)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("diff", self.dir, good)
        self.assertEqual(proc.returncode, 2)
        for fmt in ("github", "sarif", "html"):
            proc = run_cli("diff", "--format", fmt, good, good)
            self.assertEqual(proc.returncode, 2, fmt)
        proc = run_cli("diff", good)
        self.assertEqual(proc.returncode, 2)

    def test_exit_zero(self):
        old = self.write_json("old.json", {"a": 1})
        new = self.write_json("new.json", {"a": 2})
        proc = run_cli("diff", "--exit-zero", old, new)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("~ a", proc.stdout)

    def test_config_keys_and_show_values_rejected(self):
        old = self.write_json("old.json", {"a": 1, "playtime": 1})
        new = self.write_json("new.json", {"a": 2, "playtime": 2})
        config = self.write_json("config.json", {
            "format": "json", "ignore": ["playtime"],
            "max_changes": 5, "exit_zero": True})
        proc = run_cli("diff", "--config", config, old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual([c["path"] for c in report["changes"]], ["a"])
        # CLI wins over config.
        proc = run_cli("diff", "--config", config, "--format", "text",
                       old, new)
        self.assertIn("summary:", proc.stdout)
        bad = self.write_json("bad.json", {"show_values": True})
        proc = run_cli("diff", "--config", bad, old, new)
        self.assertEqual(proc.returncode, 2)
        bad = self.write_json("bad2.json", {"schema": "x.json"})
        proc = run_cli("diff", "--config", bad, old, new)
        self.assertEqual(proc.returncode, 2)
        bad = self.write_json("bad3.json", {"ignore": "playtime"})
        proc = run_cli("diff", "--config", bad, old, new)
        self.assertEqual(proc.returncode, 2)
        # array_mode from config; CLI wins over it.
        seq_old = self.write_json("seq-old.json", {"a": [1, 2]})
        seq_new = self.write_json("seq-new.json", {"a": [0, 1, 2]})
        config = self.write_json("seq-config.json",
                                 {"array_mode": "sequence"})
        proc = run_cli("diff", "--config", config,
                       "--format", "json", seq_old, seq_new)
        report = json.loads(proc.stdout)
        self.assertEqual(report["array_mode"], "sequence")
        self.assertEqual([(c["path"], c["kind"])
                          for c in report["changes"]],
                         [("a[0]", "added")])
        proc = run_cli("diff", "--config", config,
                       "--array-mode", "index", "--format", "json",
                       seq_old, seq_new)
        report = json.loads(proc.stdout)
        self.assertEqual(report["array_mode"], "index")
        self.assertEqual(report["summary"]["changed"], 2)
        bad = self.write_json("bad4.json", {"array_mode": "bogus"})
        proc = run_cli("diff", "--config", bad, seq_old, seq_new)
        self.assertEqual(proc.returncode, 2)

    def test_input_format_overrides(self):
        old = self.write("old.dat", '{"a": 1}')
        new = self.write("new.dat", '{"a": 2}')
        proc = run_cli("diff", old, new)
        self.assertEqual(proc.returncode, 1)  # unsupported: GSD006
        proc, report = self.diff_json("--input-format", "json",
                                      old, new)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(report["comparable"])
        proc, report = self.diff_json(
            "--input-format-old", "json", "--input-format-new",
            "json", old, new)
        self.assertTrue(report["comparable"])

    def test_root_and_dotted_keys(self):
        old = self.write_json("old.json", [1, 2])
        new = self.write_json("new.json", [1, 3, 4])
        proc, report = self.diff_json(old, new)
        paths = {c["path"] for c in report["changes"]}
        self.assertEqual(paths, {"[1]", "[2]"})
        old = self.write_json("old2.json", {"a.b": 1, "": 2})
        new = self.write_json("new2.json", {"a.b": 9, "": 2})
        proc, report = self.diff_json(old, new)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ['["a.b"]'])
        self.assertEqual(report["changes"][0]["path_segments"],
                         ["a.b"])
        scalar_old = self.write_json("s1.json", 1)
        scalar_new = self.write_json("s2.json", "x")
        proc, report = self.diff_json(scalar_old, scalar_new)
        self.assertEqual(report["changes"][0]["path"], "$")
        self.assertEqual(report["changes"][0]["kind"], "type_changed")

    def test_deep_nesting_and_determinism(self):
        def nested(depth, leaf):
            value = leaf
            for _ in range(depth):
                value = {"a": value}
            return value
        old = self.write_json("old.json", nested(90, 1))
        new = self.write_json("new.json", nested(90, 2))
        proc1 = run_cli("diff", "--format", "json", old, new)
        proc2 = run_cli("diff", "--format", "json", old, new)
        self.assertEqual(proc1.returncode, 1)
        self.assertEqual(proc1.stdout, proc2.stdout)
        before = (hashlib.sha256(old.read_bytes()).hexdigest(),
                  hashlib.sha256(new.read_bytes()).hexdigest())
        run_cli("diff", "--show-values", old, new)
        after = (hashlib.sha256(old.read_bytes()).hexdigest(),
                 hashlib.sha256(new.read_bytes()).hexdigest())
        self.assertEqual(before, after)

    TRES_SECTIONS_OLD = """[gd_resource type="Resource" load_steps=3 format=3]

[ext_resource type="Script" path="res://scripts/player_save.gd" id="1_abcd"]

[sub_resource type="Resource" id="Resource_xyz"]
hp = 80
label = "secret-old-label"

[resource]
script = ExtResource("1_abcd")
data = SubResource("Resource_xyz")
version = 2
"""

    def test_tres_ext_sub_sections_compare(self):
        old = self.write("old.tres", self.TRES_SECTIONS_OLD)
        new = self.write("new.tres", """[gd_resource type="Resource" load_steps=4 format=3]

[ext_resource type="Script" path="res://scripts/player_save_v2.gd" id="1_abcd"]

[ext_resource type="Texture2D" path="res://icon.png" id="2_efgh"]

[sub_resource type="Resource" id="Resource_xyz"]
hp = 70
label = "secret-new-label"

[resource]
script = ExtResource("1_abcd")
data = SubResource("Resource_xyz")
version = 2
""")
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 1)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {
            "ext_resource.1_abcd.path": "changed",
            "ext_resource.2_efgh": "added",
            "sub_resource.Resource_xyz.hp": "changed",
            "sub_resource.Resource_xyz.label": "changed",
        })
        seg = [c for c in report["changes"]
               if c["path"] == "ext_resource.1_abcd.path"][0]
        self.assertEqual(seg["path_segments"],
                         ["ext_resource", "1_abcd", "path"])
        # Values stay hidden by default, section attributes included.
        for leaked in ("secret-old-label", "secret-new-label",
                       "player_save.gd", "player_save_v2.gd",
                       "icon.png"):
            self.assertNotIn(leaked, proc.stdout)
        proc = run_cli("diff", old, new)
        self.assertIn("~ ext_resource.1_abcd.path (string)",
                      proc.stdout)
        self.assertNotIn("secret-old-label", proc.stdout)
        proc, report = self.diff_json("--show-values", old, new)
        shown = {c["path"]: c for c in report["changes"]}
        self.assertEqual(
            shown["sub_resource.Resource_xyz.label"]["old"],
            "secret-old-label")
        # --ignore can drop a whole kind or one attribute everywhere.
        proc, report = self.diff_json(
            "--ignore", "ext_resource", "--ignore", "sub_resource",
            old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["summary"]["ignored"], 2)
        proc, report = self.diff_json(
            "--ignore", "ext_resource.*.path", old, new)
        paths = {c["path"] for c in report["changes"]}
        self.assertNotIn("ext_resource.1_abcd.path", paths)
        self.assertIn("ext_resource.2_efgh", paths)

    def test_tres_id_churn_and_identical(self):
        old = self.write("old.tres", self.TRES_SECTIONS_OLD)
        churned = self.write(
            "churn.tres",
            self.TRES_SECTIONS_OLD.replace("1_abcd", "9_zzzz"))
        proc, report = self.diff_json(old, churned)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {
            "ext_resource.1_abcd": "removed",
            "ext_resource.9_zzzz": "added",
            "resource.script[0]": "changed",
        })
        # The documented escape hatch for id churn.
        proc, report = self.diff_json(
            "--ignore", "ext_resource", "--ignore", "resource.script",
            old, churned)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(report["identical"])
        proc, report = self.diff_json(old, old)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(report["identical"])
        self.assertEqual(report["changes"], [])

    def test_tres_missing_id_and_cross_format(self):
        old = self.write("old.tres", """[gd_resource type="Resource" load_steps=2 format=3]

[sub_resource type="Resource"]
hp = 80

[resource]
version = 2
""")
        new = self.write("new.tres", old.read_text(
            encoding="utf-8").replace("hp = 80", "hp = 70"))
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ['sub_resource["#0"].hp'])
        self.assertTrue(any(
            f["code"] == "GSD032"
            for f in report["old"]["findings"]))
        # Against another format only non-empty kinds appear: no
        # empty ext_resource noise for an ext-free .tres.
        plain = self.write_json("plain.json",
                                {"resource": {"version": 2}})
        proc, report = self.diff_json(plain, old)
        self.assertEqual([c["path"] for c in report["changes"]],
                         ["sub_resource"])

    def test_tres_sections_do_not_leak_into_schema_infer_migrate(self):
        source = self.write("player.tres", self.TRES_SECTIONS_OLD)
        # Schema paths stay resource-only; ext/sub sections are not
        # unknown keys even under unknown_keys=error.
        schema = self.write_json("tres-schema.json", {
            "root_type": "object",
            "version": {"path": "resource.version", "expected": 2},
            "fields": {"resource.version": {"type": "integer"}},
            "unknown_keys": "error",
            "known_keys": ["script", "data", "version"],
        })
        proc, report = self.check_json("--schema", schema, source)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertEqual(report["summary"]["warnings"], 0)
        # Inference likewise sees only resource.* fields.
        proc = run_cli("init-schema", "--from", source)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        inferred = json.loads(proc.stdout)
        self.assertFalse(any(
            path.startswith(("ext_resource", "sub_resource"))
            for path in inferred["fields"]))
        self.assertNotIn("ext_resource", inferred["known_keys"])
        self.assertNotIn("sub_resource", inferred["known_keys"])
        # Migrate still rewrites only [resource] lines and preserves
        # the ext/sub sections verbatim.
        rules = self.write_json("rules.json", {
            "from_version": 2, "to_version": 3,
            "version_path": "resource.version",
            "operations": [
                {"op": "set", "path": "resource.coins", "value": 5},
            ],
        })
        out = self.dir / "player_v3.tres"
        proc = run_cli("migrate", source, "--rules", rules,
                       "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        text = out.read_text(encoding="utf-8")
        self.assertIn('path="res://scripts/player_save.gd"', text)
        self.assertIn('label = "secret-old-label"', text)
        self.assertIn("coins = 5", text)

    def test_equal_subtree_shortcut_semantics(self):
        # Nested bool/int must not compare equal (Python True == 1),
        # int/float compare by value unless strict, and unchanged
        # leaf counts cover empty containers inside equal subtrees.
        old = self.write_json("old.json", {
            "a": {"flag": True, "n": 1, "empty": {}, "list": []},
            "b": [{"x": 1}, {"y": [1, 2]}],
            "keep": {"deep": {"same": [True, None, "s"]}},
        })
        new = self.write_json("new.json", {
            "a": {"flag": 1, "n": 1.0, "empty": {}, "list": []},
            "b": [{"x": 1.0}, {"y": [1.0, 2]}],
            "keep": {"deep": {"same": [True, None, "s"]}},
        })
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 1)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"a.flag": "type_changed"})
        # a.n, a.empty, a.list, b[0].x, b[1].y[0..1], keep x3 leaves
        self.assertEqual(report["summary"]["unchanged"], 9)
        proc, report = self.diff_json("--strict-number-types",
                                      old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {
            "a.flag": "type_changed", "a.n": "type_changed",
            "b[0].x": "type_changed", "b[1].y[0]": "type_changed"})
        self.assertEqual(report["summary"]["unchanged"], 6)

    def test_equal_subtree_shortcut_variant_and_nan(self):
        old = self.write("old.cfg",
                         "[player]\npos=Vector2(1, 2)\n"
                         "ratio=nan\nlabel=\"x\"\n")
        new = self.write("new.cfg",
                         "[player]\npos=Vector2(1.0, 2)\n"
                         "ratio=nan\nlabel=\"x\"\n")
        proc, report = self.diff_json(old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["unchanged"], 4)
        proc, report = self.diff_json("--strict-number-types",
                                      old, new)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds,
                         {"player.pos[0]": "type_changed"})
        other = self.write("other.cfg",
                           "[player]\npos=Vector3(1, 2, 0)\n"
                           "ratio=nan\nlabel=\"x\"\n")
        proc, report = self.diff_json(old, other)
        kinds = {c["path"]: c["kind"] for c in report["changes"]}
        self.assertEqual(kinds, {"player.pos": "type_changed"})
        self.assertEqual(report["summary"]["unchanged"], 2)

    def test_equal_subtree_shortcut_respects_ignore(self):
        old = self.write_json("old.json", {
            "seen": {"at": 1, "by": "a"}, "hp": 80})
        new = self.write_json("new.json", {
            "seen": {"at": 2, "by": "a"}, "hp": 80})
        proc, report = self.diff_json("--ignore", "seen.at",
                                      old, new)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["ignored"], 1)
        # seen.by and hp still count as unchanged leaves.
        self.assertEqual(report["summary"]["unchanged"], 2)
        proc, report = self.diff_json("--ignore", "seen", old, new)
        self.assertEqual(report["summary"]["ignored"], 1)
        self.assertEqual(report["summary"]["unchanged"], 1)

    def test_completion_diff(self):
        for shell in ("bash", "zsh"):
            proc = run_cli("completion", shell)
            for word in ("diff", "--show-values", "--ignore",
                         "--max-changes", "--input-format-old",
                         "--array-mode", "index sequence"):
                self.assertIn(word, proc.stdout, (shell, word))
        proc = run_cli("completion", "fish")
        for word in ("-l show-values", "-l ignore", "-l max-changes",
                     "-l input-format-old", "-l strict-number-types",
                     "-l array-mode", "-a 'index sequence'"):
            self.assertIn(word, proc.stdout, word)
        mode_lines = [line for line in proc.stdout.splitlines()
                      if "-l array-mode" in line]
        self.assertTrue(mode_lines)
        self.assertTrue(all("diff" in line for line in mode_lines))
        show_lines = [line for line in proc.stdout.splitlines()
                      if "-l show-values" in line]
        self.assertTrue(show_lines)
        self.assertTrue(all("diff" in line for line in show_lines))
        fmt_lines = [line for line in proc.stdout.splitlines()
                     if "diff" in line and "-l format" in line]
        self.assertTrue(any("-a 'text json'" in line
                            for line in fmt_lines))


class TestReport(DoctorTestCase):
    def report_json(self, *args):
        proc = run_cli("report", "--format", "json", *args)
        return proc, json.loads(proc.stdout)

    def test_json_slots_matrix_and_recommended(self):
        a = self.write_json("slot1.json", VALID_SAVE)
        changed = dict(VALID_SAVE, coins=999, extra_key=True)
        b = self.write_json("slot2.json", changed)
        schema = self.write_json("schema.json", SCHEMA)
        proc, report = self.report_json(a, b, "--schema", schema)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["command"], "report")
        self.assertEqual(len(report["slots"]), 2)
        slot = report["slots"][0]
        self.assertEqual(slot["index"], 1)
        self.assertTrue(slot["parse_ok"])
        self.assertEqual(slot["version"], 2)
        self.assertEqual(slot["errors"], 0)
        self.assertTrue(slot["schema_pass"])
        self.assertEqual(slot["schema_errors"], 0)
        self.assertEqual(slot["verdict"], "viable")
        self.assertEqual(report["matrix"], [[0, 2], [2, 0]])
        pair = report["pairs"][0]
        self.assertTrue(pair["comparable"])
        self.assertFalse(pair["identical"])
        self.assertEqual(pair["changed"], 1)
        self.assertEqual(pair["added"], 1)
        self.assertEqual(pair["total_changes"], 2)
        self.assertIn(report["recommended"],
                      (str(a), str(b)))
        self.assertEqual(report["summary"]["slots"], 2)
        self.assertEqual(report["summary"]["pairs_total"], 1)
        self.assertEqual(report["summary"]["pairs_comparable"], 1)

    def test_text_matrix_and_no_values(self):
        secret = dict(VALID_SAVE)
        secret["player"] = {"name": "SECRET-NAME-XYZ", "hp": 80}
        a = self.write_json("slot1.json", secret)
        b = self.write_json("slot2.json", VALID_SAVE)
        before = hashlib.sha256(a.read_bytes()).hexdigest()
        proc = run_cli("report", a, b)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("SECRET-NAME-XYZ", proc.stdout)
        self.assertIn("change counts (row -> column):", proc.stdout)
        self.assertIn("recommended slot:", proc.stdout)
        self.assertIn("does not modify or restore", proc.stdout)
        self.assertIn("summary: 2 slot(s)", proc.stdout)
        self.assertEqual(hashlib.sha256(a.read_bytes()).hexdigest(),
                         before)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_html_report(self):
        a = self.write_json("slot<script>.json", VALID_SAVE)
        b = self.write_json("slot2.json", dict(VALID_SAVE, coins=1))
        proc = run_cli("report", a, b, "--format", "html")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("slot report", proc.stdout)
        self.assertIn("Pairwise change counts", proc.stdout)
        self.assertIn('class="matrix"', proc.stdout)
        self.assertIn("&lt;script&gt;", proc.stdout)
        self.assertNotIn("<script>", proc.stdout)
        self.assertNotIn("http://", proc.stdout)
        self.assertNotIn("https://", proc.stdout)
        self.assertNotIn("Ada", proc.stdout)

    def test_directory_scan_and_schema_auto_excluded(self):
        self.write_json("slots/slot1.json", VALID_SAVE)
        self.write_json("slots/slot2.json", dict(VALID_SAVE, coins=1))
        self.write("slots/notes.txt", "ignore me")
        schema = self.write_json("slots/schema.json", SCHEMA)
        proc, report = self.report_json(
            self.dir / "slots", "--schema", schema)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["slots"], 2)
        self.assertEqual(report["summary"]["directories_scanned"], 1)
        self.assertEqual(report["summary"]["discovered_files"], 2)
        proc, report = self.report_json(
            self.dir / "slots", "--schema", schema,
            "--exclude", "slot2.json")
        self.assertEqual(report["summary"]["slots"], 1)
        self.assertEqual(report["pairs"], [])
        self.assertEqual(report["matrix"], [[0]])

    def test_no_viable_exit_1_and_uncomparable_pair(self):
        bad = self.write("bad.json", '{"version": 2,')
        also_bad = self.write("bad2.json", "not json")
        proc, report = self.report_json(bad, also_bad)
        self.assertEqual(proc.returncode, 1)
        self.assertIsNone(report["recommended"])
        self.assertEqual(report["matrix"], [[None, None], [None, None]])
        self.assertFalse(report["pairs"][0]["comparable"])
        self.assertIsNone(report["pairs"][0]["total_changes"])
        self.assertEqual(report["summary"]["unusable"], 2)
        self.assertFalse(report["slots"][0]["parse_ok"])
        self.assertIsNone(report["slots"][0]["version"])

    def test_config_keys_and_bad_format(self):
        a = self.write_json("slot1.json", VALID_SAVE)
        schema = self.write_json("schema.json", SCHEMA)
        config = self.write_json("config.json", {
            "format": "json", "schema": "schema.json",
            "max_files": 10})
        proc = run_cli("report", a, "--config", config)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["slots"][0]["schema_pass"])
        bad_config = self.write_json("bad-config.json", {"top": 3})
        proc = run_cli("report", a, "--config", bad_config)
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("report", a, "--format", "github")
        self.assertEqual(proc.returncode, 2)
        proc = run_cli("report", self.dir / "missing.json")
        self.assertEqual(proc.returncode, 2)

    def test_cfg_tres_versions_and_checksum(self):
        cfg = self.write("settings.cfg", VALID_CFG)
        tres = self.write("player.tres", VALID_TRES)
        save = self.write_json("slot1.json", VALID_SAVE)
        digest = hashlib.sha256(save.read_bytes()).hexdigest()
        self.write("slot1.json.sha256", "%s  slot1.json\n" % digest)
        proc, report = self.report_json(cfg, tres, save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        versions = [s["version"] for s in report["slots"]]
        self.assertEqual(versions, [2, 2, 2])
        self.assertEqual(report["slots"][2]["checksum"]["status"],
                         "match")
        self.assertNotIn(digest, proc.stdout)

    def test_max_files_cap(self):
        a = self.write_json("slot1.json", VALID_SAVE)
        b = self.write_json("slot2.json", VALID_SAVE)
        proc = run_cli("report", a, b, "--max-files", "1")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("too many", proc.stderr)

    def test_pair_counts_match_diff_summary(self):
        # The count-only pair matrix must agree with a full diff
        # summary for the same pair, in both directions.
        a = self.write_json("slot1.json", {
            "version": 2, "player": {"hp": 80, "flag": True},
            "bag": [1, {"id": 2}], "gone": "x", "empty": {}})
        b = self.write_json("slot2.json", {
            "version": 3, "player": {"hp": 75, "flag": 1},
            "bag": [1, {"id": 2}, 9], "fresh": [1, 2],
            "empty": {}})
        proc, report = self.report_json(a, b)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(len(report["pairs"]), 1)
        pair = report["pairs"][0]
        self.assertEqual((pair["a"], pair["b"]), (1, 2))
        diff = run_cli("diff", "--format", "json", a, b)
        summary = json.loads(diff.stdout)["summary"]
        for key in ("added", "removed", "changed",
                    "type_changed", "unchanged", "total_changes"):
            self.assertEqual(pair[key], summary[key], key)
        self.assertEqual(report["matrix"],
                         [[0, pair["total_changes"]],
                          [pair["total_changes"], 0]])

    def test_pair_counts_unsorted_nested_keys(self):
        # Count-only mode visits dict keys unsorted; the counters
        # must still match a full diff exactly, including nested
        # dicts with case-varied keys and every change kind.
        a = self.write_json("slot1.json", {
            "Zeta": {"b": 1, "A": [1, {"y": 2, "x": 3}], "gone": None},
            "alpha": {"hp": 80, "flag": True},
            "Mid": [1, 2, 3]})
        b = self.write_json("slot2.json", {
            "alpha": {"flag": 1, "hp": 75, "new": "s"},
            "Mid": [1, 9, 3, 4],
            "Zeta": {"A": [1, {"x": 3, "y": 5}], "b": "one"},
            "fresh": {"deep": [True]}})
        proc, report = self.report_json(a, b)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        pair = report["pairs"][0]
        diff = run_cli("diff", "--format", "json", a, b)
        summary = json.loads(diff.stdout)["summary"]
        for key in ("added", "removed", "changed",
                    "type_changed", "unchanged", "total_changes"):
            self.assertEqual(pair[key], summary[key], key)
        self.assertGreater(pair["total_changes"], 0)

    def test_completion_report(self):
        for shell in ("bash", "zsh"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("report", proc.stdout, shell)
            self.assertIn("text json html", proc.stdout, shell)
        proc = run_cli("completion", "fish")
        self.assertIn("__fish_seen_subcommand_from report", proc.stdout)
        fmt_lines = [line for line in proc.stdout.splitlines()
                     if "report" in line and "-l format" in line]
        self.assertTrue(any("-a 'text json html'" in line
                            for line in fmt_lines))



class TestCloudCheck(DoctorTestCase):
    def cloud_json(self, *args):
        proc = run_cli("cloud-check", "--format", "json", *args)
        return proc, json.loads(proc.stdout)

    def pair(self, report, rel):
        for item in report["pairs"]:
            if item["relative_path"] == rel:
                return item
        self.fail("no pair %r in %r" % (rel, report["pairs"]))

    def set_mtime(self, path, when):
        os.utime(path, (when, when))

    def test_identical_folders_exit_0_including_binary(self):
        secret = dict(VALID_SAVE)
        secret["player"] = {"name": "SECRET-NAME-XYZ", "hp": 80}
        self.write_json("local/save.json", secret)
        self.write_json("cloud/save.json", secret)
        self.write("local/sub/blob.bin", b"\x00\x01\x02")
        self.write("cloud/sub/blob.bin", b"\x00\x01\x02")
        digest = hashlib.sha256(
            (self.dir / "local/save.json").read_bytes()).hexdigest()
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["command"], "cloud-check")
        self.assertEqual(report["summary"]["pairs"], 2)
        self.assertEqual(report["summary"]["identical"], 2)
        self.assertEqual(report["summary"]["conflicts"], 0)
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "either")
        self.assertEqual(report["summary"]["unsupported"], 2)
        save = self.pair(report, "save.json")
        self.assertTrue(save["hash_equal"])
        self.assertEqual(save["safer_side"], "either")
        self.assertEqual(save["local"]["version"], 2)
        self.assertTrue(save["local"]["valid"])
        blob = self.pair(report, "sub/blob.bin")
        self.assertEqual(blob["local"]["parse_status"], "unsupported")
        self.assertFalse(blob["local"]["valid"])
        self.assertNotIn("SECRET-NAME-XYZ", proc.stdout)
        self.assertNotIn(digest, proc.stdout)

    def test_differing_newer_cloud_schema_and_overwrite_counts(self):
        local = self.write_json("local/save.json", VALID_SAVE)
        changed = json.loads(json.dumps(VALID_SAVE))
        changed["coins"] = 999
        changed["extra_key"] = True
        cloud = self.write_json("cloud/save.json", changed)
        schema = self.write_json("schema.json", SCHEMA)
        self.set_mtime(local, 1700000000)
        self.set_mtime(cloud, 1700003600)
        before = (hashlib.sha256(local.read_bytes()).hexdigest(),
                  hashlib.sha256(cloud.read_bytes()).hexdigest(),
                  local.stat().st_mtime, cloud.stat().st_mtime)
        proc, report = self.cloud_json(
            self.dir / "local", self.dir / "cloud",
            "--schema", schema)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["status"], "differs")
        self.assertFalse(pair["hash_equal"])
        self.assertEqual(pair["newer_side"], "cloud")
        self.assertEqual(pair["mtime_delta_seconds"], 3600)
        self.assertEqual(pair["safer_side"], "cloud")
        self.assertTrue(pair["local"]["schema_pass"])
        # extra_key is an unknown-key warning, not an error.
        self.assertTrue(pair["cloud"]["schema_pass"])
        self.assertEqual(pair["diff_counts"]["added"], 1)
        self.assertEqual(pair["diff_counts"]["changed"], 1)
        self.assertEqual(
            pair["keep_local_overwrites"]["key_paths"], 2)
        self.assertEqual(
            pair["keep_local_overwrites"]["only_in_other"], 1)
        self.assertEqual(
            pair["keep_cloud_overwrites"]["key_paths"], 1)
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "cloud")
        self.assertNotIn("Ada", proc.stdout)
        after = (hashlib.sha256(local.read_bytes()).hexdigest(),
                 hashlib.sha256(cloud.read_bytes()).hexdigest(),
                 local.stat().st_mtime, cloud.stat().st_mtime)
        self.assertEqual(before, after)
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("nothing is synced", proc.stdout)
        self.assertIn("warning: keeping local overwrites 2 key "
                      "path(s)", proc.stdout)
        self.assertNotIn("Ada", proc.stdout)

    def test_newer_corrupt_loses_to_older_valid(self):
        local = self.write_json("local/save.json", VALID_SAVE)
        cloud = self.write("cloud/save.json", '{"version": 2,')
        self.set_mtime(local, 1700000000)
        self.set_mtime(cloud, 1700007200)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["newer_side"], "cloud")
        self.assertEqual(pair["cloud"]["parse_status"], "failed")
        self.assertEqual(pair["safer_side"], "local")
        self.assertTrue(any("recency does not outweigh" in reason
                            for reason in pair["reasons"]))
        self.assertTrue(pair["keep_local_overwrites"]["whole_file"])
        self.assertIsNone(pair["diff_counts"])

    def test_version_and_mtime_conflict_is_unclear(self):
        local = self.write_json(
            "local/save.json", dict(VALID_SAVE, version=3))
        cloud = self.write_json("cloud/save.json", VALID_SAVE)
        self.set_mtime(local, 1700000000)
        self.set_mtime(cloud, 1700003600)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["version_delta"], -1)
        self.assertEqual(pair["safer_side"], "unclear")
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "unclear")

    def test_one_sided_files_are_unclear_and_whole_file_risk(self):
        self.write_json("local/only_local.json", VALID_SAVE)
        self.write_json("cloud/only_cloud.json", VALID_SAVE)
        self.write_json("local/save.json", VALID_SAVE)
        self.write_json("cloud/save.json", VALID_SAVE)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["summary"]["local_only"], 1)
        self.assertEqual(report["summary"]["cloud_only"], 1)
        local_pair = self.pair(report, "only_local.json")
        self.assertEqual(local_pair["safer_side"], "unclear")
        self.assertIsNone(local_pair["cloud"])
        self.assertTrue(
            local_pair["keep_cloud_overwrites"]["whole_file"])
        self.assertTrue(any("deleted on purpose" in reason
                            for reason in local_pair["reasons"]))
        cloud_pair = self.pair(report, "only_cloud.json")
        self.assertTrue(
            cloud_pair["keep_local_overwrites"]["whole_file"])
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "unclear")

    def test_identical_corrupt_copies_still_exit_1(self):
        self.write("local/save.json", "not json SECRET")
        self.write("cloud/save.json", "not json SECRET")
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["status"], "identical")
        self.assertEqual(pair["safer_side"], "either")
        self.assertGreater(report["summary"]["errors"], 0)
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "unclear")
        self.assertNotIn("SECRET", proc.stdout)

    def test_schema_failure_and_schema_inside_folder_excluded(self):
        self.write_json("local/save.json", VALID_SAVE)
        bad = json.loads(json.dumps(VALID_SAVE))
        bad["player"]["hp"] = -5
        self.write_json("cloud/save.json", bad)
        schema = self.write_json("local/schema.json", SCHEMA)
        proc, report = self.cloud_json(
            self.dir / "local", self.dir / "cloud",
            "--schema", schema)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertEqual([p["relative_path"] for p in report["pairs"]],
                         ["save.json"])
        self.assertEqual(report["summary"]["protected_skipped"], 1)
        pair = report["pairs"][0]
        self.assertFalse(pair["cloud"]["schema_pass"])
        self.assertGreater(pair["cloud"]["schema_errors"], 0)
        self.assertEqual(pair["safer_side"], "local")

    def test_checksum_mismatch_makes_side_invalid(self):
        local = self.write_json("local/save.json", VALID_SAVE)
        self.write_json("cloud/save.json",
                        dict(VALID_SAVE, coins=1))
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        for side in ("local", "cloud"):
            self.write("%s/save.json.sha256" % side,
                       "%s  save.json\n" % digest)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["local"]["checksum"]["status"], "match")
        self.assertEqual(pair["cloud"]["checksum"]["status"],
                         "mismatch")
        self.assertEqual(pair["safer_side"], "local")
        self.assertEqual(
            self.pair(report, "save.json.sha256")["status"],
            "identical")
        self.assertNotIn(digest, proc.stdout)

    def test_single_file_pair_and_empty_folders(self):
        local = self.write_json("a.json", VALID_SAVE)
        cloud = self.write_json("b.json", dict(VALID_SAVE, coins=2))
        self.set_mtime(local, 1700000000)
        self.set_mtime(cloud, 1700003600)
        proc, report = self.cloud_json(local, cloud)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(report["pairs"]), 1)
        self.assertEqual(report["pairs"][0]["relative_path"], "a.json")
        self.assertEqual(report["pairs"][0]["safer_side"], "cloud")
        same = self.write_json("c.json", VALID_SAVE)
        proc, report = self.cloud_json(local, same)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        (self.dir / "empty_local").mkdir()
        (self.dir / "empty_cloud").mkdir()
        proc, report = self.cloud_json(self.dir / "empty_local",
                                       self.dir / "empty_cloud")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(report["summary"]["pairs"], 0)
        self.write_json("empty_cloud/save.json", VALID_SAVE)
        proc, report = self.cloud_json(self.dir / "empty_local",
                                       self.dir / "empty_cloud")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["summary"]["cloud_only"], 1)

    def test_usage_errors(self):
        self.write_json("local/save.json", VALID_SAVE)
        (self.dir / "cloud").mkdir()
        file_path = self.write_json("single.json", VALID_SAVE)
        cases = [
            (self.dir / "local", file_path),
            (self.dir / "local", self.dir / "local"),
            (self.dir / "local", self.dir / "local" / "inner"),
            (self.dir / "missing", self.dir / "cloud"),
            (self.dir / "local", self.dir / "cloud",
             "--max-files", "0"),
            (self.dir / "local", self.dir / "cloud",
             "--exclude", "!save.json"),
            (self.dir / "local", self.dir / "cloud",
             "--format", "github"),
        ]
        (self.dir / "local" / "inner").mkdir()
        for args in cases:
            proc = run_cli("cloud-check", *args)
            self.assertEqual(proc.returncode, 2, args)
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud", "--max-total-mb",
                       "0.000001")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("over the", proc.stderr)
        # max-files counts pairs across both sides.
        self.write_json("cloud/other.json", VALID_SAVE)
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud", "--max-files", "1")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("too many files", proc.stderr)

    def test_hidden_exclude_and_symlink(self):
        self.write_json("local/save.json", VALID_SAVE)
        self.write_json("cloud/save.json", VALID_SAVE)
        self.write_json("local/.hidden.json", VALID_SAVE)
        self.write_json("cloud/.hidden.json", VALID_SAVE)
        self.write_json("local/.git/inner.json", VALID_SAVE)
        self.write_json("cloud/.git/inner.json", VALID_SAVE)
        self.write("local/skip.tmp", "x")
        self.write("cloud/skip.tmp", "y")
        proc, report = self.cloud_json(
            self.dir / "local", self.dir / "cloud",
            "--exclude", "*.tmp")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual([p["relative_path"] for p in report["pairs"]],
                         ["save.json"])
        self.assertGreaterEqual(report["summary"]["hidden_skipped"],
                                2)
        proc, report = self.cloud_json(
            self.dir / "local", self.dir / "cloud",
            "--include-hidden", "--exclude", "*.tmp")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        rels = [p["relative_path"] for p in report["pairs"]]
        self.assertIn(".hidden.json", rels)
        self.assertNotIn(".git/inner.json", rels)
        try:
            os.symlink(self.dir / "local/save.json",
                       self.dir / "local/link.json")
            os.symlink(self.dir / "cloud/save.json",
                       self.dir / "cloud/link.json")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        proc, report = self.cloud_json(
            self.dir / "local", self.dir / "cloud",
            "--exclude", "*.tmp")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        link = self.pair(report, "link.json")
        self.assertEqual(link["local"]["kind"], "symlink")
        self.assertEqual(link["local"]["parse_status"],
                         "not_checked")
        self.assertIsNone(link["hash_equal"])
        self.assertEqual(link["status"], "differs")
        self.assertEqual(link["safer_side"], "unclear")
        self.assertTrue(all("not followed" in reason
                            for reason in link["reasons"]))
        self.assertNotIn("neither copy parses cleanly",
                         " ".join(link["reasons"]))

    def test_symlink_vs_regular_file_is_unclear(self):
        # A symlink is recorded but never followed, so the regular
        # file opposite it must not win as "the only copy that
        # parses": the link target was not checked at all.
        local_a = self.write_json("local/a.json", VALID_SAVE)
        cloud_b = self.write_json("cloud/b.json", VALID_SAVE)
        self.write("local/c.json", '{"version": 2,')
        targets = {}
        for name in ("a", "b", "c"):
            targets[name] = self.write_json(
                "target-%s.json" % name,
                dict(VALID_SAVE, coins=999))
        try:
            os.symlink(targets["a"], self.dir / "cloud/a.json")
            os.symlink(targets["b"], self.dir / "local/b.json")
            os.symlink(targets["c"], self.dir / "cloud/c.json")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        # The links are newer than the regular files; recency must
        # not turn into a claim about errors the link does not have.
        self.set_mtime(local_a, 1700000000)
        self.set_mtime(cloud_b, 1700000000)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "unclear")
        for rel, link_side in (("a.json", "cloud"),
                               ("b.json", "local"),
                               ("c.json", "cloud")):
            pair = self.pair(report, rel)
            self.assertEqual(pair["status"], "differs", rel)
            self.assertIsNone(pair["hash_equal"], rel)
            self.assertEqual(pair[link_side]["kind"], "symlink", rel)
            self.assertEqual(pair[link_side]["parse_status"],
                             "not_checked", rel)
            self.assertEqual(pair[link_side]["errors"], 0, rel)
            self.assertEqual(pair["safer_side"], "unclear", rel)
            reasons = " ".join(pair["reasons"])
            self.assertIn("not followed", reasons, rel)
            self.assertIn("target contents were not checked",
                          reasons, rel)
            self.assertNotIn("only the", reasons, rel)
            self.assertNotIn("its errors", reasons, rel)
            self.assertNotIn("neither copy parses cleanly",
                             reasons, rel)

    def test_non_regular_vs_regular_file_is_unclear(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFOs not available")
        self.write_json("local/save.json", VALID_SAVE)
        (self.dir / "cloud").mkdir()
        try:
            os.mkfifo(self.dir / "cloud/save.json")
        except (OSError, NotImplementedError):
            self.skipTest("FIFOs not available")
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        pair = self.pair(report, "save.json")
        self.assertEqual(pair["cloud"]["kind"], "other")
        self.assertEqual(pair["cloud"]["parse_status"],
                         "not_checked")
        self.assertEqual(pair["safer_side"], "unclear")
        self.assertEqual(report["summary"]["overall_safer_side"],
                         "unclear")
        reasons = " ".join(pair["reasons"])
        self.assertIn("not a regular file", reasons)
        self.assertIn("not read", reasons)
        self.assertNotIn("only the", reasons)
        self.assertNotIn("its errors", reasons)

    def test_case_variant_paths_flagged(self):
        self.write_json("local/Save.json", VALID_SAVE)
        self.write_json("cloud/save.json", VALID_SAVE)
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(report["summary"]["pairs"], 2)
        for pair in report["pairs"]:
            self.assertTrue(pair["case_variant"], pair)
            self.assertTrue(any("letter case" in reason
                                for reason in pair["reasons"]))

    def test_cfg_tres_versions(self):
        self.write("local/settings.cfg", VALID_CFG)
        self.write("cloud/settings.cfg", VALID_CFG)
        self.write("local/player.tres", VALID_TRES)
        self.write("cloud/player.tres",
                   VALID_TRES.replace("hp = 80", "hp = 81"))
        proc, report = self.cloud_json(self.dir / "local",
                                       self.dir / "cloud")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(
            self.pair(report, "settings.cfg")["local"]["version"], 2)
        tres = self.pair(report, "player.tres")
        self.assertEqual(tres["local"]["version"], 2)
        self.assertEqual(tres["diff_counts"]["changed"], 1)
        self.assertNotIn("Ada", proc.stdout)

    def test_config_keys(self):
        self.write_json("local/save.json", VALID_SAVE)
        self.write_json("cloud/save.json", VALID_SAVE)
        schema = self.write_json("schema.json", SCHEMA)
        config = self.write_json("config.json", {
            "format": "json", "schema": "schema.json",
            "max_files": 10})
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud", "--config", config)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["pairs"][0]["local"]["schema_pass"])
        bad = self.write_json("bad-config.json", {"top": 3})
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud", "--config", bad)
        self.assertEqual(proc.returncode, 2)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_html_and_completion(self):
        self.write_json("local/save<script>.json", VALID_SAVE)
        self.write_json("cloud/save<script>.json",
                        dict(VALID_SAVE, coins=1))
        proc = run_cli("cloud-check", self.dir / "local",
                       self.dir / "cloud", "--format", "html")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("cloud conflict report", proc.stdout)
        self.assertIn("&lt;script&gt;", proc.stdout)
        self.assertNotIn("<script>", proc.stdout)
        self.assertNotIn("http://", proc.stdout)
        self.assertNotIn("https://", proc.stdout)
        self.assertNotIn("Ada", proc.stdout)
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("cloud-check", proc.stdout, shell)
        proc = run_cli("completion", "fish")
        fmt_lines = [line for line in proc.stdout.splitlines()
                     if "cloud-check" in line and "-l format" in line]
        self.assertTrue(any("-a 'text json html'" in line
                            for line in fmt_lines))


class TestWatch(DoctorTestCase):
    """check --watch: poll, debounce, re-run on change."""

    def start_watch(self, *args):
        proc = subprocess.Popen(
            [sys.executable, str(CLI), "check",
             *[str(a) for a in args]],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # One reader thread per pipe: select() does not work on
        # pipes on Windows.
        proc._watch_streams = []
        for pipe in (proc.stdout, proc.stderr):
            buf = bytearray()
            reader = threading.Thread(
                target=self._pump, args=(pipe, buf), daemon=True)
            reader.start()
            proc._watch_streams.append((buf, reader))
        self.addCleanup(self._stop, proc)
        return proc

    @staticmethod
    def _pump(pipe, buf):
        while True:
            chunk = os.read(pipe.fileno(), 4096)
            if not chunk:
                break
            buf += chunk

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for _buf, reader in proc._watch_streams:
            reader.join(10)
        proc.stdout.close()
        proc.stderr.close()

    def read_until(self, proc, needle, timeout=30):
        # Waiting for the first summary line, instead of sleeping a
        # fixed time, keeps the modify-after-start steps race-free
        # on slow machines.
        buf, reader = proc._watch_streams[0]
        deadline = time.time() + timeout
        while needle.encode() not in bytes(buf) and reader.is_alive():
            if time.time() > deadline:
                raise AssertionError(
                    "timed out waiting for %r; got %r"
                    % (needle, bytes(buf)))
            time.sleep(0.01)
        return bytes(buf).decode("utf-8", "replace")

    def finish(self, proc, timeout=30):
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AssertionError("watch process did not exit")
        texts = []
        for buf, reader in proc._watch_streams:
            reader.join(10)
            texts.append(bytes(buf).decode("utf-8", "replace"))
        return (proc.returncode, *texts)

    def test_max_runs_one_valid_and_corrupt(self):
        good = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("check", good, "--watch", "--watch-max-runs", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("watch: run 1", proc.stdout)
        self.assertEqual(proc.stdout.count("watch: run"), 1)
        bad = self.write("bad.json", '{"version": 2,')
        proc = run_cli("check", bad, "--watch", "--watch-max-runs", "1")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("PROBLEMS", proc.stdout)

    def test_change_triggers_second_run(self):
        save = self.write_json("save.json", VALID_SAVE)
        proc = self.start_watch(save, "--watch", "--watch-interval",
                                "0.05", "--watch-max-runs", "2")
        self.read_until(proc, "summary:")
        save.write_text('{"version": 2,', encoding="utf-8")
        code, out, err = self.finish(proc)
        self.assertEqual(code, 1, out + err)  # last run's exit code
        self.assertEqual(out.count("watch: run"), 2)
        self.assertIn("OK", out)
        self.assertIn("PROBLEMS", out)

    def test_partial_writes_are_debounced(self):
        save = self.write_json("save.json", VALID_SAVE)
        proc = self.start_watch(save, "--watch", "--watch-interval",
                                "0.3", "--watch-max-runs", "2")
        self.read_until(proc, "summary:")
        # Simulate a game writing the save in chunks: intermediate
        # states are truncated JSON and must not be reported.
        chunks = ['{"version": 2, "coins": 1',
                  '{"version": 2, "coins": 15',
                  '{"version": 2, "coins": 150, "level": ',
                  '{"version": 2, "coins": 150, "level": 3}']
        for chunk in chunks:
            save.write_text(chunk, encoding="utf-8")
            time.sleep(0.1)
        code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(out.count("watch: run"), 2)
        self.assertNotIn("PROBLEMS", out)

    def test_directory_watch_sees_new_file(self):
        self.write_json("saves/a.json", VALID_SAVE)
        proc = self.start_watch(self.dir / "saves", "--watch",
                                "--watch-interval", "0.05",
                                "--watch-max-runs", "2")
        self.read_until(proc, "summary:")
        self.write_json("saves/b.json", VALID_SAVE)
        code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertIn("2 file(s)", out)
        self.assertIn("2 discovered in directories", out)

    def test_deleted_file_reports_and_keeps_watching(self):
        save = self.write_json("save.json", VALID_SAVE)
        proc = self.start_watch(save, "--watch", "--watch-interval",
                                "0.05", "--watch-max-runs", "2")
        self.read_until(proc, "summary:")
        save.unlink()
        code, out, err = self.finish(proc)
        self.assertEqual(code, 2, out + err)
        self.assertIn("watch: error:", err)
        self.assertEqual(out.count("watch: run"), 2)

    @unittest.skipIf(os.name == "nt", "SIGINT cannot be sent on Windows")
    def test_ctrl_c_exits_zero(self):
        save = self.write_json("save.json", VALID_SAVE)
        proc = self.start_watch(save, "--watch", "--watch-interval",
                                "0.05")
        self.read_until(proc, "summary:")
        proc.send_signal(signal.SIGINT)
        code, out, err = self.finish(proc)
        self.assertEqual(code, 0, out + err)
        self.assertIn("watch: stopped", err)

    def test_json_watch_run_field(self):
        save = self.write_json("save.json", VALID_SAVE)
        proc = run_cli("check", save, "--format", "json", "--watch",
                       "--watch-max-runs", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["watch_run"], 1)
        proc = run_cli("check", save, "--format", "json")
        self.assertNotIn("watch_run", json.loads(proc.stdout))

    def test_values_never_printed(self):
        save = self.write_json(
            "save.json",
            dict(VALID_SAVE, secret="hunter2-secret-value"))
        proc = run_cli("check", save, "--watch", "--watch-max-runs", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("hunter2-secret-value", proc.stdout)

    def test_watch_is_cli_only(self):
        save = self.write_json("save.json", VALID_SAVE)
        for key, value in (("watch", True), ("watch_interval", 1),
                           ("watch_max_runs", 2)):
            config = self.write_json("config.json", {key: value})
            proc = run_cli("check", save, "--config", config,
                           "--watch-max-runs", "1")
            self.assertEqual(proc.returncode, 2, key)

    def test_invalid_combinations(self):
        save = self.write_json("save.json", VALID_SAVE)
        cases = [
            (save, "--watch-interval", "0.5"),          # needs --watch
            (save, "--watch-max-runs", "2"),            # needs --watch
            (save, "--watch", "--watch-interval", "0"),
            (save, "--watch", "--watch-interval", "-1"),
            (save, "--watch", "--watch-max-runs", "-1"),
            (save, "--watch", "--format", "sarif",
             "--watch-max-runs", "1"),
            (save, "--watch", "--format", "html",
             "--watch-max-runs", "1"),
            (save, "--watch", "--write-baseline",
             self.dir / "baseline.json", "--watch-max-runs", "1"),
        ]
        for args in cases:
            proc = run_cli("check", *args)
            self.assertEqual(proc.returncode, 2, args)
        self.assertFalse((self.dir / "baseline.json").exists())

    def test_missing_file_still_usage_error(self):
        proc = run_cli("check", self.dir / "nope.json", "--watch",
                       "--watch-max-runs", "1")
        self.assertEqual(proc.returncode, 2)

    def test_completion_watch(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("watch", proc.stdout, shell)
            self.assertIn("watch-interval", proc.stdout, shell)
            self.assertIn("watch-max-runs", proc.stdout, shell)


class TestWindowsCompat(DoctorTestCase):
    """Windows fixes that POSIX cannot exercise natively.

    A sitecustomize shim in the child process simulates the Windows
    behaviours (normcase case folding, FILE_ATTRIBUTE_HIDDEN,
    transient PermissionError from os.replace); the CLI itself is
    still exercised black-box through subprocess.
    """

    SHIM = """
import os
_mode = os.environ.get("GSD_TEST_PATCH", "")
if _mode == "normcase":
    os.path.normcase = lambda p: p.lower().replace("\\\\", "/")
elif _mode == "hidden":
    _orig_scandir = os.scandir

    class _Stat:
        def __init__(self, st, attrs):
            self._st = st
            self.st_file_attributes = attrs

        def __getattr__(self, name):
            return getattr(self._st, name)

    class _Entry:
        def __init__(self, entry):
            self._entry = entry
            self.name = entry.name
            self.path = entry.path

        def is_symlink(self):
            return self._entry.is_symlink()

        def is_dir(self, follow_symlinks=True):
            return self._entry.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, follow_symlinks=True):
            return self._entry.is_file(follow_symlinks=follow_symlinks)

        def stat(self, follow_symlinks=True):
            attrs = 0x2 if self.name in ("secret.json", "vault") else 0
            return _Stat(self._entry.stat(
                follow_symlinks=follow_symlinks), attrs)

    class _Scan:
        def __init__(self, path):
            self._path = path

        def __enter__(self):
            with _orig_scandir(self._path) as it:
                return iter([_Entry(e) for e in it])

        def __exit__(self, *exc):
            return False

    os.scandir = lambda path=".": _Scan(path)
elif _mode == "replace":
    _orig_replace = os.replace
    _fails = [int(os.environ.get("GSD_TEST_REPLACE_FAILS", "2"))]

    def _replace(src, dst):
        if _fails[0] > 0:
            _fails[0] -= 1
            raise PermissionError("simulated transient lock")
        return _orig_replace(src, dst)

    os.replace = _replace
"""

    def run_patched(self, mode, *args, cwd=None, extra_env=None):
        shim_dir = self.dir / "shim"
        shim_dir.mkdir(exist_ok=True)
        (shim_dir / "sitecustomize.py").write_text(
            self.SHIM, encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(shim_dir)
        env["GSD_TEST_PATCH"] = mode
        env.update(extra_env or {})
        return subprocess.run(
            [sys.executable, str(CLI), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            cwd=cwd, env=env)

    def names(self, report):
        return [Path(f["path"]).name for f in report["files"]]

    def test_legacy_console_encoding_does_not_crash(self):
        save = self.write_json("한글세이브.json", VALID_SAVE)
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        proc = subprocess.run(
            [sys.executable, str(CLI), "check", "--format", "json",
             str(save)],
            capture_output=True, timeout=60, env=env)
        self.assertEqual(proc.returncode, 0,
                         proc.stderr.decode("utf-8", "replace"))
        report = json.loads(proc.stdout.decode("utf-8"))
        self.assertIn("한글세이브.json", report["files"][0]["path"])
        proc = subprocess.run(
            [sys.executable, str(CLI), "check",
             str(self.dir / "없는파일.json")],
            capture_output=True, timeout=60, env=env)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("없는파일.json", proc.stderr.decode("utf-8"))

    def test_skip_dirs_case_insensitive(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        for skip in (".GODOT", ".Git", ".HG", ".Svn"):
            self.write_json("saves/%s/inner.json" % skip, VALID_SAVE)
        for extra in ((), ("--include-hidden",)):
            proc, report = self.check_json(*(extra + (root,)))
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertEqual(self.names(report), ["save.json"])

    def test_windows_hidden_attribute_excluded(self):
        root = self.dir / "saves"
        self.write_json("saves/save.json", VALID_SAVE)
        self.write_json("saves/secret.json", VALID_SAVE)
        self.write_json("saves/vault/inner.json", VALID_SAVE)
        proc = self.run_patched(
            "hidden", "check", "--format", "json", root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.names(json.loads(proc.stdout)),
                         ["save.json"])
        proc = self.run_patched(
            "hidden", "check", "--format", "json",
            "--include-hidden", root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(sorted(self.names(json.loads(proc.stdout))),
                         ["inner.json", "save.json", "secret.json"])

    def test_baseline_key_normcase(self):
        save = json.loads(json.dumps(VALID_SAVE))
        save["player"]["hp"] = -1
        self.write_json("save.json", save)
        self.write_json("schema.json", SCHEMA)
        self.write_json("base.json", {
            "tool": "godot-save-doctor", "version": "0.5.1",
            "findings": [{"path": "Save.json", "code": "GSD022",
                          "key": "player.hp", "severity": "error"}]})
        proc = self.run_patched(
            "normcase", "check", "--format", "json", "save.json",
            "--schema", "schema.json", "--baseline", "base.json",
            cwd=self.dir)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["summary"]["suppressed"], 1)
        self.assertEqual(report["summary"]["errors"], 0)

    def test_replace_retries_transient_lock(self):
        save = self.write_json("save.json", V1_SAVE)
        rules = self.write_json("rules.json", RULES)
        out = self.dir / "out.json"
        proc = self.run_patched(
            "replace", "migrate", save, "--rules", rules,
            "--output", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(
            json.loads(out.read_text(encoding="utf-8"))["version"], 2)
        # A lock that never clears still fails cleanly, writes
        # nothing, and leaves no temp file behind.
        out2 = self.dir / "out2.json"
        proc = self.run_patched(
            "replace", "migrate", save, "--rules", rules,
            "--output", out2,
            extra_env={"GSD_TEST_REPLACE_FAILS": "99"})
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertFalse(out2.exists())
        self.assertEqual(
            [p.name for p in self.dir.iterdir()
             if "godot-save-doctor-migrate" in p.name], [])


class TestMigrateBatch(DoctorTestCase):
    CHAIN = {
        "version_path": "version",
        "steps": [
            {"from": 1, "to": 2, "operations": [
                {"op": "rename", "from": "gold", "to": "coins"}]},
            {"from": 2, "to": 3, "operations": [
                {"op": "set_default", "path": "level", "value": 1}]},
        ],
    }

    def test_directory_preview_mixed_results(self):
        self.write_json("saves/a.json",
                        {"version": 1, "gold": 5, "secret": "SENTINEL"})
        self.write_json("saves/b.json", {"version": 2, "coins": 5})
        self.write_json("saves/c.json", {"version": 9})
        self.write("saves/bad.json", "not json")
        rules = self.write_json("rules.json", self.CHAIN)
        before = {p.name: p.read_bytes()
                  for p in (self.dir / "saves").iterdir()}
        proc = run_cli("migrate-batch", self.dir / "saves",
                       "--rules", rules)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("2 ok, 2 failed", proc.stdout)
        self.assertIn("preview only, nothing written", proc.stdout)
        self.assertNotIn("SENTINEL", proc.stdout)
        after = {p.name: p.read_bytes()
                 for p in (self.dir / "saves").iterdir()}
        self.assertEqual(before, after)

    def test_json_all_ok_exit_zero(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        b = self.write_json("b.json", {"version": 3, "coins": 5})
        rules = self.write_json("rules.json", self.CHAIN)
        proc = run_cli("migrate-batch", a, b, "--rules", rules,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["command"], "migrate-batch")
        self.assertTrue(report["preview"])
        self.assertEqual(report["summary"]["ok"], 2)
        self.assertEqual(report["files"][0]["from_version"], 1)
        self.assertEqual(report["files"][0]["to_version"], 3)
        self.assertGreater(report["files"][0]["applied"], 0)

    def test_single_step_rules_and_to_version(self):
        a = self.write_json("a.json", dict(V1_SAVE))
        rules = self.write_json("rules.json", RULES)
        proc = run_cli("migrate-batch", a, "--rules", rules,
                       "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        entry = json.loads(proc.stdout)["files"][0]
        self.assertEqual((entry["from_version"],
                          entry["to_version"]), (1, 2))
        proc = run_cli("migrate-batch", a, "--rules", rules,
                       "--to-version", "3")
        self.assertEqual(proc.returncode, 2)

    def test_schema_failure_marks_file(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        rules = self.write_json("rules.json", self.CHAIN)
        schema = self.write_json("schema.json", {
            "fields": {"coins": {"type": "string"}}})
        proc = run_cli("migrate-batch", a, "--rules", rules,
                       "--schema", schema)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("FAILED", proc.stdout)

    def test_rules_required_and_config(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        proc = run_cli("migrate-batch", a)
        self.assertEqual(proc.returncode, 2)
        self.write_json("rules.json", self.CHAIN)
        config = self.write_json("cfg.json", {"rules": "rules.json"})
        proc = run_cli("migrate-batch", a, "--config", config)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        bad = self.write_json("badcfg.json", {"output": "x.json"})
        proc = run_cli("migrate-batch", a, "--config", bad)
        self.assertEqual(proc.returncode, 2)

    def test_completion_lists_command(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("migrate-batch", proc.stdout)

    def test_fixture_gate_pass(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5,
                                       "secret": "SENTINEL"})
        b = self.write_json("b.json", {"version": 2, "coins": 5})
        rules = self.write_json("rules.json", self.CHAIN)
        schema = self.write_json("schema.json", {"fields": {
            "coins": {"type": "integer"},
            "level": {"type": "integer"}}})
        before = (a.read_bytes(), b.read_bytes())
        proc = run_cli("migrate-batch", a, b, "--rules", rules,
                       "--schema", schema, "--expect-versions", "1,2",
                       "--determinism-check", "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("SENTINEL", proc.stdout)
        report = json.loads(proc.stdout)
        gate = report["summary"]["gate"]
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["coverage"]["present"], [1, 2])
        self.assertEqual(gate["coverage"]["missing"], [])
        self.assertEqual(gate["coverage"]["by_version"],
                         {"1": 1, "2": 1})
        self.assertTrue(gate["determinism"]["stable"])
        self.assertEqual(gate["determinism"]["runs"], 2)
        self.assertEqual(gate["schema"]["passed"], 2)
        self.assertEqual([f["schema_status"] for f in report["files"]],
                         ["passed", "passed"])
        self.assertEqual([f["deterministic"] for f in report["files"]],
                         [True, True])
        self.assertEqual(before, (a.read_bytes(), b.read_bytes()))

    def test_fixture_gate_missing_coverage_fails(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        rules = self.write_json("rules.json", self.CHAIN)
        proc = run_cli("migrate-batch", a, "--rules", rules,
                       "--expect-versions", "1,2")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("missing [2]", proc.stdout)
        self.assertIn("gate: FAIL", proc.stdout)

    def test_fixture_gate_schema_and_unknown_version(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        bad = self.write("bad.json", "not json")
        rules = self.write_json("rules.json", self.CHAIN)
        schema = self.write_json("schema.json", {"fields": {
            "coins": {"type": "string"}}})
        proc = run_cli("migrate-batch", a, bad, "--rules", rules,
                       "--schema", schema, "--determinism-check",
                       "--format", "json")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        gate = json.loads(proc.stdout)["summary"]["gate"]
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["schema"]["failed"], 1)
        self.assertEqual(gate["schema"]["not_checked"], 1)
        self.assertEqual(gate["coverage"]["unknown_version"], 1)
        self.assertTrue(gate["determinism"]["stable"])

    def test_fixture_gate_config_and_bad_values(self):
        a = self.write_json("a.json", {"version": 1, "gold": 5})
        self.write_json("rules.json", self.CHAIN)
        config = self.write_json("cfg.json", {
            "rules": "rules.json", "expect_versions": [1],
            "determinism_check": True})
        proc = run_cli("migrate-batch", a, "--config", config)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("gate: PASS", proc.stdout)
        bad = self.write_json("badcfg.json", {
            "rules": "rules.json", "expect_versions": ["1"]})
        proc = run_cli("migrate-batch", a, "--config", bad)
        self.assertEqual(proc.returncode, 2)
        rules = self.dir / "rules.json"
        proc = run_cli("migrate-batch", a, "--rules", rules,
                       "--expect-versions", "1,,2")
        self.assertEqual(proc.returncode, 2)
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertIn("expect-versions", proc.stdout)
            self.assertIn("determinism-check", proc.stdout)


class TestLinearTimeParsing(DoctorTestCase):
    """Long runs that made a regex rescan the text from every
    position; run_cli would time out."""

    def test_long_runs(self):
        self.write("slashes.json", '{"a":"\\"' + "\\" * 1000000)
        self.write("blanks.tres",
                   "[gd_resource format=3]\n\n[resource" + " " * 1000000
                   + "x\nhp = 1\n")
        for name in ("slashes.json", "blanks.tres"):
            with self.subTest(name=name):
                proc = run_cli("check", self.dir / name)
                self.assertEqual(proc.returncode, 1, proc.stderr)


if __name__ == "__main__":
    unittest.main()


class TestFromNative(DoctorTestCase):
    DOC = {"type": "Dictionary", "args": [
        "s:version", 2,
        "s:pos", {"type": "Vector2", "args": [1.5, 2.5]},
        "s:name", "s:SENTINEL_NAME",
        "s:items", {"type": "Array", "args": [
            {"type": "Vector2i", "args": [3, 4]}]},
    ]}

    def test_schema_variant_and_fields(self):
        save = self.write_json("save.json", self.DOC)
        schema = self.write_json("schema.json", {
            "root_type": "object",
            "version": {"path": "version", "expected": 2},
            "fields": {
                "pos": {"type": "variant", "variant": "Vector2"},
                "name": {"type": "string"},
                "items": {"type": "array", "items": {
                    "type": "variant", "variant": "Vector2i"}},
            }})
        result = run_cli("check", "--schema", str(schema), str(save))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("SENTINEL_NAME", result.stdout)

    def test_malformed_wrapper_gsd042(self):
        bad = {"type": "Dictionary", "args": [
            "s:pos", {"type": "Vector2", "args": [1]},
            "s:evil", {"type": "Object", "args": []}]}
        save = self.write_json("save.json", bad)
        result = run_cli("check", str(save))
        self.assertEqual(result.returncode, 1)
        self.assertIn("GSD042", result.stdout)

    def test_plain_json_not_rewritten(self):
        save = self.write_json("save.json",
                               {"type": "Vector2", "args": [1, 2],
                                "extra": True})
        schema = self.write_json("schema.json", {"fields": {
            "type": {"type": "string"},
            "args": {"type": "array"}}})
        result = run_cli("check", "--schema", str(schema), str(save))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_diff_variant_type_change(self):
        old = self.write_json("old.json", self.DOC)
        new_doc = json.loads(json.dumps(self.DOC))
        new_doc["args"][3] = {"type": "Vector3", "args": [1.5, 2.5, 0]}
        new = self.write_json("new.json", new_doc)
        result = run_cli("diff", str(old), str(new))
        self.assertEqual(result.returncode, 1)
        self.assertIn("pos", result.stdout)
        self.assertIn("type-changed", result.stdout)
        self.assertNotIn("SENTINEL_NAME", result.stdout)

    def test_migrate_reencodes_wrapper(self):
        doc = {"type": "Dictionary", "args": [
            "s:version", 1,
            "s:pos", {"type": "Vector2", "args": [1, 2]}]}
        save = self.write_json("save.json", doc)
        rules = self.write_json("rules.json", {
            "from_version": 1, "to_version": 2,
            "version_path": "version",
            "operations": [{"op": "set_default", "path": "coins",
                            "value": 0}]})
        out = self.dir / "out.json"
        result = run_cli("migrate", "--rules", str(rules),
                         "--output", str(out), str(save))
        self.assertEqual(result.returncode, 0, result.stdout)
        written = json.loads(out.read_text())
        self.assertEqual(written["type"], "Dictionary")
        self.assertIn({"type": "Vector2", "args": [1, 2]},
                      written["args"])


class TestStoreVar(DoctorTestCase):
    # Synthetic Godot 4 store_var frames: u32 frame length + one
    # Variant packet (header u32: type byte + flags << 16).
    @staticmethod
    def pkt(type_id, payload=b"", flags=0):
        return struct.pack("<I", type_id | (flags << 16)) + payload

    @staticmethod
    def text(value):
        raw = value.encode("utf-8")
        return struct.pack("<I", len(raw)) + raw \
            + b"\0" * (-len(raw) % 4)

    @classmethod
    def frame(cls, packet):
        return struct.pack("<I", len(packet)) + packet

    @classmethod
    def string(cls, value):
        return cls.pkt(4, cls.text(value))

    @classmethod
    def integer(cls, value):
        return cls.pkt(2, struct.pack("<i", value))

    @classmethod
    def dictionary(cls, pairs, flags=0, typed=b""):
        return cls.pkt(
            27, typed + struct.pack("<I", len(pairs))
            + b"".join(key + value for key, value in pairs),
            flags=flags)

    def save(self, *packets, name="save.bin"):
        return self.write(
            name, b"".join(self.frame(packet) for packet in packets))

    def check_store(self, path, *extra):
        return run_cli("check", "--input-format", "store-var",
                       *extra, str(path))

    def test_dictionary_schema_and_no_value_leak(self):
        save = self.save(self.dictionary([
            (self.string("version"), self.integer(2)),
            (self.string("name"), self.string("SENTINEL_NAME")),
            (self.string("pos"),
             self.pkt(5, struct.pack("<2f", 1.5, 2.5))),
            (self.string("items"), self.pkt(
                28, struct.pack("<I", 2) + self.integer(3)
                + self.string("SENTINEL_ITEM"))),
        ]))
        schema = self.write_json("schema.json", {
            "root_type": "object",
            "version": {"path": "version", "expected": 2},
            "fields": {
                "name": {"type": "string"},
                "pos": {"type": "variant", "variant": "Vector2"},
                "items": {"type": "array"},
            }})
        proc = self.check_store(save, "--schema", str(schema))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[store-var] OK", proc.stdout)
        self.assertIn("root Dictionary", proc.stdout)
        self.assertNotIn("SENTINEL", proc.stdout)
        proc = run_cli("check", "--format", "json",
                       "--input-format", "store-var", str(save))
        report = json.loads(proc.stdout)
        meta = report["files"][0]["store_var"]
        self.assertEqual(meta["frames"], 1)
        self.assertEqual(meta["root_types"], ["Dictionary"])
        self.assertNotIn("SENTINEL", proc.stdout)

    def test_explicit_only_and_other_commands_refuse(self):
        save = self.save(self.dictionary([]))
        proc = run_cli("check", str(save))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD006", proc.stdout)
        for command in ("triage", "report", "migrate-batch"):
            proc = run_cli(command, "--input-format", "store-var",
                           str(save))
            self.assertEqual(proc.returncode, 2, command)
        # A directory is never scanned for store_var frames.
        proc = self.check_store(self.dir)
        self.assertEqual(proc.returncode, 2)

    def test_config_check_only(self):
        save = self.save(self.dictionary([]))
        config = self.write_json(
            "config.json", {"input_format": "store-var"})
        proc = run_cli("check", "--config", str(config), str(save))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = run_cli("triage", "--config", str(config), str(save))
        self.assertEqual(proc.returncode, 2)

    def test_multiple_frames_and_nil_root(self):
        save = self.save(self.pkt(0), self.integer(7))
        proc = run_cli("check", "--format", "json",
                       "--input-format", "store-var", str(save))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        meta = json.loads(proc.stdout)["files"][0]["store_var"]
        self.assertEqual(meta["frames"], 2)
        self.assertEqual(meta["root_types"], ["Nil", "int"])

    def test_all_type_families_decode(self):
        packets = [
            self.pkt(1, struct.pack("<I", 1)),
            self.pkt(2, struct.pack("<q", -5), flags=1),
            self.pkt(3, struct.pack("<d", 1.25), flags=1),
            self.pkt(6, struct.pack("<2i", 1, 2)),
            self.pkt(11, struct.pack("<6d", *range(6)), flags=1),
            self.pkt(19, struct.pack("<16f", *range(16))),
            self.pkt(20, struct.pack("<4f", 1, 0, 0, 1)),
            self.pkt(21, self.text("SENTINEL_NAME")),
            self.pkt(22, struct.pack("<III", 0x80000001, 1, 1)
                     + self.text("Player") + self.text("hp")),
            self.pkt(29, struct.pack("<I", 3) + b"abc\0"),
            self.pkt(30, struct.pack("<I2i", 2, 1, 2)),
            self.pkt(31, struct.pack("<Iq", 1, 9)),
            self.pkt(32, struct.pack("<If", 1, 0.5)),
            self.pkt(33, struct.pack("<Id", 1, 0.5)),
            self.pkt(34, struct.pack("<I", 1)
                     + self.text("SENTINEL_PACKED")),
            self.pkt(35, struct.pack("<I2f", 1, 1, 2)),
            self.pkt(36, struct.pack("<I3d", 1, 1, 2, 3), flags=1),
            self.pkt(37, struct.pack("<I4f", 1, 1, 0, 0, 1)),
            self.pkt(38, struct.pack("<I4f", 1, 1, 2, 3, 4)),
            # Typed Array[int] and Dictionary[String, int].
            self.pkt(28, struct.pack("<II", 2, 1) + self.integer(4),
                     flags=1),
            self.dictionary(
                [(self.string("hp"), self.integer(9))],
                flags=1 | (1 << 2),
                typed=struct.pack("<II", 4, 2)),
        ]
        save = self.save(*packets)
        proc = self.check_store(save)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("SENTINEL", proc.stdout)

    def test_object_identity_discarded_gsd044(self):
        full = self.pkt(
            24, self.text("SENTINEL_CLASS") + struct.pack("<i", 2)
            + self.text("script") + self.string("res://SENTINEL.gd")
            + self.text("hp") + self.integer(3))
        by_id = self.pkt(24, struct.pack("<Q", 123456789), flags=1)
        signal = self.pkt(26, self.text("SENTINEL_SIGNAL")
                          + struct.pack("<Q", 987654321))
        rid = self.pkt(23, struct.pack("<Q", 555000111))
        callable_packet = self.pkt(25)
        save = self.save(full, by_id, signal, rid, callable_packet)
        proc = self.check_store(save)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("GSD044", proc.stdout)
        for leaked in ("SENTINEL", "123456789", "987654321",
                       "555000111"):
            self.assertNotIn(leaked, proc.stdout)
        proc = self.check_store(save, "--fail-on", "warning")
        self.assertEqual(proc.returncode, 1)

    def test_malformed_frames_gsd043(self):
        cases = [
            b"\x04\0\0",  # trailing bytes, no frame length
            struct.pack("<I", 100) + self.pkt(0),  # frame overruns
            self.frame(self.pkt(39)),  # unknown type
            self.frame(self.pkt(4, struct.pack("<I", 999999))),
            self.frame(self.pkt(28, struct.pack("<I", 0x7FFFFFFF))),
            self.frame(self.pkt(30, struct.pack("<i", -1))),
            self.frame(self.pkt(30, struct.pack("<I", 0x40000000))),
            self.frame(self.pkt(1, struct.pack("<I", 2))),
            self.frame(self.pkt(0) + b"\0\0\0\0"),  # frame trailing
            self.frame(self.dictionary([
                (self.string("hp"), self.integer(1)),
                (self.string("hp"), self.integer(2))])),
            # Typed Array[int] holding a String.
            self.frame(self.pkt(
                28, struct.pack("<II", 2, 1) + self.string("x"),
                flags=1)),
            self.frame(self.pkt(22, self.text("old/path"))),
        ]
        for index, raw in enumerate(cases):
            with self.subTest(index=index):
                save = self.write("bad%d.bin" % index, raw)
                proc = self.check_store(save)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn("GSD043", proc.stdout)

    def test_depth_cap_gsd010(self):
        packet = self.pkt(0)
        for _ in range(101):
            packet = self.pkt(
                28, struct.pack("<I", 1) + packet)
        save = self.save(packet)
        proc = self.check_store(save)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD010", proc.stdout)

    def test_nonfinite_gsd009(self):
        save = self.save(self.pkt(
            3, struct.pack("<f", float("nan"))))
        proc = self.check_store(save)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GSD009", proc.stdout)

    def test_completion_store_var_check_only(self):
        for shell in ("bash", "zsh", "fish"):
            proc = run_cli("completion", shell)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("store-var", proc.stdout)
        fish = run_cli("completion", "fish").stdout
        self.assertIn(
            "__fish_seen_subcommand_from check' -l input-format -r "
            "-a 'auto json config tres store-var'", fish)
        self.assertNotIn(
            "__fish_seen_subcommand_from triage' -l input-format -r "
            "-a 'auto json config tres store-var'", fish)
