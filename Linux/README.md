# 手机虚拟摄像头 / 麦克风 + ESP32 串口联动实验

手机当电脑的前置摄像头和麦克风，电脑跑 Python 做人脸检测 + 语音指令识别，结果通过 **USB 串口**发给 ESP32 执行动作（点亮 LED、串口回显）。**不使用 TCP / WiFi Socket**。

## 1. 架构与数据流

```
手机 (DroidCam / Iriun / iVCam)
  ├─ 虚拟摄像头 ──> OpenCV 读帧 ──┬─> 人脸检测 ──> FACE / FACE_LOST ──────────┐
  │                               ├─> 手势识别（MediaPipe Hands）── pinch/fist ─┤
  │                               └─> 身份校验（YuNet + SFace）── 机主门控 ─────┤
  └─ 麦克风 ──> iVCam 虚拟麦克风（或 VB-CABLE）──> 后台语音线程 ──> 关键词匹配 ──（需机主）──┤
                                                                                │
                                                              pyserial 按行发送 (USB)
                                                                                v
                                        ESP32 @115200：LED_ON / LED_OFF / BLINK / BEEP / ALARM / MUTE / FACE ...
                                                                                │
                                              串口回执 ACK/STATE/ERR；驱动 LED/RGB 红灯与有源蜂鸣器
```

> 进阶功能：只有画面中识别到**已录入的机主**时，语音指令与手势指令才会下发给 ESP32；否则日志打印 `[拒绝]`，指令被忽略。

> 蜂鸣器联动：白名单成员认证通过 → `BEEP`（短响 1 声）；离开/锁定 → `BEEP:2`；陌生人持续出现 ≥ 1 秒 → `ALARM`（蜂鸣器间歇报警，同时板载 RGB 红灯同步闪烁）；机主握拳/语音“静音”/退出程序 → `MUTE` 停止并恢复 LED 原状态。

> 手机热点必须是 **2.4GHz**：ESP32 只支持 2.4GHz（本实验里 ESP32 走 USB 串口，热点只为手机 App 与电脑同网段服务；Iriun/DroidCam 的 WiFi 模式需要电脑与手机在同一局域网）。

## 2. 目录结构

```
d:\Linux
├─ README.md                              本部署说明
├─ pc_app\                                电脑端
│  ├─ main.py                             主程序（顶部集中配置 + 主循环 + 身份门控）
│  ├─ face_engine.py                      人脸检测后端（face_recognition / mediapipe 可切换）
│  ├─ gesture_engine.py                   手势控制（MediaPipe Hands，捏合 / 握拳）
│  ├─ face_auth.py                        人脸身份校验（OpenCV YuNet + SFace，支持多人白名单）
│  ├─ enroll_face.py                      白名单人脸录入/管理（--name 录入，--list 查看，--delete 移除）
│  ├─ voice_worker.py                     语音识别后台线程
│  ├─ serial_link.py                      串口封装（按行发送 + 回执打印 + PING 握手）
│  ├─ device_probe.py                     摄像头 / 麦克风 / 串口枚举
│  └─ requirements.txt                    依赖清单
└─ esp32\esp32_serial_controller\
   └─ esp32_serial_controller.ino         ESP32 固件
```

## 3. 准备工作（按顺序做）

1. **手机热点**：2.4GHz 频段、密码已知；手机和电脑连同一个热点。
2. **虚拟摄像头**：本机实测使用 **iVCam**（电脑端 7.4.2 + 手机 App，需连同一 Wi-Fi）：电脑端打开 `e2eSoft iVCam` 客户端并保持运行，手机 App 扫描客户端二维码或选择电脑连接，连接成功后电脑会出现 `e2eSoft iVCam` 虚拟摄像头（本机索引 2，画面带 `iVCam` 水印）。DroidCam / Iriun Webcam 可作备选，安装时如果 Windows 弹出“是否允许安装设备软件/驱动”，必须点**允许/安装**，否则 `cv2.VideoCapture` 看不到该摄像头。
3. **虚拟麦克风（关键）**：
   - **iVCam（本机实测方案）**：电脑端会同时注册 `麦克风 (e2eSoft iVCam)`（本机索引 1），手机连上后可直接收音，无需 VB-CABLE；重跑 `python device_probe.py` 确认实际索引后填入 `MIC_INDEX`。
   - **DroidCam / Iriun（备选）**：手机 App 的声音通常**不会**自动变成一个电脑可录音的输入设备，最稳的做法是 **VB-CABLE**：
     1. 安装 VB-CABLE 驱动并重启；
     2. Windows「设置 → 系统 → 声音 → 输入」里能看到 `CABLE Output`；
     3. 用手机 App 把音频播放到电脑（DroidCam 客户端勾选音频/USB 音频），再把电脑的**播放**默认设备设为 `CABLE Input`（或者用 App 自带虚拟声卡，如 DroidCam 的 `DroidCam Virtual Audio`）；
     4. 最后把 Python 的麦克风索引指向 `CABLE Output`（或 `DroidCam Virtual Audio`），而不是笔记本内置麦克风。
4. **ESP32**：装 Arduino IDE 的 ESP32 开发板支持，USB 数据线（不是只能充电的线）连接电脑；若设备管理器出现未知设备，安装 **CP210x** 或 **CH340** 驱动。

## 4. 电脑端依赖安装

建议 Python 3.10 / 3.11（64 位）虚拟环境：

```powershell
cd d:\Linux\pc_app
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -U pip
python -m pip install -r requirements.txt
```

`requirements.txt` 默认装 `mediapipe==0.10.21`（纯 wheel，Windows 上不需要编译器）。

### 4.1 想用优先方案 face_recognition（依赖 dlib）

```powershell
python -m pip install cmake
python -m pip install dlib            # 需要 VS Build Tools C++ 编译环境
python -m pip install face_recognition
```

**dlib 编译失败的替代路径（按推荐顺序）**：

| 方案 | 做法 |
| --- | --- |
| A. 用 mediapipe 后端 | 不用装 dlib，`main.py` 里保持 `FACE_BACKEND = "auto"` 或改成 `"mediapipe"` |
| B. 装预编译 wheel | 从第三方 dlib wheel 源下载与 Python 版本/架构匹配的 `.whl`，`pip install 文件名.whl` 后再装 `face_recognition` |
| C. 补编译环境 | 安装 Visual Studio Build Tools（勾选「使用 C++ 的桌面开发」）→ 重开终端 → 再 `pip install dlib` |
| D. 降 Python 版本 | 换到对 dlib wheel 支持最好的 Python 3.10/3.11 |

`FACE_BACKEND` 的取值行为：

- `"auto"`：先试 `face_recognition`，导入失败自动回落 `mediapipe`，并把失败原因打印出来；
- `"face_recognition"` / `"mediapipe"`：强制指定，装不上就报错退出。

`face_recognition` 后端还支持可选的**身份识别**：把 `姓名.jpg` 放进 `pc_app\known_faces\`，画面框上会显示姓名（不建这个目录也能跑，只是框上显示 `face`）。

## 5. 确认设备索引与 COM 口

```powershell
cd d:\Linux\pc_app
python device_probe.py --snapshot
```

输出示例（本机手机 iVCam 已连接时实测）：

```
== 摄像头扫描（索引 0..5，后端=dshow）==
  [0] 可用  640x480             <- 笔记本内置摄像头
  [2] 可用  640x480             <- iVCam 手机画面（带 iVCam 水印）
  [3] 可用  640x480             <- DroidCam 占位画面
== 麦克风扫描（speech_recognition 索引）==
  [1] 麦克风 (e2eSoft iVCam)    <- 手机麦克风
  [3] 麦克风阵列 (Intel 智音)   <- 笔记本内置麦克风
== 串口扫描 ==
  COM4     USB 串行设备 (COM4)  hwid=USB VID:PID=303A:1001 ...
```

- 摄像头索引不确定时用 `--snapshot`，会保存 `probe_snapshots\camera_N.jpg`，打开图片一眼就能认出面。
- 串口也可以用「设备管理器 → 端口(COM 和 LPT)」或 Arduino IDE「工具 → 端口」确认。
- **不要照抄示例值**：索引/COM 口随插拔顺序变化，每次现场都要确认。

## 6. 配置与运行

### 6.1 烧录 ESP32

1. Arduino IDE 打开 [esp32_serial_controller.ino](file:///d:/Linux/esp32/esp32_serial_controller/esp32_serial_controller.ino)；
2. 开发板选 `ESP32S3 Dev Module`（本机实测芯片为 ESP32-S3，选 `ESP32 Dev Module` 会烧录失败），端口选上一步确认的 COM 口，上传；
3. 打开串口监视器，波特率 **115200**，看到 `ESP32 serial controller ready` 即正常。

固件同时驱动外接 LED（GPIO2 输出）和板载 WS2812 RGB 灯珠（ESP32-S3-N16R8 为 GPIO48，用 core 自带的 `neopixelWrite()`，`LED_ON` 时亮绿光），无需外接 LED 与电阻即可演示。`ALARM` 报警时板载 RGB 红灯与蜂鸣器同步闪烁，`MUTE` 或新的 `BEEP` 结束后恢复原 LED 状态。
外接有源蜂鸣器模块接 GPIO4（实物 HW-508 V0.2.0 为高电平触发：`-`→GND、`+`→3V3、`S`→GPIO4），无需外接 LED 也能听到提示音。
引脚、配色或触发电平不同时改固件顶部常量：

```cpp
static const uint8_t LED_PIN = 2;           // 外接 LED 引脚（可选）
static const bool LED_ACTIVE_LOW = false;   // 低电平点亮改为 true
static const bool RGB_LED_ENABLED = true;   // 板载 WS2812 开关
static const uint8_t RGB_LED_PIN = 48;      // 板载 RGB 引脚（S3 常见 48/38）
static const uint8_t RGB_ON_R = 0, RGB_ON_G = 64, RGB_ON_B = 0;  // 点亮颜色（绿）
static const uint8_t RGB_ALARM_R = 255, RGB_ALARM_G = 0, RGB_ALARM_B = 0;  // 报警颜色（红）
// 有源蜂鸣器（接 GPIO4；当前实物 HW-508 V0.2.0 为高电平触发）
static const bool BUZZER_ENABLED = true;        // 没接蜂鸣器可改 false（仍回执，只是不动引脚）
static const uint8_t BUZZER_PIN = 4;            // 蜂鸣器信号脚
static const bool BUZZER_ACTIVE_LOW = false;    // 高电平触发为 false；低电平触发模块改 true
static const uint16_t BEEP_ON_MS = 80;          // 短响：响 / 间隔各 80ms
static const uint16_t BEEP_OFF_MS = 80;
static const uint16_t ALARM_ON_MS = 250;        // 报警：响 / 停各 250ms
static const uint16_t ALARM_OFF_MS = 250;
```

**ESP32-S3 原生 USB 口烧录**：如果板子通过原生 USB 口（设备管理器显示 `USB 串行设备`，VID:PID=303A:1001）连接，Arduino IDE 上传时 esptool 可能在 `Changing baud rate` 后掉线；把 Upload Speed 降到 115200，或用 `esptool --no-stub` 写入即可：

```powershell
esptool.exe --chip esp32s3 --port COM4 --baud 115200 --no-stub write_flash `
  0x0 esp32_serial_controller.ino.bootloader.bin `
  0x8000 esp32_serial_controller.ino.partitions.bin `
  0xe000 boot_app0.bin `
  0x10000 esp32_serial_controller.ino.bin
```

（后三个 bin 由 `arduino-cli compile --fqbn esp32:esp32:esp32s3:FlashSize=16M,PSRAM=opi,FlashMode=qio,UploadSpeed=115200,CDCOnBoot=cdc --output-dir <输出目录>` 生成；`boot_app0.bin` 在 `%LOCALAPPDATA%\Arduino15\packages\esp32\hardware\esp32\<版本>\tools\partitions\`。）

### 6.2 填写电脑端配置

编辑 [main.py](file:///d:/Linux/pc_app/main.py) 顶部「现场配置区」三个值（其余用默认即可）：

```python
CAMERA_INDEX: int | None = 2     # iVCam 手机虚拟摄像头（笔记本内置摄像头为 0）
MIC_INDEX: int | None = 1        # 麦克风 (e2eSoft iVCam)，来自手机（笔记本麦克风阵列为 3）
SERIAL_PORT: str | None = "COM4" # ESP32 串口
```

留 `None` 时程序会自己扫描：只有一个候选就自动使用并打印提示，有多个则列出候选后退出，不会瞎猜。

进阶功能相关配置也在配置区：`GESTURE_ENABLED`、`GESTURE_ACTIONS`（手势→指令映射）、`GESTURE_STABLE_FRAMES` / `GESTURE_COOLDOWN`（防抖）；`FACE_AUTH_ENABLED`、`FACE_AUTH_THRESHOLD`（相似度阈值，默认 0.40）、`FACE_AUTH_TIMEOUT`（机主离开后 3 秒内仍可控制）、`FACE_AUTH_INTERVAL`（每 N 帧校验一次，默认 3）、`FACE_AUTH_OWNER_DIR`（白名单模板目录，默认 `models/face`，加载其中所有 `owner_*.npy` 与 `owner.npy`）。

蜂鸣器相关配置：`BUZZER_ENABLED`（自动联动开关，False 时不发认证/锁定/陌生人/手势附加/退出静音指令；语音“报警/静音”仍可手动下发）、`BEEP_ON_AUTH`（认证通过短响 1 声）、`BEEP_ON_LOCK`（机主离开/锁定短响 2 声）、`ALARM_ON_STRANGER`（陌生人自动报警）、`STRANGER_ALARM_DELAY`（陌生人持续出现多少秒才报警，默认 1.0）；`GESTURE_EXTRA_COMMANDS` 默认 `{"fist": ("MUTE",)}`，机主握拳关灯的同时停止蜂鸣器。

### 6.3 运行

```powershell
cd d:\Linux\pc_app
.\.venv\Scripts\activate
python main.py
```

临时覆盖配置（不改文件）：

```powershell
python main.py --camera 2 --mic 1 --port COM4 --backend mediapipe   # 手机 iVCam 方案
python main.py --camera 0 --mic 3 --port COM4                       # 改用笔记本内置摄像头/麦克风
python main.py --no-window          # 无预览窗口（Ctrl+C 退出）
python main.py --no-gesture         # 关闭手势控制
python main.py --no-face-auth       # 关闭人脸身份校验（语音/手势不再要求识别到机主）
```

启动后应看到：`ESP32 已响应（PONG）`、预览窗口顶部 `FPS / FACE / AUTH / GESTURE / SERIAL` 状态行。

### 6.4 支持的语音指令（可改 `VOICE_COMMANDS`）

| 说 | 串口指令 | ESP32 动作 |
| --- | --- | --- |
| 开灯 / 打开灯 / 亮灯 / turn on | `LED_ON` | LED 常亮 |
| 关灯 / 关闭灯 / 灭灯 / turn off | `LED_OFF` | LED 熄灭 |
| 闪烁 / 闪一下 / blink | `BLINK` | 闪 3 次 |
| 状态 / status | `STATUS` | 回执 `STATE:LED=..,BEEP=..,UPTIME=..` |
| 报警 / 警报 / 拉响警报 | `ALARM` | 蜂鸣器持续间歇报警 + 板载 RGB 红灯同步闪烁（需机主） |
| 静音 / 停止报警 / 关闭报警 / 取消报警 / 报警停止 | `MUTE` | 立即停止蜂鸣器（需机主） |

人脸事件：出现 → `FACE`（ESP32 闪 1 下），消失 1 秒后 → `FACE_LOST`（仅回执）。

### 6.5 蜂鸣器联动（进阶）

**硬件接线**：有源蜂鸣器模块 `-`→GND、`+`→3V3、`S`→GPIO4（实物 HW-508 V0.2.0 为高电平触发，固件 `BUZZER_ACTIVE_LOW = false`；低电平触发模块改为 `true`）。

| 触发事件 | 串口指令 | ESP32 动作 |
| --- | --- | --- |
| 白名单成员人脸认证通过（从锁定恢复） | `BEEP` | 短响 1 声（响 80ms / 停 80ms） |
| 白名单成员离开画面或超过 3 秒未再识别，自动锁定 | `BEEP:2` | 短响 2 声 |
| 画面出现陌生人（`UNKNOWN`）且持续 ≥ `STRANGER_ALARM_DELAY`（默认 1 秒） | `ALARM` | 每 250ms 响/停交替，同时板载 RGB 红灯同步闪烁，持续报警直到 `MUTE` 或新 `BEEP` |
| 机主做握拳手势 | `LED_OFF` + `MUTE` | 关灯并静音，红灯停止闪烁 |
| 机主说“报警” / “静音” | `ALARM` / `MUTE` | 手动拉响报警（红灯同步闪烁）/ 停止报警并恢复 LED |
| 按 `q` / `Esc` / `Ctrl+C` 退出程序 | `LED_OFF` + `MUTE` | 熄灭 LED 并停止蜂鸣器 |

说明：
- 陌生人报警在同一段连续 `UNKNOWN` 画面中只触发一次；画面无人后再次出现会重新计时并再次触发；报警持续到机主认证通过（`BEEP` 抢占）或静音（`MUTE`）；
- 认证通过的 `BEEP` 会抢占正在进行的 `ALARM`（机主回来时报警自动停止并短响一声）；
- 蜂鸣器指令不改变 LED 常亮逻辑状态；`ALARM` 期间板载 RGB 红灯与蜂鸣器同步闪烁，`MUTE` 或新 `BEEP` 后恢复原 LED 状态；
- 没接蜂鸣器时把电脑端 `BUZZER_ENABLED = False` 即可不发蜂鸣器指令；只改固件 `BUZZER_ENABLED = false` 则仍回执但不动引脚。

**实测结果（2026-12-22，手机 iVCam + 实物蜂鸣器）**：机主认证通过短响 1 声；离开画面 4 秒锁定短响 2 声；陌生人持续约 1 秒触发 `ALARM` 并持续发声，机主回到画面认证 `BEEP` 抢占后停止；说“停止报警” → `MUTE` 立即停止，握拳 → `LED_OFF`+`MUTE`，退出程序补发 `LED_OFF`+`MUTE`，`STATE` 中 `BEEP=0`、`LED=0`。注意 Vosk 小模型对短词“静音”现场偶发误识别，推荐使用“停止报警”；语音/手势静音需机主处于认证状态。

### 6.6 手势控制与人脸身份校验（进阶）

**功能说明**

| 功能 | 实现 | 触发动作 | 说明 |
| --- | --- | --- | --- |
| 手势开灯 | MediaPipe Hands 21 关键点几何判定 | 捏合（拇指+食指指尖相碰、其余三指伸直）→ `LED_ON` | 需机主认证通过；连续 3 帧稳定才触发，同一手势保持不重复，冷却 1 秒 |
| 手势关灯 | 同上 | 握拳（四指全弯）→ `LED_OFF` | 同上 |
| 身份校验 | OpenCV YuNet 检测 + SFace 128 维特征 | 与白名单所有模板比相似度，最高者 ≥ `FACE_AUTH_THRESHOLD`（0.40）判为对应成员 | 每 3 帧校验一次降低耗时；白名单成员离开超过 3 秒自动锁定 |
| 陌生人拒绝 | 白名单门控 | 语音/手势都不下发 ESP32，日志打印 `[拒绝] ...`，画面人脸框红色 `UNKNOWN` | 白名单成员框为绿色 `OWNER [姓名] xx.xx` |

**第一步：放置模型文件（不入库，需手动下载）**

在 `Linux/pc_app/` 下执行（PowerShell）：

```powershell
New-Item -ItemType Directory -Force models\face | Out-Null
curl.exe -L -o models\face\face_detection_yunet_2023mar.onnx `
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
curl.exe -L -o models\face\face_recognition_sface_2021dec.onnx `
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx
```

两个文件大小应分别约 227 KB、37 MB。**注意**：这两个模型是 Git LFS 存储的，不要用 jsDelivr 或 GitHub 网页 raw 地址，否则只会下到 131 字节的 LFS 指针文件。

**第二步：录入白名单人脸（支持多人）**

```powershell
.\.venv\Scripts\activate
python enroll_face.py                    # 默认机主：窗口模式，正对镜头按 SPACE 采集 3 张（q 取消）
python enroll_face.py --auto 3           # 默认机主：自动采集 3 张，保存 models\face\owner.npy
python enroll_face.py --auto 3 --name 张三   # 组员：保存 models\face\owner_张三.npy
python enroll_face.py --auto 3 --name zhangsan  # 组员（英文/拼音标识）
```

- 每个成员各自录一次即可，`main.py` 启动时会自动加载目录下所有 `owner_*.npy` 以及默认机主 `owner.npy`，并打印白名单名单；
- 同一成员重新录入会覆盖其同名模板；要移除某成员可用下面的 `--delete` 命令（也可直接删除对应 `owner_xxx.npy`）；
- 姓名可写中文（日志和文件名正常），但**画面叠加只支持 ASCII**，希望画面上显示名字请用拼音/英文（如 `--name zhangsan`），中文名在画面中显示为 `OWNER 0.62`；
- 模板文件包含人脸特征，`.gitignore` 已忽略 `models/`，不要提交或外传；每台电脑需各自录入。

看到 `[OK] 已保存成员 张三 的 3 组人脸特征到 ...\owner_张三.npy` 即完成；样本间最低相似度会打印出来供参考。

**成员管理（不打开摄像头）**

```powershell
python enroll_face.py --list             # 查看白名单成员、模板文件与样本数
python enroll_face.py --delete 张三      # 移除成员 张三（删除 owner_张三.npy）
python enroll_face.py --delete 默认机主  # 移除默认机主（删除 owner.npy）
```

`--list` 示例输出：

```text
[i] 白名单模板目录: ...\Linux\pc_app\models\face
  1. 默认机主  (owner.npy, 3 个样本)
  2. zhangsan  (owner_zhangsan.npy, 3 个样本)
  3. 张三  (owner_张三.npy, 3 个样本)
[i] 共 3 位成员（...）
```

删除不存在或名字含路径字符的成员会返回退出码 2 并列出当前白名单；重新录入同名成员前若模板已存在，会提示 `将覆盖已有模板`。

**第三步：运行与验证**

```powershell
python main.py
```

1. 正常面对摄像头，约 0.5 秒后日志出现 `[认证] 成员 张三 已通过人脸校验（相似度 x.xx）`（默认机主显示 `[认证] 机主已通过人脸校验`），画面人脸框变绿色 `OWNER [姓名]`；
2. 做捏合手势保持 2 秒 → `[事件] 手势 pinch -> LED_ON` → `[PC -> ESP32] LED_ON` → `ACK:LED_ON`，板载灯亮绿；
3. 张开手 1 秒后握拳 2 秒 → `[事件] 手势 fist -> LED_OFF` → `ACK:LED_OFF`，灯灭；
4. 移开视线/陌生人出现在画面 → 日志 `[认证] 白名单成员离开或超时，控制已锁定`，此后手势和语音都会打印 `[拒绝] 未识别到白名单成员...` 且不下发指令；
5. 未运行 `enroll_face.py`（目录里没有任何 `owner*.npy`）时，启动会提示 `未找到白名单人脸数据，身份校验不生效`，不会阻塞语音/手势演示。

> 阈值调整：相似度阈值默认 `FACE_AUTH_THRESHOLD = 0.40`（SFace 官方建议 0.363），误拒多就调低到 0.36，过于宽松就调到 0.45。

### 6.7 串口协议

| PC → ESP32 | 说明 |
| --- | --- |
| `PING` | 链路自检，回复 `PONG` |
| `LED_ON` / `LED_OFF` | 常亮 / 熄灭 |
| `BLINK [n]` | 闪 n 次（默认 3） |
| `BEEP [n]` | 蜂鸣器短响 n 声（默认 1，范围 1~20，超出自动截断） |
| `ALARM` | 蜂鸣器持续间歇报警，同时板载 RGB 红灯同步闪烁（直到 `MUTE` 或新的 `BEEP`/`ALARM`） |
| `MUTE` | 停止蜂鸣器，取消报警与剩余短响 |
| `FACE` / `FACE_LOST` | 人脸事件 |
| `STATUS` | 回报状态 |
| `ECHO <文本>` | 原样回显（链路自检） |

| ESP32 → PC | 说明 |
| --- | --- |
| `ACK:<指令>[:附加]` | 执行成功 |
| `ERR:<原因>[:指令]` | 无法识别 / 参数非法 |
| `STATE:LED=0\|1,BLINK=<n>,BEEP=0\|1,UPTIME=<秒>` | 状态回报（`BEEP=1` 表示蜂鸣器正在短响或报警中） |

报文为 ASCII、`\n` 结尾，115200 8N1；PC 端会自动去掉 `\r`。

## 7. 常见故障排查

| 现象 | 排查 |
| --- | --- |
| `device_probe.py` 扫不到手机摄像头 | 装驱动时弹窗没点“允许”；App 未连接；被微信/钉钉/浏览器占用；换 `--api msmf` 再试 |
| 摄像头画面显示“正在等待 iVCam 连接...” | 电脑端 `e2eSoft iVCam` 客户端未运行，或手机 App 未连上；打开电脑端客户端，手机与电脑连同一 Wi-Fi，在手机 App 里扫码/选择电脑连接 |
| 摄像头能开但画面全黑 | App 端相机权限未开；手机锁屏；WiFi 模式带宽不足（改用 USB 数据线模式） |
| `无法打开摄像头 N` | 索引填错，重跑 `device_probe.py`；关掉占用摄像头的程序 |
| 麦克风列表里没有手机声音 | iVCam 需手机处于连接状态（本机用 `[1] 麦克风 (e2eSoft iVCam)`）；DroidCam 备选方案需装 VB-CABLE 或勾选音频/USB 音频 |
| 说话没反应、`[语音] 听到:` 从不出现 | `MIC_INDEX` 指向了内置/未连接的虚拟麦克风（手机未连 iVCam 时改用 `--mic 3` 指向本机阵列）；`VOICE_ENERGY_THRESHOLD` 太高（设 `None` 自动）；环境噪声校准期间要安静 |
| `识别服务不可用 (RequestError)` | Google 识别需要联网，检查热点网络/代理；更推荐离线方案：`pip install vosk`，下载 `vosk-model-small-cn-0.22` 解压到 `pc_app\models\vosk-model-small-cn-0.22`（目录内含 `conf\` 即生效，模型目录不入库），`VOICE_ENGINE="auto"` 会自动优先用 Vosk |
| 说话识别出乱词 / 麦克风无声 | 麦克风要按设备原生采样率录音再重采样到 16kHz（`voice_worker.py` 已处理）；本机 Intel 智音麦克风阵列索引为 3，iVCam 虚拟麦克风为索引 1，以 `device_probe.py` 实际输出为准 |
| `face_recognition 不可用` | 见 4.1，直接切 `FACE_BACKEND="mediapipe"` |
| `mediapipe` 报 `solutions` 不存在 | 版本不匹配，`python -m pip install "mediapipe==0.10.21"` |
| `打开串口 COMx 失败: Access is denied` | Arduino 串口监视器/其他程序占着串口，先关掉 |
| 串口打开但一直 `未收到 PONG` | 固件没烧录；波特率不是 115200；选到了别的串口设备（蓝牙/虚拟串口） |
| ESP32 收到指令无动作 | 外接 LED 不在 GPIO2 / 低电平点亮，改固件 `LED_PIN` / `LED_ACTIVE_LOW`；板载 WS2812 灯不亮则改 `RGB_LED_PIN` 或确认 `RGB_LED_ENABLED` |
| 蜂鸣器完全不响 | 确认接线按模块丝印 `-`→GND、`+`→3V3、`S`→GPIO4；本机 HW-508 V0.2.0 为高电平触发，保持 `BUZZER_ACTIVE_LOW = false`（低电平触发模块改为 `true`）；确认固件和 `main.py` 的 `BUZZER_ENABLED` 都为开启；串口发 `BEEP` 应回 `ACK:BEEP` 且 `STATE` 中 `BEEP=1` |
| 蜂鸣器一上电或空闲时一直响 | 触发极性接反：当前固件按高电平触发，若模块为低电平触发，空闲输出高电平会持续响，把 `BUZZER_ACTIVE_LOW` 改为 `true` 重新编译烧录 |
| 报警时板载 RGB 不闪红灯 | 确认 `RGB_LED_ENABLED = true`、`RGB_LED_PIN = 48`（按板子实际引脚），且已烧录含报警红灯逻辑的新固件 |
| 陌生人画面一直报警 | 机主回到画面通过认证会下发 `BEEP` 抢占取消报警，也可握拳或说“停止报警”（“静音”在 Vosk 小模型下可能误识别）发 `MUTE`，程序退出也会自动静音；不想自动报警可把 `ALARM_ON_STRANGER` 改为 `False` 或调大 `STRANGER_ALARM_DELAY` |
| 帧率低 | 调小 `FACE_DETECT_WIDTH`（如 240）；关掉预览窗口 `--no-window`；摄像头分辨率不要 4K；增大 `FACE_AUTH_INTERVAL`（如 5）或 `--no-gesture` |
| 手势不触发 | 手要完整入镜、离镜头约 40–60cm、手心朝镜头；捏合时拇指食指指尖要相碰且其余三指伸直；保持 2 秒（连续 3 帧稳定才触发）；确认 `GESTURE_ENABLED=True` 且未加 `--no-gesture` |
| 一直提示 `未找到白名单人脸数据` | 还没录入任何人，先在 `pc_app` 目录运行 `python enroll_face.py --auto 3`（默认机主）或加 `--name 姓名`（组员）生成 `models\face\owner*.npy` |
| 新加入的组员识别不了 | 确认其模板 `owner_<姓名>.npy` 在 `models\face\` 目录且启动日志白名单里列出了他；画面中文姓名显示为 `OWNER`，日志会显示成员中文名；`--name` 不要含路径字符 |
| 白名单里有成员一直 UNKNOWN | 该成员重新录入；光线均匀、正对镜头；不要与默认机主长相过于相似（阈值 0.40），必要时调低阈值 |
| 机主老是认证失败 / 陌生人也能通过 | 看画面相似度：内置摄像头实测约 0.43–0.59、iVCam 手机正对镜头约 0.46–0.60，陌生人接近 0；在 `main.py` 微调 `FACE_AUTH_THRESHOLD`（默认 0.40）；录入时正对镜头、光线均匀、避免逆光 |
| iVCam 手机画面人脸一直 `UNKNOWN` / 相似度低 | 手机画面横倒或离脸太近（只拍到局部）时相似度可能降到 0.16；把手机转到画面中头正立、距离 30–50cm、整张脸完整入镜后重试，实测可稳定在 0.46–0.60 |
| 安装 iVCam 后说话没反应 | 虚拟麦克风会插入设备列表导致原有索引漂移；重跑 `python device_probe.py` 确认实际麦克风索引。本机手机已连接时 `MIC_INDEX=1`（e2eSoft iVCam）；手机未连接或改用电脑麦时用 `--mic 3` |
| 控制台中文乱码 | `chcp 65001` 后再运行，或忽略（画面上的状态行本身就是 ASCII） |

## 8. 现场验收清单

1. `device_probe.py` 三个索引都确认，并写进 `main.py`；
2. 单独跑串口链路自检（在 `pc_app` 目录下，把 COM5 换成实际端口）：
   `python -c "from serial_link import SerialLink; s=SerialLink('COM5'); s.start_reader(); s.handshake(); s.send('LED_ON'); input()"`
3. 预览窗口 FPS ≥ 15，人脸框随人头稳定跟随；
4. 说“开灯/关灯”能看到 `[PC -> ESP32] LED_ON` 与 ESP32 回执 `ACK:LED_ON`；
5. 退出程序后 LED 处于熄灭状态（程序会补发 `LED_OFF`）。

进阶项（可选）：

6. 成员认证：画面人脸框绿色 `OWNER [姓名]`，日志 `[认证] 成员 张三 已通过人脸校验`（默认机主为 `[认证] 机主已通过人脸校验`）；
7. 捏合手势 → `LED_ON`、握拳 → `LED_OFF`，均有 `ACK` 与 `STATE` 回执；
8. 非白名单成员（未录入的人或移除所有模板）时，语音/手势被拒绝并打印 `[拒绝] 未识别到白名单成员...`，不操作 LED；
9. 多人白名单：用 `--name` 录入的组员同样通过认证并可控制，启动日志打印白名单名单；
10. 手机 iVCam 端到端：手机连接后 `CAMERA_INDEX=2`、`MIC_INDEX=1`，刷脸通过后对着手机说“开灯/关灯”能控制 ESP32 且退出复位。
11. 蜂鸣器串口自测：发 `BEEP` 回 `ACK:BEEP` 且 `STATE` 显示 `BEEP=1`，随后自动回到 `BEEP=0`；发 `ALARM` 后 `BEEP=1` 持续且板载 RGB 红灯同步闪烁；发 `MUTE` 后立即 `BEEP=0`、红灯停止并恢复 LED 原状态；
12. 机主刷脸通过听到短响 1 声，离开/超时锁定后短响 2 声；
13. 未录入人脸单独出现在画面约 1 秒后蜂鸣器报警且板载 RGB 红灯同步闪烁，机主握拳/说“停止报警”/退出程序后报警停止。
