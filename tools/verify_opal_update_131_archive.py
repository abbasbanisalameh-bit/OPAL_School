#!/usr/bin/env python3
"""Verify that an OPAL Update 131.7 ZIP is complete and declares its migration scope."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import PurePosixPath, Path

EXPECTED_VERSION = "131.7"
EXPECTED_RELEASE_NAME = "OPAL Update 131.7 R162 - Single Stylesheet and Local UI Assets"
EXPECTED_PACKAGE_REVISION = 162
REQUIRED = {
    "manage.py",
    "requirements.txt",
    "OPAL_VERSION.txt",
    "OPAL_RELEASE_NAME.txt",
    "OPAL_UPDATE_MANIFEST.json",
    "core/update_engine_runtime.py",
    "tools/validate_opal_update_131_source.py",
    "tools/verify_opal_update_131_archive.py",
    "tools/verify_opal_css_authority_r125.py",
    "core/test_update131_7_r125_css_sovereignty_contract.py",
    "core/release_identity_migrations.py",
    "core/test_update131_7_r162_migration_identity_safety.py",
    "config/app_registry.py",
    "config/url_groups.py",
    "documents/models.py",
    "documents/migrations/0008_issueddocument_scope.py",
    "student_support/apps.py",
    "student_support/models.py",
    "student_support/services.py",
    "student_support/migrations/0001_initial.py",
    "OPAL_CSS_AUTHORITY_CONTRACT_AR.md",
    "OPAL_UPDATE_131_7_R162_RELEASE_NOTES_AR.md",
    "INSTALL_OPAL_UPDATE_131_7_R162_SINGLE_STYLESHEET_LOCAL_UI_AR.md",
    "OPAL_UPDATE_131_7_R162_CHANGED_FILES.txt",
    "static/css/opal_theme_system.css",
    "static/fonts/bootstrap-icons.woff2",
    "static/vendor/bootstrap/bootstrap.bundle.min.js",
    "static/vendor/leaflet/leaflet.js",
    "static/vendor/leaflet/images/layers.png",
    "static/vendor/leaflet/images/layers-2x.png",
    "static/vendor/leaflet/images/marker-icon.png",
    "static/vendor/leaflet/images/marker-icon-2x.png",
    "static/vendor/leaflet/images/marker-shadow.png",
    "static/vendor/chartjs/chart.umd.min.js",
    "static/vendor/licenses/Bootstrap-MIT.txt",
    "static/vendor/licenses/Bootstrap-Icons-MIT.txt",
    "static/vendor/licenses/Leaflet-MIT.txt",
    "templates/registration/auth_base.html",
    "templates/development_center/gantt.html",
    "templates/development_center/sprints/board.html",
    "static/js/opal_erp.js",
    "templates/base/base.html",
    "templates/learning_platform/base.html",
    "templates/learning_platform/service-worker.js",
    "static/learning_platform/js/platform.js",
    "core/templatetags/opal_subjects.py",
    "core/subject_ui_contracts.py",
    "documents/templates/documents/student_certificate.html",
    "transport/templates/transport/tracking/manager.html",
    "transport/templates/transport/parent/dashboard.html",
    "transport/templates/transport/driver/dashboard.html",
    "transport/templates/transport/trips/detail.html",
    "transport/templates/transport/family_locations/form.html",
}
FORBIDDEN_PARTS = {
    ".git", ".venv", "venv", "env", "media", "uploads", "staticfiles",
    "collected_static", "__pycache__", ".pytest_cache", "backups", "backup",
    "opal_private_backups", "artifacts", "node_modules", "build", "coverage", "dist",
    "out", "target", ".arena", ".cache", ".local", ".mypy_cache", ".next", ".nox",
    ".npm", ".nuxt", ".output", ".parcel-cache", ".playwright-cli", ".ruff_cache",
    ".svelte-kit", ".tox", ".turbo",
}
FORBIDDEN_NAMES = {"db.sqlite3", ".env", ".coverage"}
FORBIDDEN_SUFFIXES = {
    ".sqlite", ".sqlite3", ".db", ".pyc", ".pyo", ".pyd", ".zip", ".tar",
    ".tgz", ".bak", ".backup", ".log",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(path: Path) -> dict[str, object]:
    errors: list[str] = []
    warnings: list[str] = []
    if not path.is_file() or not zipfile.is_zipfile(path):
        return {"ok": False, "archive": str(path), "errors": ["الملف ليس ZIP صالحًا."], "warnings": []}

    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            errors.append(f"عضو تالف داخل الحزمة: {bad}")
        raw_names = [item.filename.replace("\\", "/") for item in archive.infolist()]
        file_names = {name.rstrip("/") for name in raw_names if name and not name.endswith("/")}

        manage_candidates = [name for name in file_names if name == "manage.py" or name.endswith("/manage.py")]
        if len(manage_candidates) != 1:
            errors.append("يجب أن تحتوي الحزمة على مشروع واحد وملف manage.py واحد.")
            prefix = ""
        else:
            manage = PurePosixPath(manage_candidates[0])
            prefix = "" if str(manage.parent) == "." else f"{manage.parent.as_posix()}/"

        normalized = set()
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            pure = PurePosixPath(name)
            if not name or pure.is_absolute() or ".." in pure.parts:
                errors.append(f"مسار غير آمن: {name!r}")
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                errors.append(f"رابط رمزي محظور: {name}")
            relative = name[len(prefix):] if prefix and name.startswith(prefix) else name
            relative = relative.rstrip("/")
            if not relative:
                continue
            normalized.add(relative)
            parts = PurePosixPath(relative).parts
            lowered_parts = {part.lower() for part in parts}
            basename = parts[-1]
            suffix = PurePosixPath(basename).suffix.lower()
            if lowered_parts & {part.lower() for part in FORBIDDEN_PARTS}:
                errors.append(f"مجلد تشغيل/خاص محظور: {relative}")
            if basename in FORBIDDEN_NAMES or (basename.startswith(".env") and basename != ".env.example"):
                errors.append(f"ملف سري أو قاعدة بيانات محظور: {relative}")
            if suffix in FORBIDDEN_SUFFIXES:
                errors.append(f"امتداد محظور داخل الحزمة: {relative}")

        missing = sorted(REQUIRED - normalized)
        if missing:
            errors.append("ملفات مطلوبة مفقودة: " + ", ".join(missing))

        css_files = sorted(name for name in normalized if PurePosixPath(name).suffix.lower() == ".css")
        if css_files != ["static/css/opal_theme_system.css"]:
            errors.append(f"يجب أن تحتوي الحزمة على ورقة CSS واحدة فقط: {css_files}")

        def read_text(relative: str) -> str:
            member = f"{prefix}{relative}" if prefix else relative
            try:
                return archive.read(member).decode("utf-8").strip()
            except (KeyError, UnicodeDecodeError):
                return ""

        central_css = read_text("static/css/opal_theme_system.css")
        for marker in (
            "BEGIN Bootstrap 5.3.3 RTL CSS",
            "BEGIN Bootstrap Icons 1.11.3 CSS",
            "BEGIN Leaflet 1.9.4 CSS",
        ):
            if marker not in central_css:
                errors.append(f"تغطية CSS المحلية ناقصة داخل الحزمة: {marker}")
        if re.search(r"attr\(\s*data-[\w-]+\s+type\(", central_css):
            errors.append("قيم الواجهة الديناميكية لا يجوز أن تعتمد على دعم CSS typed attr() في المتصفح")
        if re.search(r"@import\s|url\(\s*[\"']?(?:https?:)?//", central_css, re.I):
            errors.append("ورقة CSS داخل الحزمة تستورد ملفًا أو أصلًا خارجيًا")
        runtime_js = read_text("static/js/opal_erp.js")
        for hook in (
            "function safeHexColor(value)",
            "function safePercentage(value)",
            "function safeSeconds(value)",
            "function safeImagePosition(value)",
            "function safeGanttLength(value, min, max)",
            "attributeFilter: OBSERVED_ATTRIBUTES",
        ):
            if hook not in runtime_js:
                errors.append(f"حماية القيم الديناميكية ناقصة داخل JavaScript المحلي: {hook}")

        for relative in sorted(name for name in normalized if name.lower().endswith(".html")):
            member = f"{prefix}{relative}" if prefix else relative
            try:
                html = archive.read(member).decode("utf-8", errors="ignore")
            except KeyError:
                continue
            for link in re.findall(r"<link\b[^>]*>", html, re.I):
                if not re.search(r"\brel\s*=\s*[\"']stylesheet[\"']", link, re.I):
                    continue
                if re.search(r"https?:|//", link, re.I):
                    errors.append(f"ورقة CSS خارجية داخل الحزمة: {relative}")
                if "css/opal_theme_system.css" not in link:
                    errors.append(f"رابط CSS لا يشير إلى السلطة الوحيدة: {relative}")

        if read_text("OPAL_VERSION.txt") != EXPECTED_VERSION:
            errors.append("هوية OPAL_VERSION.txt داخل الحزمة ليست 131.7.")
        release_name = read_text("OPAL_RELEASE_NAME.txt")
        if release_name != EXPECTED_RELEASE_NAME:
            errors.append(f"اسم الإصدار داخل الحزمة يجب أن يطابق هوية R162: {EXPECTED_RELEASE_NAME}.")
        manifest_text = read_text("OPAL_UPDATE_MANIFEST.json")
        try:
            manifest = json.loads(manifest_text)
        except json.JSONDecodeError:
            manifest = {}
            errors.append("OPAL_UPDATE_MANIFEST.json غير صالح.")
        if manifest.get("version") != EXPECTED_VERSION or manifest.get("version_name") != release_name:
            errors.append("بيانات manifest لا تطابق إصدار Update 131.7.")
        if manifest.get("code_only") is not False:
            errors.append("يجب أن يعلن manifest أن الحزمة ليست code-only لأن R162 يضيف مخططًا جديدًا.")
        for flag in ("database_changes", "model_changes", "migration_changes"):
            if manifest.get(flag) is not True:
                errors.append(f"manifest يجب أن يعلن {flag}=true للحزمة ذات الترحيلات.")
        if "student_support/migrations/0001_initial.py" not in normalized:
            errors.append("ترحيل مخطط مركز متابعة الطلبة مفقود من الحزمة.")
        if "documents/migrations/0008_issueddocument_scope.py" not in normalized:
            errors.append("ترحيل نطاق الوثائق مفقود من الحزمة.")
        revision = manifest.get("package_revision")
        if revision != EXPECTED_PACKAGE_REVISION:
            errors.append(f"مراجعة الحزمة يجب أن تطابق R162 (المراجعة {EXPECTED_PACKAGE_REVISION}).")

    unique_errors = list(dict.fromkeys(errors))
    return {
        "ok": not unique_errors,
        "archive": str(path),
        "sha256": sha256(path),
        "files": len(file_names),
        "errors": unique_errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = verify(Path(args.archive).resolve())
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("PASS" if report["ok"] else "FAIL", "OPAL Update 131 archive")
        print(f"- files: {report.get('files', 0)}")
        print(f"- sha256: {report.get('sha256', '')}")
        for warning in report["warnings"]:
            print(f"WARNING: {warning}")
        for error in report["errors"]:
            print(f"ERROR: {error}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
