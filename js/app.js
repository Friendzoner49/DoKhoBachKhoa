/* Đồ Khô Bách Khoa: dữ liệu, giỏ hàng, nội dung đơn. Hiệu ứng và Telegram nằm ở ui.js */
const S = window.SITE || {}, P = window.PRODUCTS || [], D = S.dishes || [], G = S.groups || [];
const $ = s => document.querySelector(s);
const fmt = n => Math.round(n).toLocaleString('vi-VN') + ' ₽';
/* Bỏ dấu; mỳ = mì, nước tương = xì dầu (từ đồng nghĩa như trang cũ) */
const norm = s => (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/gi, 'd').toLowerCase().replace(/\bmy\b/g, 'mi').replace(/\bnuoc tuong\b/g, 'xi dau').replace(/\bdo tuong\b/g, 'dau nanh').replace(/\bmam ca hong\b/g, 'mam cot ca hong');
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const byId = {}; P.forEach(p => byId[p.id] = p);
const dishById = {}; D.forEach(d => dishById[d.id] = d);

let cart = {}, view = { tab: 'dish', group: '', q: '' }, dopt = {};
try { cart = JSON.parse(localStorage.getItem('dkbk_cart_v2')) || {}; } catch (e) { cart = {}; }
const save = () => { prune(); try { localStorage.setItem('dkbk_cart_v2', JSON.stringify(cart)); } catch (e) {} };

/* Hạn đặt: "08:00 T3, 15/12". Món quá hạn tự chuyển xuống "Các món đã từng bán". */
const DAYS = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
const due = d => d.deadline ? new Date(d.deadline) : null;
const isOpen = d => !!d.open && (!due(d) || due(d) > new Date());
function dueText(d) {
  const t = due(d); if (!t) return '';
  const p = n => String(n).padStart(2, '0');
  return `${p(t.getHours())}:${p(t.getMinutes())} ${DAYS[t.getDay()]}, ${p(t.getDate())}/${p(t.getMonth() + 1)}`;
}

/* Ảnh nhỏ cho danh sách, ảnh nét (imgFull) khi phóng to. Không có ảnh thì không hiện khung ảnh. */
const noimg = it => it.img ? '' : ' noimg';
const img = (it, full) => it.img ? `<img class="ico" src="${esc(full && it.imgFull || it.img)}" alt="${esc(it.name)}"${full ? '' : ' loading="lazy"'} decoding="async">` : '';

/* Khóa trong giỏ: mã hàng, hoặc mã món|số thứ tự lựa chọn */
function info(key) {
  const [id, v] = key.split('|'), p = byId[id];
  if (p) return { key, code: p.id, it: p, name: p.name, price: p.price, bulk: p.bulk, out: p.out };
  const d = dishById[id];
  if (!d) return null;
  const o = d.options && d.options[+v || 0];
  const s = o || d;
  return { key, code: (o && o.code) || d.id, it: d, dish: 1, price: s.price, max: s.slots, promo: s.promo, after: s.after,
    name: (o && o.orderName) || d.orderName || (d.realName || d.name) + (o ? ' - ' + o.name : '') };
}
const keyOfDish = d => d.id + (d.options ? '|' + (dopt[d.id] || 0) : '');
const lines = () => Object.keys(cart).filter(k => cart[k] > 0 && info(k)).map(k => Object.assign(info(k), { qty: cart[k] }));
const cartCount = () => lines().reduce((a, l) => a + l.qty, 0);
const cartTotal = () => lines().reduce((a, l) => a + lineTotal(l), 0);

/* NỘI DUNG TIN NHẮN ĐƠN: giữ đúng mẫu trang cũ để bot đọc được. Ghi chú chỉ thêm khi có. */
function orderText() {
  const note = ($('#note').value || '').trim();
  return 'Đơn đặt hàng từ website:\n' + lines().map(l => `${l.code} x${l.qty} — ${l.name}`).join('\n') +
    '\n—\nTổng ước tính: ' + fmt(cartTotal()) + (note ? '\nGhi chú: ' + note : '');
}

const ctl = () => `<div class="ctl"><button class="add" data-act="add">+ Thêm</button><button class="minus" data-act="dec" aria-label="Bớt">−</button><span class="num"></span><button class="plus" data-act="add" aria-label="Thêm">+</button></div>`;

function priceOf(d) {
  if (!d.options) return fmt(d.price);
  const ps = d.options.map(o => o.price), lo = Math.min(...ps), hi = Math.max(...ps);
  return lo === hi ? fmt(lo) : Math.round(lo).toLocaleString('vi-VN') + ' – ' + fmt(hi);
}

function dishCard(d) {
  const open = isOpen(d), k = keyOfDish(d), i = info(k);
  const dl = open && d.deadline ? 'Hạn đặt ' + dueText(d) : '', sl = open && d.slotsText || '';
  const when = d.img ? '' : [dl, sl].filter(Boolean).join(' · '), bdg = (dl ? `<span class="bdg due">${esc(dl)}</span>` : '') + (sl ? `<span class="bdg slots">${esc(sl)}</span>` : '');
  const opts = d.options ? `<div class="opts">${d.options.map((o, n) => open
    ? `<button class="opt${(dopt[d.id] || 0) === n ? ' on' : ''}" data-opt="${d.id}|${n}">${esc(o.name)} · ${fmt(o.price)}</button>`
    : `<span class="opt">${esc(o.name)}</span>`).join('')}</div>` : '';
  return `<article class="dish item${open ? '' : ' isclosed'}${noimg(d)}" data-key="${k}">${d.img ? `<div class="pic" data-open="${d.id}">${img(d)}${bdg}</div>` : ''}
<div class="body"><div class="poet">${esc(d.name)}</div>${d.realName ? `<div class="real">${esc(d.realName)}</div>` : ''}
${when ? `<div class="when">${esc(when)}</div>` : ''}${d.rating ? `<div class="rate">★ ${d.rating.avg.toFixed(1).replace('.', ',')} (${d.rating.count} lượt chấm)</div>` : ''}${opts}
<div class="drow"><span class="price">${open ? fmt(i.price) : priceOf(d)}${d.unit ? ` <small>/ ${esc(d.unit)}</small>` : ''}</span>${open ? ctl() : '<span class="later">Mở lại ở đợt sau</span>'}</div></div></article>`;
}

function productCard(p) {
  return `<div class="item${noimg(p)}" data-key="${p.id}">${p.img ? `<div class="pic" data-open="${p.id}">${img(p)}</div>` : ''}
<div class="name">${esc(p.name)}</div><div class="prow"><span class="price">${fmt(p.price)}</span>${p.unit ? `<span class="meta">${esc(p.unit)}</span>` : ''}</div>
${p.bulk ? `<div class="bulk">Sỉ ${esc(p.bulk.qty)}: ${fmt(p.bulk.price)}</div>` : ''}${p.out ? '<span class="later">Tạm hết hàng</span>' : ctl() + bulkCtl(p)}</div>`;
}

/* Như trang cũ: khớp từng từ, phải có đủ mọi từ đã gõ, không cần liền nhau hay đúng thứ tự ("nước mắm" không lẫn sang "Mắm Tôm") */
const matchQ = t => { const h = norm(t); return view.q.split(/\s+/).filter(Boolean).every(w => h.includes(w)); };
const groupCount = g => P.filter(p => p.group === g.id).length;

function renderDishTab(list, noLead) {
  const open = list.filter(isOpen).sort((a, b) => (due(a) || 9e15) - (due(b) || 9e15));
  const past = list.filter(d => !isOpen(d));
  return (S.dishNote && !noLead ? `<p class="lead">${esc(S.dishNote)}</p>` : '') +
    (open.length ? `<h2>Đang nhận đặt <small>${open.length} món</small></h2><div class="dishes">${open.map(dishCard).join('')}</div>`
      : noLead ? '' : '<p class="lead">Hiện chưa có món nào đang nhận đặt. Món mới sẽ hiện ở đây.</p>') +
    (past.length ? `<h2>Các món đã từng bán <small>${past.length} món</small></h2><div class="dishes past">${past.map(dishCard).join('')}</div>` : '');
}

function renderShopTab() {
  if (view.group) {
    const g = G.find(x => x.id === view.group) || { name: '' }, list = P.filter(p => p.group === view.group);
    return `<button class="backg" data-group="">← Tất cả nhóm</button><h2>${esc(g.name)} <small>${list.length} mặt hàng</small></h2>` +
      (list.length ? `<div class="grid">${list.map(productCard).join('')}</div>` : '<p class="empty">Bản thử chưa có hàng của nhóm này.</p>');
  }
  const total = G.reduce((a, g) => a + groupCount(g), 0);
  return `<h2>Nhóm hàng <small>${G.length} nhóm · ${total} mặt hàng</small></h2><div class="groups">${G.map(g => {
    const pic = P.find(p => p.group === g.id && p.img);
    return `<button class="gtile" data-group="${esc(g.id)}"><span><b>${esc(g.name)}</b><small>${groupCount(g)} mặt hàng</small></span>${pic ? `<img src="${esc(pic.img)}" alt="" loading="lazy">` : ''}</button>`;
  }).join('')}</div>`;
}

function renderSearch() {
  const ds = D.filter(d => matchQ(d.name + ' ' + (d.realName || '') + ' ' + d.id));
  const ps = P.filter(p => matchQ(p.name + ' ' + p.id));
  if (!ds.length && !ps.length) return '<p class="empty">Không tìm thấy món phù hợp.</p>';
  return (ds.length ? renderDishTab(ds, 1) : '') +
    (ps.length ? `<h2>Đồ khô, tạp hóa <small>${ps.length} mặt hàng</small></h2><div class="grid">${ps.map(productCard).join('')}</div>` : '');
}

function render() {
  $('#view').innerHTML = view.q ? renderSearch() : view.tab === 'dish' ? renderDishTab(D) : renderShopTab();
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', !view.q && t.dataset.tab === view.tab));
  [...document.querySelectorAll('#view img[loading="lazy"]')].slice(0, 4).forEach(im => { im.loading = 'eager'; }); /* 4 ảnh đầu hiện ngay, phần còn lại tải khi cuộn tới */
  syncCards();
}

/* Cập nhật số lượng trên thẻ đang hiện mà không vẽ lại (để giữ hiệu ứng) */
function syncCards(changedKey, animate) {
  document.querySelectorAll('.item[data-key]').forEach(el => {
    const k = el.dataset.key, q = cart[k] || 0, n = el.querySelector('.num');
    el.classList.toggle('has', q > 0);
    if (n) n.textContent = q || '';
    if (animate && k === changedKey && window.animateItem) animateItem(el, q, animate > 0);
  });
}

function change(key, d, quiet) {
  const i = info(key);
  if (!i) return;
  if ((i.dish && !isOpen(i.it) || i.out) && d > 0) return;
  if (d > 0 && i.max != null && (cart[key] || 0) + d > i.max) { if (window.toast) toast('Chỉ còn ' + i.max + ' suất'); return; }
  if (d > 0 && i.after && (cart[key] || 0) + d > i.promo && window.toast) toast('Hết suất ưu đãi: phần thêm tính giá thường ' + fmt(i.after.price));
  cart[key] = Math.max(0, (cart[key] || 0) + d);
  if (!cart[key]) delete cart[key];
  save(); syncCards(key, quiet ? 0 : d); renderOrder();
  if (window.haptic && !quiet) haptic(d > 0 ? 'light' : 'soft');
}

function renderOrder() {
  const ls = lines();
  $('#rows').innerHTML = ls.map((l, n) => `<div class="row" style="animation-delay:${n * 30}ms"><div class="th">${img(l.it)}</div>
<div class="t">${esc(l.name)}<small>${fmt(l.price)}${l.after && l.qty > l.promo ? esc(' × ' + l.promo + ' · ' + (l.qty - l.promo) + ' suất giá thường ' + fmt(l.after.price)) : ''}</small></div>
<div class="q"><button data-row="${l.key}" data-d="-1" aria-label="Bớt">−</button>${l.qty}<button data-row="${l.key}" data-d="1" aria-label="Thêm">+</button></div></div>`).join('');
  $('#cartEmpty').hidden = !!ls.length;
  $('#sum').textContent = fmt(cartTotal());
  $('#orderText').value = ls.length ? orderText() : '';
  const sb = $('#sendBtn'); sb.setAttribute('aria-disabled', !ls.length); sb.href = ls.length ? sendUrl() : '#';
  $('#clearBtn').hidden = !ls.length;
  if (window.updateBar) updateBar();
}

function sendUrl() { return 'https://t.me/' + S.bot + '?text=' + encodeURIComponent(orderText()); }
function sendOrder() {
  if (!lines().length) return;
  if (window.inTgApp && window.sendViaTelegram) return sendViaTelegram();
  const url = sendUrl();
  if (window.tg) tg.openTelegramLink(url); else if (!window.open(url, '_blank')) location.href = url;
  if (window.haptic) haptic('ok');
  return true;
}
function copyOrder() {
  const t = orderText(), done = () => window.toast && toast('Đã chép nội dung đơn');
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, fallback); else fallback();
  function fallback() { const a = $('#orderText'); a.value = t; a.closest('details').open = true; a.select(); try { document.execCommand('copy'); done(); } catch (e) {} }
}

function openSheet(html) { $('#sheetBox').innerHTML = '<button class="sx" data-x aria-label="Đóng">✕</button>' + html; $('#sheetBox').scrollTop = 0; $('#sheet').hidden = false; syncCards(); }
const TEXT = '.opts,.ctl,.bkrow,.rate,.later';
function bindApp() {
  document.addEventListener('click', e => {
    if (e.target.closest('[data-x]')) { $('#sheet').hidden = true; return; }
    const t = e.target.closest('button,a#sendBtn,[data-open],.sheet,#view .item[data-key]');
    if (!t) return;
    /* Bấm vào bất kỳ chỗ nào của thẻ (ảnh, tên, giá, khoảng trống; trừ nút và ô chọn) đều mở xem chi tiết */
    if (t.matches('#view .item')) { if (!e.target.closest(TEXT)) openItem(t.dataset.key.split('|')[0]); return; }
    const item = t.closest('.item[data-key]');
    if (t.dataset.act && item) return change(item.dataset.key, t.dataset.act === 'add' ? 1 : -1);
    if (t.dataset.bulk && item) return change(item.dataset.key, +t.dataset.bulk * info(item.dataset.key).bulk.qty);
    if (t.dataset.row) return change(t.dataset.row, +t.dataset.d, true);
    if (t.dataset.opt) { const [id, n] = t.dataset.opt.split('|'); dopt[id] = +n; return render(); }
    if (t.dataset.tab) { view.tab = t.dataset.tab; view.group = ''; if (view.q) { view.q = ''; $('#q').value = ''; } render(); if (window.haptic) haptic('sel'); return; }
    if (t.dataset.group != null) { view.group = t.dataset.group; render(); return scrollTo(0, Math.min(scrollY, $('.hero').offsetHeight)); }
    if (t.dataset.open) return openItem(t.dataset.open);
    if (t.id === 'sheet') { if (e.target === t) t.hidden = true; return; }
    if (t.id === 'sendBtn') { if (window.tg || window.inTgApp) { e.preventDefault(); sendOrder(); } return; }
    if (t.id === 'copyBtn') return copyOrder();
    if (t.id === 'guideBtn') return openGuide();
    if (t.id === 'clearBtn') { cart = {}; save(); renderOrder(); syncCards(); if (window.toast) toast('Đã xóa giỏ hàng'); }
  });
  let qTimer; /* gõ tìm: chờ ngừng gõ 150 ms rồi mới vẽ lại, để máy yếu không bị khựng mỗi phím */
  $('#q').addEventListener('input', e => { const v = e.target.value; clearTimeout(qTimer); qTimer = setTimeout(() => { view.q = norm(v.trim()); render(); }, 150); });
  try { $('#note').value = localStorage.getItem('dkbk_note') || ''; } catch (x) {}
  $('#note').addEventListener('input', e => { try { localStorage.setItem('dkbk_note', e.target.value); } catch (x) {} renderOrder(); });
}

function boot() {
  $('#siteName').textContent = S.name || $('#siteName').textContent;
  $('#tagline').textContent = S.tagline || '';
  $('#updated').textContent = S.updated ? 'Cập nhật lúc: ' + S.updated : '';
  if (S.contact) $('#contact').href = S.contact; else $('.contact').hidden = true;
  const f = [];
  if (S.contact) f.push(`<a href="${esc(S.contact)}" target="_blank" rel="noopener">💬 Có câu hỏi khác? Liên hệ qua Telegram</a>`);
  f.push('<span>Giá tính bằng RUB, có thể thay đổi theo từng đợt hàng. Ảnh chỉ mang tính chất minh họa cho sản phẩm.</span>');
  $('#foot').innerHTML = f.join('');
  bindApp(); render(); renderOrder();
}
