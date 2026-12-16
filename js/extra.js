/* Phần giữ lại từ trang cũ: giá sỉ, dọn giỏ, hướng dẫn cũ, Telegram sendData, số suất trực tiếp, "Giải trí tổng hợp" */
/* Giá sỉ: chỉ mỗi thùng/bao ĐỦ qty tính giá sỉ (giá thùng), phần lẻ tính giá thường (khớp shop.core.pricing) */
function lineTotal(l) {
  if (l.after && l.qty > l.promo) return Math.round(l.price * l.promo) + Math.round(l.after.price * (l.qty - l.promo));
  const b = l.bulk;
  if (!b || l.qty < b.qty) return Math.round(l.price * l.qty);
  const tiers = Math.floor(l.qty / b.qty + 1e-9);
  return tiers * b.price + Math.round(l.price * (l.qty - tiers * b.qty));
}
/* Nút thêm/bớt nguyên một thùng/bao (giữ như trang cũ): −, ×30, + */
const bulkCtl = p => p.bulk ? `<div class="bkrow"><button data-bulk="-1" aria-label="Bớt 1 thùng/bao">−</button><span>×${esc(p.bulk.qty)}</span><button data-bulk="1" aria-label="Thêm 1 thùng/bao">+</button></div>` : '';
/* Bỏ món quá hạn / hết hàng khỏi giỏ, giảm số lượng về mức còn nhận được */
function prune() {
  Object.keys(cart).forEach(k => {
    const i = info(k);
    if (!i || i.out || (i.dish && !isOpen(i.it))) return void delete cart[k];
    if (i.max != null && cart[k] > i.max) { if (i.max > 0) cart[k] = i.max; else delete cart[k]; }
  });
}
function openGuide() {
  openSheet('<div id="gbox"><p class="meta">Đang tải hướng dẫn…</p></div>');
  fetch('guide/guide.html').then(r => r.text()).then(h => {
    const b = $('#gbox'); if (!b) return;
    b.innerHTML = h.replace(/loading="lazy"/g, '');
    b.querySelectorAll('[data-guide]').forEach(x => x.onclick = () => $('#' + x.dataset.guide).scrollIntoView({ behavior: 'smooth', block: 'start' }));
    b.querySelectorAll('.guide-up').forEach(x => x.onclick = () => b.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }).catch(() => { const b = $('#gbox'); if (b) b.textContent = 'Không tải được hướng dẫn. Thử lại sau.'; });
}


/* Telegram: nhận biết qua #tgWebAppPlatform trên URL như trang cũ (initData có thể trống khi mở từ nút bàn phím) */
window.inTgApp = (() => { try { return !!new URLSearchParams(location.hash.slice(1)).get('tgWebAppPlatform'); } catch (e) { return false; } })();
window.sendViaTelegram = async function () {
  const T = window.tg || (window.Telegram && Telegram.WebApp), ls = lines();
  const payload = JSON.stringify({ lines: ls.map(l => ({ code: l.code, qty: l.qty })) });
  if (payload.length > 4000) { alert('Đơn hàng có quá nhiều mặt hàng để gửi trực tiếp qua Mini App. Vui lòng mở trang này trong trình duyệt thường (ngoài Telegram) và bấm "Gửi đơn qua Telegram" ở đó.'); return true; }
  if (!T || typeof T.sendData !== 'function') { alert('Không kết nối được với Telegram ngay lúc này. Vui lòng thử lại, hoặc mở trang này trong trình duyệt thường.'); return true; }
  cart = {}; save(); renderOrder(); syncCards(); /* xóa TRƯỚC sendData: Telegram đóng cửa sổ ngay khi gửi */
  T.sendData(payload);
  return true;
};

/* Giải trí tổng hợp: khối gập ở chân trang, như trang cũ */
const YT = '<svg class="yt-logo" width="18" height="13" viewBox="0 0 24 17" aria-hidden="true"><rect width="24" height="17" rx="4.5" fill="#ff0000"/><path d="M9.6 4.8v7.4l6.4-3.7z" fill="#fff"/></svg>';
function community() {
  const c = S.community, links = c && Array.isArray(c.links) ? c.links.filter(l => l && /^https?:\/\//i.test(l.url)) : [];
  if (!links.length) return;
  const d = document.createElement('details'); d.id = 'community';
  d.innerHTML = '<summary class="community-head">' + YT + '<span id="community-title">' + esc(c.title || 'Giải trí tổng hợp') + '</span><span id="community-count">' + links.length + ' danh sách</span></summary><div id="community-links">' +
    links.map(l => '<a class="community-link" href="' + esc(l.url) + '" target="_blank" rel="noopener noreferrer">' + YT + '<span>' + esc(l.title || 'Xem video') + '</span></a>').join('') + '</div>';
  $('#foot').prepend(d);
}

/* Số suất còn lại và món mở bán lại từ điện thoại: hỏi bot mỗi 20 giây (như trang cũ) */
async function refreshStock() {
  try {
    const ctl = new AbortController(); setTimeout(() => ctl.abort(), 5000);
    const res = await fetch(S.stockUrl, { cache: 'no-store', signal: ctl.signal }); if (!res.ok) return;
    const live = await res.json(), left = live.remaining || {}; let changed = false;
    const items = window.CATALOG.items;
    for (const [code, patch] of Object.entries(live.overrides || {})) {
      const it = items.find(i => i.code === code);
      if (!it || it.deadline === patch.deadline) continue;
      ['in_stock', 'stock_limit', 'remaining', 'stock_after'].forEach(k => delete it[k]);
      Object.assign(it, patch); delete it.in_stock; changed = true;
    }
    for (const it of items) if (it.code in left && Number.isFinite(it.remaining) && it.remaining !== left[it.code]) { it.remaining = left[it.code]; changed = true; }
    for (const it of items) {
      const more = it.regular && live.regular && it.code in live.regular ? live.regular[it.code] : undefined;
      if (more !== undefined && it.regular.remaining !== more) { it.regular = Object.assign({}, it.regular, { remaining: more }); changed = true; }
    }
    if (changed) rebuild();
  } catch (e) { /* giữ số đã đăng */ }
}
function rebuild() {
  const r = adaptCatalog(window.CATALOG);
  D.splice(0, D.length, ...r.site.dishes); P.splice(0, P.length, ...r.products);
  Object.keys(dishById).forEach(k => delete dishById[k]); D.forEach(d => dishById[d.id] = d);
  Object.keys(byId).forEach(k => delete byId[k]); P.forEach(p => byId[p.id] = p);
  save(); render(); renderOrder(); schedule();
}
let tm;
function schedule() { /* trang mở sẵn vẫn đóng món đúng hạn */
  clearTimeout(tm);
  const t = D.filter(isOpen).map(d => +due(d)).filter(Boolean);
  if (t.length) tm = setTimeout(rebuild, Math.min(Math.max(0, Math.min(...t) - Date.now()) + 500, 2 ** 31 - 1));
}
addEventListener('DOMContentLoaded', () => {
  const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = 'css/legacy.css?v=5677af14'; document.head.appendChild(l);
});
addEventListener('load', () => { community(); schedule(); if (S.stockUrl && D.length) { refreshStock(); setInterval(() => { if (!document.hidden) refreshStock(); }, 20000); } });
