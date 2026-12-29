# -*- coding: utf-8 -*-
"""电脑端主程序：虚拟摄像头人脸检测 + 虚拟麦克风语音指令 -> 串口发给 ESP32。

数据流
------
手机(4K/1080p 虚拟摄像头) --USB/WiFi--> 电脑 OpenCV --检测--> 事件 --+
手机(虚拟麦克风, 经 VB-CABLE) --> 后台语音线程 --> 识别文本 --匹配--> 事件 --+
                                                                     |
                                                          pyserial 按行发送
                                                                     v
                                                     ESP32 (115200, 点亮 LED / 回显)

运行前务必先用 ``python device_probe.py`` 确认三个索引，再填下面的配置区。
"""

from __future__ import annotations

import argparse
import queue
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2

from device_probe import is_usb_serial, list_serial_ports, scan_cameras
from face_auth import FaceAuthEngine, FaceAuthError
from face_engine import FaceDetectorError, create_detector
from gesture_engine import GestureEngineError, HandGestureEngine
from serial_link import SerialLink, SerialLinkError
from voice_worker import VoiceWorker

# 避免个别识别结果里的生僻字符让 print 抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


# ===========================================================================
#                            现场配置区（按需修改）
# ===========================================================================
# 下面三个值必须先用 `python device_probe.py` 确认，不要照抄示例：
CAMERA_INDEX: int | None = 2      # 摄像头索引，例：1；None = 未配置（启动时会列出可用设备）
MIC_INDEX: int | None = 1         # 麦克风索引，例：2；None = 系统默认输入设备
SERIAL_PORT: str | None = "COM4"  # ESP32 串口，例："COM4"；None = 尝试自动识别 USB 串口

BAUD_RATE = 115200                # 必须与 ESP32 固件一致
SERIAL_BOOT_WAIT = 1.5            # 串口打开后等待 ESP32 稳定（秒）

# ---- 人脸检测 ----
FACE_BACKEND = "auto"             # "auto" | "face_recognition" | "mediapipe"
FACE_DETECT_WIDTH = 320           # 检测前把帧缩到该宽度，检测完把框放大回原图（越小越快）
FACE_MIN_CONFIDENCE = 0.5         # mediapipe 的置信度阈值
FACE_MODEL_SELECTION = 0          # mediapipe: 0=近距(<2m) 1=远距(<5m)
KNOWN_FACES_DIR = "known_faces"   # 仅 face_recognition 用：放 姓名.jpg 做身份识别（可选）
FACE_MATCH_TOLERANCE = 0.5        # 仅 face_recognition 用：越小越严格
FACE_LOST_GRACE = 1.0             # 人脸消失持续多久才发 FACE_LOST（秒），避免抖动刷屏

# ---- 手势控制（MediaPipe Hands）----
GESTURE_ENABLED = True            # 是否启用手势控制
GESTURE_STABLE_FRAMES = 3         # 同一手势连续多少帧才触发（防抖）
GESTURE_COOLDOWN = 1.0            # 两次手势触发的最小间隔（秒）
GESTURE_ACTIONS = {               # 手势 -> 串口指令
    "pinch": "LED_ON",            # 拇指食指捏合（OK 手势）开灯
    "fist": "LED_OFF",            # 握拳关灯
}
GESTURE_EXTRA_COMMANDS = {        # 手势触发时附带的串口指令（仍受白名单校验）
    "fist": ("MUTE",),            # 握拳关灯并静音蜂鸣器
}

# ---- 蜂鸣器（ESP32 有源蜂鸣器，指令 BEEP / ALARM / MUTE）----
BUZZER_ENABLED = True             # 是否接入蜂鸣器（False 时自动事件和退出保护不发蜂鸣器指令）
BEEP_ON_AUTH = True               # 白名单成员认证通过 -> BEEP（短响 1 声）
BEEP_ON_LOCK = True               # 白名单成员离开/超时锁定 -> BEEP:2（短响 2 声）
ALARM_ON_STRANGER = True          # 检测到陌生人（未通过白名单）-> ALARM（持续报警 + 红灯闪烁）
STRANGER_ALARM_DELAY = 1.0        # 陌生人持续出现多久才报警（秒），防侧脸/晃动误报
STRANGER_SNAPSHOT_ENABLED = True  # 陌生人报警时自动保存截图
STRANGER_SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "docs" / "screenshots"

# ---- 人脸身份校验（OpenCV YuNet + SFace）----
FACE_AUTH_ENABLED = True          # 是否启用身份校验（开启后语音/手势指令只对白名单成员生效）
FACE_AUTH_MODEL_DIR = "models/face"
FACE_AUTH_DETECT_MODEL = "face_detection_yunet_2023mar.onnx"
FACE_AUTH_RECOGNIZE_MODEL = "face_recognition_sface_2021dec.onnx"
FACE_AUTH_OWNER_DIR = "models/face"   # 白名单模板目录：owner_<姓名>.npy 为成员，owner.npy 为默认机主
FACE_AUTH_THRESHOLD = 0.40        # 余弦相似度阈值（SFace 官方建议 0.363，越大越严格）
FACE_AUTH_TIMEOUT = 3.0           # 机主人脸消失后多少秒内仍允许控制（秒）
FACE_AUTH_INTERVAL = 3            # 每 N 帧做一次身份校验（抽帧降耗时，3 帧≈0.1s 足够及时）

# ---- 语音识别 ----
VOICE_ENGINE = "auto"             # "auto"=有 Vosk 模型就用离线识别，否则回退 Google | "vosk" | "google"
VOSK_MODEL_DIR = "models/vosk-model-small-cn-0.22"  # 离线模型目录（相对 pc_app）
VOICE_LANGUAGE = "zh-CN"          # 识别语言
VOICE_LISTEN_TIMEOUT = 1.0        # 单次等待用户开口的超时（秒）
VOICE_PHRASE_LIMIT = 4.0          # 单句最长录音时长（秒）
VOICE_AMBIENT_ADJUST = 1.0        # 启动时环境噪声校准时长（秒），0 = 跳过
VOICE_ENERGY_THRESHOLD = None     # None = 自动；环境嘈杂时可填固定值，如 3000

# 语音关键词 -> 串口指令（匹配时先去掉空格和标点，再按关键词长度从长到短尝试）
VOICE_COMMANDS = {
    "开灯": "LED_ON",
    "打开灯": "LED_ON",
    "亮灯": "LED_ON",
    "turn on": "LED_ON",
    "light on": "LED_ON",
    "关灯": "LED_OFF",
    "关闭灯": "LED_OFF",
    "灭灯": "LED_OFF",
    "turn off": "LED_OFF",
    "light off": "LED_OFF",
    "闪烁": "BLINK",
    "闪一下": "BLINK",
    "blink": "BLINK",
    "状态": "STATUS",
    "status": "STATUS",
    "报警": "ALARM",
    "警报": "ALARM",
    "拉响警报": "ALARM",
    "静音": "MUTE",
    "停止报警": "MUTE",
    "关闭报警": "MUTE",
    "取消报警": "MUTE",
    "报警停止": "MUTE",
}
VOICE_UNMATCHED_COMMAND: str | None = None   # 识别到但没匹配关键词时发的指令，None = 忽略

# ---- 其他 ----
CAMERA_API = "dshow"              # Windows 建议 dshow，虚拟摄像头兼容性更好
CAMERA_SCAN_MAX_INDEX = 6         # 未配置索引时扫描的摄像头数量
SHOW_WINDOW = True                # 是否弹预览窗口
WINDOW_NAME = "ESP32 Vision + Voice"
MAX_READ_FAILURES = 30            # 连续取帧失败多少次判定摄像头掉线


# ===========================================================================
#                              工具函数
# ===========================================================================

def normalize_text(text: str) -> str:
    """去掉空格和常见中英文标点，便于宽松匹配。"""
    drop = set(" \t\r\n，。、！？；：,.!?;:'\"“”‘’（）()[]{}<>-_")
    return "".join(ch for ch in (text or "").lower() if ch not in drop)


def match_voice_command(text: str) -> str | None:
    """把识别文本映射成串口指令。"""
    normalized = normalize_text(text)
    if not normalized:
        return None
    for keyword in sorted(VOICE_COMMANDS, key=len, reverse=True):
        if normalize_text(keyword) and normalize_text(keyword) in normalized:
            return VOICE_COMMANDS[keyword]
    return None


def resolve_camera_index(cli_value: int | None) -> int | None:
    if cli_value is not None:
        return cli_value
    if CAMERA_INDEX is not None:
        return CAMERA_INDEX
    print("[!] CAMERA_INDEX 未配置，先扫描可用摄像头：")
    found = scan_cameras(max_index=CAMERA_SCAN_MAX_INDEX, api=CAMERA_API)
    if len(found) == 1:
        print(f"[i] 只有一个可用摄像头，自动使用索引 {found[0][0]}（建议确认后写进配置）")
        return found[0][0]
    if found:
        print("\n    确认哪一个是手机虚拟摄像头后，填写 main.py 顶部 CAMERA_INDEX，")
        print("    或运行时加参数：python main.py --camera <索引>")
    return None


def resolve_serial_port(cli_value: str | None) -> str | None:
    if cli_value:
        return cli_value
    if SERIAL_PORT:
        return SERIAL_PORT
    print("[!] SERIAL_PORT 未配置，扫描串口：")
    ports = list_serial_ports()
    candidates = [p["device"] for p in ports if is_usb_serial(p)]
    if len(candidates) == 1:
        print(f"[i] 只有一个 USB 串口 {candidates[0]}，自动使用它（建议确认后写进配置）")
        return candidates[0]
    print("\n    请填写 main.py 顶部 SERIAL_PORT，或运行时加参数：python main.py --port COM5")
    return None


def draw_overlay(
    frame,
    boxes,
    fps: float,
    face_present: bool,
    link: SerialLink,
    last_action: str,
    detector_desc: str,
    gesture_name: str = "OFF",
    auth_faces=None,
    auth_status: str = "OFF",
) -> None:
    """在整帧上画人脸框和状态行（文字用 ASCII，避免 OpenCV 中文乱码）。"""
    for box in boxes:
        label = box.label.encode("ascii", "ignore").decode() or "face"
        cv2.rectangle(frame, (box.left, box.top), (box.right, box.bottom), (0, 220, 0), 2)
        text = f"{label} {box.confidence:.2f}" if box.confidence else label
        cv2.putText(frame, text, (box.left, max(14, box.top - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 0), 1, cv2.LINE_AA)

    # 身份校验框：机主绿色，陌生人红色
    frame_h = frame.shape[0]
    for face in auth_faces or []:
        color = (0, 220, 0) if face.is_owner else (0, 0, 255)
        cv2.rectangle(frame, (face.left, face.top), (face.right, face.bottom), color, 2)
        y = min(frame_h - 6, face.bottom + 16)
        cv2.putText(frame, face.label, (face.left, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.5, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, face.label, (face.left, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.5, color, 1, cv2.LINE_AA)

    lines = [
        f"FPS {fps:5.1f}  {detector_desc}",
        f"FACE {'YES' if face_present else 'no '}   AUTH {auth_status}   SERIAL {link.port or '-'} "
        f"[{'OPEN' if link.is_open else 'CLOSED'}]",
        f"GESTURE {gesture_name}",
        f"last: {last_action or '-'}",
        f"ESP32: {link.last_reply or '-'}",
    ]
    for index, line in enumerate(lines):
        y = 22 + index * 22
        cv2.putText(frame, line[:96], (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, line[:96], (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, (255, 255, 255), 1, cv2.LINE_AA)


def save_stranger_snapshot(frame) -> str | None:
    """保存陌生人报警截图到 docs/screenshots/。"""
    try:
        STRANGER_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"stranger_alarm_{datetime.now():%Y%m%d_%H%M%S}.jpg"
        path = STRANGER_SNAPSHOT_DIR / filename
        if cv2.imwrite(str(path), frame):
            print(f"[截图] 陌生人报警截图已保存: {path}")
            return str(path)
        print(f"[!] 陌生人报警截图保存失败: {path}")
    except Exception as exc:
        print(f"[!] 陌生人报警截图失败: {exc}")
    return None


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="手机虚拟摄像头人脸检测 + 虚拟麦克风语音指令 -> 串口驱动 ESP32"
    )
    parser.add_argument("--camera", type=int, help="摄像头索引，覆盖 CAMERA_INDEX")
    parser.add_argument("--mic", type=int, help="麦克风索引，覆盖 MIC_INDEX")
    parser.add_argument("--port", type=str, help="串口名，覆盖 SERIAL_PORT，如 COM5")
    parser.add_argument("--backend", choices=["auto", "face_recognition", "mediapipe"],
                        help="人脸检测后端，覆盖 FACE_BACKEND")
    parser.add_argument("--no-window", action="store_true", help="不显示预览窗口（无头运行）")
    parser.add_argument("--no-gesture", action="store_true", help="禁用手势控制")
    parser.add_argument("--no-face-auth", action="store_true",
                        help="禁用人脸身份校验（语音/手势不再要求识别到机主）")
    return parser.parse_args(argv)


# ===========================================================================
#                                主流程
# ===========================================================================

def main(argv=None) -> int:
    args = parse_args(argv)
    show_window = SHOW_WINDOW and not args.no_window
    backend = args.backend or FACE_BACKEND

    camera_index = resolve_camera_index(args.camera)
    if camera_index is None:
        return 2
    mic_index = args.mic if args.mic is not None else MIC_INDEX
    port = resolve_serial_port(args.port)
    if port is None:
        return 2

    # ---- 1. 人脸检测后端 ----
    try:
        detector = create_detector(
            backend=backend,
            detect_width=FACE_DETECT_WIDTH,
            min_confidence=FACE_MIN_CONFIDENCE,
            model_selection=FACE_MODEL_SELECTION,
            known_faces_dir=KNOWN_FACES_DIR,
            tolerance=FACE_MATCH_TOLERANCE,
        )
    except FaceDetectorError as exc:
        print(f"[!] {exc}")
        return 3

    # ---- 2. 摄像头 ----
    camera_api = cv2.CAP_DSHOW if CAMERA_API == "dshow" and hasattr(cv2, "CAP_DSHOW") else cv2.CAP_ANY
    cap = cv2.VideoCapture(camera_index, camera_api)
    if not cap.isOpened():
        print(f"[!] 无法打开摄像头 {camera_index}：可能被其他程序占用，或索引不对")
        print("    用 python device_probe.py 重新确认索引（记得关闭微信/钉钉/浏览器里的摄像头）")
        detector.close()
        return 4
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # ---- 3. 串口 ----
    try:
        link = SerialLink(port=port, baudrate=BAUD_RATE, boot_wait=SERIAL_BOOT_WAIT)
    except SerialLinkError as exc:
        print(f"[!] {exc}")
        cap.release()
        detector.close()
        return 5
    link.start_reader()
    link.handshake()

    # ---- 3.5 手势识别与人脸身份校验 ----
    gesture_engine = None
    if GESTURE_ENABLED and not args.no_gesture:
        try:
            gesture_engine = HandGestureEngine(
                stable_frames=GESTURE_STABLE_FRAMES,
                cooldown=GESTURE_COOLDOWN,
            )
        except GestureEngineError as exc:
            print(f"[!] 手势识别不可用，已跳过：{exc}")

    face_auth_engine = None
    face_auth_required = False
    if FACE_AUTH_ENABLED and not args.no_face_auth:
        try:
            face_auth_engine = FaceAuthEngine(
                model_dir=FACE_AUTH_MODEL_DIR,
                detect_model=FACE_AUTH_DETECT_MODEL,
                recognize_model=FACE_AUTH_RECOGNIZE_MODEL,
                owner_dir=FACE_AUTH_OWNER_DIR,
                threshold=FACE_AUTH_THRESHOLD,
            )
            if face_auth_engine.owner_loaded:
                face_auth_required = True
            else:
                print("[i] 未找到白名单人脸数据，身份校验不生效；先运行：python enroll_face.py")
        except FaceAuthError as exc:
            print(f"[!] 人脸身份校验不可用，已跳过：{exc}")

    # ---- 4. 语音线程 ----
    voice_queue: "queue.Queue[str]" = queue.Queue(maxsize=32)
    voice = VoiceWorker(
        event_queue=voice_queue,
        mic_index=mic_index,
        language=VOICE_LANGUAGE,
        listen_timeout=VOICE_LISTEN_TIMEOUT,
        phrase_time_limit=VOICE_PHRASE_LIMIT,
        ambient_adjust=VOICE_AMBIENT_ADJUST,
        energy_threshold=VOICE_ENERGY_THRESHOLD,
        engine=VOICE_ENGINE,
        vosk_model_dir=VOSK_MODEL_DIR,
    )
    voice.start()
    voice_warned = False

    print("\n" + "=" * 62)
    print(f"  摄像头 : 索引 {camera_index}  {width}x{height}")
    print(f"  人脸   : {detector.describe}")
    print(f"  麦克风 : {mic_index if mic_index is not None else '系统默认'}")
    print(f"  串口   : {port} @ {BAUD_RATE}")
    print(f"  语音指令: {', '.join(f'{k}->{v}' for k, v in VOICE_COMMANDS.items())}")
    print(f"  手势控制: " + ("开启 " + str(GESTURE_ACTIONS) if gesture_engine else "关闭"))
    if face_auth_engine is None or not face_auth_required:
        print("  身份校验: 未启用（语音/手势对所有人生效）")
    else:
        member_names = [name if name else "默认机主" for name in face_auth_engine.member_names]
        print(f"  身份校验: 开启（白名单 {len(member_names)} 人：{', '.join(member_names)}；"
              f"仅白名单成员可控制，阈值 {FACE_AUTH_THRESHOLD:.2f}，"
              f"识别后 {FACE_AUTH_TIMEOUT:.1f}s 内有效）")
    if BUZZER_ENABLED:
        print(f"  蜂鸣器  : 开启（认证通过->BEEP，陌生人->ALARM，锁定->BEEP:2，握拳->MUTE，退出->MUTE）")
    else:
        print("  蜂鸣器  : 关闭")
    if STRANGER_SNAPSHOT_ENABLED:
        print(f"  报警截图: 开启（陌生人报警时保存到 {STRANGER_SNAPSHOT_DIR}）")
    print("  按 q 或 Esc 退出（不显示窗口时按 Ctrl+C）")
    print("=" * 62 + "\n")

    face_present = False
    last_face_seen = 0.0
    last_owner_seen = 0.0
    owner_was_verified = False
    stranger_alarm_active = False
    stranger_since = 0.0
    stranger_snapshot_pending = False
    last_action = ""
    auth_faces = []
    auth_tick = 0
    failures = 0
    fps = 0.0
    previous_tick = cv2.getTickCount()

    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                failures += 1
                if failures >= MAX_READ_FAILURES:
                    print(f"[!] 连续 {failures} 次取不到画面，摄像头可能掉线（重插手机/重启 App）")
                    break
                time.sleep(0.01)
                continue
            failures = 0

            now = time.time()

            # ---- 人脸：缩小检测，框放大回原图 ----
            boxes = detector.detect(frame)
            if boxes:
                last_face_seen = now
                if not face_present:
                    face_present = True
                    print(f"[事件] 检测到人脸 x{len(boxes)}")
                    link.send("FACE")
            elif face_present and (now - last_face_seen) >= FACE_LOST_GRACE:
                face_present = False
                print("[事件] 人脸消失")
                link.send("FACE_LOST")

            # ---- 人脸身份校验：YuNet + SFace（每隔 N 帧做一次，降低每帧耗时）----
            if face_auth_engine is not None and face_auth_required:
                auth_tick += 1
                if auth_tick == 1 or auth_tick % FACE_AUTH_INTERVAL == 0:
                    try:
                        auth_faces = face_auth_engine.analyze(frame)
                    except Exception as exc:
                        print(f"[人脸校验] 本帧分析失败: {exc}")
            else:
                auth_faces = []
            owner_seen = any(face.is_owner for face in auth_faces)
            if owner_seen:
                last_owner_seen = now

            if face_auth_required:
                owner_verified = (now - last_owner_seen) <= FACE_AUTH_TIMEOUT
                if owner_verified and not owner_was_verified:
                    owner_face = max((f for f in auth_faces if f.is_owner),
                                     key=lambda f: f.similarity, default=None)
                    best = owner_face.similarity if owner_face else 0.0
                    if owner_face and owner_face.member:
                        print(f"[认证] 成员 {owner_face.member} 已通过人脸校验（相似度 {best:.2f}）")
                    else:
                        print(f"[认证] 机主已通过人脸校验（相似度 {best:.2f}）")
                    if BEEP_ON_AUTH and BUZZER_ENABLED:
                        link.send("BEEP")
                        last_action = "auth ok -> BEEP"
                elif not owner_verified and owner_was_verified:
                    print("[认证] 白名单成员离开或超时，控制已锁定")
                    if BEEP_ON_LOCK and BUZZER_ENABLED:
                        link.send("BEEP:2")
                        last_action = "locked -> BEEP:2"
                owner_was_verified = owner_verified
                if owner_verified:
                    auth_status = "OWNER"
                elif auth_faces:
                    auth_status = "UNKNOWN"
                else:
                    auth_status = "NONE"
            else:
                owner_verified = True
                auth_status = "OFF"

            # ---- 蜂鸣器：陌生人报警（持续出现达到延时才触发，同一段画面只报一次）----
            if auth_status in ("OWNER", "NONE", "OFF"):
                stranger_alarm_active = False
                stranger_since = 0.0
            elif auth_status == "UNKNOWN" and ALARM_ON_STRANGER and BUZZER_ENABLED:
                if stranger_since == 0.0:
                    stranger_since = now
                if not stranger_alarm_active and (now - stranger_since) >= STRANGER_ALARM_DELAY:
                    print("[事件] 检测到陌生人（未通过白名单）-> ALARM")
                    link.send("ALARM")
                    last_action = "stranger -> ALARM"
                    stranger_alarm_active = True
                    if STRANGER_SNAPSHOT_ENABLED:
                        stranger_snapshot_pending = True

            # ---- 手势：捏合开灯 / 握拳关灯（同样受身份校验限制）----
            gesture_result = None
            gesture_name = "OFF"
            if gesture_engine is not None:
                gesture_result = gesture_engine.process(frame)
                gesture_name = gesture_result.name.upper()
                if gesture_result.triggered:
                    g_command = GESTURE_ACTIONS.get(gesture_result.name)
                    if g_command:
                        if owner_verified:
                            extra_cmds = (GESTURE_EXTRA_COMMANDS.get(gesture_result.name, ())
                                          if BUZZER_ENABLED else ())
                            cmd_desc = "+".join((g_command, *extra_cmds))
                            print(f"[事件] 手势 {gesture_result.name} -> {cmd_desc}")
                            link.send(g_command)
                            for extra_cmd in extra_cmds:
                                link.send(extra_cmd)
                            last_action = f"gesture {gesture_result.name} -> {cmd_desc}"
                        else:
                            print(f"[拒绝] 未识别到白名单成员，忽略手势 {gesture_result.name} -> {g_command}")
                            last_action = f"DENIED gesture {gesture_result.name}"

            # ---- 语音：只在这里读队列并发串口，串口访问集中在主线程 ----
            while True:
                try:
                    text = voice_queue.get_nowait()
                except queue.Empty:
                    break
                command = match_voice_command(text)
                if command:
                    if owner_verified:
                        print(f"[事件] 语音指令 “{text}” -> {command}")
                        link.send(command)
                        last_action = f"{text} -> {command}"
                    else:
                        print(f"[拒绝] 未识别到白名单成员，忽略语音指令 “{text}” -> {command}")
                        last_action = f"DENIED: {text}"
                else:
                    print(f"[事件] 语音“{text}”未匹配到指令")
                    if VOICE_UNMATCHED_COMMAND:
                        link.send(VOICE_UNMATCHED_COMMAND)

            if voice.error and not voice_warned:
                print(f"[!] 语音线程异常，视频继续运行：{voice.error}")
                voice_warned = True

            # ---- 帧率平滑 ----
            current_tick = cv2.getTickCount()
            elapsed = (current_tick - previous_tick) / cv2.getTickFrequency()
            previous_tick = current_tick
            if elapsed > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / elapsed) if fps else 1.0 / elapsed

            if stranger_snapshot_pending:
                snapshot = frame.copy()
                draw_overlay(snapshot, boxes, fps, face_present, link, last_action,
                             detector.describe, gesture_name=gesture_name,
                             auth_faces=auth_faces, auth_status=auth_status)
                save_stranger_snapshot(snapshot)
                stranger_snapshot_pending = False

            if show_window:
                if gesture_engine is not None and gesture_result is not None:
                    gesture_engine.draw(frame, gesture_result)
                draw_overlay(frame, boxes, fps, face_present, link, last_action,
                             detector.describe, gesture_name=gesture_name,
                             auth_faces=auth_faces, auth_status=auth_status)
                cv2.imshow(WINDOW_NAME, frame)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break

    except KeyboardInterrupt:
        print("\n[i] 收到 Ctrl+C，退出")
    finally:
        try:
            voice.stop()
            link.send("LED_OFF")   # 退出时复位指示灯
            if BUZZER_ENABLED:
                link.send("MUTE")  # 退出时停止蜂鸣器
            time.sleep(0.1)
            link.close()
        except Exception:
            pass
        cap.release()
        detector.close()
        if gesture_engine is not None:
            gesture_engine.close()
        if show_window:
            cv2.destroyAllWindows()

    print("[i] 已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
