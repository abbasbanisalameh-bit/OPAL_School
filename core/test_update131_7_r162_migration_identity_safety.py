import importlib
import json
import tempfile
import zipfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from core.release_identity_migrations import manifest_is_newer
from core.update_engine_runtime import _archive_requires_database_safety


class R162ReleaseIdentityMigrationSafetyTests(SimpleTestCase):
    newer_manifest = {
        "schema": 2,
        "product": "OPAL ERP",
        "version": "131.7",
        "version_name": "OPAL Update 131.7 R162 - Single Stylesheet and Local UI Assets",
        "package_revision": 162,
        "source_type": "verified_update_package",
        "code_only": False,
        "database_changes": True,
        "model_changes": True,
        "migration_changes": True,
    }

    def _run_historical_migration(self, module_name, function_name, current_manifest):
        migration = importlib.import_module(module_name)
        migration_function = getattr(migration, function_name)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "OPAL_UPDATE_MANIFEST.json"
            manifest_path.write_text(
                json.dumps(current_manifest, ensure_ascii=False), encoding="utf-8"
            )
            version_path = root / "OPAL_VERSION.txt"
            release_path = root / "OPAL_RELEASE_NAME.txt"
            version_path.write_text("131.7\n", encoding="utf-8")
            release_path.write_text(self.newer_manifest["version_name"] + "\n", encoding="utf-8")

            with override_settings(BASE_DIR=root):
                migration_function(None, None)

            return (
                json.loads(manifest_path.read_text(encoding="utf-8")),
                version_path.read_text(encoding="utf-8"),
                release_path.read_text(encoding="utf-8"),
            )

    def test_historical_migrations_preserve_r162_source_identity(self):
        cases = (
            (
                "core.migrations.0012_r23_release_identity_sync",
                "synchronize_release_identity",
            ),
            (
                "core.migrations.0013_r24_migration_identity_ordering_fix",
                "finalize_release_identity",
            ),
            (
                "learning_platform.migrations.0007_r21_runtime_validation_fixes",
                "restore_release_manifest",
            ),
        )
        for module_name, function_name in cases:
            with self.subTest(migration=module_name):
                manifest, version, release_name = self._run_historical_migration(
                    module_name, function_name, self.newer_manifest
                )
                self.assertEqual(manifest, self.newer_manifest)
                self.assertEqual(version, "131.7\n")
                self.assertEqual(release_name, self.newer_manifest["version_name"] + "\n")

    def test_historical_migration_seeds_identity_when_no_manifest_exists(self):
        migration = importlib.import_module(
            "core.migrations.0013_r24_migration_identity_ordering_fix"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with override_settings(BASE_DIR=root):
                migration.finalize_release_identity(None, None)

            manifest = json.loads(
                (root / "OPAL_UPDATE_MANIFEST.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["package_revision"], 27)
            self.assertIn("R24", manifest["version_name"])

    def test_release_package_requires_database_safety_and_migrations(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "R162.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("OPAL_UPDATE_MANIFEST.json", json.dumps(self.newer_manifest))
            self.assertTrue(_archive_requires_database_safety(archive_path))

        code_only_manifest = {**self.newer_manifest, "code_only": True}
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "code-only.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("OPAL_UPDATE_MANIFEST.json", json.dumps(code_only_manifest))
            self.assertFalse(_archive_requires_database_safety(archive_path))

    def test_manifest_comparison_uses_product_version_then_package_revision(self):
        self.assertTrue(
            manifest_is_newer(
                {"version": "131.7", "package_revision": 162},
                {"version": "131.7", "package_revision": 27},
            )
        )
        self.assertTrue(
            manifest_is_newer(
                {"version": "132.0", "package_revision": 1},
                {"version": "131.7", "package_revision": 162},
            )
        )
        self.assertFalse(
            manifest_is_newer(
                {"version": "131.7", "package_revision": 26},
                {"version": "131.7", "package_revision": 27},
            )
        )
        self.assertTrue(manifest_is_newer({"version": "future"}, {"version": "131.7"}))
