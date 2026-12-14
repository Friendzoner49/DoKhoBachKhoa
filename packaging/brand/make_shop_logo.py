"""Tạo logo web từ ảnh gốc của chủ shop (data/logo.JPG, chỉ đọc): cắt bỏ dấu "Meta AI" ở góc,
bo tròn 4 góc, xuất PNG 512/192/64 vào site_template_v2/img.  Chạy: uv run python -X utf8 packaging/brand/make_shop_logo.py [ảnh]"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "logo.JPG"
OUT = ROOT / "src" / "shop" / "site_template_v2" / "img"
OUT.mkdir(parents=True, exist_ok=True)
im = Image.open(SRC).convert("RGBA")
w, h = im.size
s = int(min(w, h) * 0.905)          # cắt sát bảng tên cho chữ to hơn; vẫn bỏ dấu Meta AI ở góc dưới phải
left, top = int(w * 0.5 - s * 0.5) , int(h * 0.03)
im = im.crop((left, top, left + s, top + s))
for size in (512, 192, 64):
    big = im.resize((size * 4, size * 4), Image.LANCZOS)
    m = Image.new("L", big.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, big.size[0] - 1, big.size[1] - 1), radius=int(big.size[0] * .2), fill=255)
    big.putalpha(m)
    big.resize((size, size), Image.LANCZOS).save(OUT / f"logo-{size}.png", optimize=True)
print("ok", SRC, im.size)
