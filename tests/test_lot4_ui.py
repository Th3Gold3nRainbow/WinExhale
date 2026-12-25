import ast
import ctypes
import os
import sys
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import customtkinter as ctk
from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
import main as app_main


def _count_widgets(widget):
    total = 1
    for child in widget.winfo_children():
        total += _count_widgets(child)
    return total


class TestDpiAndWindowGeometry(unittest.TestCase):
    def test_get_startup_dpi_scale_100_125_150_200(self):
        for dpi, expected in ((96, 1.0), (120, 1.25), (144, 1.5), (192, 2.0)):
            with self.subTest(dpi=dpi):
                with mock.patch.object(app_main.ctypes.windll.user32, "GetDpiForSystem", return_value=dpi):
                    self.assertEqual(app_main.get_startup_dpi_scale(), expected)

    def test_configure_startup_dpi_scaling_applies_single_scale_without_polling(self):
        for scale in (1.0, 1.25, 1.5):
            with self.subTest(scale=scale):
                applied = app_main.configure_startup_dpi_scaling(scale=scale)
                self.assertEqual(applied, scale)
                self.assertTrue(ScalingTracker.deactivate_automatic_dpi_awareness)
                self.assertTrue(ScalingTracker.update_loop_running)
                self.assertEqual(ScalingTracker.widget_scaling, scale)
                self.assertEqual(ScalingTracker.window_scaling, scale)
                # Calling check_dpi_scaling must be a harmless no-op (no polling)
                self.assertIsNone(ScalingTracker.check_dpi_scaling())

        # Restore 1.0 for subsequent tests
        app_main.configure_startup_dpi_scaling(scale=1.0)

    def test_compute_window_geometry_fits_1366x768_at_100_125_150(self):
        for scale in (1.0, 1.25, 1.5):
            with self.subTest(scale=scale):
                w, h, mw, mh = app_main.compute_window_geometry(1366, 768, scale=scale)
                self.assertLessEqual(mw, w)
                self.assertLessEqual(mh, h)
                self.assertLessEqual(w * scale, 1366)
                self.assertLessEqual(h * scale, 768 - 40)

        # At 1366x768 @ 100%, minsize is well under 1000x720
        w, h, mw, mh = app_main.compute_window_geometry(1366, 768, scale=1.0)
        self.assertEqual((w, h, mw, mh), (960, 650, 820, 560))

    def test_console_height_is_reduced(self):
        with open(os.path.join(REPO_ROOT, "main.py"), "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_build_console":
                src = ast.unparse(node)
                self.assertIn("height=120", src)
                self.assertNotIn("height=185", src)
                return
        self.fail("_build_console not found")


class TestDarkTitlebarAndLazyTabs(unittest.TestCase):
    def test_set_dark_titlebar_passes_boolean_1_not_2(self):
        fake_win = mock.Mock()
        fake_win.winfo_id.return_value = 12345
        captured_values = []

        def fake_dwm(_hwnd, _attr, pv_attr, _cb_attr):
            val = ctypes.cast(pv_attr, ctypes.POINTER(ctypes.c_int)).contents.value
            captured_values.append(val)
            return 0

        with mock.patch.object(app_main.ctypes.windll.user32, "GetParent", return_value=12345), \
             mock.patch.object(app_main.ctypes.windll.dwmapi, "DwmSetWindowAttribute", side_effect=fake_dwm):
            app_main.set_dark_titlebar(fake_win)

        self.assertEqual(captured_values, [1])

    def test_lazy_tab_building_and_dpi_scales_on_real_window(self):
        app_main.configure_startup_dpi_scaling(scale=1.25)
        ctk.set_appearance_mode("dark")
        theme_path = app_main.find_resource("winexhale_theme.json") or "winexhale_theme.json"
        ctk.set_default_color_theme(theme_path)

        with mock.patch.object(app_main, "load_config", return_value={"language": "en"}), \
             mock.patch.object(app_main, "scan_startup_items", return_value=[]), \
             mock.patch.object(app_main, "get_active_network_adapter", return_value="Ethernet"):
            app = app_main.WinExhaleApp()
            try:
                app.update()
                # DPI scaling applied at 1.25 without automatic DPI polling
                self.assertEqual(ScalingTracker.get_widget_scaling(app), 1.25)
                self.assertEqual(ScalingTracker.get_window_scaling(app), 1.25)

                # Only active tab built at startup -> widget count well below eager 750
                self.assertEqual(app._built_tabs, {"Debloat"})
                initial_count = _count_widgets(app)
                self.assertLess(initial_count, 200)

                # Toggle first Debloat item, switch through tabs, and verify:
                # 1) inactive tab widgets are destroyed (widget count stays lean, never 750)
                # 2) user selections persist when returning to Debloat
                first_app, first_var = app._debloat_vars[0]
                first_var.set(True)
                app._state_debloat[first_app["pattern"]] = True

                app.tabview._segmented_button_callback("Privacy")
                self.assertIn("Privacy", app._built_tabs)
                self.assertLess(_count_widgets(app), 220)

                app.tabview._segmented_button_callback("Performance")
                app.tabview._segmented_button_callback("DNS Optimizer")
                app.tabview._segmented_button_callback("Junk Cleaner")
                self.assertLess(_count_widgets(app), 220)

                # Return to Debloat -> selection preserved
                app.tabview._segmented_button_callback("Debloat")
                self.assertTrue(app._debloat_vars[0][1].get())
            finally:
                app.destroy()
                app_main.configure_startup_dpi_scaling(scale=1.0)

    def test_pure_tcl_configure_filter_and_smooth_drag_throttling(self):
        app_main.configure_startup_dpi_scaling(scale=1.0)
        ctk.set_appearance_mode("dark")
        theme_path = app_main.find_resource("winexhale_theme.json") or "winexhale_theme.json"
        ctk.set_default_color_theme(theme_path)

        with mock.patch.object(app_main, "load_config", return_value={"language": "en"}), \
             mock.patch.object(app_main, "scan_startup_items", return_value=[]), \
             mock.patch.object(app_main, "get_active_network_adapter", return_value="Ethernet"):
            app = app_main.WinExhaleApp()
            try:
                app.update()
                # 1. Pure-Tcl <Configure> script filters position-only moves with 0 Python calls
                bind_script = app.tk.call("bind", str(app), "<Configure>")
                self.assertIn("::wx_cfg_w", bind_script)
                self.assertIn("::wx_cfg_h", bind_script)

                # 2. Smooth 125 Hz drag handler throttles rapid motion bursts and snaps on release
                state = getattr(app, "_smooth_drag_state", None)
                self.assertIsNotNone(state)
                drag_target = app.header._canvas
                drag_target.event_generate("<ButtonPress-1>", x=10, y=10, rootx=200, rooty=200)
                for i in range(60):
                    drag_target.event_generate("<B1-Motion>", x=10, y=10, rootx=200 + i, rooty=200 + i)
                drag_target.event_generate("<ButtonRelease-1>", x=10, y=10, rootx=259, rooty=259)
                app.update()

                self.assertGreater(state["throttled_count"], 40)
                self.assertGreaterEqual(state["passed_count"], 1)
                self.assertFalse(state["dragging"])
                self.assertIsNone(state["pending_pos"])
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()
