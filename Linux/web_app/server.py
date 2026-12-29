# -*- coding: utf-8 -*-
"""网页端服务：提供仪表盘静态页面、状态/日志 API、MJPEG 预览与串口控制。"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

import numpy as np

WEB_DIR = Path(__file__).resolve().parent
PC_APP_DIR = WEB_DIR.parent / "pc_app"
STATIC_DIR = WEB_DIR / "static"

from runtime import WebRuntime  # noqa: E402
from serial_hub import SerialHub  # noqa: E402
import main as cfg  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

SCREENSHOT_DIR = Path(cfg.STRANGER_SNAPSHOT_DIR)
COMMAND_RE = re.compile(
    r"^(LED_ON|LED_OFF|ALARM|MUTE|STATUS|PING|FACE|FACE_LOST|BLINK(:\d{1,2})?|BEEP(:\d{1,2})?)$"
)


# ---------------------------------------------------------------------------
# 数据整理
# ---------------------------------------------------------------------------

def get_face_info() -> dict:
    """读取白名单模板文件信息（不加载模型，仅统计人数/样本/更新时间）。"""
    owner_dir = Path(cfg.FACE_AUTH_OWNER_DIR)
    if not owner_dir.is_absolute():
        owner_dir = PC_APP_DIR / owner_dir
    members = []
    total_samples = 0
    if owner_dir.is_dir():
        for path in sorted(owner_dir.glob("*.npy")):
            if path.name == "owner.npy":
                name, default = "默认机主", True
            elif path.name.startswith("owner_") and path.name.endswith(".npy"):
                name, default = path.name[len("owner_"):-len(".npy")], False
            else:
                continue
            try:
                stat = path.stat()
                data = np.load(path)
                samples = 1 if data.ndim == 1 else int(data.shape[0])
                dim = int(data.shape[-1]) if data.ndim >= 1 else 0
            except Exception as exc:
                members.append({
                    "name": name, "default": default, "file": path.name,
                    "samples": 0, "dim": 0, "size": 0, "size_text": "-",
                    "updated": "-", "error": str(exc),
                })
                continue
            total_samples += samples
            members.append({
                "name": name,
                "default": default,
                "file": path.name,
                "samples": samples,
                "dim": dim,
                "size": stat.st_size,
                "size_text": f"{stat.st_size / 1024:.1f} KB",
                "updated": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    model_dir = Path(cfg.FACE_AUTH_MODEL_DIR)
    if not model_dir.is_absolute():
        model_dir = PC_APP_DIR / model_dir
    return {
        "members": members,
        "total_members": len(members),
        "total_samples": total_samples,
        "threshold": cfg.FACE_AUTH_THRESHOLD,
        "timeout": cfg.FACE_AUTH_TIMEOUT,
        "owner_dir": str(owner_dir),
        "engine_found": (model_dir / cfg.FACE_AUTH_DETECT_MODEL).is_file()
        and (model_dir / cfg.FACE_AUTH_RECOGNIZE_MODEL).is_file(),
    }


def list_screenshots() -> list:
    if not SCREENSHOT_DIR.is_dir():
        return []
    items = []
    for path in sorted(SCREENSHOT_DIR.glob("stranger_alarm_*.jpg"),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append({
            "name": path.name,
            "url": "/screenshots/" + quote(path.name),
            "size": stat.st_size,
            "size_text": f"{stat.st_size / 1024:.1f} KB",
            "timestamp": stat.st_mtime,
            "time": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return items


def voice_groups() -> list:
    groups: dict = {}
    for keyword, command in cfg.VOICE_COMMANDS.items():
        groups.setdefault(command, []).append(keyword)
    order = ["LED_ON", "LED_OFF", "BLINK", "STATUS", "ALARM", "MUTE"]
    commands = order + [cmd for cmd in groups if cmd not in order]
    return [{"command": cmd, "keywords": groups[cmd]} for cmd in commands if cmd in groups]


def gesture_info() -> list:
    result = []
    for gesture, command in cfg.GESTURE_ACTIONS.items():
        extra = list(cfg.GESTURE_EXTRA_COMMANDS.get(gesture, ())) if cfg.BUZZER_ENABLED else []
        result.append({"gesture": gesture, "command": command, "extra": extra})
    return result


# ---------------------------------------------------------------------------
# HTTP 处理
# ---------------------------------------------------------------------------

class WebHandler(BaseHTTPRequestHandler):
    server_version = "ESP32Web/1.0"

    def log_message(self, fmt, *args):  # 抑制默认访问日志刷屏
        return

    # -- 基础响应 ---------------------------------------------------------
    def _send_json(self, data, code: int = 200) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_file(self, path: Path, content_type: str = "") -> None:
        try:
            data = path.read_bytes()
        except OSError:
            self._send_json({"ok": False, "error": "文件不存在"}, 404)
            return
        if not content_type:
            content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript", "application/json"
        ):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 2_000_000:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    @property
    def ctx(self):
        return self.server.ctx

    # -- GET --------------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html")
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            candidate = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in candidate.parents and candidate != STATIC_DIR.resolve():
                self._send_json({"ok": False, "error": "非法路径"}, 403)
                return
            self._send_file(candidate)
            return
        if path.startswith("/screenshots/"):
            name = path[len("/screenshots/"):]
            if Path(name).name != name:
                self._send_json({"ok": False, "error": "非法路径"}, 403)
                return
            self._send_file(SCREENSHOT_DIR / name, "image/jpeg")
            return
        if path == "/api/state":
            try:
                since = int((query.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            self._handle_state(since)
            return
        if path == "/api/status":
            self._send_json({
                "serial": self.ctx.hub.status(),
                "runtime": self.ctx.runtime.get_status(),
            })
            return
        if path == "/api/face_info":
            self._send_json(get_face_info())
            return
        if path == "/api/screenshots":
            self._send_json({"screenshots": list_screenshots()})
            return
        if path == "/api/stream":
            self._handle_stream()
            return
        self._send_json({"ok": False, "error": "未找到接口"}, 404)

    def _handle_state(self, since: int) -> None:
        hub = self.ctx.hub
        runtime = self.ctx.runtime
        self._send_json({
            "ok": True,
            "serial": hub.status(),
            "runtime": runtime.get_status(),
            "faces_info": get_face_info(),
            "screenshots": list_screenshots(),
            "voice_commands": voice_groups(),
            "gesture_actions": gesture_info(),
            "logs": hub.logs_since(since),
            "log_id": hub.latest_log_id(),
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })

    def _handle_stream(self):
        runtime = self.ctx.runtime
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Connection", "close")
        self.end_headers()
        last_seq = -1
        while not self.ctx.shutdown_event.is_set():
            jpeg = runtime.latest_jpeg()
            seq = runtime.frame_seq()
            if jpeg is None or seq == last_seq:
                time.sleep(0.04)
                continue
            last_seq = seq
            try:
                header = (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpeg)).encode() + b"\r\n\r\n"
                )
                self.wfile.write(header)
                self.wfile.write(jpeg)
                self.wfile.write(b"\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                break

    # -- POST -------------------------------------------------------------
    def do_POST(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        data = self._read_json()

        if path == "/api/command":
            self._handle_command(data)
            return
        if path == "/api/voice":
            self._handle_voice(data)
            return
        if path == "/api/gesture":
            self._handle_gesture(data)
            return
        if path == "/api/serial/reconnect":
            ok = self.ctx.hub.reconnect()
            self._send_json({"ok": ok, "serial": self.ctx.hub.status()})
            return
        self._send_json({"ok": False, "error": "未找到接口"}, 404)

    def _send_command(self, command: str, event_text: str = ""):
        hub = self.ctx.hub
        if not hub.connected:
            self._send_json({"ok": False, "error": "串口未连接"}, 503)
            return
        if event_text:
            hub.add_log("event", event_text)
        if hub.send(command):
            self._send_json({"ok": True, "command": command})
        else:
            self._send_json({"ok": False, "error": "发送失败"}, 500)

    def _handle_command(self, data: dict) -> None:
        command = str(data.get("command", "")).strip().upper()
        if not COMMAND_RE.match(command):
            self._send_json({"ok": False, "error": f"不支持的指令：{command}"}, 400)
            return
        if command.startswith("BLINK:") or command.startswith("BEEP:"):
            try:
                value = int(command.split(":", 1)[1])
            except ValueError:
                value = 0
            if value < 1 or value > 20:
                self._send_json({"ok": False, "error": "次数范围应为 1~20"}, 400)
                return
        self._send_command(command)

    def _handle_voice(self, data: dict) -> None:
        text = str(data.get("text", "")).strip()
        if not text:
            self._send_json({"ok": False, "error": "请输入要识别的文本"}, 400)
            return
        command = cfg.match_voice_command(text)
        if not command:
            self._send_json({"ok": False, "matched": False, "text": text,
                             "error": f"“{text}”未匹配到指令"})
            return
        self._send_command(
            command,
            event_text=f"网页语音测试 “{text}” -> {command}",
        )

    def _handle_gesture(self, data: dict) -> None:
        gesture = str(data.get("gesture", "")).strip().lower()
        command = cfg.GESTURE_ACTIONS.get(gesture)
        if not command:
            self._send_json({"ok": False, "error": f"不支持的手势：{gesture}"}, 400)
            return
        extra = (cfg.GESTURE_EXTRA_COMMANDS.get(gesture, ()) if cfg.BUZZER_ENABLED else ())
        hub = self.ctx.hub
        if not hub.connected:
            self._send_json({"ok": False, "error": "串口未连接"}, 503)
            return
        commands = [command, *extra]
        hub.add_log("event", f"网页手势测试 {gesture} -> {'+'.join(commands)}")
        for cmd in commands:
            hub.send(cmd)
        self._send_json({"ok": True, "gesture": gesture, "commands": commands})


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ESP32 智能安防网页端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--camera", type=int, default=cfg.CAMERA_INDEX)
    parser.add_argument("--mic", type=int, default=cfg.MIC_INDEX)
    parser.add_argument("--serial", default=cfg.SERIAL_PORT)
    parser.add_argument("--no-voice", action="store_true", help="不启动麦克风监听")
    args = parser.parse_args(argv)

    hub = SerialHub(args.serial, cfg.BAUD_RATE)
    runtime = WebRuntime(
        hub, camera_index=args.camera, mic_index=args.mic,
        enable_voice=not args.no_voice,
    )
    shutdown_event = threading.Event()
    server = WebServer((args.host, args.port), WebHandler)
    server.ctx = SimpleNamespace(hub=hub, runtime=runtime, shutdown_event=shutdown_event)

    runtime.start()
    url = f"http://{args.host}:{args.port}"
    print("=" * 62)
    print(f"  ESP32 智能安防网页端已启动：{url}")
    print(f"  串口 {args.serial} | 摄像头 {args.camera} | 麦克风 {args.mic}")
    print("  按 Ctrl+C 退出")
    print("=" * 62)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\n[i] 正在退出网页端…")
    finally:
        shutdown_event.set()
        runtime.stop()
        hub.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
