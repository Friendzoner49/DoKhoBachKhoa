-- Customer comments on pre-order dishes (12/12/2026). A separate table (not columns of
-- dish_ratings) because sync_ratings rewrites dish_ratings rows on every star change.
--  * display_name: what the PUBLIC page shows -- the customer's Telegram first name, or the random
--    alias ("Cừu non vui tính") when anonymous = 1. The real chat id never leaves the app.
--  * hidden: the owner's "Ẩn" button; hidden comments are kept but never exported.
CREATE TABLE dish_comments (
    dish_key TEXT NOT NULL,
    telegram_chat_id TEXT NOT NULL,
    comment TEXT NOT NULL,
    anonymous INTEGER NOT NULL DEFAULT 0 CHECK (anonymous IN (0, 1)),
    display_name TEXT NOT NULL,
    commented_at TEXT NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
    PRIMARY KEY (dish_key, telegram_chat_id)
);
