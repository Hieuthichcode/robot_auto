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

    if sys.platform.startswith("linux"):
        backend = cv2.CAP_V4L2
        backend_name = "V4L2"
    elif sys.platform == "win32":
        # Use the UVC DirectShow path explicitly. CAP_ANY can select MSMF,
        # whose open/reopen behaviour differs with Windows camera drivers.
        if not isinstance(source, int):
            raise ValueError(
                "On Windows, ROBOT_CAMERA_DEVICE must be a camera index "
                "(for example 0), not a Linux /dev/video path"
            )
        backend = cv2.CAP_DSHOW
        backend_name = "DirectShow"
    else:
        backend = cv2.CAP_ANY
        backend_name = "auto"
    print(f"[Camera] Opening USB {device} with {backend_name}", flush=True)
    capture = cv2.VideoCapture(source, backend)
    try:
        if not capture.isOpened():
            raise RuntimeError(f"Cannot open USB camera {device}")
        capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        capture.set(cv2.CAP_PROP_FPS, fps)
        if sys.platform == "win32":
            # DirectShow renegotiates the media subtype when size/FPS changes.
            # Ugreen otherwise falls back to raw YUY2 (~4 FPS at 1080p on USB2).
            capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        capture.set(cv2.CAP_PROP_CONVERT_RGB, 1)
        # Opening a video node alone does not prove that it supplies images.
        ok, frame = capture.read()
        if not ok or frame is None or frame.size == 0:
            raise RuntimeError(f"USB camera {device} opened but returned no image")
        actual_fourcc = int(capture.get(cv2.CAP_PROP_FOURCC))
        actual_format = "".join(chr((actual_fourcc >> (8 * i)) & 255) for i in range(4))
        print(
            f"[Camera] USB {device}: requested {width}x{height}@{fps} {fourcc}; "
            f"actual {frame.shape[1]}x{frame.shape[0]}"
            f"@{capture.get(cv2.CAP_PROP_FPS):g} FPS; format {actual_format!r} "
            "(driver setting, not measured FPS)"
        )
        return capture
    except Exception:
        capture.release()
        raise
