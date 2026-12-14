"""Small list photos for the website (core.thumbnails) and their place in the public payload."""
import os

import pytest

from shop.core.products import set_image_filename, upsert_product
from shop.core.thumbnails import ensure_thumbnails, thumb_path
from shop.tools.export_public import build_payload


@pytest.fixture
def images_dir(tmp_path, monkeypatch, qapp):
    from PySide6.QtGui import QColor, QImage

    monkeypatch.setattr("shop.tools.export_public.site_repo_dir", lambda: tmp_path)
    folder = tmp_path / "images"
    folder.mkdir()
    big = QImage(1200, 900, QImage.Format.Format_RGB32)
    for x in range(0, 1200, 7):  # noise-ish stripes so the jpeg isn't tiny
        for y in range(0, 900, 5):
            big.setPixelColor(x, y, QColor((x * 3) % 256, (y * 5) % 256, (x + y) % 256))
    assert big.save(str(folder / "A1.jpg"), "JPG", 95)
    return folder


def test_thumbnail_is_smaller_and_refreshed_only_when_the_photo_changes(images_dir):
    from PySide6.QtGui import QImage

    assert ensure_thumbnails(images_dir) == 1
    thumb = thumb_path(images_dir, "A1.jpg")
    image = QImage(str(thumb))
    assert max(image.width(), image.height()) == 560
    assert thumb.stat().st_size < (images_dir / "A1.jpg").stat().st_size / 2
    assert ensure_thumbnails(images_dir) == 0  # nothing new
    os.utime(images_dir / "A1.jpg", (thumb.stat().st_mtime + 10,) * 2)  # photo replaced -> redo
    assert ensure_thumbnails(images_dir) == 1


def test_payload_points_cards_at_the_thumbnail_only_when_it_exists(conn, images_dir):
    upsert_product(conn, "A1", "Mon", "cai", 100, source="test")
    set_image_filename(conn, "A1", "A1.jpg")
    item = build_payload(conn)["items"][0]
    assert item["image"].startswith("images/A1.jpg") and "thumb" not in item
    ensure_thumbnails(images_dir)
    item = build_payload(conn)["items"][0]
    assert item["thumb"].startswith("images/t/A1.jpg?v=") and item["image"].startswith("images/A1.jpg")


def test_missing_images_folder_is_fine(tmp_path):
    assert ensure_thumbnails(tmp_path / "nope") == 0
