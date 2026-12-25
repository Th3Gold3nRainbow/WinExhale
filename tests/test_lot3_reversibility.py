import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import main as app_main


def _create_junction(link_path, target_path):
    cmd_exe = app_main.system_exe("cmd.exe")
    subprocess.run(
        [cmd_exe, "/c", "mklink", "/J", link_path, target_path],
        capture_output=True,
        text=True,
        check=True,
    )


class _DummyVar:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _FakeAppForLot3:
    def __init__(self, lang="en", confirm_result=True):
        self.lang = lang
        self.logs = []
        self.tasks_started = []
        self.confirm_calls = []
        self._confirm_result = confirm_result
        self._debloat_vars = []
        self._privacy_vars = []
        self._perf_vars = []
        self._annoyance_vars = []
        self._clean_vars = []

    t = app_main.WinExhaleApp.t
    _log_service_output = app_main.WinExhaleApp._log_service_output
    _apply_reg_with_backup = app_main.WinExhaleApp._apply_reg_with_backup
    _restore_reg_from_backup = app_main.WinExhaleApp._restore_reg_from_backup
    _disable_service_with_backup = app_main.WinExhaleApp._disable_service_with_backup
    _restore_service_from_backup = app_main.WinExhaleApp._restore_service_from_backup
    _task_privacy = app_main.WinExhaleApp._task_privacy
    _task_privacy_restore = app_main.WinExhaleApp._task_privacy_restore
    _task_perf = app_main.WinExhaleApp._task_perf
    _task_annoyances = app_main.WinExhaleApp._task_annoyances
    _task_debloat = app_main.WinExhaleApp._task_debloat
    _task_clean = app_main.WinExhaleApp._task_clean
    _ask_restore_defaults_if_needed = app_main.WinExhaleApp._ask_restore_defaults_if_needed
    on_debloat = app_main.WinExhaleApp.on_debloat
    on_clean = app_main.WinExhaleApp.on_clean
    on_annoyances = app_main.WinExhaleApp.on_annoyances
    on_annoyances_restore = app_main.WinExhaleApp.on_annoyances_restore
    on_privacy_restore = app_main.WinExhaleApp.on_privacy_restore
    on_perf_restore = app_main.WinExhaleApp.on_perf_restore

    def log(self, message, level="info"):
        self.logs.append((message, level))

    def _post(self, fn):
        fn()
        return True

    def _confirm_action(self, title, message, parent=None):
        self.confirm_calls.append((title, message, parent))
        return self._confirm_result

    def _run_task(self, fn, *args):
        self.tasks_started.append((fn, args))
        return True

    def _set_power_plan(self, guid):
        self.last_power_guid = guid
        return True


class TestProgramDataSecurityAndAcl(unittest.TestCase):
    def test_get_known_program_data_ignores_falsified_env_var(self):
        real_pd = app_main.get_known_program_data()
        self.assertTrue(real_pd and os.path.isdir(real_pd))
        with mock.patch.dict(os.environ, {"ProgramData": r"D:\EvilProgramData"}, clear=False):
            self.assertEqual(
                os.path.normcase(app_main.get_known_program_data()),
                os.path.normcase(real_pd),
            )

    def test_precreated_dir_with_non_admin_owner_or_acl_or_junction_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_") as root:
            winexhale_dir = os.path.join(root, "WinExhale")
            os.makedirs(winexhale_dir)

            # Case 1: Pre-created by normal user (non-admin owner) -> refused without touching icacls
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-21-1000-2000-3000-1001", {"S-1-5-32-544"}, False),
                 ), \
                 mock.patch.object(app_main, "run_simple") as m_icacls:
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()
                m_icacls.assert_not_called()

            # Case 2: Owned by Admins, but writable by BUILTIN\Users (S-1-5-32-545) -> refused
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-32-544", {"S-1-5-32-544", "S-1-5-32-545"}, False),
                 ):
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()

            # Case 3: NULL DACL -> refused
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-32-544", set(), True),
                 ):
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()

        # Case 4: Real NTFS junction at ProgramData\WinExhale -> refused without modifying anything
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_junc_") as root:
            target = os.path.join(root, "attacker_dir")
            os.makedirs(target)
            junc_dir = os.path.join(root, "WinExhale")
            _create_junction(junc_dir, target)

            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(app_main, "run_simple") as m_icacls:
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()
                m_icacls.assert_not_called()
            self.assertEqual(os.listdir(target), [])

    def test_fresh_dir_creation_sets_admin_only_acl_via_icacls(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_new_") as root:
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(app_main, "run_simple", return_value=(0, "")) as m_icacls, \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-32-544", {"S-1-5-18", "S-1-5-32-544"}, False),
                 ):
                bdir, bfile = app_main.ensure_secure_backup_dir()
            self.assertTrue(os.path.isdir(bdir))
            self.assertEqual(os.path.basename(bfile), "backup.json")
            called_cmd = m_icacls.call_args[0][0]
            self.assertEqual(called_cmd[0], app_main.system_exe("icacls.exe"))
            self.assertIn("/inheritance:r", called_cmd)
            self.assertIn("*S-1-5-18:(OI)(CI)F", called_cmd)
            self.assertIn("*S-1-5-32-544:(OI)(CI)F", called_cmd)
            self.assertIn("*S-1-5-32-545:(OI)(CI)RX", called_cmd)

    def test_fresh_dir_removed_if_icacls_or_admin_owner_check_fails(self):
        # Case 1: icacls fails right after mkdir -> empty dir must be removed
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_fail1_") as root:
            expected_dir = os.path.join(root, "WinExhale")
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(app_main, "run_simple", return_value=(5, "Access denied")):
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()
            self.assertFalse(os.path.exists(expected_dir), "Fresh empty dir must be deleted when icacls fails")

        # Case 2: icacls succeeds, but owner is NOT Administrators (S-1-5-32-544) -> empty dir must be removed
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_fail2_") as root:
            expected_dir = os.path.join(root, "WinExhale")
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(app_main, "run_simple", return_value=(0, "")), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-18", {"S-1-5-18", "S-1-5-32-544"}, False),
                 ):
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()
            self.assertFalse(os.path.exists(expected_dir), "Fresh empty dir must be deleted when owner != Administrators")

        # Case 3: Pre-existing dir owned by non-Administrators -> refused and NOT deleted
        with tempfile.TemporaryDirectory(prefix="winexhale_test_pd_pre_") as root:
            pre_dir = os.path.join(root, "WinExhale")
            os.makedirs(pre_dir)
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-18", {"S-1-5-18", "S-1-5-32-544"}, False),
                 ):
                with self.assertRaises(PermissionError):
                    app_main.ensure_secure_backup_dir()
            self.assertTrue(os.path.isdir(pre_dir), "Pre-existing dir must not be deleted")


class TestBackupIntegritySidAtomicAndNoOverwrite(unittest.TestCase):
    def _secure_ctx(self, pd_root):
        return (
            mock.patch.object(app_main, "get_known_program_data", return_value=pd_root),
            mock.patch.object(app_main, "run_simple", return_value=(0, "")),
            mock.patch.object(
                app_main, "get_path_security_info",
                return_value=("S-1-5-32-544", {"S-1-5-18", "S-1-5-32-544"}, False),
            ),
        )

    def test_hkcu_keyed_by_sid_never_overwrites_original_and_writes_atomically(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_bkp_") as root:
            p1, p2, p3 = self._secure_ctx(root)
            key = r"HKCU\Control Panel\Accessibility\StickyKeys"
            val = "Flags"
            with p1, p2, p3:
                with mock.patch.object(app_main, "get_current_user_sid", return_value="S-1-5-21-1-2-3-1001"), \
                     mock.patch.object(app_main, "read_registry_state", return_value={"exists": True, "type": "REG_SZ", "data": "510"}):
                    self.assertTrue(app_main.backup_registry_initial(key, val))

                # Second call with modified registry value must NOT overwrite original backup!
                with mock.patch.object(app_main, "get_current_user_sid", return_value="S-1-5-21-1-2-3-1001"), \
                     mock.patch.object(app_main, "read_registry_state", return_value={"exists": True, "type": "REG_SZ", "data": "506"}):
                    self.assertFalse(app_main.backup_registry_initial(key, val))

                # Different user SID gets its own independent HKCU slot
                with mock.patch.object(app_main, "get_current_user_sid", return_value="S-1-5-21-1-2-3-1002"), \
                     mock.patch.object(app_main, "read_registry_state", return_value={"exists": False}):
                    self.assertTrue(app_main.backup_registry_initial(key, val))

                data = app_main.load_system_backup()

            self.assertEqual(data["hkcu"]["S-1-5-21-1-2-3-1001"][key][val]["data"], "510")
            self.assertEqual(data["hkcu"]["S-1-5-21-1-2-3-1002"][key][val], {"exists": False})
            # Verify no leftover atomic .tmp files remain
            files = os.listdir(os.path.join(root, "WinExhale"))
            self.assertEqual(files, ["backup.json"])

    def test_backup_failure_aborts_registry_and_service_modifications(self):
        app = _FakeAppForLot3(lang="en")
        key = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection"
        with mock.patch.object(app_main, "backup_registry_initial", side_effect=PermissionError("unsafe ACL")), \
             mock.patch.object(app_main, "apply_registry_value") as m_apply:
            ok = app._apply_reg_with_backup(key, "AllowTelemetry", "REG_DWORD", "1")
            self.assertFalse(ok)
            m_apply.assert_not_called()

        with mock.patch.object(app_main, "backup_service_initial", side_effect=PermissionError("unsafe ACL")), \
             mock.patch.object(app_main, "run_powershell") as m_ps:
            ok = app._disable_service_with_backup("DiagTrack")
            self.assertFalse(ok)
            m_ps.assert_not_called()

        self.assertTrue(any("unsafe ACL" in msg and lvl == "error" for msg, lvl in app.logs))

    def test_already_applied_state_is_not_recorded_as_original(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_already_") as root:
            p1, p2, p3 = self._secure_ctx(root)
            sid = "S-1-5-21-1-2-3-1001"
            sticky_key = r"HKCU\Control Panel\Accessibility\StickyKeys"
            tel_key = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection"
            with p1, p2, p3, mock.patch.object(app_main, "get_current_user_sid", return_value=sid):
                # Registry HKCU already at WinExhale applied value ("506") -> not recorded
                with mock.patch.object(
                    app_main, "read_registry_state",
                    return_value={"exists": True, "type": "REG_SZ", "data": "506"},
                ):
                    self.assertFalse(app_main.backup_registry_initial(sticky_key, "Flags"))

                # Registry HKLM already at WinExhale applied value (1) -> not recorded
                with mock.patch.object(
                    app_main, "read_registry_state",
                    return_value={"exists": True, "type": "REG_DWORD", "data": 1},
                ):
                    self.assertFalse(app_main.backup_registry_initial(tel_key, "AllowTelemetry"))

                # Service already Disabled + Stopped -> not recorded
                with mock.patch.object(
                    app_main, "read_service_state",
                    return_value={"exists": True, "startup_type": "Disabled", "status": "Stopped"},
                ):
                    self.assertFalse(app_main.backup_service_initial("DiagTrack"))

                # Power plan already HIGH_PERF_GUID -> not recorded
                with mock.patch.object(
                    app_main, "get_active_power_plan_guid",
                    return_value=app_main.HIGH_PERF_GUID,
                ):
                    self.assertFalse(app_main.backup_power_plan_initial())

                data = app_main.load_system_backup()
            self.assertNotIn("Flags", (data.get("hkcu") or {}).get(sid, {}).get(sticky_key, {}))
            self.assertNotIn("AllowTelemetry", (data.get("registry") or {}).get(tel_key, {}))
            self.assertNotIn("DiagTrack", data.get("services") or {})
            self.assertNotIn("active_guid", data.get("power_plan") or {})


class TestRestoreValidationAndReversibility(unittest.TestCase):
    def test_restore_deletes_absent_value_and_restores_exact_saved_state(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_rest_") as root:
            os.makedirs(os.path.join(root, "WinExhale"))
            bfile = os.path.join(root, "WinExhale", "backup.json")
            hklm_key = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection"
            hkcu_key = r"HKCU\Control Panel\Accessibility\StickyKeys"
            sid = "S-1-5-21-1-2-3-1001"
            backup_doc = {
                "version": 1,
                "registry": {
                    hklm_key: {"AllowTelemetry": {"exists": False}},
                },
                "hkcu": {
                    sid: {
                        hkcu_key: {"Flags": {"exists": True, "type": "REG_SZ", "data": "510"}},
                    }
                },
                "services": {
                    "SysMain": {"exists": True, "startup_type": "Manual", "status": "Stopped"},
                    "WSearch": {"exists": True, "startup_type": "AutomaticDelayedStart", "status": "Running"},
                },
                "power_plan": {},
            }
            with open(bfile, "w", encoding="utf-8") as fh:
                json.dump(backup_doc, fh)

            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-32-544", {"S-1-5-18", "S-1-5-32-544"}, False),
                 ), \
                 mock.patch.object(app_main, "get_current_user_sid", return_value=sid):
                # 1. Originally absent HKLM value -> deleted (not set to hardcoded value!)
                with mock.patch.object(app_main, "delete_registry_value", return_value=(True, "")) as m_del, \
                     mock.patch.object(app_main, "apply_registry_value") as m_add:
                    action, _detail = app_main.restore_registry_from_backup(hklm_key, "AllowTelemetry")
                    self.assertEqual(action, "deleted")
                    m_del.assert_called_once_with(hklm_key, "AllowTelemetry")
                    m_add.assert_not_called()

                # 2. Originally present HKCU value -> restored with exact saved value/type
                with mock.patch.object(app_main, "apply_registry_value", return_value=(True, "")) as m_add:
                    action, detail = app_main.restore_registry_from_backup(hkcu_key, "Flags")
                    self.assertEqual((action, detail), ("restored", "510"))
                    m_add.assert_called_once_with(hkcu_key, "Flags", "REG_SZ", "510")

                # 3. Missing backup entry -> no_backup, zero writes
                with mock.patch.object(app_main, "apply_registry_value") as m_add, \
                     mock.patch.object(app_main, "delete_registry_value") as m_del:
                    action, _ = app_main.restore_registry_from_backup(
                        r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled"
                    )
                    self.assertEqual(action, "no_backup")
                    m_add.assert_not_called()
                    m_del.assert_not_called()

                # 4. Service originally Manual/Stopped -> restored to Manual + Stop-Service (NOT Automatic!)
                with mock.patch.object(app_main, "run_powershell", return_value=(0, "SVC_OK:SysMain\n")) as m_ps:
                    action, _ = app_main.restore_service_from_backup("SysMain")
                    self.assertEqual(action, "restored")
                    ps_script = m_ps.call_args[0][0]
                    self.assertIn("-StartupType Manual", ps_script)
                    self.assertIn("Stop-Service", ps_script)

                # 5. Service originally AutomaticDelayedStart/Running -> uses sc.exe delayed-auto + Start-Service
                with mock.patch.object(app_main, "run_powershell", return_value=(0, "SVC_OK:WSearch\n")) as m_ps:
                    action, _ = app_main.restore_service_from_backup("WSearch")
                    self.assertEqual(action, "restored")
                    ps_script = m_ps.call_args[0][0]
                    self.assertIn("sc.exe", ps_script.lower())
                    self.assertIn("delayed-auto", ps_script)
                    self.assertIn("Start-Service", ps_script)

    def test_tampered_backup_json_cannot_write_unknown_targets_or_wrong_types(self):
        with tempfile.TemporaryDirectory(prefix="winexhale_test_tamper_") as root:
            os.makedirs(os.path.join(root, "WinExhale"))
            bfile = os.path.join(root, "WinExhale", "backup.json")
            hklm_key = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection"
            hkcu_key = r"HKCU\Control Panel\Accessibility\StickyKeys"
            sid = "S-1-5-21-1-2-3-1001"
            tampered_doc = {
                "version": 1,
                "registry": {
                    r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run": {
                        "Evil": {"exists": True, "type": "REG_SZ", "data": "calc.exe"},
                    },
                    hklm_key: {
                        # Wrong type: REG_SZ instead of REG_DWORD
                        "AllowTelemetry": {"exists": True, "type": "REG_SZ", "data": "1"},
                    },
                },
                "hkcu": {
                    sid: {
                        hkcu_key: {
                            # Invalid REG_SZ containing NUL byte
                            "Flags": {"exists": True, "type": "REG_SZ", "data": "510\x00evil"},
                        }
                    }
                },
                "services": {
                    "WinDefend": {"exists": True, "startup_type": "Disabled", "status": "Stopped"},
                    "DiagTrack": {"exists": True, "startup_type": "Boot", "status": "Running"},
                },
                "power_plan": {},
            }
            with open(bfile, "w", encoding="utf-8") as fh:
                json.dump(tampered_doc, fh)

            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(
                     app_main, "get_path_security_info",
                     return_value=("S-1-5-32-544", {"S-1-5-18", "S-1-5-32-544"}, False),
                 ), \
                 mock.patch.object(app_main, "get_current_user_sid", return_value=sid), \
                 mock.patch.object(app_main, "apply_registry_value") as m_add, \
                 mock.patch.object(app_main, "delete_registry_value") as m_del, \
                 mock.patch.object(app_main, "run_powershell") as m_ps:
                # Unknown registry key rejected
                act, _ = app_main.restore_registry_from_backup(
                    r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "Evil"
                )
                self.assertEqual(act, "invalid")

                # Known key with wrong value type rejected
                act, _ = app_main.restore_registry_from_backup(hklm_key, "AllowTelemetry")
                self.assertEqual(act, "invalid")

                # Known REG_SZ with NUL byte rejected
                act, _ = app_main.restore_registry_from_backup(hkcu_key, "Flags")
                self.assertEqual(act, "invalid")

                # Unknown service rejected
                act, _ = app_main.restore_service_from_backup("WinDefend")
                self.assertEqual(act, "invalid")

                # Known service with invalid startup_type rejected
                act, _ = app_main.restore_service_from_backup("DiagTrack")
                self.assertEqual(act, "invalid")

                # Bool / negative / out-of-range REG_DWORD rejected by validator
                with self.assertRaises(ValueError):
                    app_main.validate_registry_restore_entry(
                        hklm_key, "AllowTelemetry", {"exists": True, "type": "REG_DWORD", "data": True}
                    )
                with self.assertRaises(ValueError):
                    app_main.validate_registry_restore_entry(
                        hklm_key, "AllowTelemetry", {"exists": True, "type": "REG_DWORD", "data": -1}
                    )

                m_add.assert_not_called()
                m_del.assert_not_called()
                m_ps.assert_not_called()

    def test_windows_defaults_table_and_confirmed_fallback_without_backup(self):
        # AcceptedPrivacyPolicy must NOT be in Windows defaults (left untouched without backup)
        consent_norm = (
            r"hkcu\software\microsoft\personalization\settings",
            "acceptedprivacypolicy",
        )
        self.assertNotIn(consent_norm, app_main.WINDOWS_DEFAULT_REGISTRY)

        # Every other known registry spec has an explicit Windows default; all Policies keys delete
        for norm, (ckey, _cval, _allowed) in app_main.KNOWN_REGISTRY_SPECS.items():
            if norm == consent_norm:
                continue
            self.assertIn(norm, app_main.WINDOWS_DEFAULT_REGISTRY, f"Missing Windows default for {norm}")
            if "\\policies\\" in f"\\{ckey.lower()}\\":
                self.assertEqual(app_main.WINDOWS_DEFAULT_REGISTRY[norm], {"exists": False})
        for svc in app_main.KNOWN_SERVICES:
            self.assertIn(svc, app_main.WINDOWS_DEFAULT_SERVICES)
        self.assertEqual(app_main.WINDOWS_DEFAULT_SERVICES["dmwappushservice"]["startup_type"], "Manual")
        self.assertEqual(app_main.WINDOWS_DEFAULT_SERVICES["WSearch"]["startup_type"], "AutomaticDelayedStart")

        with tempfile.TemporaryDirectory(prefix="winexhale_test_windef_") as root:
            # No WinExhale dir / no backup.json at all
            sid = "S-1-5-21-1-2-3-1001"
            with mock.patch.object(app_main, "get_known_program_data", return_value=root), \
                 mock.patch.object(app_main, "get_current_user_sid", return_value=sid):
                # Without backup, AcceptedPrivacyPolicy is NEVER touched even with use_windows_defaults=True
                with mock.patch.object(app_main, "apply_registry_value") as m_add, \
                     mock.patch.object(app_main, "delete_registry_value") as m_del:
                    act, _ = app_main.restore_registry_from_backup(
                        r"HKCU\SOFTWARE\Microsoft\Personalization\Settings", "AcceptedPrivacyPolicy",
                        use_windows_defaults=True,
                    )
                    self.assertEqual(act, "no_backup")
                    m_add.assert_not_called()
                    m_del.assert_not_called()

                # Without confirmation flag, restore skips and NEVER creates ProgramData\WinExhale
                act, _ = app_main.restore_registry_from_backup(
                    r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry",
                    use_windows_defaults=False,
                )
                self.assertEqual(act, "no_backup")
                self.assertFalse(os.path.exists(os.path.join(root, "WinExhale")))

                # With confirmation flag: Policy key is deleted
                with mock.patch.object(app_main, "delete_registry_value", return_value=(True, "")) as m_del:
                    act, _ = app_main.restore_registry_from_backup(
                        r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry",
                        use_windows_defaults=True,
                    )
                    self.assertEqual(act, "deleted")
                    m_del.assert_called_once()

                # With confirmation flag: Annoyance non-policy key uses default_regs ("510")
                with mock.patch.object(app_main, "apply_registry_value", return_value=(True, "")) as m_add:
                    act, detail = app_main.restore_registry_from_backup(
                        r"HKCU\Control Panel\Accessibility\StickyKeys", "Flags",
                        use_windows_defaults=True,
                    )
                    self.assertEqual((act, detail), ("restored", "510"))
                    m_add.assert_called_once_with(
                        r"HKCU\Control Panel\Accessibility\StickyKeys", "Flags", "REG_SZ", "510"
                    )

                # With confirmation flag: Service dmwappushservice restored to Manual / Stopped
                with mock.patch.object(app_main, "run_powershell", return_value=(0, "SVC_OK:dmwappushservice\n")) as m_ps:
                    act, _ = app_main.restore_service_from_backup("dmwappushservice", use_windows_defaults=True)
                    self.assertEqual(act, "restored")
                    self.assertIn("-StartupType Manual", m_ps.call_args[0][0])
                    self.assertIn("Stop-Service", m_ps.call_args[0][0])

                # UI confirmation gates Privacy / Annoyances / Performance restore when no backup exists
                app = _FakeAppForLot3(lang="en", confirm_result=False)
                diag = next(it for it in app_main.PRIVACY_ITEMS if it["key"] == "diagtrack")
                app._privacy_vars = [(diag, _DummyVar(True))]
                app.on_privacy_restore()
                self.assertEqual(len(app.confirm_calls), 1)
                self.assertEqual(app.tasks_started, [])

                app._confirm_result = True
                app.on_perf_restore()
                self.assertEqual(len(app.tasks_started), 1)
                self.assertEqual(app.tasks_started[0][1][-1], True)  # use_windows_defaults=True


class TestReadOnlyRealWindowsApis(unittest.TestCase):
    """Strictly read-only, unmocked tests against real Windows APIs."""

    def test_real_readonly_get_current_user_sid(self):
        sid = app_main.get_current_user_sid()
        self.assertIsInstance(sid, str)
        self.assertRegex(sid, r"^S-1-5-\d+(-\d+)*$")

    def test_real_readonly_get_path_security_info_temp_and_windows_dir(self):
        # 1. Windows directory (read-only)
        win_dir = app_main.get_windows_dir()
        owner_sid, write_sids, has_null_dacl = app_main.get_path_security_info(win_dir)
        self.assertFalse(has_null_dacl)
        self.assertRegex(owner_sid, r"^S-1-\d+(-\d+)*$")
        self.assertIsInstance(write_sids, set)
        self.assertNotIn("S-1-5-32-545", write_sids, "BUILTIN\\Users must not have write access to Windows dir")

        # 2. Fresh temporary directory (read-only inspection)
        with tempfile.TemporaryDirectory(prefix="winexhale_test_acl_ro_") as tmp_dir:
            t_owner, t_writers, t_null = app_main.get_path_security_info(tmp_dir)
            self.assertFalse(t_null)
            self.assertRegex(t_owner, r"^S-1-\d+(-\d+)*$")
            self.assertTrue(len(t_writers) >= 1)

    def test_real_readonly_read_service_state(self):
        state = app_main.read_service_state("WSearch")
        self.assertIsInstance(state, dict)
        self.assertIn("exists", state)
        self.assertIsInstance(state["exists"], bool)
        if state["exists"]:
            self.assertIn(state["startup_type"], app_main._ALLOWED_SERVICE_STARTUPS)
            self.assertIn(state["status"], app_main._ALLOWED_SERVICE_STATUSES)


class TestUiDefaultsConfirmationsAndTaskbarDa(unittest.TestCase):
    def test_perf_and_annoyances_switches_default_to_false(self):
        with open(os.path.join(REPO_ROOT, "main.py"), "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        checked = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("_build_perf_tab", "_build_annoyances_tab"):
                checked.add(node.name)
                src = ast.unparse(node)
                self.assertIn("BooleanVar(value=False)", src)
                self.assertNotIn("BooleanVar(value=True)", src)
        self.assertEqual(checked, {"_build_perf_tab", "_build_annoyances_tab"})

    def test_confirmations_gate_debloat_clean_and_explorer_restart(self):
        # Debloat cancelled -> no task started
        app = _FakeAppForLot3(confirm_result=False)
        app._debloat_vars = [(app_main.BLOAT_APPS[0], _DummyVar(True))]
        app.on_debloat()
        self.assertEqual(len(app.confirm_calls), 1)
        self.assertEqual(app.tasks_started, [])

        # Debloat confirmed -> task started
        app._confirm_result = True
        app.on_debloat()
        self.assertEqual(len(app.tasks_started), 1)

        # Clean cancelled -> no task started
        app2 = _FakeAppForLot3(confirm_result=False)
        app2._clean_vars = [("user_temp", _DummyVar(True))]
        app2.on_clean()
        self.assertEqual(len(app2.confirm_calls), 1)
        self.assertEqual(app2.tasks_started, [])

        # Annoyances with bing_search cancelled -> no task started (mock backup present so Explorer prompt runs)
        bing_item = next(it for it in app_main.ANNOYANCE_ITEMS if it["key"] == "bing_search")
        sticky_item = next(it for it in app_main.ANNOYANCE_ITEMS if it["key"] == "sticky_keys")
        app3 = _FakeAppForLot3(confirm_result=False)
        app3._annoyance_vars = [(bing_item, _DummyVar(True))]
        app3.on_annoyances()
        self.assertEqual(len(app3.confirm_calls), 1)
        self.assertEqual(app3.tasks_started, [])
        with mock.patch.object(app_main, "count_missing_backups", return_value=(0, 3)):
            app3.on_annoyances_restore()
        self.assertEqual(len(app3.confirm_calls), 2)
        self.assertEqual(app3.tasks_started, [])

        # Annoyances without bing_search -> no Explorer confirmation required
        app4 = _FakeAppForLot3(confirm_result=False)
        app4._annoyance_vars = [(sticky_item, _DummyVar(True))]
        app4.on_annoyances()
        self.assertEqual(app4.confirm_calls, [])
        self.assertEqual(len(app4.tasks_started), 1)

    def test_widget_confirmation_uses_widget_parent_and_never_grabs_minimized_window(self):
        # 1. JunkCleanerWidget passes parent=self to _confirm_action
        app = _FakeAppForLot3(confirm_result=False)
        widget = object.__new__(app_main.JunkCleanerWidget)
        widget.app = app
        widget._destroyed = False
        widget._clean_async()
        self.assertEqual(len(app.confirm_calls), 1)
        self.assertIs(app.confirm_calls[0][2], widget)

        # 2. _is_window_visible_for_modal rejects iconic/withdrawn windows
        iconic_win = mock.Mock()
        iconic_win.winfo_exists.return_value = True
        iconic_win.state.return_value = "iconic"
        iconic_win.winfo_viewable.return_value = False
        self.assertFalse(app_main.WinExhaleApp._is_window_visible_for_modal(iconic_win))

        visible_win = mock.Mock()
        visible_win.winfo_exists.return_value = True
        visible_win.state.return_value = "normal"
        visible_win.winfo_viewable.return_value = True
        self.assertTrue(app_main.WinExhaleApp._is_window_visible_for_modal(visible_win))

        # 3. _confirm_action on a minimized owner NEVER calls transient() or grab_set()
        fake_self = mock.Mock()
        fake_self.t = lambda k, **kw: k
        fake_self._is_window_visible_for_modal = app_main.WinExhaleApp._is_window_visible_for_modal
        iconic_win.winfo_screenwidth.return_value = 1920
        iconic_win.winfo_screenheight.return_value = 1080
        fake_dlg = mock.Mock()
        with mock.patch.object(app_main.ctk, "CTkToplevel", return_value=fake_dlg) as m_top, \
             mock.patch.object(app_main.ctk, "CTkFrame", return_value=mock.Mock()), \
             mock.patch.object(app_main.ctk, "CTkLabel", return_value=mock.Mock()), \
             mock.patch.object(app_main, "CyberButton", return_value=mock.Mock()), \
             mock.patch.object(app_main, "set_dark_titlebar"):
            app_main.WinExhaleApp._confirm_action(fake_self, "Title", "Message", parent=iconic_win)
        m_top.assert_called_once_with(iconic_win, fg_color=app_main.COL_BG)
        fake_dlg.transient.assert_not_called()
        fake_dlg.grab_set.assert_not_called()

        # 4. _confirm_action on a visible owner DOES call transient(owner) and grab_set()
        visible_win.winfo_screenwidth.return_value = 1920
        visible_win.winfo_screenheight.return_value = 1080
        fake_dlg2 = mock.Mock()
        with mock.patch.object(app_main.ctk, "CTkToplevel", return_value=fake_dlg2) as m_top2, \
             mock.patch.object(app_main.ctk, "CTkFrame", return_value=mock.Mock()), \
             mock.patch.object(app_main.ctk, "CTkLabel", return_value=mock.Mock()), \
             mock.patch.object(app_main, "CyberButton", return_value=mock.Mock()), \
             mock.patch.object(app_main, "set_dark_titlebar"):
            app_main.WinExhaleApp._confirm_action(fake_self, "Title", "Message", parent=visible_win)
        m_top2.assert_called_once_with(visible_win, fg_color=app_main.COL_BG)
        fake_dlg2.transient.assert_called_once_with(visible_win)
        fake_dlg2.grab_set.assert_called_once()

    def test_taskbarda_refusal_is_detected_and_reported_clearly(self):
        app = _FakeAppForLot3(lang="en")
        taskbar_item = next(it for it in app_main.ANNOYANCE_ITEMS if it["key"] == "taskbar_widgets")

        def fake_apply(_key, val, _rtype, _data):
            if val == "TaskbarDa":
                return False, "ERROR: Access is denied."
            return True, ""

        with mock.patch.object(app_main, "backup_registry_initial", return_value=True), \
             mock.patch.object(app_main, "apply_registry_value", side_effect=fake_apply):
            app._task_annoyances([(taskbar_item, _DummyVar(True))], restore=False)

        self.assertTrue(
            any(msg == app.t("log_taskbarda_blocked") and lvl == "warn" for msg, lvl in app.logs),
            f"Expected TaskbarDa protection warning, got: {app.logs}",
        )
        self.assertTrue(
            any("ShellFeedsTaskbarViewMode" in msg and lvl == "info" for msg, lvl in app.logs),
            "Sibling registry value must still be applied",
        )

    def test_privacy_restore_restores_services_and_regs_from_backup(self):
        app = _FakeAppForLot3(lang="en")
        diag_item = next(it for it in app_main.PRIVACY_ITEMS if it["key"] == "diagtrack")
        adid_item = next(it for it in app_main.PRIVACY_ITEMS if it["key"] == "adid")
        app._privacy_vars = [(diag_item, _DummyVar(True)), (adid_item, _DummyVar(True))]
        with mock.patch.object(app_main, "count_missing_backups", return_value=(0, 3)):
            app.on_privacy_restore()
        self.assertEqual(len(app.tasks_started), 1)

        with mock.patch.object(app_main, "restore_service_from_backup", return_value=("restored", "SVC_OK:DiagTrack\n")) as m_svc, \
             mock.patch.object(app_main, "restore_registry_from_backup", return_value=("deleted", "")) as m_reg:
            app._task_privacy_restore([(diag_item, _DummyVar(True)), (adid_item, _DummyVar(True))])
        m_svc.assert_called_once_with("DiagTrack", use_windows_defaults=False)
        self.assertEqual(m_reg.call_count, len(adid_item["regs"]))


if __name__ == "__main__":
    unittest.main()
