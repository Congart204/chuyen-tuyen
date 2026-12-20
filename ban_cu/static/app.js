'use strict';
/* Giao diện Cổng điều phối chuyển tuyến.
   Trình duyệt chỉ hiển thị và gửi yêu cầu. Mọi quy tắc (ai được xem, ai được làm gì) do máy chủ kiểm tra. */

let CFG = null;   // cấu hình chung từ máy chủ: danh sách cơ sở, chuyên khoa, ngưỡng
let S = null;     // trạng thái từ máy chủ, đã lọc theo quyền của người đang đăng nhập
const ui = { tab: 'sent', sel: null, mode: null, onlyBlocked: false, csvMsg: '', csvOpen: false, scroll: false, pw: false };
let busy = false;
let PENDING = [];  // chế độ demo: hồ sơ đang chờ người bệnh trả lời, để vào nhanh vai Người bệnh
const HOUR = 3600e3;
/* Máy chủ chạy chế độ demo (CFG.demo) thì có công tắc Demo trên giao diện.
   Tắt công tắc: giao diện y như bản thật, không còn gì của demo. Máy chủ chạy DEMO=0 thì không có công tắc. */
ui.demoView = (() => { try { return localStorage.getItem('cu-demo-view') !== '0'; } catch (e) { return true; } })();
const DEMO_ON = () => !!(CFG && CFG.demo && ui.demoView);

/* ---------- tiện ích ---------- */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const dtf = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
const fmt = ms => dtf.format(new Date(ms));
const fmtDate = s => { const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})$/); return m ? `${m[3]}/${m[2]}/${m[1]}` : esc(s || ''); };
const now = () => (S && S.now) || Date.now();
const simLocal = () => new Date(now() + 7 * HOUR).toISOString().slice(0, 16);   // giờ hệ thống theo giờ Việt Nam, dạng datetime-local
const FN = f => (CFG.FAC[f] || {}).name || f;
const SPN = c => CFG.SP[c] || '';
const R = id => (S && S.refs || []).find(r => r.id === id);
const val = id => { const e = document.getElementById(id); return e ? e.value.trim() : ''; };
const kind = { 'Nháp': 'mute', 'Chờ đồng ý': 'warn', 'Đã gửi': 'info', 'Đang xem xét': 'info', 'Cần bổ sung': 'warn', 'Được tiếp nhận': 'good', 'Từ chối tiếp nhận': 'bad', 'Hoàn tất': 'good', 'Người bệnh từ chối': 'bad', 'Đã đóng': 'mute', 'Đã hủy': 'mute' };
const pill = s => `<span class="pill p-${kind[s] || 'mute'}">${esc(s)}</span>`;
const labKind = { 'Đủ căn cứ': 'good', 'Cần xem lại': 'warn', 'Chưa đủ thông tin': 'mute' };
const capText = c => c === 'CO_THE' ? 'Còn khả năng' : c === 'HAN_CHE' ? 'Hạn chế' : 'Chưa cập nhật';
const capOf = (f, sp) => (S && S.cap || {})[f + '|' + sp] || null;
const whoName = w => CFG.FAC[w] ? CFG.FAC[w].name : w;

let toastTimer;
function toast(msg) {
  const k = /^Chặn|^Lỗi|^Chưa đăng nhập/.test(msg) ? 't-bad' : /^Cảnh báo/.test(msg) ? 't-warn' : 't-good';
  const el = $('#toast'); el.textContent = msg; el.className = 'toast ' + k; el.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.hidden = true; }, 5200);
}

/* ---------- gọi máy chủ ---------- */
async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, { method, credentials: 'same-origin', headers: method === 'POST' ? { 'Content-Type': 'application/json' } : {}, body: method === 'POST' ? JSON.stringify(body || {}) : undefined });
  } catch (e) { return { status: 0, ok: false, msg: 'Lỗi: không kết nối được máy chủ' }; }
  let data = {}; try { data = await res.json(); } catch (e) { /* phản hồi không phải JSON */ }
  return Object.assign({ status: res.status }, data);
}
async function refresh() {
  const d = await api('GET', '/api/state');
  S = d.status === 200 ? d : null;
  if (CFG && CFG.demo) { const p = await api('GET', '/api/demo/pending'); PENDING = p.refs || []; }
  if (S && ui.sel && S.me.kind === 'facility' && !R(ui.sel)) { ui.sel = null; if (ui.mode === 'edit') ui.mode = null; }
}
/* Gửi một thao tác, tải lại trạng thái, vẽ lại và báo kết quả */
async function act(promise, keep) {
  busy = true;
  try {
    const d = await promise;
    await refresh();
    render(keep);
    if (d && d.msg) toast(d.msg);
    return d;
  } finally { busy = false; }
}
const refOp = (op, body) => api('POST', `/api/refs/${encodeURIComponent(ui.sel)}/${op}`, body);

/* ---------- biểu tượng ---------- */
const ICONS = {
  send: '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
  bed: '<path d="M2 4v16"/><path d="M2 8h18a2 2 0 0 1 2 2v10"/><path d="M2 17h20"/><path d="M6 8v9"/>',
  chart: '<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
  alert: '<path d="M12 9v4M12 17h.01"/><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9 13h6M9 17h6"/>',
};
const ic = n => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;
const logo = () => `<div class="logo"><span class="mark"><svg viewBox="0 0 24 24" fill="none" stroke="#0b6b5a" stroke-width="3.2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></span>
  <div><b>Cổng chuyển tuyến</b><span>Điều phối liên bệnh viện</span></div></div>`;
const onPatientPage = () => location.pathname === '/ban-cu/nguoi-benh';

/* ---------- công tắc Demo: nút nhỏ ở góc dưới bên trái ----------
   Demo bật: giao diện y như bản thật, chỉ thêm việc tự điền khi bấm vào ô. Demo tắt: không tự điền. */
const demoSwitch = () => `<button class="switch fab${ui.demoView ? ' on' : ''}" data-act="demoview" role="switch" aria-checked="${ui.demoView}"
  title="${ui.demoView ? 'Đang tự điền khi bấm vào ô. Bấm để tắt' : 'Bấm để bật tự điền'} (phím tắt Ctrl+Shift+D)"><span class="knob"></span>Demo ${ui.demoView ? 'bật' : 'tắt'}</button>`;

/* ---------- trang đăng nhập của nhân viên ---------- */
function loginView() {
  if (onPatientPage()) return patientLogin();
  return `<div class="auth"><section class="auth-brand">${logo()}
    <h1>Điều phối chuyển tuyến giữa các bệnh viện</h1>
    <p class="lead">Gửi hồ sơ, xin đồng ý của người bệnh và theo dõi phản hồi của nơi nhận trên cùng một hệ thống.</p>
    <ul><li>${ic('send')}<div><b>Gửi hồ sơ có căn cứ</b><span>Kèm kết quả xét nghiệm, gợi ý nơi nhận theo năng lực đang có.</span></div></li>
      <li>${ic('shield')}<div><b>Người bệnh quyết định</b><span>Nơi nhận chỉ thấy hồ sơ sau khi người bệnh đồng ý bằng mã một lần.</span></div></li>
      <li>${ic('list')}<div><b>Mọi lượt truy cập đều được ghi</b><span>Nhật ký có chuỗi băm, sửa hay xóa một dòng là phát hiện được.</span></div></li></ul>
    <p class="foot">Đồ án MIS</p></section>
  <section class="auth-main">
    <div class="auth-card"><h2>Đăng nhập</h2><p>Dành cho nhân viên bệnh viện và quản trị hệ thống.</p>
      <form class="f" data-form="login">
        <label class="fl" for="l-user">Tên đăng nhập<input id="l-user" autocomplete="username" required></label>
        <label class="fl" for="l-pass">Mật khẩu<input id="l-pass" type="password" autocomplete="current-password" required></label>
        <button class="btn pri lg block" type="submit">Đăng nhập</button>
      </form></div>
    <p class="auth-alt">Bạn là người bệnh hoặc người nhà? <a href="/ban-cu/nguoi-benh" data-link>Xác nhận đồng ý chuyển tuyến →</a></p>
  </section></div>`;
}

/* ---------- trang người bệnh: mở bằng đường link bệnh viện gửi, dùng trên điện thoại ---------- */
function patientLogin() {
  const ref = new URLSearchParams(location.search).get('ma') || '';
  return `<div class="pt"><div class="pt-top">${logo()}<a href="/ban-cu" data-link>Nhân viên y tế</a></div>
    <div class="pt-card"><h2>Xác nhận đồng ý chuyển tuyến</h2>
      <p class="lead">Nhập mã hồ sơ và mã xác nhận 6 số mà bệnh viện đưa cho bạn hoặc gửi qua tin nhắn.</p>
      <form class="f" data-form="plogin">
        <label class="fl" for="p-ref">Mã hồ sơ<input id="p-ref" value="${esc(ref)}" placeholder="Ví dụ CT-002" autocomplete="off" autocapitalize="characters" required></label>
        <label class="fl" for="p-code">Mã xác nhận<input id="p-code" class="otp" inputmode="numeric" maxlength="6" autocomplete="one-time-code" required></label>
        <button class="btn pri lg block" type="submit">Xem yêu cầu</button>
      </form></div>
    <p class="pt-help">Mã chỉ dùng một lần, nhập sai nhiều lần sẽ bị khóa. Không đưa mã cho người khác. Mất mã thì hỏi lại bác sĩ đang điều trị.</p></div>`;
}
function patientView() {
  const r = S.ref, pending = r.state === 'Chờ đồng ý';
  return `<div class="pt"><div class="pt-top">${logo()}<button data-act="logout">Thoát</button></div>
    <div class="pt-card"><p class="sub">Hồ sơ ${esc(r.id)}</p>
      <h2>${pending ? 'Bệnh viện đề nghị chuyển bạn đến ' + FN(r.receiver) : 'Yêu cầu chuyển tuyến'}</h2>
      <dl class="kv"><div><dt>Người bệnh</dt><dd>${esc(r.ho_ten)}</dd></div><div><dt>Chuyên khoa</dt><dd>${SPN(r.chuyen_khoa) || '—'}</dd></div>
        <div><dt>Nơi đang điều trị</dt><dd>${FN(r.sender)}</dd></div><div><dt>Nơi đề nghị chuyển đến</dt><dd>${FN(r.receiver)}</dd></div>
        <div style="grid-column:1/-1"><dt>Lý do chuyển</dt><dd>${esc(r.ly_do) || '—'}</dd></div><div><dt>Kết quả xét nghiệm kèm theo</dt><dd>${r.labCount}</dd></div></dl>
      ${r.parent ? `<p class="note n-info">Nơi nhận đã đổi (hồ sơ trước ${esc(r.parent)} bị từ chối), nên cần hỏi lại ý kiến của bạn.</p>` : ''}
      <p class="sub" style="margin-top:14px">Nếu đồng ý, ${FN(r.receiver)} được xem thông tin và kết quả xét nghiệm trong hồ sơ để quyết định có tiếp nhận hay không. Nếu từ chối, hồ sơ không được gửi đi.</p>
      ${pending ? '<div class="ans"><button class="btn pri lg" data-act="yes">Đồng ý chia sẻ hồ sơ</button><button class="btn bad lg" data-act="no">Không đồng ý</button></div>'
        : `<div class="note ${r.consent === 'yes' ? 'n-good' : 'n-warn'}">Bạn đã ${r.consent === 'yes' ? 'đồng ý' : r.consent === 'no' ? 'từ chối' : 'trả lời'}. Trạng thái hiện tại: ${pill(r.state)}</div>`}</div>
    <p class="pt-help">Bạn có thể đóng trang này sau khi trả lời.</p></div>`;
}

/* ---------- khung chung: menu bên trái, thanh tiêu đề ---------- */
const navItem = (v, icon, label, count, hot) => `<button data-act="tab" data-v="${v}" aria-current="${ui.tab === v ? 'page' : 'false'}">${ic(icon)}<span>${label}</span>${count != null ? `<span class="count${hot ? ' hot' : ''}">${count}</span>` : ''}</button>`;
function shell(nav, title, subtitle, tools, body) {
  const me = S.me, isAdmin = me.kind === 'admin';
  const who = isAdmin ? 'Quản trị hệ thống' : FN(me.fac);
  const pwForm = ui.pw ? `<form class="panel f" data-form="pw" style="max-width:520px"><h2>Đổi mật khẩu</h2>
      <label class="fl" for="pw-old">Mật khẩu hiện tại<input id="pw-old" type="password" autocomplete="current-password" required></label>
      <label class="fl" for="pw-new">Mật khẩu mới (ít nhất 8 ký tự)<input id="pw-new" type="password" autocomplete="new-password" minlength="8" required></label>
      <div class="actions"><button class="btn pri" type="submit">Lưu mật khẩu</button><button class="btn" type="button" data-act="pwtoggle">Đóng</button></div></form>` : '';
  return `<div class="shell">
  <aside class="side">${logo()}<nav class="nav" aria-label="Chức năng">${nav}</nav>
    <div class="me"><div class="who"><span class="av">${esc(isAdmin ? 'QT' : me.fac)}</span><div><b>${esc(who)}</b><span>${isAdmin ? 'Không xem nội dung hồ sơ' : 'Tài khoản cơ sở y tế'}</span></div></div>
      <div class="links"><button data-act="pwtoggle">Đổi mật khẩu</button><button data-act="logout">Đăng xuất</button></div></div></aside>
  <div class="main"><header class="bar"><div><h1>${title}</h1><p>${subtitle}</p></div>
    <div class="tools">${tools}<span class="clock">Giờ hệ thống <b>${fmt(now())}</b></span></div></header>
    <div class="content">${pwForm}${guide()}${body}</div></div></div>`;
}
function guide() {
  const me = S.me;
  if (me.kind !== 'facility') return '';
  return `<details class="guide"><summary>Cách dùng</summary><ol>
    <li><b>Tạo hồ sơ</b>: bấm “Tạo hồ sơ”, nhập tay hoặc nhập từ tệp CSV. Mở hồ sơ vừa tạo để thêm kết quả xét nghiệm.</li>
    <li><b>Xin đồng ý</b>: bấm “Xin đồng ý của người bệnh”. Đưa mã hồ sơ và mã 6 số cho người bệnh để họ vào trang người bệnh trả lời.</li>
    <li><b>Cơ sở nhận</b> chỉ thấy hồ sơ sau khi người bệnh đồng ý. Họ bấm “Bắt đầu xem xét”, rồi tiếp nhận, yêu cầu bổ sung hoặc từ chối (phải có lý do).</li>
    <li><b>Bị từ chối</b>: cơ sở gửi chọn “Chuyển hướng” sang cơ sở khác, người bệnh cần đồng ý lại.</li>
    <li>Trang tự cập nhật mỗi 15 giây, nên thao tác ở máy khác sẽ hiện ra ở đây.</li></ol></details>`;
}

function rowItem(r) {
  const od = r.overdueH >= CFG.OVERDUE_H, d = r.data || {};
  const search = [r.id, d.ho_ten, FN(r.sender), FN(r.receiver), SPN(d.chuyen_khoa)].join(' ').toLowerCase();
  return `<button class="row" data-act="open" data-id="${esc(r.id)}" aria-current="${ui.sel === r.id}" ${r.purged ? 'disabled' : ''}
    data-search="${esc(search)}" data-name="${esc(d.ho_ten || r.id)}" data-state="${esc(r.purged ? 'Đã hết hạn lưu' : r.state)}">
    <span class="l1"><span class="id">${esc(r.id)}</span>${pill(r.purged ? 'Đã hết hạn lưu' : r.state)}</span>
    <span class="nm">${r.purged ? 'Nội dung đã bị xóa' : esc(d.ho_ten || '(chưa có họ tên)')}</span>
    <span class="meta">${FN(r.sender)} → ${FN(r.receiver)}${d.chuyen_khoa ? ' · ' + SPN(d.chuyen_khoa) : ''}</span>
    ${od ? `<span><span class="pill p-bad">Quá hạn phản hồi ${r.overdueH} giờ</span></span>` : ''}
    ${r.parent ? `<span class="sub">Chuyển hướng từ ${esc(r.parent)}</span>` : ''}</button>`;
}

/* ---------- cơ sở y tế ---------- */
function facilityView(f) {
  if (!['sent', 'inbox', 'cap'].includes(ui.tab)) ui.tab = 'sent';
  const sent = S.refs.filter(r => r.sender === f).reverse();
  const inbox = S.refs.filter(r => r.receiver === f).reverse();
  const tab = ui.tab;
  const todo = inbox.filter(r => ['Đã gửi', 'Đang xem xét'].includes(r.state)).length;
  const attn = sent.filter(r => ['Từ chối tiếp nhận', 'Cần bổ sung'].includes(r.state) || r.overdueH >= CFG.OVERDUE_H).length;
  const nav = `<span class="lbl">Chuyển tuyến</span>${navItem('sent', 'send', 'Hồ sơ đã gửi', sent.length, attn > 0)}${navItem('inbox', 'inbox', 'Hộp thư đến', inbox.length, todo > 0)}
    <span class="lbl">Cơ sở</span>${navItem('cap', 'bed', 'Năng lực tiếp nhận')}`;
  const tools = `<form class="lookup" data-form="lookup"><input id="lk" type="search" aria-label="Tra hồ sơ theo mã" placeholder="Tra mã hồ sơ, ví dụ CT-001" autocomplete="off" title="Mỗi lần mở hồ sơ đều được ghi nhật ký. Cơ sở không liên quan sẽ bị chặn."><button class="btn" type="submit">Mở</button></form>`;
  if (tab === 'cap') return shell(nav, 'Năng lực tiếp nhận', `Cập nhật để các cơ sở gửi biết ${FN(f)} còn nhận được chuyên khoa nào`, tools, capacityView(f));
  const list = tab === 'sent' ? sent : inbox;
  const head = tab === 'sent'
    ? `<div class="head"><div><h2>${sent.length} hồ sơ</h2>${attn ? `<p class="sub">${attn} hồ sơ cần chú ý</p>` : ''}</div><button class="btn pri sm" data-act="new">+ Tạo hồ sơ</button></div>`
    : `<div class="head"><div><h2>${inbox.length} hồ sơ</h2><p class="sub">${todo ? todo + ' hồ sơ đang chờ bạn phản hồi' : 'Không có hồ sơ nào đang chờ'}</p></div></div>`;
  const listHtml = `<div class="panel listp">${head}${list.length ? filterBar() : ''}<div class="list">${list.map(rowItem).join('')
    || `<p class="empty">${tab === 'sent' ? 'Chưa có hồ sơ nào do cơ sở này gửi.' : 'Chưa có hồ sơ nào được người bệnh đồng ý gửi đến cơ sở này.'}</p>`}
    <p class="empty" id="nofilter" hidden>Không có hồ sơ khớp bộ lọc.</p></div></div>`;
  let right;
  if (ui.mode === 'new') right = formPanel(f, null);
  else if (ui.mode === 'edit' && R(ui.sel)) right = formPanel(f, R(ui.sel));
  else if (ui.sel && R(ui.sel)) right = detail(f, R(ui.sel));
  else right = `<div class="panel blank">${ic('file')}<h2>Chọn một hồ sơ để xem</h2>
    <p>${tab === 'sent' ? 'Hoặc tạo hồ sơ chuyển tuyến mới: nhập tay hoặc nhập từ tệp CSV, sau đó thêm kết quả xét nghiệm và xin đồng ý của người bệnh.'
      : 'Hồ sơ chỉ xuất hiện ở đây sau khi người bệnh đồng ý. Mỗi lần mở hồ sơ đều được ghi vào nhật ký.'}</p>
    ${tab === 'sent' ? '<div class="actions"><button class="btn pri" data-act="new">Tạo hồ sơ mới</button><button class="btn" data-act="newcsv">Nhập từ tệp CSV</button></div>' : ''}</div>`;
  return shell(nav, tab === 'sent' ? 'Hồ sơ đã gửi' : 'Hộp thư đến',
    tab === 'sent' ? `Hồ sơ chuyển tuyến do ${FN(f)} tạo và gửi đi` : `Hồ sơ người bệnh đã đồng ý gửi đến ${FN(f)}`,
    tools, `<div class="cols">${listHtml}<div id="right">${right}</div></div>`);
}
function capacityView(f) {
  const mine = CFG.SUPPORT[f].length
    ? `<div class="caps">${CFG.SUPPORT[f].map(sp => `<div class="cap"><b>${SPN(sp)}</b>
        <label class="fl" for="cap-${sp}">Khả năng tiếp nhận hiện tại<select id="cap-${sp}" data-act="cap" data-sp="${sp}">${['CO_THE', 'HAN_CHE', ''].map(v => `<option value="${v}" ${(capOf(f, sp) || '') === v ? 'selected' : ''}>${capText(v || null)}</option>`).join('')}</select></label></div>`).join('')}</div>
       <p class="sub" style="margin-top:10px">Đổi là lưu ngay. Hệ thống chỉ gợi ý nơi nhận, bác sĩ vẫn là người quyết định.</p>`
    : `<p class="sub">${FN(f)} là cơ sở chuyên gửi, không khai báo năng lực tiếp nhận.</p>`;
  const facs = Object.keys(CFG.FAC).filter(x => CFG.SUPPORT[x].length);
  const capPill = c => `<span class="pill p-${c === 'CO_THE' ? 'good' : c === 'HAN_CHE' ? 'warn' : 'mute'}">${capText(c)}</span>`;
  const net = `<div class="scroll"><table><thead><tr><th>Cơ sở</th>${Object.keys(CFG.SP).map(sp => `<th>${SPN(sp)}</th>`).join('')}</tr></thead><tbody>
    ${facs.map(x => `<tr><td><b>${FN(x)}</b>${x === f ? ' <span class="sub">(cơ sở này)</span>' : ''}</td>${Object.keys(CFG.SP).map(sp => `<td>${CFG.SUPPORT[x].includes(sp) ? capPill(capOf(x, sp)) : '<span class="sub">Không có</span>'}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  return `<div class="panel"><div class="sec">Cơ sở của bạn</div>${mine}</div><div class="panel"><div class="sec">Toàn mạng lưới</div>${net}</div>`;
}
function recvOptions(sender, sp, sel, exclude) {
  const list = Object.keys(CFG.FAC).filter(x => x !== sender && x !== exclude && CFG.SUPPORT[x].length && (!sp || CFG.SUPPORT[x].includes(sp)));
  return list.map(x => `<option value="${x}" ${sel === x ? 'selected' : ''}>${FN(x)}${sp ? ' · ' + capText(capOf(x, sp)) : ''}</option>`).join('');
}
function suggest(sp, requested, sender) {
  if (!sp) return 'Chọn chuyên khoa để xem năng lực của các cơ sở.';
  if (!requested) return 'Cảnh báo: không có cơ sở nào nhận chuyên khoa này';
  if (!CFG.SUPPORT[requested].includes(sp)) return `Cảnh báo: ${FN(requested)} không có chuyên khoa này`;
  const cap = capOf(requested, sp);
  if (cap === 'CO_THE') return `Tiếp nhận được tại ${FN(requested)}`;
  if (cap === null) return `Cảnh báo: chưa đủ thông tin năng lực của ${FN(requested)}`;
  const others = Object.keys(CFG.FAC).filter(f => f !== requested && f !== sender && CFG.SUPPORT[f].includes(sp));
  const alts = others.filter(f => capOf(f, sp) === 'CO_THE').map(FN), unk = others.filter(f => capOf(f, sp) === null).map(FN);
  let out = alts.length ? 'Gợi ý thay thế: ' + alts.join(', ') : 'Không có cơ sở thay thế phù hợp';
  if (unk.length) out += '; chưa đủ thông tin: ' + unk.join(', ');
  return out;
}
function formPanel(f, r) {
  const d = r ? r.data : {}, edit = !!r;
  return `<div class="panel"><div class="panel-h"><div><h2>${edit ? 'Sửa hồ sơ ' + esc(r.id) : 'Tạo hồ sơ chuyển tuyến'}</h2>
    <p class="sub">${edit ? 'Sửa sau khi người bệnh đã đồng ý thì phải xin đồng ý lại.' : 'Bản nháp được phép để thiếu. Thiếu trường bắt buộc sẽ bị chặn lúc xin đồng ý.'}</p></div><button class="btn sm" data-act="cancel">Đóng</button></div>
  ${edit ? '' : `<details class="inner" style="margin:0 0 14px" ${ui.csvOpen ? 'open' : ''}><summary>Nhập từ tệp CSV</summary>
    <div style="display:grid;gap:8px;margin-top:10px">
      <p class="sub">Dán nội dung CSV hoặc chọn tệp. Tên cột được nhận diện linh hoạt (ho_ten, HoTen, ngaysinh, dd/mm/yyyy…). Lấy dòng dữ liệu đầu tiên; ngăn cách bằng dấu phẩy, chấm phẩy hoặc tab đều được.</p>
      <textarea id="csv-in" class="inp" rows="3" aria-label="Nội dung CSV" style="font-family:var(--mono);font-size:12px"></textarea>
      <div class="actions"><input type="file" id="csv-file" accept=".csv,text/csv" aria-label="Chọn tệp CSV"><button class="btn sm" type="button" data-act="csvsample">Chèn mẫu</button><button class="btn sm pri" type="button" data-act="csvfill">Điền vào biểu mẫu</button></div>
      <p id="csv-msg" class="sub" role="status">${esc(ui.csvMsg)}</p></div></details>`}
  <form class="f" data-form="${edit ? 'edit' : 'create'}">
    <div class="sec" style="margin:4px 0 0">Thông tin người bệnh</div>
    <div class="grid2">
      <label class="fl" for="f-ho_ten">Họ tên<input id="f-ho_ten" value="${esc(d.ho_ten)}" autocomplete="off"></label>
      <label class="fl" for="f-ngay_sinh">Ngày sinh<input id="f-ngay_sinh" type="date" value="${esc(d.ngay_sinh)}"></label>
      <label class="fl" for="f-gioi_tinh">Giới tính<select id="f-gioi_tinh"><option value="">—</option><option ${d.gioi_tinh === 'Nam' ? 'selected' : ''}>Nam</option><option ${d.gioi_tinh === 'Nữ' ? 'selected' : ''}>Nữ</option></select></label>
      <label class="fl" for="f-dinh_danh">Số định danh (9 đến 12 chữ số, tùy chọn)<input id="f-dinh_danh" value="${esc(d.dinh_danh)}" inputmode="numeric" autocomplete="off"></label>
    </div>
    <div class="sec" style="margin:8px 0 0">Chuyển đến</div>
    <div class="grid2">
      <label class="fl" for="f-chuyen_khoa">Chuyên khoa<select id="f-chuyen_khoa" data-act="spec"><option value="">—</option>${Object.keys(CFG.SP).map(c => `<option value="${c}" ${d.chuyen_khoa === c ? 'selected' : ''}>${SPN(c)}</option>`).join('')}</select></label>
      ${edit ? '' : `<label class="fl" for="f-receiver">Cơ sở nhận<select id="f-receiver" data-act="recv">${recvOptions(f, d.chuyen_khoa, '')}</select></label>`}
    </div>
    ${edit ? '' : '<p id="suggest" class="note n-info" style="margin:0"></p>'}
    <label class="fl" for="f-chan_doan">Chẩn đoán sơ bộ<input id="f-chan_doan" value="${esc(d.chan_doan)}" autocomplete="off"></label>
    <label class="fl" for="f-ly_do">Lý do chuyển<textarea id="f-ly_do">${esc(d.ly_do)}</textarea></label>
    <div class="actions"><button class="btn pri" type="submit">${edit ? 'Lưu thay đổi' : 'Tạo bản nháp'}</button><button class="btn" type="button" data-act="cancel">Hủy</button></div>
  </form></div>`;
}
function detail(f, r) {
  const d = r.data, isS = f === r.sender, isR = f === r.receiver, st = r.state, od = r.overdueH >= CFG.OVERDUE_H;
  const editable = isS && (st === 'Nháp' || st === 'Cần bổ sung');
  let btns = '';
  if (isS) {
    if (st === 'Nháp') btns += '<button class="btn pri" data-act="consent">Xin đồng ý của người bệnh</button>';
    if (st === 'Cần bổ sung') btns += `<button class="btn pri" data-act="resend">${r.reconsent ? 'Xin đồng ý lại và gửi' : 'Gửi lại sau khi bổ sung'}</button>`;
    if (editable) btns += '<button class="btn" data-act="edit">Sửa thông tin</button>';
    if (st === 'Được tiếp nhận') btns += '<button class="btn pri" data-act="finish">Hoàn tất chuyển tuyến</button>';
    if (st === 'Người bệnh từ chối') btns += '<button class="btn" data-act="close">Đóng hồ sơ</button>';
    if (st === 'Từ chối tiếp nhận') {
      const alt = recvOptions(f, d.chuyen_khoa, '', r.receiver);
      btns += (alt ? `<span class="field fl"><label for="rd">Chuyển hướng sang</label><select id="rd">${alt}</select></span><button class="btn pri" data-act="redirect">Chuyển hướng</button>`
        : '<span class="note n-warn" style="margin:0">Không còn cơ sở nào khác có chuyên khoa này để chuyển hướng.</span>') + '<button class="btn" data-act="close">Chỉ đóng hồ sơ</button>';
    }
    if (['Nháp', 'Chờ đồng ý', 'Đã gửi', 'Cần bổ sung'].includes(st)) btns += '<button class="btn bad" data-act="cancelref">Hủy hồ sơ</button>';
  }
  if (isR) {
    if (st === 'Đã gửi') btns += '<button class="btn pri" data-act="review">Bắt đầu xem xét</button>';
    if (st === 'Đang xem xét') btns += `<span class="field fl"><label for="why">Lý do từ chối hoặc nội dung cần bổ sung</label><input id="why" autocomplete="off"></span>
      <button class="btn pri" data-act="accept">Tiếp nhận</button><button class="btn" data-act="more">Yêu cầu bổ sung</button><button class="btn bad" data-act="reject">Từ chối</button>`;
  }
  const waitBox = st === 'Chờ đồng ý' && isS ? `<div class="note n-warn"><p><b>Đang chờ người bệnh trả lời.</b> Cơ sở nhận chưa nhìn thấy hồ sơ này.</p>
      <p style="margin-top:8px">Đưa cho người bệnh mã hồ sơ <b>${esc(r.id)}</b> và mã xác nhận <span class="code">${esc(r.code || '')}</span></p>
      <p class="sub" style="margin-top:6px">Người bệnh mở trang <b>/ban-cu/nguoi-benh?ma=${esc(r.id)}</b> trên điện thoại và nhập mã. Mã chỉ dùng một lần.${r.codeLocked ? ' <b>Mã đã bị khóa do nhập sai nhiều lần.</b>' : ''}</p>
      <div class="actions" style="margin-top:8px"><button class="btn sm" data-act="newcode">Cấp mã mới</button></div></div>` : '';
  const why = r.reason ? `<div class="note ${st === 'Từ chối tiếp nhận' ? 'n-bad' : 'n-warn'}"><b>${st === 'Từ chối tiếp nhận' ? 'Lý do từ chối' : 'Ghi chú của cơ sở nhận'}:</b> ${esc(r.reason)}</div>` : '';
  const recon = r.reconsent ? '<div class="note n-warn">Nội dung hồ sơ đã đổi sau khi người bệnh đồng ý, nên cần xin đồng ý lại trước khi gửi.</div>' : '';
  const labs = r.labs.map((l, i) => `<tr><td>${esc(l.ten)}</td><td>${esc(l.thoi_diem)}</td><td>${esc(l.don_vi)}</td><td>${esc(l.ket_qua)}</td>
      <td><span class="pill p-${labKind[l.check.label]}">${esc(l.check.label)}</span>${l.check.why.length ? `<div class="sub">${esc(l.check.why.join('; '))}</div>` : ''}</td>
      <td class="mono" title="${esc(l.hash)}">${esc(l.hash.slice(0, 12))}…</td></tr>`).join('');
  const labForm = editable ? `<details class="inner" open><summary>Thêm kết quả xét nghiệm</summary>
    <form class="f" data-form="lab" style="margin-top:10px"><div class="grid2">
      <label class="fl" for="lb-ten">Tên xét nghiệm<input id="lb-ten" autocomplete="off"></label>
      <label class="fl" for="lb-thoi_diem">Thời điểm thực hiện<input id="lb-thoi_diem" type="datetime-local" value="${simLocal()}" max="${simLocal()}"></label>
      <label class="fl" for="lb-don_vi">Đơn vị thực hiện<input id="lb-don_vi" list="dm" autocomplete="off"><datalist id="dm">${CFG.DIRECTORY.map(x => `<option value="${esc(x)}">`).join('')}</datalist></label>
      <label class="fl" for="lb-ket_qua">Kết quả<input id="lb-ket_qua" autocomplete="off"></label>
      <label class="fl" for="lb-ten_nb">Tên người bệnh trên phiếu<input id="lb-ten_nb" value="${esc(d.ho_ten)}" autocomplete="off"></label></div>
      <div class="actions"><button class="btn pri" type="submit">Lưu kết quả</button><span class="sub">Máy chủ tính mã băm SHA-256 lúc lưu và gắn nhãn căn cứ.</span></div></form></details>` : '';
  const hist = r.audit.map(a => `<tr><td class="mono">${fmt(a.t)}</td><td>${esc(whoName(a.who))}</td><td>${esc(a.action)}</td><td><span class="pill p-${a.ok ? 'good' : 'bad'}">${a.ok ? 'Cho phép' : 'Từ chối'}</span></td></tr>`).join('');
  const keep = ['Chờ đồng ý', 'Đã gửi', 'Đang xem xét', 'Cần bổ sung'].includes(st) ? 'Hồ sơ đang xử lý nên chưa bị xóa nội dung theo hạn lưu.'
    : `Nội dung được xóa sau ${r.keepDays} ngày kể từ lần đổi trạng thái cuối (${r.leftDays > 0 ? 'còn ' + r.leftDays + ' ngày' : 'đã đến hạn xóa'}).`;
  return `<div class="panel"><div class="dhead"><div><p class="sub mono">${esc(r.id)}</p><h2>${esc(d.ho_ten || '(chưa có họ tên)')}</h2>
    <p class="sub">${FN(r.sender)} → ${FN(r.receiver)}${d.chuyen_khoa ? ' · ' + SPN(d.chuyen_khoa) : ''}${r.parent ? ' · chuyển hướng từ ' + esc(r.parent) : ''}</p></div>${pill(st)}</div>
    ${od ? `<div class="note n-bad">Quá hạn phản hồi ${r.overdueH} giờ (ngưỡng ${CFG.OVERDUE_H} giờ). Cảnh báo này hiện cho cả cơ sở gửi và cơ sở nhận.</div>` : ''}
    ${waitBox}${why}${recon}
    ${btns ? `<div class="actions" style="margin:14px 0 4px">${btns}</div>` : ''}
    <dl class="kv"><div><dt>Ngày sinh</dt><dd>${fmtDate(d.ngay_sinh) || '—'}</dd></div><div><dt>Giới tính</dt><dd>${esc(d.gioi_tinh) || '—'}</dd></div>
      <div><dt>Số định danh${isS ? '' : ' (che một phần)'}</dt><dd class="mono">${esc(d.dinh_danh) || '—'}</dd></div><div><dt>Chuyên khoa</dt><dd>${SPN(d.chuyen_khoa) || '—'}</dd></div>
      <div><dt>Chẩn đoán sơ bộ</dt><dd>${esc(d.chan_doan) || '—'}</dd></div><div><dt>Lý do chuyển</dt><dd>${esc(d.ly_do) || '—'}</dd></div></dl>
    <div class="hr"></div><div class="sec">Tiến trình</div>
    <div class="timeline">${r.history.map((h, i) => (i ? '<span>›</span>' : '') + pill(h)).join('')}</div>
    <p class="sub" style="margin-top:8px">${keep}</p>
    <div class="hr"></div><div class="sec">Kết quả xét nghiệm (${r.labs.length})</div>
    ${r.labs.length ? `<div class="scroll"><table><thead><tr><th>Xét nghiệm</th><th>Thời điểm</th><th>Đơn vị</th><th>Kết quả</th><th>Nhãn căn cứ</th><th>Mã băm</th></tr></thead><tbody>${labs}</tbody></table></div>
      <p class="sub" style="margin-top:8px">Nhãn chỉ là gợi ý. Mã băm cho biết dữ liệu không đổi kể từ lúc lưu, không chứng minh ai tạo ra kết quả.</p>` : '<p class="sub">Chưa đính kèm kết quả xét nghiệm.</p>'}
    ${labForm}
    <details class="inner"><summary>Nhật ký của hồ sơ này (${r.audit.length})</summary>
      <div class="scroll" style="margin-top:8px"><table><thead><tr><th>Thời điểm</th><th>Ai</th><th>Hành động</th><th>Kết quả</th></tr></thead><tbody>${hist}</tbody></table></div></details></div>`;
}

/* ---------- quản trị ---------- */
function adminView() {
  if (!['stats', 'audit'].includes(ui.tab)) ui.tab = 'stats';
  const s = S.stats;
  const nav = `<span class="lbl">Giám sát</span>${navItem('stats', 'chart', 'Tổng quan')}${navItem('audit', 'list', 'Nhật ký truy cập', s.blocked, s.blocked > 0)}`;
  const tools = '';
  const chain = S.chain.ok ? `<div class="chain ok">${ic('shield')}<span>Chuỗi băm nhật ký toàn vẹn: chưa dòng nào bị sửa hay xóa.</span></div>`
    : `<div class="chain bad">${ic('alert')}<span>Nhật ký bị can thiệp: chuỗi băm hỏng từ dòng số ${S.chain.badSeq}.</span></div>`;
  if (ui.tab === 'stats') {
    const body = `<div class="stats">
      <div class="stat"><b>${s.total}</b><span>Tổng hồ sơ</span></div><div class="stat${s.waiting ? ' warn' : ''}"><b>${s.waiting}</b><span>Chưa có phản hồi cuối cùng</span></div>
      <div class="stat${s.overdue ? ' bad' : ''}"><b>${s.overdue}</b><span>Quá hạn ${CFG.OVERDUE_H} giờ</span></div><div class="stat"><b>${s.avgResponseH === null ? '—' : s.avgResponseH + ' giờ'}</b><span>Thời gian phản hồi trung bình</span></div>
      <div class="stat"><b>${s.redirects}</b><span>Lượt chuyển hướng</span></div><div class="stat${s.blocked ? ' bad' : ''}"><b>${s.blocked}</b><span>Lượt truy cập bị chặn</span></div></div>
      ${chain}
      <div class="panel"><div class="panel-h"><div><h2>Lưu trữ và xóa dữ liệu</h2>
        <p class="sub">Thời hạn lưu: ${CFG.KEEP_ACCEPTED} ngày cho hồ sơ được tiếp nhận hoặc hoàn tất, ${CFG.KEEP_OTHER} ngày cho hồ sơ còn lại. Hồ sơ đang xử lý chưa bị xóa. Máy chủ tự chạy xóa mỗi 10 phút; nhật ký được giữ nguyên.</p></div>
        <div class="actions"><button class="btn" data-act="purge">Chạy xóa hết hạn</button>${DEMO_ON() ? '<button class="btn bad" data-act="reset">Đặt lại dữ liệu mẫu</button>' : ''}</div></div>
        <p class="sub">Quản trị chỉ thấy số liệu và nhật ký, không xem được nội dung hồ sơ của người bệnh.</p></div>`;
    return shell(nav, 'Tổng quan', 'Số liệu vận hành của toàn mạng lưới chuyển tuyến', tools, body);
  }
  const rows = S.audit.filter(a => !ui.onlyBlocked || !a.ok);
  const body = `${chain}<div class="panel listp"><div class="filters" style="padding-top:14px">
    <input id="qa" type="search" class="filter-a" placeholder="Lọc: bệnh viện, hành động, mã hồ sơ" autocomplete="off" aria-label="Lọc nhật ký" value="${esc(ui.qa || '')}">
    <label class="sub" style="display:inline-flex;gap:6px;align-items:center"><input type="checkbox" id="onlyb" data-act="onlyb" ${ui.onlyBlocked ? 'checked' : ''}> Chỉ lượt bị chặn</label></div>
    <div class="scroll"><table><thead><tr><th>#</th><th>Thời điểm</th><th>Ai</th><th>Hành động</th><th>Hồ sơ</th><th>Kết quả</th></tr></thead><tbody>
    ${rows.map(a => `<tr data-search="${esc([whoName(a.who), a.action, a.ref].join(' ').toLowerCase())}"><td class="mono">${a.seq}</td><td class="mono">${fmt(a.t)}</td><td>${esc(whoName(a.who))}</td><td>${esc(a.action)}</td><td class="mono">${esc(a.ref)}</td><td><span class="pill p-${a.ok ? 'good' : 'bad'}">${a.ok ? 'Cho phép' : 'Từ chối'}</span></td></tr>`).join('')}</tbody></table></div>
    <p class="empty" id="nofilter-a" hidden>Không có dòng nhật ký khớp bộ lọc.</p></div>`;
  return shell(nav, 'Nhật ký truy cập', 'Mọi lượt mở và thao tác trên hồ sơ, gồm cả lượt bị chặn. Hiển thị 300 dòng gần nhất.', tools, body);
}

/* ---------- vẽ trang ---------- */
function render(keep) {
  if (!CFG) return;
  const keepFocus = document.activeElement && document.activeElement.id;
  /* keep = true (tự cập nhật, tua giờ): giữ lại chữ đang gõ dở thay vì xóa mất */
  const snap = keep ? [...document.querySelectorAll('#app input[id],#app textarea[id],#app select[id]')].filter(e => e.type !== 'file' && e.type !== 'checkbox' && e.type !== 'password').map(e => [e.id, e.value]) : [];
  /* đường dẫn đi theo vai: người bệnh ở /ban-cu/nguoi-benh, nhân viên ở / */
  if (S) { const want = S.me.kind === 'patient' ? '/ban-cu/nguoi-benh' : '/ban-cu'; if (location.pathname !== want) history.replaceState(null, '', want); }
  let html;
  if (!S) html = loginView();
  else if (S.me.kind === 'facility') html = facilityView(S.me.fac);
  else if (S.me.kind === 'patient') html = patientView();
  else html = adminView();
  /* Demo đang tắt: chỉ còn một nút nhỏ ở góc để bật lại (máy chủ chạy DEMO=0 thì không có nút này) */
  if (CFG.demo) html += demoSwitch();   // máy chủ chạy DEMO=0 thì không có nút này
  $('#app').innerHTML = html;
  snap.forEach(([id, v]) => { const e = document.getElementById(id); if (e && e.value !== v) e.value = v; });
  if (ui.mode === 'new') refreshSuggest();
  applyFilters();
  if (ui.scroll) { ui.scroll = false; if (window.innerWidth <= 1100) { const el = $('#right'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }
  if (keepFocus && keepFocus !== 'lk') { const el = document.getElementById(keepFocus); if (el && (el.tagName === 'SELECT' || keep)) el.focus(); }
}
function refreshSuggest() {
  const sp = $('#f-chuyen_khoa'), rc = $('#f-receiver'), box = $('#suggest'); if (!sp || !rc || !box) return;
  const cur = rc.value; rc.innerHTML = recvOptions(S.me.fac, sp.value, cur);
  if (!rc.value && rc.options.length) rc.value = rc.options[0].value;
  const msg = suggest(sp.value, rc.value, S.me.fac);
  box.textContent = msg; box.className = 'note ' + (/^Cảnh báo|^Gợi ý|^Không có/.test(msg) ? 'n-warn' : /^Tiếp nhận được/.test(msg) ? 'n-good' : 'n-info');
}
const formData = () => ({ ho_ten: val('f-ho_ten'), ngay_sinh: val('f-ngay_sinh'), gioi_tinh: val('f-gioi_tinh'), dinh_danh: val('f-dinh_danh'), chuyen_khoa: val('f-chuyen_khoa'), chan_doan: val('f-chan_doan'), ly_do: val('f-ly_do') });

async function openRef(id) {
  busy = true;
  try {
    const d = await api('GET', '/api/refs/' + encodeURIComponent(id));
    if (d.status !== 200) { ui.sel = null; ui.mode = null; toast(d.msg || 'Lỗi: không mở được hồ sơ'); await refresh(); render(); return; }
    await refresh();
    ui.sel = d.id; ui.mode = null; ui.scroll = true;
    if (!R(d.id)) { ui.sel = null; toast('Chặn: không có quyền với hồ sơ này'); }
    render();
  } finally { busy = false; }
}

/* ---------- sự kiện ---------- */
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b || busy || b.tagName === 'SELECT' || (b.tagName === 'INPUT' && b.type !== 'checkbox')) return;
  const a = b.dataset.act;
  switch (a) {
    case 'logout': return act(api('POST', '/api/logout')).then(() => { Object.assign(ui, { tab: 'sent', sel: null, mode: null, pw: false }); render(); });
    case 'pwtoggle': ui.pw = !ui.pw; return render(true);
    case 'tab': ui.tab = b.dataset.v; ui.sel = null; ui.mode = null; return render();
    case 'demoview': return toggleDemo();
    case 'new': ui.sample = (ui.sample ?? -1) + 1; ui.mode = 'new'; ui.sel = null; ui.csvMsg = ''; ui.csvOpen = false; ui.scroll = true; return render();
    case 'newcsv': ui.sample = (ui.sample ?? -1) + 1; ui.mode = 'new'; ui.sel = null; ui.csvMsg = ''; ui.csvOpen = true; ui.scroll = true; return render();
    case 'edit': ui.mode = 'edit'; ui.scroll = true; return render();
    case 'cancel': ui.mode = null; ui.csvOpen = false; return render();
    case 'open': return openRef(b.dataset.id);
    case 'consent': return act(refOp('consent'));
    case 'resend': return act(refOp('resend'));
    case 'cancelref': if (!confirm('Hủy hồ sơ này? Không hoàn tác được.')) return; return act(refOp('cancel'));
    case 'finish': return act(refOp('finish'));
    case 'close': return act(refOp('close'));
    case 'newcode': return act(refOp('newcode'));
    case 'redirect': return act(refOp('redirect', { newFac: val('rd') })).then(d => { if (d && d.ok && d.id) { ui.sel = d.id; render(); } });
    case 'review': return act(refOp('review'));
    case 'accept': return act(refOp('accept'));
    case 'more': return act(refOp('more', { reason: val('why') }));
    case 'reject': return act(refOp('reject', { reason: val('why') }));
    case 'tamper': return act(refOp('tamper', { i: +b.dataset.i }));
    case 'yes': return act(api('POST', '/api/patient/answer', { yes: true }));
    case 'no': if (!confirm('Từ chối chia sẻ hồ sơ? Hồ sơ sẽ không được gửi đi.')) return; return act(api('POST', '/api/patient/answer', { yes: false }));
    case 'tick': return act(api('POST', '/api/admin/tick', { hours: +b.dataset.h }), true);
    case 'purge': return act(api('POST', '/api/admin/purge'));
    case 'reset': if (!confirm('Xóa toàn bộ dữ liệu và nhật ký, nạp lại dữ liệu mẫu?')) return; return act(api('POST', '/api/admin/reset')).then(() => { ui.sel = null; render(); });
    case 'onlyb': ui.onlyBlocked = b.checked; return render();
    case 'csvsample': { const t = $('#csv-in'); if (t) t.value = 'HoTen,NgaySinh,GioiTinh,ChuyenKhoa,LyDo\nĐặng Thị M,02/02/1958,2,Tim mạch,Khó thở khi gắng sức'; return; }
    case 'csvfill': return csvFill($('#csv-in').value);
  }
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t.id === 'csv-file' && t.files[0]) { const fr = new FileReader(); fr.onload = () => { $('#csv-in').value = fr.result; csvFill(fr.result); }; fr.readAsText(t.files[0]); return; }
  if (t.dataset.act === 'spec' || t.dataset.act === 'recv') refreshSuggest();
  if (t.id === 'fs') { ui.fs = t.value; applyFilters(); }
  if (t.dataset.act === 'cap' && !busy) act(api('POST', '/api/caps', { sp: t.dataset.sp, val: t.value }));
});
document.addEventListener('submit', async e => {
  e.preventDefault();
  if (busy) return;
  const k = e.target.dataset.form;
  if (k === 'login' || k === 'plogin') {
    busy = true;
    try {
      const u = val('l-user').toLowerCase(), pw = k === 'login' ? document.getElementById('l-pass').value : '';
      const d = k === 'login'
        ? (DEMO_ON() && pw === DEMO_PW && DEMO_USERS[u] ? await api('POST', '/api/demo/login', { as: DEMO_USERS[u] }) : await api('POST', '/api/login', { username: u, password: pw }))
        : await api('POST', '/api/patient/login', { ref: val('p-ref'), code: val('p-code') });
      if (!d.ok) return toast(d.msg || 'Lỗi: không đăng nhập được');
      if (k === 'login' && DEMO_FLOW.includes(u)) try { localStorage.setItem('cu-demo-next', String((DEMO_FLOW.indexOf(u) + 1) % DEMO_FLOW.length)); } catch (err) { /* bỏ qua */ }
      Object.assign(ui, { tab: 'sent', sel: null, mode: null, pw: false, q: '', fs: '', qa: '' });
      await refresh(); render(); toast(d.msg);
    } finally { busy = false; }
    return;
  }
  if (k === 'pw') return act(api('POST', '/api/password', { old: document.getElementById('pw-old').value, new: document.getElementById('pw-new').value })).then(d => { if (d && d.ok) { ui.pw = false; render(); } });
  if (k === 'lookup') { const id = val('lk').toUpperCase(); if (id) openRef(id); return; }
  if (k === 'create') {
    const rc = val('f-receiver'); if (!rc) return toast('Chặn: chưa chọn cơ sở nhận');
    busy = true;
    try {
      const d = await api('POST', '/api/refs', { receiver: rc, data: formData() });
      if (d.ok) Object.assign(ui, { sel: d.id, mode: null, tab: 'sent', csvOpen: false, scroll: true });
      await refresh(); render(!d.ok); toast(d.msg);
    } finally { busy = false; }
    return;
  }
  if (k === 'edit') return act(refOp('edit', { data: formData() }), true).then(d => { if (d && d.ok) { ui.mode = null; render(); } });
  if (k === 'lab') {
    const lab = { ten: val('lb-ten'), thoi_diem: val('lb-thoi_diem').replace('T', ' '), don_vi: val('lb-don_vi'), ket_qua: val('lb-ket_qua'), ten_nb: val('lb-ten_nb') };
    return act(refOp('lab', { lab }));
  }
});

/* ---------- đọc CSV ở trình duyệt, máy chủ vẫn kiểm tra lại ---------- */
const ALIAS = { hoten: 'ho_ten', tenbn: 'ho_ten', name: 'ho_ten', ngaysinh: 'ngay_sinh', dob: 'ngay_sinh', gioitinh: 'gioi_tinh', sex: 'gioi_tinh',
  chandoan: 'chan_doan', chuyenkhoa: 'chuyen_khoa', lydo: 'ly_do', dinhdanh: 'dinh_danh', cccd: 'dinh_danh' };
const nk = k => String(k).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/đ/g, 'd').replace(/[^a-z0-9]/g, '');
function chk(y, mo, d) { const t = new Date(Date.UTC(y, mo - 1, d)); return (t.getUTCFullYear() === y && t.getUTCMonth() === mo - 1 && t.getUTCDate() === d) ? `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}` : null; }
function toDate(v) {
  v = String(v).trim(); let m;
  if ((m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/))) return chk(+m[3], +m[2], +m[1]);
  if ((m = v.match(/^(\d{4})-(\d{2})-(\d{2})$/))) return chk(+m[1], +m[2], +m[3]);
  if ((m = v.match(/^(\d{4})(\d{2})(\d{2})$/))) return chk(+m[1], +m[2], +m[3]);
  return null;
}
function normalizeRow(row) {
  const out = {};
  for (const [k, v] of Object.entries(row)) { const c = ALIAS[nk(k)]; if (c) out[c] = String(v).trim(); }
  if (!out.ho_ten) return { error: 'Lỗi: thiếu cột bắt buộc: họ tên' };
  if (out.ngay_sinh) { const d = toDate(out.ngay_sinh); if (d === null) return { error: `Lỗi dòng: ngày sinh không hợp lệ (${out.ngay_sinh})` }; out.ngay_sinh = d; }
  if (out.gioi_tinh) { const g = nk(out.gioi_tinh); out.gioi_tinh = ['nam', 'male', 'm', '1'].includes(g) ? 'Nam' : ['nu', 'female', 'f', '2'].includes(g) ? 'Nữ' : ''; }
  if (out.chuyen_khoa) { const g = nk(out.chuyen_khoa); out.chuyen_khoa = Object.keys(CFG.SP).find(c => nk(c) === g || nk(CFG.SP[c]) === g) || ''; }
  return { data: out };
}
function parseCSV(text) {
  text = String(text).replace(/^﻿/, '');
  const first = text.split(/\r?\n/, 1)[0];
  const delim = [',', ';', '\t'].map(d => [d, first.split(d).length]).sort((a, b) => b[1] - a[1])[0][0];
  const rows = []; let cur = [], f = '', q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"' && text[i + 1] === '"') { f += '"'; i++; } else if (c === '"') q = false; else f += c; }
    else if (c === '"') q = true;
    else if (c === delim) { cur.push(f); f = ''; }
    else if (c === '\n' || c === '\r') { if (c === '\r' && text[i + 1] === '\n') i++; cur.push(f); f = ''; if (cur.some(x => x.trim())) rows.push(cur); cur = []; }
    else f += c;
  }
  cur.push(f); if (cur.some(x => x.trim())) rows.push(cur);
  if (rows.length < 2) return null;
  const head = rows[0].map(x => x.trim());
  return rows.slice(1).map(r => Object.fromEntries(head.map((h, i) => [h, r[i] ?? ''])));
}
function csvFill(text) {
  const rows = parseCSV(text), msg = $('#csv-msg');
  const say = m => { ui.csvMsg = m; if (msg) msg.textContent = m; };
  if (!rows) return say('Lỗi: cần ít nhất một dòng tiêu đề và một dòng dữ liệu');
  const res = normalizeRow(rows[0]); if (res.error) return say(res.error);
  const d = res.data, set = (id, v) => { const e = document.getElementById(id); if (e && v !== undefined) e.value = v; };
  ['ho_ten', 'ngay_sinh', 'gioi_tinh', 'dinh_danh', 'chuyen_khoa', 'chan_doan', 'ly_do'].forEach(k => set('f-' + k, d[k] || ''));
  refreshSuggest();
  say('Đã chuẩn hóa và điền vào biểu mẫu: ' + Object.entries(d).map(([k, v]) => k + '=' + v).join(' | '));
}

/* ---------- chế độ demo: bấm vào ô nào, ô đó tự gõ dữ liệu mẫu ----------
   Chỉ chạy khi máy chủ bật chế độ demo. Ô đã có chữ thì để nguyên; gõ phím bất kỳ là dừng tự gõ. */
const DEMO_PW = 'demo-trinh-bay';   // mật khẩu giả: chỉ được nhận ở chế độ demo, đổi sang đăng nhập nhanh
const DEMO_USERS = { 'bv-a': 'A', 'bv-b': 'B', 'bv-c': 'C', 'bv-d': 'D', 'quantri': 'admin' };
const DEMO_FLOW = ['bv-a', 'bv-c', 'bv-d', 'quantri', 'bv-b'];
const demoNext = () => { try { return (+localStorage.getItem('cu-demo-next') || 0) % DEMO_FLOW.length; } catch (e) { return 0; } };
/* Người bệnh mẫu cho form tạo hồ sơ. Mỗi lần bấm "Tạo hồ sơ mới" lấy người kế tiếp; mỗi người cho thấy một tình huống khác:
   cơ sở nhận còn khả năng, cơ sở nhận đang hạn chế (hệ thống gợi ý nơi thay thế), cơ sở chưa cập nhật năng lực, hồ sơ thiếu thông tin. */
const SAMPLES = [
  { ho_ten: 'Hoàng Văn Bình', ngay_sinh: '1958-07-21', gioi_tinh: 'Nam', dinh_danh: '079058004512', chuyen_khoa: 'TM', receiver: 'C',
    chan_doan: 'Suy tim cấp trên nền tăng huyết áp', ly_do: 'Khó thở tăng dần, cần theo dõi tại đơn vị hồi sức tim mạch' },
  { ho_ten: 'Phan Thị Hạnh', ngay_sinh: '1962-03-09', gioi_tinh: 'Nữ', dinh_danh: '079162002287', chuyen_khoa: 'TM', receiver: 'B',
    chan_doan: 'Hội chứng vành cấp không ST chênh lên', ly_do: 'Cần chụp mạch vành trong 24 giờ' },
  { ho_ten: 'Đỗ Thị Lan', ngay_sinh: '1949-11-03', gioi_tinh: 'Nữ', dinh_danh: '079149007781', chuyen_khoa: 'CT', receiver: 'B',
    chan_doan: 'Gãy liên mấu chuyển xương đùi phải', ly_do: 'Cần phẫu thuật kết hợp xương, cơ sở chưa có bác sĩ chấn thương' },
  { ho_ten: 'Ngô Minh Khang', ngay_sinh: '2020-02-14', gioi_tinh: 'Nam', dinh_danh: '079220001936', chuyen_khoa: 'NK', receiver: 'D',
    chan_doan: 'Viêm phổi nặng, suy hô hấp độ 1', ly_do: 'Trẻ thở nhanh, SpO2 92%, cần thở oxy và theo dõi nhi khoa' },
  { ho_ten: 'Trương Quốc Việt', ngay_sinh: '1995-12-02', gioi_tinh: 'Nam', dinh_danh: '079095006643', chuyen_khoa: 'CT', receiver: 'C',
    chan_doan: 'Đa chấn thương do tai nạn giao thông', ly_do: 'Gãy khung chậu, cần hồi sức và phẫu thuật chấn thương' },
  { ho_ten: 'Đoàn Văn Phúc', ngay_sinh: '1970-05-18', gioi_tinh: 'Nam', dinh_danh: '079070008810', chuyen_khoa: 'TM', receiver: 'D',
    chan_doan: 'Block nhĩ thất độ III', ly_do: 'Cần đặt máy tạo nhịp tạm thời' },
  { ho_ten: 'Lâm Bảo Ngọc', ngay_sinh: '2023-08-27', gioi_tinh: 'Nữ', dinh_danh: '', chuyen_khoa: 'NK', receiver: 'C',
    chan_doan: 'Tiêu chảy cấp mất nước nặng', ly_do: 'Trẻ li bì, cần bù dịch đường tĩnh mạch và theo dõi điện giải' },
  { ho_ten: 'Kiều Thị Thu', ngay_sinh: '', gioi_tinh: 'Nữ', dinh_danh: '', chuyen_khoa: 'CT', receiver: 'B',   // cố ý thiếu: xin đồng ý sẽ bị chặn
    chan_doan: 'Gãy xương cánh tay trái', ly_do: '' },
];
/* Kết quả xét nghiệm mẫu theo chuyên khoa. Có mẫu đơn vị nằm ngoài danh mục, để thấy nhãn "Cần xem lại". */
const LAB_SAMPLES = {
  TM: [{ ten: 'Troponin T hs', ket_qua: '0,85 ng/mL (tăng)', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'Điện tâm đồ 12 chuyển đạo', ket_qua: 'ST chênh xuống V4 đến V6', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'NT-proBNP', ket_qua: '4.820 pg/mL', don_vi: 'Phòng khám tư nhân An Khang' }],
  CT: [{ ten: 'X-quang khung chậu thẳng', ket_qua: 'Gãy liên mấu chuyển xương đùi phải', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'CT-scan cổ chân', ket_qua: 'Gãy mắt cá trong, di lệch 4 mm', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'Đông máu cơ bản', ket_qua: 'PT 12,8 giây, APTT 31 giây', don_vi: 'Phòng khám tư nhân An Khang' }],
  NK: [{ ten: 'Công thức máu', ket_qua: 'Bạch cầu 18,4 G/L, CRP 64 mg/L', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'Khí máu động mạch', ket_qua: 'pH 7,31, PaCO2 52 mmHg', don_vi: 'Khoa Xét nghiệm A' },
       { ten: 'Điện giải đồ', ket_qua: 'Natri 128 mmol/L, Kali 3,0 mmol/L', don_vi: 'Phòng khám tư nhân An Khang' }],
};
const REASONS = ['Hết giường hồi sức, đề nghị chuyển cơ sở khác', 'Bổ sung điện tâm đồ 12 chuyển đạo và siêu âm tim',
  'Không có bác sĩ chuyên khoa trực trong 24 giờ tới', 'Bổ sung kết quả chụp cắt lớp trước khi tiếp nhận'];
const AUDIT_FILTERS = ['Bệnh viện D', 'Từ chối tiếp nhận', 'Người bệnh', 'Truy cập trái phép', 'CT-014', 'Đăng nhập sai'];
const CSV_SAMPLES = ['HoTen,NgaySinh,GioiTinh,ChuyenKhoa,LyDo\nĐặng Thị M,02/02/1958,2,Tim mạch,Khó thở khi gắng sức',
  'ho_ten;ngay_sinh;gioi_tinh;chuyen_khoa;ly_do\nNguyễn Hữu Tâm;1988-10-05;Nam;Chấn thương chỉnh hình;Gãy hở xương cẳng chân'];
let typing = null;
/* Mỗi lần bấm vào cùng một loại ô thì lấy mẫu kế tiếp, để người xem thấy nhiều tình huống */
const turn = key => { ui.turn = ui.turn || {}; const n = ui.turn[key] || 0; ui.turn[key] = n + 1; return n; };
const pick = (list, key) => list.length ? list[turn(key) % list.length] : null;
const sample = () => SAMPLES[(ui.sample || 0) % SAMPLES.length];
const visibleRows = () => [...document.querySelectorAll('.list .row[data-search]')].filter(r => !r.hidden);

function demoValue(el) {
  const id = el.id, fk = id.startsWith('f-') ? id.slice(2) : null;
  if (fk && fk in sample()) return sample()[fk] || null;
  const ref = ui.sel && R(ui.sel), labs = LAB_SAMPLES[ref && ref.data.chuyen_khoa] || LAB_SAMPLES.TM;
  if (id === 'lb-ten') ui.labPick = turn('lab');                 // ba ô xét nghiệm dùng chung một mẫu
  const lab = labs[(ui.labPick || 0) % labs.length];
  switch (id) {
    case 'l-user': return DEMO_FLOW[demoNext()];   // lần lượt theo luồng: nơi gửi, nơi nhận, cơ sở không liên quan, quản trị, bệnh viện B
    case 'l-pass': return DEMO_PW;
    case 'p-ref': { const p = pick(PENDING, 'p'); return p ? p.id : null; }   // xoay vòng các hồ sơ đang chờ người bệnh
    case 'p-code': { const p = PENDING.find(x => x.id === val('p-ref').toUpperCase()) || PENDING[0]; return p ? p.code : null; }
    case 'lb-ten': case 'lb-ket_qua': case 'lb-don_vi': return lab[id.slice(3)];
    case 'why': return pick(REASONS, 'why');
    case 'lk': {   // mã không thuộc cơ sở này (bị chặn), hoặc mã không tồn tại
      const others = []; for (let i = 1; i <= 14; i++) { const x = 'CT-' + String(i).padStart(3, '0'); if (!R(x)) others.push(x); }
      const own = (S && S.refs || []).map(r => r.id);   // cơ sở thấy hết mọi mã mẫu (như Bệnh viện A): mở hồ sơ của mình, rồi mã không tồn tại
      return pick(others.length ? others.slice(0, 3).concat('CT-999') : own.slice(-2).concat('CT-999'), 'lk');
    }
    case 'csv-in': return pick(CSV_SAMPLES, 'csv');
    case 'q': { const r = pick(visibleRows(), 'q'); return r ? r.dataset.name : null; }
    case 'fs': return pick([...new Set(visibleRows().map(r => r.dataset.state))], 'fs');
    case 'qa': return pick(AUDIT_FILTERS, 'qa');
  }
  return null;
}
function typeInto(el, text) {
  if (typing) typing.stop();
  const fire = t => el.dispatchEvent(new Event(t, { bubbles: true }));
  if (el.tagName === 'SELECT' || el.type === 'date' || el.type === 'datetime-local') { el.value = text; fire('input'); fire('change'); return; }
  let i = 0, stopped = false;
  typing = { el, stop() { stopped = true; typing = null; } };
  const step = () => {
    if (stopped) return;
    i = Math.min(text.length, i + (text.length > 40 ? 2 : 1));
    el.value = text.slice(0, i); fire('input');
    if (i < text.length) setTimeout(step, 28); else { typing = null; fire('change'); }
  };
  step();
}
function demoFill(e) {
  const el = e.target;
  if (!CFG || !DEMO_ON() || !el || !el.id || (typing && typing.el === el)) return;
  if (!/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.type === 'checkbox' || el.type === 'file') return;
  /* ô cơ sở nhận luôn có sẵn một lựa chọn, nên được tự chọn một lần theo người bệnh mẫu */
  if (el.value !== '' && !(el.id === 'f-receiver' && !el.dataset.demo)) return;
  if (el.id === 'f-receiver') el.dataset.demo = '1';
  const v = demoValue(el);
  if (v == null || (el.tagName === 'SELECT' && ![...el.options].some(o => o.value === v))) return;
  typeInto(el, v);
}
document.addEventListener('focusin', demoFill);   // bấm chuột hoặc Tab vào ô
document.addEventListener('click', demoFill);     // bấm lại vào ô đang chọn sau khi đã xóa chữ
document.addEventListener('keydown', e => { if (typing && e.target === typing.el) typing.stop(); }, true);

/* ---------- bộ lọc danh sách hồ sơ và nhật ký ---------- */
function applyFilters() {
  const q = (ui.q || '').trim().toLowerCase(), fs = ui.fs || '';
  const rows = [...document.querySelectorAll('.list .row[data-search]')];
  let shown = 0;
  rows.forEach(r => { const okRow = (!q || r.dataset.search.includes(q)) && (!fs || r.dataset.state === fs); r.hidden = !okRow; if (okRow) shown++; });
  const nf = $('#nofilter'); if (nf) nf.hidden = !(rows.length && !shown);
  const qa = (ui.qa || '').trim().toLowerCase();
  let shownA = 0;
  document.querySelectorAll('tr[data-search]').forEach(tr => { tr.hidden = !!qa && !tr.dataset.search.includes(qa); if (!tr.hidden) shownA++; });
  const na = $('#nofilter-a'); if (na) na.hidden = !(qa && !shownA);
}
document.addEventListener('input', e => {
  if (e.target.id === 'q') { ui.q = e.target.value; applyFilters(); }
  if (e.target.id === 'qa') { ui.qa = e.target.value; applyFilters(); }
});
const filterBar = () => `<div class="filters"><input id="q" type="search" placeholder="Lọc theo tên, mã hồ sơ, bệnh viện" autocomplete="off" aria-label="Lọc hồ sơ" value="${esc(ui.q || '')}">
  <select id="fs" aria-label="Lọc theo trạng thái"><option value="">Mọi trạng thái</option>${Object.keys(kind).concat('Đã hết hạn lưu').map(s => `<option ${ui.fs === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></div>`;

window.addEventListener('popstate', () => render());
async function toggleDemo() {
  if (!CFG || !CFG.demo) return;
  if (typing) typing.stop();
  ui.demoView = !ui.demoView;
  try { localStorage.setItem('cu-demo-view', ui.demoView ? '1' : '0'); } catch (e) { /* không lưu được thì thôi */ }
  ui.pw = false;
  if (ui.demoView) await refresh();
  render(true);
  toast(ui.demoView ? 'Demo bật: bấm vào ô nào, ô đó tự điền' : 'Demo tắt: không tự điền nữa');
}
document.addEventListener('keydown', e => { if (e.ctrlKey && e.shiftKey && (e.key === 'D' || e.key === 'd')) { e.preventDefault(); toggleDemo(); } });

/* ---------- khởi động và tự cập nhật ---------- */
(async function boot() {
  const c = await api('GET', '/api/config');
  if (c.status !== 200) { $('#app').innerHTML = '<p class="loading">Không kết nối được máy chủ. Kiểm tra máy chủ đã chạy chưa rồi tải lại trang.</p>'; return; }
  CFG = c;
  await refresh();
  render();
  /* Nhiều máy dùng chung dữ liệu: cứ 15 giây tải lại, trừ khi đang gõ hoặc đang mở biểu mẫu */
  setInterval(async () => {
    if (!S || busy || document.hidden || ui.mode || ui.pw) return;
    const a = document.activeElement;
    if (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && a.id !== 'lk') return;
    await refresh();
    render(true);
  }, 15000);
})();
