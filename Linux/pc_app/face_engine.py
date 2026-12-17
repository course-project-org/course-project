# -*- coding: utf-8 -*-
"""人脸检测后端（可按现场环境切换）。

设计要点
--------
1. 两种后端对外接口完全一致：输入 BGR 整帧，输出整帧坐标系下的人脸框。
2. 检测前先把画面缩到 ``detect_width`` 宽，检测完再把框按比例放大回原分辨率。
   这样检测耗时基本恒定，高分辨率画面也能保持帧率（画框仍在原图上，肉眼无差别）。
3. ``face_recognition`` 依赖 dlib，Windows 上容易编译失败；``auto`` 模式下会先尝试
   它，导入失败则自动回落到 ``mediapipe``，并把原因打印出来。

后端选择（main.py 顶部 FACE_BACKEND）：
    "auto"              -> 优先 face_recognition，失败回落 mediapipe
    "face_recognition"  -> 强制使用（失败直接报错）
    "mediapipe"         -> 强制使用（失败直接报错）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np


class FaceDetectorError(RuntimeError):
    """后端不可用（缺依赖、模型加载失败等）。"""


@dataclass
class FaceBox:
    """整帧坐标系下的人脸框。"""

    left: int
    top: int
    right: int
    bottom: int
    label: str = "face"
    confidence: float = 0.0

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


# ---------------------------------------------------------------------------
# 公共逻辑：缩放 / 放大 / 裁剪
# ---------------------------------------------------------------------------

def _shrink(frame: np.ndarray, target_width: int) -> Tuple[np.ndarray, float]:
    """把画面等比缩到 target_width 宽，返回 (小图, 放大回原图的比例)。

    比例是统一的（宽高等比缩放），所以只有一个 scale。
    """
    h, w = frame.shape[:2]
    if not target_width or target_width <= 0 or w <= target_width:
        return frame, 1.0
    scale = w / float(target_width)
    new_h = max(1, int(round(h / scale)))
    small = cv2.resize(frame, (target_width, new_h), interpolation=cv2.INTER_AREA)
    return small, scale


class _BaseDetector:
    name = "base"

    def __init__(self, detect_width: int = 320, min_confidence: float = 0.5) -> None:
        self.detect_width = int(detect_width)
        self.min_confidence = float(min_confidence)

    def detect(self, frame: np.ndarray) -> List[FaceBox]:
        """输入 BGR 整帧，返回整帧坐标系的 FaceBox 列表。"""
        if frame is None or frame.size == 0:
            return []
        small, scale = _shrink(frame, self.detect_width)
        boxes = self._detect_small(small)
        if not boxes or scale == 1.0:
            return self._clamp_all(boxes, frame.shape[1], frame.shape[0])

        scaled = [
            FaceBox(
                left=int(round(b.left * scale)),
                top=int(round(b.top * scale)),
                right=int(round(b.right * scale)),
                bottom=int(round(b.bottom * scale)),
                label=b.label,
                confidence=b.confidence,
            )
            for b in boxes
        ]
        return self._clamp_all(scaled, frame.shape[1], frame.shape[0])

    @staticmethod
    def _clamp_all(boxes: Sequence[FaceBox], width: int, height: int) -> List[FaceBox]:
        out: List[FaceBox] = []
        for b in boxes:
            left = max(0, min(b.left, width - 1))
            top = max(0, min(b.top, height - 1))
            right = max(left + 1, min(b.right, width))
            bottom = max(top + 1, min(b.bottom, height))
            out.append(FaceBox(left, top, right, bottom, b.label, b.confidence))
        return out

    def _detect_small(self, small: np.ndarray) -> List[FaceBox]:
        raise NotImplementedError

    def close(self) -> None:
        """释放后端资源，默认无事可做。"""

    @property
    def describe(self) -> str:
        return f"{self.name} (detect_width={self.detect_width})"


# ---------------------------------------------------------------------------
# 后端一：face_recognition（优先，但依赖 dlib）
# ---------------------------------------------------------------------------

class FaceRecognitionDetector(_BaseDetector):
    name = "face_recognition"

    def __init__(
        self,
        detect_width: int = 320,
        min_confidence: float = 0.5,
        known_faces_dir: Optional[str] = None,
        tolerance: float = 0.5,
        upsample: int = 0,
    ) -> None:
        super().__init__(detect_width, min_confidence)
        try:
            import face_recognition  # noqa: WPS433 (延迟导入，缺依赖时才报错)
        except Exception as exc:  # ImportError / dlib DLL 加载失败 / 初始化异常
            raise FaceDetectorError(
                "face_recognition 不可用（%s）。可执行 "
                "`python -m pip install cmake dlib face_recognition`，"
                '或把 main.py 的 FACE_BACKEND 改成 "mediapipe"' % exc
            ) from exc

        self._fr = face_recognition
        self._tolerance = float(tolerance)
        self._upsample = int(upsample)
        self._known_encodings: List[np.ndarray] = []
        self._known_names: List[str] = []
        if known_faces_dir:
            self._load_known_faces(known_faces_dir)

    def _load_known_faces(self, folder: str) -> None:
        if not os.path.isdir(folder):
            print(f"[人脸] 已知人脸目录不存在，跳过身份识别: {folder}")
            return
        for filename in sorted(os.listdir(folder)):
            if not filename.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            path = os.path.join(folder, filename)
            try:
                image = self._fr.load_image_file(path)
                encodings = self._fr.face_encodings(image)
            except Exception as exc:
                print(f"[人脸] 读取样本失败 {filename}: {exc}")
                continue
            if not encodings:
                print(f"[人脸] 样本里没检测到人脸，已跳过: {filename}")
                continue
            self._known_encodings.append(encodings[0])
            self._known_names.append(os.path.splitext(filename)[0])
        print(f"[人脸] 已载入 {len(self._known_names)} 个已知人脸: {self._known_names}")

    def _detect_small(self, small: np.ndarray) -> List[FaceBox]:
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        locations = self._fr.face_locations(
            rgb, number_of_times_to_upsample=self._upsample, model="hog"
        )
        if not locations:
            return []

        labels = ["face"] * len(locations)
        if self._known_encodings:
            try:
                encodings = self._fr.face_encodings(rgb, locations, num_jitters=1)
            except Exception as exc:
                print(f"[人脸] 特征提取失败: {exc}")
                encodings = []
            for i, encoding in enumerate(encodings):
                distances = self._fr.face_distance(self._known_encodings, encoding)
                best = int(np.argmin(distances))
                labels[i] = (
                    self._known_names[best] if distances[best] <= self._tolerance else "unknown"
                )

        boxes: List[FaceBox] = []
        for i, (top, right, bottom, left) in enumerate(locations):
            boxes.append(FaceBox(int(left), int(top), int(right), int(bottom), labels[i], 1.0))
        return boxes

    @property
    def describe(self) -> str:
        return f"face_recognition (detect_width={self.detect_width}, dlib/hog)"


# ---------------------------------------------------------------------------
# 后端二：mediapipe（Windows 上更省事，纯 wheel 安装）
# ---------------------------------------------------------------------------

class MediaPipeDetector(_BaseDetector):
    name = "mediapipe"

    def __init__(
        self,
        detect_width: int = 320,
        min_confidence: float = 0.5,
        model_selection: int = 0,
    ) -> None:
        super().__init__(detect_width, min_confidence)
        try:
            import mediapipe as mp
        except Exception as exc:
            raise FaceDetectorError(
                "mediapipe 不可用（%s）。执行 `python -m pip install mediapipe==0.10.21`" % exc
            ) from exc

        try:
            self._solutions = mp.solutions.face_detection
        except AttributeError as exc:
            raise FaceDetectorError(
                "当前 mediapipe 版本没有 solutions.face_detection 接口，"
                '请安装：python -m pip install "mediapipe==0.10.21"'
            ) from exc

        # model_selection: 0 = 近距人脸（2m 内，笔记本前置摄像头常用），1 = 远距（5m 内）
        self._detector = self._solutions.FaceDetection(
            model_selection=int(model_selection),
            min_detection_confidence=self.min_confidence,
        )

    def _detect_small(self, small: np.ndarray) -> List[FaceBox]:
        h, w = small.shape[:2]
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        result = self._detector.process(np.ascontiguousarray(rgb))
        detections = getattr(result, "detections", None)
        if not detections:
            return []

        boxes: List[FaceBox] = []
        for detection in detections:
            score = float(detection.score[0]) if detection.score else 0.0
            if score < self.min_confidence:
                continue
            rel = detection.location_data.relative_bounding_box
            left = int(rel.xmin * w)
            top = int(rel.ymin * h)
            right = int((rel.xmin + rel.width) * w)
            bottom = int((rel.ymin + rel.height) * h)
            boxes.append(FaceBox(left, top, right, bottom, "face", score))
        return boxes

    def close(self) -> None:
        try:
            self._detector.close()
        except Exception:
            pass

    @property
    def describe(self) -> str:
        return f"mediapipe (detect_width={self.detect_width})"


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------

def create_detector(
    backend: str = "auto",
    detect_width: int = 320,
    min_confidence: float = 0.5,
    model_selection: int = 0,
    known_faces_dir: Optional[str] = None,
    tolerance: float = 0.5,
    upsample: int = 0,
) -> _BaseDetector:
    """按名称创建后端；auto 时优先 face_recognition，失败回落 mediapipe。"""
    backend = (backend or "auto").strip().lower()
    errors: List[str] = []

    if backend in ("auto", "face_recognition"):
        try:
            return FaceRecognitionDetector(
                detect_width=detect_width,
                min_confidence=min_confidence,
                known_faces_dir=known_faces_dir,
                tolerance=tolerance,
                upsample=upsample,
            )
        except FaceDetectorError as exc:
            if backend == "face_recognition":
                raise
            errors.append(str(exc))

    if backend in ("auto", "mediapipe"):
        try:
            return MediaPipeDetector(
                detect_width=detect_width,
                min_confidence=min_confidence,
                model_selection=model_selection,
            )
        except FaceDetectorError as exc:
            if backend == "mediapipe":
                raise
            errors.append(str(exc))

    raise FaceDetectorError(
        "没有可用的人脸检测后端（FACE_BACKEND=%s）：\n  - %s" % (backend, "\n  - ".join(errors))
    )
