-- Which invoices a payment was ticked for. A payment with no row here is not
-- tied to any invoice and settles the oldest debt first.
CREATE TABLE payment_invoices (
    payment_id INTEGER NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    PRIMARY KEY (payment_id, invoice_id)
);

-- Payments recorded earlier by ticking invoices carry the note the dialog
-- filled in: "Thanh toán hóa đơn #12, #14".
INSERT INTO payment_invoices (payment_id, invoice_id)
SELECT p.id, i.id
FROM payments p
JOIN invoices i ON i.customer_id = p.customer_id
WHERE p.note LIKE 'Thanh toán hóa đơn #%'
  AND instr(p.note || ',', ' #' || i.id || ',') > 0;
