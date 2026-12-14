-- Pre-order dishes are resold, so their cost price is unknown (29/11/2026): the
-- owner types the profit of an invoice's dish lines by hand, whenever it is known.
-- is_dish is a snapshot like the prices: later catalog edits never move old
-- invoices. dish_profit NULL = not entered yet (counted as 0, never as revenue).
ALTER TABLE invoice_lines ADD COLUMN is_dish INTEGER NOT NULL DEFAULT 0;
UPDATE invoice_lines SET is_dish = 1
    WHERE product_code IN (SELECT code FROM products WHERE sale_until IS NOT NULL);
UPDATE invoice_lines SET is_dish = 1
    WHERE note IN (SELECT 'bulk:' || id FROM invoice_lines WHERE is_dish = 1);
ALTER TABLE invoices ADD COLUMN dish_profit INTEGER;
