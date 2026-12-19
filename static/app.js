'use strict';
/* Giao diện Cổng điều phối chuyển tuyến.
   Trình duyệt chỉ hiển thị và gửi yêu cầu. Mọi quy tắc (ai được xem, ai được làm gì) do máy chủ kiểm tra. */

let CFG = null;   // cấu hình chung từ máy chủ: danh sách cơ sở, chuyên khoa, ngưỡng
let S = null;     // trạng thái từ máy chủ, đã lọc theo quyền của người đang đăng nhập
const ui = { tab: 'sent', sel: null, mode: null, onlyBlocked: false, csvMsg: '', csvOpen: false, scroll: false, pw: false };
let busy = false, lastBtn = null;
/* Đang gửi thao tác: chạy thanh trên cùng và vòng xoay ở nút vừa bấm. Tự cập nhật 15 giây thì không hiện. */
function setBusy(v) {
  busy = v;
  document.documentElement.classList.toggle('busy', v);
  document.querySelectorAll('.btn.wait').forEach(b => b.classList.remove('wait'));
  if (v && lastBtn && lastBtn.isConnected) lastBtn.classList.add('wait');
  lastBtn = null;
}
document.addEventListener('click', e => { if (!busy) lastBtn = e.target.closest('.btn'); }, true);
let PENDING = [];  // chế độ demo: hồ sơ đang chờ người bệnh trả lời, để vào nhanh vai Người bệnh
const HOUR = 3600e3;
/* Máy chủ chạy chế độ demo (CFG.demo) thì có công tắc Demo trên giao diện.
   Tắt công tắc: giao diện y như bản thật, không còn gì của demo. Máy chủ chạy DEMO=0 thì không có công tắc. */
ui.demoView = (() => { try { return localStorage.getItem('ct-demo-view') !== '0'; } catch (e) { return true; } })();
const DEMO_ON = () => !!(CFG && CFG.demo && ui.demoView);

/* ---------- tiện ích ---------- */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const dtf = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
const fmt = ms => dtf.format(new Date(ms));
const fmtDate = s => { const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})$/); return m ? `${m[3]}/${m[2]}/${m[1]}` : esc(s || ''); };
const now = () => (S && S.now) || Date.now();
const simLocal = () => new Date(now() + 7 * HOUR).toISOString().slice(0, 16);   // giờ hệ thống theo giờ Việt Nam, dạng datetime-local
const whoName = w => CFG.FAC[w] ? CFG.FAC[w].name : w;
const FN = f => esc(whoName(f));   // tên cơ sở do quản trị nhập, nên luôn thoát ký tự trước khi đưa vào HTML
const SPN = c => CFG.SP[c] || '';
const R = id => (S && S.refs || []).find(r => r.id === id);
const val = id => { const e = document.getElementById(id); return e ? e.value.trim() : ''; };
const kind = { 'Nháp': 'mute', 'Chờ đồng ý': 'warn', 'Đã gửi': 'info', 'Gửi thất bại': 'bad', 'Đã nhận hồ sơ': 'info', 'Đang xem xét': 'info', 'Cần bổ sung': 'warn', 'Được tiếp nhận': 'good', 'Từ chối tiếp nhận': 'bad', 'Người bệnh đã đến': 'good', 'Hoàn tất': 'good', 'Người bệnh từ chối': 'bad', 'Đã đóng': 'mute', 'Đã hủy': 'mute' };
const pill = s => `<span class="pill p-${kind[s] || 'mute'}">${esc(s)}</span>`;
const labKind = { 'Đủ căn cứ': 'good', 'Cần xem lại': 'warn', 'Chưa đủ thông tin': 'mute' };
const capText = c => c === 'CO_THE' ? 'Còn khả năng' : c === 'HAN_CHE' ? 'Hạn chế' : 'Chưa cập nhật';
const capOf = (f, sp) => (S && S.cap || {})[f + '|' + sp] || null;
const who2 = (w, p) => esc(whoName(w)) + (p ? `<div class="sub">${esc(p)}</div>` : '');   // cơ sở và họ tên người thao tác
const shareText = a => a && a.length ? a.map(k => CFG.SCOPES[k]).join(', ') : 'Không chia sẻ dữ liệu';
const refEx = n => `CT-${CFG.FAC.A.code}-${new Date(now() + 7 * HOUR).getUTCFullYear()}-${String(n).padStart(4, '0')}`;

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
  const [d, c] = await Promise.all([api('GET', '/api/state'), api('GET', '/api/config')]);
  if (c.status === 200) CFG = c;   // quản trị có thể vừa đổi ngưỡng hoặc danh bạ
  S = d.status === 200 ? d : null;
  if (!S && CFG && CFG.demo) { const p = await api('GET', '/api/demo/pending'); PENDING = p.refs || []; }
  if (S && ui.sel && S.me.kind === 'facility' && !R(ui.sel)) { ui.sel = null; if (ui.mode === 'edit') ui.mode = null; }
}
/* Gửi một thao tác, tải lại trạng thái, vẽ lại và báo kết quả */
async function act(promise, keep) {
  setBusy(true);
  try {
    const d = await promise;
    await refresh();
    render(keep);
    if (d && d.msg) toast(d.msg);
    return d;
  } finally { setBusy(false); }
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
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/>',
  gear: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9 13h6M9 17h6"/>',
};
const ic = n => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;
const logo = () => `<div class="logo"><span class="mark"><svg viewBox="0 0 24 24" fill="none" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 5v14M3 12h16" stroke="#0b6b5a"/><path d="M15.5 7.2 20.6 12l-5.1 4.8" stroke="#e0a030"/></svg></span>
  <div><b>Cổng chuyển tuyến</b><span>Điều phối liên bệnh viện</span></div></div>`;
const onPatientPage = () => location.pathname === '/nguoi-benh';

/* ---------- công tắc Demo: nút nhỏ ở góc dưới bên trái ----------
   Demo bật: giao diện y như bản thật, chỉ thêm việc tự điền khi bấm vào ô. Demo tắt: không tự điền. */
const demoSwitch = () => `<button class="switch fab${ui.demoView ? ' on' : ''}" data-act="demoview" role="switch" aria-checked="${ui.demoView}"
  title="${ui.demoView ? 'Đang tự điền khi bấm vào ô. Bấm để tắt' : 'Bấm để bật tự điền'} (phím tắt Ctrl+Shift+D)"><span class="knob"></span>Demo ${ui.demoView ? 'bật' : 'tắt'}</button>`;

/* ---------- trang đăng nhập của nhân viên ---------- */
function loginView() {
  if (onPatientPage()) return patientLogin();
  const role = DEMO_ON() ? demoRole() : '';
  return `<div class="auth"><section class="auth-brand">${logo()}
    <h1>Điều phối chuyển tuyến giữa các bệnh viện</h1>
    <p class="lead">Gửi hồ sơ, xin đồng ý của người bệnh và theo dõi phản hồi của nơi nhận trên cùng một hệ thống.</p>
    <ul><li>${ic('send')}<div><b>Gửi hồ sơ có căn cứ</b><span>Kèm kết quả xét nghiệm, gợi ý nơi nhận theo năng lực đang có.</span></div></li>
      <li>${ic('shield')}<div><b>Người bệnh quyết định</b><span>Nơi nhận chỉ thấy hồ sơ sau khi người bệnh đồng ý bằng mã một lần.</span></div></li>
      <li>${ic('list')}<div><b>Mọi lượt truy cập đều được ghi</b><span>Nhật ký có chuỗi băm, sửa hay xóa một dòng là phát hiện được.</span></div></li></ul>
    <p class="foot">Đồ án MIS của sinh viên. Dữ liệu giả lập, không phải hệ thống chính thức của các bệnh viện.</p></section>
  <section class="auth-main">
    <div class="auth-card"><h2>Đăng nhập</h2><p>Dành cho nhân viên bệnh viện và quản trị hệ thống.</p>
      <form class="f" data-form="login">${rolePicker(role)}
        <label class="fl" for="l-user">Tên đăng nhập<input id="l-user" value="${esc(role)}" autocomplete="${DEMO_ON() ? 'off' : 'username'}" required></label>
        <label class="fl" for="l-pass">Mật khẩu<input id="l-pass" type="password" value="${role ? DEMO_PW : ''}" autocomplete="${DEMO_ON() ? 'new-password' : 'current-password'}" required></label>
        <button class="btn pri lg block" type="submit">Đăng nhập</button>
      </form></div>
    <p class="auth-alt">Bạn là người bệnh hoặc người nhà? <a href="/nguoi-benh" data-link>Xác nhận đồng ý chuyển tuyến →</a></p>
  </section></div>`;
}

/* ---------- trang người bệnh: mở bằng đường link bệnh viện gửi, dùng trên điện thoại ---------- */
function patientLogin() {
  const ref = new URLSearchParams(location.search).get('ma') || '';
  return `<div class="pt"><div class="pt-top">${logo()}<a href="/" data-link>Nhân viên y tế</a></div>
    <div class="pt-card"><h2>Xác nhận đồng ý chuyển tuyến</h2>
      <p class="lead">Nhập mã hồ sơ và mã xác nhận 6 số mà bệnh viện đưa cho bạn hoặc gửi qua tin nhắn.</p>
      <form class="f" data-form="plogin">${DEMO_ON() ? `
        <label class="fl" for="p-pick">Chọn hồ sơ đang chờ trả lời<select id="p-pick">${pendingOptions(ref)}</select></label>` : ''}
        <label class="fl" for="p-ref">Mã hồ sơ<input id="p-ref" value="${esc(ref)}" placeholder="Ví dụ ${refEx(2)}" autocomplete="off" autocapitalize="characters" required></label>
        <label class="fl" for="p-code">Mã xác nhận<input id="p-code" class="otp" inputmode="numeric" maxlength="6" autocomplete="one-time-code" required></label>
        <button class="btn pri lg block" type="submit">Xem yêu cầu</button>
      </form></div>
    <p class="pt-help">Mã chỉ dùng một lần, nhập sai nhiều lần sẽ bị khóa. Không đưa mã cho người khác. Mất mã thì hỏi lại bác sĩ đang điều trị.</p>
    <p class="pt-help">Đồ án MIS của sinh viên, dữ liệu giả lập. Không nhập thông tin thật.</p></div>`;
}
/* Các ô chọn câu trả lời, dùng chung cho trang người bệnh (p = 'pa') và khi nhân viên ghi nhận tại quầy (p = 'rc').
   Không chọn sẵn ô nào: im lặng không phải là đồng ý. */
function answerFields(p, recv) {
  const staff = p === 'rc';
  return `<fieldset class="qs"><legend>1. ${staff ? 'Người bệnh có đồng ý chuyển' : 'Bạn có đồng ý chuyển'} đến ${recv} không?</legend>
      <label class="opt"><input type="radio" name="${p}-t" id="${p}-yes" value="1"> Đồng ý chuyển</label>
      <label class="opt"><input type="radio" name="${p}-t" id="${p}-no" value="0"> Không chuyển</label></fieldset>
    <fieldset class="qs" data-if="${p}-yes"><legend>2. Cho ${recv} xem những phần nào?</legend>
      ${Object.keys(CFG.SCOPES).map(k => `<label class="opt"><input type="checkbox" id="${p}-s-${k}" value="${k}"> ${esc(CFG.SCOPES[k])}</label>`).join('')}
      <p class="sub">Không bắt buộc. Phần không chọn sẽ bị ẩn với nơi nhận.</p></fieldset>
    <fieldset class="qs"><legend>3. Người trả lời</legend>
      <label class="opt"><input type="radio" name="${p}-b" id="${p}-self" value="self" checked> ${staff ? 'Chính người bệnh' : 'Tôi là người bệnh'}</label>
      <label class="opt"><input type="radio" name="${p}-b" id="${p}-rep" value="rep"> ${staff ? 'Người đại diện' : 'Tôi là người đại diện'}</label>
      <div class="grid2" data-if="${p}-rep"><label class="fl" for="${p}-name">Họ tên người đại diện<input id="${p}-name" autocomplete="off"></label>
        <label class="fl" for="${p}-relation">Quan hệ với người bệnh<input id="${p}-relation" autocomplete="off"></label></div></fieldset>`;
}
const on = id => { const e = document.getElementById(id); return !!(e && e.checked); };
function readAnswer(p) {
  if (!on(p + '-yes') && !on(p + '-no')) return null;
  return { transfer: on(p + '-yes'), share: Object.keys(CFG.SCOPES).filter(k => on(p + '-s-' + k)), by: on(p + '-rep') ? 'rep' : 'self', name: val(p + '-name'), relation: val(p + '-relation') };
}
/* Ẩn phần chưa cần trả lời theo ô đang chọn */
function syncIf() { document.querySelectorAll('[data-if]').forEach(e => { e.hidden = !on(e.dataset.if); }); }
const decisionList = ds => `<ol class="decs">${ds.slice().reverse().map((x, i) => `<li><b>${x.transfer ? 'Đồng ý chuyển' : 'Không chuyển'}</b>${i ? '' : ' <span class="pill p-good">Có hiệu lực</span>'}
    ${x.transfer ? `<div>Chia sẻ: ${esc(shareText(x.share))}</div>` : ''}
    <div class="sub">${fmt(x.t)} · ${x.by === 'rep' ? `Người đại diện${x.name ? ' ' + esc(x.name) : ''}${x.relation ? ' (' + esc(x.relation.toLowerCase()) + ')' : ''}` : 'Người bệnh'} trả lời ${esc(x.channel)}${x.recorder ? ' · ' + esc(x.recorder) + ' ghi nhận' : ''}${x.note ? ' · ' + esc(x.note) : ''}</div></li>`).join('')}</ol>`;

function patientView() {
  const r = S.ref, pending = r.state === 'Chờ đồng ý' || (r.urgent && !r.decisions.length && r.canChange), recv = FN(r.receiver);
  const form = `<form class="f" data-form="answer" style="margin-top:18px">${answerFields('pa', recv)}<button class="btn pri lg block" type="submit">Gửi câu trả lời</button></form>`;
  return `<div class="pt"><div class="pt-top">${logo()}<button data-act="logout">Thoát</button></div>
    <div class="pt-card"><p class="sub">Hồ sơ ${esc(r.id)}</p>
      <h2>${pending ? 'Bệnh viện đề nghị chuyển bạn đến ' + recv : 'Yêu cầu chuyển tuyến'}</h2>
      <dl class="kv"><div><dt>Người bệnh</dt><dd>${esc(r.ho_ten)}</dd></div><div><dt>Chuyên khoa</dt><dd>${SPN(r.chuyen_khoa) || '—'}</dd></div>
        <div><dt>Nơi đang điều trị</dt><dd>${FN(r.sender)}</dd></div><div><dt>Nơi đề nghị chuyển đến</dt><dd>${recv}</dd></div>
        <div style="grid-column:1/-1"><dt>Lý do chuyển</dt><dd>${esc(r.ly_do) || '—'}</dd></div><div><dt>Kết quả xét nghiệm kèm theo</dt><dd>${r.labCount}</dd></div></dl>
      ${r.parent ? `<p class="note n-info">Nơi nhận đã đổi (hồ sơ trước ${esc(r.parent)} bị từ chối), nên cần hỏi lại ý kiến của bạn.</p>` : ''}
      ${r.urgent ? '<p class="note n-info">Bạn được chuyển theo diện cấp cứu trước khi kịp hỏi ý kiến. Câu trả lời dưới đây được ghi bổ sung vào hồ sơ.</p>' : ''}
      ${pending ? form : `<div class="note ${r.consent === 'yes' ? 'n-good' : 'n-warn'}">Trạng thái hiện tại: ${pill(r.state)}</div>
        ${r.decisions.length ? `<div class="sec">Câu trả lời đã ghi</div>${decisionList(r.decisions)}` : ''}
        ${r.canChange ? `<details class="inner" id="dt-change"><summary>Thay đổi câu trả lời</summary>${form}</details>` : ''}`}</div>
    <p class="pt-help">Bạn có thể đóng trang này sau khi trả lời. Muốn đổi ý sau này, hỏi bệnh viện đang điều trị để nhận mã mới.</p></div>`;
}

/* ---------- khung chung: menu bên trái, thanh tiêu đề ---------- */
const navItem = (v, icon, label, count, hot) => `<button data-act="tab" data-v="${v}" aria-current="${ui.tab === v ? 'page' : 'false'}">${ic(icon)}<span>${label}</span>${count != null ? `<span class="count${hot ? ' hot' : ''}">${count}</span>` : ''}</button>`;
function shell(nav, title, subtitle, tools, body) {
  const me = S.me, isFac = me.kind === 'facility';
  const who = isFac ? whoName(me.fac) : me.kind === 'admin' ? 'Quản trị hệ thống' : 'Quản lý';
  const ns = S.notices || [], fresh = ns.filter(n => !n.seen).length;
  const bell = isFac ? `<div class="bellw"><button class="btn bell" data-act="bell" aria-expanded="${!!ui.bell}" aria-label="Thông báo, ${fresh} tin chưa đọc">${ic('bell')}${fresh ? `<span class="dot">${fresh}</span>` : ''}</button>
    ${ui.bell ? `<div class="bellp"><div class="head"><b>Thông báo</b>${fresh ? '<button class="btn sm" data-act="seen">Đánh dấu đã đọc</button>' : ''}</div>
      ${ns.map(n => `<button class="nt${n.seen ? '' : ' new'}" data-act="open" data-id="${esc(n.ref)}"><span class="sub mono">${esc(n.ref)} · ${fmt(n.t)}</span><span>${esc(n.msg)}</span></button>`).join('') || '<p class="empty">Chưa có thông báo.</p>'}</div>` : ''}</div>` : '';
  const pwForm = ui.pw ? `<form class="panel f" data-form="pw" style="max-width:520px"><h2>Đổi mật khẩu</h2>
      <label class="fl" for="pw-old">Mật khẩu hiện tại<input id="pw-old" type="password" autocomplete="current-password" required></label>
      <label class="fl" for="pw-new">Mật khẩu mới (ít nhất 8 ký tự)<input id="pw-new" type="password" autocomplete="new-password" minlength="8" required></label>
      <div class="actions"><button class="btn pri" type="submit">Lưu mật khẩu</button><button class="btn" type="button" data-act="pwtoggle">Đóng</button></div></form>` : '';
  return `<div class="shell">
  <aside class="side">${logo()}<nav class="nav" aria-label="Chức năng">${nav}</nav>
    <div class="me"><div class="who"><span class="av">${esc(isFac ? CFG.FAC[me.fac].code : me.kind === 'admin' ? 'QT' : 'QL')}</span><div><b>${esc(me.name || who)}</b><span>${esc(who)}</span></div></div>
      <div class="links"><button data-act="pwtoggle">Đổi mật khẩu</button><button data-act="logout">Đăng xuất</button></div></div></aside>
  <div class="main"><header class="bar"><div><h1>${title}</h1><p>${subtitle}</p></div>
    <div class="tools">${tools}${bell}<span class="clock">Giờ hệ thống <b>${fmt(now())}</b></span></div></header>
    <div class="content">${pwForm}${guide()}${body}</div></div></div>`;
}
/* Cách dùng: luồng chung của một ca (bước của vai đang đăng nhập được tô đậm), rồi việc cụ thể của vai đó */
const FLOW = [['Tạo hồ sơ', 'send'], ['Người bệnh đồng ý', 'patient'], ['Xem xét', 'recv'], ['Tiếp nhận', 'recv'], ['Người bệnh đến nơi', 'recv'], ['Hoàn tất', 'send']];
const FLOW_WHO = { send: 'Nơi gửi', patient: 'Người bệnh', recv: 'Nơi nhận' };
const GUIDES = {
  send: ['Việc của nơi gửi', [
    '<b>Tạo hồ sơ</b>: bấm “+ Tạo hồ sơ”, nhập tay hoặc từ tệp CSV. Có kết quả xét nghiệm thì bấm “Lưu nháp”, thêm kết quả, rồi bấm “Xin đồng ý của người bệnh”. Không có thì bấm “Tạo và xin đồng ý”.',
    '<b>Chờ người bệnh</b>: đưa họ mã hồ sơ và mã xác nhận 6 số. Họ đồng ý thì hồ sơ tự gửi đi. Người không dùng điện thoại thì mở “Ghi nhận trả lời tại quầy”.',
    '<b>Cấp cứu</b>: mở “Ca cấp cứu: gửi ngay”, ghi người quyết định và lý do. Người bệnh trả lời sau.',
    '<b>Cần bổ sung</b>: thêm phần nơi nhận yêu cầu rồi gửi lại. Nội dung thay đổi thì người bệnh phải đồng ý lại.',
    '<b>Bị từ chối</b>: chọn nơi khác rồi bấm “Chuyển hướng”. Người bệnh trả lời lại cho nơi mới.',
    '<b>Gửi thất bại</b>: bấm “Gửi lại”, mã hồ sơ giữ nguyên.',
    '<b>Kết thúc</b>: khi nơi nhận báo người bệnh đã đến, bấm “Hoàn tất chuyển tuyến”.']],
  recv: ['Việc của nơi nhận', [
    '<b>Mở hồ sơ</b>: vào “Hộp thư đến”, chọn hồ sơ, bấm “Bắt đầu xem xét”. Hồ sơ chỉ hiện sau khi người bệnh đồng ý, hoặc khi là ca cấp cứu. Phần họ không chia sẻ sẽ bị ẩn.',
    '<b>Xem xét nghiệm</b>: đọc nhãn và lý do, chọn cách xử lý rồi bấm “Ghi quyết định”. Quyết định khác nhãn thì phải ghi lý do.',
    '<b>Trả lời nơi gửi</b>: bấm “Tiếp nhận”, “Yêu cầu bổ sung” hoặc “Từ chối”. Hai nút sau bắt buộc ghi nội dung.',
    '<b>Người bệnh tới nơi</b>: bấm “Người bệnh đã đến”.',
    '<b>Năng lực tiếp nhận</b>: cập nhật chuyên khoa còn nhận được, để nơi gửi biết mà chọn.']],
  manager: ['Việc của quản lý', [
    '<b>Theo dõi</b>: xem số hồ sơ theo trạng thái, số ca quá hạn và số ca bị từ chối của toàn mạng lưới.',
    '<b>Giới hạn</b>: quản lý không mở được nội dung hồ sơ của người bệnh.']],
  admin: ['Việc của quản trị', [
    '<b>Nhật ký truy cập</b>: xem ai đã làm gì, lúc nào, với hồ sơ nào, gồm cả lượt bị chặn.',
    '<b>Cấu hình</b>: đổi thời hạn phản hồi, thời hạn xét nghiệm, danh mục đơn vị và danh sách bệnh viện.',
    '<b>Tài khoản</b>: thêm, khóa hoặc cấp lại mật khẩu cho nhân viên.',
    '<b>Giới hạn</b>: quản trị không mở được nội dung hồ sơ của người bệnh.']],
};
function guide() {
  const me = S.me;
  let role = me.kind;
  if (role === 'facility') {      // bệnh viện chỉ nhận, chưa gửi hồ sơ nào thì luôn xem phần của nơi nhận
    const onlyRecv = (CFG.SUPPORT[me.fac] || []).length && !S.refs.some(r => r.sender === me.fac);
    role = ui.tab === 'sent' && !onlyRecv ? 'send' : 'recv';
  }
  const [title, items] = GUIDES[role];
  return `<details class="guide" id="dt-guide"><summary>Cách dùng</summary>
    <h3>Một ca chuyển tuyến đi qua sáu bước</h3>
    <ol class="flow">${FLOW.map(([t, w], i) => `<li${w === role ? ' class="mine"' : ''}><b>${i + 1}. ${t}</b><span>${FLOW_WHO[w]}</span></li>`).join('')}</ol>
    <h3>${title}</h3><ol>${items.map(x => `<li>${x}</li>`).join('')}</ol>
    <p>Trang tự cập nhật mỗi 15 giây, nên thao tác ở máy khác sẽ hiện ra ở đây.</p></details>`;
}

function rowItem(r) {
  const od = r.overdueH >= CFG.OVERDUE_H, d = r.data || {};
  const search = [r.id, d.ho_ten, whoName(r.sender), whoName(r.receiver), SPN(d.chuyen_khoa)].join(' ').toLowerCase();
  return `<button class="row" data-act="open" data-id="${esc(r.id)}" aria-current="${ui.sel === r.id}" ${r.purged ? 'disabled' : ''}
    data-search="${esc(search)}" data-name="${esc(d.ho_ten || r.id)}" data-state="${esc(r.purged ? 'Đã hết hạn lưu' : r.state)}">
    <span class="l1"><span class="id">${esc(r.id)}${r.emergency ? ' <span class="pill p-bad">Cấp cứu</span>' : ''}</span>${pill(r.purged ? 'Đã hết hạn lưu' : r.state)}</span>
    <span class="nm">${r.purged ? 'Nội dung đã bị xóa' : esc(d.ho_ten || (r.hidden.includes('hc') ? '(không chia sẻ họ tên)' : '(chưa có họ tên)'))}</span>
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
  const todo = inbox.filter(r => ['Đã nhận hồ sơ', 'Đang xem xét'].includes(r.state)).length;
  const attn = sent.filter(r => ['Từ chối tiếp nhận', 'Cần bổ sung', 'Gửi thất bại'].includes(r.state) || r.overdueH >= CFG.OVERDUE_H).length;
  const nav = `<span class="lbl">Chuyển tuyến</span>${navItem('sent', 'send', 'Hồ sơ đã gửi', sent.length, attn > 0)}${navItem('inbox', 'inbox', 'Hộp thư đến', inbox.length, todo > 0)}
    <span class="lbl">Cơ sở</span>${navItem('cap', 'bed', 'Năng lực tiếp nhận')}`;
  const tools = `<form class="lookup" data-form="lookup"><input id="lk" type="search" aria-label="Tra hồ sơ theo mã" placeholder="Tra mã hồ sơ" autocomplete="off" title="Mỗi lần mở hồ sơ đều được ghi nhật ký. Cơ sở không liên quan sẽ bị chặn."><button class="btn" type="submit">Mở</button></form>`;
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
  if (!CFG.SUPPORT[requested].includes(sp)) return `Cảnh báo: ${whoName(requested)} không có chuyên khoa này`;
  const cap = capOf(requested, sp);
  if (cap === 'CO_THE') return `Tiếp nhận được tại ${whoName(requested)}`;
  if (cap === null) return `Cảnh báo: chưa đủ thông tin năng lực của ${whoName(requested)}`;
  const others = Object.keys(CFG.FAC).filter(f => f !== requested && f !== sender && CFG.SUPPORT[f].includes(sp));
  const alts = others.filter(f => capOf(f, sp) === 'CO_THE').map(whoName), unk = others.filter(f => capOf(f, sp) === null).map(whoName);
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
      <textarea id="csv-in" class="inp" rows="3" aria-label="Nội dung CSV" style="font-size:var(--t1)"></textarea>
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
    <div class="actions">${edit ? '<button class="btn pri" type="submit">Lưu thay đổi</button>' : '<button class="btn pri" type="submit" value="consent">Tạo và xin đồng ý</button><button class="btn" type="submit" value="draft">Lưu nháp</button>'}<button class="btn" type="button" data-act="cancel">Hủy</button></div>
  </form></div>`;
}
const LABF = { ma: 'Mã kết quả', lay_mau: 'Lấy mẫu', thoi_diem: 'Thực hiện', don_vi: 'Đơn vị thực hiện', nguoi_lam: 'Người thực hiện', nguoi_ky: 'Người ký duyệt', phuong_phap: 'Phương pháp' };
function labCard(l, i, canDecide) {
  const c = l.check, decs = (l.decs || []).slice().reverse();
  return `<div class="lab"><div class="lab-h"><div><b>${esc(l.ten || '(chưa có tên)')}</b> <span class="res">${esc(l.ket_qua) || '—'} ${esc(l.dvdo)}</span>${l.kc ? ` <span class="sub">Tham chiếu ${esc(l.kc)}</span>` : ''}</div>
      <span class="pill p-${labKind[c.label]}">${esc(c.label)}</span></div>
    ${c.why.length ? `<ul class="why">${c.why.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
    ${decs.map(x => `<p class="labd"><b>${esc(CFG.LABDEC[x.dec])}</b>${x.note ? ': ' + esc(x.note) : ''} <span class="sub">${esc(x.person)} · ${fmt(x.t)}</span></p>`).join('')}
    <details id="lab-${i}"><summary class="sub">Nguồn gốc kết quả</summary><dl class="kv sm">${Object.entries(LABF).map(([k, n]) => `<div><dt>${n}</dt><dd>${esc(l[k]) || '—'}</dd></div>`).join('')}
      <div style="grid-column:1/-1"><dt>Mã băm lúc lưu</dt><dd class="mono">${esc(l.hash)}</dd></div></dl></details>
    ${canDecide ? `<form class="labf" data-form="labdec" data-i="${i}"><select id="ld-dec-${i}" aria-label="Quyết định với ${esc(l.ten)}">${Object.entries(CFG.LABDEC).map(([k, n]) => `<option value="${k}" ${k === (c.label === 'Đủ căn cứ' ? 'dung' : 'xac_minh') ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>
      <input id="ld-note-${i}" placeholder="Lý do (bắt buộc nếu khác nhãn)" aria-label="Lý do" autocomplete="off"><button class="btn sm" type="submit">Ghi quyết định</button></form>` : ''}</div>`;
}
function detail(f, r) {
  const d = r.data, isS = f === r.sender, isR = f === r.receiver, st = r.state, od = r.overdueH >= CFG.OVERDUE_H, em = r.emergency, recv = FN(r.receiver);
  const editable = isS && (st === 'Nháp' || st === 'Cần bổ sung');
  let btns = '';
  if (isS) {
    if (st === 'Nháp') btns += '<button class="btn pri" data-act="consent">Xin đồng ý của người bệnh</button>';
    if (st === 'Gửi thất bại') btns += '<button class="btn pri" data-act="retry">Gửi lại</button>';
    if (st === 'Cần bổ sung') btns += `<button class="btn pri" data-act="resend">${r.reconsent ? 'Xin đồng ý lại và gửi' : 'Gửi lại sau khi bổ sung'}</button>`;
    if (editable) btns += '<button class="btn" data-act="edit">Sửa thông tin</button>';
    if (st === 'Người bệnh đã đến') btns += '<button class="btn pri" data-act="finish">Hoàn tất chuyển tuyến</button>';
    if (st === 'Người bệnh từ chối') btns += '<button class="btn" data-act="close">Đóng hồ sơ</button>';
    if (st === 'Từ chối tiếp nhận') {
      const alt = recvOptions(f, d.chuyen_khoa, '', r.receiver);
      btns += (alt ? `<span class="field fl"><label for="rd">Chuyển hướng sang</label><select id="rd">${alt}</select></span><button class="btn pri" data-act="redirect">Chuyển hướng</button>`
        : '<span class="note n-warn" style="margin:0">Không còn cơ sở nào khác có chuyên khoa này để chuyển hướng.</span>') + '<button class="btn" data-act="close">Chỉ đóng hồ sơ</button>';
    }
    if (['Nháp', 'Chờ đồng ý', 'Gửi thất bại', 'Đã nhận hồ sơ', 'Cần bổ sung'].includes(st)) btns += '<button class="btn bad" data-act="cancelref">Hủy hồ sơ</button>';
  }
  if (isR) {
    if (st === 'Đã nhận hồ sơ') btns += '<button class="btn pri" data-act="review">Bắt đầu xem xét</button>';
    if (st === 'Đang xem xét') btns += `<span class="field fl"><label for="why">Lý do từ chối hoặc nội dung cần bổ sung</label><input id="why" autocomplete="off"></span>
      <button class="btn pri" data-act="accept">Tiếp nhận</button><button class="btn" data-act="more">Yêu cầu bổ sung</button><button class="btn bad" data-act="reject">Từ chối</button>`;
    if (st === 'Được tiếp nhận' || (em && ['Đã nhận hồ sơ', 'Đang xem xét', 'Cần bổ sung'].includes(st))) btns += `<button class="btn${st === 'Được tiếp nhận' ? ' pri' : ''}" data-act="arrive">Người bệnh đã đến</button>`;
  }
  const waiting = st === 'Chờ đồng ý';
  const codeBox = r.code ? `<p style="margin-top:8px">Đưa cho người bệnh mã hồ sơ <b>${esc(r.id)}</b> và mã xác nhận <span class="code">${esc(r.code)}</span></p>
      <p class="sub" style="margin-top:6px">Người bệnh mở trang <b>/nguoi-benh?ma=${esc(r.id)}</b> trên điện thoại và nhập mã. Mã chỉ dùng một lần.${r.codeLocked ? ' <b>Mã đã bị khóa do nhập sai nhiều lần.</b>' : ''}</p>` : '';
  const codeBtn = `<div class="actions" style="margin-top:8px"><button class="btn sm" data-act="newcode">${r.code ? 'Cấp mã mới' : 'Cấp mã để người bệnh đổi câu trả lời'}</button></div>`;
  const record = `<details class="inner" id="dt-rec"><summary>Ghi nhận trả lời tại quầy</summary><form class="f" data-form="record" style="margin-top:10px">${answerFields('rc', recv)}
      <label class="fl" for="rc-note">Căn cứ (số phiếu có chữ ký, người chứng kiến)<input id="rc-note" autocomplete="off"></label>
      <div class="actions"><button class="btn pri" type="submit">Lưu câu trả lời</button></div></form></details>`;
  const emForm = isS && (st === 'Nháp' || waiting) ? `<details class="inner" id="dt-em"><summary>Ca cấp cứu: gửi ngay</summary><form class="f" data-form="emergency" style="margin-top:10px"><div class="grid2">
      <label class="fl" for="em-kind">Loại ngoại lệ<select id="em-kind"><option>Cấp cứu</option><option>Bắt buộc chữa bệnh</option></select></label>
      <label class="fl" for="em-decider">Người quyết định<input id="em-decider" autocomplete="off"></label>
      <label class="fl" for="em-contact">Đã liên hệ ai ở nơi nhận<input id="em-contact" autocomplete="off"></label>
      <label class="fl" for="em-reason">Lý do không chờ người bệnh trả lời<input id="em-reason" autocomplete="off"></label></div>
      <div class="actions"><button class="btn bad" type="submit">Gửi theo luồng cấp cứu</button></div></form></details>` : '';
  const waitBox = waiting && isS ? `<div class="note n-warn"><p><b>Đang chờ người bệnh trả lời.</b> Cơ sở nhận chưa nhìn thấy hồ sơ này.</p>${codeBox}${codeBtn}</div>` : '';
  const emBox = em ? `<div class="note n-bad"><b>${esc(em.kind)}, không chờ người bệnh trả lời.</b> ${esc(em.reason)}<div class="sub">Quyết định: ${esc(em.decider)} · ${esc(em.contact)} · ${esc(em.person)} ghi lúc ${fmt(em.t)}</div></div>` : '';
  const last = r.steps.length ? r.steps[r.steps.length - 1].reason : r.reason;   // chỉ nêu lý do của bước hiện tại, lý do cũ nằm ở Tiến trình
  const why = last ? `<div class="note ${['Từ chối tiếp nhận', 'Gửi thất bại'].includes(st) ? 'n-bad' : 'n-warn'}"><b>${st === 'Từ chối tiếp nhận' ? 'Lý do từ chối' : st === 'Gửi thất bại' ? 'Lỗi gửi' : 'Ghi chú của cơ sở nhận'}:</b> ${esc(last)}</div>` : '';
  const recon = r.reconsent ? '<div class="note n-warn">Nội dung hồ sơ đã đổi sau khi người bệnh đồng ý, nên cần xin đồng ý lại trước khi gửi.</div>' : '';
  const hid = !isS && r.hidden.length ? `<div class="note n-info">Người bệnh không chia sẻ: ${esc(shareText(r.hidden).toLowerCase())}.</div>` : '';
  const canDecide = isR && ['Đang xem xét', 'Được tiếp nhận', 'Người bệnh đã đến'].includes(st);
  const inp = (k, label, extra = '') => `<label class="fl" for="lb-${k}">${label}<input id="lb-${k}" autocomplete="off" ${extra}></label>`;
  const labForm = editable ? `<details class="inner" id="dt-lab" open><summary>Thêm kết quả xét nghiệm</summary>
    <form class="f" data-form="lab" style="margin-top:10px"><div class="grid2">
      ${inp('ten', 'Tên xét nghiệm')}${inp('ket_qua', 'Kết quả')}${inp('dvdo', 'Đơn vị đo')}${inp('kc', 'Khoảng tham chiếu')}
      ${inp('lay_mau', 'Thời điểm lấy mẫu', `type="datetime-local" max="${simLocal()}"`)}${inp('thoi_diem', 'Thời điểm thực hiện', `type="datetime-local" value="${simLocal()}" max="${simLocal()}"`)}
      ${inp('don_vi', 'Đơn vị thực hiện', 'list="dm"')}${inp('phuong_phap', 'Phương pháp')}${inp('nguoi_lam', 'Người thực hiện')}${inp('nguoi_ky', 'Người ký duyệt')}
      ${inp('ten_nb', 'Tên người bệnh trên phiếu', `value="${esc(d.ho_ten)}"`)}${inp('ma', 'Mã kết quả (để trống thì tự sinh)')}</div>
      <datalist id="dm">${CFG.DIRECTORY.map(x => `<option value="${esc(x)}">`).join('')}</datalist>
      <div class="actions"><button class="btn pri" type="submit">Lưu kết quả</button></div></form></details>` : '';
  const steps = r.steps.length ? `<ol class="steps">${r.steps.map(x => `<li>${pill(x.to)}<div><span class="mono">${fmt(x.t)}</span> · ${esc(whoName(x.who))}${x.person ? ', ' + esc(x.person) : ''}${x.reason ? `<div class="sub">${esc(x.reason)}</div>` : ''}</div></li>`).join('')}</ol>`
    : `<div class="timeline">${r.history.map((h, i) => (i ? '<span>›</span>' : '') + pill(h)).join('')}</div>`;
  const hist = r.audit.map(a => `<tr><td class="mono">${fmt(a.t)}</td><td>${who2(a.who, a.person)}</td><td>${esc(a.action)}</td><td><span class="pill p-${a.ok ? 'good' : 'bad'}">${a.ok ? 'Cho phép' : 'Từ chối'}</span></td></tr>`).join('');
  const keep = ['Chờ đồng ý', 'Đã gửi', 'Gửi thất bại', 'Đã nhận hồ sơ', 'Đang xem xét', 'Cần bổ sung'].includes(st) ? 'Hồ sơ đang xử lý nên chưa bị xóa nội dung theo hạn lưu.'
    : `Nội dung được xóa sau ${r.keepDays} ngày kể từ lần đổi trạng thái cuối (${r.leftDays > 0 ? 'còn ' + r.leftDays + ' ngày' : 'đã đến hạn xóa'}).`;
  const noName = r.hidden.includes('hc') ? '(không chia sẻ họ tên)' : '(chưa có họ tên)';
  return `<div class="panel"><div class="dhead"><div><p class="sub mono">${esc(r.id)}</p><h2>${esc(d.ho_ten || noName)}</h2>
    <p class="sub">${FN(r.sender)} → ${recv}${d.chuyen_khoa ? ' · ' + SPN(d.chuyen_khoa) : ''}${r.parent ? ' · chuyển hướng từ ' + esc(r.parent) : ''}</p></div>${pill(st)}</div>
    ${od ? `<div class="note n-bad">Quá hạn phản hồi ${r.overdueH} giờ (ngưỡng ${CFG.OVERDUE_H} giờ). Cảnh báo này hiện cho cả cơ sở gửi và cơ sở nhận.</div>` : ''}
    ${emBox}${waitBox}${why}${recon}${hid}
    ${btns ? `<div class="actions" style="margin:14px 0 4px">${btns}</div>` : ''}
    ${waiting && isS ? record : ''}${emForm}
    <dl class="kv"><div><dt>Ngày sinh</dt><dd>${fmtDate(d.ngay_sinh) || '—'}</dd></div><div><dt>Giới tính</dt><dd>${esc(d.gioi_tinh) || '—'}</dd></div>
      <div><dt>Số định danh${isS ? '' : ' (che một phần)'}</dt><dd class="mono">${esc(d.dinh_danh) || '—'}</dd></div><div><dt>Chuyên khoa</dt><dd>${SPN(d.chuyen_khoa) || '—'}</dd></div>
      <div><dt>Chẩn đoán sơ bộ</dt><dd>${esc(d.chan_doan) || '—'}</dd></div><div><dt>Lý do chuyển</dt><dd>${esc(d.ly_do) || '—'}</dd></div></dl>
    <div class="hr"></div><div class="sec">Tiến trình</div>${steps}
    <p class="sub" style="margin-top:8px">${keep}</p>
    ${st === 'Nháp' ? '' : `<div class="hr"></div><div class="sec">Quyết định của người bệnh</div>
      ${r.decisions.length ? decisionList(r.decisions) : `<p class="sub">${em ? 'Chưa có, cần bổ sung sau khi ổn định cấp cứu.' : 'Chưa có câu trả lời.'}</p>`}
      ${r.canAnswer && !waiting ? `${r.code ? `<div class="note n-warn">${codeBox}${codeBtn}</div>` : codeBtn}${record}` : ''}`}
    <div class="hr"></div><div class="sec">Kết quả xét nghiệm${r.hidden.includes('xn') ? '' : ` (${r.labs.length})`}</div>
    ${r.labs.length ? `<div class="labs">${r.labs.map((l, i) => labCard(l, i, canDecide)).join('')}</div>
      <p class="sub" style="margin-top:8px">Nhãn chỉ là gợi ý. Mã băm cho biết dữ liệu không đổi kể từ lúc lưu, không chứng minh ai tạo ra kết quả.</p>`
      : `<p class="sub">${r.hidden.includes('xn') ? 'Không được chia sẻ với cơ sở này.' : 'Chưa đính kèm kết quả xét nghiệm.'}</p>`}
    ${labForm}
    <details class="inner" id="dt-aud"><summary>Nhật ký của hồ sơ này (${r.audit.length})</summary>
      <div class="scroll" style="margin-top:8px"><table><thead><tr><th>Thời điểm</th><th>Ai</th><th>Hành động</th><th>Kết quả</th></tr></thead><tbody>${hist}</tbody></table></div></details></div>`;
}

/* ---------- quản trị ---------- */
const dec = n => String(n).replace('.', ',');
const tiles = s => `<div class="stats">
      <div class="stat"><b>${s.total}</b><span>Tổng hồ sơ</span></div><div class="stat${s.waiting ? ' warn' : ''}"><b>${s.waiting}</b><span>Đang chờ nơi nhận trả lời</span></div>
      <div class="stat${s.overdue ? ' bad' : ''}"><b>${s.overdue}</b><span>Quá hạn ${CFG.OVERDUE_H} giờ</span></div><div class="stat"><b>${s.avgResponseH === null ? '—' : dec(s.avgResponseH) + ' giờ'}</b><span>Thời gian phản hồi trung bình</span></div>
      <div class="stat${s.failed ? ' bad' : ''}"><b>${s.failed}</b><span>Gửi thất bại, chưa gửi lại</span></div><div class="stat"><b>${s.emergency}</b><span>Ca cấp cứu</span></div>
      <div class="stat"><b>${s.redirects}</b><span>Lượt chuyển hướng</span></div><div class="stat${s.blocked ? ' bad' : ''}"><b>${s.blocked}</b><span>Lượt truy cập bị chặn</span></div></div>`;
const countTable = (title, obj, label) => { const max = Math.max(1, ...Object.values(obj)); return `<div class="panel"><div class="sec">${title}</div><table class="cnt"><tbody>
    ${Object.entries(obj).map(([k, n]) => `<tr><td>${label ? label(k) : esc(k)}</td><td><span class="barx"><i style="width:${n / max * 100}%"></i></span></td><td class="num">${n}</td></tr>`).join('')}</tbody></table></div>`; };
const breakdown = s => `<div class="panel"><div class="sec">Theo cơ sở nhận</div><div class="scroll"><table><thead><tr><th>Cơ sở</th><th class="num">Hồ sơ đến</th><th class="num">Tiếp nhận</th><th class="num">Từ chối</th><th class="num">Quá hạn</th><th class="num">Phản hồi trung bình</th></tr></thead><tbody>
    ${s.byFac.map(x => `<tr><td><b>${FN(x.fac)}</b></td><td class="num">${x.received}</td><td class="num">${x.accepted}</td><td class="num">${x.rejected}</td><td class="num">${x.overdue}</td><td class="num">${x.avgH === null ? '—' : dec(x.avgH) + ' giờ'}</td></tr>`).join('')}</tbody></table></div></div>
  <div class="two">${countTable('Theo trạng thái', Object.fromEntries(Object.keys(kind).filter(k => s.byState[k]).map(k => [k, s.byState[k]])), pill)}
    <div style="display:grid;gap:18px;align-content:start">${countTable('Câu trả lời của người bệnh', s.answers)}${countTable('Nhãn kết quả xét nghiệm', s.labels, k => `<span class="pill p-${labKind[k]}">${esc(k)}</span>`)}</div></div>`;
function managerView() {
  ui.tab = 'stats';
  return shell(`<span class="lbl">Giám sát</span>${navItem('stats', 'chart', 'Tổng quan')}`, 'Tổng quan', 'Số liệu tổng hợp của toàn mạng lưới, không có nội dung hồ sơ', '', tiles(S.stats) + breakdown(S.stats));
}
function configView() {
  const num = (id, label, v, max) => `<label class="fl" for="${id}">${label}<input id="${id}" type="number" min="1" max="${max}" value="${v}" required></label>`;
  const rows = Object.entries(CFG.FAC).map(([id, f]) => ({ id, ...f })).concat(Array.from({ length: ui.addFac || 0 }, () => ({ id: '', name: '', code: '', support: [], link: true })));
  return `<form class="panel f" data-form="config"><div class="sec" style="margin:0">Ngưỡng</div>
    <div class="grid2">${num('cf-overdue', 'Cảnh báo quá hạn sau (giờ)', CFG.OVERDUE_H, 720)}${num('cf-stale', 'Xét nghiệm tham khảo trong (giờ), mức chung', CFG.STALE_H, 8760)}
      ${num('cf-keepAccepted', 'Lưu hồ sơ được tiếp nhận (ngày)', CFG.KEEP_ACCEPTED, 3650)}${num('cf-keepOther', 'Lưu hồ sơ còn lại (ngày)', CFG.KEEP_OTHER, 3650)}</div>
    <div class="grid2"><label class="fl" for="cf-by">Thời hạn riêng theo xét nghiệm, mỗi dòng: tên = số giờ<textarea id="cf-by" rows="5">${esc(CFG.STALE_BY.map(x => `${x.ten} = ${x.h}`).join('\n'))}</textarea></label>
      <label class="fl" for="cf-dir">Danh mục đơn vị xét nghiệm, mỗi dòng một đơn vị<textarea id="cf-dir" rows="5">${esc(CFG.DIRECTORY.join('\n'))}</textarea></label></div>
    <div class="sec" style="margin:6px 0 0">Danh bạ cơ sở</div>
    <div class="scroll"><table><thead><tr><th>Tên cơ sở</th><th>Mã</th>${Object.keys(CFG.SP).map(k => `<th>${SPN(k)}</th>`).join('')}<th>Kết nối</th></tr></thead><tbody>
      ${rows.map((f, i) => `<tr data-fac="${esc(f.id)}"><td><input class="inp" id="cfn-${i}" value="${esc(f.name)}" aria-label="Tên cơ sở"></td><td><input class="inp" id="cfc-${i}" value="${esc(f.code)}" maxlength="5" style="width:76px" aria-label="Mã cơ sở"></td>
        ${Object.keys(CFG.SP).map(k => `<td><input type="checkbox" id="cfs-${i}-${k}" ${f.support.includes(k) ? 'checked' : ''} aria-label="${SPN(k)}"></td>`).join('')}<td><input type="checkbox" id="cfl-${i}" ${f.link !== false ? 'checked' : ''} aria-label="Đang kết nối"></td></tr>`).join('')}</tbody></table></div>
    <div class="actions"><button class="btn pri" type="submit">Lưu cấu hình</button><button class="btn" type="button" data-act="addfac">Thêm cơ sở</button></div></form>`;
}
const ROLE = { facility: 'Nhân viên cơ sở', manager: 'Quản lý', admin: 'Quản trị' };
function usersView() {
  const pw = ui.newPw ? `<div class="note n-good">Mật khẩu của <b>${esc(ui.newPw.u)}</b>: <span class="code">${esc(ui.newPw.p)}</span><p class="sub" style="margin-top:6px">Chỉ hiện một lần. Chuyển cho người dùng rồi đóng lại.</p><button class="btn sm" data-act="pwdone" style="margin-top:6px">Đã ghi lại</button></div>` : '';
  return `${pw}<div class="panel"><div class="scroll"><table><thead><tr><th>Tên đăng nhập</th><th>Họ tên</th><th>Vai</th><th>Cơ sở</th><th>Tình trạng</th><th></th></tr></thead><tbody>
    ${S.users.map(u => `<tr><td class="mono">${esc(u.username)}</td><td>${esc(u.name)}</td><td>${ROLE[u.role]}</td><td>${u.fac ? FN(u.fac) : '—'}</td><td><span class="pill p-${u.active ? 'good' : 'bad'}">${u.active ? 'Hoạt động' : 'Đã khóa'}</span></td>
      <td><div class="actions"><button class="btn sm" data-act="ureset" data-u="${esc(u.username)}">Cấp lại mật khẩu</button>${u.username === S.me.user ? '' : `<button class="btn sm${u.active ? ' bad' : ''}" data-act="utoggle" data-u="${esc(u.username)}">${u.active ? 'Khóa' : 'Mở khóa'}</button>`}</div></td></tr>`).join('')}</tbody></table></div></div>
  <form class="panel f" data-form="user"><div class="sec" style="margin:0">Thêm tài khoản</div><div class="grid2">
    <label class="fl" for="us-username">Tên đăng nhập<input id="us-username" autocomplete="off" required></label><label class="fl" for="us-name">Họ tên<input id="us-name" autocomplete="off" required></label>
    <label class="fl" for="us-role">Vai<select id="us-role">${Object.entries(ROLE).map(([k, n]) => `<option value="${k}">${n}</option>`).join('')}</select></label>
    <label class="fl" for="us-fac">Cơ sở (chỉ với nhân viên)<select id="us-fac">${Object.keys(CFG.FAC).map(f => `<option value="${f}">${FN(f)}</option>`).join('')}</select></label></div>
    <div class="actions"><button class="btn pri" type="submit">Tạo tài khoản</button></div></form>`;
}
function adminView() {
  if (!['stats', 'audit', 'config', 'users'].includes(ui.tab)) ui.tab = 'stats';
  const s = S.stats;
  const nav = `<span class="lbl">Giám sát</span>${navItem('stats', 'chart', 'Tổng quan')}${navItem('audit', 'list', 'Nhật ký truy cập', s.blocked, s.blocked > 0)}
    <span class="lbl">Hệ thống</span>${navItem('config', 'gear', 'Cấu hình')}${navItem('users', 'users', 'Tài khoản')}`;
  const tools = '';
  if (ui.tab === 'config') return shell(nav, 'Cấu hình', 'Ngưỡng, danh mục và danh bạ cơ sở. Lưu xong có hiệu lực ngay và được ghi nhật ký.', tools, configView());
  if (ui.tab === 'users') return shell(nav, 'Tài khoản', 'Mỗi người một tài khoản, để nhật ký ghi đúng tên người thao tác.', tools, usersView());
  const chain = S.chain.ok ? `<div class="chain ok">${ic('shield')}<span>Chuỗi băm nhật ký toàn vẹn: chưa dòng nào bị sửa hay xóa.</span></div>`
    : `<div class="chain bad">${ic('alert')}<span>Nhật ký bị can thiệp: chuỗi băm hỏng từ dòng số ${S.chain.badSeq}.</span></div>`;
  if (ui.tab === 'stats') {
    const body = `${tiles(s)}
      ${chain}${breakdown(s)}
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
    ${rows.map(a => `<tr data-search="${esc([whoName(a.who), a.person || '', a.action, a.ref].join(' ').toLowerCase())}"><td class="mono">${a.seq}</td><td class="mono">${fmt(a.t)}</td><td>${who2(a.who, a.person)}</td><td>${esc(a.action)}</td><td class="mono">${esc(a.ref)}</td><td><span class="pill p-${a.ok ? 'good' : 'bad'}">${a.ok ? 'Cho phép' : 'Từ chối'}</span></td></tr>`).join('')}</tbody></table></div>
    <p class="empty" id="nofilter-a" hidden>Không có dòng nhật ký khớp bộ lọc.</p></div>`;
  return shell(nav, 'Nhật ký truy cập', 'Mọi lượt mở và thao tác trên hồ sơ, gồm cả lượt bị chặn. Hiển thị 300 dòng gần nhất.', tools, body);
}

/* ---------- vẽ trang ---------- */
function render(keep) {
  if (!CFG) return;
  const keepFocus = document.activeElement && document.activeElement.id;
  /* keep = true (tự cập nhật, tua giờ): giữ lại chữ đang gõ dở thay vì xóa mất */
  const snap = keep ? [...document.querySelectorAll('#app input[id],#app textarea[id],#app select[id]')].filter(e => e.type !== 'file' && e.type !== 'password').map(e => /^(checkbox|radio)$/.test(e.type) ? [e.id, e.checked, 1] : [e.id, e.value]) : [];
  const opened = [...document.querySelectorAll('#app details[id]')].map(e => [e.id, e.open]), sameRef = ui.lastSel === ui.sel; ui.lastSel = ui.sel;
  /* đường dẫn đi theo vai: người bệnh ở /nguoi-benh, nhân viên ở / */
  if (S) { const want = S.me.kind === 'patient' ? '/nguoi-benh' : '/'; if (location.pathname !== want) history.replaceState(null, '', want); }
  let html;
  if (!S) html = loginView();
  else if (S.me.kind === 'facility') html = facilityView(S.me.fac);
  else if (S.me.kind === 'patient') html = patientView();
  else if (S.me.kind === 'manager') html = managerView();
  else html = adminView();
  /* Demo đang tắt: chỉ còn một nút nhỏ ở góc để bật lại (máy chủ chạy DEMO=0 thì không có nút này) */
  if (CFG.demo) html += demoSwitch();   // máy chủ chạy DEMO=0 thì không có nút này
  $('#app').innerHTML = html;
  snap.forEach(([id, v, box]) => { const e = document.getElementById(id); if (!e) return; if (box) e.checked = v; else if (e.value !== v) e.value = v; });
  if (keep && sameRef) opened.forEach(([id, o]) => { const e = document.getElementById(id); if (e) e.open = o; });
  syncIf();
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
  setBusy(true);
  try {
    const d = await api('GET', '/api/refs/' + encodeURIComponent(id));
    if (d.status !== 200) { ui.sel = null; ui.mode = null; toast(d.msg || 'Lỗi: không mở được hồ sơ'); await refresh(); render(); return; }
    await refresh();
    ui.sel = d.id; ui.mode = null; ui.scroll = true;
    if (!R(d.id)) { ui.sel = null; toast('Chặn: không có quyền với hồ sơ này'); }
    render();
  } finally { setBusy(false); }
}

/* ---------- sự kiện ---------- */
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b || busy || b.tagName === 'SELECT' || (b.tagName === 'INPUT' && b.type !== 'checkbox')) return;
  const a = b.dataset.act;
  if (a !== 'bell' && a !== 'seen') ui.bell = false;
  switch (a) {
    case 'logout': return act(api('POST', '/api/logout')).then(() => { Object.assign(ui, { tab: 'sent', sel: null, mode: null, pw: false }); render(); });
    case 'pwtoggle': ui.pw = !ui.pw; return render(true);
    case 'bell': ui.bell = !ui.bell; return render(true);
    case 'seen': return act(api('POST', '/api/notices/seen'), true);
    case 'addfac': ui.addFac = (ui.addFac || 0) + 1; return render(true);
    case 'pwdone': ui.newPw = null; return render(true);
    case 'ureset': if (!confirm(`Cấp lại mật khẩu cho ${b.dataset.u}? Mật khẩu cũ hết dùng được.`)) return; return userAct({ act: 'reset', username: b.dataset.u });
    case 'utoggle': return userAct({ act: 'toggle', username: b.dataset.u });
    case 'retry': return act(refOp('retry'));
    case 'arrive': return act(refOp('arrive'));
    case 'tab': ui.newPw = null; ui.addFac = 0; ui.tab = b.dataset.v; ui.sel = null; ui.mode = null; render(); return window.scrollTo(0, 0);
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
    case 'tick': return act(api('POST', '/api/admin/tick', { hours: +b.dataset.h }), true);
    case 'purge': return act(api('POST', '/api/admin/purge'));
    case 'reset': if (!confirm('Xóa toàn bộ dữ liệu và nhật ký, nạp lại dữ liệu mẫu?')) return; return act(api('POST', '/api/admin/reset')).then(() => { ui.sel = null; render(); });
    case 'onlyb': ui.onlyBlocked = b.checked; return render();
    case 'csvsample': { const t = $('#csv-in'); if (t) t.value = 'HoTen,NgaySinh,GioiTinh,ChuyenKhoa,LyDo\nĐặng Thị M,02/02/1958,2,Tim mạch,Khó thở khi gắng sức'; return; }
    case 'csvfill': return csvFill($('#csv-in').value);
  }
});
const userAct = body => act(api('POST', '/api/admin/user', body), true).then(d => { if (d && d.ok && d.password) ui.newPw = { u: d.username, p: d.password }; if (d && d.ok) render(); return d; });
document.addEventListener('change', e => {
  const t = e.target;
  if (t.type === 'radio') syncIf();
  if (t.id === 'l-role') return pickRole(t.value);
  if (t.id === 'p-pick') return pickPending(t.value);
  if (t.id === 'l-user' && $('#l-role')) $('#l-role').value = DEMO_USERS[t.value.trim().toLowerCase()] ? t.value.trim().toLowerCase() : '';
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
    setBusy(true);
    try {
      const u = val('l-user').toLowerCase(), pw = k === 'login' ? document.getElementById('l-pass').value : '';
      const d = k === 'login'
        ? (DEMO_ON() && pw === DEMO_PW && DEMO_USERS[u] ? await api('POST', '/api/demo/login', { as: DEMO_USERS[u] }) : await api('POST', '/api/login', { username: u, password: pw }))
        : await api('POST', '/api/patient/login', { ref: val('p-ref'), code: val('p-code') });
      if (!d.ok) return toast(d.msg || 'Lỗi: không đăng nhập được');
      if (k === 'login' && DEMO_USERS[u]) try { localStorage.setItem('ct-demo-role', u); } catch (err) { /* không lưu được thì lần sau chọn lại */ }
      Object.assign(ui, { tab: 'sent', sel: null, mode: null, pw: false, q: '', fs: '', qa: '' });
      await refresh(); render(); window.scrollTo(0, 0); toast(d.msg);
    } finally { setBusy(false); }
    return;
  }
  if (k === 'pw') return act(api('POST', '/api/password', { old: document.getElementById('pw-old').value, new: document.getElementById('pw-new').value })).then(d => { if (d && d.ok) { ui.pw = false; render(); } });
  if (k === 'lookup') { const id = val('lk').toUpperCase(); if (id) openRef(id); return; }
  if (k === 'create') {
    const rc = val('f-receiver'); if (!rc) return toast('Chặn: chưa chọn cơ sở nhận');
    setBusy(true);
    try {
      const d = await api('POST', '/api/refs', { receiver: rc, data: formData(), consent: !!e.submitter && e.submitter.value === 'consent' });
      if (d.ok) Object.assign(ui, { sel: d.id, mode: null, tab: 'sent', csvOpen: false, scroll: true });
      await refresh(); render(!d.ok); toast(d.msg);
    } finally { setBusy(false); }
    return;
  }
  if (k === 'edit') return act(refOp('edit', { data: formData() }), true).then(d => { if (d && d.ok) { ui.mode = null; render(); } });
  if (k === 'lab') {
    const lab = Object.fromEntries(['ten', 'ket_qua', 'dvdo', 'kc', 'lay_mau', 'thoi_diem', 'don_vi', 'phuong_phap', 'nguoi_lam', 'nguoi_ky', 'ten_nb', 'ma'].map(x => [x, val('lb-' + x)]));
    return act(refOp('lab', { lab }));
  }
  if (k === 'labdec') { const i = +e.target.dataset.i; const d = await act(refOp('labdec', { i, dec: val('ld-dec-' + i), note: val('ld-note-' + i) }), true); if (d && d.ok) render(); return; }
  if (k === 'emergency') return act(refOp('emergency', { kind: val('em-kind'), decider: val('em-decider'), reason: val('em-reason'), contact: val('em-contact') }), true).then(d => { if (d && d.ok) render(); });
  if (k === 'answer' || k === 'record') {
    const ans = readAnswer(k === 'answer' ? 'pa' : 'rc');
    if (!ans) return toast('Chặn: chưa chọn đồng ý hay không chuyển');
    if (k === 'answer' && ans.transfer && !ans.share.length && !confirm('Bạn chưa chọn phần dữ liệu nào. Nơi nhận sẽ không xem được nội dung hồ sơ. Vẫn gửi?')) return;
    if (k === 'answer' && !ans.transfer && !confirm('Không chuyển tuyến? Bệnh viện đang điều trị sẽ được báo.')) return;
    return act(k === 'answer' ? api('POST', '/api/patient/answer', ans) : refOp('record', Object.assign(ans, { note: val('rc-note') })), true).then(d => { if (d && d.ok) render(); });
  }
  if (k === 'user') return userAct({ act: 'add', username: val('us-username'), name: val('us-name'), role: val('us-role'), fac: val('us-fac') });
  if (k === 'config') {
    const lines = id => val(id).split('\n').map(x => x.trim()).filter(Boolean), n = id => Number(val(id));
    const body = { overdue: n('cf-overdue'), stale: n('cf-stale'), keepAccepted: n('cf-keepAccepted'), keepOther: n('cf-keepOther'), directory: lines('cf-dir'),
      staleBy: lines('cf-by').map(x => { const p = x.lastIndexOf('='); return { ten: p < 0 ? x : x.slice(0, p).trim(), h: p < 0 ? null : Number(x.slice(p + 1)) }; }),
      facs: [...e.target.querySelectorAll('tr[data-fac]')].map((tr, i) => ({ id: tr.dataset.fac || null, name: val('cfn-' + i), code: val('cfc-' + i), support: Object.keys(CFG.SP).filter(sp => on(`cfs-${i}-${sp}`)), link: on('cfl-' + i) })).filter(f => f.id || f.name || f.code) };
    return act(api('POST', '/api/admin/config', body), true).then(d => { if (d && d.ok) { ui.addFac = 0; render(); } });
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
const DEMO_USERS = { 'bv-angiang': 'A', 'bv-choray': 'B', 'bv-giadinh': 'C', 'bv-115': 'D', 'quanly': 'manager', 'quantri': 'admin' };
/* Nhiều máy cùng trình bày, mỗi máy một vai: người dùng tự chọn vai, máy nhớ vai đó cho lần đăng nhập sau. */
const demoRole = () => { try { const u = localStorage.getItem('ct-demo-role'); return DEMO_USERS[u] ? u : ''; } catch (e) { return ''; } };
const roleName = u => { const f = DEMO_USERS[u]; return f === 'manager' ? 'Quản lý' : f === 'admin' ? 'Quản trị hệ thống' : `${f === 'A' ? 'Nơi gửi' : 'Nơi nhận'}: ${whoName(f)}`; };
const rolePicker = role => !DEMO_ON() ? '' : `
        <label class="fl" for="l-role">Vai trò<select id="l-role"><option value="">Chọn vai trò</option>${Object.keys(DEMO_USERS).map(u => `<option value="${u}" ${u === role ? 'selected' : ''}>${esc(roleName(u))}</option>`).join('')}<option value="patient">Người bệnh hoặc người nhà</option></select></label>`;
const pendingOptions = cur => `<option value="">${PENDING.length ? 'Chọn hồ sơ' : 'Chưa có hồ sơ nào đang chờ'}</option>` + PENDING.map(x => `<option value="${esc(x.id)}" ${x.id === cur ? 'selected' : ''}>${esc(x.id)} · ${esc(x.ho_ten)}</option>`).join('');
function pickRole(u) {
  if (typing) typing.stop();
  if (u === 'patient') return location.assign('/nguoi-benh');
  $('#l-user').value = u; $('#l-pass').value = u ? DEMO_PW : '';
}
function pickPending(id) {
  if (typing) typing.stop();
  const p = PENDING.find(x => x.id === id); $('#p-ref').value = p ? p.id : ''; $('#p-code').value = p ? p.code : '';
}
/* Trang người bệnh chưa đăng nhập: cập nhật danh sách chờ để thấy hồ sơ máy khác vừa gửi, không đụng vào ô đang nhập */
async function refreshPending() {
  const d = await api('GET', '/api/demo/pending'), el = $('#p-pick'); if (!d.ok || !el || document.activeElement === el) return;
  PENDING = d.refs || []; const cur = el.value; el.innerHTML = pendingOptions(cur);
  if (cur && !el.value) pickPending('');
}
/* Người bệnh mẫu cho form tạo hồ sơ. Mỗi lần bấm "Tạo hồ sơ mới" lấy người kế tiếp; mỗi người cho thấy một tình huống khác:
   cơ sở nhận còn khả năng, cơ sở nhận đang hạn chế (hệ thống gợi ý nơi thay thế), cơ sở chưa cập nhật năng lực, hồ sơ thiếu thông tin. */
const SAMPLES = [
  { ho_ten: 'Hoàng Văn Bình', ngay_sinh: '1958-07-21', gioi_tinh: 'Nam', dinh_danh: '089058004512', chuyen_khoa: 'TM', receiver: 'C',
    chan_doan: 'Suy tim cấp trên nền tăng huyết áp', ly_do: 'Khó thở tăng dần, cần theo dõi tại đơn vị hồi sức tim mạch' },
  { ho_ten: 'Phan Thị Hạnh', ngay_sinh: '1962-03-09', gioi_tinh: 'Nữ', dinh_danh: '089162002287', chuyen_khoa: 'TM', receiver: 'B',
    chan_doan: 'Hội chứng vành cấp không ST chênh lên', ly_do: 'Cần chụp mạch vành trong 24 giờ' },
  { ho_ten: 'Đỗ Thị Lan', ngay_sinh: '1949-11-03', gioi_tinh: 'Nữ', dinh_danh: '089149007781', chuyen_khoa: 'CT', receiver: 'B',
    chan_doan: 'Gãy liên mấu chuyển xương đùi phải', ly_do: 'Cần phẫu thuật kết hợp xương, có bệnh tim kèm theo nên nguy cơ gây mê cao' },
  { ho_ten: 'Ngô Minh Khang', ngay_sinh: '2020-02-14', gioi_tinh: 'Nam', dinh_danh: '089220001936', chuyen_khoa: 'NK', receiver: 'C',
    chan_doan: 'Viêm phổi tái diễn, nghi dị vật đường thở bỏ quên', ly_do: 'Đã ổn định, cần nội soi phế quản nhi' },
  { ho_ten: 'Trương Quốc Việt', ngay_sinh: '1995-12-02', gioi_tinh: 'Nam', dinh_danh: '089095006643', chuyen_khoa: 'CT', receiver: 'C',
    chan_doan: 'Gãy khung chậu do tai nạn giao thông, huyết động ổn định', ly_do: 'Cần phẫu thuật kết hợp xương chậu' },
  { ho_ten: 'Đoàn Văn Phúc', ngay_sinh: '1970-05-18', gioi_tinh: 'Nam', dinh_danh: '089070008810', chuyen_khoa: 'TM', receiver: 'D',
    chan_doan: 'Block nhĩ thất độ II, từng choáng váng', ly_do: 'Cần đánh giá đặt máy tạo nhịp vĩnh viễn' },
  { ho_ten: 'Lâm Bảo Ngọc', ngay_sinh: '2023-08-27', gioi_tinh: 'Nữ', dinh_danh: '', chuyen_khoa: 'NK', receiver: 'C',
    chan_doan: 'Tiêu chảy kéo dài, chậm tăng cân', ly_do: 'Cần tìm nguyên nhân tại khoa tiêu hóa nhi' },
  { ho_ten: 'Kiều Thị Thu', ngay_sinh: '', gioi_tinh: 'Nữ', dinh_danh: '', chuyen_khoa: 'CT', receiver: 'B',   // cố ý thiếu: xin đồng ý sẽ bị chặn
    chan_doan: 'Gãy xương cánh tay trái', ly_do: '' },
];
/* Kết quả xét nghiệm mẫu. Có mẫu đơn vị nằm ngoài danh mục, để thấy nhãn "Cần xem lại". */
const L1 = { don_vi: 0, nguoi_lam: 'KTV. Huỳnh Văn Lộc', nguoi_ky: 'BS. Cao Thị Mai' }, L2 = { don_vi: 1, nguoi_lam: 'KTV. Ngô Thị Bích', nguoi_ky: 'BS. Đoàn Hải Yến' },
  LX = { don_vi: 'Phòng khám tư nhân An Khang', nguoi_lam: 'KTV. Lê Thị Hoa', nguoi_ky: '' };   // ngoài danh mục và thiếu người ký
/* Mỗi người bệnh mẫu có bộ xét nghiệm khớp chẩn đoán; hồ sơ khác dùng bộ chung theo chuyên khoa. */
const XN = (ten, ket_qua, dvdo, kc, phuong_phap, who) => ({ ten, ket_qua, dvdo, kc, phuong_phap, ...who });
const XQ = (ten, ket_qua) => XN(ten, ket_qua, '', '', 'X-quang kỹ thuật số', L2), SA = (ten, ket_qua) => XN(ten, ket_qua, '', '', 'Siêu âm Doppler', L2);
const DM = XN('Đông máu cơ bản', 'PT 12,8', 'giây', '11,0 – 13,5', 'Đo thời gian đông', LX), URE = XN('Urê máu', '6,1', 'mmol/L', '2,5 – 7,5', 'Động học enzym', L1);
const BNP = XN('NT-proBNP', '4.820', 'pg/mL', '< 125', 'Miễn dịch phát quang', LX), NA = XN('Điện giải đồ', 'Natri 137', 'mmol/L', '135 – 145', 'Điện cực chọn lọc ion', LX);
const KALI = XN('Kali máu', '4,2', 'mmol/L', '3,5 – 5,0', 'Điện cực chọn lọc ion', L1), CTM = (kq, kc) => XN('Công thức máu', kq, 'G/L', kc, 'Đếm tế bào tự động', L1);
const LAB_SAMPLES = {
  TM: [KALI, XN('Creatinin máu', '78', 'µmol/L', '44 – 106', 'Enzym so màu', L1), DM],
  CT: [CTM('Bạch cầu 8,1', '4,0 – 10,0'), URE, DM],
  NK: [XN('CRP', '24', 'mg/L', '< 5', 'Miễn dịch đo độ đục', L1), CTM('Bạch cầu 12,6', '5,0 – 14,5'), NA],
  'Hoàng Văn Bình': [SA('Siêu âm tim', 'EF 38%, giảm động vách'), KALI, BNP],
  'Phan Thị Hạnh': [XN('Troponin T', '0,085', 'ng/mL', '< 0,014', 'Miễn dịch điện hóa phát quang', L1), SA('Siêu âm tim', 'EF 52%, giảm động thành dưới'), DM],
  'Đỗ Thị Lan': [XQ('X-quang khớp háng phải', 'Gãy liên mấu chuyển xương đùi phải'), URE, DM],
  'Ngô Minh Khang': [XQ('X-quang ngực thẳng', 'Đám mờ thùy dưới phổi phải'), CTM('Bạch cầu 13,8', '5,0 – 14,5'), NA],
  'Trương Quốc Việt': [XQ('X-quang khung chậu thẳng', 'Gãy ngành mu và cánh chậu trái'), XN('Công thức máu', 'Hemoglobin 118', 'g/L', '130 – 170', 'Đếm tế bào tự động', L1), DM],
  'Đoàn Văn Phúc': [KALI, SA('Siêu âm tim', 'EF 58%, không hẹp hở van đáng kể'), DM],
  'Lâm Bảo Ngọc': [XN('Điện giải đồ', 'Natri 133', 'mmol/L', '135 – 145', 'Điện cực chọn lọc ion', L1), CTM('Bạch cầu 9,4', '5,0 – 14,5'), XN('Albumin máu', '31', 'g/L', '35 – 50', 'So màu', LX)],
};
const FIELD_SAMPLES = { 'em-decider': ['BS. Nguyễn Hữu Phước, trưởng kíp trực'], 'em-contact': ['Đã gọi trực cấp cứu nơi nhận, số máy trực'], 'em-reason': ['Người bệnh hôn mê, chưa liên lạc được thân nhân'],
  'rc-note': ['Phiếu đồng ý có chữ ký, số 112/PĐY'], 'rc-name': ['Trần Minh Đức'], 'rc-relation': ['Em họ'], 'pa-name': ['Lê Thị Hồng'], 'pa-relation': ['Em họ'],
  'us-username': ['bs.thanh', 'dd.hoa'], 'us-name': ['BS. Bùi Công Thành', 'ĐD. Mai Thị Hoa'] };
const LAB_NOTES = ['Gọi khoa xét nghiệm nơi gửi để đối chiếu', 'Cần chỉ số mới nhất trước can thiệp', 'Đã đối chiếu bản gốc qua điện thoại'];
const REASONS = { '': ['Hết giường, đề nghị chuyển cơ sở khác', 'Không có bác sĩ chuyên khoa trực trong 24 giờ tới'],
  TM: ['Bổ sung điện tâm đồ 12 chuyển đạo và siêu âm tim'], CT: ['Bổ sung phim chụp cắt lớp trước khi tiếp nhận'], NK: ['Bổ sung X-quang ngực và công thức máu'] };
const AUDIT_FILTERS = ['Bệnh viện Nhân dân 115', 'Từ chối tiếp nhận', 'Người bệnh', 'Truy cập trái phép', '-0014', 'Trần Quốc Huy'];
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
  const ref = ui.sel && R(ui.sel), sp = (ref && ref.data.chuyen_khoa) || (S && S.ref && S.ref.chuyen_khoa) || '', labs = LAB_SAMPLES[ref && ref.data.ho_ten] || LAB_SAMPLES[sp] || LAB_SAMPLES.TM;
  if (sp === 'NK' && /^(pa|rc)-(name|relation)$/.test(id)) return id.endsWith('name') ? 'Nguyễn Thị Hồng' : 'Mẹ';   // trẻ em: cha mẹ trả lời
  if (id === 'lb-ten') ui.labPick = turn('lab');                 // ba ô xét nghiệm dùng chung một mẫu
  const lab = labs[(ui.labPick || 0) % labs.length];
  if (FIELD_SAMPLES[id]) return pick(FIELD_SAMPLES[id], id);
  if (id.startsWith('ld-note-')) return pick(LAB_NOTES, 'ldn');
  if (id.startsWith('lb-') && id.slice(3) in lab && id !== 'lb-don_vi') return lab[id.slice(3)] || null;
  switch (id) {
    case 'l-pass': return DEMO_USERS[val('l-user').toLowerCase()] ? DEMO_PW : null;   // tên đăng nhập lấy từ ô Vai trò
    case 'p-code': { const p = PENDING.find(x => x.id === val('p-ref').toUpperCase()) ; return p ? p.code : null; }
    case 'lb-don_vi': return typeof lab.don_vi === 'number' ? CFG.DIRECTORY[lab.don_vi] : lab.don_vi;
    case 'lb-lay_mau': return new Date(now() + 6 * HOUR).toISOString().slice(0, 16);   // một giờ trước, giờ Việt Nam
    case 'why': return pick([REASONS[''][0], ...(REASONS[sp] || []), REASONS[''][1]], 'why');
    case 'lk': {   // mã không thuộc cơ sở này (bị chặn), hoặc mã không tồn tại
      const others = []; for (let i = 1; i <= 18; i++) { const x = refEx(i); if (!R(x)) others.push(x); }
      const own = (S && S.refs || []).map(r => r.id);   // cơ sở thấy hết mọi mã mẫu (như nơi gửi): mở hồ sơ của mình, rồi mã không tồn tại
      return pick(others.length ? others.slice(0, 3).concat(refEx(999)) : own.slice(-2).concat(refEx(999)), 'lk');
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
  try { localStorage.setItem('ct-demo-view', ui.demoView ? '1' : '0'); } catch (e) { /* không lưu được thì thôi */ }
  ui.pw = false;
  if (ui.demoView) await refresh();
  render(true);
  toast(ui.demoView ? 'Demo bật: bấm vào ô nào, ô đó tự điền' : 'Demo tắt: không tự điền nữa');
}
document.addEventListener('keydown', e => { if (e.ctrlKey && e.shiftKey && (e.key === 'D' || e.key === 'd')) { e.preventDefault(); toggleDemo(); } });

/* ---------- khởi động và tự cập nhật ---------- */
(async function boot() {
  const c = await api('GET', '/api/config');
  if (c.status !== 200) { $('#app').innerHTML = '<div class="splash" role="alert"><h1>Không kết nối được máy chủ</h1><p>Kiểm tra mạng rồi thử lại.</p><button class="btn lg" id="reload">Tải lại trang</button></div>'; $('#reload').onclick = () => location.reload(); return; }
  CFG = c;
  await refresh();
  render();
  /* Nhiều máy dùng chung dữ liệu: cứ 15 giây tải lại, trừ khi đang gõ hoặc đang mở biểu mẫu */
  setInterval(async () => {
    if (!S && !busy && !document.hidden && DEMO_ON() && onPatientPage()) return refreshPending();
    if (!S || busy || document.hidden || ui.mode || ui.pw || ui.newPw || ui.tab === 'config') return;
    const a = document.activeElement;
    if (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && a.id !== 'lk') return;
    await refresh();
    render(true);
  }, 15000);
})();
