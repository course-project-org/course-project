# 手机虚拟摄像头 / 麦克风 + ESP32 串口联动实验

手机当电脑的前置摄像头和麦克风，电脑跑 Python 做人脸检测 + 语音指令识别，结果通过 **USB 串口**发给 ESP32 执行动作（点亮 LED、串口回显）。**不使用 TCP / WiFi Socket**。

## 1. 架构与数据流

```
手机 (DroidCam / Iriun Webcam)
  ├─ 虚拟摄像头 ──> OpenCV 读帧 ──> 缩小检测 ──> 放大画框 ──┐
  └─ 麦克风 ──> VB-CABLE 虚拟声卡 ──> 后台语音线程 ──> 关键词匹配 ──┤
                                                                │
                                              pyserial 按行发送 (USB)
                                                                v
                                              ESP32 @115200：LED_ON / LED_OFF / BLINK / FACE ...
                                                                │
                                                     串口回执 ACK/STATE/ERR
```

> 手机热点必须是 **2.4GHz**：ESP32 只支持 2.4GHz（本实验里 ESP32 走 USB 串口，热点只为手机 App 与电脑同网段服务；Iriun/DroidCam 的 WiFi 模式需要电脑与手机在同一局域网）。

## 2. 目录结构

```
d:\Linux
├─ README.md                              本部署说明
├─ pc_app\                                电脑端
│  ├─ main.py                             主程序（顶部集中配置 + 主循环）
│  ├─ face_engine.py                      人脸检测后端（face_recognition / mediapipe 可切换）
│  ├─ voice_worker.py                     语音识别后台线程
│  ├─ serial_link.py                      串口封装（按行发送 + 回执打印 + PING 握手）
│  ├─ device_probe.py                     摄像头 / 麦克风 / 串口枚举
│  └─ requirements.txt                    依赖清单
└─ esp32\esp32_serial_controller\
   └─ esp32_serial_controller.ino         ESP32 固件
```

## 3. 准备工作（按顺序做）

1. **手机热点**：2.4GHz 频段、密码已知；手机和电脑连同一个热点。
2. **虚拟摄像头**：手机装 DroidCam 或 Iriun Webcam 客户端，电脑装对应 PC 端；安装时如果 Windows 弹出“是否允许安装设备软件/驱动”，必须点**允许/安装**，否则 `cv2.VideoCapture` 看不到该摄像头。
3. **虚拟麦克风（关键）**：
   - 手机 App 的声音通常**不会**自动变成一个电脑可录音的输入设备。最稳的做法是 **VB-CABLE**：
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

输出示例：

```
== 摄像头扫描（索引 0..5，后端=dshow）==
  [0] 可用  1280x720            <- 笔记本内置
  [1] 可用  1920x1080           <- 手机虚拟摄像头
== 麦克风扫描（speech_recognition 索引）==
  [0] 麦克风阵列 (Realtek)
  [1] CABLE Output (VB-Audio Virtual Cable)   <- VB-CABLE 虚拟声卡
== 串口扫描 ==
  COM5     Silicon Labs CP210x USB to UART Bridge (COM5)
           hwid=USB VID:PID=10C4:EA60 ...
```

- 摄像头索引不确定时用 `--snapshot`，会保存 `probe_snapshots\camera_N.jpg`，打开图片一眼就能认出面。
- 串口也可以用「设备管理器 → 端口(COM 和 LPT)」或 Arduino IDE「工具 → 端口」确认。
- **不要照抄示例值**：索引/COM 口随插拔顺序变化，每次现场都要确认。

## 6. 配置与运行

### 6.1 烧录 ESP32

1. Arduino IDE 打开 [esp32_serial_controller.ino](file:///d:/Linux/esp32/esp32_serial_controller/esp32_serial_controller.ino)；
2. 开发板选 `ESP32S3 Dev Module`（本机实测芯片为 ESP32-S3，选 `ESP32 Dev Module` 会烧录失败），端口选上一步确认的 COM 口，上传；
3. 打开串口监视器，波特率 **115200**，看到 `ESP32 serial controller ready` 即正常。

固件同时驱动外接 LED（GPIO2 输出）和板载 WS2812 RGB 灯珠（ESP32-S3-N16R8 为 GPIO48，用 core 自带的 `neopixelWrite()`，`LED_ON` 时亮绿光），无需外接 LED 与电阻即可演示。
引脚或配色不同时改固件顶部常量：

```cpp
static const uint8_t LED_PIN = 2;           // 外接 LED 引脚（可选）
static const bool LED_ACTIVE_LOW = false;   // 低电平点亮改为 true
static const bool RGB_LED_ENABLED = true;   // 板载 WS2812 开关
static const uint8_t RGB_LED_PIN = 48;      // 板载 RGB 引脚（S3 常见 48/38）
static const uint8_t RGB_ON_R = 0, RGB_ON_G = 64, RGB_ON_B = 0;  // 点亮颜色（绿）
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
CAMERA_INDEX: int | None = 1     # 手机虚拟摄像头索引
MIC_INDEX: int | None = 1        # CABLE Output 的索引
SERIAL_PORT: str | None = "COM5" # ESP32 串口
```

留 `None` 时程序会自己扫描：只有一个候选就自动使用并打印提示，有多个则列出候选后退出，不会瞎猜。

### 6.3 运行

```powershell
cd d:\Linux\pc_app
.\.venv\Scripts\activate
python main.py
```

临时覆盖配置（不改文件）：

```powershell
python main.py --camera 1 --mic 1 --port COM5 --backend mediapipe
python main.py --no-window          # 无预览窗口（Ctrl+C 退出）
```

启动后应看到：`ESP32 已响应（PONG）`、预览窗口顶部 `FPS / FACE / SERIAL` 状态行。

### 6.4 支持的语音指令（可改 `VOICE_COMMANDS`）

| 说 | 串口指令 | ESP32 动作 |
| --- | --- | --- |
| 开灯 / 打开灯 / 亮灯 / turn on | `LED_ON` | LED 常亮 |
| 关灯 / 关闭灯 / 灭灯 / turn off | `LED_OFF` | LED 熄灭 |
| 闪烁 / 闪一下 / blink | `BLINK` | 闪 3 次 |
| 状态 / status | `STATUS` | 回执 `STATE:LED=..,UPTIME=..` |

人脸事件：出现 → `FACE`（ESP32 闪 1 下），消失 1 秒后 → `FACE_LOST`（仅回执）。

### 6.5 串口协议

| PC → ESP32 | 说明 |
| --- | --- |
| `PING` | 链路自检，回复 `PONG` |
| `LED_ON` / `LED_OFF` | 常亮 / 熄灭 |
| `BLINK [n]` | 闪 n 次（默认 3） |
| `FACE` / `FACE_LOST` | 人脸事件 |
| `STATUS` | 回报状态 |
| `ECHO <文本>` | 原样回显（链路自检） |

| ESP32 → PC | 说明 |
| --- | --- |
| `ACK:<指令>[:附加]` | 执行成功 |
| `ERR:<原因>[:指令]` | 无法识别 / 参数非法 |
| `STATE:LED=0\|1,BLINK=<n>,UPTIME=<秒>` | 状态回报 |

报文为 ASCII、`\n` 结尾，115200 8N1；PC 端会自动去掉 `\r`。

## 7. 常见故障排查

| 现象 | 排查 |
| --- | --- |
| `device_probe.py` 扫不到手机摄像头 | 装驱动时弹窗没点“允许”；App 未连接；被微信/钉钉/浏览器占用；换 `--api msmf` 再试 |
| 摄像头能开但画面全黑 | App 端相机权限未开；手机锁屏；WiFi 模式带宽不足（改用 USB 数据线模式） |
| `无法打开摄像头 N` | 索引填错，重跑 `device_probe.py`；关掉占用摄像头的程序 |
| 麦克风列表里没有手机声音 | 没装 VB-CABLE 或没有把播放设备指到 `CABLE Input`；DroidCam 音频未勾选 |
| 说话没反应、`[语音] 听到:` 从不出现 | `MIC_INDEX` 指向了内置麦克风；`VOICE_ENERGY_THRESHOLD` 太高（设 `None` 自动）；环境噪声校准期间要安静 |
| `识别服务不可用 (RequestError)` | Google 识别需要联网，检查热点网络/代理；更推荐离线方案：`pip install vosk`，下载 `vosk-model-small-cn-0.22` 解压到 `pc_app\models\vosk-model-small-cn-0.22`（目录内含 `conf\` 即生效，模型目录不入库），`VOICE_ENGINE="auto"` 会自动优先用 Vosk |
| 说话识别出乱词 / 麦克风无声 | 麦克风要按设备原生采样率录音再重采样到 16kHz（`voice_worker.py` 已处理）；Intel 智音麦克风阵列用索引 1 |
| `face_recognition 不可用` | 见 4.1，直接切 `FACE_BACKEND="mediapipe"` |
| `mediapipe` 报 `solutions` 不存在 | 版本不匹配，`python -m pip install "mediapipe==0.10.21"` |
| `打开串口 COMx 失败: Access is denied` | Arduino 串口监视器/其他程序占着串口，先关掉 |
| 串口打开但一直 `未收到 PONG` | 固件没烧录；波特率不是 115200；选到了别的串口设备（蓝牙/虚拟串口） |
| ESP32 收到指令无动作 | 外接 LED 不在 GPIO2 / 低电平点亮，改固件 `LED_PIN` / `LED_ACTIVE_LOW`；板载 WS2812 灯不亮则改 `RGB_LED_PIN` 或确认 `RGB_LED_ENABLED` |
| 帧率低 | 调小 `FACE_DETECT_WIDTH`（如 240）；关掉预览窗口 `--no-window`；摄像头分辨率不要 4K |
| 控制台中文乱码 | `chcp 65001` 后再运行，或忽略（画面上的状态行本身就是 ASCII） |

## 8. 现场验收清单

1. `device_probe.py` 三个索引都确认，并写进 `main.py`；
2. 单独跑串口链路自检（在 `pc_app` 目录下，把 COM5 换成实际端口）：
   `python -c "from serial_link import SerialLink; s=SerialLink('COM5'); s.start_reader(); s.handshake(); s.send('LED_ON'); input()"`
3. 预览窗口 FPS ≥ 15，人脸框随人头稳定跟随；
4. 说“开灯/关灯”能看到 `[PC -> ESP32] LED_ON` 与 ESP32 回执 `ACK:LED_ON`；
5. 退出程序后 LED 处于熄灭状态（程序会补发 `LED_OFF`）。
