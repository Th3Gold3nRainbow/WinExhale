import ast
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

# Ensure repository root is importable
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import main as app_main


def _create_junction(link_path, target_path):
    """Create an NTFS directory junction inside a temporary test folder."""
    cmd_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    proc = subprocess.run(
        [cmd_exe, "/c", "mklink", "/J", link_path, target_path],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc


def _set_old_mtime(path, hours_ago=48):
    ts = time.time() - (hours_ago * 3600)
    os.utime(path, (ts, ts))


class TestJunctionAndCleaningSafety(unittest.TestCase):
    def test_junction_target_remains_intact_on_scan_and_clean(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_junc_") as root:
            clean_dir = os.path.join(root, "to_clean")
            witness_dir = os.path.join(root, "witness_target")
            os.makedirs(clean_dir)
            os.makedirs(witness_dir)

            witness_file = os.path.join(witness_dir, "important.txt")
            with open(witness_file, "wb") as fh:
                fh.write(b"DO_NOT_DELETE" * 100)
            _set_old_mtime(witness_file, hours_ago=72)

            junk_file = os.path.join(clean_dir, "old_junk.tmp")
            with open(junk_file, "wb") as fh:
                fh.write(b"JUNK" * 10)
            _set_old_mtime(junk_file, hours_ago=72)

            junction_path = os.path.join(clean_dir, "link_to_witness")
            _create_junction(junction_path, witness_dir)

            st = os.lstat(junction_path)
            self.assertTrue(
                bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                "Test junction must have FILE_ATTRIBUTE_REPARSE_POINT set",
            )

            # Scan must NOT count bytes from the witness target
            scanned = app_main.scan_directory(clean_dir, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True)
            self.assertEqual(scanned, os.path.getsize(junk_file))

            # Clean must delete junk_file but leave witness_dir and its contents completely intact
            freed, removed, failed = app_main.clean_directory(
                clean_dir, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True
            )
            self.assertEqual(removed, 1)
            self.assertEqual(freed, 40)
            self.assertEqual(failed, 0)
            self.assertFalse(os.path.exists(junk_file))
            self.assertTrue(os.path.isfile(witness_file))
            with open(witness_file, "rb") as fh:
                self.assertEqual(fh.read(), b"DO_NOT_DELETE" * 100)

            # Calling scan/clean directly on the junction itself must also be a no-op
            self.assertEqual(app_main.scan_directory(junction_path), 0)
            self.assertEqual(app_main.clean_directory(junction_path), (0, 0, 0))
            self.assertTrue(os.path.isfile(witness_file))

    def test_excludes_mei_dirs_and_sys_meipass(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_mei_") as root:
            mei_dir = os.path.join(root, "_MEI123456")
            custom_meipass = os.path.join(root, "custom_bundle_dir")
            normal_dir = os.path.join(root, "normal_sub")
            os.makedirs(mei_dir)
            os.makedirs(custom_meipass)
            os.makedirs(normal_dir)

            mei_file = os.path.join(mei_dir, "python314.dll")
            meipass_file = os.path.join(custom_meipass, "app_logo.png")
            normal_file = os.path.join(normal_dir, "stale.tmp")
            for p, data in ((mei_file, b"A" * 50), (meipass_file, b"B" * 60), (normal_file, b"C" * 30)):
                with open(p, "wb") as fh:
                    fh.write(data)
                _set_old_mtime(p, hours_ago=72)
            _set_old_mtime(normal_dir, hours_ago=72)

            with mock.patch.object(sys, "_MEIPASS", custom_meipass, create=True):
                scanned = app_main.scan_directory(root, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True)
                self.assertEqual(scanned, 30)

                freed, removed, failed = app_main.clean_directory(
                    root, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True
                )
                self.assertEqual((freed, removed, failed), (30, 1, 0))

            self.assertTrue(os.path.isfile(mei_file))
            self.assertTrue(os.path.isfile(meipass_file))
            self.assertFalse(os.path.exists(normal_file))
            self.assertFalse(os.path.exists(normal_dir))

    def test_temp_files_younger_than_24h_are_kept(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_age_") as root:
            old_file = os.path.join(root, "older_than_24h.tmp")
            recent_file = os.path.join(root, "recent_1h.tmp")
            with open(old_file, "wb") as fh:
                fh.write(b"1234567890")
            with open(recent_file, "wb") as fh:
                fh.write(b"ABCDEFGHIJ")

            _set_old_mtime(old_file, hours_ago=25)
            _set_old_mtime(recent_file, hours_ago=1)

            scanned = app_main.scan_directory(root, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True)
            self.assertEqual(scanned, 10)

            freed, removed, failed = app_main.clean_directory(
                root, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True
            )
            self.assertEqual((freed, removed, failed), (10, 1, 0))
            self.assertFalse(os.path.exists(old_file))
            self.assertTrue(os.path.isfile(recent_file))


class TestSystemExeAndWingetResolution(unittest.TestCase):
    def test_system_exe_resolves_absolute_paths_under_systemroot(self):
        fake_root = r"D:\FakeWindows"
        with mock.patch.dict(os.environ, {"SystemRoot": fake_root}, clear=False):
            self.assertEqual(
                app_main.system_exe("powershell.exe"),
                os.path.join(fake_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
            )
            for tool in ("reg.exe", "powercfg.exe", "ipconfig.exe", "ping.exe", "netsh.exe"):
                self.assertEqual(
                    app_main.system_exe(tool),
                    os.path.join(fake_root, "System32", tool),
                )

    def test_run_powershell_uses_absolute_system_exe(self):
        with mock.patch.object(app_main.subprocess, "run") as m_run:
            m_run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            rc, out = app_main.run_powershell("Write-Output 'ok'")
            self.assertEqual(rc, 0)
            self.assertEqual(out, "ok")
            called_cmd = m_run.call_args[0][0]
            self.assertEqual(called_cmd[0], app_main.system_exe("powershell.exe"))
            self.assertTrue(os.path.isabs(called_cmd[0]))

    def test_resolve_winget_ignores_app_dir_and_cwd(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_winget_") as root:
            app_dir = os.path.join(root, "downloads_app_dir")
            safe_dir = os.path.join(root, "trusted_bin")
            fake_local = os.path.join(root, "empty_localappdata")
            os.makedirs(app_dir)
            os.makedirs(safe_dir)
            os.makedirs(fake_local)

            planted = os.path.join(app_dir, "winget.exe")
            trusted = os.path.join(safe_dir, "winget.exe")
            for p in (planted, trusted):
                with open(p, "wb") as fh:
                    fh.write(b"MZ")

            env_patch = {
                "LOCALAPPDATA": fake_local,
                "PATH": os.pathsep.join([".", app_dir, safe_dir]),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(app_main, "base_dir", return_value=app_dir), \
                 mock.patch.object(os, "getcwd", return_value=app_dir):
                resolved = app_main.resolve_winget()
                self.assertEqual(os.path.normcase(resolved), os.path.normcase(os.path.abspath(trusted)))

            # If only the planted copy exists in app_dir/CWD, resolve_winget must return None
            env_only_planted = {"LOCALAPPDATA": fake_local, "PATH": os.pathsep.join([".", app_dir])}
            with mock.patch.dict(os.environ, env_only_planted, clear=False), \
                 mock.patch.object(app_main, "base_dir", return_value=app_dir), \
                 mock.patch.object(os, "getcwd", return_value=app_dir):
                self.assertIsNone(app_main.resolve_winget())

    def test_no_bare_system_binary_names_in_main_py(self):
        with open(os.path.join(REPO_ROOT, "main.py"), "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())

        bare_names = {"powershell", "powershell.exe", "reg", "reg.exe", "powercfg", "powercfg.exe",
                      "ipconfig", "ipconfig.exe", "ping", "ping.exe", "netsh", "netsh.exe",
                      "winget", "winget.exe"}
        violations = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func_name = ""
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name in ("run_simple", "Popen", "run") and node.args:
                    first = node.args[0]
                    if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
                        head = first.elts[0]
                        if isinstance(head, ast.Constant) and isinstance(head.value, str):
                            if head.value.lower() in bare_names:
                                violations.append((node.lineno, func_name, head.value))
        self.assertEqual(violations, [], f"Bare executable names found: {violations}")


class TestStartupBackupHardening(unittest.TestCase):
    def test_malicious_startup_backup_json_rejected_and_no_overwrite(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_startup_") as root:
            startup_dir = os.path.join(root, "Startup")
            backup_dir = os.path.join(root, "StartupBackup")
            outside_dir = os.path.join(root, "SystemTarget")
            index_path = os.path.join(root, "startup_backups.json")
            os.makedirs(startup_dir)
            os.makedirs(backup_dir)
            os.makedirs(outside_dir)

            # Create a payload in backup_dir and an existing protected file in startup_dir
            payload_file = os.path.join(backup_dir, "payload.lnk")
            with open(payload_file, "wb") as fh:
                fh.write(b"PAYLOAD")

            outside_file = os.path.join(outside_dir, "outside.dll")
            existing_startup = os.path.join(startup_dir, "existing.lnk")
            with open(existing_startup, "wb") as fh:
                fh.write(b"ORIGINAL_CONTENT")

            malicious_entries = [
                # 1. Path separator / traversal in file name
                {"file": r"..\evil.lnk", "from": os.path.join(startup_dir, "evil.lnk")},
                # 2. Destination outside STARTUP_FOLDER
                {"file": "payload.lnk", "from": outside_file},
                # 3. Traversal inside 'from'
                {"file": "payload.lnk", "from": os.path.join(startup_dir, "..", "SystemTarget", "x.lnk")},
                # 4. Attempt to overwrite an existing file in STARTUP_FOLDER
                {"file": "payload.lnk", "from": existing_startup},
            ]

            with mock.patch.object(app_main, "STARTUP_FOLDER", startup_dir), \
                 mock.patch.object(app_main, "BACKUP_DIR", backup_dir), \
                 mock.patch.object(app_main, "BACKUP_INDEX_PATH", index_path):
                # Test 1: path separator in name
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump([malicious_entries[0]], fh)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": r"..\evil.lnk", "disabled": True}, False)

                # Test 2: destination outside STARTUP_FOLDER
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump([malicious_entries[1]], fh)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "payload.lnk", "disabled": True}, False)
                self.assertFalse(os.path.exists(outside_file))
                self.assertTrue(os.path.isfile(payload_file))

                # Test 3: traversal in 'from'
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump([malicious_entries[2]], fh)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "payload.lnk", "disabled": True}, False)
                self.assertTrue(os.path.isfile(payload_file))

                # Test 4: refuse to overwrite existing file
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump([malicious_entries[3]], fh)
                with self.assertRaises(FileExistsError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "payload.lnk", "disabled": True}, False)
                with open(existing_startup, "rb") as fh:
                    self.assertEqual(fh.read(), b"ORIGINAL_CONTENT")
                self.assertTrue(os.path.isfile(payload_file))

                # Test 5: scan_startup_items ignores tampered entries (without touching real registry)
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump(malicious_entries[:3], fh)
                with mock.patch.object(app_main.winreg, "OpenKey", side_effect=OSError("mocked")):
                    items = app_main.scan_startup_items()
                disabled_items = [it for it in items if it["disabled"]]
                self.assertEqual(disabled_items, [])

                # Test 6: legitimate disable and restore round-trip works
                legit_src = os.path.join(startup_dir, "legit.lnk")
                with open(legit_src, "wb") as fh:
                    fh.write(b"LEGIT_DATA")
                with open(index_path, "w", encoding="utf-8") as fh:
                    json.dump([], fh)
                app_main.startup_toggle_folder({"source": "Folder", "name": "legit.lnk", "disabled": False}, True)
                self.assertFalse(os.path.exists(legit_src))
                self.assertTrue(os.path.isfile(os.path.join(backup_dir, "legit.lnk")))

                app_main.startup_toggle_folder({"source": "Folder", "name": "legit.lnk", "disabled": True}, False)
                self.assertTrue(os.path.isfile(legit_src))
                with open(legit_src, "rb") as fh:
                    self.assertEqual(fh.read(), b"LEGIT_DATA")


class TestAdapterNameEscaping(unittest.TestCase):
    def test_ps_quote_and_dns_commands_with_apostrophe(self):
        adapter = "Bob's Wi-Fi'; Start-Process calc; '"
        quoted = app_main.ps_quote(adapter)
        self.assertEqual(quoted, "'Bob''s Wi-Fi''; Start-Process calc; '''")

        set_cmd = app_main.ps_set_dns(adapter, "1.1.1.1", "1.0.0.1")
        self.assertIn(f"-InterfaceAlias {quoted}", set_cmd)
        self.assertIn("-ServerAddresses @('1.1.1.1', '1.0.0.1')", set_cmd)

        reset_cmd = app_main.ps_reset_dns(adapter)
        self.assertIn(f"-InterfaceAlias {quoted}", reset_cmd)
        self.assertIn("-ResetServerAddresses", reset_cmd)

    def test_powershell_parser_treats_quoted_adapter_as_single_literal(self):
        """Verify using real PowerShell tokenizer (no execution) that payload is a single string token."""
        adapter = "Bob's Wi-Fi'; Start-Process calc; $(whoami)"
        ps_cmd = app_main.ps_set_dns(adapter, "1.1.1.1", "1.0.0.1")
        # Parse with PowerShell's built-in PSParser (static tokenization only, never executes ps_cmd)
        inspector = (
            "$errors = $null\n"
            f"$code = {app_main.ps_quote(ps_cmd)}\n"
            "$tokens = [System.Management.Automation.PSParser]::Tokenize($code, [ref]$errors)\n"
            "if ($errors.Count -gt 0) { Write-Output ('ERR:' + $errors.Count); exit 1 }\n"
            "$cmds = @($tokens | Where-Object { $_.Type -eq 'Command' } | Select-Object -ExpandProperty Content)\n"
            "Write-Output ('CMDS:' + ($cmds -join ','))\n"
            "$strs = @($tokens | Where-Object { $_.Type -eq 'String' } | Select-Object -ExpandProperty Content)\n"
            "Write-Output ('STR0:' + $strs[0])\n"
        )
        rc, out = app_main.run_powershell(inspector, timeout=15)
        self.assertEqual(rc, 0, f"PSParser failed: {out}")
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        self.assertIn("CMDS:Set-DnsClientServerAddress", lines)
        self.assertIn(f"STR0:{adapter}", lines)


if __name__ == "__main__":
    unittest.main()
