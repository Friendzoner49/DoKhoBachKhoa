# FILE: tests/test_pack_conversion.py
"""Hóa đơn NCC tính theo кг/kg mà món bán theo gói có ghi gram trong tên
("Sả Tươi 200gr") -> hệ số quy đổi = 1000 / gram."""
import pytest

from shop.core import supplier_invoices as si
from shop.core.products import upsert_product


@pytest.mark.parametrize(
    "raw_unit, name, expected",
    [
        ("кг", "Sả Tươi 200gr", 5.0),
        ("kg", "Gạo 500g", 2.0),
        (" КГ ", "Sả Tươi 200gr", 5.0),  # hoa/thường, khoảng trắng thừa
        ("kg", "Bột năng 250 г", 4.0),
        ("кг", "Ớt 100гр", 10.0),
        ("шт", "Sả Tươi 200gr", None),  # không tính theo kg
        (None, "Sả Tươi 200gr", None),
        ("kg", "Sả Tươi", None),  # tên không ghi gram
        ("kg", "Gạo 1kg", None),
        ("kg", "Gạo 1000g", None),  # gói 1 kg: không cần đổi
    ],
)
def test_pack_conversion(raw_unit, name, expected):
    result = si._pack_conversion(raw_unit, name)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


def _seed_sa(conn):
    upsert_product(conn, "SAT001", "Sả Tươi 200gr", "goi", 300, source="test")


def test_suggest_uses_pack_size_for_kg_invoices(conn):
    _seed_sa(conn)
    assert si.suggest_wholesale_conversion(conn, "SAT001", 1200, "кг") == pytest.approx(5.0)


def test_suggest_keeps_1_when_not_priced_per_kg(conn):
    _seed_sa(conn)
    assert si.suggest_wholesale_conversion(conn, "SAT001", 1200, "шт") == 1.0
    assert si.suggest_wholesale_conversion(conn, "SAT001", 1200) == 1.0  # raw_unit mặc định None
    assert si.suggest_wholesale_conversion(conn, "SAT001", None, "кг") == 1.0  # chưa có giá


def test_suggest_without_grams_is_unchanged(conn):
    upsert_product(conn, "SAT002", "Sả Tươi", "kg", 300, source="test")
    assert si.suggest_wholesale_conversion(conn, "SAT002", 1200, "кг") == 1.0


def test_bulk_qty_products_work_as_before(conn):
    upsert_product(conn, "MT0001", "My Tom Hao Hao", "goi", 59, bulk_qty=30, source="test")
    # giá cả thùng: 1770 / 30 = 59 -> hệ số 30, có hay không có đơn vị kg
    assert si.suggest_wholesale_conversion(conn, "MT0001", 1770) == 30.0
    assert si.suggest_wholesale_conversion(conn, "MT0001", 1770, "kg") == 30.0
    # giá lẻ đúng bằng giá vốn -> giữ 1
    assert si.suggest_wholesale_conversion(conn, "MT0001", 59, "kg") == 1.0


def _sa_line(conn, unit_conversion=None):
    _seed_sa(conn)
    # Nếu create_invoice của hóa đơn NCC cần thêm tham số, gọi y như trong tests/test_supplier_invoices.py
    inv = si.create_invoice(conn)
    si.add_line(conn, inv, raw_name="Sả tươi", raw_qty=0.2, raw_unit="кг", raw_unit_price=1200)
    line = si.list_lines(conn, inv)[0]
    changes = {"matched_code": "SAT001"}
    if unit_conversion is not None:
        changes["unit_conversion"] = unit_conversion
    si.update_line(conn, line["id"], **changes)
    return inv


def test_sa_line_converts_to_5_packs_and_cost_240(conn):
    inv = _sa_line(conn)

    changed = si.auto_convert_wholesale(conn, inv)

    assert len(changed) == 1
    assert changed[0]["unit_conversion"] == pytest.approx(5.0)
    line = dict(si.list_lines(conn, inv)[0])
    assert line["unit_conversion"] == pytest.approx(5.0)
    preview = si.line_cost_preview(conn, line)
    assert preview["old_cost"] == 300
    assert preview["new_cost"] == pytest.approx(240)
    assert preview["delta_pct"] == pytest.approx(-20)


def test_conversion_typed_by_owner_is_never_touched(conn):
    inv = _sa_line(conn, unit_conversion=2.0)

    assert si.auto_convert_wholesale(conn, inv) == []
    assert si.list_lines(conn, inv)[0]["unit_conversion"] == pytest.approx(2.0)
