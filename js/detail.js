/* Tấm chi tiết đầy đủ như trang cũ: ảnh nét + bộ ảnh, Mô tả / Thành phần / Nguồn gốc, sao + nhận xét, hạn đặt, cỡ, giá sỉ, liên hệ.
   Cộng nút "Đặt lại đơn trước" (?last=) và ảnh phóng to. */
const WD = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'], num = n => Math.round(n).toLocaleString('vi-VN');
function shortDay(iso) { const [y, m, d] = iso.split('-').map(Number); return WD[new Date(y, m - 1, d).getDay()] + ', ' + String(d).padStart(2, '0') + '/' + String(m).padStart(2, '0'); }

/* Chữ có định dạng kiểu Telegram: <b> <i> <u> <s> <code> và &amp; &lt; &gt; -- chỉ dựng bằng createElement, không bao giờ innerHTML */
function richText(el, text) {
  el.textContent = '';
  const re = /<(\/?)(b|i|u|s|code)>/g, src = text || '', stack = [];
  const dec = t => t.replace(/&(amp|lt|gt);/g, (_m, n) => ({ amp: '&', lt: '<', gt: '>' })[n]);
  let node = el, pos = 0, m;
  while ((m = re.exec(src))) {
    const close = m[1] === '/', tag = m[2];
    if (close ? !stack.includes(tag) : stack.includes(tag) || !src.includes('</' + tag + '>')) continue;
    if (m.index > pos) node.appendChild(document.createTextNode(dec(src.slice(pos, m.index))));
    pos = re.lastIndex;
    if (close) { while (stack.length) { const t = stack.pop(); node = node.parentNode; if (t === tag) break; } }
    else { const c = document.createElement(tag); node.appendChild(c); node = c; stack.push(tag); }
  }
  if (pos < src.length) node.appendChild(document.createTextNode(dec(src.slice(pos))));
}

function comments(list) {
  return '<details class="cmts"><summary>Xem ' + list.length + ' nhận xét</summary>' + list.map(c => {
    const dt = c.date ? c.date.split('-').reverse().join('/') : '';
    return '<div class="cmt"><b>' + esc(c.stars ? c.name + ' · ' + '★'.repeat(c.stars) : c.name) + '</b>' + (dt ? '<small>' + dt + '</small>' : '') + '<div>' + esc(c.text) + '</div></div>';
  }).join('') + '</details>';
}

function openItem(id) {
  const p = byId[id], d = dishById[id], it = p || d;
  if (!it) return;
  const open = p ? !p.out : isOpen(d), many = d && d.options, k = p ? p.id : keyOfDish(d), i = info(k);
  const tabs = [['desc', 'Mô tả', it.desc], ['ing', 'Thành phần', it.ingredients], ['org', 'Nguồn gốc tên gọi', it.origin]].filter(t => t[2]);
  const sub = d ? [d.realName, many || !d.unit ? '' : d.unit].filter(Boolean).join(' · ') : '';
  const unit = p ? [p.unit, p.id].filter(Boolean).join(' · ') : many ? (open ? 'Chọn số lượng từng cỡ — đặt nhiều cỡ cùng lúc được' : d.options.map(o => o.name).join(' · ')) : '';
  let sale = '';
  if (d && open) sale = '⏳ ' + (d.slotsLeft != null && !many ? 'Còn ' + d.slotsLeft + ' suất · ' : '') + 'Nhận đặt đến ' + (d.clock || 'hết') + ' ' + shortDay(d.saleUntil) + ' · shop nấu xong sẽ nhắn tin hẹn ngày giao';
  const gone = d && !open ? (due(d) && due(d) <= new Date() ? 'Món này đã hết hạn đặt.' + (d.kitchen ? ' Nếu bạn muốn đặt món, hãy liên hệ:' : '') : 'Món này đã được đặt hết suất cho đợt này.' + (d.kitchen ? ' Nếu bạn đến sau, hãy liên hệ ' + d.kitchen.name + ' để đặt món.' : ' Liên hệ shop nếu muốn hỏi thêm.'))
    : p && p.out ? 'Mặt hàng tạm hết hàng, không thể thêm vào giỏ lúc này — liên hệ để hỏi khi có hàng trở lại.' : '';
  const rows = many && open ? d.options.map((o, n) => '<div class="szrow item" data-key="' + d.id + '|' + n + '"><div class="szt"><b>' + esc(o.name) + '</b> · ' + fmt(o.price) +
    (o.slots != null ? ' <small>còn ' + o.slots + ' suất</small>' : '') + (o.desc ? '<small class="szd">' + esc(o.desc) + '</small>' : '') + '</div>' + ctl() + '</div>').join('') : '';
  const price = many ? '' : '<div class="prow"><span class="price">' + (open ? fmt(i.price) : priceOf(d)) + '</span>' + (p && p.unit ? '' : '') + '</div>';
  const bulk = p && p.bulk ? '<div class="bulk">Giá sỉ từ ' + esc(p.bulk.qty) + ': ' + fmt(p.bulk.price) + '</div>' : '';
  const ctrl = open && !many ? '<div class="item" data-key="' + k + '">' + ctl() + bulkCtl(p || {}) + '</div>' : '';
  openSheet('<div class="dtl">' + (it.img ? '<div class="pic"><img class="ico zoom" id="dmain" src="' + esc(it.imgFull || it.img) + '" alt="' + esc(it.name) + '" decoding="async"></div>' : '') +
    (it.gallery ? '<div class="thumbs">' + it.gallery.map((s, n) => '<img src="' + esc(s) + '" data-src="' + esc(s) + '" loading="lazy" class="' + (n ? '' : 'on') + '" alt="' + esc(it.name) + ' -- ảnh ' + (n + 1) + '">').join('') + '</div>' : '') +
    '<div class="cat">' + (d ? 'Món ăn đặt trước' : esc(p.group)) + '</div>' + (it.top ? '<div class="topb">★ Bạn hay mua mặt hàng này</div>' : '') +
    '<h3>' + esc(it.name) + '</h3>' + (sub ? '<div class="meta">' + esc(sub) + '</div>' : '') + (unit ? '<div class="meta">' + esc(unit) + '</div>' : '') +
    (tabs.length > 1 || tabs.some(t => t[0] !== 'desc') ? '<div class="ptabs">' + tabs.map((t, n) => '<button data-pane="' + t[0] + '" aria-selected="' + !n + '">' + t[1] + '</button>').join('') + '</div>' : '') +
    tabs.map((t, n) => '<div class="pane" id="pane-' + t[0] + '"' + (n ? ' hidden' : '') + '></div>').join('') +
    '<div class="ingnote" id="ingnote" hidden>Nếu quý khách muốn thay đổi nguyên liệu, xin vui lòng ghi yêu cầu vào mục "Ghi chú cho shop" khi đặt hàng.</div>' +
    (d && d.rating ? '<div class="rate big">★ ' + d.rating.avg.toFixed(1).replace('.', ',') + ' (' + d.rating.count + ' lượt chấm)</div>' : '') + (d && d.comments ? comments(d.comments) : '') +
    (sale ? '<div class="salenote">' + esc(sale) + '</div>' : '') + rows + price + bulk + ctrl +
    (gone ? '<p class="later gone">' + esc(gone) + (d && !open && d.kitchen && d.kitchen.url && /^https?:\/\//i.test(d.kitchen.url) ? ' <a href="' + esc(d.kitchen.url) + '" target="_blank" rel="noopener">' + esc(d.kitchen.url.replace(/^https?:\/\/(www\.)?/i, '')) + '</a>' : '') + '</p>' : '') +
    (S.contact ? '<a class="ask" data-tgl href="' + esc(S.contact) + '" target="_blank" rel="noopener">💬 Có câu hỏi về mặt hàng này? Liên hệ</a>' : '') + '</div>');
  tabs.forEach(t => richText($('#pane-' + t[0]), t[2]));
  if ($('#ingnote')) $('#ingnote').hidden = !(d && it.ingredients && !$('#pane-ing').hidden);
  window.curDish = d;
}

addEventListener('click', e => {
  const t = e.target;
  if (t.dataset && t.dataset.pane) {
    document.querySelectorAll('.dtl .pane').forEach(x => x.hidden = x.id !== 'pane-' + t.dataset.pane);
    document.querySelectorAll('.dtl .ptabs button').forEach(b => b.setAttribute('aria-selected', b === t));
    const n = $('#ingnote'); if (n) n.hidden = !(window.curDish && t.dataset.pane === 'ing');
  } else if (t.matches && t.matches('.thumbs img')) {
    $('#dmain').src = t.dataset.src;
    t.parentNode.querySelectorAll('img').forEach(x => x.classList.toggle('on', x === t));
  } else if (t.id === 'dmain') {
    const l = document.createElement('div'); l.className = 'lbox';
    l.innerHTML = '<button aria-label="Đóng">✕</button><img src="' + esc(t.src) + '" alt="">';
    l.onclick = () => l.remove(); document.body.appendChild(l);
  } else if (t.matches && t.matches('a[data-tgl]') && window.tg && tg.openTelegramLink) { e.preventDefault(); tg.openTelegramLink(t.href); }
});

/* "Đặt lại đơn trước": bot nhúng ?last=MÃ:SL,... vào đường dẫn nút Đặt hàng. Chỉ hiện nếu còn mặt hàng đặt được. */
function lastOrder() {
  const out = [];
  for (const part of (S.lastOrder || '').split(',')) {
    const [code, q] = part.split(':'), qty = parseFloat(q);
    if (!code || !(qty > 0)) continue;
    const key = byId[code] ? (byId[code].out ? null : code) : (() => {
      for (const d of D) { if (!isOpen(d)) continue; if (d.id === code && !d.options) return code;
        const n = (d.options || []).findIndex(o => o.code === code); if (n >= 0) return d.id + '|' + n; }
      return null; })();
    if (key) out.push([key, qty]);
  }
  return out;
}
const _render = render;
render = function () {
  _render();
  const l = lastOrder();
  if (l.length && view.tab === 'shop' && !view.group && !view.q) {
    const b = document.createElement('button'); b.className = 'reorder'; b.textContent = '🔁 Đặt lại đơn trước (' + l.length + ' mặt hàng)';
    b.onclick = () => { l.forEach(([k, q]) => cart[k] = q); save(); syncCards(); renderOrder(); if (window.openOrder) openOrder(); };
    $('#view').prepend(b);
  }
};
