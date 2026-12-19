from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URLS = (ROOT / "config" / "urls.py").read_text(encoding="utf-8")


def test_media_route_is_not_debug_gated():
    assert 'r"^media/(?P<path>.*)$"' in URLS
    assert 'protected_media' in URLS
    assert 'urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)' not in URLS


def test_media_route_checks_file_owner_not_just_login():
    access = (ROOT / "core" / "media_access.py").read_text(encoding="utf-8")
    assert 'if not _allowed(request, path):' in access
    assert 'raise Http404(' in access
    assert '"document_root": settings.MEDIA_ROOT' not in URLS
