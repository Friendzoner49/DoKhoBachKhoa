-- Pre-order dish texts (12/12/2026):
--  * subtitle: small caption under the dish name on the web (e.g. the royal name), between the
--    name and the unit line. '' = none.
--  * name_origin: the "Nguồn gốc tên gọi" tab (explains the royal name). '' = no tab.
ALTER TABLE products ADD COLUMN subtitle TEXT NOT NULL DEFAULT '';
ALTER TABLE products ADD COLUMN name_origin TEXT NOT NULL DEFAULT '';
