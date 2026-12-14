-- Pre-order dishes belong to a kitchen (13/12/2026): the name and the Facebook/web link shown to
-- people who arrive after a dish is fully booked. '' = no kitchen set. All dishes so far
-- (every row that has an order deadline) were cooked by Cơm Nhà Toli.
ALTER TABLE products ADD COLUMN kitchen_name TEXT NOT NULL DEFAULT '';
ALTER TABLE products ADD COLUMN kitchen_url TEXT NOT NULL DEFAULT '';
UPDATE products SET kitchen_name = 'Cơm Nhà Toli', kitchen_url = 'https://www.facebook.com/comnhatoli'
 WHERE sale_until IS NOT NULL;
