# course-project

课程项目 / 小组协作仓库。

## 项目列表

| 项目 | 目录 | 说明 |
| --- | --- | --- |
| ESP32 + PC 人脸/语音联动 | [`Linux/`](Linux/) | 手机当摄像头和麦克风，Python 做人脸检测与语音指令识别，经 USB 串口控制 ESP32 的 LED |

## 目录结构

```
course-project/
├── .gitignore
└── Linux/                        ESP32 + PC 联动实验
    ├── README.md                 部署说明（步骤 / 故障排查 / 验收清单）
    ├── esp32/
    │   └── esp32_serial_controller/
    │       └── esp32_serial_controller.ino    ESP32 固件
    └── pc_app/
        ├── main.py               主程序（配置区 + 主循环）
        ├── face_engine.py        人脸检测（mediapipe / face_recognition）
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
- 手机端 DroidCam 或 Iriun Webcam（虚拟摄像头 / 麦克风）
- 可选：VB-CABLE 虚拟声卡（把手机声音变成电脑可录音的输入设备）

## 协作说明

- 提交前先本地跑通，提交信息写清楚改了什么
- 新项目请在根目录建独立子目录，并在上面的项目列表里登记
- 不要提交 `__pycache__`、虚拟环境、本地日志（已在 `.gitignore` 排除）

## 验收记录

运行 `Linux/README.md` 第 8 节的验收清单后，在此登记结果。

| # | 验收项 | 判定标准 | 状态 | 实测结果 |
| --- | --- | --- | --- | --- |
| 1 | 设备索引确认 | `device_probe.py` 扫出的摄像头/麦克风/串口索引与实际设备一致 | ⬜ 未执行 | |
| 2 | 串口链路自检 | 收到 ESP32 回执 `PONG` | ⬜ 未执行 | |
| 3 | 预览帧率 | 预览窗口 FPS ≥ 15，人脸框稳定跟随 | ⬜ 未执行 | |
| 4 | 语音控制 | 说「开灯/关灯」出现 `[PC -> ESP32] LED_ON` 与 `ACK:LED_ON` | ⬜ 未执行 | |
| 5 | 退出保护 | 退出程序后 LED 熄灭（程序补发 `LED_OFF`） | ⬜ 未执行 | |

状态标记：⬜ 未执行 / ✅ 通过 / ❌ 不通过

## 文档

- [实验报告模板](docs/实验报告.md) —— 实验完成后填写数据与截图

## 成员

- @fuxia2006
