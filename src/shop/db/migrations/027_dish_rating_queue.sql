-- Automatic rating requests (12/12/2026): once the owner confirms a dish invoice is paid, the
-- app queues "ask this chat to rate this dish" for 30-60 min later (never at night: after
-- 21:50 shop time it moves to 08:00 next day) and pushes the job to the Worker, whose cron
-- sends it. pushed_at NULL = not yet handed to the Worker (retried on every sync).
-- pushed_at = 'baseline' marks purchases that were already paid when the feature was
-- switched on: they are never asked.
CREATE TABLE dish_rating_queue (
    dish_key TEXT NOT NULL,
    telegram_chat_id TEXT NOT NULL,
    dish_name TEXT NOT NULL,
    send_at TEXT NOT NULL,
    pushed_at TEXT,
    PRIMARY KEY (dish_key, telegram_chat_id)
);
