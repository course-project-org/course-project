# -*- coding: utf-8 -*-
"""网页端实时运行时：摄像头 + 人脸校验 + 手势 + 语音 + 陌生人报警截图。"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import cv2

PC_APP_DIR = Path(__file__).resolve().parents[1] / "pc_app"
if str(PC_APP_DIR) not in sys.path:
    sys.path.insert(0, str(PC_APP_DIR))
os.chdir(PC_APP_DIR)

import main as cfg  # noqa: E402
from face_auth import AuthFace, FaceAuthEngine, FaceAuthError  # noqa: E402
from gesture_engine import GestureEngineError, HandGestureEngine  # noqa: E402
from serial_hub import SerialHub  # noqa: E402
from voice_worker import VoiceWorker  # noqa: E402


def _draw_overlay(
    frame,
    auth_faces: List[AuthFace],
    gesture_result,
    gesture_engine,
    fps: float,
    auth_status: str,
    hub_state: dict,
    last_action: str,
) -> None:
    for face in auth_faces:
        color = (60, 220, 100) if face.is_owner else (40, 40, 255)
        cv2.rectangle(frame, (face.left, face.top), (face.right, face.bottom), color, 2)
        label = face.label
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        y0 = max(0, face.top - th - 8)
        cv2.rectangle(frame, (face.left, y0), (face.left + tw + 8, face.top), color, -1)
        cv2.putText(frame, label, (face.left + 4, max(12, face.top - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)

    if gesture_engine is not None and gesture_result is not None:
        gesture_engine.draw(frame, gesture_result)

    lines = [
        f"FPS {fps:4.1f}   AUTH {auth_status}",
        f"STATE LED={hub_state.get('LED', 0)} BLINK={hub_state.get('BLINK', 0)} "
        f"BEEP={hub_state.get('BEEP', 0)}",
        f"LAST {last_action or '-'}",
    ]
    y = 22
    for line in lines:
        cv2.putText(frame, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                    (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                    (235, 245, 255), 1, cv2.LINE_AA)
        y += 22


class WebRuntime:
    """后台视频/语音/识别循环，供网页端读取状态与 MJPEG 预览。"""

    def __init__(
        self,
        hub: SerialHub,
        camera_index: Optional[int] = None,
        mic_index: Optional[int] = None,
        enable_voice: bool = True,
    ) -> None:
        self.hub = hub
        self.camera_index = camera_index if camera_index is not None else cfg.CAMERA_INDEX
        self.mic_index = mic_index if mic_index is not None else cfg.MIC_INDEX
        self.enable_voice = enable_voice

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._latest_jpeg: Optional[bytes] = None
        self._frame_seq = 0
        self._last_frame_at = 0.0
        self._snapshot_changed = 0
        self._last_action = ""
        self._last_snapshot = ""
        self._camera_error = ""
        self._voice_warned = False

        self._status = {
            "running": False,
            "camera_open": False,
            "camera_error": "",
            "camera_index": self.camera_index,
            "mic_index": self.mic_index,
            "width": 0,
            "height": 0,
            "fps": 0.0,
            "auth_status": "INIT",
            "owner_verified": False,
            "current_member": "",
            "gesture": "OFF",
            "faces": [],
            "last_action": "",
            "last_snapshot": "",
            "voice_ready": False,
            "voice_error": "",
            "face_auth_ready": False,
            "gesture_ready": False,
        }

        self.face_auth_engine: Optional[FaceAuthEngine] = None
        self.gesture_engine: Optional[HandGestureEngine] = None
        self._voice: Optional[VoiceWorker] = None
        self._voice_queue: "queue.Queue[str]" = queue.Queue(maxsize=32)
        self._init_engines()

    def _init_engines(self) -> None:
        if cfg.FACE_AUTH_ENABLED:
            try:
                self.face_auth_engine = FaceAuthEngine(
                    model_dir=cfg.FACE_AUTH_MODEL_DIR,
                    detect_model=cfg.FACE_AUTH_DETECT_MODEL,
                    recognize_model=cfg.FACE_AUTH_RECOGNIZE_MODEL,
                    owner_dir=cfg.FACE_AUTH_OWNER_DIR,
                    threshold=cfg.FACE_AUTH_THRESHOLD,
                )
            except FaceAuthError as exc:
                self.hub.add_log("error", f"人脸身份校验不可用：{exc}")
        if cfg.GESTURE_ENABLED:
            try:
                self.gesture_engine = HandGestureEngine(
                    stable_frames=cfg.GESTURE_STABLE_FRAMES,
                    cooldown=cfg.GESTURE_COOLDOWN,
                )
            except GestureEngineError as exc:
                self.hub.add_log("error", f"手势识别不可用：{exc}")
        if self.enable_voice:
            self._voice = VoiceWorker(
                event_queue=self._voice_queue,
                mic_index=self.mic_index,
                language=cfg.VOICE_LANGUAGE,
                listen_timeout=cfg.VOICE_LISTEN_TIMEOUT,
                phrase_time_limit=cfg.VOICE_PHRASE_LIMIT,
                ambient_adjust=cfg.VOICE_AMBIENT_ADJUST,
                energy_threshold=cfg.VOICE_ENERGY_THRESHOLD,
                engine=cfg.VOICE_ENGINE,
                vosk_model_dir=cfg.VOSK_MODEL_DIR,
            )
            self._voice.start()
        with self._lock:
            self._status["face_auth_ready"] = self.face_auth_engine is not None
            self._status["gesture_ready"] = self.gesture_engine is not None

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._camera_loop, name="web-vision", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._voice is not None:
            self._voice.stop()
        self.hub.send("LED_OFF")
        if cfg.BUZZER_ENABLED:
            self.hub.send("MUTE")
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self.gesture_engine is not None:
            self.gesture_engine.close()
        if self._voice is not None:
            err = self._voice.error
            if err:
                self.hub.add_log("error", f"语音：{err}")

    # -- 画面读取 ---------------------------------------------------------
    def latest_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self._latest_jpeg

    def frame_seq(self) -> int:
        with self._lock:
            return self._frame_seq

    def get_status(self) -> dict:
        with self._lock:
            data = dict(self._status)
            data["faces"] = list(self._status.get("faces", []))
            data["last_action"] = self._last_action
            data["last_snapshot"] = self._last_snapshot
            data["camera_error"] = self._camera_error
            data["snapshot_changed"] = self._snapshot_changed
            if self._voice is not None:
                data["voice_ready"] = bool(self._voice.ready_event.is_set() and not self._voice.error)
                data["voice_error"] = self._voice.error or ""
            else:
                data["voice_ready"] = False
                data["voice_error"] = "已关闭"
            return data

    def _set_status(self, **kwargs) -> None:
        with self._lock:
            self._status.update(kwargs)

    # -- 截图 -------------------------------------------------------------
    def _save_snapshot(self, frame, auth_faces, gesture_result, gesture_name,
                       fps, auth_status, last_action) -> str:
        snapshot_dir = Path(cfg.STRANGER_SNAPSHOT_DIR)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        filename = f"stranger_alarm_{datetime.now():%Y%m%d_%H%M%S}.jpg"
        path = snapshot_dir / filename
        snap = frame.copy()
        _draw_overlay(snap, auth_faces, gesture_result, self.gesture_engine,
                      fps, auth_status, self.hub.state, last_action)
        if cv2.imwrite(str(path), snap):
            self.hub.add_log("event", f"陌生人报警截图已保存：{path}")
            with self._lock:
                self._last_snapshot = filename
                self._snapshot_changed += 1
            return filename
        self.hub.add_log("error", f"陌生人报警截图保存失败：{path}")
        return ""

    def _open_camera(self):
        api = (cv2.CAP_DSHOW if cfg.CAMERA_API == "dshow" and hasattr(cv2, "CAP_DSHOW")
               else cv2.CAP_ANY)
        cap = cv2.VideoCapture(self.camera_index, api)
        if not cap.isOpened():
            cap.release()
            return None
        return cap

    # -- 主循环 -----------------------------------------------------------
    def _camera_loop(self) -> None:
        self._set_status(running=True)
        cap = None
        camera_error = ""
        face_present = False
        last_face_seen = 0.0
        last_owner_seen = 0.0
        owner_was_verified = False
        stranger_alarm_active = False
        stranger_since = 0.0
        last_action = ""
        auth_faces: List[AuthFace] = []
        auth_tick = 0
        fps = 0.0
        prev_tick = cv2.getTickCount()
        failures = 0
        auth_status = "INIT"

        while not self._stop_event.is_set():
            if cap is None:
                cap = self._open_camera()
                if cap is None:
                    camera_error = (f"无法打开摄像头 {self.camera_index}（检查手机 iVCam / 索引 / 是否被占用）")
                    if camera_error != self._camera_error:
                        self.hub.add_log("error", camera_error)
                    with self._lock:
                        self._camera_error = camera_error
                        self._status["camera_open"] = False
                        self._status["camera_error"] = camera_error
                    time.sleep(1.5)
                    continue
                width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                self._camera_error = ""
                self.hub.add_log("event", f"摄像头 {self.camera_index} 已就绪 {width}x{height}")
                self._set_status(camera_open=True, camera_error="", width=width, height=height)

            ok, frame = cap.read()
            if not ok or frame is None:
                failures += 1
                if failures >= cfg.MAX_READ_FAILURES:
                    self.hub.add_log("error", "摄像头连续取帧失败，尝试重新打开")
                    cap.release()
                    cap = None
                    failures = 0
                time.sleep(0.02)
                continue
            failures = 0
            now = time.time()

            # ---- 人脸身份校验 ----
            if self.face_auth_engine is not None:
                auth_tick += 1
                if auth_tick == 1 or auth_tick % cfg.FACE_AUTH_INTERVAL == 0:
                    try:
                        auth_faces = self.face_auth_engine.analyze(frame)
                    except Exception as exc:
                        self.hub.add_log("error", f"人脸分析失败：{exc}")
            else:
                auth_faces = []

            face_detected = bool(auth_faces)
            if face_detected:
                last_face_seen = now
                if not face_present:
                    face_present = True
                    self.hub.add_log("event", f"检测到人脸 x{len(auth_faces)}")
                    self.hub.send("FACE")
            elif face_present and (now - last_face_seen) >= cfg.FACE_LOST_GRACE:
                face_present = False
                self.hub.add_log("event", "人脸消失")
                self.hub.send("FACE_LOST")

            owner_seen = any(face.is_owner for face in auth_faces)
            if owner_seen:
                last_owner_seen = now
            face_auth_required = self.face_auth_engine is not None and self.face_auth_engine.owner_loaded
            if face_auth_required:
                owner_verified = (now - last_owner_seen) <= cfg.FACE_AUTH_TIMEOUT
                owner_face = max((f for f in auth_faces if f.is_owner),
                                 key=lambda f: f.similarity, default=None)
                if owner_verified and not owner_was_verified:
                    best = owner_face.similarity if owner_face else 0.0
                    who = f"成员 {owner_face.member}" if owner_face and owner_face.member else "机主"
                    self.hub.add_log("event", f"{who}已通过人脸校验（相似度 {best:.2f}）")
                    if cfg.BEEP_ON_AUTH and cfg.BUZZER_ENABLED:
                        self.hub.send("BEEP")
                        last_action = "auth ok -> BEEP"
                elif not owner_verified and owner_was_verified:
                    self.hub.add_log("event", "白名单成员离开或超时，控制已锁定")
                    if cfg.BEEP_ON_LOCK and cfg.BUZZER_ENABLED:
                        self.hub.send("BEEP:2")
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
                owner_face = None
                auth_status = "OFF"

            current_member = ""
            if owner_face is not None:
                current_member = owner_face.member or "默认机主"

            # ---- 陌生人报警与截图 ----
            if auth_status in ("OWNER", "NONE", "OFF"):
                stranger_alarm_active = False
                stranger_since = 0.0
            elif auth_status == "UNKNOWN" and cfg.ALARM_ON_STRANGER and cfg.BUZZER_ENABLED:
                if stranger_since == 0.0:
                    stranger_since = now
                if not stranger_alarm_active and (now - stranger_since) >= cfg.STRANGER_ALARM_DELAY:
                    self.hub.add_log("event", "检测到陌生人（未通过白名单）-> ALARM")
                    self.hub.send("ALARM")
                    last_action = "stranger -> ALARM"
                    stranger_alarm_active = True
                    if cfg.STRANGER_SNAPSHOT_ENABLED:
                        self._save_snapshot(frame, auth_faces, None, "OFF",
                                            fps, auth_status, last_action)

            # ---- 手势 ----
            gesture_result = None
            gesture_name = "OFF"
            if self.gesture_engine is not None:
                try:
                    gesture_result = self.gesture_engine.process(frame)
                    gesture_name = gesture_result.name.upper()
                except Exception as exc:
                    gesture_result = None
                    gesture_name = "ERR"
                    self.hub.add_log("error", f"手势处理失败：{exc}")
                if gesture_result is not None and gesture_result.triggered:
                    g_command = cfg.GESTURE_ACTIONS.get(gesture_result.name)
                    if g_command:
                        if owner_verified:
                            extra = (cfg.GESTURE_EXTRA_COMMANDS.get(gesture_result.name, ())
                                     if cfg.BUZZER_ENABLED else ())
                            command_text = "+".join((g_command, *extra))
                            self.hub.add_log("event", f"手势 {gesture_result.name} -> {command_text}")
                            self.hub.send(g_command)
                            for extra_cmd in extra:
                                self.hub.send(extra_cmd)
                            last_action = f"gesture {gesture_result.name} -> {command_text}"
                        else:
                            self.hub.add_log("event", f"拒绝：未识别到白名单成员，忽略手势 {gesture_result.name}")

            # ---- 语音队列 ----
            if self._voice is not None:
                while True:
                    try:
                        text = self._voice_queue.get_nowait()
                    except queue.Empty:
                        break
                    command = cfg.match_voice_command(text)
                    if command:
                        if owner_verified:
                            self.hub.add_log("event", f"语音 “{text}” -> {command}")
                            self.hub.send(command)
                            last_action = f"voice -> {command}"
                        else:
                            self.hub.add_log("event", f"拒绝：未识别到白名单成员，忽略语音 “{text}”")
                    else:
                        self.hub.add_log("event", f"语音“{text}”未匹配到指令")
                if self._voice.error and not self._voice_warned:
                    self.hub.add_log("error", f"语音线程异常：{self._voice.error}")
                    self._voice_warned = True

            # ---- 帧率 / 画面编码 ----
            current_tick = cv2.getTickCount()
            elapsed = (current_tick - prev_tick) / cv2.getTickFrequency()
            prev_tick = current_tick
            if elapsed > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / elapsed) if fps else 1.0 / elapsed

            display = frame.copy()
            _draw_overlay(display, auth_faces, gesture_result, self.gesture_engine,
                          fps, auth_status, self.hub.state, last_action)
            ok_jpg, encoded = cv2.imencode(".jpg", display, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            if ok_jpg:
                with self._lock:
                    self._latest_jpeg = encoded.tobytes()
                    self._frame_seq += 1
                    self._last_frame_at = now
                    self._last_action = last_action
                    self._status.update({
                        "camera_open": True,
                        "fps": round(fps, 1),
                        "auth_status": auth_status,
                        "owner_verified": bool(owner_verified),
                        "current_member": current_member,
                        "gesture": gesture_name,
                        "faces": [
                            {"label": f.label, "is_owner": bool(f.is_owner),
                             "similarity": round(float(f.similarity), 2),
                             "member": f.member}
                            for f in auth_faces
                        ],
                    })

        if cap is not None:
            cap.release()
        self._set_status(running=False, camera_open=False)
