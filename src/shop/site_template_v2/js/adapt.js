/* Chuyển products.json (catalog.js) của shop sang SITE / PRODUCTS cho giao diện mới. Không đổi dữ liệu gốc. */
(function () {
  const ORDER = ['Quà tặng', 'Gạo, bún, miến, mì, phở', 'Bột & nguyên liệu làm bánh', 'Gia vị, nước mắm, nước chấm',
    'Rau, củ, nấm & thực phẩm tươi', 'Đậu, hạt, vừng, lạc', 'Cà phê, trà, đồ uống', 'Bánh kẹo & đồ ăn vặt', 'Đồ gia dụng & khác'];
  const FALLBACK = 'Khác', FACTOR = 0.98;
  const data = window.CATALOG || { items: [] };
  const TOP = new Set((new URLSearchParams(location.search).get('top') || '').split(',').filter(Boolean)); /* mặt hàng bot ghi nhận khách hay mua */
  const isFood = i => !!i.sale_until;
  const dl = i => i.deadline || (i.sale_until + 'T23:59:59');
  const expired = i => Date.now() >= Date.parse(dl(i));
  const canOrder = i => i.in_stock !== false && !expired(i) && i.remaining !== 0;
  const byPrice = (a, b) => a.price - b.price || a.code.localeCompare(b.code);

  function product(i) {
    const p = { id: i.code, name: i.name, group: i.category || FALLBACK, price: i.price, img: i.thumb || i.image || '', imgFull: i.image || '' };
    if (i.unit) p.unit = i.unit;
    if (i.in_stock === false) p.out = true;
    if (i.description) p.desc = i.description;
    if (i.images && i.images.length > 1) p.gallery = i.images;
    if (TOP.has(i.code)) p.top = true;
    if (i.bulk_qty > 1) p.bulk = { qty: i.bulk_qty, price: i.bulk_price || Math.round(i.price * i.bulk_qty * FACTOR) };
    return p;
  }

  /* Tên thật: ô "subtitle" của món. Tên trong tin đơn: giữ tên cũ nếu đã là tên thật, không thì tên thật + cỡ. */
  function dish(sizes) {
    const lead = sizes[0], many = sizes.length > 1, real = lead.subtitle || '';
    const open = sizes.filter(canOrder), shown = open.length ? open : sizes;
    const poet = lead.group || lead.name;
    const orderName = s => (real && s.name.indexOf(real) !== 0)
      ? real + (many && s.option ? ' - ' + s.option : '') : s.name;
    const d = { id: lead.code, name: poet, realName: real && real !== poet ? real : '', unit: lead.unit,
      open: open.length > 0, img: lead.thumb || lead.image || '', imgFull: lead.image || '' };
    const near = (open[0] ? open : sizes).map(s => dl(s)).sort((a, b) => Date.parse(a) - Date.parse(b))[0];
    d.deadline = near;
    const lim = open.filter(s => Number.isFinite(s.remaining));
    if (lim.length) d.slotsLeft = lim.reduce((a, s) => a + s.remaining, 0);
    const first = k => (sizes.find(s => s[k]) || {})[k];
    const pic = sizes.find(s => s.image) || lead, st = open[0] || lead;
    d.img = pic.thumb || pic.image || ''; d.imgFull = pic.image || '';
    if (pic.images && pic.images.length > 1) d.gallery = pic.images;
    if (first('description')) d.desc = first('description');
    if (first('ingredients')) d.ingredients = first('ingredients');
    if (first('name_origin')) d.origin = first('name_origin');
    if (first('kitchen')) d.kitchen = first('kitchen');
    const rt = sizes.map(s => s.rating).find(r => r && r.count > 0), cm = sizes.map(s => s.comments).find(c => c && c.length);
    if (rt) d.rating = rt;
    if (cm) d.comments = cm;
    d.saleUntil = st.sale_until; d.clock = dl(st).slice(11, 16) === '23:59' ? '' : dl(st).slice(11, 16);
    if (sizes.some(s => TOP.has(s.code))) d.top = true;
    if (many) d.options = shown.map(s => ({ name: s.option || s.name, price: s.price, code: s.code,
      desc: s.description && s.description !== d.desc ? s.description : '',
      orderName: orderName(s), slots: Number.isFinite(s.remaining) ? s.remaining : null }));
    else { d.price = lead.price; d.orderName = orderName(lead); if (Number.isFinite(lead.remaining)) d.slots = lead.remaining; }
    return d;
  }

  window.adaptCatalog = function (cat) {
    const items = (cat.items || []).slice().sort((a, b) => a.name.localeCompare(b.name, 'vi'));
    const food = items.filter(isFood), seen = new Set(), dishes = [];
    for (const i of food) {
      const key = i.group || '#' + i.code;
      if (seen.has(key)) continue;
      seen.add(key);
      dishes.push(dish(i.group ? food.filter(x => x.group === i.group).sort(byPrice) : [i]));
    }
    const k = d => Date.parse(d.deadline);
    dishes.sort((a, b) => (a.open !== b.open) ? (a.open ? -1 : 1) : a.open ? k(a) - k(b) : k(b) - k(a));
    const products = items.filter(i => !isFood(i)).map(product);
    const names = [...new Set(products.map(p => p.group))];
    names.sort((a, b) => (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99));
    const u = cat.updated_at ? new Date(cat.updated_at).toLocaleString('vi-VN') : '';
    return { products, site: { name: 'Đồ Khô Bách Khoa', tagline: 'Chuẩn vị Việt, trọn tình Saint', updated: u, bot: 'BachHoa705_bot',
      contact: 'https://t.me/friendzonerisme', dishes, groups: names.map(n => ({ id: n, name: n })),
      community: cat.community, lastOrder: new URLSearchParams(location.search).get('last') || '', stockUrl: cat.stock_url || '' } };
  };
  const r = window.adaptCatalog(data);
  window.SITE = r.site; window.PRODUCTS = r.products;
})();
