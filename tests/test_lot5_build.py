import ast
import pathlib
import re
import tempfile
import unittest

import main


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestLot5BuildAndMetadata(unittest.TestCase):
    def test_single_spec_file_only(self):
        spec_files = sorted(p.name for p in REPO_ROOT.glob("*.spec"))
        self.assertEqual(spec_files, ["WinExhale.spec"])

    def test_spec_injects_version_bundles_theme_and_disables_upx(self):
        spec_path = REPO_ROOT / "WinExhale.spec"
        spec_src = spec_path.read_text(encoding="utf-8")

        # Execute WinExhale.spec with stubbed PyInstaller symbols in a temp distpath
        captured = {}

        def fake_analysis(*args, **kwargs):
            captured["analysis_args"] = args
            captured["analysis_kwargs"] = kwargs
            return type("FakeAnalysis", (), {
                "pure": [], "scripts": [], "binaries": [], "datas": kwargs.get("datas", []),
            })()

        def fake_pyz(pure):
            return ("PYZ", pure)

        def fake_exe(*args, **kwargs):
            captured["exe_args"] = args
            captured["exe_kwargs"] = kwargs
            return ("EXE", kwargs)

        with tempfile.TemporaryDirectory() as td:
            ns = {
                "SPECPATH": str(REPO_ROOT),
                "DISTPATH": td,
                "Analysis": fake_analysis,
                "PYZ": fake_pyz,
                "EXE": fake_exe,
            }
            exec(compile(spec_src, str(spec_path), "exec"), ns)

            self.assertEqual(ns["APP_VERSION"], main.APP_VERSION)
            self.assertEqual(
                captured["exe_kwargs"]["name"],
                f"WinExhale_v{main.APP_VERSION}_Portable",
            )
            self.assertIs(captured["exe_kwargs"]["upx"], False)
            self.assertIs(captured["exe_kwargs"]["uac_admin"], True)
            self.assertIn(
                ("winexhale_theme.json", "."),
                captured["analysis_kwargs"]["datas"],
            )
            self.assertIn(
                "pywinstyles",
                captured["analysis_kwargs"]["hiddenimports"],
            )
            version_iss = pathlib.Path(td, "version.iss").read_text(encoding="utf-8")
            self.assertEqual(
                version_iss.strip(),
                f'#define MyAppVersion "{main.APP_VERSION}"',
            )

    def test_installer_iss_uses_injected_version_and_matches_spec_output(self):
        iss = (REPO_ROOT / "installer.iss").read_text(encoding="utf-8")
        # Version must NOT be hardcoded inside installer.iss
        self.assertIsNone(re.search(r'^#define\s+MyAppVersion\b', iss, re.MULTILINE))
        self.assertIn("#ifndef MyAppVersion", iss)
        self.assertIn('#include "dist\\version.iss"', iss)
        # Source executable and output installer name must match WinExhale.spec
        self.assertIn(r'Source: "dist\WinExhale_v{#MyAppVersion}_Portable.exe"', iss)
        self.assertIn("OutputBaseFilename=WinExhale_v{#MyAppVersion}_Setup", iss)

    def test_requirements_pinned_and_pywin32_removed(self):
        runtime_lines = [
            line.strip()
            for line in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        build_lines = [
            line.strip()
            for line in (REPO_ROOT / "requirements-build.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

        self.assertTrue(runtime_lines)
        self.assertTrue(build_lines)

        for line in runtime_lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[A-Za-z0-9_.-]+$")
            self.assertNotIn("pywin32", line.lower())
            self.assertNotIn("pyinstaller", line.lower())

        for line in build_lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[A-Za-z0-9_.-]+$")

        build_pkgs = {line.split("==", 1)[0].lower() for line in build_lines}
        self.assertIn("pyinstaller", build_pkgs)
        self.assertIn("pyflakes", build_pkgs)

    def test_workflow_uses_spec_dispatch_tag_ci_checks_and_sha256(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "build-release.yml").read_text(encoding="utf-8")
        # Uses WinExhale.spec (and does not hardcode an old version)
        self.assertIn("pyinstaller WinExhale.spec --noconfirm --clean", wf)
        self.assertNotIn("v1.3.0", wf)
        # Verifies winexhale_theme.json is present & bundled
        self.assertIn("winexhale_theme.json", wf)
        # Injects APP_VERSION into ISCC
        self.assertIn('"/DMyAppVersion=$env:APP_VERSION" installer.iss', wf)
        # Fixes workflow_dispatch tag_name handling (never `github.ref_name || ...`)
        self.assertNotIn("github.ref_name ||", wf)
        self.assertIn("inputs.tag_name", wf)
        self.assertIn("steps.meta.outputs.release_tag", wf)
        # Runs pyflakes and unittest in CI
        self.assertIn("pyflakes main.py tests", wf)
        self.assertIn("unittest discover -s tests -v", wf)
        # Generates and publishes SHA-256 checksums
        self.assertIn("Get-FileHash", wf)
        self.assertIn("SHA256SUMS.txt", wf)
        self.assertIn("requirements-build.txt", wf)

    def test_main_translations_parity_and_no_duplicate_keys(self):
        # Parity between en and fr
        en_keys = set(main.TRANSLATIONS["en"].keys())
        fr_keys = set(main.TRANSLATIONS["fr"].keys())
        self.assertEqual(en_keys, fr_keys)
        self.assertIn("tab_startup", en_keys)

        # AST check: zero duplicate string keys in any dict literal in main.py
        tree = ast.parse((REPO_ROOT / "main.py").read_text(encoding="utf-8"))
        duplicates = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                seen = set()
                for key in node.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        if key.value in seen:
                            duplicates.append((node.lineno, key.value))
                        seen.add(key.value)
        self.assertEqual(duplicates, [])

    def test_main_has_no_unused_wintypes_import_and_valid_balanced_guid(self):
        src = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("import wintypes", src)
        self.assertEqual(main.BALANCED_GUID, "381b4222-f694-41f0-9685-ff5bb260df2e")

    def test_docs_urls_output_names_and_accuracy(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        index_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")

        for doc in (readme, index_html):
            self.assertNotIn("yourusername", doc)
            self.assertIn(f"WinExhale_v{main.APP_VERSION}_Portable.exe", doc)
            self.assertIn(f"WinExhale_v{main.APP_VERSION}_Setup.exe", doc)
            self.assertIn("requirements-build.txt", doc)

        # False claims removed
        self.assertNotIn("Purges locked", readme)
        self.assertNotIn("log dumps", readme)
        self.assertNotIn("Pings top DNS providers", readme)
        self.assertIn("TCP port 53", readme)

        self.assertNotIn("creates a System Restore Point before batch operations", index_html)
        self.assertNotIn("applies the fastest resolver automatically", index_html)
        self.assertNotIn("detach any module into a floating widget", index_html)
        self.assertIn("TCP port 53", index_html)


if __name__ == "__main__":
    unittest.main()
