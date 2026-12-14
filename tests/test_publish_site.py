import re
import subprocess
from importlib import resources

from shop.tools import publish_site as site
from shop.tools.publish_site import _without_timestamp


def test_payload_comparison_ignores_only_the_timestamp():
    old = {"updated_at": "2026-11-07T10:00:00+00:00", "currency": "RUB", "items": [{"code": "A"}]}
    same_but_later = {**old, "updated_at": "2026-11-14T10:00:00+00:00"}
    with_videos = {**same_but_later, "community": {"title": "Video", "links": [{"title": "X", "url": "https://x.test"}]}}
    with_food_tab = {**same_but_later, "show_food_tab": True}

    assert _without_timestamp(old) == _without_timestamp(same_but_later)
    # A change to the video buttons or the food-tab setting alone must still republish.
    assert _without_timestamp(old) != _without_timestamp(with_videos)
    assert _without_timestamp(old) != _without_timestamp(with_food_tab)


def test_publish_pushes_the_order_guide_pictures_with_the_page(conn, tmp_path, monkeypatch):
    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout

    target = site.site_repo_dir()  # a temp folder, see conftest
    target.mkdir(parents=True, exist_ok=True)
    origin = tmp_path / "origin.git"
    git("init", "--bare", str(origin), cwd=tmp_path)
    git("init", cwd=target)
    git("config", "user.name", "t", cwd=target)
    git("config", "user.email", "t@example.test", cwd=target)
    git("remote", "add", "origin", str(origin), cwd=target)
    monkeypatch.setattr(site, "connect", lambda: conn)

    assert site.publish().startswith("Đã cập nhật")

    page = (resources.files("shop.site_template_v2") / "guide" / "guide.html").read_text(encoding="utf-8")
    wanted = set(re.findall(r'src="(guide/[^"]+)"', page))
    assert wanted and wanted <= set(git("ls-files", cwd=target).split())
    assert "không có gì thay đổi" in site.publish()
