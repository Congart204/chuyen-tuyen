# Cổng điều phối chuyển tuyến (đồ án MIS)

Hệ thống web cho bệnh viện tuyến dưới gửi hồ sơ chuyển tuyến lên tuyến trên: theo dõi trạng thái, kiểm tra kết quả xét nghiệm, ghi nhận quyết định của người bệnh, phân quyền và nhật ký chống sửa.

Các bệnh viện mang tên thật cho đúng bối cảnh đồ án, nhưng **người bệnh, nhân viên và hồ sơ đều là giả lập**. Các bệnh viện này không tham gia đồ án.

## Chạy

Chỉ cần **Python 3.8 trở lên**, không cài thêm gì. Dữ liệu là SQLite, nằm trong `data.db`.

```
python server.py
```

Mở http://localhost:8000. Lần chạy đầu, máy chủ tạo tài khoản mẫu và ghi mật khẩu vào `tai-khoan-demo.txt`:

| Tài khoản | Vai trò |
|---|---|
| bv-angiang | BVĐK khu vực tỉnh An Giang (nơi gửi) |
| bv-choray, bv-giadinh, bv-115 | Bệnh viện Chợ Rẫy, Nhân dân Gia Định, Nhân dân 115 (nơi nhận) |
| quanly | Quản lý: chỉ xem số liệu tổng hợp |
| quantri | Quản trị: nhật ký, cấu hình, tài khoản. **Không** mở được nội dung hồ sơ |

Người bệnh không có tài khoản, vào trang `/nguoi-benh` bằng **mã hồ sơ + mã xác nhận 6 số**.

**Đang dùng bản cũ?** Cứ chạy bình thường. Máy chủ tự nâng cấp `data.db`, giữ nguyên dữ liệu và mật khẩu, đổi tên `bv-a`, `bv-b`, `bv-c`, `bv-d` thành tên mới ở bảng trên. Muốn có 18 hồ sơ mẫu mới thì vào `quantri`, bấm **Đặt lại dữ liệu mẫu** (xóa hồ sơ đang có).

## Vòng đời hồ sơ

Nháp → Chờ đồng ý → Đã gửi → Đã nhận hồ sơ → Đang xem xét → Được tiếp nhận → Người bệnh đã đến → Hoàn tất.

- **Đã nhận hồ sơ** do hệ thống ghi. Nơi nhận mất kết nối thì thành **Gửi thất bại**, nơi gửi bấm Gửi lại, mã hồ sơ giữ nguyên.
- **Cần bổ sung** và **Từ chối tiếp nhận** luôn phải có nội dung.
- **Người bệnh** trả lời hai việc riêng: có chuyển không, và cho nơi nhận xem phần nào. Đổi ý được sau khi đã gửi, bằng mã mới.
- **Cấp cứu**: gửi ngay, phải ghi người quyết định và lý do, người bệnh trả lời sau.
- **Xét nghiệm**: nhãn Đủ căn cứ, Chưa đủ thông tin, Cần xem lại. Bác sĩ nơi nhận ghi quyết định; trái với nhãn thì phải ghi lý do.

## Cấu hình không cần sửa mã

Vào `quantri`:

- **Cấu hình**: ngưỡng quá hạn, thời hạn xét nghiệm (chung và theo từng loại), hạn lưu, danh mục đơn vị xét nghiệm, danh sách cơ sở. Bỏ chọn kết nối của một cơ sở để tạo tình huống Gửi thất bại.
- **Tài khoản**: thêm, khóa, mở khóa, cấp lại mật khẩu.

Chuyên khoa, thời gian phiên và số lần nhập sai mã vẫn nằm ở đầu `server.py` (`SP`, `SESSION_H`, `CODE_MAX_FAILS`).

## Chế độ demo

Mặc định bật. Giao diện giống bản thật, chỉ thêm việc bấm vào ô trống thì ô đó tự gõ dữ liệu mẫu. Trang đăng nhập có ô **Vai trò** để chọn tài khoản; mỗi máy nhớ vai đã chọn, nên nhiều người có thể cùng trình bày, mỗi máy một vai. Trang người bệnh có ô chọn hồ sơ đang chờ trả lời. Một trình duyệt chỉ giữ một vai; muốn hai vai trên một máy thì mở thêm cửa sổ ẩn danh. Nút nhỏ góc dưới bên trái (hoặc Ctrl+Shift+D) tắt tự điền.

**Khi dùng thật phải tắt**, nếu không ai cũng vào được mọi vai:

```
$env:DEMO="0"; python server.py
```

## Đưa lên Vercel (bản demo)

1. Đưa mã lên GitHub, rồi ở Vercel chọn **Add New > Project** và import kho mã. Không đổi cài đặt nào.
2. Trong dự án, mở **Storage**, chọn **Create Storage > Blob**, đặt quyền **Private**, nối với dự án.
3. Mở **Deployments**, chọn **Redeploy**. Lần mở đầu tiên tự tạo 18 hồ sơ mẫu.

Vercel không giữ tệp `data.db`, nên `api/index.py` lưu cơ sở dữ liệu vào Vercel Blob. Gói Hobby có giới hạn mỗi tháng (tháng 12/2026: 2.000 lần ghi, 10.000 lần đọc); mỗi thao tác có ghi nhật ký tốn một lần ghi, vượt hạn thì web ngừng tới kỳ sau. Bản này luôn ở chế độ demo: **ai có link cũng vào được mọi vai**, nên không nhập thông tin thật. Dữ liệu hết hạn không tự xóa theo giờ như khi chạy trên máy, quản trị bấm **Chạy xóa hết hạn**.

## Nhiều máy trong cùng mạng

```
$env:HOST="0.0.0.0"; python server.py
```

Xem IPv4 bằng `ipconfig`, các máy khác mở `http://<địa chỉ IP>:8000`. Nếu không vào được, cho phép Python qua Windows Firewall. Một trình duyệt chỉ giữ một phiên, muốn nhiều vai trên một máy thì dùng cửa sổ ẩn danh.

## 18 hồ sơ mẫu

Mã đầy đủ có dạng `CT-AG-<năm>-0001`. Tất cả do An Giang gửi.

| Số | Nơi nhận | Trạng thái | Dùng để cho thấy |
|---|---|---|---|
| 0001 | Chợ Rẫy | Đang xem xét | Quá hạn phản hồi |
| 0002 | Gia Định | Chờ đồng ý | Người bệnh nhập mã để trả lời |
| 0003 | Chợ Rẫy | Từ chối tiếp nhận | Chuyển hướng sang nơi khác |
| 0004 | Gia Định | Nháp | Thêm xét nghiệm, xin đồng ý |
| 0005 | 115 | Đã nhận hồ sơ | Bắt đầu xem xét |
| 0006 | Gia Định | Cần bổ sung | Bổ sung rồi gửi lại |
| 0007 | Chợ Rẫy | Được tiếp nhận | Báo người bệnh đã đến |
| 0008 | Gia Định | Hoàn tất | Hồ sơ đi trọn vòng |
| 0009 | 115 | Người bệnh từ chối | Nơi nhận không thấy hồ sơ |
| 0010 | Chợ Rẫy | Đã hủy | Nơi gửi hủy |
| 0011 | Gia Định | Chờ đồng ý | Hồ sơ chờ thứ hai |
| 0012 | Gia Định | Đang xem xét | 5 xét nghiệm đủ ba loại nhãn |
| 0013 | Chợ Rẫy | Đã đóng | Đã chuyển hướng sang 0014 |
| 0014 | 115 | Đang xem xét | Hồ sơ chuyển hướng |
| 0015 | Chợ Rẫy | Đã nhận hồ sơ | Ca cấp cứu |
| 0016 | 115 | Gửi thất bại | Bấm Gửi lại |
| 0017 | Gia Định | Đã nhận hồ sơ | Người đại diện trả lời, không chia sẻ xét nghiệm |
| 0018 | Chợ Rẫy | Người bệnh đã đến | Bấm Hoàn tất |

## Kiểm thử

```
python tests.py
```

Bộ kiểm tra chạy trên cơ sở dữ liệu tạm, không đụng tới `data.db`.

## Cấu trúc

| Tệp | Nội dung |
|---|---|
| `server.py` | Máy chủ: cơ sở dữ liệu, đăng nhập, **toàn bộ quy tắc và phân quyền** |
| `static/app.js`, `static/style.css`, `static/index.html`, `static/logo.svg` | Giao diện, không tự quyết quyền |
| `api/index.py`, `vercel.json`, `public/` | Phần chạy trên Vercel |
| `tests.py`, `tests_vercel.py` | Kiểm thử qua HTTP, và kiểm thử bản Vercel |

## Bản cũ để đối chiếu

Mở `/ban-cu` (người bệnh: `/ban-cu/nguoi-benh`). Đây là bản lượt 1 ngày 18/12/2026, giữ lại để thấy các lỗi đã sửa. `ban_cu/server.py` là mã gốc, không sửa; `cau_noi.py` và `kho.js` chỉ nối nó vào link chung. Dữ liệu nằm trong trình duyệt của từng người, không đụng tới bản mới. Chỉ có trên bản Vercel.

## Bảo mật (để trả lời hội đồng)

- Quy tắc chạy ở máy chủ, sửa JavaScript không vượt được.
- Mật khẩu băm PBKDF2-SHA256, 200.000 vòng. Đăng nhập sai 10 lần trong 10 phút thì khóa tạm. Phiên hết hạn sau 8 giờ.
- Mã người bệnh dùng một lần, sai 5 lần thì khóa.
- Nơi nhận chỉ thấy phần người bệnh cho phép, số định danh bị che, mất quyền xem khi hồ sơ bị từ chối, đóng hoặc người bệnh đổi ý.
- Nhật ký ghi tên người, gồm cả lượt bị chặn, nối bằng chuỗi băm SHA-256. Mã băm của xét nghiệm cũng nằm trong chuỗi này.

## Giới hạn khi dùng thật

- **HTTPS**: máy chủ chạy HTTP, phải đặt sau một máy chủ có HTTPS.
- **Mã người bệnh** đang do nhân viên nơi gửi đưa. Dùng thật phải gửi thẳng qua tin nhắn hoặc VNeID.
- **Chữ ký số**: mã băm chỉ cho biết dữ liệu bị đổi, không chứng minh ai phát hành. Người toàn quyền trên máy chủ vẫn có thể dựng lại cả chuỗi.
- **Gửi thất bại** là mô phỏng, chưa phải lỗi mạng thật. Chưa nối HIS.
- **Quy mô**: SQLite và một tiến trình. Nhiều cơ sở thì nên chuyển sang PostgreSQL.
- **Pháp lý**: dữ liệu sức khỏe thuộc Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15 và Nghị định 356/2025/NĐ-CP. Các ngưỡng là tham số của đồ án; thời hạn từng xét nghiệm lấy theo **dự thảo** 8/2026 của Bộ Y tế.
- **Sao lưu**: tắt máy chủ rồi chép `data.db` (cùng `data.db-wal`, `data.db-shm` nếu còn).

Quên mật khẩu thì chạy lệnh sau, mật khẩu mới được ghi vào `tai-khoan-demo.txt`:

```
python server.py reset-passwords
```
