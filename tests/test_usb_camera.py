"""Exercise USB capture failures without requiring a connected webcam."""

import numpy as np
import pytest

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


def test_preview_and_detection_share_capture_and_can_restart(monkeypatch):
    cameras = []

    def open_fake():
        camera = FakeCapture()
        cameras.append(camera)
        return camera

    monkeypatch.setattr(detect_stream, "cap", None)
    monkeypatch.setattr(detect_stream, "open_camera", open_fake)
    try:
        assert detect_stream.init_camera()
        assert detect_stream.init_camera()
        assert len(cameras) == 1
        assert detect_stream._read_rgb_frame().shape == (720, 1280, 3)
        detect_stream.release_camera()
        assert cameras[0].released
        assert detect_stream._read_rgb_frame() is None
        assert detect_stream.init_camera()
        assert len(cameras) == 2
    finally:
        detect_stream.release_camera()


def test_open_failure_allows_retry(monkeypatch):
    monkeypatch.setattr(detect_stream, "cap", None)

    def fail():
        raise RuntimeError("Camera unplugged")

    monkeypatch.setattr(detect_stream, "open_camera", fail)
    assert not detect_stream.init_camera()
    assert detect_stream.cap is None
    camera = FakeCapture()
    monkeypatch.setattr(detect_stream, "open_camera", lambda: camera)
    try:
        assert detect_stream.init_camera()
    finally:
        detect_stream.release_camera()
