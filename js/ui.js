/* Đồ Khô Bách Khoa: hiệu ứng kiểu DurgerKing, Telegram Mini App, màn đơn hàng */
window.tg = null;
const desk = () => matchMedia('(min-width:1024px)').matches;
const body = document.body;

/* Rung nhẹ (chỉ trong Telegram) */
function haptic(k) {
  const h = tg && tg.isVersionAtLeast && tg.isVersionAtLeast('6.1') && tg.HapticFeedback;
  if (!h) return;
  if (k === 'ok') h.notificationOccurred('success');
  else if (k === 'warn') h.notificationOccurred('warning');
  else if (k === 'sel') h.selectionChanged();
  else h.impactOccurred(k || 'light');
}

/* Kiểu DurgerKing: chính hình món nảy lên mềm khi thêm, co nhẹ khi bớt; số giữa nút − + bật nhẹ */
const still = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
function animateItem(el, q, add) {
  const c = el.querySelector('.num'), ico = el.querySelector('.pic .ico');
  if (c && q) { c.classList.remove('pop'); void c.offsetWidth; c.classList.add('pop'); }
  if (!ico || !ico.animate || still()) return;
  ico.animate(add ? [
    { transform: 'scale(1)' },
    { transform: 'translateY(-7%) scale(1.3)', offset: .3 },
    { transform: 'translateY(0) scale(.92)', offset: .58 },
    { transform: 'scale(1.04)', offset: .8 },
    { transform: 'scale(1)' }
  ] : [{ transform: 'scale(1)' }, { transform: 'scale(.86)', offset: .4 }, { transform: 'scale(1)' }],
  { duration: add ? 560 : 300, easing: 'cubic-bezier(.33,.9,.4,1)' });
}

function toast(t) {
  const el = document.getElementById('toast');
  el.textContent = t; el.classList.add('show');
  clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove('show'), 1800);
}

/* Nút chính dưới đáy: "XEM ĐƠN" ở màn chọn, "GỬI ĐƠN" ở màn đơn */
function updateBar() {
  const n = cartCount(), sum = fmt(cartTotal()), ord = body.classList.contains('ordering') || desk();
  const text = ord ? 'GỬI ĐƠN · ' + sum : 'XEM ĐƠN · ' + n + ' món · ' + sum;
  const show = n > 0 && !desk();
  if (tg) {
    const m = tg.MainButton;
    if (n > 0) { m.setText(text); m.show(); } else m.hide();
    return;
  }
  const b = document.getElementById('mainbtn');
  b.textContent = text;
  b.classList.toggle('show', show && !body.classList.contains('ordering'));
}

function openOrder() {
  if (desk() || !cartCount()) return;
  body.classList.add('ordering'); scrollTo(0, 0);
  const r = document.getElementById('rows'); r.classList.add('intro'); setTimeout(() => r.classList.remove('intro'), 700);
  if (tg && tg.BackButton) tg.BackButton.show();
  haptic('medium'); updateBar();
}
function closeOrder() {
  body.classList.remove('ordering');
  if (tg && tg.BackButton) tg.BackButton.hide();
  updateBar();
}
function onMain() {
  if (body.classList.contains('ordering') || desk()) {
    if (tg) tg.MainButton.showProgress();
    sendOrder();
    setTimeout(() => tg && tg.MainButton.hideProgress(), 900);
  } else openOrder();
}

/* Gọi khi file telegram-web-app.js tải xong. Ngoài Telegram thì không làm gì. */
function initTg() {
  const T = window.Telegram && Telegram.WebApp;
  if (!T || !(T.initData || window.inTgApp) || window.tg) return;
  window.tg = T;
  body.classList.add('in-tg');
  T.ready(); T.expand();
  const v = x => T.isVersionAtLeast && T.isVersionAtLeast(x);
  T.MainButton.setParams({ color: '#3f9b45', text_color: '#ffffff' });
  T.MainButton.onClick(onMain);
  if (v('6.1') && T.BackButton) T.BackButton.onClick(closeOrder);
  updateBar();
}

function bindUi() {
  document.getElementById('mainbtn').addEventListener('click', onMain);
  document.getElementById('backBtn').addEventListener('click', closeOrder);
  addEventListener('keydown', e => { if (e.key === 'Escape') { document.getElementById('sheet').hidden = true; closeOrder(); } });
  matchMedia('(min-width:1024px)').addEventListener('change', () => { closeOrder(); });
}

boot();
bindUi();
updateBar();
if (window.Telegram) initTg();
