# -*- coding: utf-8 -*-
"""语音识别工作线程。

主循环（视频）不能阻塞，所以录音 + 识别全部放在后台线程：
    listen()  ->  识别成文字  ->  放入 queue  ->  主线程取出后决定发什么串口指令

依赖：SpeechRecognition（录音调度）+ PyAudio（真正打开麦克风）。
识别引擎默认 Google Web Speech（需要联网），中文用 language="zh-CN"。
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Optional


class VoiceWorker(threading.Thread):
    """后台监听虚拟麦克风，把识别到的文本塞进 event_queue。"""

    def __init__(
        self,
        event_queue: "queue.Queue[str]",
        mic_index: Optional[int] = None,
        language: str = "zh-CN",
        listen_timeout: float = 1.0,
        phrase_time_limit: float = 4.0,
        ambient_adjust: float = 1.0,
        energy_threshold: Optional[int] = None,
        pause_threshold: float = 0.7,
    ) -> None:
        super().__init__(name="voice-worker", daemon=True)
        self._queue = event_queue
        self.mic_index = mic_index
        self.language = language
        self.listen_timeout = float(listen_timeout)
        self.phrase_time_limit = float(phrase_time_limit)
        self.ambient_adjust = float(ambient_adjust)
        self.energy_threshold = energy_threshold
        self.pause_threshold = float(pause_threshold)

        self._stop_event = threading.Event()
        self.ready_event = threading.Event()
        self.error: Optional[str] = None  # 致命错误（麦克风打不开等），主线程读取后提示

    # -- 生命周期 ---------------------------------------------------------
    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:  # noqa: C901 (线程主体，读起来线性)
        try:
            import speech_recognition as sr
        except Exception as exc:
            self.error = f"未安装 SpeechRecognition（{exc}），语音功能关闭"
            print(f"[语音] {self.error}")
            return

        recognizer = sr.Recognizer()
        recognizer.pause_threshold = self.pause_threshold
        if self.energy_threshold is not None:
            recognizer.energy_threshold = int(self.energy_threshold)
            recognizer.dynamic_energy_threshold = False

        try:
            microphone = sr.Microphone(device_index=self.mic_index)
        except Exception as exc:
            self.error = f"打开麦克风失败（索引 {self.mic_index}）：{exc}"
            print(f"[语音] {self.error}，请运行 python device_probe.py 确认麦克风索引")
            return

        try:
            with microphone as source:
                device_name = self._device_name(sr, self.mic_index)
                print(f"[语音] 麦克风就绪: [{self.mic_index}] {device_name}")
                if self.ambient_adjust > 0:
                    print(f"[语音] 正在校准环境噪声（{self.ambient_adjust:.1f}s），请保持安静…")
                    recognizer.adjust_for_ambient_noise(source, duration=self.ambient_adjust)
                print(f"[语音] 开始监听（{self.language}），请说指令…")
                self.ready_event.set()

                while not self._stop_event.is_set():
                    try:
                        audio = recognizer.listen(
                            source,
                            timeout=self.listen_timeout,
                            phrase_time_limit=self.phrase_time_limit,
                        )
                    except sr.WaitTimeoutError:
                        continue  # 这段时间没人说话，正常现象
                    except Exception as exc:
                        self.error = f"录音中断: {exc}"
                        print(f"[语音] {self.error}")
                        break

                    try:
                        text = recognizer.recognize_google(audio, language=self.language)
                    except sr.UnknownValueError:
                        continue  # 有声音但不是可识别语音
                    except sr.RequestError as exc:
                        print(f"[语音] 识别服务不可用（需联网）: {exc}")
                        time.sleep(2.0)
                        continue

                    text = (text or "").strip()
                    if not text:
                        continue
                    print(f"[语音] 听到: {text}")
                    try:
                        self._queue.put_nowait(text)
                    except queue.Full:
                        print("[语音] 事件队列已满，丢弃一条识别结果")
        except Exception as exc:  # 设备被独占 / 驱动异常等
            self.error = f"麦克风工作异常: {exc}"
            print(f"[语音] {self.error}")
        finally:
            self._stop_event.set()

    @staticmethod
    def _device_name(sr, index: Optional[int]) -> str:
        """把索引翻译成设备名，方便现场确认。"""
        try:
            names = sr.Microphone.list_microphone_names()
            if index is None:
                return "系统默认输入设备"
            return names[index] if 0 <= index < len(names) else "未知设备"
        except Exception:
            return "未知设备"
