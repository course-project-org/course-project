# -*- coding: utf-8 -*-
"""Web 端串口集线器：线程安全发送指令、记录日志并解析 ESP32 状态。"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional


class SerialHub:
    def __init__(self, port: str, baudrate: int = 115200) -> None:
        self.port = port
        self.baudrate = int(baudrate)
        self.connected = False
        self.error = ""
        self.last_reply = ""
        self.state: Dict[str, int] = {"LED": 0, "BLINK": 0, "BEEP": 0, "UPTIME": 0}
        self._lock = threading.RLock()
        self._ser = None
        self._reader: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._logs: deque = deque(maxlen=500)
        self._next_log_id = 1
        self.connect()

    # -- 日志 -------------------------------------------------------------
    def add_log(self, kind: str, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            entry = {"id": self._next_log_id, "time": stamp, "kind": kind, "text": text}
            self._next_log_id += 1
            self._logs.append(entry)
        print(f"[{stamp}][{kind}] {text}")

    def logs_since(self, since: int = 0) -> List[dict]:
        with self._lock:
            return [item for item in self._logs if item["id"] > int(since)]

    def latest_log_id(self) -> int:
        with self._lock:
            return self._next_log_id - 1

    # -- 连接 -------------------------------------------------------------
    def connect(self) -> bool:
        self.close()
        self._stop_event = threading.Event()
        try:
            import serial
        except Exception as exc:
            self._set_error(f"未安装 pyserial：{exc}")
            return False
        try:
            ser = serial.Serial(port=self.port, baudrate=self.baudrate, timeout=0.2)
            try:
                ser.dtr = False
                ser.rts = False
            except Exception:
                pass
        except Exception as exc:
            self._set_error(f"打开串口 {self.port} 失败：{exc}")
            return False
        with self._lock:
            self._ser = ser
            self.connected = True
            self.error = ""
        self.add_log("event", f"串口已连接 {self.port} @ {self.baudrate}")
        self._reader = threading.Thread(
            target=self._read_loop, args=(ser, self._stop_event), name="web-serial-reader", daemon=True
        )
        self._reader.start()
        time.sleep(0.5)
        self.send("PING")
        return True

    def _set_error(self, message: str) -> None:
        with self._lock:
            self.connected = False
            self.error = message
        self.add_log("error", message)

    def reconnect(self) -> bool:
        self.add_log("event", "正在重新连接串口…")
        return self.connect()

    # -- 发送 -------------------------------------------------------------
    def send(self, command: str) -> bool:
        command = (command or "").strip()
        if not command:
            return False
        with self._lock:
            ser = self._ser
            if not self.connected or ser is None:
                self.add_log("error", f"串口未连接，无法发送 {command}")
                return False
            try:
                ser.write((command + "\n").encode("ascii", "ignore"))
                ser.flush()
            except Exception as exc:
                self.add_log("error", f"串口发送失败 {command}：{exc}")
                return False
        self.add_log("tx", command)
        return True

    # -- 接收 -------------------------------------------------------------
    def _read_loop(self, ser, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                raw = ser.readline()
            except Exception as exc:
                if not stop_event.is_set():
                    with self._lock:
                        self.connected = False
                        self.error = f"串口读取失败：{exc}"
                    self.add_log("error", self.error)
                return
            if not raw:
                continue
            line = raw.decode("ascii", "replace").strip()
            if not line:
                continue
            self._handle_line(line)

    def _handle_line(self, line: str) -> None:
        with self._lock:
            self.last_reply = line
        self.add_log("rx", line)
        if line.startswith("STATE:"):
            parsed: Dict[str, int] = {}
            for part in line[len("STATE:"):].split(","):
                if "=" not in part:
                    continue
                key, value = part.split("=", 1)
                key = key.strip()
                value = value.strip()
                try:
                    parsed[key] = int(value)
                except ValueError:
                    parsed[key] = value  # type: ignore[assignment]
            with self._lock:
                self.state.update(parsed)

    # -- 关闭与状态 -------------------------------------------------------
    def close(self) -> None:
        self._stop_event.set()
        with self._lock:
            ser = self._ser
            self._ser = None
            self.connected = False
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        self._reader = None

    def status(self) -> dict:
        with self._lock:
            return {
                "port": self.port,
                "baudrate": self.baudrate,
                "connected": self.connected,
                "error": self.error,
                "last_reply": self.last_reply,
                "state": dict(self.state),
            }
