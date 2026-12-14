"""Publish the public price list to the SEPARATE public-site git repo
(shop.paths.site_repo_dir(), a sibling folder outside this project) and
push it.

This repo must never be the main K:\\705bot repo: its history holds the
cost-price spreadsheet, CLAUDE.md, and another client's notes, none of
which should ever reach a public remote. This script only ever writes
index.html, products.json and the order guide's pictures (guide/) there.

Usage:
    uv run python -m shop.tools.publish_site

First-time setup (manual, one time):
    1. Create an empty public repo on GitHub.
    2. `git clone <url>` it to the path shop.paths.site_repo_dir() prints
       (or `git init` that folder and `git remote add origin <url>`).
    3. Do the FIRST push yourself from a terminal in that folder
       (`git push -u origin HEAD`, after adding something to commit) --
       Git Credential Manager may open a browser login window the first
       time, which would otherwise surface awkwardly from inside the
       app's button. After that, credentials are cached and the button
       just works.
This script refuses to touch a folder that isn't already a git repo, so
a push from the very first run never happens unattended.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date
from importlib import resources
from pathlib import Path

from shop.core.thumbnails import ensure_thumbnails
from shop.db.migrate import connect
from shop.paths import site_repo_dir
from shop.tools.export_public import build_payload

_GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # fail fast instead of hanging the GUI on a missing credential
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def new_ui_enabled() -> bool:
    """Giao diện mới (site_template_v2) là mặc định từ 13/12/2026 (chủ shop duyệt). Đặt SHOP_SITE_UI=v1 để đăng lại trang cũ."""
    return os.environ.get("SHOP_SITE_UI", "").lower() != "v1"


def _v2_files(payload: dict) -> dict[str, bytes]:
    """Mọi file của giao diện mới, kể cả catalog.js (cùng dữ liệu với products.json, để trang đọc được bằng thẻ script)."""
    out: dict[str, bytes] = {}

    def walk(node, prefix: str) -> None:
        for f in node.iterdir():
            name = f"{prefix}{f.name}"
            if f.is_dir():
                if f.name != "__pycache__":
                    walk(f, name + "/")
            elif f.name != "__init__.py":
                out[name] = f.read_bytes()

    walk(resources.files("shop.site_template_v2"), "")
    # Mã phiên bản theo nội dung file: gắn "?v=..." vào css/js/ảnh để điện thoại (Telegram giữ bộ nhớ đệm rất lâu)
    # buộc phải tải bản mới khi file đổi. Tính trên bản gốc nên không đổi giữa các lần đăng nếu file không đổi.
    digest = hashlib.sha1()
    for name in sorted(out):
        if name.split("/")[0] in ("css", "js", "img"):
            digest.update(name.encode("utf-8") + out[name])
    ver = digest.hexdigest()[:8]
    page = out["index.html"].decode("utf-8")
    page = re.sub(r'((?:href|src)="(?:css|js|img)/[^"?]+)"', lambda m: m.group(1) + "?v=" + ver + '"', page)
    out["index.html"] = page.encode("utf-8")
    if "js/extra.js" in out:
        out["js/extra.js"] = out["js/extra.js"].replace(b"'css/legacy.css'", b"'css/legacy.css?v=" + ver.encode() + b"'")
    out["catalog.js"] = ("window.CATALOG=" + json.dumps(payload, ensure_ascii=False) + ";\n").encode("utf-8")
    return out


def write_v2_files(target: Path, payload: dict) -> list[str]:
    """Ghi giao diện mới vào `target`, trả về danh sách mục để git add. Dùng cả cho bản xem thử (không git)."""
    for name, data in _v2_files(payload).items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)
    return ["index.html", "catalog.js", "css", "js", "fonts", "img", "guide"]


def _read_source_index() -> str:
    # importlib.resources, not a repo_root()-relative path: the same
    # lookup works whether running from source or from a PyInstaller
    # bundle, where repo_root() would point inside the bundle instead.
    return (resources.files("shop.site_template") / "index.html").read_text(encoding="utf-8")


def _copy_guide_images(target: Path) -> None:
    """The pictures of "Hướng dẫn đặt hàng" ship with the app, like index.html."""
    out = target / "guide"
    out.mkdir(exist_ok=True)
    for f in (resources.files("shop.site_template") / "guide").iterdir():
        data = f.read_bytes()
        if not (out / f.name).exists() or (out / f.name).read_bytes() != data:
            (out / f.name).write_bytes(data)


def _run_git(args: list[str], cwd: Path, timeout: int = 60) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_GIT_ENV,
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{result.stderr}")
    return result.stdout


def _needs_push(target: Path) -> bool:
    """True if there are commits not yet on the upstream branch -- also
    true when no upstream is configured at all, and true when an
    earlier push attempt failed partway (the commit landed locally but
    never reached GitHub), so a retry actually retries instead of
    reporting 'nothing changed'."""
    try:
        _run_git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=target)
    except RuntimeError:
        return True  # no upstream configured yet
    ahead = _run_git(["rev-list", "--count", "@{u}..HEAD"], cwd=target).strip()
    return ahead != "0"


def _without_timestamp(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if key != "updated_at"}


def publish() -> str:
    """Returns a short Vietnamese status message; raises on a hard
    failure (e.g. git not found, push rejected)."""
    target = site_repo_dir()
    if not (target / ".git").exists():
        return (
            f"Thư mục '{target}' chưa phải git repo đã nối với GitHub.\n"
            "Tạo repo public trên GitHub rồi `git clone` nó vào đúng đường dẫn trên, "
            "hoặc `git init` + `git remote add origin <url>` tại đó, rồi thử lại."
        )

    try:
        ensure_thumbnails(target / "images")  # ảnh nhỏ cho danh sách món: khách bớt tải hàng MB
    except Exception:  # noqa: BLE001 - thiếu ảnh nhỏ thì trang dùng ảnh gốc, không được làm hỏng việc đăng
        pass
    conn = connect()
    new_payload = build_payload(conn)
    use_v2 = new_ui_enabled()
    new_index = (_v2_files(new_payload)["index.html"].decode("utf-8") if use_v2 else _read_source_index())

    target_json = target / "products.json"
    target_index = target / "index.html"

    items_changed = True
    v2_payload = new_payload  # catalog.js mang dấu giờ: khi dữ liệu không đổi thì giữ dấu giờ cũ, không thì lần nào cũng thấy "có thay đổi"
    if target_json.exists():
        try:
            old_payload = json.loads(target_json.read_text(encoding="utf-8"))
            # Everything except the timestamp: not just "items" -- the
            # video buttons ("community") and the food-tab setting
            # ("show_food_tab") change on their own too (14/11/2026).
            items_changed = _without_timestamp(old_payload) != _without_timestamp(new_payload)
            if not items_changed:
                v2_payload = old_payload
        except json.JSONDecodeError:
            items_changed = True  # corrupt/unexpected content: republish to be safe

    if use_v2:
        new_index = _v2_files(v2_payload)["index.html"].decode("utf-8")
    index_changed = not target_index.exists() or target_index.read_bytes().decode("utf-8") != new_index

    images_dir = target / "images"
    images_changed = images_dir.exists() and _run_git(
        ["status", "--porcelain", "--", "images"], cwd=target
    ).strip() != ""

    _copy_guide_images(target)
    v2_changed = False
    if use_v2:
        write_v2_files(target, v2_payload)
        v2_changed = _run_git(["status", "--porcelain", "--", "catalog.js", "_headers", "css", "js", "fonts", "img", "guide"], cwd=target).strip() != ""
    guide_changed = _run_git(["status", "--porcelain", "--", "guide"], cwd=target).strip() != ""

    if items_changed or index_changed or images_changed or guide_changed or v2_changed:
        target_index.write_bytes(new_index.encode("utf-8"))  # không dùng write_text: trên Windows nó đổi \n thành \r\n lần nữa, làm trang bị dòng trống thừa
        target_json.write_text(json.dumps(new_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        add_args = ["index.html", "products.json", "guide"] + (["catalog.js", "_headers", "css", "js", "fonts", "img"] if use_v2 else [])
        if images_dir.exists():
            add_args.append("images")
        _run_git(["add", *add_args], cwd=target)
        staged = _run_git(["status", "--porcelain", "--", *add_args], cwd=target)
        if staged.strip():
            _run_git(["commit", "-m", f"Cap nhat bang gia {date.today().isoformat()}"], cwd=target)

    if not _needs_push(target):
        return "Giá và trang web không có gì thay đổi — không publish lại."

    _run_git(["push", "-u", "origin", "HEAD"], cwd=target, timeout=60)
    return f"Đã cập nhật và đẩy lên GitHub ({target})."


if __name__ == "__main__":
    # The Vietnamese status message can't encode to some Windows terminals'
    # legacy code page (cp1251 etc.); the GUI button path doesn't go
    # through print() at all, so this only affects running this file
    # directly from such a terminal.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    print(publish())
