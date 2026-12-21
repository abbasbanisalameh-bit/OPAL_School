from pathlib import Path
import re
from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class R125CssSovereigntyContractTests(SimpleTestCase):
    def _source_files(self):
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            if any(part in {".git", ".venv", "media", "staticfiles", "__pycache__", "vendor"} for part in path.parts):
                continue
            if path.name.startswith("test_") or "/tests/" in rel or "/migrations/" in rel or rel.startswith("tools/"):
                continue
            if path.suffix.lower() in {".py", ".html", ".js"}:
                yield path

    def test_exactly_one_local_css_file_exists(self):
        css_files = sorted(
            p.relative_to(ROOT).as_posix()
            for p in ROOT.rglob("*.css")
            if not ({".git", ".venv"} & set(p.relative_to(ROOT).parts))
        )
        self.assertEqual(css_files, ["static/css/opal_theme_system.css"])

    def test_learning_platform_has_no_parallel_stylesheet(self):
        self.assertFalse((ROOT / "static/learning_platform/css/platform.css").exists())

    def test_no_template_style_blocks_or_css_escape_hatches_exist(self):
        for path in ROOT.rglob("*.html"):
            if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.relative_to(ROOT).parts):
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"<style\b", msg=str(path))
            self.assertNotRegex(text, r"\sstyle\s*=", msg=f"inline style attribute in {path}")
            self.assertNotIn("block extra_css", text, msg=str(path))
            self.assertNotIn("block extra_head", text, msg=str(path))

    def test_local_stylesheet_links_point_only_to_authority(self):
        for path in ROOT.rglob("*.html"):
            if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.relative_to(ROOT).parts):
                continue
            text = path.read_text(encoding="utf-8")
            for link in re.findall(r"<link[^>]+rel=[\"']stylesheet[\"'][^>]*>", text, re.I):
                self.assertNotRegex(link, r"https?:|//", msg=f"external stylesheet in {path}: {link}")
                self.assertIn("css/opal_theme_system.css", link, msg=f"non-authority CSS in {path}: {link}")

    def test_legacy_theme_mode_classes_are_gone(self):
        for path in self._source_files():
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"opal-(?:dark|green|light)-mode", msg=str(path))

    def test_theme_state_uses_data_attribute(self):
        base = (ROOT / "templates/base/base.html").read_text(encoding="utf-8")
        js = (ROOT / "static/js/opal_erp.js").read_text(encoding="utf-8")
        self.assertIn("data-opal-theme", base)
        self.assertIn('setAttribute("data-opal-theme", resolved)', js)
        self.assertIn("window.OPALTheme.color", js)

    def test_no_inline_style_blocks_control_theme_or_static_visual_values(self):
        for path in ROOT.rglob("*.html"):
            if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.relative_to(ROOT).parts):
                continue
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r'\bstyle\s*=\s*([\"\'])(.*?)\1', text, re.I | re.S):
                value = match.group(2)
                self.assertNotRegex(value, r"(?i)--opal-|--course-color|(?:^|[;\s])(color|background|background-color|border|box-shadow|fill|stroke|font|filter)\s*:", msg=f"theme/style inline authority in {path}: {value}")

    def test_theme_file_has_no_unused_runtime_class_selectors(self):
        css = (ROOT / "static/css/opal_theme_system.css").read_text(encoding="utf-8")
        application_marker = "/* BEGIN OPAL theme system — the only application stylesheet */"
        self.assertIn(application_marker, css)
        application_css = css.split(application_marker, 1)[1]
        source_parts = []
        for path in self._source_files():
            source_parts.append(path.read_text(encoding="utf-8"))
        source = "\n".join(source_parts)
        tokens = set(re.findall(r"(?<![\w-])([A-Za-z_][\w-]*)(?![\w-])", source))
        # Upstream Bootstrap, Bootstrap Icons, and Leaflet declarations are
        # intentionally merged into the one file; only audit OPAL-authored CSS
        # for stale selectors so unused vendor utilities remain intact.
        classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", application_css))
        dynamic_prefixes = (
            "is-", "status-", "bg-", "border-", "col-", "bi-", "type-", "sibling-",
            "receipt-copy", "alert-", "btn-", "text-", "d-", "m-", "mt-", "mb-", "ms-",
            "me-", "mx-", "my-", "p-", "pt-", "pb-", "ps-", "pe-", "px-", "py-", "w-",
            "h-", "flex-", "justify-", "align-", "gap-", "position-", "top-", "bottom-",
            "start-", "end-", "translate-", "rounded-", "shadow-", "overflow-", "object-",
            "fs-", "fw-", "lh-", "order-", "z-", "float-", "ratio-", "visible-", "invisible-",
            "list-", "nav-", "page-", "table-", "form-", "input-", "accordion-", "modal-",
            "dropdown-", "offcanvas-", "toast-", "tooltip-", "popover-", "pagination-",
            "row-", "container-", "apexcharts-", "chartjs-"
        )
        framework = {
            "accordion-body", "accordion-button", "accordion-item", "bg-white", "btn-group",
            "dropdown-item", "invalid-feedback", "valid-feedback", "errorlist", "was-validated",
            "modal-backdrop", "modal-footer", "offcanvas-header", "page-item", "page-link",
            "toast-container", "toast-header", "tooltip-inner", "popover", "pagination", "btn",
            "card", "table", "badge", "alert", "nav", "container", "row", "col", "small",
            "lead", "mark", "ratio", "form-control", "form-select", "modal-content",
            "offcanvas", "toast"
        }
        # The live database, rich-text records, and downstream integrations are
        # not part of this repository scan. Preserve these compatibility hooks
        # until those runtime-produced classes are separately audited.
        runtime_compatibility = {
            "card-text", "card-title", "content-card", "dashboard-card-title", "metric-card",
            "opal-analytics-panel", "opal-breadcrumbs", "opal-detail-card", "opal-feedback-card",
            "opal-form-section", "opal-keyboard-open", "opal-kpi-card", "opal-list-card",
            "opal-live-panel", "opal-live-section-chip", "opal-mobile-actions-cell",
            "opal-mobile-card-table-wrap", "opal-mobile-empty-table-row", "opal-mobile-scroll-hint",
            "opal-operation-search-modal", "opal-operation-search-modal-box", "opal-page-academic-year",
            "opal-page-navigation", "opal-section", "opal-table-card", "opal-table-scroll-wrap", "summary-card",
        }
        unused = sorted(
            name for name in classes
            if name not in tokens
            and name not in framework
            and name not in runtime_compatibility
            and not any(name.startswith(prefix) for prefix in dynamic_prefixes)
        )
        self.assertEqual(unused, [], msg=f"unused CSS selectors: {unused}")

    def test_theme_file_has_no_unused_opal_custom_properties(self):
        css_path = ROOT / "static/css/opal_theme_system.css"
        css = css_path.read_text(encoding="utf-8")
        source = "\n".join(p.read_text(encoding="utf-8") for p in self._source_files() if p != css_path)
        defs = set(re.findall(r"(--opal-[\w-]+)\s*:", css))
        uses = set(re.findall(r"var\(\s*(--opal-[\w-]+)", css)) | set(re.findall(r"(--opal-[\w-]+)", source))
        # These are intentionally exported design tokens that downstream
        # extensions may read even though tracked runtime code does not.
        exported_tokens = {
            "--opal-app-bg", "--opal-content-max", "--opal-sidebar-bg", "--opal-ui-surface-strong",
        }
        unused = sorted((defs - uses) - exported_tokens)
        self.assertEqual(unused, [], msg=f"unused OPAL variables: {unused}")

    def test_css_contains_no_legacy_source_markers(self):
        css = (ROOT / "static/css/opal_theme_system.css").read_text(encoding="utf-8")
        self.assertNotIn("BEGIN LEGACY SOURCE", css)
        self.assertNotIn("END LEGACY SOURCE", css)
        self.assertNotIn("R121 cache marker", css)
        self.assertNotIn("R122 cache marker", css)
        self.assertNotIn("R123 cache marker", css)

    def test_vendor_css_and_icon_glyphs_are_local_and_complete(self):
        css = (ROOT / "static/css/opal_theme_system.css").read_text(encoding="utf-8")
        self.assertIn("BEGIN Bootstrap 5.3.3 RTL CSS", css)
        self.assertIn("BEGIN Bootstrap Icons 1.11.3 CSS", css)
        self.assertIn("BEGIN Leaflet 1.9.4 CSS", css)
        self.assertNotRegex(css, r"url\(\s*[\"']?(?:https?:)?//", msg="external CSS asset URL")
        self.assertNotRegex(css, r"@import\s", msg="a second stylesheet is imported")
        bootstrap_block = css.split("BEGIN Bootstrap 5.3.3 RTL CSS", 1)[1].split(
            "END Bootstrap 5.3.3 RTL CSS", 1
        )[0]
        for selector in (".container-fluid", ".row", ".btn", ".form-control", ".modal-dialog", ".dropdown-menu", ".progress-bar", ".table-responsive"):
            self.assertIn(selector, bootstrap_block)
        leaflet_block = css.split("BEGIN Leaflet 1.9.4 CSS", 1)[1].split("END Leaflet 1.9.4 CSS", 1)[0]
        for selector in (".leaflet-container", ".leaflet-marker-icon", ".leaflet-popup"):
            self.assertIn(selector, leaflet_block)

        icons_block = css.split("BEGIN Bootstrap Icons 1.11.3 CSS", 1)[1].split(
            "END Bootstrap Icons 1.11.3 CSS", 1
        )[0]
        glyphs = set(re.findall(r"\.bi-([a-z0-9-]+)::before", icons_block))
        source = "\n".join(
            path.read_text(encoding="utf-8", errors="ignore") for path in self._source_files()
        )
        referenced = set(re.findall(r"\bbi-([a-z0-9-]+)\b", source))
        icon_values = re.findall(
            r"\bicon(?:_name|_class)?\s*[:=]\s*[\"']([a-z0-9-]+)[\"']", source, re.I
        )
        referenced.update(value[3:] if value.startswith("bi-") else value for value in icon_values)
        self.assertEqual(sorted(referenced - glyphs), [], msg="Bootstrap icon references missing local glyphs")
        self.assertTrue((ROOT / "static/fonts/bootstrap-icons.woff2").is_file())

        for asset in (
            "static/vendor/bootstrap/bootstrap.bundle.min.js",
            "static/vendor/chartjs/chart.umd.min.js",
            "static/vendor/leaflet/leaflet.js",
            "static/vendor/leaflet/images/layers.png",
            "static/vendor/leaflet/images/layers-2x.png",
            "static/vendor/leaflet/images/marker-icon.png",
            "static/vendor/leaflet/images/marker-icon-2x.png",
            "static/vendor/leaflet/images/marker-shadow.png",
            "static/vendor/licenses/Bootstrap-MIT.txt",
            "static/vendor/licenses/Bootstrap-Icons-MIT.txt",
            "static/vendor/licenses/Leaflet-MIT.txt",
        ):
            self.assertTrue((ROOT / asset).is_file(), msg=f"missing local vendor asset: {asset}")

    def test_dynamic_visual_values_use_safe_runtime_tokens_and_gantt_is_safe(self):
        css = (ROOT / "static/css/opal_theme_system.css").read_text(encoding="utf-8")
        runtime = (ROOT / "static/js/opal_erp.js").read_text(encoding="utf-8")
        self.assertNotRegex(css, r"attr\(\s*data-[\w-]+\s+type\(")
        self.assertIn("var(--opal-announcement-speed, 20s)", css)
        self.assertIn("var(--opal-progress-width, 0%)", css)
        self.assertIn("var(--gantt-day-width)", css)
        self.assertIn("IMAGE_POSITIONS.has(position)", runtime)
        self.assertIn("function safeHexColor(value)", runtime)
        self.assertIn("function safePercentage(value)", runtime)
        self.assertIn("function safeGanttLength(value, min, max)", runtime)
        self.assertIn("element.style.setProperty(property, value)", runtime)
        self.assertIn("attributeFilter: OBSERVED_ATTRIBUTES", runtime)

        home = (ROOT / "dashboard/templates/dashboard/home.html").read_text(encoding="utf-8")
        topbar = (ROOT / "templates/includes/topbar.html").read_text(encoding="utf-8")
        timetable = (ROOT / "templates/timetable/dashboard.html").read_text(encoding="utf-8")
        sprint = (ROOT / "templates/development_center/sprints/board.html").read_text(encoding="utf-8")
        gantt = (ROOT / "templates/development_center/gantt.html").read_text(encoding="utf-8")
        self.assertIn("data-opal-image-position=", home)
        self.assertIn("data-opal-announcement-speed=", topbar)
        self.assertIn("data-opal-subject-color=", timetable)
        self.assertIn("data-opal-progress", sprint)
        self.assertNotIn(".style.", sprint)
        self.assertIn("dataset.ganttBarOffset", gantt)
        self.assertIn("dataset.ganttDayWidth", gantt)
        self.assertNotIn(".style.", gantt)
        self.assertNotIn("innerHTML", gantt)

    def test_learning_service_worker_preserves_other_app_caches(self):
        worker = (ROOT / "templates/learning_platform/service-worker.js").read_text(encoding="utf-8")
        self.assertIn("const CACHE_PREFIX = 'opal-learning-'", worker)
        self.assertIn("key.startsWith(CACHE_PREFIX)", worker)
        self.assertIn("/static/fonts/bootstrap-icons.woff2", worker)
        self.assertIn("url.pathname.startsWith('/static/vendor/')", worker)

    def test_charts_and_map_scripts_use_local_javascript(self):
        base = (ROOT / "templates/base/base.html").read_text(encoding="utf-8")
        self.assertIn("vendor/bootstrap/bootstrap.bundle.min.js", base)
        for path in (
            ROOT / "templates/development_center/executive_dashboard.html",
            ROOT / "templates/development_center/sprints/burndown.html",
            ROOT / "templates/development_center/sprints/velocity.html",
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("vendor/chartjs/chart.umd.min.js", text, msg=str(path))
            self.assertNotIn("cdn.jsdelivr.net/npm/chart.js", text, msg=str(path))
        for path in (ROOT / "transport/templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "L.map(" in text:
                self.assertIn("vendor/leaflet/leaflet.js", text, msg=str(path))
                self.assertNotIn("unpkg.com/leaflet", text, msg=str(path))

    def test_chart_templates_consume_css_tokens_instead_of_hardcoded_theme_colors(self):
        for path in ROOT.rglob("*.html"):
            if any(part in {".git", ".venv", "staticfiles", "__pycache__", "vendor"} for part in path.relative_to(ROOT).parts):
                continue
            text = path.read_text(encoding="utf-8")
            if "new Chart(" not in text:
                continue
            self.assertNotRegex(text, r"(?:borderColor|backgroundColor|ticks\s*:\s*\{[^}]*color|grid\s*:\s*\{[^}]*color)\s*:\s*['\"](?:#|rgb|hsl)", msg=str(path))
