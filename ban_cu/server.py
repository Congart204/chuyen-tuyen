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
HOUR = 3600 * 1000
DAY = 24 * HOUR
KEEP_ACCEPTED, KEEP_OTHER = 30, 7       # số ngày giữ nội dung hồ sơ
OVERDUE_H, STALE_H = 24, 72             # ngưỡng quá hạn phản hồi, ngưỡng kết quả xét nghiệm cũ
SESSION_H = 8                           # phiên đăng nhập hết hạn sau 8 giờ
CODE_MAX_FAILS = 5                      # nhập sai mã xác nhận quá số lần này thì khóa mã
VN = timezone(timedelta(hours=7))

FAC = {'A': {'name': 'Bệnh viện A', 'tier': 'Tuyến dưới'}, 'B': {'name': 'Bệnh viện B', 'tier': 'Tuyến trên'},
       'C': {'name': 'Bệnh viện C', 'tier': 'Tuyến trên'}, 'D': {'name': 'Bệnh viện D', 'tier': 'Tuyến trên'}}
SP = {'TM': 'Tim mạch', 'CT': 'Chấn thương chỉnh hình', 'NK': 'Nhi khoa'}
SUPPORT = {'A': [], 'B': ['TM', 'CT'], 'C': ['TM', 'CT', 'NK'], 'D': ['TM', 'NK']}
DIRECTORY = ['Khoa Xét nghiệm A', 'Khoa Xét nghiệm B', 'Khoa Xét nghiệm C', 'Khoa Xét nghiệm D']
ACCOUNTS = [('bv-a', 'facility', 'A'), ('bv-b', 'facility', 'B'), ('bv-c', 'facility', 'C'),
            ('bv-d', 'facility', 'D'), ('quantri', 'admin', None)]

STATES_OK = {
    'Nháp': ['Chờ đồng ý', 'Đã hủy'],
    'Chờ đồng ý': ['Đã gửi', 'Người bệnh từ chối', 'Đã hủy'],
    'Đã gửi': ['Đang xem xét', 'Đã hủy'],
    'Đang xem xét': ['Cần bổ sung', 'Được tiếp nhận', 'Từ chối tiếp nhận'],
    'Cần bổ sung': ['Đã gửi', 'Chờ đồng ý', 'Đã hủy'],
    'Được tiếp nhận': ['Hoàn tất'],
    'Từ chối tiếp nhận': ['Đã đóng'],
    'Người bệnh từ chối': ['Đã đóng'],
}
RECEIVER_STATES = {'Đang xem xét', 'Cần bổ sung', 'Được tiếp nhận', 'Từ chối tiếp nhận'}
SENDER_ONLY = {'Chờ đồng ý', 'Đã hủy', 'Hoàn tất', 'Đã đóng'}
REVOKED = {'Từ chối tiếp nhận', 'Đã đóng', 'Đã hủy', 'Người bệnh từ chối'}   # cơ sở nhận mất quyền xem nội dung
ACTIVE = {'Chờ đồng ý', 'Đã gửi', 'Đang xem xét', 'Cần bổ sung'}             # đang xử lý, không xóa theo hạn lưu
REQUIRED = [('ho_ten', 'họ tên'), ('ngay_sinh', 'ngày sinh'), ('chuyen_khoa', 'chuyên khoa'), ('ly_do', 'lý do chuyển')]
LAB_REQUIRED = [('ten', 'tên xét nghiệm'), ('thoi_diem', 'thời điểm thực hiện'), ('don_vi', 'đơn vị thực hiện'), ('ket_qua', 'kết quả')]
DATA_KEYS = ('ho_ten', 'ngay_sinh', 'gioi_tinh', 'dinh_danh', 'chuyen_khoa', 'chan_doan', 'ly_do')
LAB_KEYS = ('ten', 'thoi_diem', 'don_vi', 'ket_qua', 'ten_nb')


class Blocked(Exception):
    """Thao tác bị từ chối theo quy tắc nghiệp vụ. Mọi thay đổi trong yêu cầu đó bị hoàn tác."""
    def __init__(self, msg, status=403):
        super().__init__(msg)
        self.msg, self.status = msg, status


# ---------- cơ sở dữ liệu ----------
LOCK = threading.RLock()     # một yêu cầu một lúc: đủ cho quy mô vài cơ sở, giữ dữ liệu nhất quán
DB = None
SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, salt TEXT NOT NULL, pw TEXT NOT NULL, role TEXT NOT NULL, fac TEXT);
CREATE TABLE IF NOT EXISTS sessions(tok TEXT PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS refs(id TEXT PRIMARY KEY, sender TEXT, receiver TEXT, data TEXT, state TEXT, history TEXT,
  consent TEXT, created INTEGER, changed INTEGER, sent_at INTEGER, responded_at INTEGER, due_from INTEGER, parent TEXT,
  purged INTEGER DEFAULT 0, reason TEXT, reconsent INTEGER DEFAULT 0, code TEXT, code_fails INTEGER DEFAULT 0, labs TEXT);
CREATE TABLE IF NOT EXISTS caps(fac TEXT, sp TEXT, val TEXT, PRIMARY KEY(fac, sp));
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER, who TEXT, action TEXT, ref TEXT,
  ok INTEGER, prev TEXT, hash TEXT);
'''
COLS = ['id', 'sender', 'receiver', 'data', 'state', 'history', 'consent', 'created', 'changed', 'sent_at', 'responded_at',
        'due_from', 'parent', 'purged', 'reason', 'reconsent', 'code', 'code_fails', 'labs']
JSON_COLS = {'data', 'history', 'labs'}


def q(sql, args=()):
    return DB.execute(sql, args)


def setting(k, default=None):
    row = q('SELECT v FROM settings WHERE k=?', (k,)).fetchone()
    return row[0] if row else default


def set_setting(k, v):
    q('INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, str(v)))


FORCE_T = None   # chỉ dùng khi tạo dữ liệu mẫu, để đặt mốc thời gian trong quá khứ


def now():
    """Giờ hệ thống (mili giây). Ở chế độ demo cộng thêm phần tua giờ của quản trị."""
    if FORCE_T is not None:
        return FORCE_T
    return int(time.time() * 1000) + int(setting('off', '0'))


def sha(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


# ---------- nhật ký có chuỗi băm: sửa hay xóa một dòng cũ là lộ ----------
def log(who, action, ref, ok=True):
    t = now()
    row = q('SELECT hash FROM audit ORDER BY seq DESC LIMIT 1').fetchone()
    prev = row[0] if row else '0' * 64
    h = sha(f'{prev}|{t}|{who}|{action}|{ref}|{int(ok)}')
    q('INSERT INTO audit(t, who, action, ref, ok, prev, hash) VALUES(?,?,?,?,?,?,?)', (t, who, action, ref, int(ok), prev, h))


def verify_chain():
    prev = '0' * 64
    for row in q('SELECT seq, t, who, action, ref, ok, prev, hash FROM audit ORDER BY seq'):
        expect = sha(f"{prev}|{row['t']}|{row['who']}|{row['action']}|{row['ref']}|{row['ok']}")
        if row['prev'] != prev or row['hash'] != expect:
            return {'ok': False, 'badSeq': row['seq']}
        prev = row['hash']
    return {'ok': True, 'badSeq': None}


# ---------- đọc, ghi hồ sơ ----------
def load(row):
    r = {k: row[k] for k in COLS}
    for k in JSON_COLS:
        r[k] = json.loads(r[k]) if r[k] else ({} if k == 'data' else [])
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
            v = json.dumps(v, ensure_ascii=False)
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
    return KEEP_ACCEPTED if r['state'] in ('Được tiếp nhận', 'Hoàn tất') else KEEP_OTHER


def overdue_h(r):
    if r['state'] not in ('Đã gửi', 'Đang xem xét'):
        return 0
    start = r['due_from'] or r['sent_at'] or r['changed']
    return (now() - start) // HOUR


def missing(r):
    return [label for k, label in REQUIRED if not r['data'].get(k)]


def create_ref(sender, receiver, data, parent=None):
    if receiver not in FAC or receiver == sender or not SUPPORT[receiver]:
        raise Blocked('Chặn: cơ sở nhận không hợp lệ', 400)
    n = int(setting('n', '0')) + 1
    set_setting('n', n)
    rid, t = f'CT-{n:03d}', now()
    r = dict(id=rid, sender=sender, receiver=receiver, data=data, state='Nháp', history=['Nháp'], consent=None,
             created=t, changed=t, sent_at=None, responded_at=None, due_from=None, parent=parent, purged=False,
             reason=None, reconsent=False, code=None, code_fails=0, labs=[])
    save(r)
    log(sender, 'Tạo hồ sơ', rid)
    return r


def go(r, to, actor, reason=None):
    """Chuyển trạng thái hồ sơ: mọi quy tắc ai được làm gì, lúc nào đều nằm ở đây."""
    st = r['state']
    if to not in STATES_OK.get(st, []):
        raise Blocked(f"Chặn: không thể chuyển từ '{st}' sang '{to}'", 409)
    if (to == 'Người bệnh từ chối' or (to == 'Đã gửi' and st == 'Chờ đồng ý')) and actor != 'Người bệnh':
        raise Blocked('Chặn: chỉ người bệnh trả lời yêu cầu đồng ý')
    if to == 'Đã gửi' and st == 'Chờ đồng ý' and r['consent'] != 'yes':
        raise Blocked('Chặn: chưa có đồng ý của người bệnh')
    if to == 'Đã gửi' and r['reconsent']:
        raise Blocked('Chặn: dữ liệu đã đổi sau khi người bệnh đồng ý, cần xin đồng ý lại', 409)
    if to in RECEIVER_STATES and actor != r['receiver']:
        raise Blocked('Chặn: chỉ cơ sở nhận được phản hồi')
    if (to in SENDER_ONLY or (to == 'Đã gửi' and st == 'Cần bổ sung')) and actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi thực hiện bước này')
    if to == 'Từ chối tiếp nhận' and not reason:
        raise Blocked('Chặn: cần nhập lý do từ chối', 400)
    t = now()
    if to == 'Đã gửi':
        if not r['sent_at']:
            r['sent_at'] = t
        r['due_from'] = t            # hạn phản hồi tính từ lần gửi gần nhất
    if to in RECEIVER_STATES and to != 'Đang xem xét' and not r['responded_at']:
        r['responded_at'] = t
    r['state'], r['changed'] = to, t
    r['history'].append(to)
    if reason:
        r['reason'] = reason
    save(r)
    log(actor, 'Chuyển trạng thái: ' + to, r['id'])
    return 'Trạng thái: ' + to


def request_consent(r, actor):
    m = missing(r)
    if m:
        raise Blocked('Chặn: thiếu ' + ', '.join(m), 400)
    issue_code(r)
    return go(r, 'Chờ đồng ý', actor)


def answer_consent(r, yes):
    if r['state'] != 'Chờ đồng ý':
        raise Blocked('Chặn: hồ sơ không còn chờ người bệnh trả lời', 409)
    r['consent'] = 'yes' if yes else 'no'
    log('Người bệnh', 'Đồng ý chia sẻ' if yes else 'Từ chối chia sẻ', r['id'])
    msg = go(r, 'Đã gửi' if yes else 'Người bệnh từ chối', 'Người bệnh')
    r['code'] = None              # mã chỉ dùng một lần
    save(r)
    return msg


def resend(r, actor):
    if not r['reconsent']:
        return go(r, 'Đã gửi', actor)
    r['consent'], r['reconsent'] = None, False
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
    if changed and r['state'] == 'Cần bổ sung' and r['consent'] == 'yes':
        r['reconsent'] = True
    r['data'] = data
    save(r)
    log(actor, 'Sửa hồ sơ', r['id'])
    return 'Đã sửa hồ sơ'


def lab_key(l):
    return '|'.join((l.get(k) or '').strip() for k in LAB_KEYS)


def add_lab(r, actor, lab):
    if actor != r['sender']:
        raise Blocked('Chặn: chỉ cơ sở gửi được thêm kết quả xét nghiệm')
    if r['state'] not in ('Nháp', 'Cần bổ sung'):
        raise Blocked('Chặn: chỉ thêm xét nghiệm khi hồ sơ ở trạng thái Nháp hoặc Cần bổ sung', 409)
    if not isinstance(lab, dict):
        raise Blocked('Lỗi: dữ liệu xét nghiệm không hợp lệ', 400)
    l = {k: text(lab.get(k), 300, k) for k in LAB_KEYS}
    l['thoi_diem'] = l['thoi_diem'].replace('T', ' ')
    if l['thoi_diem'] and parse_vn(l['thoi_diem']) is None:
        raise Blocked('Lỗi: thời điểm phải có dạng YYYY-MM-DD HH:MM', 400)
    l['hash'], l['saved'] = sha(lab_key(l)), now()
    r['labs'].append(l)
    if r['state'] == 'Cần bổ sung' and r['consent'] == 'yes':
        r['reconsent'] = True
    save(r)
    log(actor, 'Thêm kết quả xét nghiệm', r['id'])
    m = [label for k, label in LAB_REQUIRED if not l[k]]
    return 'Cảnh báo: đã lưu, nhưng thiếu ' + ', '.join(m) if m else 'Hợp lệ: đã lưu kết quả xét nghiệm'


def lab_check(l, r):
    miss = [label for k, label in LAB_REQUIRED if not (l.get(k) or '').strip()]
    if len(miss) >= 2:
        return {'label': 'Chưa đủ thông tin', 'why': ['thiếu ' + ', '.join(miss)]}
    why = ['thiếu ' + miss[0]] if miss else []
    dv = (l.get('don_vi') or '').strip()
    if dv and dv not in DIRECTORY:
        why.append('đơn vị thực hiện nằm ngoài danh mục')
    if sha(lab_key(l)) != l.get('hash'):
        why.append('nội dung đã đổi sau khi lưu (mã băm không khớp)')
    if l.get('ten_nb') and norm_name(l['ten_nb']) != norm_name(r['data'].get('ho_ten')):
        why.append('tên người bệnh trên phiếu không khớp hồ sơ')
    t = parse_vn(l.get('thoi_diem') or '')
    if t is not None and t > now():
        why.append('thời điểm thực hiện nằm ở tương lai')
    elif t is not None and now() - t > STALE_H * HOUR:
        why.append(f'kết quả cũ hơn {STALE_H} giờ')
    return {'label': 'Cần xem lại' if why else 'Đủ căn cứ', 'why': why}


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
    n['labs'] = [dict(l) for l in r['labs']]
    save(n)
    request_consent(n, actor)
    return f"Hồ sơ mới {n['id']} (gốc {r['id']}) ở trạng thái {n['state']}; hồ sơ gốc: {r['state']}", n['id']


def purge_all():
    c = 0
    for r in all_refs():
        if not r['purged'] and r['state'] not in ACTIVE and now() > r['changed'] + keep_days(r) * DAY:
            r['data'], r['labs'], r['purged'], r['code'] = {}, [], True, None
            save(r)
            log('Hệ thống', 'Xóa nội dung hết hạn', r['id'])
            c += 1
    return f'Đã xóa nội dung {c} hồ sơ hết hạn, nhật ký được giữ lại' if c else 'Chưa có hồ sơ nào hết hạn lưu'


def can_see(r, fac):
    if fac == r['sender']:
        return True
    return fac == r['receiver'] and r['consent'] == 'yes' and r['state'] not in REVOKED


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
    if r['consent'] != 'yes':
        log(fac, 'Xem hồ sơ', rid, False)
        return None, 'Chặn: chưa có đồng ý của người bệnh'
    log(fac, 'Xem hồ sơ', rid)
    return r, 'Cho phép xem'


def ref_view(r, fac):
    """Bản hồ sơ gửi cho trình duyệt: chỉ những gì cơ sở này được thấy."""
    is_s = fac == r['sender']
    d = dict(r['data'])
    if not is_s and d.get('dinh_danh'):
        d['dinh_danh'] = mask(d['dinh_danh'])       # cơ sở nhận chỉ thấy số định danh đã che
    v = {k: r[k] for k in ('id', 'sender', 'receiver', 'state', 'history', 'consent', 'parent', 'purged', 'reason',
                           'reconsent', 'created', 'changed')}
    v['data'] = d
    v['labs'] = [dict({k: l.get(k, '') for k in LAB_KEYS}, hash=l.get('hash', ''), check=lab_check(l, r)) for l in r['labs']]
    v['overdueH'] = overdue_h(r)
    v['keepDays'] = keep_days(r)
    v['leftDays'] = math.ceil((r['changed'] + keep_days(r) * DAY - now()) / DAY)
    v['code'] = r['code'] if is_s and r['state'] == 'Chờ đồng ý' else None
    v['codeLocked'] = r['code_fails'] >= CODE_MAX_FAILS
    v['audit'] = [dict(row) for row in q('SELECT t, who, action, ok FROM audit WHERE ref=? ORDER BY seq DESC LIMIT 100', (r['id'],))]
    return v


def caps_dict():
    return {f'{row["fac"]}|{row["sp"]}': row['val'] for row in q('SELECT fac, sp, val FROM caps')}


def admin_state():
    refs = all_refs()
    live = [r for r in refs if not r['purged']]
    wait = [r for r in live if r['state'] in ('Đã gửi', 'Đang xem xét')]
    resp = [(r['responded_at'] - r['sent_at']) / HOUR for r in refs if r['sent_at'] and r['responded_at']]
    return {
        'stats': {'total': len(refs), 'waiting': len(wait), 'overdue': sum(1 for r in wait if overdue_h(r) >= OVERDUE_H),
                  'avgResponseH': round(sum(resp) / len(resp), 1) if resp else None,
                  'redirects': sum(1 for r in refs if r['parent']),
                  'blocked': q('SELECT COUNT(*) FROM audit WHERE ok=0').fetchone()[0]},
        'chain': verify_chain(),
        'audit': [dict(row) for row in q('SELECT seq, t, who, action, ref, ok FROM audit ORDER BY seq DESC LIMIT 300')],
    }


def patient_state(rid):
    r = get_ref(rid)
    if not r:
        raise Blocked('Chặn: hồ sơ không còn tồn tại', 404)
    d = r['data']
    return {'id': r['id'], 'ho_ten': d.get('ho_ten', ''), 'sender': r['sender'], 'receiver': r['receiver'],
            'chuyen_khoa': d.get('chuyen_khoa', ''), 'ly_do': d.get('ly_do', ''), 'state': r['state'],
            'consent': r['consent'], 'parent': r['parent'], 'labCount': len(r['labs'])}


# ---------- tài khoản, phiên đăng nhập ----------
def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(salt), 200_000).hex()


def create_users(reset=False, write_file=True):
    made = {}
    for username, role, fac in ACCOUNTS:
        exists = q('SELECT 1 FROM users WHERE username=?', (username,)).fetchone()
        if exists and not reset:
            continue
        pw, salt = secrets.token_hex(5), secrets.token_hex(16)
        q('INSERT OR REPLACE INTO users(username, salt, pw, role, fac) VALUES(?,?,?,?,?)', (username, salt, hash_pw(pw, salt), role, fac))
        made[username] = pw
    if made and write_file:
        lines = ['Tài khoản mẫu của Cổng điều phối chuyển tuyến (đồ án MIS).',
                 'Đổi mật khẩu sau khi đăng nhập. Không đưa tệp này lên mạng hoặc vào kho mã.', '']
        lines += [f'{u:10} {pw:12} {FAC[f]["name"] if f else "Quản trị"}' for u, r, f in ACCOUNTS if (pw := made.get(u))]
        with open(ACCOUNTS_FILE, 'w', encoding='utf-8') as fh:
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


def new_session(kind, subject):
    tok = secrets.token_urlsafe(32)
    q('INSERT INTO sessions(tok, kind, subject, expires) VALUES(?,?,?,?)',
      (sha(tok), kind, subject, int(time.time()) + SESSION_H * 3600))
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
    kind = 'admin' if row['role'] == 'admin' else 'facility'
    subject = 'admin' if kind == 'admin' else row['fac']
    log(subject if kind == 'facility' else 'Quản trị', 'Đăng nhập', '—')
    return 200, {'ok': True, 'msg': 'Đã đăng nhập'}, new_session(kind, subject) + f'|{username}'


def patient_login(b, ip):
    if too_many_fails(ip):
        raise Blocked('Chặn: nhập sai quá nhiều lần, thử lại sau 10 phút', 429)
    rid, code = str(b.get('ref', '')).strip().upper()[:20], str(b.get('code', '')).strip()[:10]
    r = get_ref(rid) if re.fullmatch(r'CT-\d{1,6}', rid) else None
    fail = (401, {'ok': False, 'msg': 'Chặn: mã hồ sơ hoặc mã xác nhận không đúng'}, None)
    if not r or r['state'] != 'Chờ đồng ý' or not r['code']:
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
    if who in FAC:
        log(who, 'Đăng nhập', '—')   # demo trông như đăng nhập thật; chế độ demo chỉ chạy với dữ liệu giả
        return 200, {'ok': True, 'msg': 'Đã đăng nhập'}, new_session('facility', who)
    if who == 'admin':
        log('Quản trị', 'Đăng nhập', '—')
        return 200, {'ok': True, 'msg': 'Đã đăng nhập'}, new_session('admin', 'admin')
    if who == 'patient':
        rid = str(b.get('ref', '')).strip().upper()[:20]
        r = get_ref(rid) if REF_ID.fullmatch(rid) else None
        if not r or r['state'] != 'Chờ đồng ý':
            raise Blocked('Chặn: hồ sơ này không chờ người bệnh trả lời', 400)
        log('Người bệnh', 'Mở yêu cầu đồng ý (demo, bỏ qua mã)', rid)
        return 200, {'ok': True, 'msg': f'Đang dùng vai Người bệnh của hồ sơ {rid}'}, new_session('patient', rid)
    raise Blocked('Lỗi: vai không hợp lệ', 400)


def demo_pending():
    if not DEMO:
        raise Blocked('Chặn: chỉ có ở chế độ demo', 403)
    # Chỉ ở chế độ demo mới trả kèm mã xác nhận, để ô "Mã xác nhận" tự điền khi trình bày
    return [{'id': r['id'], 'ho_ten': r['data'].get('ho_ten', ''), 'receiver': r['receiver'], 'code': r['code']}
            for r in all_refs() if r['state'] == 'Chờ đồng ý']


# ---------- dữ liệu mẫu (giả) ----------
def seed():
    global FORCE_T
    for table in ('refs', 'caps', 'audit'):
        q(f'DELETE FROM {table}')
    q("DELETE FROM sessions WHERE kind='patient'")
    q("DELETE FROM sqlite_sequence WHERE name='audit'")
    set_setting('n', 0)
    set_setting('off', 0)
    for key, val in {'B|TM': 'HAN_CHE', 'B|CT': 'CO_THE', 'C|TM': 'CO_THE', 'C|CT': 'HAN_CHE', 'C|NK': 'CO_THE', 'D|NK': 'CO_THE'}.items():
        f, sp = key.split('|')
        q('INSERT INTO caps(fac, sp, val) VALUES(?,?,?)', (f, sp, val))
    base = int(time.time() * 1000)

    def at(h):
        global FORCE_T
        FORCE_T = base - int(h * HOUR)

    try:
        at(30)
        a = create_ref('A', 'B', {'ho_ten': 'Nguyễn Văn M', 'ngay_sinh': '1964-03-04', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                                  'chan_doan': 'Nghi nhồi máu cơ tim', 'ly_do': 'Đau ngực, cần can thiệp', 'dinh_danh': '079064000123'})
        add_lab(a, 'A', {'ten': 'Troponin T', 'thoi_diem': fmt_vn(base - 31 * HOUR), 'don_vi': 'Khoa Xét nghiệm A',
                         'ket_qua': '1,25 ng/mL', 'ten_nb': 'Nguyễn Văn M'})
        request_consent(a, 'A')
        at(29); answer_consent(a, True)
        at(26); go(a, 'Đang xem xét', 'B')
        at(20)
        a = create_ref('A', 'C', {'ho_ten': 'Trần Thị H', 'ngay_sinh': '1971-09-12', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                                  'chan_doan': 'Gãy cổ xương đùi', 'ly_do': 'Cần phẫu thuật kết hợp xương', 'dinh_danh': '079171000456'})
        request_consent(a, 'A')
        at(19)
        a = create_ref('A', 'B', {'ho_ten': 'Lê Văn K', 'ngay_sinh': '1980-08-15', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                                  'chan_doan': 'Đau thắt ngực không ổn định', 'ly_do': 'Cần chụp mạch vành', 'dinh_danh': '079080000789'})
        request_consent(a, 'A')
        at(18); answer_consent(a, True)
        at(17); go(a, 'Đang xem xét', 'B')
        at(16); go(a, 'Từ chối tiếp nhận', 'B', 'Quá tải giường hồi sức tim mạch')
        at(2)
        a = create_ref('A', 'C', {'ho_ten': 'Phạm Thị N', 'ngay_sinh': '2019-05-20', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'NK',
                                  'chan_doan': 'Sốt cao co giật tái diễn', 'ly_do': 'Cần theo dõi thần kinh nhi', 'dinh_danh': ''})
        add_lab(a, 'A', {'ten': 'Công thức máu', 'thoi_diem': fmt_vn(base - int(2.5 * HOUR)), 'don_vi': 'Khoa Xét nghiệm A',
                         'ket_qua': 'Bạch cầu 15,2 G/L', 'ten_nb': 'Phạm Thị N'})
        if SEED_EXTRA:
            seed_extra(base, at)
    finally:
        FORCE_T = None


def seed_extra(base, at):
    """Thêm hồ sơ mẫu để mỗi trạng thái và mỗi tình huống đều có ít nhất một ví dụ khi trình bày."""
    def lab(r, ten, h, don_vi, ket_qua, ten_nb=None):
        add_lab(r, r['sender'], {'ten': ten, 'thoi_diem': fmt_vn(base - int(h * HOUR)), 'don_vi': don_vi,
                                 'ket_qua': ket_qua, 'ten_nb': r['data']['ho_ten'] if ten_nb is None else ten_nb})

    def sent(r, h):                      # xin đồng ý rồi người bệnh đồng ý ngay sau đó
        at(h); request_consent(r, r['sender'])
        at(h - 0.5); answer_consent(r, True)

    # CT-005: Bệnh viện D vừa nhận, chưa ai mở. Bệnh viện D bấm "Bắt đầu xem xét".
    at(5)
    r = create_ref('A', 'D', {'ho_ten': 'Đinh Gia Bảo', 'ngay_sinh': '2026-11-30', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'NK',
                              'chan_doan': 'Vàng da sơ sinh mức độ nặng', 'ly_do': 'Bilirubin tăng nhanh, cần chiếu đèn tích cực, có thể thay máu',
                              'dinh_danh': ''})
    lab(r, 'Bilirubin toàn phần', 5.5, 'Khoa Xét nghiệm A', '312 µmol/L')
    sent(r, 4.5)

    # CT-006: Bệnh viện C yêu cầu bổ sung. Bệnh viện A thêm xét nghiệm, gửi lại thì người bệnh phải đồng ý lại.
    at(14)
    r = create_ref('A', 'C', {'ho_ten': 'Bùi Văn Thắng', 'ngay_sinh': '1957-02-11', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Rung nhĩ đáp ứng thất nhanh', 'ly_do': 'Nhịp nhanh không kiểm soát được bằng thuốc',
                              'dinh_danh': '079057002231'})
    lab(r, 'Kali máu', 14.5, 'Khoa Xét nghiệm A', '3,1 mmol/L')
    sent(r, 13.5)
    at(11); go(r, 'Đang xem xét', 'C')
    at(10); go(r, 'Cần bổ sung', 'C', 'Bổ sung điện tâm đồ 12 chuyển đạo và siêu âm tim')

    # CT-007: Bệnh viện B đã tiếp nhận. Bệnh viện A bấm "Hoàn tất chuyển tuyến" khi người bệnh đã đến.
    at(9)
    r = create_ref('A', 'B', {'ho_ten': 'Mai Thị Hồng', 'ngay_sinh': '1968-06-25', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Gãy kín hai xương cẳng chân trái', 'ly_do': 'Cần phẫu thuật đóng đinh nội tủy',
                              'dinh_danh': '079168005512'})
    lab(r, 'X-quang cẳng chân trái', 9.5, 'Khoa Xét nghiệm A', 'Gãy 1/3 giữa hai xương, di lệch')
    sent(r, 8.5)
    at(7); go(r, 'Đang xem xét', 'B')
    at(6); go(r, 'Được tiếp nhận', 'B')

    # CT-008: đã hoàn tất trọn vẹn từ 3 ngày trước.
    at(80)
    r = create_ref('A', 'C', {'ho_ten': 'Lý Minh Anh', 'ngay_sinh': '2017-10-08', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'NK',
                              'chan_doan': 'Viêm ruột thừa cấp', 'ly_do': 'Cần phẫu thuật nhi', 'dinh_danh': '079317004410'})
    lab(r, 'Siêu âm ổ bụng', 80.5, 'Khoa Xét nghiệm A', 'Ruột thừa đường kính 9 mm, thâm nhiễm xung quanh')
    sent(r, 79.5)
    at(78); go(r, 'Đang xem xét', 'C')
    at(77); go(r, 'Được tiếp nhận', 'C')
    at(70); go(r, 'Hoàn tất', 'A')

    # CT-009: người bệnh không đồng ý chuyển. Bệnh viện D không bao giờ thấy hồ sơ này.
    at(48)
    r = create_ref('A', 'D', {'ho_ten': 'Châu Văn Lộc', 'ngay_sinh': '1949-12-01', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Suy tim mạn đợt cấp', 'ly_do': 'Cần điều chỉnh thuốc tại chuyên khoa tim mạch',
                              'dinh_danh': '079049006678'})
    at(47); request_consent(r, 'A')
    at(46); answer_consent(r, False)

    # CT-010: Bệnh viện A hủy khi đang chờ người bệnh (người bệnh đã xuất viện).
    at(30)
    r = create_ref('A', 'B', {'ho_ten': 'Tôn Nữ Diệu', 'ngay_sinh': '1990-04-17', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Trật khớp vai phải', 'ly_do': 'Nắn thất bại tại chỗ', 'dinh_danh': '079190003321'})
    at(29); request_consent(r, 'A')
    at(26); go(r, 'Đã hủy', 'A')

    # CT-011: hồ sơ thứ hai đang chờ người bệnh, để trang người bệnh có nhiều mã khác nhau.
    at(3)
    r = create_ref('A', 'C', {'ho_ten': 'Võ Thị Sen', 'ngay_sinh': '1975-01-29', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Tăng huyết áp cấp cứu', 'ly_do': 'Huyết áp 210/120 không giảm sau điều trị ban đầu',
                              'dinh_danh': '079175001190'})
    lab(r, 'Creatinin máu', 3.5, 'Khoa Xét nghiệm A', '168 µmol/L')
    at(2.5); request_consent(r, 'A')

    # CT-012: Bệnh viện C đang xem, các kết quả xét nghiệm bị gắn nhãn "Cần xem lại" vì nhiều lý do khác nhau.
    at(6)
    r = create_ref('A', 'C', {'ho_ten': 'Quách Thị Mỹ', 'ngay_sinh': '1983-07-14', 'gioi_tinh': 'Nữ', 'chuyen_khoa': 'CT',
                              'chan_doan': 'Gãy đầu dưới xương quay phải', 'ly_do': 'Gãy phức tạp phạm khớp, cần phẫu thuật',
                              'dinh_danh': '079183009021'})
    lab(r, 'X-quang cổ tay phải', 6.5, 'Khoa Xét nghiệm A', 'Gãy phạm khớp, di lệch')
    lab(r, 'Công thức máu', 120, 'Khoa Xét nghiệm A', 'Hồng cầu 4,1 T/L')                       # cũ hơn 72 giờ
    lab(r, 'Đông máu cơ bản', 6.2, 'Phòng khám tư nhân Hòa Bình', 'PT 13 giây')                    # đơn vị ngoài danh mục
    lab(r, 'Nhóm máu', 6.1, 'Khoa Xét nghiệm A', 'O Rh+', ten_nb='Quách Thị Mai')                  # sai tên người bệnh
    sent(r, 5.5)
    at(4); go(r, 'Đang xem xét', 'C')

    # CT-013 → CT-014: Bệnh viện B từ chối, Bệnh viện A chuyển hướng sang Bệnh viện D, người bệnh đồng ý lại.
    at(40)
    r = create_ref('A', 'B', {'ho_ten': 'Hồ Văn Tài', 'ngay_sinh': '1961-09-03', 'gioi_tinh': 'Nam', 'chuyen_khoa': 'TM',
                              'chan_doan': 'Nhồi máu cơ tim cũ, đau ngực tái phát', 'ly_do': 'Cần chụp và can thiệp mạch vành',
                              'dinh_danh': '079061007745'})
    lab(r, 'Troponin T', 40.5, 'Khoa Xét nghiệm A', '0,42 ng/mL')
    sent(r, 39.5)
    at(38); go(r, 'Đang xem xét', 'B')
    at(36); go(r, 'Từ chối tiếp nhận', 'B', 'Phòng can thiệp tim mạch đang bảo trì')
    at(35); _, nid = redirect(r, 'A', 'D')
    n = get_ref(nid)
    at(34); answer_consent(n, True)
    at(33); go(n, 'Đang xem xét', 'D')


def init_db(write_accounts=True):
    global DB
    DB = sqlite3.connect(DB_PATH, check_same_thread=False)
    DB.row_factory = sqlite3.Row
    DB.execute('PRAGMA journal_mode=WAL')
    DB.executescript(SCHEMA)
    made = create_users(write_file=write_accounts)
    if setting('seeded') is None and DEMO:   # bản thật (DEMO=0) khởi đầu trống, không nạp dữ liệu giả
        seed()
        set_setting('seeded', '1')
    DB.commit()
    return made


# ---------- giao tiếp HTTP ----------
REF_ID = re.compile(r'CT-\d{1,6}')
OPS = {'consent', 'resend', 'cancel', 'finish', 'close', 'review', 'accept', 'more', 'reject', 'redirect',
       'edit', 'lab', 'newcode', 'tamper'}
CTYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
          '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon'}


def ok(msg, **extra):
    return 200, dict({'ok': True, 'msg': msg}, **extra), None


def config():
    return {'FAC': FAC, 'SP': SP, 'SUPPORT': SUPPORT, 'DIRECTORY': DIRECTORY, 'OVERDUE_H': OVERDUE_H, 'STALE_H': STALE_H,
            'KEEP_ACCEPTED': KEEP_ACCEPTED, 'KEEP_OTHER': KEEP_OTHER, 'demo': DEMO}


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
    if op in ('cancel', 'finish', 'close', 'review', 'accept'):
        to = {'cancel': 'Đã hủy', 'finish': 'Hoàn tất', 'close': 'Đã đóng', 'review': 'Đang xem xét', 'accept': 'Được tiếp nhận'}[op]
        return ok(go(r, to, fac))
    if op == 'more':
        return ok(go(r, 'Cần bổ sung', fac, reason or 'Cần bổ sung thông tin'))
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
        if fac != r['sender'] or r['state'] != 'Chờ đồng ý':
            raise Blocked('Chặn: chỉ cơ sở gửi cấp mã mới khi hồ sơ đang chờ đồng ý', 409)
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
                         "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def send_json(self, status, obj, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        if cookie:
            self.send_header('Set-Cookie', cookie)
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
        row = q('SELECT kind, subject FROM sessions WHERE tok=? AND expires>?', (sha(m.group(1)), int(time.time()))).fetchone()
        return (row['kind'], row['subject'], sha(m.group(1))) if row else None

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
            try:
                status, obj, cookie = self.api(method, path, body)
                DB.commit()
            except Blocked as e:
                DB.rollback()
                status, obj, cookie = e.status, {'ok': False, 'msg': e.msg}, None
            except Exception:
                DB.rollback()
                traceback.print_exc()
                status, obj, cookie = 500, {'ok': False, 'msg': 'Lỗi máy chủ, xem cửa sổ chạy máy chủ'}, None
        self.send_json(status, obj, cookie)

    def api(self, m, path, b):
        ip = self.client_address[0]
        if m == 'GET' and path == '/api/config':
            return 200, config(), None
        if m == 'POST' and path == '/api/login':
            status, obj, cookie = login(b, ip)
            if cookie:
                cookie, username = cookie.split('|')
                obj['user'] = username
            return status, obj, cookie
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
        kind, subj, _tok = s

        if kind == 'patient':
            if m == 'GET' and path == '/api/state':
                return 200, {'me': {'kind': 'patient'}, 'now': now(), 'ref': patient_state(subj)}, None
            if m == 'POST' and path == '/api/patient/answer':
                return ok(answer_consent(get_ref(subj), bool(b.get('yes'))))
            raise Blocked('Chặn: người bệnh không có quyền này')

        if m == 'POST' and path == '/api/password':
            return self.change_password(kind, subj, b)

        if kind == 'admin':
            if m == 'GET' and path == '/api/state':
                return 200, dict({'me': {'kind': 'admin'}, 'now': now()}, **admin_state()), None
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
            return 200, {'me': {'kind': 'facility', 'fac': fac}, 'now': now(), 'refs': refs, 'cap': caps_dict()}, None
        mm = re.fullmatch(r'/api/refs/([^/]+)', path)
        if m == 'GET' and mm:
            rid = mm.group(1).upper()[:20]
            r, msg = view_check(rid, fac)
            return (200, {'ok': True, 'msg': msg, 'id': rid}, None) if r else (403, {'ok': False, 'msg': msg}, None)
        if m == 'POST' and path == '/api/refs':
            data = clean_data(b.get('data'))
            r = create_ref(fac, str(b.get('receiver', '')), data)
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

    def change_password(self, kind, subj, b):
        old, new = str(b.get('old', ''))[:200], str(b.get('new', ''))[:200]
        if kind == 'admin':
            row = q("SELECT * FROM users WHERE role='admin'").fetchone()
        else:
            row = q("SELECT * FROM users WHERE role='facility' AND fac=?", (subj,)).fetchone()
        if not row or not hmac.compare_digest(hash_pw(old, row['salt']), row['pw']):
            raise Blocked('Chặn: mật khẩu hiện tại không đúng', 400)
        if len(new) < 8:
            raise Blocked('Chặn: mật khẩu mới cần ít nhất 8 ký tự', 400)
        salt = secrets.token_hex(16)
        q('UPDATE users SET salt=?, pw=? WHERE username=?', (salt, hash_pw(new, salt), row['username']))
        log(subj if kind == 'facility' else 'Quản trị', 'Đổi mật khẩu', '—')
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
