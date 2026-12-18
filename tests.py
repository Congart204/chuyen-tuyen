"""Kiểm thử máy chủ qua HTTP: phân quyền, luồng nghiệp vụ, nhật ký.
Chạy:  python tests.py     (dùng cơ sở dữ liệu tạm, không đụng tới data.db)
"""
import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request

TMP = tempfile.mkdtemp()
os.environ['DB_PATH'] = os.path.join(TMP, 'test.db')
os.environ['ACCOUNTS_FILE'] = os.path.join(TMP, 'acc.txt')
os.environ['DEMO'] = '1'
os.environ['SEED_EXTRA'] = '0'     # phần lớn kiểm thử dùng 4 hồ sơ gốc; bộ hồ sơ mẫu đầy đủ được kiểm ở cuối
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except AttributeError:
    pass

server.Handler.log_message = lambda *a: None      # tắt dòng nhật ký truy cập cho gọn
PW = server.init_db(write_accounts=False)
srv = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{srv.server_address[1]}'
passed = failed = 0


def check(name, cond, extra=''):
    global passed, failed
    if cond:
        passed += 1
        print('  ĐẠT  ', name)
    else:
        failed += 1
        print('  HỎNG ', name, extra)


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else (b'{}' if method == 'POST' else None)
        h = {'Content-Type': 'application/json'} if method == 'POST' else {}
        h.update(headers or {})
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
        try:
            with self.op.open(req) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def login(self, user):
        return self.call('POST', '/api/login', {'username': user, 'password': PW[user]})

    def login2(self, who):
        return self.call('POST', '/api/demo/login', {'as': who})

    def state(self):
        return self.call('GET', '/api/state')[1]

    def ref(self, rid):
        return next((r for r in self.state().get('refs', []) if r['id'] == rid), None)


YEAR = server.datetime.fromtimestamp(server.now() / 1000, server.VN).year      # cố định: phần sau có tua giờ qua năm mới


def I(n):
    """Mã hồ sơ thứ n do cơ sở A tạo, ví dụ CT-AG-2026-0001."""
    return f"CT-AG-{YEAR}-{n:04d}"


def lab(**kw):
    """Một kết quả xét nghiệm đủ trường và hợp lệ; truyền tham số để đổi từng trường."""
    t = server.now()
    return dict({'ten': 'Kali máu', 'lay_mau': server.fmt_vn(t - 2 * server.HOUR), 'thoi_diem': server.fmt_vn(t - server.HOUR),
                 'don_vi': server.DIRECTORY[0], 'nguoi_lam': 'KTV. Thử', 'nguoi_ky': 'BS. Thử', 'ket_qua': '4,1', 'dvdo': 'mmol/L',
                 'kc': '3,5 - 5,0', 'phuong_phap': 'ISE', 'ten_nb': 'Võ Văn T'}, **kw)


A, B, C, D, X = Client(), Client(), Client(), Client(), Client()

print('Đăng nhập')
check('chưa đăng nhập thì bị chặn', A.call('GET', '/api/state')[0] == 401)
check('sai mật khẩu bị từ chối', A.call('POST', '/api/login', {'username': 'bv-angiang', 'password': 'sai'})[0] == 401)
for c, u in ((A, 'bv-angiang'), (B, 'bv-choray'), (C, 'bv-giadinh'), (D, 'bv-115'), (X, 'quantri')):
    check(f'{u} đăng nhập được', c.login(u)[0] == 200)
check('mật khẩu không lưu dạng chữ thường', all(PW[u] not in str(tuple(r)) for r in server.q('SELECT * FROM users') for u in PW))

print('Phân quyền xem')
ids = lambda c: sorted(r['id'] for r in c.state()['refs'])
check('A thấy 4 hồ sơ mình gửi', ids(A) == [I(1), I(2), I(3), I(4)], ids(A))
check('B chỉ thấy CT-001 (CT-003 đã bị B từ chối)', ids(B) == [I(1)], ids(B))
check('C chưa thấy gì (CT-002 chưa có đồng ý)', ids(C) == [], ids(C))
check('D tra CT-001 bị chặn', D.call('GET', '/api/refs/' + I(1))[0] == 403)
check('D thao tác CT-001 bị chặn', D.call('POST', '/api/refs/' + I(1) + '/accept')[0] == 403)
audit = X.state()['audit']
check('nhật ký ghi lượt truy cập trái phép của D', any(a['who'] == 'D' and a['action'] == 'Truy cập trái phép' and not a['ok'] for a in audit))
check('cơ sở không xem được trang quản trị', A.call('POST', '/api/admin/purge')[0] == 403)
check('quản trị không xem được nội dung hồ sơ', 'refs' not in X.state())

print('Phản hồi của cơ sở nhận')
check('CT-001 đang quá hạn phản hồi', B.ref(I(1))['overdueH'] >= 24)
check('A không được tiếp nhận thay B', A.call('POST', '/api/refs/' + I(1) + '/accept')[0] == 403)
check('từ chối khi trống lý do bị chặn', B.call('POST', '/api/refs/' + I(1) + '/reject', {'reason': ''})[0] == 400)
check('từ chối có lý do thành công', B.call('POST', '/api/refs/' + I(1) + '/reject', {'reason': 'Hết giường'})[0] == 200)
check('sau khi từ chối, B mất quyền xem CT-001', B.call('GET', '/api/refs/' + I(1))[0] == 403 and ids(B) == [])

print('Đồng ý của người bệnh')
code2 = A.ref(I(2))['code']
check('cơ sở gửi thấy mã xác nhận 6 số', bool(code2) and len(code2) == 6)
check('cơ sở nhận không thấy mã', all(r.get('code') is None for r in C.state()['refs']))
P = Client()
check('người bệnh nhập sai mã bị chặn', P.call('POST', '/api/patient/login', {'ref': I(2), 'code': '000000' if code2 != '000000' else '111111'})[0] == 401)
check('người bệnh nhập đúng mã vào được', P.call('POST', '/api/patient/login', {'ref': I(2), 'code': code2})[0] == 200)
check('người bệnh không gọi được chức năng cơ sở', P.call('POST', '/api/refs/' + I(2) + '/accept')[0] == 403)
check('người bệnh đồng ý', P.call('POST', '/api/patient/answer', {'transfer': True, 'share': ['hc', 'ls', 'xn']})[0] == 200)
c2 = C.ref(I(2))
check('C thấy CT-002 sau khi có đồng ý', c2 is not None and c2['state'] == 'Đã nhận hồ sơ')
check('C chỉ thấy số định danh đã che', c2 and '•' in c2['data']['dinh_danh'] and A.ref(I(2))['data']['dinh_danh'] == '079171000456')
check('mã chỉ dùng một lần', Client().call('POST', '/api/patient/login', {'ref': I(2), 'code': code2})[0] == 401)

print('Khóa mã khi đoán sai')
check('A xin đồng ý CT-004', A.call('POST', '/api/refs/' + I(4) + '/consent')[0] == 200)
code4 = A.ref(I(4))['code']
wrong = '000000' if code4 != '000000' else '111111'
for _ in range(5):
    server.FAILS.clear()                       # bỏ giới hạn theo IP để thử riêng giới hạn theo mã
    Client().call('POST', '/api/patient/login', {'ref': I(4), 'code': wrong})
server.FAILS.clear()
check('sai 5 lần thì mã bị khóa, kể cả nhập đúng', Client().call('POST', '/api/patient/login', {'ref': I(4), 'code': code4})[0] == 403)
check('cấp mã mới', A.call('POST', '/api/refs/' + I(4) + '/newcode')[0] == 200)
code4 = A.ref(I(4))['code']
P4 = Client()
check('mã mới dùng được', P4.call('POST', '/api/patient/login', {'ref': I(4), 'code': code4})[0] == 200)
check('người bệnh từ chối', P4.call('POST', '/api/patient/answer', {'transfer': False})[0] == 200 and A.ref(I(4))['state'] == 'Người bệnh từ chối')

print('Chuyển hướng')
check('không chuyển hướng về nơi vừa từ chối', A.call('POST', '/api/refs/' + I(3) + '/redirect', {'newFac': 'B'})[0] == 400)
check('không chuyển hướng sang cơ sở rỗng', A.call('POST', '/api/refs/' + I(3) + '/redirect', {'newFac': ''})[0] == 400)
st, res = A.call('POST', '/api/refs/' + I(3) + '/redirect', {'newFac': 'C'})
check('chuyển hướng sang C tạo hồ sơ mới', st == 200 and res.get('id') == I(5), res)
n5 = A.ref(I(5))
check('hồ sơ mới chờ đồng ý, mang theo gốc', n5['state'] == 'Chờ đồng ý' and n5['parent'] == I(3) and A.ref(I(3))['state'] == 'Đã đóng')

print('Bổ sung và xin đồng ý lại')
P5 = Client()
P5.call('POST', '/api/patient/login', {'ref': I(5), 'code': A.ref(I(5))['code']})
P5.call('POST', '/api/patient/answer', {'transfer': True, 'share': ['hc', 'ls', 'xn']})
C.call('POST', '/api/refs/' + I(5) + '/review')
check('C yêu cầu bổ sung', C.call('POST', '/api/refs/' + I(5) + '/more', {'reason': 'Cần điện tâm đồ'})[0] == 200)
data = dict(A.ref(I(5))['data'], ly_do='Đau ngực, đã có điện tâm đồ')
check('A sửa hồ sơ', A.call('POST', '/api/refs/' + I(5) + '/edit', {'data': data})[0] == 200)
check('gửi lại cần xin đồng ý lại', A.call('POST', '/api/refs/' + I(5) + '/resend')[0] == 200 and A.ref(I(5))['state'] == 'Chờ đồng ý')
check('phiên người bệnh cũ không trả lời được lần mới', P5.call('POST', '/api/patient/answer', {'transfer': True, 'share': ['hc', 'ls', 'xn']})[0] == 401)
check('C không thấy hồ sơ khi đang chờ đồng ý lại', C.ref(I(5)) is None)

print('Kiểm tra dữ liệu và chống sửa ngầm')
check('ngày sinh sai định dạng bị chặn', A.call('POST', '/api/refs', {'receiver': 'B', 'data': {'ho_ten': 'X', 'ngay_sinh': '31/02/2000'}})[0] == 400)
check('cơ sở nhận không hợp lệ bị chặn', A.call('POST', '/api/refs', {'receiver': 'A', 'data': {'ho_ten': 'X'}})[0] == 400)
st, res = A.call('POST', '/api/refs', {'receiver': 'B', 'data': {'ho_ten': 'Võ Văn T', 'ngay_sinh': '1990-01-02', 'chuyen_khoa': 'TM', 'ly_do': 'Khó thở'}})
rid = res.get('id')
check('cơ sở gửi thêm được kết quả xét nghiệm',A.call('POST', f'/api/refs/{rid}/lab', {'lab': lab(lay_mau='2020-01-01 07:00', thoi_diem='2020-01-01 08:00')})[0] == 200)
check('kết quả cũ bị gắn nhãn cần xem lại', 'cũ hơn' in ' '.join(A.ref(rid)['labs'][0]['check']['why']))
A.call('POST', f'/api/refs/{rid}/tamper', {'i': 0})
check('sửa ngầm bị phát hiện qua mã băm', 'mã băm không khớp' in ' '.join(A.ref(rid)['labs'][0]['check']['why']))
check('chỉ cơ sở gửi thêm được xét nghiệm', B.call('POST', f'/api/refs/{rid}/lab', {'lab': {'ten': 'x'}})[0] == 403)

print('Bảo mật yêu cầu')
check('yêu cầu từ trang khác bị chặn', A.call('POST', '/api/refs/' + I(2) + '/finish', headers={'Origin': 'http://evil.example'})[0] == 403)
check('không đọc được tệp ngoài thư mục static', Client().call('GET', '/../server.py')[0] == 404)

print('Hạn lưu và nhật ký')
X.call('POST', '/api/admin/tick', {'hours': 744})
X.call('POST', '/api/admin/purge')
purged = {r[0] for r in server.q('SELECT id FROM refs WHERE purged=1')}
active = {r[0] for r in server.q("SELECT id FROM refs WHERE state IN ('Chờ đồng ý','Đã nhận hồ sơ','Gửi thất bại','Đang xem xét','Cần bổ sung')")}
check('hồ sơ đã kết thúc bị xóa nội dung sau hạn', {I(1), I(3), I(4)} <= purged, purged)
check('hồ sơ đang xử lý không bị xóa', not (purged & active), purged & active)
check('chuỗi nhật ký toàn vẹn', X.state()['chain']['ok'])
server.q("UPDATE audit SET action='Xem hồ sơ' WHERE who='D' AND action='Truy cập trái phép'")
server.DB.commit()
check('sửa một dòng nhật ký thì chuỗi báo hỏng', X.state()['chain']['ok'] is False)

print('Đổi mật khẩu')
check('mật khẩu mới quá ngắn bị chặn', A.call('POST', '/api/password', {'old': PW['bv-angiang'], 'new': 'abc'})[0] == 400)
check('đổi mật khẩu thành công', A.call('POST', '/api/password', {'old': PW['bv-angiang'], 'new': 'mat-khau-moi-123'})[0] == 200)
check('đăng nhập bằng mật khẩu mới', Client().call('POST', '/api/login', {'username': 'bv-angiang', 'password': 'mat-khau-moi-123'})[0] == 200)

print('Đăng nhập nhanh ở chế độ demo')
Q = Client()
check('vào nhanh vai Bệnh viện B', Q.call('POST', '/api/demo/login', {'as': 'B'})[0] == 200 and Q.state()['me']['fac'] == 'B' and Q.state()['me']['name'] == 'BS. Trần Quốc Huy')
check('vai nhanh vẫn bị phân quyền như thường', Q.call('GET', '/api/refs/' + I(6))[0] == 403)
pend_full = Q.call('GET', '/api/demo/pending')[1]['refs']
pend = [p['id'] for p in pend_full]
check('danh sách hồ sơ chờ người bệnh', I(5) in pend, pend)
p5 = next(p for p in pend_full if p['id'] == I(5))
check('demo trả mã xác nhận để tự điền, và mã đó đăng nhập được', Client().call('POST', '/api/patient/login', {'ref': I(5), 'code': p5['code']})[0] == 200)
check('vào nhanh người bệnh với hồ sơ không chờ đồng ý bị chặn', Q.call('POST', '/api/demo/login', {'as': 'patient', 'ref': I(2)})[0] == 400)
check('vào nhanh người bệnh của CT-005', Q.call('POST', '/api/demo/login', {'as': 'patient', 'ref': I(5)})[0] == 200 and Q.state()['ref']['id'] == I(5))
check('vai không hợp lệ bị chặn', Q.call('POST', '/api/demo/login', {'as': 'Z'})[0] == 400)
server.DEMO = False
check('tắt demo thì không vào nhanh được', Client().call('POST', '/api/demo/login', {'as': 'A'})[0] == 403)
check('tắt demo thì không lộ danh sách chờ', Client().call('GET', '/api/demo/pending')[0] == 403)
check('tắt demo thì không tua giờ được', X.call('POST', '/api/admin/tick', {'hours': 1})[0] == 403)
check('tắt demo thì báo chế độ cho giao diện', Client().call('GET', '/api/config')[1]['demo'] is False)
server.DEMO = True

print('Bộ hồ sơ mẫu đầy đủ cho trình bày')
server.SEED_EXTRA = True
X.call('POST', '/api/admin/reset')
want = {I(5): 'Đã nhận hồ sơ', I(6): 'Cần bổ sung', I(7): 'Được tiếp nhận', I(8): 'Hoàn tất',
        I(9): 'Người bệnh từ chối', I(10): 'Đã hủy', I(11): 'Chờ đồng ý', I(12): 'Đang xem xét',
        I(13): 'Đã đóng', I(14): 'Đang xem xét', I(15): 'Đã nhận hồ sơ', I(16): 'Gửi thất bại', I(17): 'Đã nhận hồ sơ', I(18): 'Người bệnh đã đến'}
got = {r['id']: r['state'] for r in server.all_refs()}
check('mỗi hồ sơ mẫu ở đúng trạng thái', all(got.get(k) == v for k, v in want.items()), got)
check('đủ mọi trạng thái mà hồ sơ dừng lại được', set(got.values()) >= {'Nháp', 'Chờ đồng ý', 'Đã nhận hồ sơ', 'Gửi thất bại', 'Người bệnh đã đến', 'Đang xem xét', 'Cần bổ sung', 'Được tiếp nhận',
                                                               'Từ chối tiếp nhận', 'Hoàn tất', 'Người bệnh từ chối', 'Đã đóng', 'Đã hủy'})
A2, D2 = Client(), Client()
A2.call('POST', '/api/demo/login', {'as': 'A'}); D2.login('bv-115')   # mật khẩu bv-angiang đã đổi ở trên
check('hồ sơ chuyển hướng mang theo gốc', A2.ref(I(14))['parent'] == I(13))
check('D thấy hồ sơ mới và hồ sơ chuyển hướng, không thấy hồ sơ người bệnh từ chối', ids(D2) == [I(5), I(14)], ids(D2))
labels = [l['check']['label'] for l in A2.ref(I(12))['labs']]
check('hồ sơ 0012 có đủ ba nhãn, mỗi sai lệch một kết quả', labels == ['Đủ căn cứ', 'Chưa đủ thông tin'] + ['Cần xem lại'] * 3, labels)
check('hồ sơ chờ người bệnh để tự điền: hai ca thường và một ca cấp cứu cần bổ sung', len(Q.call('GET', '/api/demo/pending')[1]['refs']) == 3)
check('chuỗi nhật ký sau khi nạp mẫu vẫn toàn vẹn', server.verify_chain()['ok'])
server.SEED_EXTRA = False

print('Truyền hồ sơ, bổ sung, người bệnh đến nơi')
X.call('POST', '/api/admin/reset')
A.login2('A'); B.login2('B'); C.login2('C'); D.login2('D')


def draft(recv='B', labs=(), sp='TM'):
    rid = A.call('POST', '/api/refs', {'receiver': recv, 'data': {'ho_ten': 'Võ Văn T', 'ngay_sinh': '1990-01-02', 'chuyen_khoa': sp,
                                       'chan_doan': 'Theo dõi', 'ly_do': 'Khó thở', 'dinh_danh': '079090001234'}})[1]['id']
    for x in labs:
        A.call('POST', f'/api/refs/{rid}/lab', {'lab': x})
    return rid


def patient(rid, **ans):
    p = Client()
    st = p.call('POST', '/api/patient/login', {'ref': rid, 'code': A.ref(rid)['code']})[0]
    return p, (p.call('POST', '/api/patient/answer', ans)[0] if st == 200 else st)


def send(recv='B', labs=(), sp='TM', share=('hc', 'ls', 'xn')):
    rid = draft(recv, labs, sp)
    A.call('POST', f'/api/refs/{rid}/consent')
    patient(rid, transfer=True, share=list(share))
    return rid


op = lambda c, rid, name, **b: c.call('POST', f'/api/refs/{rid}/{name}', b)
rid = draft()
check('mã hồ sơ theo dạng CT-cơ sở-năm-số thứ tự', server.re.fullmatch(r'CT-AG-\d{4}-\d{4}', rid) is not None, rid)
cfg = X.call('GET', '/api/config')[1]


def config_body(**kw):
    c = X.call('GET', '/api/config')[1]
    return dict({'overdue': c['OVERDUE_H'], 'stale': c['STALE_H'], 'keepAccepted': c['KEEP_ACCEPTED'], 'keepOther': c['KEEP_OTHER'],
                 'staleBy': c['STALE_BY'], 'directory': c['DIRECTORY'], 'facs': [dict(f, id=k) for k, f in c['FAC'].items()]}, **kw)


down = config_body()
next(f for f in down['facs'] if f['id'] == 'B')['link'] = False
check('quản trị ngắt kết nối nơi nhận B', X.call('POST', '/api/admin/config', down)[0] == 200)
rid = send()
r = A.ref(rid)
check('mất kết nối thì hồ sơ ở Gửi thất bại, có lý do', r['state'] == 'Gửi thất bại' and 'Không kết nối' in r['steps'][-1]['reason'], r['state'])
check('nơi nhận chưa xem được hồ sơ gửi thất bại', B.ref(rid) is None and B.call('GET', '/api/refs/' + rid)[0] == 403)
op(A, rid, 'retry')
check('gửi lại khi vẫn mất kết nối thì vẫn thất bại', A.ref(rid)['state'] == 'Gửi thất bại')
X.call('POST', '/api/admin/config', config_body(facs=[dict(f, link=True) for f in config_body()['facs']]))
check('nối lại rồi gửi lại thành công trên cùng mã', op(A, rid, 'retry')[0] == 200 and A.ref(rid)['state'] == 'Đã nhận hồ sơ')
check('lịch sử giữ cả lần gửi lỗi', [x['to'] for x in A.ref(rid)['steps']].count('Gửi thất bại') == 2)
check('bước hệ thống ghi nhận do hệ thống thực hiện', A.ref(rid)['steps'][-1]['who'] == 'Hệ thống')
check('không gửi lại được khi không có lỗi', op(A, rid, 'retry')[0] == 409)
check('không tiếp nhận được khi chưa xem xét', op(B, rid, 'accept')[0] == 409)
op(B, rid, 'review')
check('yêu cầu bổ sung không ghi nội dung thì bị chặn', op(B, rid, 'more', reason=' ')[0] == 400 and A.ref(rid)['state'] == 'Đang xem xét')
check('yêu cầu bổ sung có nội dung thì được', op(B, rid, 'more', reason='Cần điện tâm đồ')[0] == 200)
n = A.state()['notices'][0]
check('nơi gửi nhận thông báo ngay, kèm nội dung', n['ref'] == rid and 'Cần điện tâm đồ' in n['msg'] and not n['seen'], n)
check('thông báo không chứa tên người bệnh', all('Võ Văn T' not in x['msg'] for c in (A, B) for x in c.state()['notices']))
A.call('POST', '/api/notices/seen')
check('đánh dấu đã đọc', all(x['seen'] for x in A.state()['notices']))
check('bổ sung xong gửi lại, không đổi nội dung thì không xin đồng ý lại', op(A, rid, 'resend')[0] == 200 and A.ref(rid)['state'] == 'Đã nhận hồ sơ')
op(B, rid, 'review')
check('chưa tiếp nhận thì chưa ghi người bệnh đã đến', op(B, rid, 'arrive')[0] == 409)
op(B, rid, 'accept')
check('nơi gửi không ghi người bệnh đến thay nơi nhận', op(A, rid, 'arrive')[0] == 403)
check('chưa đến nơi thì chưa hoàn tất được', op(A, rid, 'finish')[0] == 409)
check('nơi nhận ghi người bệnh đã đến', op(B, rid, 'arrive')[0] == 200 and A.ref(rid)['state'] == 'Người bệnh đã đến')
check('nơi gửi hoàn tất', op(A, rid, 'finish')[0] == 200)
last = A.ref(rid)['steps']
check('lịch sử ghi đúng họ tên người thao tác', last[-2]['person'] == 'BS. Trần Quốc Huy' and last[-1]['person'] == 'BS. Lê Minh Quân', last[-2:])
check('nhật ký cũng ghi họ tên', any(a['person'] == 'BS. Trần Quốc Huy' and a['ref'] == rid for a in X.state()['audit']))

print('Tách đồng ý chuyển tuyến và chia sẻ dữ liệu')
rid = send(labs=[lab()], share=('hc', 'ls'))
b = B.ref(rid)
check('không chia sẻ xét nghiệm thì nơi nhận không thấy xét nghiệm', b['labs'] == [] and b['hidden'] == ['xn'] and len(A.ref(rid)['labs']) == 1)
rid2 = send(labs=[lab()], share=('xn',))
b = B.ref(rid2)
check('không chia sẻ hành chính thì ẩn tên, kể cả trên phiếu', b['data']['ho_ten'] == '' and b['labs'][0]['ten_nb'] == '' and b['data']['ly_do'] == '' and 'Võ Văn T' not in json.dumps(b, ensure_ascii=False))
rid3 = send(share=())
check('đồng ý chuyển mà không chia sẻ gì: vẫn gửi, nội dung bị ẩn', B.ref(rid3)['hidden'] == ['hc', 'ls', 'xn'] and A.ref(rid3)['state'] == 'Đã nhận hồ sơ')
bad = draft(); op(A, bad, 'consent')
check('phạm vi lạ bị chặn', patient(bad, transfer=True, share=['tat-ca'])[1] == 400)
check('chưa chọn câu trả lời bị chặn', patient(bad, share=['hc'])[1] == 400)
check('đại diện thiếu quan hệ bị chặn', patient(bad, transfer=True, share=['hc'], by='rep', name='Lê H')[1] == 400)
check('đại diện đủ thông tin thì được', patient(bad, transfer=True, share=['hc'], by='rep', name='Lê H', relation='Vợ')[1] == 200)
x = A.ref(bad)['decisions'][-1]
check('lưu ai trả lời, quan hệ, kênh', (x['by'], x['name'], x['relation'], x['channel']) == ('rep', 'Lê H', 'Vợ', 'trực tuyến'), x)
check('nơi nhận không thấy mã', B.ref(bad)['code'] is None and B.ref(bad)['canAnswer'] is False)
desk = draft(); op(A, desk, 'consent')
check('nơi nhận không ghi hộ câu trả lời', op(B, desk, 'record', transfer=True, share=['hc'], note='x')[0] == 403)
check('ghi tại quầy thiếu căn cứ bị chặn', op(A, desk, 'record', transfer=True, share=['hc'])[0] == 400)
check('ghi tại quầy có căn cứ thì được', op(A, desk, 'record', transfer=True, share=['hc'], note='Phiếu số 12')[0] == 200)
x = A.ref(desk)['decisions'][-1]
check('lưu nhân viên ghi nhận và căn cứ', x['recorder'] == 'BS. Lê Minh Quân' and x['note'] == 'Phiếu số 12' and x['channel'] == 'tại quầy')

print('Người bệnh đổi ý')
op(A, rid, 'newcode')
check('người bệnh thu hẹp phạm vi sau khi gửi', patient(rid, transfer=True, share=['hc'])[1] == 200)
b = B.ref(rid)
check('phạm vi mới áp dụng ngay, trạng thái không đổi', b['hidden'] == ['ls', 'xn'] and b['state'] == 'Đã nhận hồ sơ')
check('giữ đủ các quyết định cũ', [x['share'] for x in A.ref(rid)['decisions']] == [['hc', 'ls'], ['hc']])
check('hai bên đều được báo', all(any(x['ref'] == rid and 'cập nhật quyết định' in x['msg'] for x in c.state()['notices']) for c in (A, B)))
op(B, rid, 'review'); op(B, rid, 'accept'); op(A, rid, 'newcode')
check('người bệnh đổi ý không chuyển nữa', patient(rid, transfer=False)[1] == 200 and A.ref(rid)['state'] == 'Người bệnh từ chối')
check('đổi ý xong nơi nhận mất quyền xem', B.ref(rid) is None and B.call('GET', '/api/refs/' + rid)[0] == 403)
check('nơi nhận được báo người bệnh đổi ý', any(x['ref'] == rid and 'đổi ý' in x['msg'] for x in B.state()['notices']))
check('hồ sơ đã đóng thì không cấp mã được nữa', op(A, rid, 'newcode')[0] == 409)

print('Ngoại lệ cấp cứu')
em = {'kind': 'Cấp cứu', 'decider': 'BS. Trực', 'reason': 'Hôn mê', 'contact': 'Gọi trực cấp cứu'}
rid = draft(labs=[lab()])
check('không gửi thẳng được khi không có ngoại lệ', server.STATES_OK['Nháp'].count('Đã gửi') == 1 and op(A, rid, 'retry')[0] == 409)
for k in ('decider', 'reason', 'contact'):
    check(f'cấp cứu thiếu {k} bị chặn', op(A, rid, 'emergency', **dict(em, **{k: ''}))[0] == 400 and A.ref(rid)['state'] == 'Nháp')
check('nơi nhận không dùng được luồng cấp cứu', op(B, rid, 'emergency', **em)[0] == 403)
check('cấp cứu gửi ngay', op(A, rid, 'emergency', **em)[0] == 200 and A.ref(rid)['state'] == 'Đã nhận hồ sơ')
b = B.ref(rid)
check('nơi nhận xem được theo ngoại lệ, thấy ai quyết định và lúc nào', b['hidden'] == [] and b['emergency']['decider'] == 'BS. Trực' and b['emergency']['t'] > 0)
check('cấp cứu ghi người bệnh đến mà chưa cần tiếp nhận', op(B, rid, 'arrive')[0] == 200)
check('quyết định của người bệnh bổ sung sau', patient(rid, transfer=True, share=['hc', 'ls'])[1] == 200 and B.ref(rid)['hidden'] == ['xn'])
check('bổ sung quyết định không đổi trạng thái', A.ref(rid)['state'] == 'Người bệnh đã đến')

print('Xét nghiệm: nguồn gốc, nhãn, quyết định của bác sĩ')
H = server.HOUR
t0 = server.now()
ago = lambda h: server.fmt_vn(t0 - int(h * H))
cases = [('đủ trường, hợp lệ', {}, 'Đủ căn cứ', []), ('thiếu người ký', {'nguoi_ky': ''}, 'Chưa đủ thông tin', ['người ký duyệt']),
         ('thiếu giờ lấy mẫu', {'lay_mau': ''}, 'Chưa đủ thông tin', ['thời điểm lấy mẫu']),
         ('đơn vị lạ', {'don_vi': 'Nơi khác'}, 'Cần xem lại', ['ngoài danh mục']), ('tên khác', {'ten_nb': 'Người Khác'}, 'Cần xem lại', ['tên người bệnh']),
         ('quá 72 giờ', {'lay_mau': ago(80), 'thoi_diem': ago(79)}, 'Cần xem lại', ['cũ hơn 72 giờ']),
         ('urê quá 24 giờ', {'ten': 'Urê máu', 'lay_mau': ago(26), 'thoi_diem': ago(25)}, 'Cần xem lại', ['cũ hơn 24 giờ']),
         ('HbA1c 30 ngày vẫn dùng được', {'ten': 'HbA1c', 'lay_mau': ago(720), 'thoi_diem': ago(719)}, 'Đủ căn cứ', []),
         ('lấy mẫu sau khi làm', {'lay_mau': ago(1), 'thoi_diem': ago(2)}, 'Cần xem lại', ['lấy mẫu sau']),
         ('vừa thiếu vừa lệch thì nêu hết', {'nguoi_ky': '', 'nguoi_lam': '', 'don_vi': 'Nơi khác', 'ten_nb': 'Người Khác'}, 'Cần xem lại',
          ['ngoài danh mục', 'tên người bệnh', 'người ký duyệt', 'người thực hiện'])]
rid = send(labs=[lab(**kw) for _, kw, _, _ in cases])
for (name, _, label, words), l in zip(cases, B.ref(rid)['labs']):
    why = '; '.join(l['check']['why'])
    check(f'nhãn: {name}', l['check']['label'] == label and all(w in why for w in words) and bool(why) == bool(words), (l['check']))
check('lưu đủ nguồn gốc kết quả', all(B.ref(rid)['labs'][0][k] for k in ('ma', 'lay_mau', 'nguoi_lam', 'nguoi_ky', 'phuong_phap', 'dvdo', 'kc')))
check('chưa xem xét thì chưa ghi quyết định', op(B, rid, 'labdec', i=0, dec='dung')[0] == 409)
op(B, rid, 'review')
check('nơi gửi không quyết định thay', op(A, rid, 'labdec', i=0, dec='dung')[0] == 403)
check('quyết định thuận nhãn không cần lý do', op(B, rid, 'labdec', i=0, dec='dung')[0] == 200)
check('quyết định khác nhãn thiếu lý do bị chặn', op(B, rid, 'labdec', i=3, dec='dung')[0] == 400)
check('quyết định khác nhãn có lý do thì được', op(B, rid, 'labdec', i=3, dec='dung', note='Đã gọi xác minh')[0] == 200)
check('làm lại xét nghiệm đủ căn cứ cũng cần lý do', op(B, rid, 'labdec', i=0, dec='lam_lai')[0] == 400)
op(B, rid, 'labdec', i=0, dec='lam_lai', note='Cần chỉ số mới')
x = A.ref(rid)['labs'][0]['decs']
check('giữ cả hai quyết định, kèm tên bác sĩ và nhãn lúc đó', [d['dec'] for d in x] == ['dung', 'lam_lai'] and x[0]['person'] == 'BS. Trần Quốc Huy' and x[0]['label'] == 'Đủ căn cứ', x)
check('chỉ số sai bị chặn', all(op(B, rid, 'labdec', i=i, dec='dung')[0] == 400 for i in (99, -1, True, 'x')))
with server.LOCK:                        # kẻ sửa trực tiếp cơ sở dữ liệu, tính lại cả mã băm
    rr = server.get_ref(rid)
    rr['labs'][0]['ket_qua'] = '9,9'
    rr['labs'][0]['hash'] = server.sha(server.lab_key(rr['labs'][0]))
    server.save(rr); server.DB.commit()
check('sửa kết quả và tính lại mã băm vẫn bị lộ nhờ nhật ký', 'mã băm không khớp' in ' '.join(B.ref(rid)['labs'][0]['check']['why']))

print('Quản lý, cấu hình, tài khoản')
M = Client()
check('quản lý đăng nhập được', M.login('quanly')[0] == 200)
ms = M.state()
check('quản lý chỉ thấy số liệu tổng hợp', set(ms) == {'status', 'me', 'now', 'stats'} - {'status'} and 'Võ Văn T' not in json.dumps(ms, ensure_ascii=False), list(ms))
check('quản lý không mở được hồ sơ, không vào được quản trị', M.call('GET', '/api/refs/' + rid)[0] == 403 and M.call('POST', '/api/admin/purge')[0] == 403)
st = ms['stats']
check('số liệu khớp dữ liệu gốc', st['total'] == len(server.all_refs()) == sum(st['byState'].values()) and st['emergency'] == 1, st)
check('cơ sở không đổi được cấu hình', A.call('POST', '/api/admin/config', config_body())[0] == 403)
check('ngưỡng sai bị chặn', all(X.call('POST', '/api/admin/config', config_body(overdue=v))[0] == 400 for v in (0, -1, 1.5, '24', True, 9999)))
check('trùng mã cơ sở bị chặn', X.call('POST', '/api/admin/config', config_body(facs=config_body()['facs'] + [{'name': 'Y', 'code': 'AG', 'support': []}]))[0] == 400)
check('không xóa được cơ sở đang có', X.call('POST', '/api/admin/config', config_body(facs=config_body()['facs'][:3]))[0] == 400)
check('cấu hình sai không làm đổi gì', X.call('GET', '/api/config')[1] == cfg)
check('đổi ngưỡng có hiệu lực ngay', X.call('POST', '/api/admin/config', config_body(stale=100))[0] == 200 and B.ref(rid)['labs'][5]['check']['label'] == 'Đủ căn cứ')
check('đổi cấu hình được ghi nhật ký', any('72 → 100' in a['action'] for a in X.state()['audit']))
check('thêm cơ sở không cần sửa mã', X.call('POST', '/api/admin/config', config_body(facs=config_body()['facs'] + [{'name': 'Bệnh viện Thử', 'code': 'THU', 'support': ['NK'], 'link': True}]))[0] == 200)
s1, u = X.call('POST', '/api/admin/user', {'act': 'add', 'username': 'bs.moi', 'name': 'BS. Mới', 'role': 'facility', 'fac': 'E'})
E = Client()
PW['bs.moi'] = u.get('password', '')
check('tạo tài khoản cho cơ sở mới và đăng nhập được', s1 == 200 and E.login('bs.moi')[0] == 200 and E.state()['me']['fac'] == 'E', u)
rid = A.call('POST', '/api/refs', {'receiver': 'E', 'data': {'ho_ten': 'Bé Z', 'ngay_sinh': '2024-01-02', 'chuyen_khoa': 'NK', 'ly_do': 'Sốt cao'}})[1].get('id')
op(A, rid, 'consent'); patient(rid, transfer=True, share=['hc'])
check('gửi được tới cơ sở mới thêm', E.ref(rid) is not None)
check('trùng tên đăng nhập bị chặn', X.call('POST', '/api/admin/user', {'act': 'add', 'username': 'bs.moi', 'name': 'Z', 'role': 'manager'})[0] == 400)
X.call('POST', '/api/admin/user', {'act': 'toggle', 'username': 'bs.moi'})
check('khóa tài khoản thì phiên đang mở hết hiệu lực và không vào lại được', E.call('GET', '/api/state')[0] == 401 and E.login('bs.moi')[0] == 403)
check('không tự khóa được mình', X.call('POST', '/api/admin/user', {'act': 'toggle', 'username': 'quantri'})[0] == 400)
check('cơ sở không quản lý được tài khoản', A.call('POST', '/api/admin/user', {'act': 'reset', 'username': 'quantri'})[0] == 403)
check('đặt lại dữ liệu mẫu đưa cấu hình về mặc định', X.call('POST', '/api/admin/reset')[0] == 200 and X.call('GET', '/api/config')[1] == cfg)
check('chuỗi nhật ký có tên người vẫn toàn vẹn', server.verify_chain()['ok'])
server.q("UPDATE audit SET person='Người khác' WHERE seq=(SELECT MAX(seq) FROM audit WHERE person<>'')")
check('sửa tên người trong nhật ký thì chuỗi báo hỏng', server.verify_chain()['ok'] is False)
server.DB.rollback()

print('Nâng cấp cơ sở dữ liệu bản cũ')
import sqlite3  # noqa: E402
old = sqlite3.connect(':memory:', isolation_level=None)
old.row_factory = sqlite3.Row
old.executescript("""CREATE TABLE users(username TEXT PRIMARY KEY, salt TEXT, pw TEXT, role TEXT, fac TEXT);
CREATE TABLE sessions(tok TEXT PRIMARY KEY, kind TEXT, subject TEXT, expires INTEGER);
CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE caps(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER, who TEXT, action TEXT, ref TEXT, ok INTEGER, prev TEXT, hash TEXT);
CREATE TABLE refs(id TEXT PRIMARY KEY, sender TEXT, receiver TEXT, data TEXT, state TEXT, history TEXT, consent TEXT, created INTEGER, changed INTEGER,
  sent_at INTEGER, responded_at INTEGER, due_from INTEGER, parent TEXT, purged INTEGER, reason TEXT, reconsent INTEGER, code TEXT, code_fails INTEGER, labs TEXT);
INSERT INTO users VALUES('bv-a','s','p','facility','A');
INSERT INTO refs VALUES('CT-001','A','B','{"ho_ten":"Cũ"}','Đã gửi','["Nháp","Đã gửi"]','yes',1,1,1,NULL,1,NULL,0,NULL,0,NULL,0,'[]');""")
h = server.sha('0' * 64 + '|5|A|Đăng nhập|—|1')
old.execute("INSERT INTO audit(t,who,action,ref,ok,prev,hash) VALUES(5,'A','Đăng nhập','—',1,?,?)", ('0' * 64, h))
with server.LOCK:
    keep_db, server.DB = server.DB, old
    try:
        old.executescript(server.SCHEMA)
        server.migrate(False); server.migrate(False); server.load_config()
        r = server.get_ref('CT-001')
        check('giữ hồ sơ cũ, đổi sang trạng thái mới', r['state'] == 'Đã nhận hồ sơ' and r['data']['ho_ten'] == 'Cũ')
        check('đồng ý ghi từ bản cũ vẫn có hiệu lực', server.scope(r) == ['hc', 'ls', 'xn'] and server.can_see(r, 'B'))
        check('tài khoản cũ đổi tên, giữ mật khẩu', tuple(old.execute('SELECT username, pw, active FROM users').fetchone()) == ('bv-angiang', 'p', 1))
        check('chuỗi nhật ký cũ vẫn kiểm được', server.verify_chain()['ok'])
    finally:
        server.DB = keep_db

srv.shutdown()
print(f'\nKết quả: {passed} đạt, {failed} hỏng')
sys.exit(1 if failed else 0)
