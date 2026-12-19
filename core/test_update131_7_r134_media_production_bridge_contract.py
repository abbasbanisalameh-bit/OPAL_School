from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URLS = (ROOT / "config" / "urls.py").read_text(encoding="utf-8")
ACCESS = (ROOT / "core" / "media_access.py").read_text(encoding="utf-8")


def test_production_media_bridge_uses_authorized_route():
    assert 'r"^media/(?P<path>.*)$"' in URLS
    assert 'protected_media' in URLS
    assert 'def protected_media(request, path):' in ACCESS
    assert 'serve(request, path, document_root=settings.MEDIA_ROOT)' in ACCESS


def test_old_debug_gated_static_bridge_is_absent():
    assert 'urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)' not in URLS
    assert 'if settings.DEBUG:' not in URLS.split('# OPAL production media delivery', 1)[-1]
