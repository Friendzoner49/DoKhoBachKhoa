"""Small copies of the product photos for the website's lists (13/12/2026).

The photos in images/ are up to 1200 px and 450 KB; a list card shows them at ~300 px, so a customer on mobile data
downloaded megabytes before seeing the menu. images/t/<same name> is a 560 px copy (~30-50 KB) used by the cards; the
detail sheet still opens the full photo. Uses Qt (the only image library the packaged app carries, Pillow is dev-only).
"""
from pathlib import Path

THUMB_SIDE = 560
THUMB_QUALITY = 72
THUMB_DIR = "t"


def thumb_path(images_dir: Path, filename: str) -> Path:
    return images_dir / THUMB_DIR / filename


def ensure_thumbnails(images_dir: Path) -> int:
    """Create or refresh the small copy of every .jpg in images_dir. Returns how many were written.
    A photo that can't be decoded is skipped (the site then simply keeps using the full photo for it)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    if not images_dir.is_dir():
        return 0
    out_dir = images_dir / THUMB_DIR
    written = 0
    for src in sorted(images_dir.glob("*.jpg")):
        dst = out_dir / src.name
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            continue
        image = QImage(str(src))
        if image.isNull():
            continue
        if max(image.width(), image.height()) > THUMB_SIDE:
            image = image.scaled(THUMB_SIDE, THUMB_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        out_dir.mkdir(exist_ok=True)
        if image.save(str(dst), "JPG", THUMB_QUALITY):
            written += 1
    return written
