from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class R45TransportCompletionContractTests(SimpleTestCase):
    def test_driver_return_context_and_session_reassertion_exist(self):
        views = (ROOT / "transport" / "views.py").read_text(encoding="utf-8")
        self.assertIn('"management_return_user_id"', views)
        self.assertIn("request.session.modified = True", views)
        self.assertIn("TRANSPORT_DRIVER_IMPERSONATED_SESSION_KEY", views)

    def test_all_tracking_maps_use_the_shared_viewport_fullscreen_rules(self):
        template_root = ROOT / "transport" / "templates" / "transport"
        css = (ROOT / "static" / "css" / "opal_theme_system.css").read_text(encoding="utf-8")
        for relative, wrapper in (
            ("driver/dashboard.html", "driver-map-wrap"),
            ("tracking/manager.html", "manager-map-wrap"),
            ("parent/dashboard.html", "parent-map-wrap"),
        ):
            text = (template_root / relative).read_text(encoding="utf-8")
            self.assertIn(f'id="{wrapper}"', text)
            self.assertIn('classList.add("opal-map-fullscreen")', text)
            self.assertIn("invalidateSize(true)", text)
            self.assertIn(f"#{wrapper}.opal-map-fullscreen", css)
        self.assertIn("height: 100vh !important", css)
        self.assertIn("height: 100dvh !important", css)
        self.assertIn("height: 100% !important", css)

    def test_stop_actions_are_backed_by_student_event_recording(self):
        services = (ROOT / "transport" / "services.py").read_text(encoding="utf-8")
        self.assertIn("_record_stop_student_events", services)
        self.assertIn('event_type="arrived"', services)
        self.assertIn('event_type=("boarded" if stop.trip.direction == "morning" else "dropped_off")', services)
