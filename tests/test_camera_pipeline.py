import threading
import time

import cv2
import numpy as np

from camera_pipeline import CameraPipeline


class Camera:
    def __init__(self):
        self.reads = 0
        self.released = False
        self.fail = False

    def read(self):
        time.sleep(.01)
        assert not self.released
        self.reads += 1
        return (False, None) if self.fail else (True, np.full((24, 32, 3), self.reads % 256, np.uint8))

    def release(self):
        self.released = True


def wait_for(predicate, timeout=2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('Condition did not become true')


def test_slow_viewer_skips_frames_and_viewers_share_encoded_bytes():
    camera = Camera()
    pipeline = CameraPipeline(lambda: camera, lambda f: {}, lambda f, r: None)
    try:
        assert pipeline.start()
        first = pipeline.get_jpeg(timeout=2)
        wait_for(lambda: camera.reads > first[0] + 12)
        fast = pipeline.get_jpeg(first[0])
        assert fast[0] > first[0] + 5
        # Fetching does not cause another capture or encode; identical sequence
        # gives the same immutable JPEG to every viewer.
        with pipeline.condition:
            one = pipeline.get_jpeg()
            two = pipeline.get_jpeg()
            assert one is two
            assert pipeline.get_jpeg(after=999999) is one
        image = cv2.imdecode(np.frombuffer(fast[2], np.uint8), cv2.IMREAD_COLOR)
        assert abs(float(image.mean()) - fast[0]) < 3
    finally:
        assert pipeline.stop()
    assert camera.released
    assert pipeline.get_jpeg() is None
    assert pipeline.stats()['fps'] == 0


def test_blocked_inference_does_not_freeze_preview_or_publish_after_disable():
    camera = Camera()
    entered, unblock = threading.Event(), threading.Event()
    calls = []

    def analyze(frame):
        calls.append(int(frame[0, 0, 0]))
        entered.set()
        assert unblock.wait(3)
        return {'plants_detected': 1}

    pipeline = CameraPipeline(lambda: camera, analyze, lambda f, r: None)
    try:
        assert pipeline.start()
        pipeline.set_detection(True)
        assert entered.wait(2)
        before = pipeline.get_jpeg(timeout=2)[0]
        wait_for(lambda: pipeline.get_jpeg(timeout=0)[0] > before + 8)
        assert len(calls) == 1  # No unbounded inference queue.
        pipeline.set_detection(False)
        unblock.set()
        time.sleep(.05)
        assert pipeline.result is None
        assert pipeline.stats()['plants_detected'] == 0
    finally:
        unblock.set()
        pipeline.stop()


def test_expired_boxes_are_removed():
    camera = Camera()
    def draw(frame, result):
        frame[:] = 255
    pipeline = CameraPipeline(lambda: camera, lambda f: {}, draw)
    try:
        pipeline.start()
        assert pipeline.get_jpeg(timeout=2)
        with pipeline.condition:
            pipeline.enabled = True
            pipeline.result = (1, time.monotonic() - 10, {'plants_detected': 8})
            assert pipeline._fresh_result(time.monotonic()) is None
            assert pipeline.stats()['plants_detected'] == 0
    finally:
        pipeline.stop()


def test_drawing_does_not_mutate_source_shared_with_inference():
    source = np.full((24, 32, 3), 40, np.uint8)
    camera = Camera()
    def read():
        time.sleep(.01)
        return True, source
    camera.read = read
    def draw(frame, result):
        frame[:] = 255
    pipeline = CameraPipeline(lambda: camera, lambda f: {'plants_detected': 1}, draw)
    try:
        pipeline.start()
        pipeline.set_detection(True)
        wait_for(lambda: pipeline.stats()['overlay_active'])
        sequence = pipeline.get_jpeg(timeout=2)[0]
        packet = pipeline.get_jpeg(sequence, timeout=2)
        image = cv2.imdecode(np.frombuffer(packet[2], np.uint8), cv2.IMREAD_COLOR)
        assert image.min() == 255
        assert source.max() == 40
    finally:
        pipeline.stop()


def test_camera_failure_stops_workers_and_can_restart():
    cameras = []
    def open_camera():
        camera = Camera()
        cameras.append(camera)
        return camera
    pipeline = CameraPipeline(open_camera, lambda f: {}, lambda f, r: None)
    try:
        assert pipeline.start()
        first_seq = pipeline.get_jpeg(timeout=2)[0]
        cameras[0].fail = True
        wait_for(lambda: pipeline.stop_event.is_set())
        assert pipeline.stop()
        assert cameras[0].released
        assert pipeline.get_jpeg() is None
        assert pipeline.start()
        assert pipeline.get_jpeg(first_seq, timeout=2)[0] > first_seq
        assert len(cameras) == 2
    finally:
        pipeline.stop()


def test_stalled_capture_does_not_return_stale_jpeg_or_busy_poll():
    pipeline = CameraPipeline(lambda: None, lambda f: {}, lambda f, r: None)
    pipeline.stop_event.clear()
    pipeline.sequence = 5
    pipeline.jpeg = (5, time.monotonic() - 5, b'old image')
    started = time.monotonic()
    assert pipeline.get_jpeg(after=0, timeout=.05) is None
    assert time.monotonic() - started >= .04
    assert pipeline.stop()
