import json
import re
import subprocess
from pathlib import Path

from django.test import SimpleTestCase

from core.release_contract_assertions import assert_forward_compatible_release_identity

ROOT = Path(__file__).resolve().parents[1]


class R130ProductionCleanupContractTests(SimpleTestCase):
    def source(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_release_identity_advances_from_r129(self):
        assert_forward_compatible_release_identity(self, self.source, min_revision=42)
        manifest = json.loads(self.source("OPAL_UPDATE_MANIFEST.json"))
        baseline = re.search(r"\bR(\d+)\b", manifest["baseline"])
        self.assertIsNotNone(baseline)
        self.assertLess(int(baseline.group(1)), manifest["package_revision"])
        self.assertIn(manifest.get("code_only"), (True, False))

    def test_single_css_authority_and_current_cache_identity(self):
        css_files = sorted(
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("*.css")
            if not ({".git", ".venv"} & set(p.relative_to(ROOT).parts))
        )
        self.assertEqual(css_files, ["static/css/opal_theme_system.css"])
        base = self.source("templates/base/base.html")
        base_match = re.search(r"opal_theme_system\.css' %\}\?v=([A-Za-z0-9.-]+)", base)
        self.assertIsNotNone(base_match)
        current_token = base_match.group(1)
        manifest = json.loads(self.source("OPAL_UPDATE_MANIFEST.json"))
        self.assertIn(f"r{manifest['package_revision']}-", current_token)
        for relative in (
            "templates/base/base.html",
            "templates/registration/auth_base.html",
            "templates/admissions/registration_receipt.html",
            "templates/admissions/fee_payment_receipt.html",
            "templates/students/student_360_print.html",
        ):
            source = self.source(relative)
            matches = re.findall(r"opal_theme_system\.css' %\}\?v=([A-Za-z0-9.-]+)", source)
            self.assertEqual(matches, [current_token], relative)

    def test_global_academic_context_is_read_only(self):
        source = self.source("core/context_processors.py")
        self.assertIn("request_academic_context(request, persist=False)", source)
        self.assertNotIn("request_academic_context(request, persist=True)", source)

    def test_safe_live_status_cache_is_short_lived(self):
        source = self.source("timetable/live_services.py")
        self.assertIn("from django.core.cache import cache", source)
        self.assertIn('cache.set(cache_key, result, 10)', source)
        self.assertIn('cache.get(cache_key)', source)

    def test_teacher_portal_reuses_live_status_in_global_context(self):
        view = self.source("teachers/views.py")
        processor = self.source("timetable/context_processors.py")
        self.assertIn("request._opal_live_schedule = live_status", view)
        self.assertIn('getattr(request, "_opal_live_schedule", None)', processor)

    def test_cleanup_removed_old_per_release_install_notes(self):
        old = [
            "INSTALL_OPAL_UPDATE_131_7_R129_AR.md",
            "OPAL_UPDATE_131_7_R129_RELEASE_NOTES_AR.md",
            "INSTALL_OPAL_UPDATE_131_7_R128_AR.md",
            "OPAL_UPDATE_131_7_R128_RELEASE_NOTES_AR.md",
            "OPAL_UPDATE_131_7_R128_CHANGED_FILES.txt",
        ]
        for relative in old:
            self.assertFalse((ROOT / relative).exists(), relative)

    def test_no_runtime_artifacts_are_tracked_in_tree(self):
        forbidden_suffixes = {".pyc", ".pyo", ".bak", ".old", ".orig"}
        forbidden_names = {".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
        repository_paths = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT,
            check=True,
            capture_output=True,
        ).stdout.split(b"\0")
        found = []
        for raw_path in repository_paths:
            if not raw_path:
                continue
            relative = Path(raw_path.decode("utf-8", errors="surrogateescape"))
            if any(part in forbidden_names for part in relative.parts) or relative.suffix.lower() in forbidden_suffixes:
                found.append(relative.as_posix())
        self.assertEqual(found, [], found)
