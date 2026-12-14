"""Giao diện mới (site_template_v2) là mặc định, SHOP_SITE_UI=v1 để về trang cũ (13/12/2026)."""
import json

from shop.tools import publish_site

SIZE_LIMIT = 15 * 1024


def test_new_ui_is_default_and_v1_switches_back(monkeypatch):
    monkeypatch.delenv("SHOP_SITE_UI", raising=False)
    assert publish_site.new_ui_enabled() is True
    monkeypatch.setenv("SHOP_SITE_UI", "v1")
    assert publish_site.new_ui_enabled() is False


def test_write_v2_files_ships_catalog_and_assets_and_each_file_stays_small(tmp_path):
    payload = {"updated_at": "x", "items": [{"code": "A", "name": "Món A", "price": 10}]}
    added = publish_site.write_v2_files(tmp_path, payload)
    assert {"index.html", "catalog.js", "css", "js", "fonts", "guide"} <= set(added)
    catalog = (tmp_path / "catalog.js").read_text(encoding="utf-8")
    assert catalog.startswith("window.CATALOG=") and json.loads(catalog[len("window.CATALOG="):].rstrip(";\n")) == payload
    assert (tmp_path / "guide" / "guide.html").exists() and (tmp_path / "fonts").is_dir()
    for f in list(tmp_path.glob("*.html")) + list((tmp_path / "js").glob("*.js")) + list((tmp_path / "css").glob("*.css")):
        assert f.stat().st_size < SIZE_LIMIT, f
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "catalog.js" in html and "data/site.js" not in html
