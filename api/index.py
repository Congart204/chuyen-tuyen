"""Chạy cổng chuyển tuyến trên Vercel.

Vercel không giữ tệp giữa các lần chạy và có thể chạy nhiều máy cùng lúc, nên cơ sở dữ liệu SQLite được giữ trong bộ nhớ
và lưu bản chụp vào một kho Vercel Blob riêng tư. Mỗi lần ghi có kiểm tra phiên bản (ETag): nếu máy khác vừa ghi trước
thì nạp bản mới và làm lại, nhờ vậy không ghi đè mất dữ liệu. Phù hợp quy mô demo, không phải cách lưu cho hệ thống lớn.

Gói miễn phí giới hạn số lần đọc, ghi mỗi tháng. Vì vậy chỉ ghi khi dữ liệu đổi, và khi chỉ xem thì dùng lại bản vừa nạp
trong FRESH giây, trừ khi trình duyệt cho biết (cookie rev) đã có bản mới hơn.
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import zlib

os.environ['DB_PATH'] = ':memory:'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(1, os.path.join(ROOT, 'ban_cu'))
import server  # noqa: E402
try:
    import cau_noi  # noqa: E402
except Exception as e:      # thiếu hoặc hỏng thư mục ban_cu thì chỉ mất /ban-cu, web chính vẫn chạy
    print('Không nạp được bản cũ:', e, file=sys.stderr)
    cau_noi = None

RW_TOKEN = os.environ.get('BLOB_READ_WRITE_TOKEN', '')
STORE_ID = os.environ.get('BLOB_STORE_ID') or (RW_TOKEN.split('_') + [''] * 4)[3]
STORE_ID = STORE_ID[6:] if STORE_ID.startswith('store_') else STORE_ID
NAME = 'chuyen-tuyen.db.z'
API = os.environ.get('VERCEL_BLOB_API_URL', 'https://vercel.com/api/blob')
READ = os.environ.get('BLOB_READ_URL', f'https://{STORE_ID}.private.blob.vercel-storage.com')     # đổi khi kiểm thử
FRESH = 15      # máy khác thấy thay đổi chậm nhất sau chừng này giây, cộng 15 giây tự tải lại của trình duyệt


class Store:
    def __init__(self):
        self.etag, self.rev, self.mark, self.at, self.token = None, 0, 0, 0, ''

    def call(self, url, method='GET', body=None, **headers):
        headers = {k.replace('_', '-'): v for k, v in headers.items()}
        headers['Authorization'] = f'Bearer {self.token}'
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, method=method, headers=headers), timeout=10) as res:
                return res.status, res.read(), res.headers.get('ETag')
        except urllib.error.HTTPError as e:
            return e.code, e.read(), None

    def pull(self, headers, fresh):
        """Nạp bản mới nhất nếu cần. Chưa có kho thì tạo dữ liệu mẫu."""
        self.token = headers.get('x-vercel-oidc-token') or os.environ.get('VERCEL_OIDC_TOKEN') or RW_TOKEN
        m = re.search(r'(?:^|;\s*)rev=(\d{1,12})(?:;|$)', headers.get('Cookie') or '')
        seen = int(m.group(1)) if m else 0
        if self.etag and not fresh and self.rev >= seen and time.time() - self.at < FRESH:
            return
        code, data, etag = self.call(f'{READ}/{NAME}?cache=0', **({'If_None_Match': self.etag} if self.etag else {}))
        self.at = time.time()
        if code == 304:
            return
        if code not in (200, 404):
            raise RuntimeError(f'Đọc Vercel Blob lỗi {code}: {data[:300]!r}')
        if server.DB is not None:
            server.DB.close()
        if code == 200:
            server.DB = sqlite3.connect(':memory:', check_same_thread=False)
            server.DB.row_factory = sqlite3.Row
            server.DB.deserialize(zlib.decompress(data))
            server.migrate(False)
            server.DB.commit()
            server.load_config()
            self.mark = server.DB.total_changes
        else:
            server.init_db(write_accounts=False)
            self.mark = -1                   # dữ liệu mẫu mới tạo, phải ghi
        self.etag, self.rev = etag or '', int(server.setting('rev', '0'))

    def push(self):
        """Ghi lại nếu có thay đổi. Trả về False khi máy khác đã ghi trước."""
        if server.DB.total_changes == self.mark:
            return True
        server.set_setting('rev', self.rev + 1)
        server.DB.commit()
        old, self.etag = self.etag, None     # lỗi giữa chừng thì lần sau nạp lại từ đầu
        cond = {'x_if_match': old, 'x_allow_overwrite': '1'} if old else {}
        code, data, _ = self.call(f'{API}/?pathname={NAME}', 'PUT', zlib.compress(server.DB.serialize()), x_api_version='13',
                                  x_vercel_blob_store_id=STORE_ID, x_vercel_blob_access='private', x_add_random_suffix='0',
                                  x_content_type='application/octet-stream', Content_Type='application/octet-stream', **cond)
        if code == 412 or b'precondition_failed' in data or (not old and b'already exists' in data):
            return False
        if code != 200:
            raise RuntimeError(f'Ghi Vercel Blob lỗi {code}: {data[:300]!r}')
        self.etag, self.rev, self.mark, self.at = json.loads(data)['etag'], self.rev + 1, server.DB.total_changes, time.time()
        return True


if STORE_ID:
    server.STORE = Store()


class handler(server.Handler):
    def route(self, method):
        if cau_noi and cau_noi.la_ban_cu(self.path):     # bản lượt 1 để đối chiếu, tách hẳn khỏi dữ liệu bản mới
            return cau_noi.route(self, method)
        if server.STORE is None:
            return self.send_json(503, {'ok': False, 'msg': 'Chưa nối kho dữ liệu. Vào Vercel, mục Storage, tạo Blob (Private), nối với dự án rồi Redeploy.'})
        super().route(method)
