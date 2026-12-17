# -*- coding: utf-8 -*-
"""现场设备枚举工具：摄像头索引 / 麦克风索引 / 串口号。

用法：
    python device_probe.py                  # 全部扫描
    python device_probe.py --snapshot       # 额外保存每个摄像头的一帧图片，便于认出面
    python device_probe.py --max-index 8    # 摄像头索引扫描范围

扫描结果里的索引就是 main.py 顶部 CAMERA_INDEX / MIC_INDEX 要填的值。
"""

from __future__ import annotations

import argparse
import os
from typing import Dict, List, Tuple


# ---------------------------------------------------------------------------
# 摄像头
# ---------------------------------------------------------------------------

def _cv_backend(cv2, api: str) -> int:
    if api == "dshow" and hasattr(cv2, "CAP_DSHOW"):
        return cv2.CAP_DSHOW
    if api == "msmf" and hasattr(cv2, "CAP_MSMF"):
        return cv2.CAP_MSMF
    return cv2.CAP_ANY


def scan_cameras(
    max_index: int = 6,
    api: str = "dshow",
    snapshot_dir: str | None = None,
) -> List[Tuple[int, int, int]]:
    """逐个索引尝试打开摄像头，返回可用列表 [(index, width, height)]。"""
    try:
        import cv2
    except Exception as exc:
        print(f"  [!] 未安装 opencv-python（{exc}），执行: python -m pip install opencv-python")
        return []

    backend = _cv_backend(cv2, api)
    print(f"\n== 摄像头扫描（索引 0..{max_index - 1}，后端={api}）==")
    found: List[Tuple[int, int, int]] = []
    for index in range(max_index):
        capture = cv2.VideoCapture(index, backend)
        if not capture.isOpened():
            capture.release()
            continue
        ok, frame = capture.read()
        if not ok:  # 虚拟摄像头首帧有时慢，再给一次机会
            ok, frame = capture.read()
        if ok and frame is not None:
            height, width = frame.shape[:2]
            print(f"  [{index}] 可用  {width}x{height}")
            found.append((index, width, height))
            if snapshot_dir:
                os.makedirs(snapshot_dir, exist_ok=True)
                path = os.path.join(snapshot_dir, f"camera_{index}.jpg")
                cv2.imwrite(path, frame)
                print(f"        已保存样张: {path}")
        else:
            print(f"  [{index}] 能打开但取不到画面（可能被其他程序占用）")
        capture.release()

    if not found:
        print("  未发现可用摄像头：检查驱动是否允许安装、手机端 App 是否已连接、")
        print("  以及是否有其他程序（微信/钉钉/浏览器）正在占用摄像头。")
    return found


# ---------------------------------------------------------------------------
# 麦克风
# ---------------------------------------------------------------------------

def list_microphones() -> List[str]:
    """打印所有输入设备索引与名称（SpeechRecognition + PyAudio）。"""
    print("\n== 麦克风扫描（speech_recognition 索引）==")
    try:
        import speech_recognition as sr
    except Exception as exc:
        print(f"  [!] 未安装 SpeechRecognition（{exc}）")
        return []

    try:
        names = sr.Microphone.list_microphone_names()
    except Exception as exc:
        print(f"  [!] 无法枚举麦克风（通常是 PyAudio 未安装）: {exc}")
        return []

    if not names:
        print("  [!] 没有找到任何输入设备")
        return []

    for index, name in enumerate(names):
        tag = ""
        lowered = name.lower()
        if "cable" in lowered:
            tag = "  <- VB-CABLE 虚拟声卡"
        elif "droidcam" in lowered or "iriun" in lowered:
            tag = "  <- 手机虚拟麦克风"
        elif "virtual" in lowered or "声音驱动程序" in name:
            tag = "  <- 虚拟设备"
        print(f"  [{index}] {name}{tag}")
    print("  提示：手机语音需要通过 VB-CABLE 等虚拟声卡桥接进电脑，")
    print("        DroidCam 的音频设备若不出现，优先用 VB-CABLE 方案（见 README）。")
    return names


# ---------------------------------------------------------------------------
# 串口
# ---------------------------------------------------------------------------

def list_serial_ports() -> List[Dict[str, str]]:
    """打印所有串口，返回 [{'device','description','hwid'}]。"""
    print("\n== 串口扫描 ==")
    try:
        from serial.tools import list_ports
    except Exception as exc:
        print(f"  [!] 未安装 pyserial（{exc}），执行: python -m pip install pyserial")
        return []

    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    if not ports:
        print("  未发现串口：插好 USB 数据线，并确认已安装 CP210x / CH340 驱动")
        return []

    result: List[Dict[str, str]] = []
    for port in ports:
        description = port.description or ""
        hwid = port.hwid or ""
        print(f"  {port.device:<8} {description}")
        print(f"           hwid={hwid}")
        result.append({"device": port.device, "description": description, "hwid": hwid})
    print("  提示：ESP32 通常显示为 CP210x / CH340 / USB-SERIAL CH340 / Silicon Labs CP210x。")
    return result


def is_usb_serial(port: Dict[str, str]) -> bool:
    """粗略判断某个串口是不是 USB 转串口（ESP32 板载）。"""
    text = f"{port.get('description', '')} {port.get('hwid', '')}".upper()
    keywords = ("CP210", "CH340", "CH341", "CH910", "CH343", "FT232", "USB-SERIAL",
                "USB SERIAL", "SILICON LABS", "ESP32", "USB\\VID")
    return any(keyword in text for keyword in keywords)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="枚举摄像头 / 麦克风 / 串口，确认现场设备索引")
    parser.add_argument("--max-index", type=int, default=6, help="摄像头索引扫描上限（默认 6）")
    parser.add_argument("--api", default="dshow", choices=["dshow", "msmf", "any"],
                        help="OpenCV 采集后端（Windows 建议 dshow）")
    parser.add_argument("--snapshot", action="store_true", help="保存每个摄像头的样张到 probe_snapshots/")
    args = parser.parse_args()

    print("=" * 62)
    print(" 设备枚举：把下面确认到的值填到 main.py 顶部的配置区")
    print("=" * 62)

    scan_cameras(args.max_index, args.api, "probe_snapshots" if args.snapshot else None)
    list_microphones()
    list_serial_ports()

    print("\n下一步：编辑 pc_app/main.py 顶部 CAMERA_INDEX / MIC_INDEX / SERIAL_PORT。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
