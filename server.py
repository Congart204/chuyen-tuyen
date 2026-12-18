#!/usr/bin/env python3
"""Cổng điều phối chuyển tuyến: máy chủ (đồ án MIS).

Chạy:   python server.py          rồi mở http://localhost:8000
Chỉ dùng thư viện chuẩn của Python 3.8+, không cần cài thêm gì.

Biến môi trường (tùy chọn):
  HOST     địa chỉ lắng nghe. Mặc định 127.0.0.1 (chỉ máy này). Đặt 0.0.0.0 để máy khác trong mạng vào được.
  PORT     cổng, mặc định 8000.
  DB_PATH  đường dẫn tệp cơ sở dữ liệu SQLite, mặc định data.db cạnh tệp này.
  DEMO     1 (mặc định) bật công cụ demo: tua giờ, đặt lại dữ liệu mẫu, mô phỏng sửa ngầm. Đặt 0 khi triển khai thật.
  ACCOUNTS_FILE  nơi ghi mật khẩu các tài khoản mẫu khi tạo lần đầu, mặc định tai-khoan-demo.txt.

Lệnh phụ:
  python server.py reset-passwords   tạo lại mật khẩu cho mọi tài khoản mẫu.
"""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import unicodedata
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'static')
DB_PATH = os.environ.get('DB_PATH', os.path.join(HERE, 'data.db'))
ACCOUNTS_FILE = os.environ.get('ACCOUNTS_FILE', os.path.join(HERE, 'tai-khoan-demo.txt'))
HOST = os.environ.get('HOST', '127.0.0.1')
PORT = int(os.environ.get('PORT', '8000'))
DEMO = os.environ.get('DEMO', '1') == '1'
SEED_EXTRA = os.environ.get('SEED_EXTRA', '1') == '1'   # thêm hồ sơ mẫu cho đủ mọi tình huống khi trình bày

# ---------- tham số nghiệp vụ (nhóm đặt cho đồ án, không phải quy định pháp luật) ----------
# Các giá trị dưới đây là mặc định. Quản trị đổi được trên màn hình Cấu hình, không cần sửa mã (xem load_config).
HOUR = 3600 * 1000
DAY = 24 * HOUR
SESSION_H = 8                           # phiên đăng nhập hết hạn sau 8 giờ
CODE_MAX_FAILS = 5                      # nhập sai mã xác nhận quá số lần này thì khóa mã
VN = timezone(timedelta(hours=7))
SP = {'TM': 'Tim mạch', 'CT': 'Chấn thương chỉnh hình', 'NK': 'Nhi khoa'}
CFG_DEFAULT = {
    'overdue': 24,                      # giờ chờ phản hồi trước khi cảnh báo quá hạn
    'stale': 72,                        # giờ tham khảo chung của kết quả xét nghiệm
    # Thời hạn riêng theo loại, lấy ví dụ từ dự thảo của Bộ Y tế năm 2026 (chưa ban hành)
    'staleBy': [{'ten': 'Urê', 'h': 24}, {'ten': 'Acid uric', 'h': 168}, {'ten': 'HbA1c', 'h': 1440}],
    'keepAccepted': 30, 'keepOther': 7,  # số ngày giữ nội dung hồ sơ
    'directory': ['Khoa Xét nghiệm, BVĐK KV tỉnh An Giang', 'Khoa Chẩn đoán hình ảnh, BVĐK KV tỉnh An Giang',
                  'Khoa Sinh hóa, BV Chợ Rẫy', 'Khoa Xét nghiệm, BV Nhân dân Gia Định', 'Khoa Xét nghiệm, BV Nhân dân 115'],
    # Tên bệnh viện theo bối cảnh đồ án; năng lực, hồ sơ và nhân viên đều là dữ liệu giả lập
    'facs': {'A': {'name': 'BVĐK khu vực tỉnh An Giang', 'code': 'AG', 'support': [], 'link': True},
             'B': {'name': 'Bệnh viện Chợ Rẫy', 'code': 'CR', 'support': ['TM', 'CT'], 'link': True},
             'C': {'name': 'Bệnh viện Nhân dân Gia Định', 'code': 'GD', 'support': ['TM', 'CT', 'NK'], 'link': True},
             'D': {'name': 'Bệnh viện Nhân dân 115', 'code': '115', 'support': ['TM', 'CT'], 'link': True}},
}
FAC, SUPPORT, DIRECTORY, STALE_BY = {}, {}, [], []       # được load_config() nạp từ cơ sở dữ liệu
KEEP_ACCEPTED, KEEP_OTHER, OVERDUE_H, STALE_H = 30, 7, 24, 72
# (tên đăng nhập, vai, cơ sở, họ tên giả lập)
ACCOUNTS = [('bv-angiang', 'facility', 'A', 'BS. Lê Minh Quân'), ('bv-choray', 'facility', 'B', 'BS. Trần Quốc Huy'),
            ('bv-giadinh', 'facility', 'C', 'BS. Phạm Ngọc Diệp'), ('bv-115', 'facility', 'D', 'BS. Võ Thanh Tùng'),
            ('quanly', 'manager', None, 'Nguyễn Thu Hà'), ('quantri', 'admin', None, 'Đặng Hoàng Nam')]
OLD_NAMES = {'bv-a': 'bv-angiang', 'bv-b': 'bv-choray', 'bv-c': 'bv-giadinh', 'bv-d': 'bv-115'}
ROLE_WHO = {'admin': 'Quản trị', 'manager': 'Quản lý'}

# Phần dữ liệu người bệnh được chọn chia sẻ hay không, tách khỏi quyết định chuyển tuyến
SCOPES = {'hc': 'Thông tin hành chính', 'ls': 'Chẩn đoán và lý do chuyển', 'xn': 'Kết quả xét nghiệm'}

STATES_OK = {
    'Nháp': ['Chờ đồng ý', 'Đã gửi', 'Đã hủy'],                       # sang Đã gửi ngay chỉ khi có ngoại lệ cấp cứu
    'Chờ đồng ý': ['Đã gửi', 'Người bệnh từ chối', 'Đã hủy'],
    'Đã gửi': ['Đã nhận hồ sơ', 'Gửi thất bại'],
    'Gửi thất bại': ['Đã gửi', 'Người bệnh từ chối', 'Đã hủy'],
    'Đã nhận hồ sơ': ['Đang xem xét', 'Người bệnh đã đến', 'Người bệnh từ chối', 'Đã hủy'],
    'Đang xem xét': ['Cần bổ sung', 'Được tiếp nhận', 'Từ chối tiếp nhận', 'Người bệnh đã đến', 'Người bệnh từ chối'],
    'Cần bổ sung': ['Đã gửi', 'Chờ đồng ý', 'Người bệnh đã đến', 'Người bệnh từ chối', 'Đã hủy'],
    'Được tiếp nhận': ['Người bệnh đã đến', 'Người bệnh từ chối'],
    'Người bệnh đã đến': ['Hoàn tất'],
    'Từ chối tiếp nhận': ['Đã đóng'],
    'Người bệnh từ chối': ['Đã đóng'],
}
SYSTEM_STATES = {'Đã nhận hồ sơ', 'Gửi thất bại'}        # do hệ thống ghi khi truyền hồ sơ
RECEIVER_STATES = {'Đang xem xét', 'Cần bổ sung', 'Được tiếp nhận', 'Từ chối tiếp nhận', 'Người bệnh đã đến'}
SENDER_ONLY = {'Chờ đồng ý', 'Đã hủy', 'Hoàn tất', 'Đã đóng'}
REVOKED = {'Từ chối tiếp nhận', 'Đã đóng', 'Đã hủy', 'Người bệnh từ chối'}   # cơ sở nhận mất quyền xem nội dung
WAITING = {'Đã gửi', 'Đã nhận hồ sơ', 'Đang xem xét'}                         # nơi gửi đang chờ nơi nhận trả lời
ACTIVE = WAITING | {'Chờ đồng ý', 'Gửi thất bại', 'Cần bổ sung'}             # đang xử lý, không xóa theo hạn lưu
CHANGEABLE = WAITING | {'Gửi thất bại', 'Cần bổ sung', 'Được tiếp nhận', 'Người bệnh đã đến'}   # người bệnh đổi được quyết định
REQUIRED = [('ho_ten', 'họ tên'), ('ngay_sinh', 'ngày sinh'), ('chuyen_khoa', 'chuyên khoa'), ('ly_do', 'lý do chuyển')]
LAB_REQUIRED = [('ten', 'tên xét nghiệm'), ('lay_mau', 'thời điểm lấy mẫu'), ('thoi_diem', 'thời điểm xét nghiệm'),
                ('don_vi', 'đơn vị thực hiện'), ('nguoi_lam', 'người thực hiện'), ('nguoi_ky', 'người ký duyệt'), ('ket_qua', 'kết quả')]
DATA_KEYS = ('ho_ten', 'ngay_sinh', 'gioi_tinh', 'dinh_danh', 'chuyen_khoa', 'chan_doan', 'ly_do')
LAB_KEYS_V1 = ('ten', 'thoi_diem', 'don_vi', 'ket_qua', 'ten_nb')             # kết quả lưu từ bản cũ, giữ để kiểm được mã băm
LAB_KEYS = LAB_KEYS_V1 + ('ma', 'lay_mau', 'nguoi_lam', 'nguoi_ky', 'phuong_phap', 'dvdo', 'kc')
LAB_DECISIONS = {'dung': 'Dùng kết quả', 'xac_minh': 'Xác minh thêm', 'lam_lai': 'Làm lại xét nghiệm'}


class Blocked(Exception):
    """Thao tác bị từ chối theo quy tắc nghiệp vụ. Mọi thay đổi trong yêu cầu đó bị hoàn tác."""
    def __init__(self, msg, status=403):
        super().__init__(msg)
        self.msg, self.status = msg, status


# ---------- cơ sở dữ liệu ----------
LOCK = threading.RLock()     # một yêu cầu một lúc: đủ cho quy mô vài cơ sở, giữ dữ liệu nhất quán
DB = None
CLOUD = bool(os.environ.get('VERCEL'))      # đang chạy trên Vercel, sau máy chủ trung gian có HTTPS
STORE = None                 # nơi lưu khi không có ổ đĩa, api/index.py đặt khi chạy trên Vercel
SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, salt TEXT NOT NULL, pw TEXT NOT NULL, role TEXT NOT NULL, fac TEXT,
  name TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(tok TEXT PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL, expires INTEGER NOT NULL, username TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS refs(id TEXT PRIMARY KEY, sender TEXT, receiver TEXT, data TEXT, state TEXT, history TEXT,
  consent TEXT, created INTEGER, changed INTEGER, sent_at INTEGER, responded_at INTEGER, due_from INTEGER, parent TEXT,
  purged INTEGER DEFAULT 0, reason TEXT, reconsent INTEGER DEFAULT 0, code TEXT, code_fails INTEGER DEFAULT 0, labs TEXT,
  share TEXT, steps TEXT, decisions TEXT, emergency TEXT);
CREATE TABLE IF NOT EXISTS caps(fac TEXT, sp TEXT, val TEXT, PRIMARY KEY(fac, sp));
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER, who TEXT, action TEXT, ref TEXT,
  ok INTEGER, prev TEXT, hash TEXT, person TEXT);
CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY AUTOINCREMENT, fac TEXT, ref TEXT, t INTEGER, msg TEXT, seen INTEGER DEFAULT 0);
'''
# Cột thêm ở bản 3. Cơ sở dữ liệu tạo từ bản cũ được thêm cột khi khởi động, dữ liệu cũ giữ nguyên.
NEW_COLS = {'users': ['name TEXT', 'active INTEGER DEFAULT 1'], 'sessions': ['username TEXT'], 'audit': ['person TEXT'],
            'refs': ['share TEXT', 'steps TEXT', 'decisions TEXT', 'emergency TEXT']}
COLS = ['id', 'sender', 'receiver', 'data', 'state', 'history', 'consent', 'created', 'changed', 'sent_at', 'responded_at',
        'due_from', 'parent', 'purged', 'reason', 'reconsent', 'code', 'code_fails', 'labs', 'share', 'steps', 'decisions', 'emergency']
JSON_COLS = {'data', 'history', 'labs', 'share', 'steps', 'decisions', 'emergency'}
NULLABLE = {'share', 'emergency'}        # chưa có giá trị thì để None, khác với danh sách rỗng


def q(sql, args=()):
    return DB.execute(sql, args)


def setting(k, default=None):
    row = q('SELECT v FROM settings WHERE k=?', (k,)).fetchone()
    return row[0] if row else default


def set_setting(k, v):
    q('INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, str(v)))


def load_config():
    """Nạp tham số, danh bạ từ cơ sở dữ liệu vào bộ nhớ. Gọi lúc khởi động và sau mỗi lần đổi cấu hình."""
    global KEEP_ACCEPTED, KEEP_OTHER, OVERDUE_H, STALE_H
    raw = setting('cfg')
    c = json.loads(raw) if raw else json.loads(json.dumps(CFG_DEFAULT))
    KEEP_ACCEPTED, KEEP_OTHER, OVERDUE_H, STALE_H = c['keepAccepted'], c['keepOther'], c['overdue'], c['stale']
    DIRECTORY[:], STALE_BY[:] = c['directory'], c['staleBy']
    FAC.clear(), SUPPORT.clear()
    for k, f in c['facs'].items():
        FAC[k], SUPPORT[k] = f, f['support']
    return c


CTX = {'person': ''}   # họ tên người đang thao tác trong yêu cầu hiện tại (luôn nằm trong LOCK)
SEED_PERSON = {f: name for _, role, f, name in ACCOUNTS if f}


def person_of(who):
    if FORCE_T is not None:                  # đang tạo dữ liệu mẫu
        return SEED_PERSON.get(who, '')
    return CTX['person'] if who in FAC or who in ROLE_WHO.values() else ''


FORCE_T = None   # chỉ dùng khi tạo dữ liệu mẫu, để đặt mốc thời gian trong quá khứ


def now():
    """Giờ hệ thống (mili giây). Ở chế độ demo cộng thêm phần tua giờ của quản trị."""
    if FORCE_T is not None:
        return FORCE_T
    return int(time.time() * 1000) + int(setting('off', '0'))


def sha(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


# ---------- nhật ký có chuỗi băm: sửa hay xóa một dòng cũ là lộ ----------
def chain_hash(prev, t, who, action, ref, ok, person):
    base = f'{prev}|{t}|{who}|{action}|{ref}|{int(ok)}'
    return sha(base + (f'|{person}' if person else ''))      # dòng từ bản cũ không có tên người nên giữ cách tính cũ


def log(who, action, ref, ok=True):
    t, person = now(), person_of(who)
    row = q('SELECT hash FROM audit ORDER BY seq DESC LIMIT 1').fetchone()
    prev = row[0] if row else '0' * 64
    q('INSERT INTO audit(t, who, action, ref, ok, prev, hash, person) VALUES(?,?,?,?,?,?,?,?)',
      (t, who, action, ref, int(ok), prev, chain_hash(prev, t, who, action, ref, ok, person), person))


def verify_chain():
    prev = '0' * 64
    for row in q('SELECT * FROM audit ORDER BY seq'):
        expect = chain_hash(prev, row['t'], row['who'], row['action'], row['ref'], row['ok'], row['person'])
        if row['prev'] != prev or row['hash'] != expect:
            return {'ok': False, 'badSeq': row['seq']}
        prev = row['hash']
    return {'ok': True, 'badSeq': None}


def notify(fac, ref, msg):
    """Báo cho một cơ sở. Nội dung chỉ có mã hồ sơ, trạng thái và lý do, không có tên người bệnh."""
    q('INSERT INTO notices(fac, ref, t, msg) VALUES(?,?,?,?)', (fac, ref, now(), msg))


# ---------- đọc, ghi hồ sơ ----------
def load(row):
    r = {k: row[k] for k in COLS}
    for k in JSON_COLS:
        r[k] = json.loads(r[k]) if r[k] else (None if k in NULLABLE else {} if k == 'data' else [])
    r['purged'], r['reconsent'] = bool(r['purged']), bool(r['reconsent'])
    r['code_fails'] = r['code_fails'] or 0
    return r


def get_ref(rid):
    row = q('SELECT * FROM refs WHERE id=?', (rid,)).fetchone()
    return load(row) if row else None


def all_refs():
    return [load(row) for row in q('SELECT * FROM refs ORDER BY created, id')]


def save(r):
    vals = []
    for k in COLS:
        v = r[k]
        if k in JSON_COLS:
            v = None if v is None else json.dumps(v, ensure_ascii=False)
        elif k in ('purged', 'reconsent'):
            v = int(bool(v))
        vals.append(v)
    q(f'INSERT OR REPLACE INTO refs({",".join(COLS)}) VALUES({",".join("?" * len(COLS))})', vals)


# ---------- kiểm tra dữ liệu nhập ----------
def text(v, limit, field):
    if v is None:
        v = ''
    if not isinstance(v, str):
        raise Blocked(f'Lỗi: trường {field} không hợp lệ', 400)
    v = unicodedata.normalize('NFC', v).strip()
    if len(v) > limit:
        raise Blocked(f'Lỗi: trường {field} quá dài (tối đa {limit} ký tự)', 400)
    return v


def valid_date(s):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
        return False
    try:
        datetime.strptime(s, '%Y-%m-%d')
        return True
    except ValueError:
        return False


def clean_data(d):
    if not isinstance(d, dict):
        raise Blocked('Lỗi: dữ liệu hồ sơ không hợp lệ', 400)
    out = {k: text(d.get(k), 2000 if k in ('ly_do', 'chan_doan') else 200, k) for k in DATA_KEYS}
    if out['ngay_sinh'] and not valid_date(out['ngay_sinh']):
        raise Blocked('Lỗi: ngày sinh phải có dạng YYYY-MM-DD', 400)
    if out['gioi_tinh'] not in ('', 'Nam', 'Nữ'):
        raise Blocked('Lỗi: giới tính không hợp lệ', 400)
    if out['chuyen_khoa'] not in ('', *SP):
        raise Blocked('Lỗi: chuyên khoa không hợp lệ', 400)
    if out['dinh_danh'] and not re.fullmatch(r'\d{9,12}', out['dinh_danh']):
        raise Blocked('Lỗi: số định danh chỉ gồm 9 đến 12 chữ số', 400)
    return out


def parse_vn(s):
    try:
        dt = datetime.strptime(s.strip().replace('T', ' '), '%Y-%m-%d %H:%M').replace(tzinfo=VN)
        return int(dt.timestamp() * 1000)
    except (ValueError, AttributeError):
        return None


def fmt_vn(ms):
    return datetime.fromtimestamp(ms / 1000, VN).strftime('%Y-%m-%d %H:%M')


def norm_name(s):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', s or '').strip().lower())


def mask(s):
    return s[:3] + '•' * (len(s) - 6) + s[-3:] if s and len(s) > 6 else (s or '')


def new_code():
    return f'{secrets.randbelow(10 ** 6):06d}'


def issue_code(r):
    """Cấp mã xác nhận mới cho người bệnh và hủy mọi phiên người bệnh cũ của hồ sơ này."""
    r['code'], r['code_fails'] = new_code(), 0
    q("DELETE FROM sessions WHERE kind='patient' AND subject=?", (r['id'],))


# ---------- quy tắc nghiệp vụ ----------
def keep_days(r):
    return KEEP_ACCEPTED if r['state'] in ('Được tiếp nhận', 'Người bệnh đã đến', 'Hoàn tất') else KEEP_OTHER


def overdue_h(r):
    if r['state'] not in WAITING:
        return 0
    start = r['due_from'] or r['sent_at'] or r['changed']
    return (now() - start) // HOUR


def missing(r):
    return [label for k, label in REQUIRED if not r['data'].get(k)]


def make_id(sender, n):
    """Mã hồ sơ: CT - mã cơ sở gửi - năm - số thứ tự."""
    return f"CT-{FAC[sender]['code']}-{datetime.fromtimestamp(now() / 1000, VN).year}-{n:04d}"


def create_ref(sender, receiver, data, parent=None):
    if receiver not in FAC or receiver == sender or not SUPPORT[receiver]:
        raise Blocked('Chặn: cơ sở nhận không hợp lệ', 400)
    n = int(setting('n', '0')) + 1
    set_setting('n', n)
    rid, t = make_id(sender, n), now()
    r = dict(id=rid, sender=sender, receiver=receiver, data=data, state='Nháp', history=['Nháp'], consent=None,
             created=t, changed=t, sent_at=None, responded_at=None, due_from=None, parent=parent, purged=False,
             reason=None, reconsent=False, code=None, code_fails=0, labs=[], share=None, decisions=[], emergency=None,
             steps=[{'to': 'Nháp', 't': t, 'who': sender, 'person': person_of(sender), 'reason': None}])
    save(r)
    log(sender, 'Tạo hồ sơ', rid)
    return r


def go(r, to, actor, reason=None):
    """Chuyển trạng thái hồ sơ: mọi quy tắc ai được làm gì, lúc nào đều nằm ở đây."""
    st, urgent = r['state'], bool(r['emergency'])
    if to not in STATES_OK.get(st, []):
        raise Blocked(f"Chặn: không thể chuyển từ '{st}' sang '{to}'", 409)
    if to in SYSTEM_STATES and actor != 'Hệ thống':
        raise Blocked('Chặn: trạng thái này do hệ thống ghi khi truyền hồ sơ')
    if to == 'Người bệnh từ chối' and actor != 'Người bệnh':
        raise Blocked('Chặn: chỉ người bệnh trả lời yêu cầu đồng ý')
    if to == 'Đã gửi' and not urgent:
        if st == 'Nháp':
            raise Blocked('Chặn: phải xin đồng ý của người bệnh trước khi gửi', 409)
        if st == 'Chờ đồng ý' and actor != 'Người bệnh':
            raise Blocked('Chặn: chỉ người bệnh trả lời yêu cầu đồng ý')
        if r['consent'] != 'yes':
            raise Blocked('Chặn: chưa có đồng ý của người bệnh')
        if r['reconsent']:
            raise Blocked('Chặn: dữ liệu đã đổi sau khi người bệnh đồng ý, cần xin đồng ý lại', 409)
    if to in RECEIVER_STATES and actor != r['receiver']:
        raise Blocked('Chặn: chỉ cơ sở nhận được phản hồi')
    if to == 'Người bệnh đã đến' and st != 'Được tiếp nhận' and not urgent:
        raise Blocked('Chặn: chỉ ca cấp cứu mới ghi người bệnh đã đến khi chưa có quyết định tiếp nhận', 409)
    if (to in SENDER_ONLY or (to == 'Đã gửi' and st != 'Chờ đồng ý')) and actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi thực hiện bước này')
    if to == 'Từ chối tiếp nhận' and not reason:
        raise Blocked('Chặn: cần nhập lý do từ chối', 400)
    if to == 'Cần bổ sung' and not reason:
        raise Blocked('Chặn: cần ghi rõ nội dung cần bổ sung', 400)
    t = now()
    if to == 'Đã gửi':
        if not r['sent_at']:
            r['sent_at'] = t
        r['due_from'] = t            # hạn phản hồi tính từ lần gửi gần nhất
    if to in RECEIVER_STATES and to != 'Đang xem xét' and not r['responded_at']:
        r['responded_at'] = t
    r['state'], r['changed'] = to, t
    r['history'].append(to)
    r['steps'].append({'to': to, 't': t, 'who': actor, 'person': person_of(actor), 'reason': reason})
    if reason:
        r['reason'] = reason
    save(r)
    log(actor, 'Chuyển trạng thái: ' + to, r['id'])
    tail = ': ' + reason if reason else ''
    if to in RECEIVER_STATES or to == 'Gửi thất bại':
        notify(r['sender'], r['id'], to + tail)
    elif to == 'Đã nhận hồ sơ':
        notify(r['receiver'], r['id'], 'Hồ sơ cấp cứu gửi đến, cần xem ngay' if urgent else 'Hồ sơ mới gửi đến')
    elif to == 'Người bệnh từ chối':
        notify(r['sender'], r['id'], 'Người bệnh không đồng ý chuyển tuyến')
        if st not in ('Chờ đồng ý', 'Gửi thất bại'):
            notify(r['receiver'], r['id'], 'Người bệnh đổi ý, không chuyển tuyến nữa')
    elif to in ('Đã hủy', 'Hoàn tất') and st not in ('Nháp', 'Chờ đồng ý', 'Gửi thất bại'):
        notify(r['receiver'], r['id'], 'Cơ sở gửi đã hủy hồ sơ' if to == 'Đã hủy' else 'Hồ sơ đã hoàn tất')
    return 'Trạng thái: ' + to


def deliver(r):
    """Truyền hồ sơ sang nơi nhận ngay sau khi gửi. Mất kết nối thì ghi Gửi thất bại, giữ nguyên mã để gửi lại."""
    f = FAC[r['receiver']]
    if f.get('link', True):
        return go(r, 'Đã nhận hồ sơ', 'Hệ thống')
    return go(r, 'Gửi thất bại', 'Hệ thống', f"Không kết nối được hệ thống của {f['name']}")


def request_consent(r, actor):
    m = missing(r)
    if m:
        raise Blocked('Chặn: thiếu ' + ', '.join(m), 400)
    issue_code(r)
    return go(r, 'Chờ đồng ý', actor)


def clean_answer(b):
    """Đọc câu trả lời: có chuyển tuyến không, chia sẻ phần dữ liệu nào, ai là người trả lời."""
    transfer = b.get('transfer', b.get('yes'))
    if not isinstance(transfer, bool):
        raise Blocked('Lỗi: chưa chọn đồng ý hay từ chối chuyển tuyến', 400)
    share = b.get('share', list(SCOPES) if transfer else [])
    if not isinstance(share, list) or any(x not in SCOPES for x in share):
        raise Blocked('Lỗi: phạm vi chia sẻ không hợp lệ', 400)
    rep = b.get('by') == 'rep'
    name, rel = text(b.get('name'), 100, 'họ tên người đại diện'), text(b.get('relation'), 100, 'quan hệ')
    if rep and not (name and rel):
        raise Blocked('Chặn: người đại diện cần ghi họ tên và quan hệ với người bệnh', 400)
    return {'transfer': transfer, 'share': [k for k in SCOPES if k in share] if transfer else [],
            'by': 'rep' if rep else 'self', 'name': name if rep else '', 'relation': rel if rep else ''}


def share_text(share):
    return ', '.join(SCOPES[k].lower() for k in share) if share else 'không chia sẻ dữ liệu'


def decide(r, ans, channel='trực tuyến', recorder='', note=''):
    """Ghi một quyết định của người bệnh. Bản ghi cũ được giữ; bản ghi mới nhất có hiệu lực."""
    st, first = r['state'], r['state'] == 'Chờ đồng ý'
    if not first and st not in CHANGEABLE:
        raise Blocked('Chặn: hồ sơ không còn chờ người bệnh trả lời', 409)
    if not first and st == 'Người bệnh đã đến' and not ans['transfer'] and not r['emergency']:
        raise Blocked('Chặn: người bệnh đã đến nơi nhận, chỉ còn đổi được phần chia sẻ dữ liệu', 409)
    r['consent'], r['share'] = 'yes' if ans['transfer'] else 'no', ans['share']
    r['decisions'].append(dict(ans, t=now(), channel=channel, recorder=recorder, note=note, receiver=r['receiver']))
    r['code'] = None                  # mã chỉ dùng một lần
    save(r)
    said = f"Đồng ý chuyển tuyến; chia sẻ: {share_text(ans['share'])}" if ans['transfer'] else 'Từ chối chuyển tuyến'
    if channel == 'trực tuyến':
        log('Người bệnh', ('' if first else 'Đổi quyết định. ') + said, r['id'])
    else:
        log(r['sender'], 'Ghi nhận trả lời tại quầy. ' + said, r['id'])
    if first:
        if ans['transfer']:
            go(r, 'Đã gửi', 'Người bệnh')
            deliver(r)
            if r['state'] != 'Gửi thất bại':
                notify(r['sender'], r['id'], 'Người bệnh đồng ý, hồ sơ đã đến nơi nhận')
        else:
            go(r, 'Người bệnh từ chối', 'Người bệnh')
    elif not ans['transfer'] and not r['emergency']:
        go(r, 'Người bệnh từ chối', 'Người bệnh')
    else:                             # chỉ đổi phạm vi chia sẻ, hoặc bổ sung quyết định cho ca cấp cứu
        for f in (r['sender'], r['receiver']) if st != 'Gửi thất bại' else (r['sender'],):
            notify(f, r['id'], 'Người bệnh cập nhật quyết định: ' + said[0].lower() + said[1:])
    return 'Đã ghi nhận câu trả lời'


def answer_consent(r, yes):           # dùng khi tạo dữ liệu mẫu
    return decide(r, clean_answer({'transfer': yes}))


def record_answer(r, actor, b):
    """Nhân viên nhập hộ câu trả lời tại quầy, cho người không dùng điện thoại. Phải ghi căn cứ và tên người nhập."""
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi ghi nhận trả lời tại quầy')
    note = text(b.get('note'), 300, 'căn cứ')
    if not note:
        raise Blocked('Chặn: cần ghi căn cứ, ví dụ số phiếu đồng ý có chữ ký', 400)
    return decide(r, clean_answer(b), 'tại quầy', person_of(actor), note)


def send_emergency(r, actor, b):
    """Ngoại lệ cấp cứu: gửi ngay, không chờ người bệnh trả lời. Bắt buộc ghi ai quyết định, vì sao, đã liên hệ ai."""
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi được dùng luồng cấp cứu')
    if r['state'] not in ('Nháp', 'Chờ đồng ý'):
        raise Blocked('Chặn: chỉ dùng luồng cấp cứu khi hồ sơ chưa gửi', 409)
    e = {k: text(b.get(k), 300, k) for k in ('kind', 'decider', 'reason', 'contact')}
    if e['kind'] not in ('Cấp cứu', 'Bắt buộc chữa bệnh'):
        raise Blocked('Lỗi: loại ngoại lệ không hợp lệ', 400)
    for k, label in (('decider', 'người quyết định'), ('reason', 'lý do'), ('contact', 'người đã liên hệ ở nơi nhận')):
        if not e[k]:
            raise Blocked('Chặn: cần ghi ' + label, 400)
    r['emergency'] = dict(e, t=now(), person=person_of(actor))
    log(actor, f"Ngoại lệ {e['kind'].lower()}, quyết định bởi {e['decider']}", r['id'])
    issue_code(r)                     # để bổ sung quyết định của người bệnh sau
    go(r, 'Đã gửi', actor)
    return deliver(r)


def retry(r, actor):
    if r['state'] != 'Gửi thất bại':
        raise Blocked('Chặn: chỉ gửi lại khi lần gửi trước thất bại', 409)
    go(r, 'Đã gửi', actor)
    return deliver(r)


def resend(r, actor):
    if r['state'] != 'Cần bổ sung':
        raise Blocked('Chặn: chỉ gửi lại khi cơ sở nhận yêu cầu bổ sung', 409)
    if not r['reconsent']:
        go(r, 'Đã gửi', actor)
        return deliver(r)
    r['consent'], r['share'], r['reconsent'] = None, None, False
    issue_code(r)
    msg = go(r, 'Chờ đồng ý', actor)
    log(actor, 'Dữ liệu đổi sau khi đồng ý, xin đồng ý lại', r['id'])
    return msg


def edit_ref(r, actor, data):
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi được sửa hồ sơ')
    if r['state'] not in ('Nháp', 'Cần bổ sung'):
        raise Blocked('Chặn: chỉ sửa khi hồ sơ ở trạng thái Nháp hoặc Cần bổ sung', 409)
    data = clean_data(data)
    changed = any(r['data'].get(k, '') != data[k] for k in DATA_KEYS)
    if changed and r['state'] == 'Cần bổ sung' and r['consent'] == 'yes' and not r['emergency']:
        r['reconsent'] = True
    r['data'] = data
    save(r)
    log(actor, 'Sửa hồ sơ', r['id'])
    return 'Đã sửa hồ sơ'


def lab_key(l):
    return '|'.join((l.get(k) or '').strip() for k in (LAB_KEYS if l.get('v') == 2 else LAB_KEYS_V1))


def anchor(l):
    """Mã băm được ghi vào nhật ký có chuỗi, nên sửa cả kết quả lẫn mã băm trong hồ sơ vẫn bị lộ."""
    return 'Lưu kết quả xét nghiệm, mã băm ' + l['hash'][:16]


def add_lab(r, actor, lab):
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi được thêm kết quả xét nghiệm')
    if r['state'] not in ('Nháp', 'Cần bổ sung'):
        raise Blocked('Chặn: chỉ thêm xét nghiệm khi hồ sơ ở trạng thái Nháp hoặc Cần bổ sung', 409)
    if not isinstance(lab, dict):
        raise Blocked('Lỗi: dữ liệu xét nghiệm không hợp lệ', 400)
    l = {k: text(lab.get(k), 300, k) for k in LAB_KEYS}
    for k in ('lay_mau', 'thoi_diem'):
        l[k] = l[k].replace('T', ' ')
        if l[k] and parse_vn(l[k]) is None:
            raise Blocked('Lỗi: thời điểm phải có dạng YYYY-MM-DD HH:MM', 400)
    l['ma'] = l['ma'] or f"XN-{r['id'][3:]}-{len(r['labs']) + 1}"
    l['v'] = 2
    l['hash'], l['saved'], l['decs'] = sha(lab_key(l)), now(), []
    r['labs'].append(l)
    if r['state'] == 'Cần bổ sung' and r['consent'] == 'yes' and not r['emergency']:
        r['reconsent'] = True
    save(r)
    log(actor, anchor(l), r['id'])
    m = [label for k, label in LAB_REQUIRED if not l[k]]
    return 'Cảnh báo: đã lưu, nhưng thiếu ' + ', '.join(m) if m else 'Hợp lệ: đã lưu kết quả xét nghiệm'


def stale_limit(ten):
    n = norm_name(ten)
    return next((x['h'] for x in STALE_BY if norm_name(x['ten']) in n), STALE_H)


def lab_check(l, r):
    """Luôn chạy mọi quy tắc và trả về mọi lý do. Có sai lệch: Cần xem lại. Chỉ thiếu trường: Chưa đủ thông tin."""
    miss = [label for k, label in LAB_REQUIRED if not (l.get(k) or '').strip()]
    bad, dv = [], (l.get('don_vi') or '').strip()
    if sha(lab_key(l)) != l.get('hash') or (l.get('v') == 2 and not q('SELECT 1 FROM audit WHERE action=? LIMIT 1', (anchor(l),)).fetchone()):
        bad.append('nội dung đã đổi sau khi lưu (mã băm không khớp)')
    if l.get('ten_nb') and norm_name(l['ten_nb']) != norm_name(r['data'].get('ho_ten')):
        bad.append('tên người bệnh trên phiếu không khớp hồ sơ')
    if dv and dv not in DIRECTORY:
        bad.append('đơn vị thực hiện nằm ngoài danh mục')
    took, done = parse_vn(l.get('lay_mau') or ''), parse_vn(l.get('thoi_diem') or '')
    if any(t is not None and t > now() for t in (took, done)):
        bad.append('thời điểm nằm ở tương lai')
    elif took is not None and done is not None and took > done:
        bad.append('lấy mẫu sau thời điểm xét nghiệm')
    start, limit = took if took is not None else done, stale_limit(l.get('ten'))
    if start is not None and now() - start > limit * HOUR:
        bad.append(f'kết quả cũ hơn {limit} giờ')
    return {'label': 'Cần xem lại' if bad else 'Chưa đủ thông tin' if miss else 'Đủ căn cứ',
            'why': bad + (['thiếu ' + ', '.join(miss)] if miss else [])}


def lab_decide(r, actor, b):
    """Bác sĩ nơi nhận ghi quyết định với một kết quả. Nhãn không khóa lựa chọn; chọn khác nhãn thì phải ghi lý do."""
    if actor != r['receiver'] or 'xn' not in scope(r):
        raise Blocked('Chặn: chỉ bác sĩ nơi nhận quyết định việc dùng kết quả')
    if r['state'] not in ('Đang xem xét', 'Được tiếp nhận', 'Người bệnh đã đến'):
        raise Blocked('Chặn: hãy bắt đầu xem xét hồ sơ trước', 409)
    i, dec, note = b.get('i'), b.get('dec'), text(b.get('note'), 500, 'lý do')
    if type(i) is not int or not 0 <= i < len(r['labs']) or dec not in LAB_DECISIONS:
        raise Blocked('Lỗi: quyết định không hợp lệ', 400)
    l = r['labs'][i]
    label = lab_check(l, r)['label']
    if (dec == 'dung') != (label == 'Đủ căn cứ') and not note:
        raise Blocked('Chặn: quyết định khác với nhãn, cần ghi lý do', 400)
    l.setdefault('decs', []).append({'dec': dec, 'note': note, 'label': label, 'person': person_of(actor), 't': now()})
    save(r)
    log(actor, f"{LAB_DECISIONS[dec]}: {l.get('ma') or l.get('ten')} (nhãn {label.lower()})", r['id'])
    notify(r['sender'], r['id'], f"{LAB_DECISIONS[dec]}: {l.get('ten')}" + (f' ({note})' if note else ''))
    return 'Đã ghi quyết định: ' + LAB_DECISIONS[dec]


def redirect(r, actor, new_fac):
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi được chuyển hướng')
    if r['state'] != 'Từ chối tiếp nhận':
        raise Blocked('Chặn: chỉ chuyển hướng khi cơ sở nhận đã từ chối', 409)
    if new_fac not in FAC or not SUPPORT[new_fac] or new_fac == r['sender']:
        raise Blocked('Chặn: chưa có cơ sở nhận hợp lệ để chuyển hướng', 400)
    if new_fac == r['receiver']:
        raise Blocked('Chặn: hãy chọn cơ sở khác với nơi vừa từ chối', 400)
    sp = r['data'].get('chuyen_khoa')
    if sp and sp not in SUPPORT[new_fac]:
        raise Blocked(f"Chặn: {FAC[new_fac]['name']} không có chuyên khoa này", 400)
    go(r, 'Đã đóng', actor)
    n = create_ref(r['sender'], new_fac, dict(r['data']), parent=r['id'])
    n['labs'] = [dict(l, decs=[]) for l in r['labs']]
    save(n)
    request_consent(n, actor)
    return f"Hồ sơ mới {n['id']} (gốc {r['id']}) ở trạng thái {n['state']}; hồ sơ gốc: {r['state']}", n['id']


def purge_all():
    c = 0
    for r in all_refs():
        if not r['purged'] and r['state'] not in ACTIVE and now() > r['changed'] + keep_days(r) * DAY:
            r['data'], r['labs'], r['purged'], r['code'] = {}, [], True, None
            r['decisions'], r['emergency'], r['reason'] = [], None, None
            r['steps'] = [dict(s, reason=None) for s in r['steps']]
            q('DELETE FROM notices WHERE ref=?', (r['id'],))
            save(r)
            log('Hệ thống', 'Xóa nội dung hết hạn', r['id'])
            c += 1
    return f'Đã xóa nội dung {c} hồ sơ hết hạn, nhật ký được giữ lại' if c else 'Chưa có hồ sơ nào hết hạn lưu'


def scope(r):
    """Phần dữ liệu cơ sở nhận đang được xem. Ca cấp cứu chưa có trả lời của người bệnh thì xem theo ngoại lệ."""
    if r['consent'] == 'yes':
        return list(SCOPES) if r['share'] is None else r['share']      # None: đồng ý ghi từ bản cũ, gộp cả hai việc
    return list(SCOPES) if r['emergency'] else []


def can_see(r, fac):
    if fac == r['sender']:
        return True
    return fac == r['receiver'] and (r['consent'] == 'yes' or bool(r['emergency'])) and r['state'] not in REVOKED | {'Gửi thất bại'}


def view_check(rid, fac):
    """Mở một hồ sơ: luôn ghi nhật ký, kể cả khi bị chặn. Trả về (hồ sơ hoặc None, thông báo)."""
    r = get_ref(rid)
    if not r:
        log(fac, 'Tra mã không tồn tại', rid, False)
        return None, 'Chặn: không có hồ sơ mang mã này'
    if r['purged']:
        log(fac, 'Xem hồ sơ', rid, False)
        return None, 'Chặn: hồ sơ đã hết hạn lưu'
    if fac == r['sender']:
        log(fac, 'Xem hồ sơ', rid)
        return r, 'Cho phép xem'
    if fac != r['receiver']:
        log(fac, 'Truy cập trái phép', rid, False)
        return None, 'Chặn: không thuộc hồ sơ này'
    if r['state'] in REVOKED:
        log(fac, 'Xem hồ sơ', rid, False)
        return None, 'Chặn: hồ sơ đã bị từ chối hoặc đóng, cơ sở nhận không còn quyền xem'
    if not can_see(r, fac):
        log(fac, 'Xem hồ sơ', rid, False)
        return None, 'Chặn: hồ sơ chưa truyền đến nơi nhận' if r['state'] == 'Gửi thất bại' else 'Chặn: chưa có đồng ý của người bệnh'
    log(fac, 'Xem hồ sơ', rid)
    return r, 'Cho phép xem'


def ref_view(r, fac):
    """Bản hồ sơ gửi cho trình duyệt: chỉ những gì cơ sở này được thấy."""
    is_s = fac == r['sender']
    sc = list(SCOPES) if is_s else scope(r)
    d = dict(r['data'])
    if not is_s:
        d['dinh_danh'] = mask(d.get('dinh_danh'))       # cơ sở nhận chỉ thấy số định danh đã che
        for part, keys in (('hc', ('ho_ten', 'ngay_sinh', 'gioi_tinh', 'dinh_danh')), ('ls', ('chan_doan', 'ly_do'))):
            if part not in sc:
                d.update({k: '' for k in keys})
    v = {k: r[k] for k in ('id', 'sender', 'receiver', 'state', 'history', 'consent', 'parent', 'purged', 'reason',
                           'reconsent', 'created', 'changed', 'steps', 'emergency')}
    v['data'] = d
    v['labs'] = []
    for l in r['labs'] if 'xn' in sc else []:
        x = dict({k: l.get(k, '') for k in LAB_KEYS}, hash=l.get('hash', ''), decs=l.get('decs', []), check=lab_check(l, r))
        if 'hc' not in sc:
            x['ten_nb'] = ''
        v['labs'].append(x)
    v['hidden'] = [k for k in SCOPES if k not in sc]
    v['share'] = scope(r)
    v['decisions'] = [x if is_s or 'hc' in sc else dict(x, name='') for x in r['decisions']]
    v['overdueH'] = overdue_h(r)
    v['keepDays'] = keep_days(r)
    v['leftDays'] = math.ceil((r['changed'] + keep_days(r) * DAY - now()) / DAY)
    v['code'] = r['code'] if is_s and r['state'] in CHANGEABLE | {'Chờ đồng ý'} else None
    v['codeLocked'] = r['code_fails'] >= CODE_MAX_FAILS
    v['canAnswer'] = is_s and r['state'] in CHANGEABLE | {'Chờ đồng ý'}
    v['audit'] = [dict(row) for row in q('SELECT t, who, person, action, ok FROM audit WHERE ref=? ORDER BY seq DESC LIMIT 100', (r['id'],))]
    return v


def caps_dict():
    return {f'{row["fac"]}|{row["sp"]}': row['val'] for row in q('SELECT fac, sp, val FROM caps')}


def stats():
    """Số liệu tổng hợp cho quản lý và quản trị, không có nội dung hồ sơ của ai."""
    refs = all_refs()
    live = [r for r in refs if not r['purged']]
    wait = [r for r in live if r['state'] in WAITING]
    hours = lambda rs: [(r['responded_at'] - r['sent_at']) / HOUR for r in rs if r['sent_at'] and r['responded_at']]
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    by_state, labels = {}, {'Đủ căn cứ': 0, 'Cần xem lại': 0, 'Chưa đủ thông tin': 0}
    for r in refs:
        by_state[r['state']] = by_state.get(r['state'], 0) + 1
        for l in r['labs']:
            labels[lab_check(l, r)['label']] += 1
    by_fac = []
    for f in FAC:
        rs = [r for r in refs if r['receiver'] == f and r['sent_at']]
        if SUPPORT[f] or rs:
            by_fac.append({'fac': f, 'received': len(rs), 'accepted': sum(1 for r in rs if 'Được tiếp nhận' in r['history']),
                           'rejected': sum(1 for r in rs if 'Từ chối tiếp nhận' in r['history']), 'avgH': avg(hours(rs)),
                           'overdue': sum(1 for r in rs if not r['purged'] and overdue_h(r) >= OVERDUE_H)})
    return {'total': len(refs), 'waiting': len(wait), 'overdue': sum(1 for r in wait if overdue_h(r) >= OVERDUE_H),
            'avgResponseH': avg(hours(refs)), 'redirects': sum(1 for r in refs if r['parent']),
            'failed': by_state.get('Gửi thất bại', 0), 'emergency': sum(1 for r in refs if r['emergency']),
            'blocked': q('SELECT COUNT(*) FROM audit WHERE ok=0').fetchone()[0], 'byState': by_state, 'labels': labels, 'byFac': by_fac,
            'answers': {'Đồng ý, chia sẻ đủ': sum(1 for r in live if r['consent'] == 'yes' and len(scope(r)) == len(SCOPES)),
                        'Đồng ý, chia sẻ một phần hoặc không chia sẻ': sum(1 for r in live if r['consent'] == 'yes' and len(scope(r)) < len(SCOPES)),
                        'Từ chối chuyển tuyến': sum(1 for r in live if r['consent'] == 'no'),
                        'Chưa trả lời': sum(1 for r in live if r['consent'] is None and r['state'] != 'Nháp')}}


def admin_state():
    return {
        'stats': stats(), 'chain': verify_chain(),
        'audit': [dict(row) for row in q('SELECT seq, t, who, person, action, ref, ok FROM audit ORDER BY seq DESC LIMIT 300')],
        'users': [dict(row) for row in q('SELECT username, name, role, fac, active FROM users ORDER BY role, fac, username')],
    }


def save_config(b):
    """Đổi ngưỡng, danh bạ cơ sở, danh mục đơn vị xét nghiệm. Kiểm tra hết rồi mới lưu."""
    def num(k, lo, hi, label):
        v = b.get(k)
        if type(v) is not int or not lo <= v <= hi:
            raise Blocked(f'Lỗi: {label} phải là số nguyên từ {lo} đến {hi}', 400)
        return v
    old = load_config()
    c = {'overdue': num('overdue', 1, 720, 'ngưỡng quá hạn'), 'stale': num('stale', 1, 8760, 'thời hạn xét nghiệm chung'),
         'keepAccepted': num('keepAccepted', 1, 3650, 'số ngày lưu'), 'keepOther': num('keepOther', 1, 3650, 'số ngày lưu'),
         'staleBy': [], 'directory': [], 'facs': {}}
    by, dirs, facs = b.get('staleBy'), b.get('directory'), b.get('facs')
    if not all(isinstance(x, list) and len(x) <= 200 for x in (by, dirs, facs)) or not all(isinstance(x, dict) for x in by + facs):
        raise Blocked('Lỗi: cấu hình không hợp lệ', 400)
    for x in by:
        ten, h = text(x.get('ten'), 100, 'tên xét nghiệm'), x.get('h')
        if not ten or type(h) is not int or not 1 <= h <= 8760:
            raise Blocked('Lỗi: mỗi thời hạn riêng cần tên xét nghiệm và số giờ từ 1 đến 8760', 400)
        c['staleBy'].append({'ten': ten, 'h': h})
    c['directory'] = list(dict.fromkeys(t for t in (text(x, 150, 'đơn vị') for x in dirs) if t))
    for x in facs:
        fid = x.get('id') or next((k for k in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if k not in old['facs'] and k not in c['facs']), None)
        name, code, sup = text(x.get('name'), 100, 'tên cơ sở'), text(x.get('code'), 5, 'mã cơ sở').upper(), x.get('support')
        if fid is None or (x.get('id') and fid not in old['facs']) or fid in c['facs']:
            raise Blocked('Lỗi: danh bạ cơ sở không hợp lệ', 400)
        if not name or not re.fullmatch(r'[A-Z0-9]{2,5}', code):
            raise Blocked('Lỗi: mỗi cơ sở cần tên và mã từ 2 đến 5 chữ cái không dấu hoặc chữ số', 400)
        if code in [f['code'] for f in c['facs'].values()]:
            raise Blocked(f'Lỗi: mã cơ sở {code} bị trùng', 400)
        if not isinstance(sup, list) or any(sp not in SP for sp in sup):
            raise Blocked('Lỗi: chuyên khoa không hợp lệ', 400)
        c['facs'][fid] = {'name': name, 'code': code, 'support': [sp for sp in SP if sp in sup], 'link': bool(x.get('link', True))}
    if set(old['facs']) - set(c['facs']):
        raise Blocked('Chặn: không xóa được cơ sở đã có trong danh bạ', 400)
    names = {'overdue': 'ngưỡng quá hạn', 'stale': 'thời hạn xét nghiệm chung', 'staleBy': 'thời hạn theo loại xét nghiệm',
             'keepAccepted': 'hạn lưu hồ sơ tiếp nhận', 'keepOther': 'hạn lưu hồ sơ khác', 'directory': 'danh mục đơn vị xét nghiệm',
             'facs': 'danh bạ cơ sở'}
    diff = [n + (f' {old[k]} → {c[k]}' if isinstance(c[k], int) else '') for k, n in names.items() if old[k] != c[k]]
    if not diff:
        return 'Cấu hình không đổi'
    set_setting('cfg', json.dumps(c, ensure_ascii=False))
    load_config()
    log('Quản trị', 'Đổi cấu hình: ' + ', '.join(diff), '—')
    return 'Đã lưu: ' + ', '.join(diff)


def user_op(b, me):
    """Thêm, khóa, mở tài khoản và cấp lại mật khẩu. Mật khẩu mới chỉ hiện một lần cho quản trị."""
    act, username = b.get('act'), str(b.get('username', '')).strip().lower()
    row = q('SELECT * FROM users WHERE username=?', (username,)).fetchone()
    if act == 'add':
        name, role, fac = text(b.get('name'), 100, 'họ tên'), b.get('role'), b.get('fac')
        if not re.fullmatch(r'[a-z0-9._-]{3,30}', username) or not name:
            raise Blocked('Lỗi: cần họ tên, và tên đăng nhập từ 3 đến 30 ký tự không dấu', 400)
        if row:
            raise Blocked('Chặn: tên đăng nhập đã có', 400)
        if role not in ('facility', 'manager', 'admin') or (role == 'facility' and fac not in FAC):
            raise Blocked('Lỗi: vai hoặc cơ sở không hợp lệ', 400)
        pw = set_password(username, role, fac if role == 'facility' else None, name)
        log('Quản trị', 'Tạo tài khoản ' + username, '—')
        return ok('Đã tạo tài khoản ' + username, username=username, password=pw)
    if not row:
        raise Blocked('Lỗi: không có tài khoản này', 404)
    if act == 'toggle':
        if username == me:
            raise Blocked('Chặn: không tự khóa tài khoản của mình', 400)
        q('UPDATE users SET active=? WHERE username=?', (0 if row['active'] else 1, username))
        q('DELETE FROM sessions WHERE username=?', (username,))
        done = ('Khóa' if row['active'] else 'Mở khóa') + ' tài khoản ' + username
        log('Quản trị', done, '—')
        return ok('Đã ' + done[0].lower() + done[1:])
    if act == 'reset':
        pw = set_password(username, row['role'], row['fac'], row['name'])
        q('DELETE FROM sessions WHERE username=?', (username,))
        log('Quản trị', 'Cấp lại mật khẩu cho ' + username, '—')
        return ok('Đã cấp lại mật khẩu cho ' + username, username=username, password=pw)
    raise Blocked('Lỗi: thao tác không tồn tại', 400)


def patient_state(rid):
    r = get_ref(rid)
    if not r:
        raise Blocked('Chặn: hồ sơ không còn tồn tại', 404)
    d = r['data']
    return {'id': r['id'], 'ho_ten': d.get('ho_ten', ''), 'sender': r['sender'], 'receiver': r['receiver'],
            'chuyen_khoa': d.get('chuyen_khoa', ''), 'ly_do': d.get('ly_do', ''), 'state': r['state'],
            'consent': r['consent'], 'parent': r['parent'], 'labCount': len(r['labs']), 'share': scope(r),
            'urgent': bool(r['emergency']), 'canChange': r['state'] in CHANGEABLE,
            'decisions': [{k: x[k] for k in ('t', 'transfer', 'share', 'by', 'name', 'channel')} for x in r['decisions']]}


# ---------- tài khoản, phiên đăng nhập ----------
def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(salt), 200_000).hex()


def set_password(username, role, fac, name):
    pw, salt = secrets.token_hex(5), secrets.token_hex(16)
    q('INSERT OR REPLACE INTO users(username, salt, pw, role, fac, name, active) VALUES(?,?,?,?,?,?,1)',
      (username, salt, hash_pw(pw, salt), role, fac, name))
    return pw


def create_users(reset=False, write_file=True):
    made = {}
    for username, role, fac, name in ACCOUNTS:
        if reset or not q('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
            made[username] = set_password(username, role, fac, name)
    if made and write_file:
        fresh = reset or not os.path.isfile(ACCOUNTS_FILE)
        lines = ['Tài khoản mẫu của Cổng điều phối chuyển tuyến (đồ án MIS).',
                 'Đổi mật khẩu sau khi đăng nhập. Không đưa tệp này lên mạng hoặc vào kho mã.', ''] if fresh else []
        lines += [f'{u:12} {made[u]:12} {FAC[f]["name"] if f else ROLE_WHO[r]}' for u, r, f, _ in ACCOUNTS if u in made]
        with open(ACCOUNTS_FILE, 'w' if fresh else 'a', encoding='utf-8') as fh:   # đã có tệp thì chỉ ghi thêm
            fh.write('\n'.join(lines) + '\n')
        print(f'Đã tạo mật khẩu cho {len(made)} tài khoản, xem tệp {ACCOUNTS_FILE}')
    return made


FAILS = {}   # địa chỉ IP -> các mốc đăng nhập sai gần đây


def too_many_fails(ip):
    t = time.time()
    FAILS[ip] = [x for x in FAILS.get(ip, []) if t - x < 600]
    return len(FAILS[ip]) >= 10


def note_fail(ip):
    FAILS.setdefault(ip, []).append(time.time())


def new_session(kind, subject, username=None):
    tok = secrets.token_urlsafe(32)
    q('INSERT INTO sessions(tok, kind, subject, expires, username) VALUES(?,?,?,?,?)',
      (sha(tok), kind, subject, int(time.time()) + SESSION_H * 3600, username))
    return f'sid={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_H * 3600}'


CLEAR_COOKIE = 'sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0'


def login(b, ip):
    if too_many_fails(ip):
        raise Blocked('Chặn: đăng nhập sai quá nhiều lần, thử lại sau 10 phút', 429)
    username, pw = str(b.get('username', '')).strip().lower()[:50], str(b.get('password', ''))[:200]
    row = q('SELECT * FROM users WHERE username=?', (username,)).fetchone()
    if not row or not hmac.compare_digest(hash_pw(pw, row['salt']), row['pw']):
        note_fail(ip)
        log(username or '(trống)', 'Đăng nhập sai', '—', False)
        return 401, {'ok': False, 'msg': 'Chặn: sai tên đăng nhập hoặc mật khẩu'}, None
    if not row['active']:
        log(username, 'Đăng nhập bằng tài khoản đã khóa', '—', False)
        return 403, {'ok': False, 'msg': 'Chặn: tài khoản đã bị khóa, liên hệ quản trị'}, None
    return 200, {'ok': True, 'msg': 'Đã đăng nhập', 'user': username}, open_session(row)


def open_session(row):
    """Tạo phiên cho một nhân viên và ghi nhật ký đăng nhập kèm họ tên."""
    kind, subject = row['role'], row['fac'] or row['role']
    CTX['person'] = row['name'] or row['username']
    log(subject if kind == 'facility' else ROLE_WHO[kind], 'Đăng nhập', '—')
    return new_session(kind, subject, row['username'])


def patient_login(b, ip):
    if too_many_fails(ip):
        raise Blocked('Chặn: nhập sai quá nhiều lần, thử lại sau 10 phút', 429)
    rid, code = str(b.get('ref', '')).strip().upper()[:20], str(b.get('code', '')).strip()[:10]
    r = get_ref(rid) if REF_ID.fullmatch(rid) else None
    fail = (401, {'ok': False, 'msg': 'Chặn: mã hồ sơ hoặc mã xác nhận không đúng'}, None)
    if not r or r['state'] not in CHANGEABLE | {'Chờ đồng ý'} or not r['code']:
        note_fail(ip)
        return fail
    if r['code_fails'] >= CODE_MAX_FAILS:
        return 403, {'ok': False, 'msg': 'Chặn: mã đã bị khóa do nhập sai nhiều lần, hãy nhờ cơ sở gửi cấp mã mới'}, None
    if not hmac.compare_digest(code, r['code']):
        note_fail(ip)
        r['code_fails'] += 1
        save(r)
        log('Người bệnh', 'Nhập sai mã xác nhận', rid, False)
        return fail
    log('Người bệnh', 'Mở yêu cầu đồng ý', rid)
    return 200, {'ok': True, 'msg': 'Đã mở yêu cầu đồng ý'}, new_session('patient', rid)


def demo_login(b):
    """Chế độ demo: vào thẳng một vai mà không cần mật khẩu, để trình bày. Tắt bằng DEMO=0 khi dùng thật."""
    if not DEMO:
        raise Blocked('Chặn: đăng nhập nhanh chỉ có ở chế độ demo', 403)
    who = str(b.get('as', ''))
    if who in FAC or who in ROLE_WHO:   # demo trông như đăng nhập thật; chế độ demo chỉ chạy với dữ liệu giả
        row = q('SELECT * FROM users WHERE active=1 AND (fac=? OR (fac IS NULL AND role=?)) ORDER BY rowid LIMIT 1', (who, who)).fetchone()
        if not row:
            raise Blocked('Chặn: vai này chưa có tài khoản đang hoạt động', 400)
        return 200, {'ok': True, 'msg': 'Đã đăng nhập'}, open_session(row)
    if who == 'patient':
        rid = str(b.get('ref', '')).strip().upper()[:20]
        r = get_ref(rid) if REF_ID.fullmatch(rid) else None
        if not r or r['id'] not in [x['id'] for x in demo_pending()]:
            raise Blocked('Chặn: hồ sơ này không chờ người bệnh trả lời', 400)
        log('Người bệnh', 'Mở yêu cầu đồng ý (demo, bỏ qua mã)', rid)
        return 200, {'ok': True, 'msg': f'Đang dùng vai Người bệnh của hồ sơ {rid}'}, new_session('patient', rid)
    raise Blocked('Lỗi: vai không hợp lệ', 400)


def demo_pending():
    if not DEMO:
        raise Blocked('Chặn: chỉ có ở chế độ demo', 403)
    # Chỉ ở chế độ demo mới trả kèm mã xác nhận, để ô "Mã xác nhận" tự điền khi trình bày
    return [{'id': r['id'], 'ho_ten': r['data'].get('ho_ten', ''), 'receiver': r['receiver'], 'code': r['code']}
            for r in all_refs() if r['code'] and (r['state'] == 'Chờ đồng ý' or (r['emergency'] and not r['decisions'] and r['state'] in CHANGEABLE))]


# ---------- dữ liệu mẫu (giả) ----------
# Phương pháp, đơn vị đo, khoảng tham chiếu minh họa cho dữ liệu mẫu, không dùng cho chuyên môn
LAB_META = {'Troponin T': ('Miễn dịch điện hóa phát quang', 'ng/mL', '< 0,014'), 'Công thức máu': ('Đếm tế bào tự động', 'G/L', '4,0 – 10,0'),
            'Kali máu': ('Điện cực chọn lọc ion', 'mmol/L', '3,5 – 5,0'), 'Creatinin máu': ('Enzym so màu', 'µmol/L', '44 – 80'),
            'Đông máu cơ bản': ('Đo thời gian đông', 'giây', '11,0 – 13,5'), 'Nhóm máu': ('Gelcard', '', ''),
            'Điện giải đồ': ('Điện cực chọn lọc ion', 'mmol/L', '135 – 145')}


def seed_lab(base, r, ten, h, ket_qua, don_vi=None, ten_nb=None, **extra):
    """Thêm một kết quả mẫu đã trả cách mốc h giờ. extra dùng để cố ý bỏ trống một trường."""
    image = ten.startswith(('X-quang', 'Siêu âm'))
    pp, dvdo, kc = LAB_META.get(ten, ('Siêu âm Doppler' if ten == 'Siêu âm tim' else 'Siêu âm B-mode' if ten.startswith('Siêu âm') else 'X-quang kỹ thuật số', '', ''))
    add_lab(r, r['sender'], dict({
        'ten': ten, 'ket_qua': ket_qua, 'dvdo': dvdo, 'kc': kc, 'phuong_phap': pp, 'don_vi': don_vi or DIRECTORY[1 if image else 0],
        'lay_mau': fmt_vn(base - int((h + (0.1 if image else 0.8)) * HOUR)), 'thoi_diem': fmt_vn(base - int(h * HOUR)),
        'nguoi_lam': 'KTV. Ngô Thị Bích' if image else 'KTV. Huỳnh Văn Lộc', 'nguoi_ky': 'BS. Đoàn Hải Yến' if image else 'BS. Cao Thị Mai',
        'ten_nb': r['data']['ho_ten'] if ten_nb is None else ten_nb}, **extra))


def seed():
    global FORCE_T
    for table in ('refs', 'caps', 'audit', 'notices'):
        q(f'DELETE FROM {table}')
    q("DELETE FROM sessions WHERE kind='patient'")
    q("DELETE FROM sqlite_sequence WHERE name='audit'")
    set_setting('n', 0)
    set_setting('off', 0)
    q("DELETE FROM settings WHERE k='cfg'")
    load_config()
    for key, val in {'B|TM': 'HAN_CHE', 'B|CT': 'CO_THE', 'C|TM': 'CO_THE', 'C|CT': 'HAN_CHE', 'C|NK': 'CO_THE', 'D|CT': 'CO_THE'}.items():
        f, sp = key.split('|')
        q('INSERT INTO caps(fac, sp, val) VALUES(?,?,?)', (f, sp, val))
    base = int(time.time() * 1000)

    def at(h):
        global FORCE_T
        FORCE_T = base - int(h * HOUR)

    try:
        at(30)
        a = create_ref('A', 'B', {'ho_ten': 'Nguyễn Văn M', 'ngay_sinh': '1964-03-04', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                                  'chan_doan': 'Đau thắt ngực ổn định, nghiệm pháp gắng sức dương tính', 'ly_do': 'Cần chụp mạch vành theo lịch', 'dinh_danh': '089064000123'})
        seed_lab(base, a, 'Troponin T', 31, '0,008')
        request_consent(a, 'A')
        at(29); answer_consent(a, True)
        at(26); go(a, 'Đang xem xét', 'B')
        at(20)
        a = create_ref('A', 'C', {'ho_ten': 'Trần Thị H', 'ngay_sinh': '1971-09-12', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                                  'chan_doan': 'Gãy cổ xương đùi phải', 'ly_do': 'Cần phẫu thuật kết hợp xương', 'dinh_danh': '089171000456'})
        seed_lab(base, a, 'X-quang khớp háng phải', 20.5, 'Gãy cổ xương đùi phải, di lệch')
        request_consent(a, 'A')
        at(19)
        a = create_ref('A', 'B', {'ho_ten': 'Lê Văn K', 'ngay_sinh': '1980-08-15', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                                  'chan_doan': 'Bệnh mạch vành mạn, còn đau ngực khi gắng sức', 'ly_do': 'Cần chụp mạch vành theo lịch', 'dinh_danh': '089080000789'})
        request_consent(a, 'A')
        at(18); answer_consent(a, True)
        at(17); go(a, 'Đang xem xét', 'B')
        at(16); go(a, 'Từ chối tiếp nhận', 'B', 'Hết giường khoa Tim mạch can thiệp trong tuần này')
        at(2)
        a = create_ref('A', 'C', {'ho_ten': 'Phạm Thị N', 'ngay_sinh': '2023-05-20', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'NK',
                                  'chan_doan': 'Sốt cao co giật tái diễn', 'ly_do': 'Cần theo dõi thần kinh nhi', 'dinh_danh': ''})
        seed_lab(base, a, 'Công thức máu', 2.5, 'Bạch cầu 15,2', kc='5,0 – 14,5')
        if SEED_EXTRA:
            seed_extra(base, at)
        q('UPDATE notices SET seen=1 WHERE t<?', (base - 12 * HOUR,))      # tin cũ coi như đã đọc
    finally:
        FORCE_T = None


def seed_extra(base, at):
    """Thêm hồ sơ mẫu để mỗi trạng thái và mỗi tình huống đều có ít nhất một ví dụ khi trình bày."""
    def lab(r, ten, h, ket_qua, don_vi=None, ten_nb=None, **extra):
        seed_lab(base, r, ten, h, ket_qua, don_vi, ten_nb, **extra)

    def sent(r, h):                      # xin đồng ý rồi người bệnh đồng ý ngay sau đó
        at(h); request_consent(r, r['sender'])
        at(h - 0.5); answer_consent(r, True)

    # 0005: nơi nhận D vừa nhận được, chưa ai mở. D bấm "Bắt đầu xem xét".
    at(5)
    r = create_ref('A', 'D', {'ho_ten': 'Đinh Gia Bảo', 'ngay_sinh': '1986-11-30', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Vỡ xương gót hai bên', 'ly_do': 'Ngã cao, cần phẫu thuật và theo dõi cột sống',
                              'dinh_danh': '089086004417'})
    lab(r, 'X-quang xương gót hai bên', 5.5, 'Vỡ xương gót, lún diện khớp')
    sent(r, 4.5)

    # 0006: Bệnh viện C yêu cầu bổ sung. Bệnh viện A thêm xét nghiệm, gửi lại thì người bệnh phải đồng ý lại.
    at(14)
    r = create_ref('A', 'C', {'ho_ten': 'Bùi Văn Thắng', 'ngay_sinh': '1957-02-11', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Rung nhĩ đáp ứng thất nhanh', 'ly_do': 'Nhịp nhanh không kiểm soát được bằng thuốc',
                              'dinh_danh': '089057002231'})
    lab(r, 'Kali máu', 14.5, '3,1')
    sent(r, 13.5)
    at(11); go(r, 'Đang xem xét', 'C')
    at(10); go(r, 'Cần bổ sung', 'C', 'Bổ sung điện tâm đồ 12 chuyển đạo và siêu âm tim')

    # 0007: Bệnh viện B đã tiếp nhận. Bệnh viện A bấm "Hoàn tất chuyển tuyến" khi người bệnh đã đến.
    at(9)
    r = create_ref('A', 'B', {'ho_ten': 'Mai Thị Hồng', 'ngay_sinh': '1968-06-25', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Gãy kín hai xương cẳng chân trái', 'ly_do': 'Cần phẫu thuật đóng đinh nội tủy',
                              'dinh_danh': '089168005512'})
    lab(r, 'X-quang cẳng chân trái', 9.5, 'Gãy 1/3 giữa hai xương, di lệch')
    sent(r, 8.5)
    at(7); go(r, 'Đang xem xét', 'B')
    at(6.5); lab_decide(r, 'B', {'i': 0, 'dec': 'dung'})
    at(6); go(r, 'Được tiếp nhận', 'B')

    # 0008: đã hoàn tất trọn vẹn từ 3 ngày trước.
    at(80)
    r = create_ref('A', 'C', {'ho_ten': 'Lý Minh Anh', 'ngay_sinh': '2017-10-08', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'NK',
                              'chan_doan': 'Viêm phổi thùy, tràn dịch màng phổi phải', 'ly_do': 'Cần dẫn lưu màng phổi và theo dõi tại khoa nhi', 'dinh_danh': '089317004410'})
    lab(r, 'Siêu âm màng phổi', 80.5, 'Tràn dịch màng phổi phải, bề dày 22 mm')
    at(79.5); request_consent(r, 'A')             # trẻ em: cha mẹ trả lời thay
    at(79); decide(r, clean_answer({'transfer': True, 'share': list(SCOPES), 'by': 'rep', 'name': 'Trần Thị Bích Vân', 'relation': 'Mẹ'}))
    at(78); go(r, 'Đang xem xét', 'C')
    at(77); go(r, 'Được tiếp nhận', 'C')
    at(71); go(r, 'Người bệnh đã đến', 'C')
    at(70); go(r, 'Hoàn tất', 'A')

    # 0009: người bệnh không đồng ý chuyển. Bệnh viện D không bao giờ thấy hồ sơ này.
    at(48)
    r = create_ref('A', 'D', {'ho_ten': 'Châu Văn Lộc', 'ngay_sinh': '1949-12-01', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Suy tim mạn đợt cấp', 'ly_do': 'Cần điều chỉnh thuốc tại chuyên khoa tim mạch',
                              'dinh_danh': '089049006678'})
    at(47); request_consent(r, 'A')
    at(46); answer_consent(r, False)

    # 0010: Bệnh viện A hủy khi đang chờ người bệnh (người bệnh đã xuất viện).
    at(30)
    r = create_ref('A', 'B', {'ho_ten': 'Tôn Nữ Diệu', 'ngay_sinh': '1990-04-17', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Trật khớp vai phải', 'ly_do': 'Nắn thất bại tại chỗ', 'dinh_danh': '089190003321'})
    at(29); request_consent(r, 'A')
    at(26); go(r, 'Đã hủy', 'A')

    # 0011: hồ sơ thứ hai đang chờ người bệnh, để trang người bệnh có nhiều mã khác nhau.
    at(3)
    r = create_ref('A', 'C', {'ho_ten': 'Võ Thị Sen', 'ngay_sinh': '1975-01-29', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Tăng huyết áp kháng trị, giảm chức năng thận', 'ly_do': 'Huyết áp 170/100 dù đã dùng ba thuốc, cần tìm nguyên nhân',
                              'dinh_danh': '089175001190'})
    lab(r, 'Creatinin máu', 3.5, '168')
    at(2.5); request_consent(r, 'A')

    # 0012: Bệnh viện C đang xem, các kết quả xét nghiệm bị gắn nhãn "Cần xem lại" vì nhiều lý do khác nhau.
    at(6)
    r = create_ref('A', 'C', {'ho_ten': 'Quách Thị Mỹ', 'ngay_sinh': '1983-07-14', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Gãy đầu dưới xương quay phải', 'ly_do': 'Gãy phức tạp phạm khớp, cần phẫu thuật',
                              'dinh_danh': '089183009021'})
    lab(r, 'X-quang cổ tay phải', 6.5, 'Gãy phạm khớp, di lệch')
    lab(r, 'Điện giải đồ', 6.4, 'Natri 139', nguoi_ky='')                                   # thiếu người ký duyệt
    lab(r, 'Công thức máu', 120, 'Bạch cầu 7,4')                       # cũ hơn 72 giờ
    lab(r, 'Đông máu cơ bản', 6.2, 'PT 13', don_vi='Phòng khám tư nhân Hòa Bình')                    # đơn vị ngoài danh mục
    lab(r, 'Nhóm máu', 6.1, 'O Rh+', ten_nb='Quách Thị Mai')                  # sai tên người bệnh
    sent(r, 5.5)
    at(4); go(r, 'Đang xem xét', 'C')

    # 0013 → CT-014: Bệnh viện B từ chối, Bệnh viện A chuyển hướng sang Bệnh viện D, người bệnh đồng ý lại.
    at(40)
    r = create_ref('A', 'B', {'ho_ten': 'Hồ Văn Tài', 'ngay_sinh': '1961-09-03', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Nhồi máu cơ tim cũ, đau ngực khi gắng sức', 'ly_do': 'Cần chụp mạch vành để xét can thiệp',
                              'dinh_danh': '089061007745'})
    lab(r, 'Troponin T', 40.5, '0,011')
    sent(r, 39.5)
    at(38); go(r, 'Đang xem xét', 'B')
    at(36); go(r, 'Từ chối tiếp nhận', 'B', 'Phòng can thiệp tim mạch đang bảo trì')
    at(35); _, nid = redirect(r, 'A', 'D')
    n = get_ref(nid)
    at(34); answer_consent(n, True)
    at(33); go(n, 'Đang xem xét', 'D')

    # 0015: ca cấp cứu, gửi ngay không chờ người bệnh trả lời; quyết định của người bệnh sẽ bổ sung sau.
    at(1.5)
    r = create_ref('A', 'B', {'ho_ten': 'Trịnh Văn Sơn', 'ngay_sinh': '1972-03-18', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Đa chấn thương, sốc mất máu', 'ly_do': 'Tai nạn giao thông, vượt khả năng hồi sức tại chỗ',
                              'dinh_danh': '089072003356'})
    lab(r, 'Công thức máu', 1.6, 'Hemoglobin 72', dvdo='g/L', kc='130 – 170')
    at(1.4); send_emergency(r, 'A', {'kind': 'Cấp cứu', 'decider': 'BS. Nguyễn Hữu Phước, trưởng kíp trực',
                                     'reason': 'Người bệnh hôn mê, chưa liên lạc được thân nhân', 'contact': 'Đã gọi trực cấp cứu nơi nhận lúc chuyển'})

    # 0016: nơi nhận D mất kết nối lúc gửi. Nay đã có kết nối, A bấm "Gửi lại" trên cùng mã hồ sơ.
    at(2.2)
    r = create_ref('A', 'D', {'ho_ten': 'Dương Thị Kim', 'ngay_sinh': '1955-08-08', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Hẹp van động mạch chủ nặng', 'ly_do': 'Ngất khi gắng sức, cần đánh giá thay van',
                              'dinh_danh': '089155002209'})
    lab(r, 'Siêu âm tim', 3, 'Diện tích lỗ van 0,7 cm²')
    FAC['D']['link'] = False
    sent(r, 2)
    FAC['D']['link'] = True

    # 0017: người đại diện đồng ý chuyển nhưng không chia sẻ kết quả xét nghiệm. C thấy phần bị ẩn.
    at(4.2)
    r = create_ref('A', 'C', {'ho_ten': 'Lưu Thị Ngân', 'ngay_sinh': '1944-05-02', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Suy tim độ III', 'ly_do': 'Cần đánh giá đặt máy tái đồng bộ tim', 'dinh_danh': '089144001178'})
    lab(r, 'Kali máu', 4.6, '4,4')
    at(4); request_consent(r, 'A')
    at(3.6); decide(r, clean_answer({'transfer': True, 'share': ['hc', 'ls'], 'by': 'rep', 'name': 'Đặng Quốc Đạt', 'relation': 'Con trai'}))

    # 0018: người bệnh đã đến nơi nhận, chờ A bấm hoàn tất.
    at(26)
    r = create_ref('A', 'B', {'ho_ten': 'Phùng Văn Hậu', 'ngay_sinh': '1966-10-21', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Nhịp chậm xoang có triệu chứng', 'ly_do': 'Cần đặt máy tạo nhịp vĩnh viễn', 'dinh_danh': '089066007723'})
    lab(r, 'Kali máu', 26.5, '4,1')
    sent(r, 25.5)
    at(24); go(r, 'Đang xem xét', 'B')
    at(23); go(r, 'Được tiếp nhận', 'B')
    at(8); go(r, 'Người bệnh đã đến', 'B')


def migrate(write_file):
    """Nâng cơ sở dữ liệu tạo từ bản cũ: thêm cột, đổi tên tài khoản mẫu. Không xóa dữ liệu nào."""
    for table, cols in NEW_COLS.items():
        have = {row[1] for row in q(f'PRAGMA table_info({table})')}
        for c in cols:
            if c.split()[0] not in have:
                q(f'ALTER TABLE {table} ADD COLUMN {c}')
    q('CREATE INDEX IF NOT EXISTS audit_ref ON audit(ref)')
    q('CREATE INDEX IF NOT EXISTS audit_action ON audit(action)')
    if setting('ver') == '3':
        return
    for old, new in OLD_NAMES.items():
        q('UPDATE OR IGNORE users SET username=? WHERE username=?', (new, old))
    for username, _, _, name in ACCOUNTS:
        q('UPDATE users SET name=? WHERE username=? AND name IS NULL', (name, username))
    for r in all_refs():                 # bản cũ không có bước hệ thống xác nhận đã nhận
        if r['state'] == 'Đã gửi':
            r['state'] = 'Đã nhận hồ sơ'
            r['history'].append('Đã nhận hồ sơ')
            save(r)
    q('DELETE FROM sessions')
    set_setting('ver', 3)
    if write_file and os.path.isfile(ACCOUNTS_FILE):
        with open(ACCOUNTS_FILE, encoding='utf-8') as fh:
            body = fh.read()
        for old, new in OLD_NAMES.items():
            body = re.sub(rf'(?m)^{old}\b', new, body)
        with open(ACCOUNTS_FILE, 'w', encoding='utf-8') as fh:
            fh.write(body)


def init_db(write_accounts=True):
    global DB
    DB = sqlite3.connect(DB_PATH, check_same_thread=False)
    DB.row_factory = sqlite3.Row
    DB.execute('PRAGMA journal_mode=WAL')
    DB.executescript(SCHEMA)
    migrate(write_accounts)
    load_config()
    made = create_users(write_file=write_accounts)
    if setting('seeded') is None and DEMO:   # bản thật (DEMO=0) khởi đầu trống, không nạp dữ liệu giả
        seed()
        set_setting('seeded', '1')
    DB.commit()
    return made


# ---------- giao tiếp HTTP ----------
REF_ID = re.compile(r'CT-(?:[A-Z0-9]{2,5}-\d{4}-)?\d{1,6}')     # nhận cả mã ngắn của bản cũ
OPS = {'consent', 'resend', 'cancel', 'finish', 'close', 'review', 'accept', 'more', 'reject', 'redirect',
       'edit', 'lab', 'newcode', 'tamper', 'arrive', 'retry', 'record', 'emergency', 'labdec'}
CTYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
          '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon'}


def ok(msg, **extra):
    return 200, dict({'ok': True, 'msg': msg}, **extra), None


def config():
    return {'FAC': FAC, 'SP': SP, 'SUPPORT': SUPPORT, 'DIRECTORY': DIRECTORY, 'OVERDUE_H': OVERDUE_H, 'STALE_H': STALE_H,
            'KEEP_ACCEPTED': KEEP_ACCEPTED, 'KEEP_OTHER': KEEP_OTHER, 'STALE_BY': STALE_BY, 'SCOPES': SCOPES, 'LABDEC': LAB_DECISIONS, 'demo': DEMO}


def ref_op(fac, rid, op, b):
    r = get_ref(rid) if REF_ID.fullmatch(rid) else None
    if not r or not can_see(r, fac) or r['purged']:
        log(fac, f'Thao tác trái phép ({op})', rid[:20], False)
        return 403, {'ok': False, 'msg': 'Chặn: không có quyền với hồ sơ này'}, None
    reason = text(b.get('reason'), 500, 'lý do')
    if op == 'consent':
        return ok(request_consent(r, fac))
    if op == 'resend':
        return ok(resend(r, fac))
    simple = {'cancel': 'Đã hủy', 'finish': 'Hoàn tất', 'close': 'Đã đóng', 'review': 'Đang xem xét', 'accept': 'Được tiếp nhận',
              'arrive': 'Người bệnh đã đến'}
    if op in simple:
        return ok(go(r, simple[op], fac))
    if op == 'retry':
        return ok(retry(r, fac))
    if op == 'record':
        return ok(record_answer(r, fac, b))
    if op == 'emergency':
        return ok(send_emergency(r, fac, b))
    if op == 'labdec':
        return ok(lab_decide(r, fac, b))
    if op == 'more':
        return ok(go(r, 'Cần bổ sung', fac, reason))
    if op == 'reject':
        return ok(go(r, 'Từ chối tiếp nhận', fac, reason))
    if op == 'redirect':
        msg, nid = redirect(r, fac, str(b.get('newFac', '')))
        return ok(msg, id=nid)
    if op == 'edit':
        return ok(edit_ref(r, fac, b.get('data')))
    if op == 'lab':
        return ok(add_lab(r, fac, b.get('lab')))
    if op == 'newcode':
        if fac != r['sender'] or r['state'] not in CHANGEABLE | {'Chờ đồng ý'}:
            raise Blocked('Chặn: chỉ cơ sở gửi cấp mã mới, khi người bệnh còn trả lời hoặc đổi ý được', 409)
        issue_code(r)
        save(r)
        log(fac, 'Cấp mã xác nhận mới', rid)
        return ok('Đã cấp mã xác nhận mới, mã cũ hết hiệu lực')
    if op == 'tamper':        # chỉ để trình diễn: sửa thẳng dữ liệu mà không đi qua quy tắc
        if not DEMO or fac != r['sender']:
            raise Blocked('Chặn: chức năng này chỉ có ở chế độ demo', 403)
        i = b.get('i')
        if not isinstance(i, int) or not 0 <= i < len(r['labs']):
            raise Blocked('Lỗi: không có xét nghiệm này', 400)
        l = r['labs'][i]
        s = l.get('ket_qua') or ''
        l['ket_qua'] = re.sub(r'\d', lambda m: str((int(m.group()) + 1) % 10), s, count=1) if re.search(r'\d', s) else s + '0'
        save(r)
        return ok('Đã sửa ngầm một chữ số trong cơ sở dữ liệu (mô phỏng). Mã băm bây giờ không còn khớp.')
    raise Blocked('Lỗi: thao tác không tồn tại', 404)


class Handler(BaseHTTPRequestHandler):
    server_version = 'ChuyenTuyen/1.0'
    sys_version = ''

    def log_message(self, fmt, *args):
        sys.stderr.write(f'{self.address_string()} {fmt % args}\n')

    def do_GET(self):
        self.route('GET')

    def do_POST(self):
        self.route('POST')

    def security_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def send_json(self, status, obj, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        if cookie:
            self.send_header('Set-Cookie', cookie + ('; Secure' if CLOUD else ''))
        if STORE is not None:            # để máy chủ khác biết trình duyệt này đã thấy bản nào
            self.send_header('Set-Cookie', f'rev={STORE.rev}; Path=/; HttpOnly; SameSite=Strict' + ('; Secure' if CLOUD else ''))
        self.security_headers()
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def static(self, path):
        if path in ('/', '/nguoi-benh'):   # trang nhân viên và trang người bệnh dùng chung một giao diện
            path = '/index.html'
        full = os.path.normpath(os.path.join(STATIC, path.lstrip('/')))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            return self.send_json(404, {'ok': False, 'msg': 'Không tìm thấy'})
        with open(full, 'rb') as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', CTYPES.get(os.path.splitext(full)[1], 'application/octet-stream'))
        self.send_header('Cache-Control', 'no-cache')
        self.security_headers()
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def session(self):
        raw = self.headers.get('Cookie') or ''
        m = re.search(r'(?:^|;\s*)sid=([A-Za-z0-9_\-]+)', raw)
        if not m:
            return None
        row = q('SELECT kind, subject, username FROM sessions WHERE tok=? AND expires>?', (sha(m.group(1)), int(time.time()))).fetchone()
        return (row['kind'], row['subject'], sha(m.group(1)), row['username']) if row else None

    def route(self, method):
        path = urlparse(self.path).path
        if not path.startswith('/api/'):
            if method == 'GET':
                return self.static(path)
            return self.send_json(405, {'ok': False, 'msg': 'Không hỗ trợ'})
        body = {}
        if method == 'POST':
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                return self.send_json(403, {'ok': False, 'msg': 'Chặn: yêu cầu đến từ trang khác'})
            if 'application/json' not in (self.headers.get('Content-Type') or ''):
                return self.send_json(415, {'ok': False, 'msg': 'Lỗi: cần gửi JSON'})
            n = int(self.headers.get('Content-Length') or 0)
            if n > 1_000_000:
                return self.send_json(413, {'ok': False, 'msg': 'Lỗi: dữ liệu quá lớn'})
            try:
                body = json.loads(self.rfile.read(n) or b'{}')
            except ValueError:
                return self.send_json(400, {'ok': False, 'msg': 'Lỗi: JSON không hợp lệ'})
            if not isinstance(body, dict):
                body = {}
        with LOCK:
            result = self.run(method, path, body) if STORE is None else self.run_stored(method, path, body)
        self.send_json(*result)

    def run(self, method, path, body):
        CTX['person'] = ''
        try:
            result = self.api(method, path, body)
            DB.commit()
            return result
        except Blocked as e:
            DB.rollback()
            load_config()
            return e.status, {'ok': False, 'msg': e.msg}, None
        except Exception:
            DB.rollback()
            traceback.print_exc()
            return 500, {'ok': False, 'msg': 'Lỗi máy chủ, xem cửa sổ chạy máy chủ'}, None

    def run_stored(self, method, path, body):
        """Như run() nhưng nạp dữ liệu trước và lưu sau. Nơi khác vừa ghi trước thì làm lại trên dữ liệu mới."""
        try:
            for _ in range(8):
                STORE.pull(self.headers, method != 'GET')
                result = self.run(method, path, body)
                if STORE.push():
                    return result
            return 503, {'ok': False, 'msg': 'Hệ thống đang bận, vui lòng thử lại'}, None
        except Exception:
            traceback.print_exc()
            return 503, {'ok': False, 'msg': 'Không kết nối được kho dữ liệu, vui lòng thử lại'}, None

    def client_ip(self):
        return (CLOUD and self.headers.get('X-Real-Ip')) or self.client_address[0]

    def api(self, m, path, b):
        ip = self.client_ip()
        if m == 'GET' and path == '/api/config':
            return 200, config(), None
        if m == 'POST' and path == '/api/login':
            return login(b, ip)
        if m == 'POST' and path == '/api/patient/login':
            return patient_login(b, ip)
        if m == 'POST' and path == '/api/demo/login':
            return demo_login(b)
        if m == 'GET' and path == '/api/demo/pending':
            return 200, {'ok': True, 'refs': demo_pending()}, None
        s = self.session()
        if m == 'POST' and path == '/api/logout':
            if s:
                q('DELETE FROM sessions WHERE tok=?', (s[2],))
            return 200, {'ok': True, 'msg': 'Đã đăng xuất'}, CLEAR_COOKIE
        if not s:
            return 401, {'ok': False, 'msg': 'Chưa đăng nhập hoặc phiên đã hết hạn'}, None
        kind, subj, _tok, username = s
        user = q('SELECT name FROM users WHERE username=?', (username,)).fetchone() if username else None
        CTX['person'] = (user['name'] or username) if user else ''
        me = {'kind': kind, 'name': CTX['person'], 'user': username}

        if kind == 'patient':
            if m == 'GET' and path == '/api/state':
                return 200, {'me': {'kind': 'patient'}, 'now': now(), 'ref': patient_state(subj)}, None
            if m == 'POST' and path == '/api/patient/answer':
                return ok(decide(get_ref(subj), clean_answer(b)))
            raise Blocked('Chặn: người bệnh không có quyền này')

        if m == 'POST' and path == '/api/password':
            return self.change_password(subj if kind == 'facility' else ROLE_WHO[kind], username, b)

        if kind == 'manager':
            if m == 'GET' and path == '/api/state':
                return 200, {'me': me, 'now': now(), 'stats': stats()}, None
            raise Blocked('Chặn: quản lý chỉ xem số liệu tổng hợp')

        if kind == 'admin':
            if m == 'GET' and path == '/api/state':
                return 200, dict({'me': me, 'now': now()}, **admin_state()), None
            if m == 'POST' and path == '/api/admin/config':
                return ok(save_config(b))
            if m == 'POST' and path == '/api/admin/user':
                return user_op(b, username)
            if m == 'POST' and path == '/api/admin/purge':
                return ok(purge_all())
            if m == 'POST' and path == '/api/admin/tick':
                h = b.get('hours')
                if not DEMO or h not in (1, 24, 192, 744):
                    raise Blocked('Chặn: chỉ tua giờ ở chế độ demo', 403)
                set_setting('off', int(setting('off', '0')) + h * HOUR)
                log('Quản trị', f'Tua giờ hệ thống thêm {h} giờ (demo)', '—')
                return ok(f'Đã tua giờ hệ thống thêm {h} giờ')
            if m == 'POST' and path == '/api/admin/reset':
                if not DEMO:
                    raise Blocked('Chặn: chỉ đặt lại dữ liệu ở chế độ demo', 403)
                seed()
                return ok('Đã đặt lại dữ liệu mẫu')
            raise Blocked('Chặn: quản trị không có quyền này')

        fac = subj
        if path.startswith('/api/admin/'):
            raise Blocked('Chặn: chỉ quản trị dùng được chức năng này')
        if m == 'GET' and path == '/api/state':
            refs = [ref_view(r, fac) for r in all_refs() if can_see(r, fac)]
            notices = [dict(row) for row in q('SELECT id, ref, t, msg, seen FROM notices WHERE fac=? ORDER BY t DESC, id DESC LIMIT 30', (fac,))]
            return 200, {'me': dict(me, fac=fac), 'now': now(), 'refs': refs, 'cap': caps_dict(), 'notices': notices}, None
        if m == 'POST' and path == '/api/notices/seen':
            q('UPDATE notices SET seen=1 WHERE fac=?', (fac,))
            return ok('')
        mm = re.fullmatch(r'/api/refs/([^/]+)', path)
        if m == 'GET' and mm:
            rid = mm.group(1).upper()[:20]
            r, msg = view_check(rid, fac)
            q('UPDATE notices SET seen=1 WHERE fac=? AND ref=?', (fac, rid))
            return (200, {'ok': True, 'msg': msg, 'id': rid}, None) if r else (403, {'ok': False, 'msg': msg}, None)
        if m == 'POST' and path == '/api/refs':
            data = clean_data(b.get('data'))
            r = create_ref(fac, str(b.get('receiver', '')), data)
            if b.get('consent') is True:     # tạo và xin đồng ý trong một lần; thiếu thông tin thì hoàn tác cả hai
                request_consent(r, fac)
                return ok(f"Đã tạo {r['id']} và đang chờ người bệnh đồng ý. Đưa mã hồ sơ và mã xác nhận cho người bệnh.", id=r['id'])
            return ok(f"Đã tạo bản nháp {r['id']}. Kéo xuống để thêm kết quả xét nghiệm và xin đồng ý.", id=r['id'])
        mm = re.fullmatch(r'/api/refs/([^/]+)/([a-z]+)', path)
        if m == 'POST' and mm and mm.group(2) in OPS:
            return ref_op(fac, mm.group(1).upper(), mm.group(2), b)
        if m == 'POST' and path == '/api/caps':
            sp, val = b.get('sp'), b.get('val') or ''
            if sp not in SUPPORT[fac] or val not in ('', 'CO_THE', 'HAN_CHE'):
                raise Blocked('Chặn: cơ sở chỉ cập nhật năng lực của chuyên khoa mình có', 400)
            if val:
                q('INSERT INTO caps(fac, sp, val) VALUES(?,?,?) ON CONFLICT(fac, sp) DO UPDATE SET val=excluded.val', (fac, sp, val))
            else:
                q('DELETE FROM caps WHERE fac=? AND sp=?', (fac, sp))
            log(fac, 'Cập nhật năng lực: ' + SP[sp], '—')
            return ok('Đã cập nhật năng lực ' + SP[sp])
        raise Blocked('Lỗi: không có chức năng này', 404)

    def change_password(self, who, username, b):
        old, new = str(b.get('old', ''))[:200], str(b.get('new', ''))[:200]
        row = q('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if not row or not hmac.compare_digest(hash_pw(old, row['salt']), row['pw']):
            raise Blocked('Chặn: mật khẩu hiện tại không đúng', 400)
        if len(new) < 8:
            raise Blocked('Chặn: mật khẩu mới cần ít nhất 8 ký tự', 400)
        salt = secrets.token_hex(16)
        q('UPDATE users SET salt=?, pw=? WHERE username=?', (salt, hash_pw(new, salt), row['username']))
        log(who, 'Đổi mật khẩu', '—')
        return ok('Đã đổi mật khẩu')


def housekeeping():
    """Chạy nền mỗi 10 phút: xóa nội dung hết hạn lưu và phiên đã hết hạn."""
    while True:
        time.sleep(600)
        with LOCK:
            try:
                purge_all()
                q('DELETE FROM sessions WHERE expires<?', (int(time.time()),))
                DB.commit()
            except Exception:
                DB.rollback()
                traceback.print_exc()


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except AttributeError:
        pass
    init_db()
    if len(sys.argv) > 1 and sys.argv[1] == 'reset-passwords':
        with LOCK:
            create_users(reset=True)
            DB.commit()
        return
    threading.Thread(target=housekeeping, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    shown = 'localhost' if HOST in ('127.0.0.1', '0.0.0.0') else HOST
    print(f'Cổng điều phối chuyển tuyến đang chạy tại http://{shown}:{PORT}  (chế độ demo: {"bật" if DEMO else "tắt"})')
    if DEMO:
        print('CHÚ Ý: chế độ demo đang bật, ai cũng vào được mọi vai không cần mật khẩu. Đặt DEMO=0 trước khi dùng thật.')
    if HOST == '0.0.0.0':
        print('Máy khác trong cùng mạng vào bằng địa chỉ IP của máy này, ví dụ http://192.168.1.10:%d' % PORT)
    print('Bấm Ctrl+C để dừng.')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('Đã dừng máy chủ.')


if __name__ == '__main__':
    main()
