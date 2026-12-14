-- Payments the owner confirmed in the bot (/thanhtoan, 12/12/2026) are applied by the app once:
-- the command id is the key, so a retried pull or a lost ack never books the money twice.
CREATE TABLE bot_commands_applied (
    id TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL,
    result TEXT NOT NULL
);
