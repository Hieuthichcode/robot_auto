"""Exercise USB capture failures without requiring a connected webcam."""

import numpy as np
import pytest
import time

import detect_stream
import usb_camera


class FakeCapture:
    def __init__(self, opened=True, readable=True):
        self.opened = opened
        self.readable = readable
        self.released = False
        self.settings = []

    def isOpened(self):
        return self.opened and not self.released

    def set(self, prop, value):
        self.settings.append((prop, value))
        return True

    def get(self, prop):
        return 15.0

    def read(self):
        time.sleep(.005)
        return (True, np.zeros((720, 1280, 3), dtype=np.uint8)) if self.readable else (False, None)

    def release(self):
        self.released = True


@pytest.mark.parametrize("device,source", [("0", 0), ("/dev/v4l/by-id/ugreen-video-index0", "/dev/v4l/by-id/ugreen-video-index0")])
def test_usb_source_and_negotiated_resolution(monkeypatch, capsys, device, source):
    camera = FakeCapture()
    calls = []
    monkeypatch.setenv("ROBOT_CAMERA_DEVICE", device)
    for name in ("WIDTH", "HEIGHT", "FPS", "FOURCC"):
        monkeypatch.delenv(f"ROBOT_CAMERA_{name}", raising=False)
    monkeypatch.setattr(usb_camera.sys, "platform", "linux")
    monkeypatch.setattr(usb_camera.cv2, "VideoCapture", lambda *args: calls.append(args) or camera)

    assert usb_camera.open_camera() is camera
    assert calls == [(source, usb_camera.cv2.CAP_V4L2)]
    # MJPEG must be requested before selecting the high resolution mode.
    assert camera.settings[:3] == [
        (usb_camera.cv2.CAP_PROP_FOURCC, usb_camera.cv2.VideoWriter_fourcc(*"MJPG")),
        (usb_camera.cv2.CAP_PROP_FRAME_WIDTH, 1920),
        (usb_camera.cv2.CAP_PROP_FRAME_HEIGHT, 1080),
    ]
    assert "actual 1280x720@15 FPS" in capsys.readouterr().out
    assert not camera.released


@pytest.mark.parametrize("opened,readable", [(False, False), (True, False)])
def test_failed_camera_is_released(monkeypatch, opened, readable):
    camera = FakeCapture(opened, readable)
    monkeypatch.setattr(usb_camera.cv2, "VideoCapture", lambda *args: camera)
    with pytest.raises(RuntimeError):
        usb_camera.open_camera()
    assert camera.released


def test_windows_uses_directshow_and_reopens(monkeypatch):
    cameras = []
    calls = []

    def capture(source, backend):
        calls.append((source, backend))
        camera = FakeCapture()
        cameras.append(camera)
        return camera

    monkeypatch.setattr(usb_camera.sys, "platform", "win32")
    monkeypatch.setenv("ROBOT_CAMERA_DEVICE", "0")
    monkeypatch.setattr(usb_camera.cv2, "VideoCapture", capture)
    for _ in range(2):
        camera = usb_camera.open_camera()
        camera.release()
    assert calls == [(0, usb_camera.cv2.CAP_DSHOW)] * 2
    assert all(camera.released for camera in cameras)
    for camera in cameras:
        # Size/FPS negotiation can switch DirectShow back to raw YUY2.
        properties = [prop for prop, value in camera.settings]
        assert properties.count(usb_camera.cv2.CAP_PROP_FOURCC) == 2
        assert properties[4] == usb_camera.cv2.CAP_PROP_FOURCC
        assert properties[3] == usb_camera.cv2.CAP_PROP_FPS


def test_windows_rejects_linux_camera_path(monkeypatch):
    monkeypatch.setattr(usb_camera.sys, "platform", "win32")
    monkeypatch.setenv("ROBOT_CAMERA_DEVICE", "/dev/video0")
    with pytest.raises(ValueError, match="camera index"):
        usb_camera.open_camera()


def test_preview_and_detection_share_capture_and_can_restart(monkeypatch):
    cameras = []

    def open_fake():
        camera = FakeCapture()
        cameras.append(camera)
        return camera

    detect_stream.release_camera()
    monkeypatch.setattr(detect_stream, "open_camera", open_fake)
    try:
        assert detect_stream.init_camera()
        assert detect_stream.init_camera()
        assert len(cameras) == 1
        assert detect_stream.get_jpeg(timeout=2) is not None
        detect_stream.release_camera()
        assert cameras[0].released
        assert detect_stream.get_jpeg() is None
        assert detect_stream.init_camera()
        assert len(cameras) == 2
    finally:
        detect_stream.release_camera()


def test_open_failure_allows_retry(monkeypatch):
    detect_stream.release_camera()

    def fail():
        raise RuntimeError("Camera unplugged")

    monkeypatch.setattr(detect_stream, "open_camera", fail)
    assert not detect_stream.init_camera()
    assert detect_stream.get_jpeg() is None
    camera = FakeCapture()
    monkeypatch.setattr(detect_stream, "open_camera", lambda: camera)
    try:
        assert detect_stream.init_camera()
    finally:
        detect_stream.release_camera()
