"""Cho bản cũ (lượt 1, 18/12/2026) chạy ở /ban-cu, chỉ để đối chiếu lỗi khi kiểm thử.

server.py trong thư mục này là mã gốc của bản cũ, không sửa dòng nào. Máy chủ không lưu gì: trình duyệt gửi dữ liệu của mình lên,
bản cũ xử lý trong bộ nhớ rồi trả lại. Nhờ vậy mỗi người một bản riêng, không đụng tới hồ sơ của bản mới và không tốn lượt ghi Vercel Blob.
"""
import importlib.util
import io
import json
import os
import re
import time
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('ban_cu_server', os.path.join(HERE, 'server.py'))
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)
cu.DB_PATH, cu.DEMO, cu.SEED_EXTRA = ':memory:', True, True
TABLES = ('users', 'sessions', 'settings', 'refs', 'caps', 'audit')
MAX = 3_000_000


class Hong(Exception):
    """Dữ liệu trình duyệt gửi lên không dùng được."""


def nap(kho):
    """Dựng cơ sở dữ liệu trong bộ nhớ từ dữ liệu của trình duyệt. Chỉ nhận chữ và số, không nhận tệp SQLite."""
    if kho is None:
        return cu.init_db(write_accounts=False)
    try:
        cu.DB = cu.sqlite3.connect(':memory:', check_same_thread=False)
        cu.DB.row_factory = cu.sqlite3.Row
        cu.DB.executescript(cu.SCHEMA)
        for t in TABLES:
            n = len(cu.q(f'PRAGMA table_info({t})').fetchall())
            for row in kho[t]:
                if len(row) != n or not all(v is None or isinstance(v, (str, int)) for v in row):
                    raise ValueError(t)
                cu.q(f'INSERT INTO {t} VALUES({",".join("?" * n)})', row)
        cu.q('DELETE FROM sessions WHERE expires<?', (int(time.time()),))
        if cu.setting('seeded') != '1':
            raise ValueError('seeded')
        cu.all_refs()
        cu.DB.commit()
    except Exception as e:
        raise Hong from e


def xuat():
    return {t: [list(r) for r in cu.q(f'SELECT * FROM {t}')] for t in TABLES}


class Goi(cu.Handler):
    """Đưa một yêu cầu vào đúng phần xử lý của bản cũ mà không cần kết nối mạng riêng."""
    def __init__(self, ip, path, body, sid):
        self.client_address, self.path, self.rfile = (ip, 0), path, io.BytesIO(body)
        self.headers = {'Content-Type': 'application/json', 'Content-Length': str(len(body)), 'Cookie': f'sid={sid}'}

    def send_json(self, status, obj, cookie=None):
        self.out = {'status': status, 'body': obj}
        if cookie:
            self.out['sid'] = re.match(r'sid=([^;]*)', cookie).group(1)


def xu_ly(d, ip):
    method, path, body, sid = d.get('method'), d.get('path'), d.get('body') or '', d.get('sid') or ''
    if method not in ('GET', 'POST') or not all(isinstance(x, str) for x in (path, body, sid)) or not path.startswith('/api/'):
        return 400, {'ok': False, 'msg': 'Lỗi: yêu cầu không hợp lệ'}
    with cu.LOCK:
        try:
            nap(d.get('kho'))
            mark = cu.DB.total_changes if d.get('kho') is not None else -1
            g = Goi(ip, path, body.encode('utf-8'), sid)
            g.route(method)
            if cu.DB.total_changes != mark:
                g.out['kho'] = xuat()
            return 200, g.out
        except Hong:
            return 400, {'ok': False, 'hong': True, 'msg': 'Lỗi: dữ liệu bản cũ trong trình duyệt bị hỏng, hãy bấm Làm lại từ đầu'}
        finally:
            if cu.DB is not None:
                cu.DB.close()
                cu.DB = None


def gui(h, status, body, ctype):
    h.send_response(status)
    h.send_header('Content-Type', ctype)
    h.send_header('Cache-Control', 'no-store' if 'json' in ctype else 'no-cache')
    cu.Handler.security_headers(h)
    h.send_header('Content-Length', str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def la_ban_cu(path):
    p = urlparse(path).path
    return p == '/ban-cu' or p.startswith('/ban-cu/')


def route(h, method):
    """h là handler của bản mới."""
    path = urlparse(h.path).path[len('/ban-cu'):] or '/'
    js = lambda code, obj: gui(h, code, json.dumps(obj, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
    if method == 'POST' and path == '/goi':
        n = int(h.headers.get('Content-Length') or 0)
        if n > MAX:
            return js(413, {'ok': False, 'msg': 'Lỗi: dữ liệu quá lớn, hãy bấm Làm lại từ đầu'})
        try:
            d = json.loads(h.rfile.read(n))
        except ValueError:
            d = None
        return js(*(xu_ly(d, h.client_address[0]) if isinstance(d, dict) else (400, {'ok': False, 'msg': 'Lỗi: JSON không hợp lệ'})))
    name = 'index.html' if path in ('/', '/nguoi-benh') else path.lstrip('/')
    if method != 'GET' or name not in ('index.html', 'app.js', 'style.css', 'kho.js'):
        return js(404, {'ok': False, 'msg': 'Không tìm thấy'})
    with open(os.path.join(HERE, 'static', name), 'rb') as fh:
        gui(h, 200, fh.read(), cu.CTYPES[os.path.splitext(name)[1]])