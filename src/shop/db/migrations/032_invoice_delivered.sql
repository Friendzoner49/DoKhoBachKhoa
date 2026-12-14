-- Delivery tracking: the owner hands goods over separately from being paid.
-- NULL = not delivered yet; otherwise the ISO time the owner marked it delivered.
ALTER TABLE invoices ADD COLUMN delivered_at TEXT;
