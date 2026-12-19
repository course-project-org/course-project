# -*- coding: utf-8 -*-
"""人脸身份校验引擎：OpenCV YuNet 检测 + SFace 特征比对。

流程
----
1. YuNet 检测画面中的人脸框和 5 个关键点。
2. SFace 按关键点对齐裁剪人脸并提取 128 维特征向量。
3. 与录入的机主特征（models/face/owner.npy）算余弦相似度；
   大于等于阈值判定为机主（owner），否则为陌生人（unknown）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class FaceAuthError(RuntimeError):
    """人脸校验不可用（缺模型、缺 OpenCV 模块等）。"""


@dataclass
class AuthFace:
    """一帧中的一张人脸及其身份判定。"""

    left: int
    top: int
    right: int
    bottom: int
    score: float          # 人脸检测置信度
    similarity: float     # 与机主特征的余弦相似度（未录入机主时为 0）
    is_owner: bool

    @property
    def label(self) -> str:
        if self.is_owner:
            return f"OWNER {self.similarity:.2f}"
        return f"UNKNOWN {self.similarity:.2f}" if self.similarity > 0 else "UNKNOWN"


def _resolve(path: str) -> str:
    """相对路径按 pc_app 目录解析，绝对路径原样返回。"""
    if os.path.isabs(path):
        return path
    return os.path.join(BASE_DIR, path)


class FaceAuthEngine:
    """OpenCV YuNet + SFace 人脸身份校验。"""

    def __init__(
        self,
        model_dir: str = "models/face",
        detect_model: str = "face_detection_yunet_2023mar.onnx",
        recognize_model: str = "face_recognition_sface_2021dec.onnx",
        owner_file: str = "models/face/owner.npy",
        threshold: float = 0.40,
        score_threshold: float = 0.6,
    ) -> None:
        if not hasattr(cv2, "FaceDetectorYN") or not hasattr(cv2, "FaceRecognizerSF"):
            raise FaceAuthError(
                "当前 OpenCV 缺少 FaceDetectorYN / FaceRecognizerSF，"
                "请安装：python -m pip install opencv-contrib-python==4.11.0.86"
            )

        model_dir_abs = _resolve(model_dir)
        self.detect_model_path = (
            detect_model if os.path.isabs(detect_model) else os.path.join(model_dir_abs, detect_model)
        )
        self.recognize_model_path = (
            recognize_model
            if os.path.isabs(recognize_model)
            else os.path.join(model_dir_abs, recognize_model)
        )
        for path, desc in (
            (self.detect_model_path, "YuNet 人脸检测模型"),
            (self.recognize_model_path, "SFace 人脸识别模型"),
        ):
            if not os.path.isfile(path):
                raise FaceAuthError(
                    f"缺少{desc}：{path}\n"
                    "    下载（二选一，放进 Linux/pc_app/models/face/）：\n"
                    "      https://github.com/opencv/opencv_zoo/tree/main/models/"
                    "face_detection_yunet\n"
                    "      https://github.com/opencv/opencv_zoo/tree/main/models/"
                    "face_recognition_sface"
                )

        self.threshold = float(threshold)
        self.score_threshold = float(score_threshold)
        self.owner_file = _resolve(owner_file)

        self._detector = cv2.FaceDetectorYN.create(
            self.detect_model_path, "", (320, 320), self.score_threshold, 0.3, 5000
        )
        self._recognizer = cv2.FaceRecognizerSF.create(self.recognize_model_path, "")

        self._owner_features: Optional[np.ndarray] = None
        if os.path.isfile(self.owner_file):
            try:
                data = np.load(self.owner_file).astype(np.float32)
                if data.ndim == 1:
                    data = data.reshape(1, -1)
                norms = np.linalg.norm(data, axis=1, keepdims=True)
                data = data / np.maximum(norms, 1e-6)
                if data.size:
                    self._owner_features = data
            except Exception as exc:
                print(f"[人脸校验] 读取机主特征失败（忽略）: {exc}")

    # ------------------------------------------------------------------
    # 底层检测 / 特征
    # ------------------------------------------------------------------
    def detect(self, frame: np.ndarray) -> np.ndarray:
        """返回 YuNet 原始人脸行数组（N x 15），没人脸返回空数组。"""
        if frame is None or frame.size == 0:
            return np.empty((0, 15), dtype=np.float32)
        h, w = frame.shape[:2]
        self._detector.setInputSize((w, h))
        _, faces = self._detector.detect(frame)
        if faces is None:
            return np.empty((0, 15), dtype=np.float32)
        return faces

    def feature(self, frame: np.ndarray, face_row: np.ndarray) -> np.ndarray:
        """提取并归一化单张人脸的特征向量（128 维）。"""
        aligned = self._recognizer.alignCrop(frame, face_row)
        feat = self._recognizer.feature(aligned).reshape(-1).astype(np.float32)
        norm = float(np.linalg.norm(feat))
        if norm > 1e-6:
            feat = feat / norm
        return feat

    @property
    def owner_loaded(self) -> bool:
        return self._owner_features is not None and len(self._owner_features) > 0

    @property
    def owner_file_exists(self) -> bool:
        return os.path.isfile(self.owner_file)

    def similarity(self, feat: np.ndarray) -> float:
        """特征与已录入机主特征的最高余弦相似度。"""
        if not self.owner_loaded:
            return 0.0
        sims = self._owner_features @ feat
        return float(np.max(sims))

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def analyze(self, frame: np.ndarray) -> List[AuthFace]:
        """检测并判定画面中所有人脸的身份，按人脸面积从大到小排序。"""
        results: List[AuthFace] = []
        for row in self.detect(frame):
            x, y, w, h = [int(round(v)) for v in row[:4]]
            score = float(row[14]) if len(row) > 14 else 0.0
            sim = 0.0
            is_owner = False
            try:
                if self.owner_loaded:
                    sim = self.similarity(self.feature(frame, row))
                    is_owner = sim >= self.threshold
            except Exception as exc:
                print(f"[人脸校验] 特征提取失败: {exc}")
            results.append(AuthFace(x, y, x + w, y + h, score, sim, is_owner))
        results.sort(key=lambda f: (f.right - f.left) * (f.bottom - f.top), reverse=True)
        return results

    def extract_largest(
        self, frame: np.ndarray
    ) -> Optional[Tuple[np.ndarray, Tuple[int, int, int, int], float]]:
        """取画面中面积最大的人脸，返回 (归一化特征, (l,t,r,b), 检测分)。"""
        faces = self.detect(frame)
        if len(faces) == 0:
            return None
        row = max(faces, key=lambda r: float(r[2]) * float(r[3]))
        x, y, w, h = [int(round(v)) for v in row[:4]]
        score = float(row[14]) if len(row) > 14 else 0.0
        return self.feature(frame, row), (x, y, x + w, y + h), score

    def close(self) -> None:
        """OpenCV DNN 对象由垃圾回收释放，这里无需特殊处理。"""
