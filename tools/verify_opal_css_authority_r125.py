#!/usr/bin/env python3
"""Read-only R125 CSS authority gate for OPAL ERP.

This check uses only the Python standard library and is intentionally independent
from Django. It verifies the single local stylesheet contract before deployment.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def source_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in {".git", ".venv", "media", "staticfiles", "__pycache__", "vendor"} for part in path.parts):
            continue
        if path.name.startswith("test_") or "/tests/" in rel or "/migrations/" in rel or rel.startswith("tools/"):
            continue
        if path.suffix.lower() in {".py", ".html", ".js"}:
            yield path


def verify(root: Path) -> dict:
    issues: list[str] = []
    css_path = root / "static/css/opal_theme_system.css"
    css_files = sorted(
        p.relative_to(root).as_posix() for p in root.rglob("*.css")
        if not ({".git", ".venv"} & set(p.relative_to(root).parts))
    )
    if css_files != ["static/css/opal_theme_system.css"]:
        issues.append(f"local CSS files are not exactly one authority: {css_files}")
    if (root / "static/learning_platform/css/platform.css").exists():
        issues.append("parallel learning_platform/css/platform.css still exists")
    if not css_path.exists():
        issues.append("central CSS authority is missing")
        return {"ok": False, "issues": issues}

    css = css_path.read_text(encoding="utf-8")
    source = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in source_files(root))

    html_violations = []
    for path in root.rglob("*.html"):
        if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"<style\b", text, re.I):
            html_violations.append(f"style tag: {path.relative_to(root)}")
        if re.search(r"\sstyle\s*=", text, re.I):
            html_violations.append(f"inline style attribute: {path.relative_to(root)}")
        if "block extra_css" in text or "block extra_head" in text:
            html_violations.append(f"CSS escape block: {path.relative_to(root)}")
        for link in re.findall(r"<link[^>]+rel=[\"']stylesheet[\"'][^>]*>", text, re.I):
            if re.search(r"https?:|//", link, re.I):
                html_violations.append(f"external stylesheet: {path.relative_to(root)}")
            if "css/opal_theme_system.css" not in link:
                html_violations.append(f"non-authority stylesheet: {path.relative_to(root)}")
    issues.extend(html_violations)

    if re.search(r"url\(\s*[\"']?(?:https?:)?//", css, re.I):
        issues.append("CSS contains an external asset URL")
    if re.search(r"@import\s", css, re.I):
        issues.append("CSS imports a second stylesheet")
    for marker in (
        "BEGIN Bootstrap 5.3.3 RTL CSS",
        "BEGIN Bootstrap Icons 1.11.3 CSS",
        "BEGIN Leaflet 1.9.4 CSS",
    ):
        if marker not in css:
            issues.append(f"local vendor CSS coverage is missing: {marker}")

    if re.search(r"attr\(\s*data-[\w-]+\s+type\(", css):
        issues.append("dynamic values must not depend on typed CSS attr() browser support")
    for token in (
        "var(--opal-announcement-speed, 20s)",
        "var(--opal-image-position, 50% 50%)",
        "var(--opal-progress-width, 0%)",
        "var(--gantt-day-width)",
        "var(--gantt-bar-offset, 0px)",
        "var(--gantt-bar-width, 54px)",
    ):
        if token not in css:
            issues.append(f"CSS runtime-value fallback is missing: {token}")
    runtime_js = root / "static/js/opal_erp.js"
    runtime_text = runtime_js.read_text(encoding="utf-8", errors="ignore") if runtime_js.is_file() else ""
    for hook in (
        "function safeHexColor(value)",
        "function safePercentage(value)",
        "function safeSeconds(value)",
        "function safeImagePosition(value)",
        "function safeGanttLength(value, min, max)",
        "attributeFilter: OBSERVED_ATTRIBUTES",
    ):
        if hook not in runtime_text:
            issues.append(f"safe dynamic-value runtime hook is missing: {hook}")

    icon_start = "BEGIN Bootstrap Icons 1.11.3 CSS"
    icon_end = "END Bootstrap Icons 1.11.3 CSS"
    if icon_start in css and icon_end in css:
        icon_css = css.split(icon_start, 1)[1].split(icon_end, 1)[0]
        glyphs = set(re.findall(r"\.bi-([a-z0-9-]+)::before", icon_css))
        referenced_icons = set(re.findall(r"\bbi-([a-z0-9-]+)\b", source))
        icon_values = re.findall(
            r"\bicon(?:_name|_class)?\s*[:=]\s*[\"']([a-z0-9-]+)[\"']", source, re.I
        )
        referenced_icons.update(value[3:] if value.startswith("bi-") else value for value in icon_values)
        missing_icons = sorted(referenced_icons - glyphs)
        if missing_icons:
            issues.append(f"local Bootstrap Icons glyph coverage is incomplete: {missing_icons}")

    for asset in (
        "static/fonts/bootstrap-icons.woff2",
        "static/vendor/bootstrap/bootstrap.bundle.min.js",
        "static/vendor/leaflet/leaflet.js",
        "static/vendor/leaflet/images/layers.png",
        "static/vendor/leaflet/images/layers-2x.png",
        "static/vendor/leaflet/images/marker-icon.png",
        "static/vendor/leaflet/images/marker-icon-2x.png",
    ):
        if not (root / asset).is_file():
            issues.append(f"required local UI asset is missing: {asset}")

    if re.search(r"opal-(?:dark|green|light)-mode", source):
        issues.append("legacy theme-mode classes remain in runtime source")
    if "BEGIN LEGACY SOURCE" in css or "END LEGACY SOURCE" in css:
        issues.append("legacy CSS source markers remain")

    defs = set(re.findall(r"(--opal-[\w-]+)\s*:", css))
    uses = set(re.findall(r"var\(\s*(--opal-[\w-]+)", css)) | set(re.findall(r"(--opal-[\w-]+)", source))
    # These are intentionally exported design tokens that downstream
    # extensions may read even though tracked runtime code does not.
    exported_tokens = {
        "--opal-app-bg", "--opal-content-max", "--opal-sidebar-bg", "--opal-ui-surface-strong",
    }
    unused_vars = sorted((defs - uses) - exported_tokens)
    if unused_vars:
        issues.append(f"unused OPAL variables: {unused_vars}")

    tokens = set(re.findall(r"(?<![\w-])([A-Za-z_][\w-]*)(?![\w-])", source))
    application_marker = "/* BEGIN OPAL theme system — the only application stylesheet */"
    if application_marker not in css:
        issues.append("OPAL stylesheet vendor/application boundary marker is missing")
        application_css = css
    else:
        application_css = css.split(application_marker, 1)[1]
    classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", application_css))
    dynamic_prefixes = (
        "is-", "status-", "bg-", "border-", "col-", "bi-", "type-", "sibling-", "receipt-copy",
        "alert-", "btn-", "text-", "d-", "m-", "mt-", "mb-", "ms-", "me-", "mx-", "my-", "p-",
        "pt-", "pb-", "ps-", "pe-", "px-", "py-", "w-", "h-", "flex-", "justify-", "align-",
        "gap-", "position-", "top-", "bottom-", "start-", "end-", "translate-", "rounded-", "shadow-",
        "overflow-", "object-", "fs-", "fw-", "lh-", "order-", "z-", "float-", "ratio-", "visible-",
        "invisible-", "list-", "nav-", "page-", "table-", "form-", "input-", "accordion-", "modal-",
        "dropdown-", "offcanvas-", "toast-", "tooltip-", "popover-", "pagination-", "row-", "container-",
        "apexcharts-", "chartjs-"
    )
    framework = {
        "accordion-body", "accordion-button", "accordion-item", "bg-white", "btn-group", "dropdown-item",
        "invalid-feedback", "valid-feedback", "errorlist", "was-validated", "modal-backdrop", "modal-footer",
        "offcanvas-header", "page-item", "page-link", "toast-container", "toast-header", "tooltip-inner",
        "popover", "pagination", "btn", "card", "table", "badge", "alert", "nav", "container", "row",
        "col", "small", "lead", "mark", "ratio", "form-control", "form-select", "modal-content",
        "offcanvas", "toast"
    }
    # These compatibility selectors can be consumed by rich-text records,
    # live database content, or downstream integrations that are not in git.
    # Keep them until those external runtime sources are audited explicitly.
    runtime_compatibility = {
        "card-text", "card-title", "content-card", "dashboard-card-title", "metric-card",
        "opal-analytics-panel", "opal-breadcrumbs", "opal-detail-card", "opal-feedback-card",
        "opal-form-section", "opal-keyboard-open", "opal-kpi-card", "opal-list-card",
        "opal-live-panel", "opal-live-section-chip", "opal-mobile-actions-cell",
        "opal-mobile-card-table-wrap", "opal-mobile-empty-table-row", "opal-mobile-scroll-hint",
        "opal-operation-search-modal", "opal-operation-search-modal-box", "opal-page-academic-year",
        "opal-page-navigation", "opal-section", "opal-table-card", "opal-table-scroll-wrap", "summary-card",
    }
    unused_classes = sorted(
        c for c in classes
        if c not in tokens
        and c not in framework
        and c not in runtime_compatibility
        and not any(c.startswith(p) for p in dynamic_prefixes)
    )
    if unused_classes:
        issues.append(f"unused CSS class selectors: {unused_classes}")

    for path in root.rglob("*.html"):
        if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.relative_to(root).parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "new Chart(" not in text:
            continue
        if re.search(r"(?:borderColor|backgroundColor|ticks\s*:\s*\{[^}]*color|grid\s*:\s*\{[^}]*color)\s*:\s*[\"'](?:#|rgb|hsl)", text):
            issues.append(f"hardcoded chart color in {path.relative_to(root)}")

    report = {
        "ok": not issues,
        "issues": issues,
        "css_files": css_files,
        "css_bytes": css_path.stat().st_size,
        "opal_variables": len(defs),
        "css_classes": len(classes),
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = verify(Path(args.root).resolve())
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("PASS" if report["ok"] else "FAIL", "OPAL R125 CSS Authority")
        for issue in report["issues"]:
            print("ERROR:", issue)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
