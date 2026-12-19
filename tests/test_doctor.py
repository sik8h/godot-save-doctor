"""Black-box tests for godot-save-doctor.

The CLI is exercised only through subprocess, per the lane contract in
STATE.md.  No internal functions are imported, so these tests pin the
public behaviour (commands, exit codes, JSON report shape) rather than
the implementation.
"""

import json
import os
import subprocess
import sys
import tempfile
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
        capture_output=True, text=True, timeout=60,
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
        self.assertIn("0.1.0", proc.stdout)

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

    def test_example_triage(self):
        proc = run_cli("triage", EXAMPLE / "corrupted.json",
                       EXAMPLE / "save_backup.json.bak")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
