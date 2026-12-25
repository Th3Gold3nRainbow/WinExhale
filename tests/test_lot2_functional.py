import os
import subprocess
import sys
import threading
import time
import unittest
import uuid
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import main as app_main


class _DummyVar:
    def __init__(self, value):
        self.value = value
        self.history = [value]

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        self.history.append(value)


class _DummyWidget:
    def __init__(self):
        self.config_calls = []

    def configure(self, **kwargs):
        self.config_calls.append(kwargs)


class _FakeApp:
    """Minimal harness mirroring WinExhaleApp's task lock, logging, and startup callbacks without Tk."""

    def __init__(self, lang="en"):
        self.lang = lang
        self.busy = False
        self._app_destroyed = False
        self._task_lock = threading.Lock()
        self._pending_startup_refresh = False
        self._startup_loaded = False
        self._busy_widgets = []
        self._startup_switches = []
        self.logs = []
        self.after_queue = []
        self.populated_items = None
        self.cfg = {}
        self.junk_widget_window = None
        self.dns_widget_window = None

    t = app_main.WinExhaleApp.t
    _set_busy_ui = app_main.WinExhaleApp._set_busy_ui
    try_begin_task = app_main.WinExhaleApp.try_begin_task
    finish_task_from_worker = app_main.WinExhaleApp.finish_task_from_worker
    _post = app_main.WinExhaleApp._post
    _run_task = app_main.WinExhaleApp._run_task
    on_startup_refresh = app_main.WinExhaleApp.on_startup_refresh
    on_startup_toggle = app_main.WinExhaleApp.on_startup_toggle
    _task_startup_toggle = app_main.WinExhaleApp._task_startup_toggle
    _task_startup_refresh = app_main.WinExhaleApp._task_startup_refresh
    _on_lang_change = app_main.WinExhaleApp._on_lang_change

    def winfo_exists(self):
        return not self._app_destroyed

    def log(self, message, level="info"):
        self.logs.append((message, level))

    def after(self, _ms, fn):
        self.after_queue.append(fn)

    def drain_after(self):
        while self.after_queue:
            fn = self.after_queue.pop(0)
            fn()

    def _populate_startup_rows(self, items):
        self.populated_items = items

    def rebuild_ui(self):
        pass


class TestPowerPlanGuids(unittest.TestCase):
    def test_balanced_and_high_perf_guids_are_valid(self):
        self.assertEqual(app_main.BALANCED_GUID, "381b4222-f694-41f0-9685-ff5bb260df2e")
        self.assertEqual(app_main.HIGH_PERF_GUID, "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c")
        self.assertEqual(str(uuid.UUID(app_main.BALANCED_GUID)), app_main.BALANCED_GUID)
        self.assertEqual(str(uuid.UUID(app_main.HIGH_PERF_GUID)), app_main.HIGH_PERF_GUID)


class TestDnsAdapterAndHelpers(unittest.TestCase):
    def test_single_adapter_detection_uses_default_route_metric_and_no_ethernet_fallback(self):
        self.assertFalse(hasattr(app_main.DNSOptimizerWidget, "_get_active_adapter"))

        with mock.patch.object(app_main, "run_powershell", return_value=(0, "Wi-Fi 6\n")) as m_ps:
            adapter = app_main.get_active_network_adapter()
            self.assertEqual(adapter, "Wi-Fi 6")
            script = m_ps.call_args[0][0]
            self.assertIn("Get-NetRoute", script)
            self.assertIn("0.0.0.0/0", script)
            self.assertIn("RouteMetric", script)
            self.assertIn("InterfaceMetric", script)
            self.assertNotIn("LinkSpeed", script)

        with mock.patch.object(app_main, "run_powershell", return_value=(0, "\n")):
            self.assertIsNone(app_main.get_active_network_adapter())

        with mock.patch.object(app_main, "run_powershell", return_value=(1, "error")):
            self.assertIsNone(app_main.get_active_network_adapter())

    def test_apply_and_reset_dns_check_return_code(self):
        with mock.patch.object(app_main, "run_powershell", return_value=(0, "")) as m_ps, \
             mock.patch.object(app_main, "run_simple", return_value=(0, "")) as m_simple:
            ok, err = app_main.apply_dns_for_adapter("Wi-Fi", "1.1.1.1", "1.0.0.1")
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertIn("Set-DnsClientServerAddress", m_ps.call_args[0][0])
            self.assertEqual(m_simple.call_args[0][0], [app_main.system_exe("ipconfig.exe"), "/flushdns"])

        with mock.patch.object(app_main, "run_powershell", return_value=(1, "Access denied")) as m_ps, \
             mock.patch.object(app_main, "run_simple") as m_simple:
            ok, err = app_main.apply_dns_for_adapter("Wi-Fi", "1.1.1.1", "1.0.0.1")
            self.assertFalse(ok)
            self.assertIn("Access denied", err)
            m_simple.assert_not_called()

        with mock.patch.object(app_main, "run_powershell", return_value=(1, "Failed reset")) as m_ps, \
             mock.patch.object(app_main, "run_simple") as m_simple:
            ok, err = app_main.reset_dns_for_adapter("Wi-Fi")
            self.assertFalse(ok)
            self.assertIn("Failed reset", err)
            m_simple.assert_not_called()

    def test_dns_widget_reports_failure_and_missing_adapter(self):
        app = _FakeApp(lang="en")
        widget = object.__new__(app_main.DNSOptimizerWidget)
        widget.app = app
        widget._destroyed = False
        widget.results = {"Cloudflare": 12.0}
        widget.apply_btn = _DummyWidget()
        widget.reset_btn = _DummyWidget()
        widget.status_lbl = _DummyWidget()
        widget.after_queue = []
        widget.winfo_exists = lambda: True
        widget.after = lambda _ms, fn: widget.after_queue.append(fn)

        # Case 1: Set-DnsClientServerAddress fails -> error displayed in COL_ERROR
        with mock.patch.object(app_main, "get_active_network_adapter", return_value="Wi-Fi"), \
             mock.patch.object(app_main, "apply_dns_for_adapter", return_value=(False, "Denied")):
            widget._apply_best_async()
            # Wait briefly for worker thread to queue UI callback
            deadline = time.time() + 3.0
            while not widget.after_queue and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(widget.after_queue, "Widget UI callback was not queued")
            while widget.after_queue:
                widget.after_queue.pop(0)()
            app.drain_after()

        last_status = widget.status_lbl.config_calls[-1]
        self.assertEqual(last_status["text_color"], app_main.COL_ERROR)
        self.assertIn("Denied", last_status["text"])

        # Case 2: No active adapter -> error displayed in COL_ERROR (never 'Ethernet')
        with mock.patch.object(app_main, "get_active_network_adapter", return_value=None):
            widget._reset_async()
            deadline = time.time() + 3.0
            while not widget.after_queue and time.time() < deadline:
                time.sleep(0.02)
            while widget.after_queue:
                widget.after_queue.pop(0)()
            app.drain_after()

        last_status = widget.status_lbl.config_calls[-1]
        self.assertEqual(last_status["text_color"], app_main.COL_ERROR)
        self.assertEqual(last_status["text"], app.t("widget_no_adapter"))


class TestSubprocessEncodingAndWinget(unittest.TestCase):
    def test_run_powershell_forces_utf8_and_devnull(self):
        with mock.patch.object(app_main.subprocess, "run") as m_run:
            m_run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            app_main.run_powershell("Write-Output 'hi'")
            kwargs = m_run.call_args[1]
            cmd = m_run.call_args[0][0]
            self.assertEqual(kwargs["encoding"], "utf-8")
            self.assertEqual(kwargs["errors"], "replace")
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertIn("OutputEncoding", cmd[-1])
            self.assertIn("UTF8Encoding", cmd[-1])

        # Real UTF-8 round-trip through PowerShell
        rc, out = app_main.run_powershell("Write-Output 'éàü€'", timeout=15)
        self.assertEqual(rc, 0)
        self.assertIn("éàü€", out)

    def test_run_simple_uses_oem_and_devnull(self):
        with mock.patch.object(app_main.subprocess, "run") as m_run:
            m_run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            app_main.run_simple([app_main.system_exe("ipconfig.exe"), "/flushdns"])
            kwargs = m_run.call_args[1]
            self.assertEqual(kwargs["encoding"], "oem")
            self.assertEqual(kwargs["errors"], "replace")
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_winget_hard_timeout_kills_hanging_process(self):
        real_popen = subprocess.Popen
        spawned = []

        def fake_popen(_cmd, **kwargs):
            self.assertEqual(kwargs["encoding"], "utf-8")
            self.assertEqual(kwargs["errors"], "replace")
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            proc = real_popen(
                [sys.executable, "-c", "import time; print('starting', flush=True); time.sleep(30)"],
                stdout=kwargs["stdout"],
                stderr=kwargs["stderr"],
                stdin=kwargs["stdin"],
                text=kwargs["text"],
                encoding=kwargs["encoding"],
                errors=kwargs["errors"],
                bufsize=kwargs["bufsize"],
                creationflags=kwargs["creationflags"],
            )
            spawned.append(proc)
            return proc

        t0 = time.perf_counter()
        with mock.patch.object(app_main.subprocess, "Popen", side_effect=fake_popen):
            rc, timed_out, lines = app_main.run_winget_install("winget.exe", "Test.Pkg", timeout=0.4)
        elapsed = time.perf_counter() - t0

        self.assertTrue(timed_out)
        self.assertEqual(rc, 124)
        self.assertLess(elapsed, 5.0)
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll(), "Hanging child process must have been killed")

    def test_winget_already_installed_detection(self):
        self.assertTrue(app_main.is_winget_already_installed(-1978335189, []))
        self.assertTrue(app_main.is_winget_already_installed(0x8A15002B, []))
        self.assertTrue(app_main.is_winget_already_installed(-1978335135, []))
        self.assertTrue(
            app_main.is_winget_already_installed(1, ["Found an existing package already installed."])
        )
        self.assertTrue(
            app_main.is_winget_already_installed(1, ["Un package existant est déjà installé. Aucune mise à jour disponible."])
        )
        self.assertFalse(app_main.is_winget_already_installed(1, ["Installer download failed"]))


class TestRestorePointVerification(unittest.TestCase):
    def test_ps_restore_point_verifies_with_get_computer_restore_point(self):
        script = app_main.ps_restore_point()
        self.assertIn("Get-ComputerRestorePoint", script)
        self.assertIn("SequenceNumber", script)
        self.assertIn("Checkpoint-Computer", script)
        self.assertIn("$maxAfter -gt $maxBefore", script)

    def test_parse_restore_point_output(self):
        self.assertEqual(app_main.parse_restore_point_output(0, "RP_OK:15\n"), ("ok", "15", []))
        self.assertEqual(
            app_main.parse_restore_point_output(0, "RP_SKIPPED:24h limit reached\n"),
            ("skipped", "24h limit reached", []),
        )
        self.assertEqual(
            app_main.parse_restore_point_output(1, "RP_ERR:Disabled\n"),
            ("error", "Disabled", []),
        )
        status, detail, _raw = app_main.parse_restore_point_output(1, "Unexpected failure")
        self.assertEqual(status, "error")
        self.assertIn("Unexpected failure", detail)


class TestWidgetsLockLifecycleAndTranslations(unittest.TestCase):
    def test_shared_lock_prevents_parallel_tasks_and_triggers_pending_startup_refresh(self):
        app = _FakeApp(lang="en")
        self.assertTrue(app.try_begin_task())
        self.assertTrue(app.busy)

        # Second caller (widget or main task) is refused while lock is held
        self.assertFalse(app.try_begin_task())

        # Startup refresh requested while busy is deferred
        app.on_startup_refresh()
        self.assertTrue(app._pending_startup_refresh)

        # When first task finishes, pending startup refresh is scheduled automatically
        with mock.patch.object(app, "on_startup_refresh") as m_refresh:
            app.finish_task_from_worker(log_done=True)
            app.drain_after()
            self.assertFalse(app.busy)
            self.assertFalse(app._pending_startup_refresh)
            m_refresh.assert_called_once()

    def test_destroyed_widget_ignores_callbacks(self):
        for cls in (app_main.JunkCleanerWidget, app_main.DNSOptimizerWidget):
            widget = object.__new__(cls)
            widget._destroyed = True
            called = []
            queued = []
            widget.after = lambda _ms, fn: queued.append(fn)
            widget.winfo_exists = lambda: False

            widget._safe_after(lambda: called.append(True))
            self.assertEqual(queued, [])
            self.assertEqual(called, [])

            # Also verify callback already queued before destruction does not run after destruction
            widget._destroyed = False
            widget.winfo_exists = lambda: True
            widget._safe_after(lambda: called.append(True))
            self.assertEqual(len(queued), 1)
            widget._destroyed = True
            queued.pop(0)()
            self.assertEqual(called, [])

    def test_language_change_rebuilds_open_widgets(self):
        app = _FakeApp(lang="en")
        junk_w = mock.Mock(_destroyed=False)
        junk_w.winfo_exists.return_value = True
        dns_w = mock.Mock(_destroyed=False)
        dns_w.winfo_exists.return_value = True
        app.junk_widget_window = junk_w
        app.dns_widget_window = dns_w

        with mock.patch.object(app_main, "save_config", return_value=True):
            app._on_lang_change("Français")

        self.assertEqual(app.lang, "fr")
        junk_w.rebuild_ui.assert_called_once()
        dns_w.rebuild_ui.assert_called_once()

    def test_translations_have_matching_en_and_fr_keys(self):
        en_keys = set(app_main.TRANSLATIONS["en"].keys())
        fr_keys = set(app_main.TRANSLATIONS["fr"].keys())
        self.assertEqual(en_keys, fr_keys)


class TestStartupToggleFailureRevert(unittest.TestCase):
    def test_startup_toggle_failure_reverts_switch_and_logs_error(self):
        app = _FakeApp(lang="en")
        item = {"source": "Folder", "name": "demo.lnk", "command": "demo.lnk", "disabled": False}
        var = _DummyVar(False)  # User clicked switch from True -> False (disabling)

        # Case 1: busy -> immediate revert without starting worker
        self.assertTrue(app.try_begin_task())
        app.on_startup_toggle(item, var)
        self.assertTrue(var.get(), "Switch must revert to real state (True) when busy")
        app.finish_task_from_worker(log_done=False)
        app.drain_after()

        # Case 2: toggle fails AND re-scan also fails (e.g. reparse point) -> revert + error logged
        var2 = _DummyVar(False)
        with mock.patch.object(app_main, "startup_toggle_folder", side_effect=ValueError("reparse point")), \
             mock.patch.object(app_main, "scan_startup_items", side_effect=ValueError("reparse point")):
            app._task_startup_toggle(item, var2)
            app.drain_after()

        self.assertTrue(var2.get(), "Switch must revert to real state (True) on toggle failure")
        error_logs = [msg for msg, lvl in app.logs if lvl == "error"]
        self.assertTrue(any("demo.lnk" in msg and "reparse point" in msg for msg in error_logs))

        # Case 3: registry enable fails -> switch reverts to False (still disabled) + error logged
        reg_item = {"source": "HKLM", "name": "TestApp", "command": "x.exe", "disabled": True}
        var3 = _DummyVar(True)  # User tried to enable (False -> True)
        app.logs.clear()
        with mock.patch.object(app_main, "startup_toggle_registry", side_effect=PermissionError("Access denied")), \
             mock.patch.object(app_main, "scan_startup_items", return_value=[reg_item]):
            app._task_startup_toggle(reg_item, var3)
            app.drain_after()

        self.assertFalse(var3.get(), "Switch must revert to real state (False) on registry failure")
        error_logs = [msg for msg, lvl in app.logs if lvl == "error"]
        self.assertTrue(any("TestApp" in msg and "Access denied" in msg for msg in error_logs))


class TestPingFallbackRegex(unittest.TestCase):
    def test_parse_ping_latency_en_and_fr_variants(self):
        cases = [
            ("Minimum = 10ms, Maximum = 14ms, Average = 12ms", 12.0),
            ("Minimum = 10 ms, Maximum = 14 ms, Average = 12 ms", 12.0),
            ("Minimum = 0ms, Maximum = 0ms, Average = <1ms", 0.5),
            ("Minimum = 0 ms, Maximum = 0 ms, Average = < 1 ms", 0.5),
            ("Minimum = 10ms, Maximum = 14ms, Moyenne = 12ms", 12.0),
            ("Minimum = 10 ms, Maximum = 14 ms, Moyenne = 12 ms", 12.0),
            ("Minimum = 0ms, Maximum = 0ms, Moyenne = <1ms", 0.5),
            ("Minimum = 0 ms, Maximum = 0 ms, Moyenne = < 1 ms", 0.5),
            ("Request timed out.", None),
            ("", None),
        ]
        for sample, expected in cases:
            with self.subTest(sample=sample):
                self.assertEqual(app_main.parse_ping_latency_ms(sample), expected)

    def test_measure_dns_latency_falls_back_to_ping(self):
        with mock.patch.object(app_main.socket, "socket", side_effect=OSError("blocked")), \
             mock.patch.object(app_main.time, "sleep", return_value=None), \
             mock.patch.object(app_main, "run_simple", return_value=(0, "Moyenne = <1ms")) as m_simple:
            lat = app_main.measure_dns_latency("1.1.1.1", iterations=1)
            self.assertEqual(lat, 0.5)
            self.assertEqual(m_simple.call_args[0][0][0], app_main.system_exe("ping.exe"))


if __name__ == "__main__":
    unittest.main()
