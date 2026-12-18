"""Chạy cổng chuyển tuyến trên Vercel.

Vercel không giữ tệp giữa các lần chạy và có thể chạy nhiều máy cùng lúc, nên cơ sở dữ liệu SQLite được giữ trong bộ nhớ
và lưu bản chụp vào Upstash Redis. Mỗi lần ghi có kiểm tra phiên bản: nếu máy khác vừa ghi trước thì nạp bản mới và làm lại,
nhờ vậy không ghi đè mất dữ liệu. Phù hợp quy mô demo, không phải cách lưu cho hệ thống lớn.
"""
import base64
import json
import os
import sqlite3
import sys
import urllib.request
import zlib

os.environ['DB_PATH'] = ':memory:'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402

URL = os.environ.get('KV_REST_API_URL') or os.environ.get('UPSTASH_REDIS_REST_URL')
TOKEN = os.environ.get('KV_REST_API_TOKEN') or os.environ.get('UPSTASH_REDIS_REST_TOKEN')
KEY = os.environ.get('KV_KEY', 'chuyen-tuyen')
# Chỉ ghi khi phiên bản đang lưu đúng là phiên bản mình đã đọc
SWAP = ("local v = redis.call('HGET', KEYS[1], 'v') "
        "if (v or '') ~= ARGV[1] then return 0 end "
        "redis.call('HSET', KEYS[1], 'v', ARGV[2], 'd', ARGV[3]) return 1")


def redis(*cmd):
    req = urllib.request.Request(URL, data=json.dumps(cmd).encode(), method='POST',
                                 headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read())['result']


class Store:
    def __init__(self):
        self.ver, self.mark = None, 0

    def pull(self):
        """Lấy bản mới nhất nếu máy khác vừa ghi. Lần đầu tiên thì tạo dữ liệu mẫu."""
        if self.ver and redis('HGET', KEY, 'v') == self.ver:
            return
        ver, data = redis('HMGET', KEY, 'v', 'd')
        if server.DB is not None:
            server.DB.close()
        if ver:
            server.DB = sqlite3.connect(':memory:', check_same_thread=False)
            server.DB.row_factory = sqlite3.Row
            server.DB.deserialize(zlib.decompress(base64.b64decode(data)))
            self.mark = server.DB.total_changes
            server.migrate(False)
            server.load_config()
        else:
            server.init_db(write_accounts=False)
            self.mark = -1
        self.ver = ver or ''

    def push(self):
        """Ghi lại nếu có thay đổi. Trả về False khi máy khác đã ghi trước."""
        if server.DB.total_changes == self.mark:
            return True
        old, new = self.ver, str(int(self.ver or 0) + 1)
        self.ver = None                      # lỗi giữa chừng thì lần sau nạp lại từ đầu
        blob = base64.b64encode(zlib.compress(server.DB.serialize())).decode()
        if redis('EVAL', SWAP, '1', KEY, old, new, blob) != 1:
            return False
        self.ver, self.mark = new, server.DB.total_changes
        return True


if URL and TOKEN:
    server.STORE = Store()


class handler(server.Handler):
    def route(self, method):
        if server.STORE is None:
            return self.send_json(503, {'ok': False, 'msg': 'Chưa nối kho dữ liệu. Vào Vercel, mục Storage, thêm Upstash for Redis, rồi Redeploy.'})
        super().route(method)
