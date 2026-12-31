# Tool thu thập và tổng hợp đề thi futhanhlam.tech

Tool Python dùng **Playwright** + **Gemini API (`google-genai`)** kèm **Extension Chrome/Brave có sẵn nút bấm** để tự động thu thập câu hỏi trắc nghiệm từ tài khoản hợp lệ của bạn trên `futhanhlam.tech`, đọc chữ trong ảnh bằng Gemini OCR, lọc trùng giữa các đề và xuất **file Markdown tối giản (`output/<MA_MON>.md`)** cùng **trang HTML học tập tương tác (`output/<MA_MON>.html`)** (chỉ câu hỏi, các lựa chọn, đáp án; câu nghi ngờ chỉ gắn `⚠️`, không có chú thích, không hiện số lần xuất hiện ở các đề, không lưu giải thích hay bình luận).

---

## Cách dễ nhất: Dùng nút bấm trên Extension Chrome / Brave

Thay vì gõ lệnh trong terminal, bạn có thể bấm nút ngay trên trình duyệt — **terminal phía sau sẽ tự chạy và gửi log trực tiếp về Extension**.

### Cài Extension (chỉ làm 1 lần)
1. Mở Chrome hoặc Brave, truy cập: `chrome://extensions` (hoặc `brave://extensions`).
2. Bật công tắc **Developer mode** (*Chế độ dành cho nhà phát triển*) ở góc trên bên phải.
3. Bấm **Load unpacked** (*Tải tiện ích đã giải nén*) → chọn thư mục **`d:\Tool\QuizSrc\extension`**.
4. *(Khuyên dùng)* Ghim icon **FU Quiz Tool** lên thanh công cụ trình duyệt.

### Sử dụng hằng ngày (chỉ 2 bước)
1. **Bật server nền:** Nháy đúp file **`start_bridge.bat`** trong `d:\Tool\QuizSrc` *(một cửa sổ Terminal sẽ mở phía sau — để nguyên đó khi dùng Extension)*.
2. **Mở `futhanhlam.tech`** và bấm nút nổi **`🛠️ Quiz Tool`** ở góc dưới bên trái (hoặc bấm icon Extension trên thanh công cụ). Extension sẽ tự điền mã môn đang mở!

### Ý nghĩa từng nút trên Extension
- **🔐 Đăng nhập:** Mở cửa sổ trình duyệt chính thức riêng để đăng nhập Google (chỉ cần làm 1 lần; đăng nhập xong thì đóng cửa sổ đó lại).
- **📥 Thu thập đề:** Tự động mở từng đề, tải ảnh gốc và lấy đáp án AI (lưu sau mỗi câu, chạy lại tự bỏ qua câu đã tải; không lưu giải thích hay bình luận).
- **🤖 Đọc ảnh OCR:** Gửi ảnh theo lô lên Gemini API để chép nguyên văn câu hỏi & lựa chọn A/B/C/D (có cache SHA-256 và giới hạn RPM).
- **🧩 Lọc trùng & Gộp:** Gộp câu trùng/gần trùng kể cả khi đảo thứ tự đáp án, gắn cờ `⚠️` nếu đáp án mâu thuẫn giữa các đề hoặc lỗi OCR.
- **📄 Xuất MD & HTML:** Xuất `output/<MA_MON>.md` (tối giản) và `output/<MA_MON>.html` (trang học tập tương tác offline có tìm kiếm nhanh, chế độ Tự luyện chấm điểm, lọc `⚠️`, giao diện Tối/Sáng).
- **🌐 Mở HTML ôn tập:** Chuyển trực tiếp từ `output/<MA_MON>.md` (giữ nguyên mọi chỉnh sửa tay nếu có) sang `.html` và mở ngay trên trình duyệt.
- **🚀 Chạy trọn gói:** Tự động chạy liên hoàn `Thu thập đề → OCR → Lọc trùng & Gộp → Xuất MD & HTML`.
- **🔧 Quét & Sửa câu lỗi:** Tự động phát hiện và khắc phục ảnh bị thiếu/hỏng (tải bù từ web), câu bị lỗi OCR/rỗng/thiếu lựa chọn (ưu tiên Gemini ảnh đơn, tự chuyển Windows WinRT OCR cục bộ nếu lỗi hoặc bị chặn `recitation`), rồi tự gộp và xuất lại `output/<MA_MON>.md`.
- **📂 Mở Output:** Mở nhanh thư mục chứa kết quả.
- **⚙️ Cài đặt Gemini API Key:** Dán `GEMINI_API_KEY` và chọn model ngay trên Extension (không cần mở file `.env`).

---

## Cài đặt ban đầu (Chỉ làm 1 lần)

- **Python 3.11+** (khuyến nghị dùng môi trường ảo `.venv`).
- **Gemini API Key** từ Google AI Studio (có thể điền trực tiếp trong mục Cài đặt của Extension hoặc file `.env`).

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

## Cách lọc trùng & gộp tạo thành file `src` (`output/<MA_MON>.md`)

Giả sử bạn tải 10 đề × 30 câu = 300 ảnh rời rạc, trong đó nhiều câu giống nhau nhưng bị đảo thứ tự A/B/C/D. Khi chạy `merge`, tool gom lại qua 4 bước:
1. **Chuẩn hoá chữ:** chuyển về chữ thường, bỏ dấu câu, ký tự ẩn và khoảng trắng thừa.
2. **Bắt trùng bất chấp đảo A/B/C/D:** sắp xếp tập lựa chọn theo bảng chữ cái trước khi so khớp (kèm `rapidfuzz` `token_set_ratio >= 90` để bắt câu gần trùng do lệch 1–2 ký tự OCR).
3. **So sánh đáp án theo nội dung (không theo chữ cái):** ví dụ Đề 1 ghi `B` (*"Rigor"*), Đề 2 đảo `A` (*"Rigor"*) thì tool vẫn hiểu là cùng 1 đáp án và **không báo lỗi**. Nếu 2 đề cho 2 nội dung đáp án khác nhau, tool gắn cờ `⚠️ Đáp án mâu thuẫn giữa các đề`.
4. **Sắp xếp ưu tiên:** đẩy những câu xuất hiện ở nhiều đề nhất lên đầu file `output/<MA_MON>.md` để bạn ưu tiên ôn câu hay ra trước và tìm nhanh bằng `Ctrl+F`.

---

## Tham khảo: Chạy trực tiếp bằng Terminal (CLI)

Nếu muốn chạy tay bằng lệnh, thứ tự chuẩn là:

```powershell
# Bước 1: Đăng nhập (chỉ 1 lần đầu hoặc khi hết hạn phiên)
python main.py login

# Bước 2: Thu thập đề (thử 1 đề trước, sau đó bỏ --limit để lấy hết)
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

*(Lệnh phụ trợ kỹ thuật `python main.py inspect --url <URL>` chỉ dùng khi trang web đổi giao diện cần chụp lại HTML vào `debug/` để bảo trì `site_selectors.py`, không dùng khi ôn tập.)*

---

## Cấu trúc thư mục

```text
QuizSrc/
├── start_bridge.bat     # Nháy đúp để bật server nền cho Extension
├── extension/           # Tiện ích Chrome / Brave (Manifest V3)
│   ├── manifest.json
│   ├── popup.html / popup.css / popup.js
│   ├── content.js       # Nút nổi 🛠️ Quiz Tool trên futhanhlam.tech
│   └── icons/
├── bridge_server.py     # Server cục bộ 127.0.0.1:8765 kết nối Extension ↔ Python
├── main.py              # CLI chính (argparse)
├── config.py            # Đường dẫn, .env, logging, OCR & fuzzy config
├── site_selectors.py    # Selector ổn định cho 3 màn hình futhanhlam.tech (đổi tên từ selectors.py để không trùng thư viện chuẩn Python)
├── scraper.py           # login, scrape (tự động + resume) & inspect
├── ocr.py               # Gemini API OCR theo lô + rate limit + SHA-256 cache
├── merge.py             # Chuẩn hoá, lọc trùng, quy đổi đáp án & gắn cờ ⚠️
├── export.py            # Xuất Markdown tối giản (.md) & chuyển sang HTML học tập (.html)
├── requirements.txt
├── .env.example
├── browser_profile/     # Phiên đăng nhập riêng (bỏ qua trong git)
├── data/                # Ảnh gốc, JSON raw, OCR cache, dữ liệu gộp
└── output/              # File ôn tập cuối cùng
```

## Lưu ý
- Chỉ sử dụng phiên đăng nhập hợp lệ của bạn, không vượt qua cơ chế bảo vệ hay giới hạn truy cập nào của trang web.
- Giữ bí mật file `.env` và thư mục `browser_profile/` (đã thêm vào `.gitignore`).
- Bridge server chỉ lắng nghe trên `127.0.0.1:8765` (máy cá nhân của bạn) và chỉ chạy các hành động được kiểm duyệt sẵn.
