"""Which kitchen cooks a pre-order dish (migration 031): saved, exported, picked in the form."""

from shop.core.products import get_product, list_kitchens, set_kitchen, set_sale_until, upsert_product
from shop.tools.export_public import build_payload
from shop.ui.dialogs import ProductDialog

URL = "https://www.facebook.com/comnhatoli"


def test_kitchen_is_exported_only_for_a_dish_that_has_one(conn):
    upsert_product(conn, "XOI1", "Xoi", "suat", 100, source="test")
    set_sale_until(conn, "XOI1", "2099-12-31")
    assert "kitchen" not in build_payload(conn)["items"][0]
    set_kitchen(conn, "XOI1", "Cơm Nhà Toli", URL)
    upsert_product(conn, "XOI1", "Xoi", "suat", 120, source="test")  # a price edit keeps it
    assert build_payload(conn)["items"][0]["kitchen"] == {"name": "Cơm Nhà Toli", "url": URL}
    set_kitchen(conn, "XOI1", "Bếp Lan", "")
    assert build_payload(conn)["items"][0]["kitchen"] == {"name": "Bếp Lan"}


def test_grocery_never_exports_a_kitchen(conn):
    upsert_product(conn, "G1", "Mi", "goi", 50, source="test")
    set_kitchen(conn, "G1", "Bếp Lan", URL)
    assert "kitchen" not in build_payload(conn)["items"][0]


def test_list_kitchens_gives_each_name_once_with_its_link(conn):
    for code in ("A", "B"):
        upsert_product(conn, code, code, "suat", 100, source="test")
        set_kitchen(conn, code, "Cơm Nhà Toli", URL)
    assert list_kitchens(conn) == [("Cơm Nhà Toli", URL)]


def test_migration_gives_existing_dishes_to_com_nha_toli(conn):
    from importlib import resources

    upsert_product(conn, "D1", "Mon", "suat", 100, source="test")
    set_sale_until(conn, "D1", "2030-01-01")
    upsert_product(conn, "G1", "Mi", "goi", 50, source="test")
    sql = (resources.files("shop.db") / "migrations" / "031_dish_kitchen.sql").read_text(encoding="utf-8")
    conn.executescript(sql.split("ADD COLUMN kitchen_url TEXT NOT NULL DEFAULT '';")[1])  # only the backfill
    assert get_product(conn, "D1")["kitchen_name"] == "Cơm Nhà Toli"
    assert get_product(conn, "D1")["kitchen_url"] == URL
    assert get_product(conn, "G1")["kitchen_name"] == ""


def test_dialog_fills_link_when_a_known_kitchen_is_picked(qapp, conn):
    upsert_product(conn, "M1", "Mon", "suat", 100, source="test")
    set_sale_until(conn, "M1", "2030-01-01")
    dialog = ProductDialog(None, product=get_product(conn, "M1"), kitchens=[("Cơm Nhà Toli", URL)])
    assert dialog.kitchen_value() == ("", "")
    dialog.kitchen_combo.setCurrentText("Cơm Nhà Toli")
    assert dialog.kitchen_value() == ("Cơm Nhà Toli", URL)
    dialog.kitchen_url_edit.setText("facebook.com/x")
    assert "http" in dialog.kitchen_error()
    dialog.kitchen_url_edit.setText(" " + URL + " ")
    assert dialog.kitchen_error() == "" and dialog.kitchen_value()[1] == URL
    dialog.grocery_radio.setChecked(True)
    assert dialog.kitchen_value() == ("", "")
