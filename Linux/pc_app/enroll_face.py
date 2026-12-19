# -*- coding: utf-8 -*-
"""录入白名单成员人脸特征，保存到 models/face/。

用法
----
    python enroll_face.py                 # 默认机主，保存为 models/face/owner.npy
    python enroll_face.py --auto 3        # 检测到人脸自动采集 3 张（间隔 0.6 秒）
    python enroll_face.py --auto 3 --name 张三   # 白名单成员，保存为 owner_张三.npy
    python enroll_face.py --list          # 查看当前白名单成员（不打开摄像头）
    python enroll_face.py --delete 张三   # 移除成员模板（默认机主用 --delete 默认机主）
    python enroll_face.py --camera 1      # 临时指定摄像头索引

按 q 或 Esc 取消退出。
"""

from __future__ import annotations

import argparse
import os
import time
from typing import List

import cv2
import numpy as np

from face_auth import FaceAuthEngine, FaceAuthError
from main import (
    CAMERA_API,
    CAMERA_INDEX,
    FACE_AUTH_DETECT_MODEL,
    FACE_AUTH_MODEL_DIR,
    FACE_AUTH_OWNER_DIR,
    FACE_AUTH_RECOGNIZE_MODEL,
)

WINDOW_NAME = "Enroll Face - SPACE capture / q quit"
INVALID_NAME_CHARS = '\\/:*?"<>|'


DEFAULT_MEMBER_ALIASES = ("默认机主", "owner.npy")


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="录入/管理白名单成员人脸特征（语音/手势控制前的身份注册）")
    parser.add_argument("--camera", type=int, default=CAMERA_INDEX, help="摄像头索引")
    parser.add_argument("--samples", type=int, default=3, help="按空格采集的次数，默认 3")
    parser.add_argument("--auto", type=int, default=0, help="自动模式：检到人脸自动采集指定张数")
    parser.add_argument("--name", type=str, default=None,
                        help="成员姓名/标识，保存为 owner_<姓名>.npy；不填则覆盖默认机主 owner.npy")
    parser.add_argument("--list", action="store_true", help="列出当前白名单成员（不打开摄像头）")
    parser.add_argument("--delete", type=str, default=None, metavar="姓名",
                        help="删除指定成员模板；删除默认机主用 --delete 默认机主")
    parser.add_argument("--no-window", action="store_true", help="自动模式不显示预览窗口")
    return parser.parse_args(argv)


def resolve_owner_dir() -> str:
    path = FACE_AUTH_OWNER_DIR
    if os.path.isabs(path):
        return path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), path)


def clean_member_name(raw: str):
    """校验成员名，返回 (name, error_message)。"""
    name = (raw or "").strip()
    if not name:
        return "", "[!] 姓名不能为空"
    if (any(ch in name for ch in INVALID_NAME_CHARS)
            or name in (".", "..") or name.endswith(".")):
        return "", f"[!] 姓名不能包含路径字符 {INVALID_NAME_CHARS}，也不能以 . 结尾"
    return name, ""


def iter_templates(owner_dir: str):
    """列出模板文件，返回 [(成员名, 路径)]，默认机主名字为空串。"""
    entries = []
    legacy = os.path.join(owner_dir, "owner.npy")
    if os.path.isfile(legacy):
        entries.append(("", legacy))
    try:
        for filename in sorted(os.listdir(owner_dir)):
            if filename.startswith("owner_") and filename.endswith(".npy"):
                name = filename[len("owner_"):-len(".npy")]
                if name:
                    entries.append((name, os.path.join(owner_dir, filename)))
    except OSError:
        pass
    return entries


def list_members(owner_dir: str = None) -> int:
    owner_dir = owner_dir or resolve_owner_dir()
    print(f"[i] 白名单模板目录: {owner_dir}")
    entries = iter_templates(owner_dir)
    if not entries:
        print("[i] 白名单为空；运行 python enroll_face.py --auto 3 [--name 姓名] 录入")
        return 0
    for idx, (name, path) in enumerate(entries, 1):
        try:
            data = np.load(path)
            if data.ndim == 1:
                data = data.reshape(1, -1)
            samples = f"{len(data)} 个样本"
        except Exception as exc:
            samples = f"损坏/无法读取（{exc}）"
        who = name if name else "默认机主"
        print(f"  {idx}. {who}  ({os.path.basename(path)}, {samples})")
    print(f"[i] 共 {len(entries)} 位成员（{owner_dir}）")
    return 0


def delete_member(name: str, owner_dir: str = None) -> int:
    owner_dir = owner_dir or resolve_owner_dir()
    raw = (name or "").strip()
    if raw in DEFAULT_MEMBER_ALIASES:
        target = os.path.join(owner_dir, "owner.npy")
        display = "默认机主"
    else:
        clean, err = clean_member_name(raw)
        if err:
            print(err.replace("姓名", "--delete 成员名"))
            return 2
        target = os.path.join(owner_dir, f"owner_{clean}.npy")
        display = f"成员 {clean} "
    if not os.path.isfile(target):
        print(f"[!] 未找到{display}的模板: {target}")
        entries = iter_templates(owner_dir)
        if entries:
            print("[i] 当前白名单: " + ", ".join(n if n else "默认机主" for n, _ in entries))
        else:
            print("[i] 当前白名单为空")
        return 2
    try:
        os.remove(target)
    except OSError as exc:
        print(f"[!] 删除失败: {exc}")
        return 3
    print(f"[OK] 已移除{display}的模板: {target}")
    return 0


def save_owner(owner_file: str, features: List[np.ndarray], member: str = "") -> None:
    data = np.stack(features).astype(np.float32)
    norms = np.linalg.norm(data, axis=1, keepdims=True)
    data = data / np.maximum(norms, 1e-6)
    os.makedirs(os.path.dirname(os.path.abspath(owner_file)), exist_ok=True)
    np.save(owner_file, data)
    sims = [float(data[i] @ data[j]) for i in range(len(data)) for j in range(i + 1, len(data))]
    who = f"成员 {member} 的" if member else "默认机主的"
    print(f"[OK] 已保存{who} {len(data)} 组人脸特征到 {owner_file}")
    if sims:
        print(f"[i] 样本间最低相似度 {min(sims):.3f}（一般应 > 0.4，越高越稳定）")


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.list and args.delete is not None:
        print("[!] --list 和 --delete 不能同时使用")
        return 2
    if args.list:
        return list_members()
    if args.delete is not None:
        if args.name is not None:
            print("[!] --delete 不能与 --name 同时使用")
            return 2
        return delete_member(args.delete)
    if args.no_window and args.auto <= 0:
        print("[!] --no-window 需要配合 --auto N 使用")
        return 2
    member = ""
    if args.name is not None:
        member, err = clean_member_name(args.name)
        if err:
            print(err.replace("姓名", "--name"))
            return 2
    try:
        engine = FaceAuthEngine(
            model_dir=FACE_AUTH_MODEL_DIR,
            detect_model=FACE_AUTH_DETECT_MODEL,
            recognize_model=FACE_AUTH_RECOGNIZE_MODEL,
            owner_dir=FACE_AUTH_OWNER_DIR,
        )
    except FaceAuthError as exc:
        print(f"[!] {exc}")
        return 3

    camera_api = cv2.CAP_DSHOW if CAMERA_API == "dshow" and hasattr(cv2, "CAP_DSHOW") else cv2.CAP_ANY
    cap = cv2.VideoCapture(args.camera, camera_api)
    if not cap.isOpened():
        print(f"[!] 无法打开摄像头 {args.camera}，先用 device_probe.py 确认索引，并关闭占用摄像头的软件")
        return 4

    auto = args.auto > 0
    target = args.auto if auto else max(1, args.samples)
    show_window = not args.no_window
    target_file = (
        os.path.join(engine.owner_dir, f"owner_{member}.npy") if member else engine.owner_file
    )
    if os.path.isfile(target_file):
        print(f"[i] 将覆盖已有模板: {target_file}")
    title_name = "".join(ch for ch in member if 32 <= ord(ch) < 127).strip()
    if member and not title_name:
        title_name = "member"
    if not member:
        title_name = "owner"
    features: List[np.ndarray] = []
    last_capture = 0.0
    last_saved_tick = 0.0
    status_text = ""
    status_until = 0.0
    try:
        while len(features) < target:
            ok, frame = cap.read()
            if not ok or frame is None:
                print("[!] 摄像头读取失败")
                break

            faces = engine.detect(frame)
            largest = None
            largest_index = -1
            if len(faces):
                largest_index = int(max(range(len(faces)),
                                        key=lambda i: float(faces[i][2]) * float(faces[i][3])))
                largest = faces[largest_index]

            for idx, row in enumerate(faces):
                x, y, w, h = [int(round(v)) for v in row[:4]]
                color = (0, 220, 0) if idx == largest_index else (0, 180, 255)
                cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)

            now = time.time()
            captured = False
            if auto and largest is not None and (now - last_capture) >= 0.6:
                feat = engine.feature(frame, largest)
                features.append(feat)
                last_capture = now
                captured = True
                status_text = f"Captured {len(features)}/{target}"
                status_until = now + 1.0
            elif not auto and show_window:
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    print("[i] 已取消，未保存")
                    return 0
                if key == 32:  # 空格
                    if largest is None:
                        status_text = "No face detected"
                        status_until = now + 1.0
                    else:
                        features.append(engine.feature(frame, largest))
                        captured = True
                        status_text = f"Captured {len(features)}/{target}"
                        status_until = now + 1.0

            # 自动无窗口模式降低 CPU 占用
            if not show_window and auto:
                time.sleep(0.02)

            if show_window:
                lines = [
                    f"Enroll [{title_name}]  samples {len(features)}/{target}",
                    "Look at camera; SPACE = capture, q = quit" if not auto else "Auto capturing...",
                    f"{status_text}" if now < status_until else "",
                ]
                for idx, line in enumerate(lines):
                    if not line:
                        continue
                    y = 24 + idx * 24
                    cv2.putText(frame, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                                0.55, (0, 0, 0), 3, cv2.LINE_AA)
                    cv2.putText(frame, line, (10, y), cv2.FONT_HERSHEY_SIMPLEX,
                                0.55, (255, 255, 255), 1, cv2.LINE_AA)
                bar = int(200 * len(features) / target)
                cv2.rectangle(frame, (10, 90), (210, 104), (80, 80, 80), -1)
                cv2.rectangle(frame, (10, 90), (10 + bar, 104), (0, 220, 0), -1)
                cv2.imshow(WINDOW_NAME, frame)
                if captured:
                    # 让用户看清采集反馈
                    for _ in range(4):
                        if cv2.waitKey(25) & 0xFF in (ord("q"), 27):
                            print("[i] 已取消，未保存")
                            return 0
    except KeyboardInterrupt:
        print("\n[i] 收到 Ctrl+C，取消录入")
        return 0
    finally:
        cap.release()
        if show_window:
            cv2.destroyAllWindows()

    if len(features) < target:
        print("[!] 采集数量不足，未保存")
        return 1
    save_owner(target_file, features, member)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
