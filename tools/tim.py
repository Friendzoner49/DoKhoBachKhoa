"""Tìm đúng chỗ cần trong file văn bản/markdown lớn, khỏi đọc cả file.

Dùng (luôn có -X utf8):
  python -X utf8 tools/tim.py FILE                 # mục lục: tiêu đề + số dòng
  python -X utf8 tools/tim.py FILE từ khoá [từ 2]  # các dòng có MỌI từ khoá (không phân biệt hoa/thường)
  python -X utf8 tools/tim.py FILE từ khoá -m      # in cả MỤC (tiêu đề ## ...) chứa chỗ khớp
  python -X utf8 tools/tim.py FILE -d 120-160      # in đúng dòng 120..160
Tuỳ chọn: -C n (dòng ngữ cảnh, mặc định 0), -n max (số kết quả tối đa, mặc định 20),
-w độ rộng cắt mỗi dòng dài (mặc định 300; 0 = không cắt).
"""
import argparse
import re
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("words", nargs="*")
    ap.add_argument("-m", "--muc", action="store_true", help="in cả mục chứa chỗ khớp")
    ap.add_argument("-d", "--dong", help="in dòng a-b")
    ap.add_argument("-C", type=int, default=0)
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("-w", type=int, default=300)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    lines = open(a.file, encoding="utf-8", errors="replace").read().split("\n")

    def cut(s):
        return s if a.w == 0 or len(s) <= a.w else s[: a.w] + " …[+%d ký tự]" % (len(s) - a.w)

    heads = [i for i, l in enumerate(lines) if re.match(r"#{1,4} ", l)]
    if a.dong:
        lo, _, hi = a.dong.partition("-")
        lo, hi = int(lo), int(hi or lo)
        for i in range(max(lo, 1) - 1, min(hi, len(lines))):
            print("%d: %s" % (i + 1, cut(lines[i])))
        return
    if not a.words:
        print("%s: %d dòng" % (a.file, len(lines)))
        for i in heads:
            print("%d: %s" % (i + 1, lines[i]))
        return
    ws = [w.lower() for w in a.words]
    hits = [i for i, l in enumerate(lines) if all(w in l.lower() for w in ws)]
    print("%d chỗ khớp" % len(hits) + (" (hiện %d đầu)" % a.n if len(hits) > a.n else ""))
    shown = set()
    for i in hits[: a.n]:
        if a.muc:
            s = max([h for h in heads if h <= i], default=0)
            e = min([h for h in heads if h > i], default=len(lines))
            if s in shown:
                continue
            shown.add(s)
            print("--- mục dòng %d-%d" % (s + 1, e))
            for j in range(s, e):
                print("%d: %s" % (j + 1, cut(lines[j])))
        else:
            for j in range(max(0, i - a.C), min(len(lines), i + a.C + 1)):
                print("%d%s %s" % (j + 1, ":" if j == i else "-", cut(lines[j])))
            if a.C:
                print("--")


main()
