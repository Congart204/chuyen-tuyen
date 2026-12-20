"""Kiểm thử bản chạy trên Vercel với một kho Vercel Blob giả trên máy: hai máy chủ dùng chung dữ liệu, khởi động lại, ghi cùng lúc.
Chạy:  python tests_vercel.py
"""
import http.cookiejar
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
KV, L, conflicts, ops = {'n': 0}, threading.Lock(), [0], {'GET': 0, 'PUT': 0}


class FakeBlob(BaseHTTPRequestHandler):
    """Bắt chước phần Vercel Blob mà api/index.py dùng: đọc có If-None-Match, ghi có x-if-match."""
    def log_message(self, *a): pass

    def reply(self, code, body=b'', etag=None):
        self.send_response(code)
        if etag: self.send_header('ETag', etag)
        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        with L:
            ops['GET'] += 1
            ok = self.headers['Authorization'] == 'Bearer oidc-thu' and 'cache=0' in self.path
            data, etag = KV.get('d'), KV.get('etag')
        if not ok: return self.reply(403)
        if data is None: return self.reply(404)
        if self.headers['If-None-Match'] == etag: return self.reply(304, etag=etag)
        self.reply(200, data, etag)

    def do_PUT(self):
        body, h = self.rfile.read(int(self.headers['Content-Length'])), self.headers
        with L:
            ops['PUT'] += 1
            if h['Authorization'] != 'Bearer oidc-thu' or h['x-vercel-blob-access'] != 'private' or h['x-vercel-blob-store-id'] != 'Thu1':
                return self.reply(403, b'{"error":{"code":"forbidden"}}')
            if h['x-if-match'] and h['x-if-match'] != KV.get('etag'):
                conflicts[0] += 1
                return self.reply(412, b'{"error":{"code":"precondition_failed"}}')
            if 'd' in KV and h['x-allow-overwrite'] != '1':
                conflicts[0] += 1
                return self.reply(400, b'{"error":{"code":"bad_request","message":"This blob already exists"}}')
            KV['n'] += 1
            KV.update(d=body, etag=f'"{KV["n"]}"')
            self.reply(200, json.dumps({'etag': KV['etag']}).encode())


blob = ThreadingHTTPServer(('127.0.0.1', 0), FakeBlob)
threading.Thread(target=blob.serve_forever, daemon=True).start()
RUN = ("import sys; sys.path.insert(0, 'api'); import index; from http.server import ThreadingHTTPServer as S; "
       "index.handler.log_message = lambda *a: None; s = S(('127.0.0.1', 0), index.handler); print(s.server_address[1], flush=True); s.serve_forever()")


def start(kv=True, vercel=False):
    env = {k: v for k, v in os.environ.items() if k not in ('VERCEL', 'DEMO', 'SEED_EXTRA', 'BLOB_STORE_ID', 'BLOB_READ_WRITE_TOKEN', 'VERCEL_OIDC_TOKEN')}
    if kv: env.update(BLOB_STORE_ID='store_Thu1', VERCEL_BLOB_API_URL=f'http://127.0.0.1:{blob.server_address[1]}', BLOB_READ_URL=f'http://127.0.0.1:{blob.server_address[1]}')
    if vercel: env['VERCEL'] = '1'
    p = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-c', RUN], cwd=HERE, env=env, stdout=subprocess.PIPE, text=True)
    return p, f'http://127.0.0.1:{int(p.stdout.readline())}'


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, base, path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'x-vercel-oidc-token': 'oidc-thu'})
        try:
            with self.op.open(req) as r: return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read()), e.headers


bad = 0


def check(name, cond, extra=''):
    global bad
    bad += not cond
    print('  ĐẠT  ' if cond else '  HỎNG ', name, '' if cond else extra)


(p1, b1), (p2, b2) = start(), start()
procs = [p1, p2]
try:
    a, x = Client(), Client()
    check('trang chủ và trang người bệnh mở được', all(a.op.open(b1 + u).status == 200 for u in ('/', '/nguoi-benh', '/app.js', '/style.css')))
    check('đăng nhập ở máy 1', a.call(b1, '/api/demo/login', {'as': 'A'})[0] == 200)
    s = a.call(b2, '/api/state')
    check('máy 2 nhận phiên của máy 1, đủ 18 hồ sơ', s[0] == 200 and len(s[1].get('refs', [])) == 18, s[:2])
    new = {'data': {'ho_ten': 'Thử', 'ngay_sinh': '1990-01-01', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM', 'ly_do': 'Thử'}, 'receiver': 'B'}
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda i: a.call((b1, b2)[i % 2], '/api/refs', new), range(20)))
    ids = [r[1].get('id') for r in res]
    check('20 hồ sơ tạo cùng lúc từ hai máy đều được, không trùng mã', all(r[0] == 200 for r in res) and len(set(ids)) == 20, [r[:2] for r in res if r[0] != 200])
    check('có xảy ra ghi cùng lúc và được làm lại', conflicts[0] > 0)
    p1.kill(); p2.kill()
    p3, b3 = start(); procs.append(p3)
    s = a.call(b3, '/api/state')
    check('khởi động lại vẫn còn 38 hồ sơ và phiên đăng nhập', s[0] == 200 and len(s[1].get('refs', [])) == 38)
    x.call(b3, '/api/demo/login', {'as': 'admin'})
    check('chuỗi nhật ký nguyên vẹn', '"ok": true, "badSeq": null' in json.dumps(x.call(b3, '/api/state')[1]))
    before = dict(ops)
    for _ in range(20): a.call(b3, '/api/state')
    check('xem 20 lần liên tiếp không ghi và gần như không đọc kho', ops['PUT'] == before['PUT'] and ops['GET'] - before['GET'] <= 1, ops)
    c, p6 = Client(), None
    p6, b6 = start(); procs.append(p6)
    c.call(b6, '/api/demo/login', {'as': 'B'}); c.call(b6, '/api/state')
    rid = a.call(b3, '/api/refs', new)[1]['id']
    check('tạo ở máy này, xem ngay ở máy kia vẫn thấy', any(r['id'] == rid for r in a.call(b6, '/api/state')[1]['refs']))
    check('đặt lại dữ liệu mẫu', x.call(b3, '/api/admin/reset', {})[0] == 200 and len(a.call(b3, '/api/state')[1]['refs']) == 18)
    print(f"  Dữ liệu lưu: {len(KV['d']) // 1024} KB, số lần ghi trùng đã xử lý: {conflicts[0]}, tổng lượt đọc/ghi: {ops['GET']}/{ops['PUT']}")
    p4, b4 = start(vercel=True); procs.append(p4)
    check('trên Vercel cookie có Secure', 'Secure' in (Client().call(b4, '/api/demo/login', {'as': 'A'})[2].get('Set-Cookie') or ''))
    p5, b5 = start(kv=False); procs.append(p5)
    check('chưa nối kho dữ liệu thì báo rõ', Client().call(b5, '/')[0] == 503)

    # bản cũ ở /ban-cu: không dùng kho, dữ liệu do trình duyệt giữ
    kho, n0 = {'d': None}, dict(ops)

    def cu(method, path, body=None, sid='', base=b5):
        r = Client().call(base, '/ban-cu/goi', {'method': method, 'path': path, 'body': json.dumps(body or {}), 'sid': sid, 'kho': kho['d']})
        if r[1].get('kho'): kho['d'] = r[1]['kho']
        return r[1]
    check('bản cũ mở được khi chưa nối kho', all(a.op.open(b5 + '/ban-cu' + p).status == 200 for p in ('', '/nguoi-benh', '/app.js', '/kho.js', '/style.css')))
    sa, sb = cu('POST', '/api/demo/login', {'as': 'A'})['sid'], cu('POST', '/api/demo/login', {'as': 'B'})['sid']
    check('bản cũ có 14 hồ sơ, hai vai dùng song song', len(cu('GET', '/api/state', sid=sa)['body']['refs']) == 14 and cu('GET', '/api/state', sid=sb)['body']['me']['fac'] == 'B')
    check('lỗi của bản cũ vẫn còn: để trống nội dung vẫn yêu cầu bổ sung được', cu('POST', '/api/refs/CT-001/more', {}, sb)['status'] == 200)
    check('bản cũ chạy tiếp ở máy chủ khác', [r['state'] for r in cu('GET', '/api/state', sid=sa, base=b3)['body']['refs'] if r['id'] == 'CT-001'] == ['Cần bổ sung'])
    check('chưa đăng nhập thì bản cũ chặn', cu('GET', '/api/state')['status'] == 401)
    check('dữ liệu hỏng thì báo, không sập', Client().call(b5, '/ban-cu/goi', {'method': 'GET', 'path': '/api/state', 'kho': {'users': [[1]]}})[1].get('hong') is True)
    check('không lộ mã nguồn bản cũ', all(Client().call(b5, '/ban-cu/' + p)[0] == 404 for p in ('server.py', '../server.py', 'cau_noi.py', '..%2fserver.py')))
    check('bản cũ không đọc, ghi kho của bản mới', dict(ops) == n0)
finally:
    for p in procs: p.kill()
print('Kết quả:', 'ĐẠT' if not bad else f'{bad} hỏng')
sys.exit(bool(bad))
