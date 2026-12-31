<div align="center">
  <img src="assets/logo.png" alt="FU Quiz Tool Logo" width="110" height="110" />
  <h1>FU Quiz Tool (QuizSrc)</h1>
  <p><strong>Thu thập, OCR, lọc trùng đề trắc nghiệm <code>futhanhlam.tech</code> &amp; xuất trang ôn tập HTML tương tác</strong></p>
</div>

---

Tool Python dùng **Playwright** + **Gemini API (`google-genai`)** kèm **Extension Chrome/Brave có sẵn nút bấm** để tự động thu thập câu hỏi trắc nghiệm từ tài khoản hợp lệ của bạn trên `futhanhlam.tech`, đọc chữ trong ảnh bằng OCR kép (Gemini API + Windows WinRT OCR dự phòng offline), lọc trùng thông minh giữa các đề và xuất **file Markdown tối giản (`output/<MA_MON>.md`)** cùng **trang HTML học tập tương tác (`output/<MA_MON>.html`)**.

## Điểm nổi bật

- **Điều khiển bằng nút bấm trên Extension:** Không cần nhớ lệnh terminal — mọi thao tác chạy qua **Terminal Bridge** phía sau và gửi log trực tiếp về bảng Extension.
- **Kiểm tra trực tiếp số đề & số câu theo môn:** Khi đổi sang mã môn khác, bấm **`🔄 Cập nhật`** cạnh ô Mã môn (hoặc nhấn `Enter`) để xem tên môn, tổng số đề và tổng số câu cần quét trên web.
- **OCR kép có cache SHA-256:** Gửi ảnh theo lô lên **Gemini API** (giới hạn RPM, tự chia lẻ khi gặp lỗi) và tự động dự phòng bằng **Windows WinRT OCR cục bộ** nếu lỗi mạng hoặc bị chặn `recitation`.
- **Lọc trùng bất chấp đảo A/B/C/D:** Chuẩn hoá Unicode, bắt câu trùng / gần trùng bằng `rapidfuzz` và quy đổi đáp án theo **nội dung** lựa chọn (không theo chữ cái).
- **Sửa câu lỗi tự động (`repair`):** Tự quét ảnh thiếu/hỏng để tải bù, chạy lại OCR cho câu lỗi/rỗng/thiếu lựa chọn rồi tự gộp và xuất lại file.
- **File ôn tập tối giản, sạch mắt:**
  - Chỉ giữ câu hỏi, các lựa chọn và đáp án đúng — không lưu giải thích AI, bình luận hay số lần xuất hiện ở các đề.
  - Câu nghi ngờ đáp án / lỗi OCR chỉ gắn biểu tượng **`⚠️`**, không in chú thích dài dòng.
  - Trang **`output/<MA_MON>.html`** độc lập (mở offline): chế độ **`📖 Học & Tra cứu`**, **`✍️ Tự luyện`** (chấm điểm, hỗ trợ chọn nhiều đáp án), tìm kiếm nhanh phím `/`, lọc **`⚠️`** / **`❌ Sai`**, giao diện **Sáng / Tối** và nhúng sẵn logo thương hiệu.

---

## Cách dùng nhanh với Extension Chrome / Brave

### Cài Extension (chỉ làm 1 lần)
1. Mở Chrome hoặc Brave, truy cập: `chrome://extensions` (hoặc `brave://extensions`).
2. Bật công tắc **Developer mode** (*Chế độ dành cho nhà phát triển*) ở góc trên bên phải.
3. Bấm **Load unpacked** (*Tải tiện ích đã giải nén*) → chọn thư mục **`d:\Tool\QuizSrc\extension`**.
4. *(Khuyên dùng)* Ghim icon **FU Quiz Tool** lên thanh công cụ trình duyệt.

### Sử dụng hằng ngày (chỉ 2 bước)
1. **Bật server nền:** Nháy đúp file **`start_bridge.bat`** trong `d:\Tool\QuizSrc` *(một cửa sổ Terminal sẽ mở phía sau — để nguyên đó khi dùng Extension)*.
2. **Mở `futhanhlam.tech`** và bấm nút nổi **`Quiz Tool`** ở góc dưới bên trái (hoặc bấm icon Extension trên thanh công cụ). Extension sẽ tự điền mã môn đang mở; khi đổi sang mã môn khác, bấm **`🔄 Cập nhật`** để cập nhật thông tin đề & câu cần quét.

### Chức năng từng nút trên Extension

| Nút | Công dụng |
| --- | --- |
| **🔄 Cập nhật** | Kiểm tra tên môn, tổng số đề và tổng số câu cần quét trên web sau khi đổi Mã môn |
| **🚀 Chạy trọn gói** | Tự động chạy liên hoàn: `Thu thập đề → OCR → Lọc trùng & Gộp → Xuất MD & HTML` |
| **🔧 Quét & Sửa câu lỗi** | Tự phát hiện ảnh thiếu/hỏng (tải bù), câu lỗi OCR (chạy lại Gemini ảnh đơn / Windows OCR offline), rồi tự gộp và xuất lại |
| **🔐 Đăng nhập** | Mở cửa sổ trình duyệt chính thức riêng để đăng nhập Google (chỉ cần 1 lần; đăng nhập xong thì đóng cửa sổ đó lại) |
| **📥 Thu thập đề** | Tự động mở từng đề, tải ảnh gốc và đọc đáp án AI (lưu sau mỗi câu, chạy lại tự bỏ qua câu đã tải) |
| **🤖 Đọc ảnh OCR** | Gửi ảnh theo lô lên Gemini API để chép nguyên văn câu hỏi & lựa chọn A/B/C/D (có cache SHA-256) |
| **🧩 Lọc trùng & Gộp** | Gộp câu trùng/gần trùng kể cả khi đảo thứ tự đáp án, gắn cờ `⚠️` nếu đáp án mâu thuẫn hoặc lỗi OCR |
| **📄 Xuất MD & HTML** | Xuất `output/<MA_MON>.md` (tối giản) và `output/<MA_MON>.html` (học tập tương tác offline) |
| **🌐 Mở HTML ôn tập** | Chuyển trực tiếp từ `output/<MA_MON>.md` (giữ nguyên mọi chỉnh sửa tay nếu có) sang `.html` và mở ngay |
| **📂 Mở Output** | Mở nhanh thư mục chứa file kết quả |
| **⚙️ Cài đặt Gemini API Key** | Dán `GEMINI_API_KEY` và chọn model ngay trên Extension (không cần mở file `.env`) |

---

## Cài đặt môi trường ban đầu (Chỉ làm 1 lần)

- **Python 3.11+** (khuyến nghị dùng môi trường ảo `.venv`).
- **Gemini API Key** từ Google AI Studio (có thể điền trong mục Cài đặt của Extension hoặc sao chép `.env.example` thành `.env`).

```powershell
# 1. Tạo và kích hoạt môi trường ảo
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Cài thư viện
pip install -r requirements.txt

# 3. Cài Chromium dự phòng cho Playwright
playwright install chromium
```

---

## Cơ chế OCR & Lọc trùng gộp đề (`src`)

- **Bước OCR (đọc ảnh → chữ):** Dùng **Gemini API** (hoặc **Windows WinRT OCR** cục bộ khi dự phòng/`--offline`) *chỉ* để chép nguyên văn nội dung câu hỏi và lựa chọn từ ảnh.
- **Bước lọc trùng & gộp (chạy hoàn toàn offline, không tốn API key):**
  1. **Chuẩn hoá chữ:** Unicode NFC, chữ thường, bỏ dấu câu, ký tự ẩn và khoảng trắng thừa.
  2. **Bắt trùng bất chấp đảo A/B/C/D:** sắp xếp tập lựa chọn theo bảng chữ cái trước khi so khớp, kết hợp `rapidfuzz` (`token_set_ratio >= 90`) để gom cả câu gần trùng do lệch 1–2 ký tự OCR.
  3. **Quy đổi đáp án theo nội dung:** ví dụ Đề 1 ghi `B` (*"Rigor"*), Đề 2 đảo `A` (*"Rigor"*) vẫn được hiểu là cùng một đáp án. Nếu giữa các đề cho đáp án khác nhau, câu đó chỉ gắn cờ **`⚠️`**.
  4. **Sắp xếp ưu tiên nội bộ:** câu xuất hiện ở nhiều đề hơn được đẩy lên đầu file để ưu tiên ôn trước, nhưng không in số lần xuất hiện ra `.md` / `.html`.

---

## Tham khảo: Chạy trực tiếp bằng Terminal (CLI)

```powershell
# Bước 1: Đăng nhập (1 lần đầu hoặc khi hết hạn phiên)
python main.py login

# Bước 2: Thu thập đề (nên thử --limit 1 trước, sau đó bỏ --limit để lấy hết)
python main.py scrape --subject ENW493C --type FE --limit 1
python main.py scrape --subject ENW493C --type FE

# Bước 3: Đọc nội dung ảnh bằng Gemini OCR
python main.py ocr --subject ENW493C

# Bước 4: Lọc trùng & gộp câu hỏi
python main.py merge --subject ENW493C

# Bước 5: Xuất file tổng hợp Markdown & HTML (output/<MA_MON>.md và .html)
python main.py export --subject ENW493C

# Chuyển riêng từ file .md (kể cả sau khi sửa tay) sang .html và mở ngay trên trình duyệt
python main.py html --subject ENW493C --open
python main.py html --file output/ENW493C.md --open

# Tự quét & khắc phục câu bị lỗi ảnh / OCR (thêm --offline để dùng thẳng Windows OCR cục bộ)
python main.py repair --subject ENW493C
python main.py repair --subject ENW493C --offline

# Chạy bridge server cho Extension (tương đương nháy đúp start_bridge.bat)
python main.py bridge
```

*(Lệnh phụ trợ kỹ thuật `python main.py inspect --url <URL>` chỉ dùng khi trang web đổi giao diện cần chụp lại HTML vào `debug/` để bảo trì `site_selectors.py`.)*

---

## Cấu trúc thư mục

```text
QuizSrc/
├── assets/
│   └── logo.png         # Logo độc quyền dùng cho README & nhận diện dự án
├── start_bridge.bat     # Nháy đúp để bật server nền cho Extension
├── extension/           # Tiện ích Chrome / Brave (Manifest V3)
│   ├── manifest.json
│   ├── popup.html / popup.css / popup.js
│   ├── content.js       # Nút nổi Quiz Tool trên futhanhlam.tech
│   └── icons/           # icon16.png, icon48.png, icon128.png
├── bridge_server.py     # Server cục bộ 127.0.0.1:8765 kết nối Extension ↔ Python
├── main.py              # CLI chính (argparse)
├── config.py            # Đường dẫn, .env, logging, OCR & fuzzy config
├── site_selectors.py    # Selector ổn định cho 3 màn hình futhanhlam.tech
├── scraper.py           # login, scrape (tự động + resume) & inspect
├── ocr.py               # Gemini API OCR + rate limit + SHA-256 cache + Windows OCR fallback
├── merge.py             # Chuẩn hoá, lọc trùng, quy đổi đáp án & gắn cờ ⚠️
├── export.py            # Xuất Markdown tối giản (.md) & chuyển sang HTML học tập (.html)
├── repair.py            # Quét & sửa tự động ảnh thiếu/hỏng và câu lỗi OCR
├── requirements.txt
├── .env.example
├── .gitignore
├── browser_profile/     # Phiên đăng nhập riêng (bỏ qua trong git)
├── data/                # Ảnh gốc, JSON raw, OCR cache, dữ liệu gộp (bỏ qua trong git)
└── output/              # File ôn tập .md & .html cuối cùng (bỏ qua trong git)
```

---

## Lưu ý
- Chỉ sử dụng phiên đăng nhập hợp lệ của bạn, không vượt qua cơ chế bảo vệ hay giới hạn truy cập nào của trang web.
- Giữ bí mật file `.env` và thư mục `browser_profile/` (cũng như `data/`, `debug/`, `output/` — tất cả đã được thêm vào `.gitignore` và không đẩy lên GitHub).
- Bridge server chỉ lắng nghe trên `127.0.0.1:8765` (máy cá nhân của bạn) và chỉ chạy các hành động được kiểm duyệt sẵn.
