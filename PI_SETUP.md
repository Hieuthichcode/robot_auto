# Raspberry Pi 4 deployment

Ghi nhận triển khai cũ được kiểm tra ngày 23/10/2026 trên Raspberry Pi 4 Model B, Raspberry
Pi OS Bookworm 32-bit (`armhf`), Python 3.11.

## Tự khởi động trên Pi Lite / Debian 13 64-bit

Pi mới dùng `/home/pi/robot_auto`, Python 3.13 và virtualenv `.venv` tạo bằng
`python3 -m venv --system-site-packages .venv`. Các gói OpenCV, NumPy, Pillow,
pigpio Python và RPi.GPIO lấy từ apt; các gói web/AI nằm trong
`requirements-pi-trixie.txt`. Không cài `requirements.txt` chung vào Python
3.13 vì gói `tflite-runtime` trong đó chưa có wheel phù hợp.

Sau khi cài thư viện Python và binary `/usr/local/bin/pigpiod`, cài hai unit:

```bash
cd /home/pi/robot_auto
sudo install -m 644 deploy/pigpiod.service /etc/systemd/system/pigpiod.service
sudo install -m 644 deploy/cothu-robot.service /etc/systemd/system/cothu-robot.service
sudo systemctl daemon-reload
sudo systemctl enable --now pigpiod.service cothu-robot.service
```

`cothu-robot.service` chạy bằng user `pi`, dùng Python trong `.venv` và gọi
`run_service.py` để nạp ứng dụng `app.py`, khởi động reader Lidar và Waitress
ở cổng 80. Không cần đăng nhập SSH, kích hoạt venv hoặc mở terminal lúc bật
nguồn. Systemd khởi động lại tiến trình nếu tiến trình thoát; điều này không
phải cơ chế phát hiện mọi trường hợp ứng dụng bị treo. Pigpiod chạy foreground
dưới systemd và chỉ nhận kết nối cục bộ.

Mẫu service giữ `ROBOT_ARM_ENABLED=0` cho lần lắp đặt đầu tiên. Cổng controller
trong `deploy/settings_pi.json` vẫn bị vô hiệu hóa; chọn đúng cổng sau khi
kiểm tra board. Web tự chạy không đồng nghĩa robot tự chạy hành trình.

Kiểm tra và xem log:

```bash
systemctl is-enabled cothu-robot.service pigpiod.service
systemctl is-active cothu-robot.service pigpiod.service
journalctl -u cothu-robot.service -n 60 --no-pager
sudo systemctl restart cothu-robot.service
```

Truy cập `http://<IP-cua-Pi>/`. Nếu tải code vào đường dẫn khác, phải sửa cả
`WorkingDirectory` và `ExecStart` của service theo đúng đường dẫn đó.

Đã kiểm tra trên Pi 4 / Debian 13 / Python 3.13.5 ngày 07/12/2026: hai dịch vụ
đều `enabled` và `active`; model nạp thành công. Sau reboot, web tự trả HTTP
200 trước khi đăng nhập SSH; dịch vụ không có lần restart lỗi (`NRestarts=0`).
IP sau reboot là `192.168.8.101`, tên `control.local` phân giải đúng. IP do DHCP
cấp có thể thay đổi. Chưa kiểm tra camera/board serial vì chưa có thiết bị USB
tương ứng được nhận trong lần triển khai này.

## Vị trí và truy cập

Repository hiện tại: `https://github.com/Hieuthichcode/robot_auto`.
Nội dung `GPS_RASPI` nằm ngay ở thư mục gốc repository. Bản xuất bản này
không chứa Google Maps API key. Có thể lưu key trong file cấu hình riêng:

1. Sao chép `config.local.example.json` thành `config.local.json` cùng thư mục
   với `config.py` và `app.py`.
2. Điền key vào trường `GOOGLE_MAPS_API_KEY`, giữ nguyên định dạng JSON.
3. Khởi động lại ứng dụng hoặc service.

`config.py` tự đọc file này theo vị trí mã nguồn, không phụ thuộc thư mục chạy.
`config.local.json` được Git bỏ qua; cần chuyển riêng file này từ PC sang Pi
hoặc điền key trên Pi. Không dùng `git add -f` để đưa file này vào repository.
Camera, Lidar và các trang điều khiển không cần key bản đồ.

Biến môi trường `GOOGLE_MAPS_API_KEY` vẫn được hỗ trợ và được ưu tiên hơn file
cấu hình (kể cả khi biến được đặt thành chuỗi rỗng).

Trên Pi dùng service, thêm biến này bằng `sudo systemctl edit cothu-robot.service`:

```ini
[Service]
Environment="GOOGLE_MAPS_API_KEY=<key-cua-ban>"
```

Sau khi lưu, restart service. Không commit key hoặc file chứa key vào Git.
Nếu chạy trực tiếp từ terminal, đặt biến môi trường trong terminal đó trước
khi chạy `python app.py` hoặc `python run_service.py`.

- Mã nguồn: `/home/pi/Desktop/Automatic-seed-planting-robot`
- Môi trường Python: `.venv` (được tạo với `--system-site-packages`)
- Web: `http://control.local/` hoặc `http://192.168.1.77/`
- Service: `cothu-robot.service`

```bash
sudo systemctl status cothu-robot.service
sudo systemctl restart cothu-robot.service
journalctl -u cothu-robot.service -f
```

Service được bật bằng `systemctl enable`, chạy qua Waitress và tự khởi động lại
nếu tiến trình Python bị lỗi. File mẫu nằm tại `deploy/cothu-robot.service`.

## Thiết bị và cấu hình camera mới

- GPS/MPU ESP32-C3: `/dev/robot-gps-imu`.
- Camera USB Ugreen 1080p: service mẫu dùng `/dev/video0`; chọn lại node theo
  kết quả kiểm tra trên Pi bên dưới.
- LIDAR LDS02RR qua ESP32-C3: `/dev/robot-lidar`.
- Controller CH340 có symlink chẩn đoán `/dev/robot-controller`, nhưng service
  đang trỏ `CONTROL_PORT` đến `/dev/robot-controller-disabled`. Thiết bị có dấu
  hiệu lặp reset do brownout/watchdog và ghi serial bị timeout; không để service
  liên tục mở lại cổng hoặc mở khóa chuyển động trước khi xử lý nguồn/firmware.

## Đồng bộ firmware và giao thức (07/12/2026)

| Đường truyền | Firmware / dữ liệu | Tốc độ và timeout |
|---|---|---|
| GPS/IMU ESP32-C3 → Pi | `CODE/GPS_MPU/GPS_MPU.ino`, CSV 20 trường | USB 115200; 20 Hz; IMU quá 0,5 s hủy AUTO |
| NEO-6M → ESP32-C3 | NMEA; MCU RX5 nối GPS TX, MCU TX6 nối GPS RX | UART 9600; tuổi GPS tối đa 2500 ms |
| MPU → ESP32-C3 | I2C SDA8/SCL9, địa chỉ 0x68 | 400 kHz; cập nhật IMU 200 Hz |
| Lidar ESP32-C3 → Pi | `distance_mm angle_deg quality`, kết thúc newline | USB 115200; không có điểm hợp lệ quá 0,6 s khóa chuyển động có giám sát |
| Pi → controller ESP32 | COBS + CRC16, packet v2, 20 byte sau giải mã | USB UART 115200; 25 Hz; timeout 200 ms |
| Controller → Nano | `P1,SEED,SPEED,TRIG,CRC`, checksum XOR | UART 57600; mỗi 20 ms; timeout Nano 300 ms |

Lidar giữ nguyên dây: **MCU RX GPIO3 nối TX của Lidar, MCU TX GPIO2 nối RX
của Lidar, PWM GPIO4**. UART cảm biến dùng baud do thư viện LDS chọn cho LDS02RR,
khác vai trò với cổng USB xuất dữ liệu cho Pi. EN không dùng có giá trị `-1`
và callback bỏ qua chân này; bộ đệm nhận UART được đặt 1024 byte.

`CODE/Code_mpu_không_dùng/` chứa firmware MPU/GY87 riêng cũ, xuất 14 trường và
không có GPS. Không dùng bản đó thay cho `GPS_MPU` trong hệ thống hiện tại.
Yaw của `GPS_MPU` tích phân gyro 6DOF, có thể trôi theo thời gian; kiểm thử
giao thức không thay thế hiệu chuẩn và kiểm tra góc quay thực tế.

Hai board cảm biến đang dùng cổng USB tích hợp của ESP32-C3. Khi biên dịch/nạp,
chọn **ESP32C3 Dev Module → USB CDC On Boot: Enabled**. FQBN kiểm tra:

```text
GPS_MPU / Lidar: esp32:esp32:esp32c3:CDCOnBoot=cdc
Controller:     esp32:esp32:esp32
Nano:           arduino:avr:nano:cpu=atmega328
```

Bootloader Nano thực tế có thể là Old Bootloader; lựa chọn này cần khớp board
khi nạp. Các lệnh kiểm tra trong lần rà soát chỉ biên dịch, chưa nạp thiết bị.

Pi ghép dòng serial bị chia bởi timeout và chỉ đọc khi nhận đủ newline; dòng
quá dài hoặc không phải ASCII bị loại. GPS có tuổi quá 2500 ms không còn được
coi là fix hợp lệ; luồng cảm biến ngừng cập nhật cũng làm `gps_valid=false`.
IMU mất quá 0,5 s hủy AUTO cả lúc đi thẳng, quay, pause hoặc chờ Lidar; sender
khóa lệnh AUTO độc lập. Khi dữ liệu trở lại phải bắt đầu hành trình mới.

AUTO dùng giá trị `TIME_PER_METER_SEC` đang cấu hình tại lúc bắt đầu, và từ
chối bắt đầu nếu controller chưa phát trạng thái hỗ trợ v2 hoặc trạng thái
đã cũ. Nút kích vẫn đi **Pi → controller → Nano A2**; **EN/STEP/DIR vẫn trên
Pi BCM23/24/25**. Firmware Nano mới phải được nạp trước controller mới,
sau đó cập nhật Pi như hướng dẫn ở cuối tài liệu.

Kết quả rà soát trên máy phát triển ngày 07/12/2026:

- 88 test Python và 4 subtests đạt, gồm mất IMU khi đang đi/pause/chờ Lidar,
  ghép dòng serial, tuổi GPS, điều kiện firmware v2 và cấu hình thời gian AUTO.
- 3 chương trình test C++ đạt: mecanum, packet Pi–ESP32 và đầu ra Nano.
- Biên dịch thành công GPS_MPU, Lidar, controller, Nano và MPU riêng cũ.
  Còn cảnh báo thư viện TinyGPSPlus về fallthrough và biến không dùng trong
  firmware MPU cũ; không có lỗi biên dịch.
- Chưa nạp firmware hoặc đo tín hiệu trên phần cứng. Cấu hình cổng controller
  bị vô hiệu hóa trong `deploy/settings_pi.json` vẫn được giữ nguyên.

## An toàn cơ khí

Ghi nhận triển khai cũ và file service mẫu đều đặt `ROBOT_ARM_ENABLED=0`.
Khi bằng `1`, lúc Python khởi động,
code cánh tay có thể đưa bốn servo về 90 độ. Khi bằng `0`, API cánh tay chạy
mô phỏng và không phát xung GPIO. Cần đối chiếu biến này với file service thực
tế trên Pi trước khi cập nhật.

Chỉ sau khi đã kiểm tra cơ khí, nguồn và vùng chuyển động, đổi biến này thành
`1` trong `/etc/systemd/system/cothu-robot.service`, rồi chạy:

```bash
sudo systemctl daemon-reload
sudo systemctl restart cothu-robot.service
```

AUTO đã được triển khai ở phía Python và firmware ESP32 với ba lệnh rời rạc:
đi thẳng, quay trái tại chỗ và quay phải tại chỗ. Route chỉ được nhận khi
controller đã kết nối/nhận diện firmware v2, IMU còn tươi và LIDAR hợp lệ/không có vật cản;
mất dữ liệu, timeout hoặc đổi pha đều đưa lệnh về STOP.

Trên Pi hiện tại, AUTO vẫn **không thể phát chuyển động thật** vì service cố ý
trỏ `CONTROL_PORT` đến `/dev/robot-controller-disabled` trong khi controller
CH340/ESP32 còn lặp brownout/watchdog. Đây là khóa an toàn phần cứng, không phải
lỗi của route AUTO. Chỉ trả controller về `/dev/robot-controller` sau khi sửa
nguồn/firmware và kiểm thử với bánh được kê.

## Kết quả kiểm tra cũ ngày 23/10/2026 (chưa áp dụng cho Ugreen)

- 40 bài test Python trên Pi (kèm 4 subtests): đạt.
- Web/API và mDNS: đạt.
- Toàn bộ nút trên giao diện chính có trạng thái hover/active đồng nhất; nút
  disabled giảm opacity và không đổi màu khi rê chuột.
- GPS/MPU: serial 115200 hoạt động; khi ở trong nhà GPS có thể chưa có fix và
  web dùng tọa độ mặc định.
- LIDAR: tự kết nối sau boot, dữ liệu tươi và API vật cản hoạt động.
- Camera RGB: khoảng 27 FPS khi không bật nhận diện.
- Stream khi bật nhận diện vẫn liên tục, nhưng một lần suy luận model 640x640
  mất khoảng 3,5 giây trên Pi hiện tại; kết quả nhận diện vì vậy không phải
  thời gian thực.
- Cơ chế `Restart=always`: đã thử kill tiến trình và service tự phục hồi.
- Đã reboot với cấu hình cuối; các symlink thiết bị và service tự khởi động.
- Nhiệt độ khi kiểm tra khoảng 43–47°C, không bị throttling.

## Giới hạn còn lại

Chưa kiểm thử camera Ugreen trực tiếp trên Pi. Cần xác nhận video node, chế độ
ảnh hỗ trợ và FPS thực tế bằng quy trình dưới đây.

LIDAR đã kết nối và cho dữ liệu tươi. Controller và chuyển động servo phải được
kiểm tra lại sau khi xử lý nguồn/firmware của controller.

Vì web điều khiển đang phục vụ trong mạng LAN và cấu hình đăng nhập còn đơn
giản, không mở cổng 80 trực tiếp ra Internet. Nên đổi mật khẩu tài khoản Pi và
dùng SSH key.

## Chuyển sang camera USB Ugreen 1080p

Code mới dùng OpenCV, đã gỡ SDK, trang và API camera chiều sâu. Không cần cài
SDK camera riêng. Các số đo FPS ở phần ghi nhận cũ không phải kết quả Ugreen.

1. Cắm Ugreen vào Pi, xác định video node và chế độ ảnh:

   ```bash
   sudo apt install v4l-utils
   v4l2-ctl --list-devices
   ls -l /dev/v4l/by-id/
   v4l2-ctl -d /dev/video0 --list-formats-ext
   ```

   Thay `/dev/video0` bằng node capture tìm được nếu khác. Ưu tiên đường dẫn
   `/dev/v4l/by-id/...-video-index0` thực tế để tránh đổi số node sau reboot.
   Không dùng đường dẫn camera cũ `/dev/robot-camera-color`.

2. Sửa **các dòng camera** trong service đang cài
   `/etc/systemd/system/cothu-robot.service` (giữ cấu hình robot hiện tại):

   ```ini
   Environment=ROBOT_CAMERA_DEVICE=/dev/video0
   Environment=ROBOT_CAMERA_WIDTH=1920
   Environment=ROBOT_CAMERA_HEIGHT=1080
   Environment=ROBOT_CAMERA_FPS=30
   Environment=ROBOT_CAMERA_FOURCC=MJPG
   ```

   Đây là chế độ yêu cầu, chưa xác nhận trên model Ugreen cụ thể. Nếu danh sách
   của `v4l2-ctl` không có chế độ này, chọn bộ kích thước/FPS/FourCC hỗ trợ.
   User service cần quyền nhóm `video` (service mẫu đã khai báo).

3. Sau khi chép code mới lên Pi, áp dụng cấu hình:

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl restart cothu-robot.service
   journalctl -u cothu-robot.service -f
   ```

4. Mở trang Detection, bật **Xem camera**, rồi bật nhận diện. Log `[Camera]`
   hiển thị kích thước frame và FPS driver báo. Thử tắt/bật lại camera.
   FPS capture và tốc độ inference là hai thông số khác nhau.

5. Muốn chạy `python test.py` hoặc `python detect.py`, dừng service trước để
   giải phóng camera. Các công cụ dùng cùng biến môi trường nhưng không tự đọc
   `Environment=` của systemd; cần `export ROBOT_CAMERA_DEVICE=...` trong shell
   nếu không dùng camera mặc định `0`.

Nếu Pi chậm khi truyền 1080p, có thể yêu cầu 1280×720 hoặc 640×480 với chế độ
camera hỗ trợ. Model vẫn tự nhận kích thước tensor như trước.

## Trang quản trị động cơ step TMC2208

Trên trang chính, chọn **Đăng nhập quản trị** hoặc **Cấu hình** tại `/config/login`,
nhập mật khẩu hiện có `0123`, không cần tài khoản riêng. Sau đăng nhập mới xuất
hiện nút **Động cơ step** trên trang chính; trang Config cũng có nút dẫn đến
`/stepper`. Trang và API step đều kiểm tra session đăng nhập cấu hình hiện có;
lệnh POST còn kiểm tra CSRF token và mã trang điều khiển.

Trang có hai nút **Tiến / Lùi**: nhấn giữ bằng chuột, cảm ứng hoặc phím
Space/Enter để chạy, nhả để dừng. Có thêm nút **Dừng động cơ** và **Đăng xuất**.
Đóng tab, chuyển ứng dụng hoặc ẩn trang sẽ gửi lệnh dừng; mất heartbeat khoảng
0,6 giây sẽ tự dừng. Lệnh đến sai thứ tự bị bỏ qua; heartbeat trễ không tự khởi
động lại sau timeout. Chỉ một trang được điều khiển động cơ tại một thời điểm.

### Đấu dây trên Raspberry Pi 4

Các số BCM được cấu hình ở cuối `config.py`, khác số chân vật lý trên header:

| Tín hiệu TMC2208 | GPIO BCM | Chân vật lý Pi |
|---|---:|---:|
| EN / ENN (LOW để bật) | 23 | 16 |
| STEP | 24 | 18 |
| DIR | 25 | 22 |
| GND logic | GND | 20 |

Ba GPIO nằm gần nhau và không trùng BCM17/18/27/22 của servo. Nối chung mass
logic. Nếu module cho phép, dùng VCC_IO 3,3V để khớp GPIO Pi; nguồn động cơ
VM dùng nguồn phù hợp với motor/module, không lấy từ GPIO. Đặt điện trở kéo lên
EN về VCC_IO (ví dụ 10 kΩ) để driver không tự bật khi Pi boot hoặc GPIO còn là
input. Đối chiếu sơ đồ breakout thực tế trước khi nối nguồn; không nhầm VCC_IO,
VM và chân 5VOUT.

Với **TMC2208 standalone**, MS1=GND và MS2=GND chọn 1/8. Code chỉ điều khiển
EN/STEP/DIR, không ghi UART hay tự đặt microstep; jumper/OTP/UART trên board có
thể ảnh hưởng cấu hình thực tế. Nếu motor 1,8° (200 full steps/vòng), một vòng
cần 1600 xung STEP ở 1/8. `STEPPER_PULSE_HZ=400` là tần số trong mỗi burst,
tương đương danh định 15 vòng/phút với motor đó; tốc độ trung bình thấp hơn
do khoảng nghỉ giữa burst. Đây là điều khiển jog thủ công, không có đo vị trí,
giới hạn hành trình hay tăng/giảm tốc. Khi dừng, EN lên HIGH và motor mất lực giữ.

Nguồn thông số: [datasheet TMC2208, mục 3.4](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2202_TMC2208_TMC2224_datasheet_rev1.13.pdf),
[tài liệu GPIO Raspberry Pi](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html).

### Backend và kiểm tra

Module `stepper_control.py` dùng `pigpio`/`pigpiod`, không giả lập thành công khi
thiếu GPIO. Bản service đã có phụ thuộc `pigpiod.service`; kiểm tra daemon trước
khi thử. Không GPIO nào được kích khi chỉ mở trang hoặc đăng nhập.

```bash
sudo systemctl status pigpiod
sudo systemctl restart cothu-robot.service
journalctl -u cothu-robot.service -f
```

Các xung được gửi bằng waveform hữu hạn khoảng 100 ms và kết thúc với STEP=LOW,
EN=HIGH, thay vì PWM lặp vô hạn. Nếu tiến trình Python bị dừng đột ngột, waveform
đang chạy vẫn có điểm kết thúc. Cơ chế này dành cho jog tốc độ thấp; ngắt EN giữa
burst có thể tạo khoảng nghỉ nhỏ. Module sở hữu kênh waveform chung của pigpio,
không chạy ứng dụng khác phát `wave_*`/`hardware_PWM` cùng lúc. Servo hiện tại
dùng `set_servo_pulsewidth` riêng. Xem [API pigpio](https://abyz.me.uk/rpi/pigpio/python.html#wave_send_once).

Đã có test giả lập backend và Flask để kiểm tra quyền truy cập, lệnh cũ,
timeout, đổi chiều, đăng xuất và waveform hữu hạn. Chưa thử motor thật trên Pi.

### Nút kích 5V — Nano A2, nhấn giữ bật và thả tắt

**EN/STEP/DIR của TMC2208 vẫn xuất trên Pi BCM23/24/25.** Chỉ nút kích chuyển
sang **Web → Pi → ESP32 controller → Nano A2**. BCM16/chân 36 của Pi không còn
được ứng dụng dùng để kích. Đăng nhập vẫn dùng mật khẩu cấu hình `0123`.

Đấu Nano A2 đến đầu vào kích tương thích logic 5V, nối GND theo mạch nhận.
Nano classic 5V đưa A2 lên HIGH khi nhấn giữ, LOW khi thả. Không cấp tải trực
tiếp từ chân A2; tải cần driver/relay phù hợp. Đặt điện trở kéo xuống A2
(ví dụ 10 kΩ) nếu mạch nhận cần trạng thái tắt xác định trong lúc Nano reset.
`WEB_TRIGGER_PIN` và `WEB_TRIGGER_ACTIVE_HIGH` nằm trong `CODE/nano/nano.ino`.
A0 vẫn là bơm, A1 vẫn là relay gieo, A3 vẫn là Hall.

Giữ đường UART cũ: ESP32 GPIO17 TX → Nano D11 RX, chung GND, 57600 baud.
Không cần nối dây UART chiều Nano D12 → ESP32 GPIO16 cho chức năng này.
Chưa có phản hồi xác nhận từ Nano; giao diện hiển thị **lệnh đang gửi**,
không khẳng định điện áp thực tế hay thiết bị ngoài đã hoạt động.

Cơ chế dừng:

- Thả nút, Dừng trên trang step, đăng xuất hoặc rời trang: xóa lệnh kích;
  sender Pi gửi OFF ở heartbeat kế tiếp (25 Hz), ESP32 chuyển xuống Nano
  ở chu kỳ kế tiếp (20 ms), cộng thời gian truyền và xử lý.
- Mất heartbeat trình duyệt khoảng 0,6 giây: Pi xóa lệnh.
- Luồng giữ nút trên Pi ngừng gia hạn: lease kích trong `ControlLink` hết sau
  0,2 giây; sender không tiếp tục gửi ON cũ.
- Pi ngừng gửi packet hợp lệ quá 200 ms: ESP32 vẫn gửi bơm/gieo nhưng đặt
  `TRIG=0`, vì thế các packet bơm/gieo không giữ A2 bật khi mất Pi.
- Nano ngừng nhận packet hợp lệ quá 300 ms: tắt A2, bơm và motor gieo.
- Reconnect serial xóa lease; cần nhả rồi nhấn lại. Không tự khôi phục lệnh ON.

Đây là chức năng kích riêng, không phụ thuộc Hall, SEED, Lidar hoặc công tắc
chế độ xe trên FS-i6. Chế độ STOP khởi động của packet Pi luôn giữ kích OFF.
Không dùng các interlock chuyển động của xe làm bằng chứng xác nhận trạng thái
đầu ra kích. Nếu cần khóa kích theo chế độ xe, phải bổ sung quy tắc riêng.

### Cập nhật đồng bộ Pi, ESP32 và Nano

Packet Pi–ESP32 nâng lên **v2**, vẫn dài 20 byte; byte 7 (trước là reserved)
chứa `trigger_active=0/1`, được bao phủ bởi CRC16. Firmware ESP32 mới đọc được
v1 cũ với trigger OFF. Firmware ESP32 cũ sẽ từ chối packet v2.
ESP32–Nano thêm trường `TRIG=0/1`, được bao phủ bởi checksum XOR:

```text
P1=0,SEED=0,SPEED=0,TRIG=1,CRC=<HH>
```

Nano mới nhận được format cũ (không TRIG) và luôn tắt A2 trong trường hợp đó.
Nano cũ sẽ từ chối format mới. Vì vậy, dừng vận hành rồi cập nhật theo thứ tự:

1. Nạp `CODE/nano/nano.ino` mới lên Nano trước.
2. Nạp `CODE/esp32_controller/esp32_controller.ino` mới lên ESP32 chính.
3. Chép code `GPS_RASPI` mới lên Pi, kiểm tra `CONTROL_PORT` đúng cổng ESP32
   trên máy đó rồi restart service. Không thay cấu hình cổng trên Pi bằng
   `COM48` của bản phát triển Windows.
4. Đợi log ESP32 có `aux_proto=2`; đăng nhập, nhấn/thả nút kích, đo A2 và thử
   rút kết nối từng chặng để xác nhận OFF. Đồng thời kiểm tra bơm/gieo cũ.

Pi từ chối bật kích nếu chưa nhận diện firmware ESP32 hỗ trợ, chưa hết các
frame STOP khởi động hoặc mất bản tin trạng thái. Firmware đã được biên dịch
và logic được kiểm thử trên máy phát triển; chưa nạp hoặc thử điện áp trên
phần cứng thật trong phiên này.
