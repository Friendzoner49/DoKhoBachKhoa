// Minimal Telegram Bot API client -- just the methods this bot uses.
// No library dependency: the API is plain HTTPS POST + JSON, and
// pulling in a full SDK isn't worth it for a handful of calls.
const API_BASE = "https://api.telegram.org";

export function telegramApi(token) {
  async function call(method, payload) {
    const res = await fetch(`${API_BASE}/bot${token}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!data.ok) {
      throw new Error(`Telegram ${method} failed: ${data.description || res.status}`);
    }
    return data.result;
  }

  return {
    sendMessage: (chat_id, text, extra = {}) => call("sendMessage", { chat_id, text, ...extra }),
    sendPhoto: (chat_id, photo, extra = {}) => call("sendPhoto", { chat_id, photo, ...extra }),
    // Owner <-> customer relay (relay.js): copies a photo/voice/sticker as a
    // new message from the bot, without a "forwarded from" header.
    copyMessage: (chat_id, from_chat_id, message_id, extra = {}) =>
      call("copyMessage", { chat_id, from_chat_id, message_id, ...extra }),
    answerCallbackQuery: (callback_query_id, extra = {}) =>
      call("answerCallbackQuery", { callback_query_id, ...extra }),
    // Strips the inline keyboard off an already-sent message (lần 29,
    // phone/skip confirmation) -- called right after a tap is handled,
    // so a slow double-tap can't fire finishCheckout() twice.
    editMessageText: (chat_id, message_id, text, extra = {}) => call("editMessageText", { chat_id, message_id, text, ...extra }),
    editMessageReplyMarkup: (chat_id, message_id, reply_markup) =>
      call("editMessageReplyMarkup", { chat_id, message_id, ...(reply_markup ? { reply_markup } : {}) }),
    // Up to 100 ids per call (Telegram's own limit); ids it can't
    // delete (already gone, or older than 48h) are silently skipped,
    // not treated as an error -- see adminMessageLog.js.
    deleteMessages: (chat_id, message_ids) => call("deleteMessages", { chat_id, message_ids }),
    // getFile only returns a file_path -- downloading the actual bytes
    // is a SEPARATE, non-JSON endpoint (see downloadFile below), unlike
    // every other method here.
    getFile: (file_id) => call("getFile", { file_id }),
    // "/hangve" (lần 20, supplier-invoice photos from the Telegram
    // group) downloads the real bytes via Telegram's file endpoint
    // (different base path from the Bot API above, still needs the
    // token). Returns an ArrayBuffer.
    downloadFile: async (file_path) => {
      const res = await fetch(`${API_BASE}/file/bot${token}/${file_path}`);
      if (!res.ok) {
        throw new Error(`Telegram file download failed: HTTP ${res.status}`);
      }
      return res.arrayBuffer();
    },
    // Channel announcements (lần 21) upload the image BYTES instead of
    // pointing sendPhoto at a public URL -- the natural click order is
    // "Cập nhật website giá" then "Đăng lên kênh", and GitHub Pages can
    // take anywhere from ~30s to a few minutes to actually serve a
    // freshly-pushed file, so a URL-based sendPhoto right after
    // publishing would race that deploy and fail with "can't fetch
    // photo". A raw upload has no such dependency. Separate from
    // `call()` above because this needs multipart/form-data, not JSON.
    // Sends the file as a DOCUMENT (not a photo) so Telegram does not
    // re-compress it -- "/hangve" PDF scans come back at full sharpness.
    sendDocumentUpload: async (chat_id, bytes, filename, extra = {}) => {
      const form = new FormData();
      form.append("chat_id", String(chat_id));
      for (const [key, value] of Object.entries(extra)) {
        form.append(key, String(value));
      }
      form.append("document", new Blob([bytes]), filename);
      const res = await fetch(`${API_BASE}/bot${token}/sendDocument`, { method: "POST", body: form });
      const data = await res.json();
      if (!data.ok) {
        throw new Error(`Telegram sendDocument failed: ${data.description || res.status}`);
      }
      return data.result;
    },
    // 2-10 photos as one album ("Thư mời thưởng món" in the group). The
    // caption sits on the first photo, like Telegram's own album captions.
    sendMediaGroupUpload: async (chat_id, files, extra = {}) => {
      const form = new FormData();
      form.append("chat_id", String(chat_id));
      if (extra.message_thread_id) form.append("message_thread_id", String(extra.message_thread_id));
      const media = files.map((_f, i) => ({
        type: "photo",
        media: `attach://photo${i}`,
        // Telegram wants show_caption_above_media identical on EVERY item of the album.
        ...(extra.caption && extra.show_caption_above_media ? { show_caption_above_media: true } : {}),
        ...(i === 0 && extra.caption ? { caption: extra.caption, parse_mode: extra.parse_mode } : {}),
      }));
      form.append("media", JSON.stringify(media));
      files.forEach((f, i) => form.append(`photo${i}`, new Blob([f.bytes]), f.filename));
      const res = await fetch(`${API_BASE}/bot${token}/sendMediaGroup`, { method: "POST", body: form });
      const data = await res.json();
      if (!data.ok) {
        throw new Error(`Telegram sendMediaGroup failed: ${data.description || res.status}`);
      }
      return data.result;
    },
    sendPhotoUpload: async (chat_id, bytes, filename, extra = {}) => {
      const form = new FormData();
      form.append("chat_id", String(chat_id));
      for (const [key, value] of Object.entries(extra)) {
        form.append(key, String(value));
      }
      form.append("photo", new Blob([bytes]), filename);
      const res = await fetch(`${API_BASE}/bot${token}/sendPhoto`, { method: "POST", body: form });
      const data = await res.json();
      if (!data.ok) {
        throw new Error(`Telegram sendPhoto (upload) failed: ${data.description || res.status}`);
      }
      return data.result;
    },
  };
}
