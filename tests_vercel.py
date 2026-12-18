"""Kiểm thử bản chạy trên Vercel với một kho Redis giả trên máy: hai máy chủ dùng chung dữ liệu, khởi động lại, ghi cùng lúc.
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
KV, L, conflicts = {}, threading.Lock(), [0]


class FakeRedis(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        c = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        with L:
            if c[0] == 'HGET': out = KV.get(c[2])
            elif c[0] == 'HMGET': out = [KV.get(k) for k in c[2:]]
            else:                                   # EVAL SWAP
                out = int((KV.get('v') or '') == c[4])
                if out: KV.update(v=c[5], d=c[6])
                else: conflicts[0] += 1
        body = json.dumps({'result': out}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)


redis = ThreadingHTTPServer(('127.0.0.1', 0), FakeRedis)
threading.Thread(target=redis.serve_forever, daemon=True).start()
RUN = ("import sys; sys.path.insert(0, 'api'); import index; from http.server import ThreadingHTTPServer as S; "
       "index.handler.log_message = lambda *a: None; s = S(('127.0.0.1', 0), index.handler); print(s.server_address[1], flush=True); s.serve_forever()")


def start(kv=True, vercel=False):
    env = {k: v for k, v in os.environ.items() if k not in ('VERCEL', 'DEMO', 'SEED_EXTRA', 'KV_REST_API_URL', 'UPSTASH_REDIS_REST_URL')}
    if kv: env.update(KV_REST_API_URL=f'http://127.0.0.1:{redis.server_address[1]}', KV_REST_API_TOKEN='thu')
    if vercel: env['VERCEL'] = '1'
    p = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-c', RUN], cwd=HERE, env=env, stdout=subprocess.PIPE, text=True)
    return p, f'http://127.0.0.1:{int(p.stdout.readline())}'


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, base, path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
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
    v = KV['v']; a.call(b3, '/api/state')
    check('chỉ xem thì không ghi lại', KV['v'] == v)
    check('đặt lại dữ liệu mẫu', x.call(b3, '/api/admin/reset', {})[0] == 200 and len(a.call(b3, '/api/state')[1]['refs']) == 18)
    print(f"  Dữ liệu lưu: {len(KV['d']) // 1024} KB, số lần ghi trùng đã xử lý: {conflicts[0]}")
    p4, b4 = start(vercel=True); procs.append(p4)
    check('trên Vercel cookie có Secure', 'Secure' in (Client().call(b4, '/api/demo/login', {'as': 'A'})[2].get('Set-Cookie') or ''))
    p5, b5 = start(kv=False); procs.append(p5)
    check('chưa nối kho dữ liệu thì báo rõ', Client().call(b5, '/')[0] == 503)
finally:
    for p in procs: p.kill()
print('Kết quả:', 'ĐẠT' if not bad else f'{bad} hỏng')
sys.exit(bool(bad))
