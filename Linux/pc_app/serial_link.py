# -*- coding: utf-8 -*-
"""串口连接封装：按行发指令、后台读取 ESP32 回执。

约定的报文格式（ASCII，\n 结尾）：
    PC -> ESP32 : LED_ON\n / LED_OFF\n / BLINK[:n]\n / BEEP[:n]\n / ALARM\n / MUTE\n /
                  FACE\n / FACE_LOST\n / STATUS\n / PING\n
    ESP32 -> PC : ACK:<指令>[:附加]\n / ERR:<原因>[:指令]\n / STATE:...\n / PONG\n
"""

from __future__ import annotations

import threading
import time
from typing import Optional


class SerialLinkError(RuntimeError):
    """串口打不开或不可用。"""


class SerialLink:
    def __init__(
        self,
        port: str,
        baudrate: int = 115200,
        echo: bool = True,
        boot_wait: float = 1.5,
    ) -> None:
        self.port = port
        self.baudrate = int(baudrate)
        self.echo = echo
        self.last_reply: Optional[str] = None

        self._lock = threading.Lock()
        self._reader: Optional[threading.Thread] = None
        self._closing = threading.Event()

        try:
            import serial
        except Exception as exc:
            raise SerialLinkError(
                f"未安装 pyserial（{exc}），执行: python -m pip install pyserial"
            ) from exc

        try:
            self._ser = serial.Serial(port=self.port, baudrate=self.baudrate, timeout=0.2)
        except Exception as exc:
            raise SerialLinkError(
                f"打开串口 {self.port} 失败：{exc}\n"
                "排查：1) 设备管理器/Arduino IDE 确认端口号；"
                "2) 关闭占用该端口的串口监视器或其他程序；"
                "3) 确认已安装 CP210x / CH340 驱动"
            ) from exc

        # 不让 pyserial 通过 DTR/RTS 触发 ESP32 复位，避免刚连上就重启导致命令丢失
        try:
            self._ser.dtr = False
            self._ser.rts = False
        except Exception:
            pass

        time.sleep(max(0.0, boot_wait))

    # -- 发送 -------------------------------------------------------------
    def send(self, command: str) -> bool:
        """发送一条指令（自动补 \\n）。返回是否成功写出。"""
        command = (command or "").strip()
        if not command:
            return False
        payload = (command + "\n").encode("ascii", "ignore")
        with self._lock:
            try:
                if not self._ser.is_open:
                    return False
                self._ser.write(payload)
                self._ser.flush()
            except Exception as exc:
                print(f"[串口] 发送失败: {exc}")
                return False
        print(f"[PC -> ESP32] {command}")
        return True

    # -- 接收 -------------------------------------------------------------
    def start_reader(self) -> None:
        """启动后台读线程，持续打印 ESP32 的回执。"""
        if self._reader and self._reader.is_alive():
            return
        self._closing.clear()
        self._reader = threading.Thread(target=self._read_loop, name="serial-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        while not self._closing.is_set():
            try:
                raw = self._ser.readline()
            except Exception as exc:
                if not self._closing.is_set():
                    print(f"[串口] 读取失败: {exc}")
                return
            if not raw:
                continue
            line = raw.decode("ascii", "replace").strip()
            if not line:
                continue
            self.last_reply = line
            if self.echo:
                print(f"[ESP32] {line}")

    def handshake(self, timeout: float = 5.0, interval: float = 0.8) -> bool:
        """反复发 PING 等 PONG，快速判断固件/波特率/接线是否正常。

        ESP32 刚打开串口时可能还在启动，所以这里重发几次而不是只发一次。
        """
        deadline = time.time() + timeout
        next_ping = 0.0
        while time.time() < deadline:
            if time.time() >= next_ping:
                self.send("PING")
                next_ping = time.time() + interval
            if self.last_reply and "PONG" in self.last_reply:
                print("[串口] ESP32 已响应（PONG）")
                return True
            time.sleep(0.05)
        print(
            "[串口] 未收到 PONG：请确认 1) 已烧录 esp32_serial_controller.ino；"
            "2) 波特率一致（115200）；3) 端口选了 ESP32 而不是别的串口设备"
        )
        return False

    # -- 关闭 -------------------------------------------------------------
    def close(self) -> None:
        self._closing.set()
        try:
            if self._ser and self._ser.is_open:
                self._ser.close()
        except Exception:
            pass

    @property
    def is_open(self) -> bool:
        try:
            return bool(self._ser and self._ser.is_open)
        except Exception:
            return False
