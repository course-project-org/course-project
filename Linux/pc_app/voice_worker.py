# -*- coding: utf-8 -*-
"""语音识别工作线程。

主循环（视频）不能阻塞，所以录音 + 识别全部放在后台线程：
    listen()  ->  识别成文字  ->  放入 queue  ->  主线程取出后决定发什么串口指令

依赖：SpeechRecognition（录音调度）+ PyAudio（真正打开麦克风）。
识别引擎：
    vosk    离线识别（默认优先，模型放在 models/vosk-model-small-cn-0.22，无需联网）
    google  Google Web Speech 在线识别（需要联网，作为回退）
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from typing import Optional

_DEFAULT_VOSK_MODEL = "models/vosk-model-small-cn-0.22"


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
        engine: str = "auto",
        vosk_model_dir: Optional[str] = None,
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
        self.engine = (engine or "auto").lower()
        self.vosk_model_dir = vosk_model_dir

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

        engine = self.engine
        model_path = self._resolve_vosk_model()
        if engine == "auto":
            engine = "vosk" if model_path else "google"
            if not model_path:
                print("[语音] 未找到 Vosk 离线模型，回退 Google 在线识别（需要联网）")
        if engine == "vosk" and not model_path:
            self.error = "找不到 Vosk 离线模型（models/vosk-model-small-cn-0.22）"
            print(f"[语音] {self.error}")
            return
        if engine == "vosk":
            self._run_vosk(sr, model_path)
        else:
            self._run_google(sr)

    # -- 离线 Vosk 引擎 ---------------------------------------------------
    def _run_vosk(self, sr, model_path: str) -> None:
        try:
            import audioop
            import pyaudio
            import vosk
        except Exception as exc:
            self.error = f"缺少语音依赖（{exc}），语音功能关闭"
            print(f"[语音] {self.error}")
            return

        vosk.SetLogLevel(-1)
        try:
            model = vosk.Model(model_path)
        except Exception as exc:
            self.error = f"加载 Vosk 模型失败：{exc}"
            print(f"[语音] {self.error}")
            return

        pa = pyaudio.PyAudio()
        try:
            if self.mic_index is None:
                device_info = pa.get_default_input_device_info()
            else:
                device_info = pa.get_device_info_by_index(int(self.mic_index))
            rate = int(device_info.get("defaultSampleRate", 48000))
            # 有些笔记本的麦克风阵列只有按原生采样率才能录到声音（直接开 16000 几乎静音），
            # 所以统一按原生采样率录，再重采样到 16000 喂给 Vosk。
            chunk = max(1024, int(rate * 0.25))
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=rate,
                input=True,
                input_device_index=int(device_info["index"]),
                frames_per_buffer=chunk,
            )
        except Exception as exc:
            pa.terminate()
            self.error = f"打开麦克风失败（索引 {self.mic_index}）：{exc}"
            print(f"[语音] {self.error}，请运行 python device_probe.py 确认麦克风索引")
            return

        try:
            recognizer = vosk.KaldiRecognizer(model, 16000)
            print(f"[语音] 引擎: Vosk 离线识别（模型 {os.path.basename(model_path)}）")
            print(f"[语音] 麦克风就绪: [{device_info['index']}] {device_info['name']} @ {rate}Hz")
            if self.ambient_adjust > 0:
                print(f"[语音] 环境噪声适应（{self.ambient_adjust:.1f}s），请保持安静…")
                time.sleep(self.ambient_adjust)
            print(f"[语音] 开始监听（{self.language}），请说指令…")
            self.ready_event.set()

            resample_state = None
            last_partial = ""
            while not self._stop_event.is_set():
                try:
                    data = stream.read(chunk, exception_on_overflow=False)
                except Exception as exc:
                    self.error = f"录音中断: {exc}"
                    print(f"[语音] {self.error}")
                    break
                if not data:
                    continue
                if rate != 16000:
                    data, resample_state = audioop.ratecv(data, 2, 1, rate, 16000, resample_state)
                if recognizer.AcceptWaveform(data):
                    text = json.loads(recognizer.Result()).get("text", "")
                    last_partial = ""
                else:
                    partial = json.loads(recognizer.PartialResult()).get("partial", "")
                    if partial and partial != last_partial:
                        last_partial = partial
                        print(f"[语音] 识别中: {partial.replace(' ', '')}")
                    continue

                text = (text or "").replace(" ", "").strip()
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
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
            try:
                pa.terminate()
            except Exception:
                pass

    # -- 在线 Google 引擎（回退） -----------------------------------------
    def _run_google(self, sr) -> None:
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
                print(f"[语音] 引擎: Google 在线识别（{self.language}）")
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

    # -- 工具 -------------------------------------------------------------
    def _resolve_vosk_model(self) -> Optional[str]:
        """定位 Vosk 模型目录，找不到返回 None。"""
        try:
            import vosk  # noqa: F401
        except Exception:
            return None
        base = os.path.dirname(os.path.abspath(__file__))
        candidates = []
        if self.vosk_model_dir:
            candidates.append(self.vosk_model_dir)
        candidates.append(_DEFAULT_VOSK_MODEL)
        for path in candidates:
            full = path if os.path.isabs(path) else os.path.join(base, path)
            if os.path.isdir(full) and os.path.isdir(os.path.join(full, "conf")):
                return full
        return None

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
