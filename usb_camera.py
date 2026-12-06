"""Shared OpenCV capture setup for the Ugreen USB webcam (BGR frames)."""

import os
import sys

import cv2


def _positive_int(name, default):
    value = int(os.environ.get(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def open_camera():
    """Open the configured UVC camera, requesting MJPEG before resolution.

    Camera drivers negotiate supported modes; log the actual mode rather than
    assuming that the requested resolution and frame rate were accepted.
    The caller owns the returned capture and must release it.
    """
    device = os.environ.get("ROBOT_CAMERA_DEVICE", "0").strip() or "0"
    source = int(device) if device.isdigit() else device
    width = _positive_int("ROBOT_CAMERA_WIDTH", 1920)
    height = _positive_int("ROBOT_CAMERA_HEIGHT", 1080)
    fps = _positive_int("ROBOT_CAMERA_FPS", 30)
    fourcc = os.environ.get("ROBOT_CAMERA_FOURCC", "MJPG").strip().upper()
    if len(fourcc) != 4:
        raise ValueError("ROBOT_CAMERA_FOURCC must contain four characters")

    backend = cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY
    capture = cv2.VideoCapture(source, backend)
    try:
        if not capture.isOpened():
            raise RuntimeError(f"Cannot open USB camera {device}")
        capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        capture.set(cv2.CAP_PROP_FPS, fps)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        capture.set(cv2.CAP_PROP_CONVERT_RGB, 1)
        # Opening a video node alone does not prove that it supplies images.
        ok, frame = capture.read()
        if not ok or frame is None or frame.size == 0:
            raise RuntimeError(f"USB camera {device} opened but returned no image")
        print(
            f"[Camera] USB {device}: requested {width}x{height}@{fps} {fourcc}; "
            f"actual {frame.shape[1]}x{frame.shape[0]}"
            f"@{capture.get(cv2.CAP_PROP_FPS):g} FPS"
        )
        return capture
    except Exception:
        capture.release()
        raise
