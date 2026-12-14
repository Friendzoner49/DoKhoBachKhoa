-- Pre-order dishes: planned future sale dates + star ratings (12/12/2026).
--  * products.planned_dates: ISO dates "YYYY-MM-DD", comma separated, typed by the
--    owner ("món này dự kiến mở bán lại ngày…"). Only future dates are published.
--  * dish_rating_prompts: who was asked to rate which dish (the Worker only accepts a
--    star tap from a chat that was asked). dish_key = the dish's first product code
--    (all sizes of one dish share it), kept short for Telegram's 64-byte callback_data.
--  * dish_ratings: one vote per (dish, chat); a new tap overwrites. chat ids never
--    leave the app: the site only gets average + count.
ALTER TABLE products ADD COLUMN planned_dates TEXT;

CREATE TABLE dish_rating_prompts (
    dish_key TEXT NOT NULL,
    telegram_chat_id TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (dish_key, telegram_chat_id)
);

CREATE TABLE dish_ratings (
    dish_key TEXT NOT NULL,
    telegram_chat_id TEXT NOT NULL,
    stars INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    rated_at TEXT NOT NULL,
    PRIMARY KEY (dish_key, telegram_chat_id)
);
