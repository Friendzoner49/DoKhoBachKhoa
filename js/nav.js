/* Nút Back / Forward của trình duyệt (và vuốt/nút quay lại của điện thoại): đóng tấm chi tiết, màn đơn, nhóm hàng theo từng lớp.
   Không đổi địa chỉ trang (phần #... của địa chỉ là chỗ Telegram báo nó đang mở trang). */
(function () {
  const sheet = $('#sheet'), snap = () => ({ g: view.group, o: document.body.classList.contains('ordering'), s: !sheet.hidden && cur, });
  let cur = null; /* tấm đang mở: ['i', mã món] hoặc ['g'] (hướng dẫn), để nút Forward mở lại được */
  const same = (a, b) => a && b && a.g === b.g && a.o === b.o && String(a.s) === String(b.s);
  const _oi = openItem, _og = openGuide;
  openItem = function (id) { cur = ['i', id]; _oi(id); };
  openGuide = function () { cur = ['g']; _og(); };
  const stack = [snap()];
  let at = 0, busy = false;
  history.replaceState({ i: 0 }, '');

  function apply(t) { /* đưa giao diện về đúng trạng thái t, không ghi thêm lịch sử */
    busy = true;
    if (!t.s) sheet.hidden = true;
    if (!t.o && document.body.classList.contains('ordering') && window.closeOrder) closeOrder();
    if ((t.g || '') !== view.group) { view.group = t.g || ''; render(); }
    if (t.o && !document.body.classList.contains('ordering') && window.openOrder) openOrder();
    if (t.s && sheet.hidden) { cur = t.s; (t.s[0] === 'i' ? _oi : _og)(t.s[1]); }
    setTimeout(() => { busy = false; }, 0);
  }
  addEventListener('popstate', e => {
    const i = e.state && e.state.i != null ? e.state.i : 0;
    at = i;
    apply(stack[i] || stack[0]);
  });
  function changed() {
    if (busy) return;
    const cur = snap(), top = stack[at];
    if (same(cur, top)) return;
    if (at > 0 && same(cur, stack[at - 1])) { busy = true; history.back(); setTimeout(() => { busy = false; }, 50); return; }
    stack.length = at + 1; stack.push(cur); at++;
    history.pushState({ i: at }, '');
  }
  const mo = new MutationObserver(changed);
  mo.observe(sheet, { attributes: true, attributeFilter: ['hidden'] });
  mo.observe(document.body, { attributes: true, attributeFilter: ['class'] });
  const _r = render;
  render = function () { _r(); changed(); };
})();
