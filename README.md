# course-project

课程项目 / 小组协作仓库。

## 项目列表

| 项目 | 目录 | 说明 |
| --- | --- | --- |
| ESP32 + PC 人脸/语音联动 | [`Linux/`](Linux/) | 手机当摄像头和麦克风，Python 做人脸检测与语音指令识别，经 USB 串口控制 ESP32 的 LED 与蜂鸣器 |

## 目录结构

```
course-project/
├── .gitignore
└── Linux/                        ESP32 + PC 联动实验
    ├── README.md                 部署说明（步骤 / 故障排查 / 验收清单）
    ├── esp32/
    │   └── esp32_serial_controller/
    │       └── esp32_serial_controller.ino    ESP32 固件（串口控制 LED/RGB/蜂鸣器）
    └── pc_app/
        ├── main.py               主程序（配置区 + 主循环 + 身份门控 + 蜂鸣器联动）
        ├── face_engine.py        人脸检测（mediapipe / face_recognition）
        ├── gesture_engine.py     手势控制（MediaPipe Hands：捏合开灯 / 握拳关灯）
        ├── face_auth.py          人脸身份校验（OpenCV YuNet + SFace，多人白名单）
        ├── enroll_face.py        白名单人脸录入/管理脚本（--name 录入，--list 查看，--delete 移除）
        ├── voice_worker.py       语音识别后台线程
        ├── serial_link.py        串口通信封装
        ├── device_probe.py       摄像头 / 麦克风 / 串口探测
        ├── requirements.txt      Python 依赖
        └── probe_snapshots/      设备探测快照
```

## 快速开始

完整步骤见 [Linux/README.md](Linux/README.md)。

```powershell
cd Linux/pc_app
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python device_probe.py     # 确认摄像头 / 麦克风 / 串口索引
python main.py             # 运行主程序
```

## 系统需求

- Python 3.10 / 3.11（64 位）
- ESP32 开发板（Arduino IDE + ESP32 开发板支持，波特率 115200）
- 可选：有源蜂鸣器模块（HW-508 V0.2.0：`-`→GND、`+`→3V3、`S`→GPIO4，高电平触发）
- 手机端 iVCam（推荐，电脑端 7.4.2 + 手机 App，同一 Wi-Fi；同时提供虚拟摄像头与虚拟麦克风）；DroidCam / Iriun Webcam 可作备选
- 可选：VB-CABLE 虚拟声卡（DroidCam 等备选方案用于把手机声音变成电脑可录音的输入设备；iVCam 无需使用）

## 协作说明

- 提交前先本地跑通，提交信息写清楚改了什么
- 新项目请在根目录建独立子目录，并在上面的项目列表里登记
- 不要提交 `__pycache__`、虚拟环境、本地日志（已在 `.gitignore` 排除）

## 验收记录

运行 `Linux/README.md` 第 8 节的验收清单后，在此登记结果。

| # | 验收项 | 判定标准 | 状态 | 实测结果 |
| --- | --- | --- | --- | --- |
| 1 | 设备索引确认 | `device_probe.py` 扫出的摄像头/麦克风/串口索引与实际设备一致 | ✅ 通过 | 摄像头 `[0] 640x480`（笔记本内置）；麦克风 `[1] 麦克风阵列 (Intel 智音)`；串口 `COM4`（USB 串行设备，VID:PID=303A:1001），与 `main.py` 配置一致 |
| 2 | 串口链路自检 | 收到 ESP32 回执 `PONG` | ✅ 通过 | 启动握手 `[PC -> ESP32] PING` → `PONG`，打印 `[串口] ESP32 已响应（PONG）` |
| 3 | 预览帧率 | 预览窗口 FPS ≥ 15，人脸框稳定跟随 | ✅ 通过 | 实测 27.8 FPS（120 帧 / 4.31s，检测均耗时 4.5ms/帧）；预览窗口叠加显示 30.6 FPS，人脸框稳定跟随 |
| 4 | 语音控制 | 说「开灯/关灯」出现 `[PC -> ESP32] LED_ON` 与 `ACK:LED_ON` | ✅ 通过 | Vosk 离线识别：「开灯」→ `LED_ON` → `ACK:LED_ON` / `STATE:LED=1`（板载 RGB 亮绿）；「关灯」→ `LED_OFF` → `ACK:LED_OFF` / `STATE:LED=0` |
| 5 | 退出保护 | 退出程序后 LED 熄灭（程序补发 `LED_OFF`） | ✅ 通过 | LED=1（亮）状态下按 `q` 退出：自动发送 `LED_OFF` → `ACK:LED_OFF` / `STATE:LED=0` → `[i] 已退出`，板载灯熄灭 |
| 6 | 手势控制（进阶） | 捏合开灯、握拳关灯 | ✅ 通过 | 机主认证状态下：捏合 → `[事件] 手势 pinch -> LED_ON` → `ACK:LED_ON` / `STATE:LED=1`；握拳 → `fist -> LED_OFF` → `ACK:LED_OFF` / `STATE:LED=0`；保持同一手势不重复触发 |
| 7 | 人脸身份校验（进阶） | 机主通过后语音/手势才生效 | ✅ 通过 | `enroll_face.py` 采集本人 3 张样本；运行时实测机主余弦相似度 0.43–0.59（阈值 0.40），日志 `[认证] 机主已通过人脸校验`，随后语音「开灯/关灯」、手势控制均正常触发 |
| 8 | 陌生人拒绝（进阶） | 未识别到机主时语音/手势被拒绝且不下发指令 | ✅ 通过 | 临时用随机特征模板模拟陌生人：画面人脸框红色 `UNKNOWN`，日志 `[拒绝] 未识别到机主，忽略手势 pinch -> LED_ON`、`[拒绝] 未识别到机主，忽略语音指令 “开灯” -> LED_ON`，控制台无任何 `LED_ON/LED_OFF` 下发 ESP32 |
| 9 | 手机 iVCam 端到端（进阶） | 手机摄像头/麦克风作为输入，刷脸通过后手机语音控制 ESP32，退出复位 | ✅ 通过 | `device_probe.py`：摄像头 `[2] 640x480` 为 iVCam 手机画面（带水印），麦克风 `[1] 麦克风 (e2eSoft iVCam)` 录音 RMS=1427；主程序 `CAMERA_INDEX=2`、`MIC_INDEX=1` 下 `[认证] 机主已通过人脸校验（相似度 0.53）`（30 帧中 29 帧通过，0.46–0.60），手机语音「开灯/关灯/开灯」→ `LED_ON`/`LED_OFF`/`LED_ON`，`ACK`、`STATE` 正确，退出补发 `LED_OFF` |
| 10 | 蜂鸣器串口协议（固件） | `BEEP`/`BEEP n`/`ALARM`/`MUTE` 回 `ACK`，`STATE` 中 `BEEP` 正确切换；`ALARM` 时板载 RGB 红灯同步闪烁且不改变 LED 逻辑状态 | ✅ 通过 | 2026-12-22 烧录含蜂鸣器的新固件后 COM4 实测：`BEEP` → `ACK:BEEP`、`STATE` 显示 `BEEP=1` 随后自动回到 `BEEP=0`；`BEEP:2` → `ACK:BEEP:2`；`BEEP:99` 截断为 `ACK:BEEP:20`；`ALARM` 后 `BEEP=1` 持续；`MUTE` → `ACK:MUTE`、`BEEP=0`；测试期间 `LED=1` 保持不变。接好实物模块后确认其为高电平触发，将 `BUZZER_ACTIVE_LOW` 改为 `false` 重新烧录，空闲静音且 `BEEP`/`ALARM` 实际发声正常，协议复测 15/15 通过。2026-12-23 固件加入 `ALARM` 时板载 WS2812 红灯与蜂鸣器同步闪烁逻辑并重新烧录，串口复测 `LED_ON → ALARM（3 秒）→ MUTE → LED_OFF`：`ACK:ALARM`/`STATE:BEEP=1` → `ACK:MUTE`/`STATE:BEEP=0`，LED 逻辑状态保持 `LED=1` 后复位 |
| 11 | 蜂鸣器语音与自动联动 | 语音“报警/静音”可控；刷脸通过短响 1 声、锁定短响 2 声；陌生人持续约 1 秒报警；握拳/退出静音 | ✅ 通过 | 2026-12-22 手机 iVCam + 实物蜂鸣器端到端实测：机主认证通过（0.48）→ `BEEP` → `ACK:BEEP`、`STATE:BEEP=1`，短响 1 声；离开画面 4 秒锁定 → `BEEP:2` → `ACK:BEEP:2`，短响 2 声；陌生人（`UNKNOWN`）持续约 1 秒 → `ALARM` → `ACK:ALARM`、`STATE:BEEP=1`，实物持续间歇报警；固件已加入 `ALARM` 期间板载 WS2812 红灯同步闪烁，`MUTE`/新 `BEEP` 后恢复；机主回到画面认证 `BEEP` 抢占后停止；说“报警” → `ALARM`，说“停止报警” → `MUTE` → `ACK:MUTE`、`BEEP=0` 立即停止（“静音”短词在 Vosk 小模型下偶发误识别）；握拳 → `LED_OFF`+`MUTE` → `ACK:MUTE`、`BEEP=0`；按 `q` 退出 → 补发 `LED_OFF`+`MUTE` → `ACK:MUTE`、`STATE:LED=0,BLINK=0,BEEP=0`，`[i] 已退出` |

状态标记：⬜ 未执行 / ✅ 通过 / ❌ 不通过

**验收环境（2026-12-18 基础项 / 2026-12-19 进阶项与手机联调 / 2026-12-22 蜂鸣器扩展）**：ESP32-S3-N16R8（板载 WS2812 RGB 灯，GPIO48，走原生 USB 口 → COM4）；Python 3.11.9 / opencv 4.11.0.86 / mediapipe 0.10.21 / pyserial 3.5 / vosk（离线中文模型 `vosk-model-small-cn-0.22`）；ESP32 板包 `esp32:esp32@2.0.17`。未接外接 LED，直接用板载 RGB 灯珠作指示灯。进阶功能：手势用 MediaPipe Hands（`model_complexity=0`），身份校验用 OpenCV YuNet + SFace（模型在 `models/face/`，不入库）。手机端已使用 iVCam 7.4.2 完成联调，当前 `main.py` 配置为摄像头 `[2]`（iVCam 手机画面）、麦克风 `[1]`（e2eSoft iVCam）、串口 `COM4`；改用笔记本内置设备时用 `--camera 0 --mic 3`（安装 iVCam 后麦克风阵列索引漂移为 3，索引以 `device_probe.py` 现场结果为准）。运行截图见 [docs/screenshots/demo_preview.png](docs/screenshots/demo_preview.png)。蜂鸣器扩展：有源蜂鸣器模块 HW-508 V0.2.0 接 `-`→GND、`+`→3V3、`S`→GPIO4，实测为高电平触发（固件 `BUZZER_ACTIVE_LOW = false`），含 `BEEP/ALARM/MUTE` 的固件已编译烧录，串口协议、状态回执与实物发声均实测通过。

## 文档

- [实验报告模板](docs/实验报告.md) —— 实验完成后填写数据与截图

## 成员

- @fuxia2006
