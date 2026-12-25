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
    cmd_exe = app_main.system_exe("cmd.exe")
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

    def test_falsified_temp_env_is_ignored_and_witness_remains_intact(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_temp_env_") as root:
            witness_dir = os.path.join(root, "witness_falsified_temp")
            known_local = os.path.join(root, "known_local")
            known_temp = os.path.join(known_local, "Temp")
            mei_in_known = os.path.join(known_temp, "_MEI99991")
            mei_in_witness = os.path.join(witness_dir, "_MEI88882")
            custom_meipass = os.path.join(known_temp, "my_meipass")
            fake_win = os.path.join(root, "fake_win")
            os.makedirs(os.path.join(fake_win, "Temp"))
            for d in (witness_dir, mei_in_known, mei_in_witness, custom_meipass):
                os.makedirs(d)

            witness_file = os.path.join(witness_dir, "keep_me.dat")
            known_old = os.path.join(known_temp, "old_temp.tmp")
            mei_file = os.path.join(mei_in_known, "runtime.dll")
            meipass_file = os.path.join(custom_meipass, "asset.png")
            for p, data in (
                (witness_file, b"WITNESS_OLD" * 20),
                (known_old, b"OLD_TMP" * 10),
                (mei_file, b"MEI_DLL" * 10),
                (meipass_file, b"MEIPASS" * 10),
            ):
                with open(p, "wb") as fh:
                    fh.write(data)
                _set_old_mtime(p, hours_ago=72)

            env_patch = {"TEMP": witness_dir, "TMP": witness_dir, "TMPDIR": witness_dir}
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(app_main, "get_known_local_appdata", return_value=known_local), \
                 mock.patch.object(app_main, "get_windows_dir", return_value=fake_win), \
                 mock.patch.object(sys, "_MEIPASS", custom_meipass, create=True):
                targets = app_main.get_junk_temp_targets(include_user=True, include_win=False)
                self.assertEqual([os.path.normcase(t) for t in targets], [os.path.normcase(known_temp)])
                self.assertNotIn(os.path.normcase(witness_dir), [os.path.normcase(t) for t in targets])

                # _MEI* exclusion must still work even when TEMP points elsewhere
                self.assertTrue(app_main._is_excluded_clean_dir(mei_in_witness))
                self.assertTrue(app_main._is_excluded_clean_dir(mei_in_known))
                self.assertTrue(app_main._is_excluded_clean_dir(custom_meipass))

                for d in app_main.get_junk_temp_targets(include_user=True, include_win=True):
                    app_main.clean_directory(d, min_age_seconds=app_main.TEMP_MIN_AGE_SECONDS, is_temp=True)

            # Falsified TEMP witness folder and its old file must remain 100% intact
            self.assertTrue(os.path.isfile(witness_file))
            with open(witness_file, "rb") as fh:
                self.assertEqual(fh.read(), b"WITNESS_OLD" * 20)
            # _MEI* and sys._MEIPASS inside known_temp must remain intact
            self.assertTrue(os.path.isfile(mei_file))
            self.assertTrue(os.path.isfile(meipass_file))
            # Only the eligible old file inside known_temp was removed
            self.assertFalse(os.path.exists(known_old))

            # If known LocalAppData is unavailable, nothing is returned or cleaned
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(app_main, "get_known_local_appdata", return_value=None):
                self.assertIsNone(app_main.get_user_temp_dir())
                self.assertEqual(app_main.get_junk_temp_targets(include_user=True, include_win=False), [])

            self.assertTrue(os.path.isfile(witness_file))

    def test_no_gettempdir_target_in_clean_or_scan(self):
        with open(os.path.join(REPO_ROOT, "main.py"), "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        forbidden_funcs = {"_task_clean", "_scan_worker", "_clean_worker", "get_junk_temp_targets", "get_user_temp_dir"}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in forbidden_funcs:
                src = ast.unparse(node)
                self.assertNotIn("gettempdir", src, f"{node.name} must not use tempfile.gettempdir()")


class TestSystemExeAndWingetResolution(unittest.TestCase):
    def test_get_windows_dir_and_system_exe_ignore_falsified_systemroot(self):
        real_win = app_main.get_windows_dir()
        self.assertTrue(os.path.isdir(real_win))

        fake_root = r"D:\EvilFakeWindows"
        with mock.patch.dict(os.environ, {"SystemRoot": fake_root, "WINDIR": fake_root}, clear=False):
            self.assertEqual(
                os.path.normcase(app_main.get_windows_dir()),
                os.path.normcase(real_win),
            )
            self.assertFalse(app_main.get_windows_dir().lower().startswith(fake_root.lower()))

            ps_path = app_main.system_exe("powershell.exe")
            self.assertEqual(
                os.path.normcase(ps_path),
                os.path.normcase(os.path.join(real_win, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")),
            )
            for tool in ("reg.exe", "powercfg.exe", "ipconfig.exe", "ping.exe", "netsh.exe"):
                resolved = app_main.system_exe(tool)
                self.assertEqual(
                    os.path.normcase(resolved),
                    os.path.normcase(os.path.join(real_win, "System32", tool)),
                )

    def test_no_systemroot_or_windir_env_usage_in_main_py(self):
        with open(os.path.join(REPO_ROOT, "main.py"), "r", encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("SystemRoot", source)
        self.assertNotIn("WINDIR", source)

    def test_run_powershell_uses_absolute_system_exe(self):
        with mock.patch.object(app_main.subprocess, "run") as m_run:
            m_run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            rc, out = app_main.run_powershell("Write-Output 'ok'")
            self.assertEqual(rc, 0)
            self.assertEqual(out, "ok")
            called_cmd = m_run.call_args[0][0]
            self.assertEqual(called_cmd[0], app_main.system_exe("powershell.exe"))
            self.assertTrue(os.path.isabs(called_cmd[0]))

    def test_resolve_winget_uses_known_folder_only_and_ignores_path_and_env(self):
        real_local = app_main.get_known_local_appdata()
        self.assertTrue(real_local and os.path.isdir(real_local))

        with tempfile.TemporaryDirectory(prefix="winexhale_test_winget_") as root:
            path_dir = os.path.join(root, "path_bin")
            env_local = os.path.join(root, "fake_env_local")
            env_winapps = os.path.join(env_local, "Microsoft", "WindowsApps")
            known_local = os.path.join(root, "known_local")
            known_winapps = os.path.join(known_local, "Microsoft", "WindowsApps")
            for d in (path_dir, env_winapps, known_winapps):
                os.makedirs(d)

            planted_in_path = os.path.join(path_dir, "winget.exe")
            planted_in_env_local = os.path.join(env_winapps, "winget.exe")
            for p in (planted_in_path, planted_in_env_local):
                with open(p, "wb") as fh:
                    fh.write(b"MZ")

            # Verify real SHGetKnownFolderPath ignores tampered LOCALAPPDATA env var
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": env_local}, clear=False):
                self.assertEqual(
                    os.path.normcase(app_main.get_known_local_appdata()),
                    os.path.normcase(real_local),
                )

            # With known LocalAppData having no winget.exe, PATH and env LOCALAPPDATA must be ignored
            env_patch = {"LOCALAPPDATA": env_local, "PATH": path_dir}
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(app_main, "get_known_local_appdata", return_value=known_local):
                self.assertIsNone(app_main.resolve_winget())

            # Once winget.exe exists inside <known LocalAppData>\Microsoft\WindowsApps, it is returned
            known_winget = os.path.join(known_winapps, "winget.exe")
            with open(known_winget, "wb") as fh:
                fh.write(b"MZ")
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(app_main, "get_known_local_appdata", return_value=known_local):
                resolved = app_main.resolve_winget()
                self.assertEqual(os.path.normcase(resolved), os.path.normcase(os.path.abspath(known_winget)))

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
            appdata_winexhale = os.path.join(root, "WinExhale")
            startup_dir = os.path.join(root, "Startup")
            backup_dir = os.path.join(appdata_winexhale, "StartupBackup")
            outside_dir = os.path.join(root, "SystemTarget")
            index_path = os.path.join(appdata_winexhale, "startup_backups.json")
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

            with mock.patch.object(app_main, "APPDATA_DIR", appdata_winexhale), \
                 mock.patch.object(app_main, "STARTUP_FOLDER", startup_dir), \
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

    def test_refuses_reparse_point_for_startup_backup_or_appdata_dirs(self):
        """Real NTFS junctions on STARTUP_FOLDER, BACKUP_DIR, or %APPDATA%\\WinExhale must be refused."""
        # Case A: STARTUP_FOLDER is a junction
        with tempfile.TemporaryDirectory(prefix="winexhale_test_junc_startup_") as root:
            target = os.path.join(root, "target_startup")
            appdata = os.path.join(root, "WinExhale")
            backup = os.path.join(appdata, "StartupBackup")
            index_path = os.path.join(appdata, "startup_backups.json")
            startup_junc = os.path.join(root, "StartupJunction")
            os.makedirs(target)
            os.makedirs(backup)
            _create_junction(startup_junc, target)

            with open(os.path.join(target, "app.lnk"), "wb") as fh:
                fh.write(b"TARGET_FILE")
            with open(os.path.join(backup, "saved.lnk"), "wb") as fh:
                fh.write(b"SAVED_FILE")
            with open(index_path, "w", encoding="utf-8") as fh:
                json.dump([{"file": "saved.lnk", "from": os.path.join(startup_junc, "saved.lnk")}], fh)

            with mock.patch.object(app_main, "APPDATA_DIR", appdata), \
                 mock.patch.object(app_main, "STARTUP_FOLDER", startup_junc), \
                 mock.patch.object(app_main, "BACKUP_DIR", backup), \
                 mock.patch.object(app_main, "BACKUP_INDEX_PATH", index_path), \
                 mock.patch.object(app_main.winreg, "OpenKey", side_effect=OSError("mocked")):
                with self.assertRaises(ValueError):
                    app_main.scan_startup_items()
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "app.lnk", "disabled": False}, True)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "saved.lnk", "disabled": True}, False)
            self.assertTrue(os.path.isfile(os.path.join(target, "app.lnk")))
            self.assertTrue(os.path.isfile(os.path.join(backup, "saved.lnk")))

        # Case B: BACKUP_DIR is a junction
        with tempfile.TemporaryDirectory(prefix="winexhale_test_junc_backup_") as root:
            target = os.path.join(root, "target_backup")
            appdata = os.path.join(root, "WinExhale")
            startup = os.path.join(root, "Startup")
            backup_junc = os.path.join(appdata, "StartupBackup")
            index_path = os.path.join(appdata, "startup_backups.json")
            os.makedirs(target)
            os.makedirs(appdata)
            os.makedirs(startup)
            _create_junction(backup_junc, target)

            with open(os.path.join(startup, "app.lnk"), "wb") as fh:
                fh.write(b"STARTUP_FILE")
            with open(os.path.join(target, "saved.lnk"), "wb") as fh:
                fh.write(b"SAVED_FILE")
            with open(index_path, "w", encoding="utf-8") as fh:
                json.dump([{"file": "saved.lnk", "from": os.path.join(startup, "saved.lnk")}], fh)

            with mock.patch.object(app_main, "APPDATA_DIR", appdata), \
                 mock.patch.object(app_main, "STARTUP_FOLDER", startup), \
                 mock.patch.object(app_main, "BACKUP_DIR", backup_junc), \
                 mock.patch.object(app_main, "BACKUP_INDEX_PATH", index_path), \
                 mock.patch.object(app_main.winreg, "OpenKey", side_effect=OSError("mocked")):
                with self.assertRaises(ValueError):
                    app_main.scan_startup_items()
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "app.lnk", "disabled": False}, True)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "saved.lnk", "disabled": True}, False)
            self.assertTrue(os.path.isfile(os.path.join(startup, "app.lnk")))
            self.assertTrue(os.path.isfile(os.path.join(target, "saved.lnk")))

        # Case C: %APPDATA%\WinExhale itself is a junction
        with tempfile.TemporaryDirectory(prefix="winexhale_test_junc_appdata_") as root:
            target_appdata = os.path.join(root, "target_appdata")
            target_backup = os.path.join(target_appdata, "StartupBackup")
            startup = os.path.join(root, "Startup")
            appdata_junc = os.path.join(root, "WinExhale")
            os.makedirs(target_backup)
            os.makedirs(startup)
            _create_junction(appdata_junc, target_appdata)

            backup_under_junc = os.path.join(appdata_junc, "StartupBackup")
            index_under_junc = os.path.join(appdata_junc, "startup_backups.json")
            with open(os.path.join(startup, "app.lnk"), "wb") as fh:
                fh.write(b"STARTUP_FILE")
            with open(os.path.join(target_backup, "saved.lnk"), "wb") as fh:
                fh.write(b"SAVED_FILE")
            with open(os.path.join(target_appdata, "startup_backups.json"), "w", encoding="utf-8") as fh:
                json.dump([{"file": "saved.lnk", "from": os.path.join(startup, "saved.lnk")}], fh)

            with mock.patch.object(app_main, "APPDATA_DIR", appdata_junc), \
                 mock.patch.object(app_main, "STARTUP_FOLDER", startup), \
                 mock.patch.object(app_main, "BACKUP_DIR", backup_under_junc), \
                 mock.patch.object(app_main, "BACKUP_INDEX_PATH", index_under_junc), \
                 mock.patch.object(app_main.winreg, "OpenKey", side_effect=OSError("mocked")):
                with self.assertRaises(ValueError):
                    app_main.scan_startup_items()
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "app.lnk", "disabled": False}, True)
                with self.assertRaises(ValueError):
                    app_main.startup_toggle_folder({"source": "Folder", "name": "saved.lnk", "disabled": True}, False)
            self.assertTrue(os.path.isfile(os.path.join(startup, "app.lnk")))
            self.assertTrue(os.path.isfile(os.path.join(target_backup, "saved.lnk")))


class TestAdapterNameEscaping(unittest.TestCase):
    def test_ps_quote_doubles_ascii_and_unicode_single_quotes(self):
        adapter = "Bob's \u2018a\u2019b\u201ac\u201bd"
        quoted = app_main.ps_quote(adapter)
        expected = "'Bob''s \u2018\u2018a\u2019\u2019b\u201a\u201ac\u201b\u201bd'"
        self.assertEqual(quoted, expected)

        set_cmd = app_main.ps_set_dns(adapter, "1.1.1.1", "1.0.0.1")
        self.assertIn(f"-InterfaceAlias {expected}", set_cmd)
        self.assertIn("-ServerAddresses @('1.1.1.1', '1.0.0.1')", set_cmd)

        reset_cmd = app_main.ps_reset_dns(adapter)
        self.assertIn(f"-InterfaceAlias {expected}", reset_cmd)
        self.assertIn("-ResetServerAddresses", reset_cmd)

    def _assert_powershell_tokenizes_single_command(self, adapter):
        """Verify using real PowerShell PSParser (static tokenization only) that payload stays one string token."""
        ps_cmd = app_main.ps_set_dns(adapter, "1.1.1.1", "1.0.0.1")
        expected_codes = ",".join(str(ord(c)) for c in adapter)
        inspector = (
            "$errors = $null\n"
            f"$code = {app_main.ps_quote(ps_cmd)}\n"
            "$tokens = [System.Management.Automation.PSParser]::Tokenize($code, [ref]$errors)\n"
            "Write-Output ('ERR:' + $errors.Count)\n"
            "$cmds = @($tokens | Where-Object { $_.Type -eq 'Command' } | Select-Object -ExpandProperty Content)\n"
            "Write-Output ('CMDS:' + ($cmds -join ','))\n"
            "$strs = @($tokens | Where-Object { $_.Type -eq 'String' } | Select-Object -ExpandProperty Content)\n"
            "$codes = @($strs[0].ToCharArray() | ForEach-Object { [int]$_ }) -join ','\n"
            "Write-Output ('CODES:' + $codes)\n"
        )
        rc, out = app_main.run_powershell(inspector, timeout=15)
        self.assertEqual(rc, 0, f"PSParser failed: {out}")
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        self.assertIn("ERR:0", lines, f"PowerShell syntax errors: {out}")
        self.assertIn("CMDS:Set-DnsClientServerAddress", lines, f"Unexpected commands tokenized: {out}")
        self.assertIn(f"CODES:{expected_codes}", lines, f"String token content mismatch: {out}")

    def test_powershell_parser_treats_ascii_apostrophe_payload_as_single_literal(self):
        self._assert_powershell_tokenizes_single_command("Bob's Wi-Fi'; Start-Process calc; $(whoami)")

    def test_powershell_parser_treats_u2019_and_unicode_quotes_payload_as_single_literal(self):
        self._assert_powershell_tokenizes_single_command(
            "Bob\u2019s Wi-Fi\u2019; Start-Process calc; \u2018x\u201ay\u201bz"
        )


if __name__ == "__main__":
    unittest.main()
