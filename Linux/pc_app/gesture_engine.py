# -*- coding: utf-8 -*-
"""手势识别引擎：MediaPipe Hands + 几何规则分类。

支持的手势
----------
- pinch : 拇指与食指指尖捏合，其余三指伸直（OK 手势）-> 默认开灯
- fist  : 五指握拳                                     -> 默认关灯
- open  : 五指张开（仅显示，不触发指令）
- other : 手在画面里但手势不属于以上几类（不触发）
- none  : 画面里没有手

防误触
------
1. 连续 ``stable_frames`` 帧识别为同一手势才确认。
2. 一次触发后必须松手换手势才能再次触发同一手势，避免一直捏着反复发指令。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cv2
import numpy as np


class GestureEngineError(RuntimeError):
    """手势识别不可用（缺 mediapipe 或接口不兼容）。"""


GESTURE_TRIGGERABLE = ("pinch", "fist")


@dataclass
class GestureResult:
    """单帧手势识别结果。"""

    name: str = "none"                       # none / pinch / fist / open / other
    triggered: bool = False                  # 本帧是否触发一次指令
    points: List[Tuple[int, int]] = field(default_factory=list)
    connections: Tuple[Tuple[int, int], ...] = ()


class HandGestureEngine:
    """MediaPipe Hands 手势识别。"""

    def __init__(
        self,
        max_num_hands: int = 1,
        min_detection_confidence: float = 0.6,
        min_tracking_confidence: float = 0.6,
        stable_frames: int = 3,
        cooldown: float = 1.0,
        model_complexity: int = 0,
    ) -> None:
        try:
            import mediapipe as mp
        except Exception as exc:
            raise GestureEngineError(
                "mediapipe 不可用（%s）。执行 `python -m pip install mediapipe==0.10.21`" % exc
            ) from exc

        try:
            hands_module = mp.solutions.hands
        except AttributeError as exc:
            raise GestureEngineError(
                "当前 mediapipe 没有 solutions.hands 接口，"
                '请安装：python -m pip install "mediapipe==0.10.21"'
            ) from exc

        self._hands_module = hands_module
        self._hands = hands_module.Hands(
            static_image_mode=False,
            max_num_hands=int(max_num_hands),
            model_complexity=int(model_complexity),
            min_detection_confidence=float(min_detection_confidence),
            min_tracking_confidence=float(min_tracking_confidence),
        )
        self.stable_frames = max(1, int(stable_frames))
        self.cooldown = max(0.0, float(cooldown))

        self._candidate = "none"
        self._stable_count = 0
        self._last_trigger = 0.0
        self._fired_gesture: Optional[str] = None

    # ------------------------------------------------------------------
    # 分类
    # ------------------------------------------------------------------
    @staticmethod
    def _classify(points: List[Tuple[int, int]]) -> str:
        """根据 21 个手部关键点判断手势。"""
        if len(points) < 21:
            return "none"

        def dist(a: int, b: int) -> float:
            return math.hypot(points[a][0] - points[b][0], points[a][1] - points[b][1])

        wrist = 0
        scale = dist(wrist, 9)  # 手腕 -> 中指根，作为手掌尺度
        if scale < 1.0:
            return "other"

        def extended(tip: int, pip: int) -> bool:
            return dist(tip, wrist) > dist(pip, wrist) * 1.15

        index_ext = extended(8, 6)
        middle_ext = extended(12, 10)
        ring_ext = extended(16, 14)
        pinky_ext = extended(20, 18)
        pinch_dist = dist(4, 8)

        # 捏合：拇指与食指靠近，且中指/无名指/小指大部分伸直
        other_extended = int(middle_ext) + int(ring_ext) + int(pinky_ext)
        if pinch_dist < 0.5 * scale and other_extended >= 2:
            return "pinch"
        # 握拳：四指全部弯曲
        if not any((index_ext, middle_ext, ring_ext, pinky_ext)):
            return "fist"
        # 张开手掌
        if all((index_ext, middle_ext, ring_ext, pinky_ext)):
            return "open"
        return "other"

    # ------------------------------------------------------------------
    # 主接口
    # ------------------------------------------------------------------
    def process(self, frame: np.ndarray) -> GestureResult:
        """输入 BGR 整帧，返回本帧手势结果（含防抖后的触发标记）。"""
        if frame is None or frame.size == 0:
            return GestureResult()

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        result = self._hands.process(np.ascontiguousarray(rgb))
        hand_landmarks = getattr(result, "multi_hand_landmarks", None)
        if not hand_landmarks:
            self._candidate = "none"
            self._stable_count = 0
            self._fired_gesture = None
            return GestureResult()

        h, w = frame.shape[:2]
        landmarks = hand_landmarks[0].landmark
        points = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
        name = self._classify(points)

        # 连续帧稳定计数
        if name == self._candidate:
            self._stable_count += 1
        else:
            self._candidate = name
            self._stable_count = 1

        # 松手（换了手势）后才允许再次触发同一手势
        if name != self._fired_gesture:
            self._fired_gesture = None

        now = time.time()
        triggered = False
        if (
            name in GESTURE_TRIGGERABLE
            and self._stable_count >= self.stable_frames
            and self._fired_gesture is None
            and (now - self._last_trigger) >= self.cooldown
        ):
            triggered = True
            self._last_trigger = now
            self._fired_gesture = name

        return GestureResult(
            name=name,
            triggered=triggered,
            points=points,
            connections=tuple(self._hands_module.HAND_CONNECTIONS),
        )

    def draw(self, frame: np.ndarray, result: GestureResult) -> None:
        """在画面上绘制手部骨架与当前手势名称。"""
        if not result.points:
            return
        for a, b in result.connections:
            if a < len(result.points) and b < len(result.points):
                cv2.line(frame, result.points[a], result.points[b], (0, 200, 255), 1, cv2.LINE_AA)
        for x, y in result.points:
            cv2.circle(frame, (x, y), 3, (0, 255, 255), -1, cv2.LINE_AA)
        color = (0, 220, 0) if result.name == "pinch" else (0, 140, 255) if result.name == "fist" else (200, 200, 200)
        x0 = max(5, min(p[0] for p in result.points))
        y0 = max(20, min(p[1] for p in result.points) - 10)
        cv2.putText(frame, f"HAND {result.name.upper()}", (x0, y0),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, f"HAND {result.name.upper()}", (x0, y0),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 1, cv2.LINE_AA)

    def close(self) -> None:
        try:
            self._hands.close()
        except Exception:
            pass
