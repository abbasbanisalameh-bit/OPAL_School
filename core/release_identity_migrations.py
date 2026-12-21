"""Shared release-identity protection for historical migrations."""


def _version_tuple(value):
    """Parse a dotted numeric product version into comparable components."""
    text = str(value or "").strip()
    if not text:
        return None
    parts = text.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def manifest_is_newer(current_manifest, incoming_manifest):
    """Whether the installed manifest should be preserved over an old one.

    Historical migrations may execute during fresh database setup. Compare the
    product version first and then ``package_revision`` so an older migration
    cannot overwrite identity belonging to a newer source tree. If a current
    non-empty identity is malformed, fail closed and preserve it; an absent
    identity can still be initialized by the historical migration.
    """
    current_manifest = current_manifest if isinstance(current_manifest, dict) else {}
    incoming_manifest = incoming_manifest if isinstance(incoming_manifest, dict) else {}
    current_identity = str(current_manifest.get("version_name") or current_manifest.get("version") or "").strip()
    if not current_identity:
        return False

    current_version = _version_tuple(current_manifest.get("version"))
    incoming_version = _version_tuple(incoming_manifest.get("version"))
    if current_version is None:
        return True
    if incoming_version is None:
        return True

    width = max(len(current_version), len(incoming_version))
    current_version += (0,) * (width - len(current_version))
    incoming_version += (0,) * (width - len(incoming_version))
    if current_version != incoming_version:
        return current_version > incoming_version

    try:
        current_revision = int(current_manifest.get("package_revision") or 0)
        incoming_revision = int(incoming_manifest.get("package_revision") or 0)
    except (TypeError, ValueError, OverflowError):
        return True
    return current_revision > incoming_revision
