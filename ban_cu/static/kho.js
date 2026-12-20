/* Cầu nối để bản cũ (lượt 1) chạy chung link với bản mới. app.js và server.py của bản cũ giữ nguyên cách xử lý.
   Dữ liệu nằm trong trình duyệt của từng người: gửi kèm mỗi yêu cầu, máy chủ xử lý bằng mã bản cũ rồi trả lại, không lưu gì.
   Vai đăng nhập giữ theo từng thẻ, nên mở hai thẻ là dùng được hai vai. */
(() => {
  const KHO = 'cu-kho', SID = 'cu-sid', goc = window.fetch.bind(window), tam = {};
  const doc = (k, s) => { try { return s.getItem(k); } catch (e) { return tam[k] || null; } };
  const ghi = (k, v, s) => { tam[k] = v; try { if (v === null) s.removeItem(k); else s.setItem(k, v); } catch (e) { /* trình duyệt chặn lưu thì giữ trong trang */ } };
  let hang = Promise.resolve();
  const lanLuot = f => navigator.locks ? navigator.locks.request('cu-kho', f) : (hang = hang.then(f, f));

  async function goi(path, opt) {
    for (let lan = 0; ; lan++) {
      const kho = doc(KHO, localStorage);
      const res = await goc('/ban-cu/goi', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ method: opt.method || 'GET', path, body: opt.body || '', sid: doc(SID, sessionStorage) || '', kho: kho ? JSON.parse(kho) : null }) });
      const d = await res.json();
      if (d.hong && lan === 0) { ghi(KHO, null, localStorage); continue; }      /* dữ liệu trong máy bị hỏng: làm lại từ mẫu */
      if (!res.ok) return new Response(JSON.stringify(d), { status: res.status });
      if (d.kho) ghi(KHO, JSON.stringify(d.kho), localStorage);
      if (d.sid !== undefined) ghi(SID, d.sid || null, sessionStorage);
      return new Response(JSON.stringify(d.body), { status: d.status, headers: { 'Content-Type': 'application/json' } });
    }
  }
  window.fetch = (path, opt) => typeof path === 'string' && path.startsWith('/api/') ? lanLuot(() => goi(path, opt || {})) : goc(path, opt);

  const bar = document.createElement('div');
  bar.id = 'cu-bar';
  bar.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;justify-content:center;padding:8px 14px;background:#7a3b00;color:#fff;font-size:14px;line-height:1.4';
  bar.innerHTML = '<b>BẢN CŨ (lượt 1)</b><span>Giữ lại để đối chiếu lỗi. Dữ liệu giả lập, chỉ nằm trên máy bạn.</span>'
    + '<button type="button" style="font:inherit;font-weight:600;padding:4px 12px;border-radius:6px;border:0;background:#fff;color:#7a3b00;cursor:pointer">Làm lại từ đầu</button>'
    + '<a href="/" style="color:#fff;text-decoration:underline">Mở bản mới</a>';
  bar.querySelector('button').addEventListener('click', () => lanLuot(async () => {
    ghi(KHO, null, localStorage); ghi(SID, null, sessionStorage); location.href = '/ban-cu';
  }));
  document.body.prepend(bar);
})();