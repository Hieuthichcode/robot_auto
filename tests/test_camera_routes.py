"""Exercise camera HTTP responses without initializing robot serial/GPIO."""
import ast
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

from flask import Flask, Response, request
import pytest


@pytest.fixture
def rig():
    app = Flask(__name__)
    stream = SimpleNamespace(get_jpeg=Mock(return_value=None),
                             get_stats=Mock(return_value={'camera_active': True}),
                             set_detection_enabled=Mock())
    tree = ast.parse((Path(__file__).parents[1] / 'app.py').read_text(encoding='utf-8'))
    selected = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef)
                               and node.name in {'camera_frame', 'start_detection'}], type_ignores=[])
    exec(compile(selected, 'app.py', 'exec'), dict(app=app, detect_stream=stream,
                                                Response=Response, request=request, time=time))
    return app.test_client(), stream


def test_jpeg_is_uncached_and_has_sequence_and_age(rig):
    client, stream = rig
    stream.get_jpeg.return_value = (7, time.monotonic(), b'jpeg')
    response = client.get('/camera_frame?after=6')
    assert response.status_code == 200
    assert response.data == b'jpeg'
    assert response.mimetype == 'image/jpeg'
    assert response.headers['X-Frame-Sequence'] == '7'
    assert float(response.headers['X-Frame-Age-Ms']) >= 0
    assert 'no-store' in response.headers['Cache-Control']
    stream.get_jpeg.assert_called_once_with(6, timeout=1)


def test_invalid_sequence_does_not_start_capture(rig):
    client, stream = rig
    assert client.get('/camera_frame?after=bad').status_code == 400
    stream.get_jpeg.assert_not_called()


def test_no_image_distinguishes_waiting_from_camera_off(rig):
    client, stream = rig
    assert client.get('/camera_frame').status_code == 204
    stream.get_stats.return_value = {'camera_active': False}
    assert client.get('/camera_frame').status_code == 409


def test_detection_failure_is_reported_to_browser(rig):
    client, stream = rig
    stream.set_detection_enabled.side_effect = RuntimeError('Model unavailable')
    response = client.post('/start_detection')
    assert response.status_code == 409
    assert b'Model unavailable' in response.data
