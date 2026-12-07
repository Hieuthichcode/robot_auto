"""Exercise sensor framing, stale data and the AUTO sender together."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, Response, request
import pytest

import Read_Serial as sensors
from Read_Serial import SerialData, execute_route_commands, parse_gps_imu_line
from control_link import ControlLink
from control_protocol import ControlFlags
from serial_lines import SerialLines


GPS_LINE = "100,20,0,0,0,0,1,0,0,0,30,1,20.96,105.74,15,3,90,10,0.9,100"


def test_serial_frames_wait_for_newline_and_survive_timeouts():
    lines = SerialLines()
    assert lines.feed(b"450.5 90") == []  # Looks valid, but is only a partial point.
    assert lines.feed(b"") == []
    assert lines.feed(b".0 123\r\n500 91 124\n") == ["450.5 90.0 123", "500 91 124"]
    assert lines.feed(GPS_LINE[:-2].encode()) == []
    assert lines.feed(GPS_LINE[-2:].encode() + b"\n") == [GPS_LINE]


def test_oversized_and_non_ascii_frames_are_discarded_until_newline():
    lines = SerialLines(max_length=16)
    assert lines.feed(b"x" * 10000) == []
    assert len(lines.pending) == 0
    assert lines.feed(b"450 90\n500 91\n") == ["500 91"]
    assert lines.feed(b"4\xff50 90\n600 90\n") == ["600 90"]


def test_gps_age_limit_matches_firmware_and_standalone_mpu_is_not_gps():
    fields = GPS_LINE.split(",")
    fields[-1] = "2500"
    assert parse_gps_imu_line(",".join(fields))["gps_valid"]
    fields[-1] = "2501"
    parsed = parse_gps_imu_line(",".join(fields))
    assert not parsed["gps_valid"]
    assert parsed["yaw"] == 20
    # The standalone GY87 sketch emits 14 fields, not the combined GPS_MPU CSV.
    assert parse_gps_imu_line("100,20,0,0,0,0,1,0,0,0,30,30,1013,10") is None


def test_stale_sensor_clears_fix_and_blocks_auto_sender(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(sensors.time, "monotonic", lambda: now[0])
    shared = SerialData()
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    shared.set_lidar_obstacle(False, 9999, valid=True)
    shared.try_begin_route(1)
    shared.set_move_cmd(1)
    link = ControlLink(shared)
    assert link._build_command(False).throttle > 0
    assert shared.snapshot()["gps_valid"]
    now[0] += 0.501
    command = link._build_command(False)
    assert command.throttle == command.turn == 0
    assert command.flags & ControlFlags.STOP_REQUEST
    assert not shared.snapshot()["gps_valid"]
    assert not shared.get_gps_imu_status()["data_fresh"]


@pytest.mark.parametrize("hold", ["forward", "paused", "lidar"])
def test_imu_loss_cancels_route_even_while_waiting(monkeypatch, hold):
    now = [100.0]
    monkeypatch.setattr(sensors.time, "monotonic", lambda: now[0])
    shared = SerialData()
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    shared.set_lidar_obstacle(hold == "lidar", 200, valid=True)
    shared.try_begin_route(1)
    shared.set_route_state(paused=hold == "paused")
    moves = []

    def tick(seconds):
        moves.append(shared.get_move_cmd())
        now[0] += seconds
        assert now[0] < 102, "Route failed to terminate on IMU timeout"

    monkeypatch.setattr(sensors, "sleep", tick)
    execute_route_commands(shared, [10], [0], [0], route_prepared=True)
    state = shared.get_route_state()
    assert state["stopped"] and not state["running"] and not state["paused"]
    assert state["current_action"] == "Mất dữ liệu IMU"
    assert shared.get_move_cmd() == 0
    assert (1 in moves) == (hold == "forward")
    # A fresh sensor frame cannot resume a cancelled route.
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    assert shared.get_route_state()["stopped"]
    assert shared.get_move_cmd() == 0


def test_route_uses_selected_seconds_per_meter(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(sensors.time, "monotonic", lambda: now[0])
    shared = SerialData()
    shared.set_lidar_obstacle(False, 9999, valid=True)
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))

    def tick(seconds):
        now[0] += seconds
        shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))

    monkeypatch.setattr(sensors, "sleep", tick)
    execute_route_commands(shared, [1], [0], [0], time_per_meter_sec=0.2)
    assert now[0] == pytest.approx(100.2)
    assert shared.get_route_state()["current_action"] == "Hoàn thành hành trình!"


@pytest.mark.parametrize("ready", [True, False])
def test_start_route_requires_v2_and_passes_runtime_setting(monkeypatch, ready):
    # app.py starts physical devices at import; execute its actual route function
    # with injected dependencies, as the login tests do.
    import config
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "app.py").read_text(encoding="utf-8"))
    names = {"start_route", "parse_config_values", "parse_boolean"}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    app = Flask(__name__)
    shared = SerialData()
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    shared.set_lidar_obstacle(False, 9999, valid=True)
    calls = []

    def thread(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(start=lambda: None)

    status = {"connected": True, "identified": True, "protocol_ready": ready}
    namespace = dict(app=app, Response=Response, request=request, AUTO_DRIVE_ENABLED=True,
                     serial_config_locked=lambda view: view, serial_reconfiguration={"released": False},
                     shared_data=shared, control_link=SimpleNamespace(get_status=lambda: status),
                     threading=SimpleNamespace(Thread=thread), get_setting=lambda key: 0.25,
                     execute_route_commands=execute_route_commands,
                     validate_route_commands=sensors.validate_route_commands, config=config, math=math)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "app.py", "exec"), namespace)
    response = app.test_client().post("/startRoute", data={"dis": "1", "dir": "0", "dir_value": "0"})
    assert response.status_code == (200 if ready else 503)
    if ready:
        assert calls[0]["kwargs"] == {
            "time_per_meter_sec": 0.25,
            "route_epoch": shared.route_epoch,
        }
    else:
        assert not calls
        assert not shared.get_route_state()["running"]
    for invalid in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="mét"):
            namespace["parse_config_values"]({"TIME_PER_METER_SEC": invalid})


def test_superseded_worker_cannot_touch_new_route(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(sensors.time, "monotonic", lambda: now[0])
    shared = SerialData()
    shared.set_lidar_obstacle(False, 9999, valid=True)
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    old_epoch = shared.begin_route(1)
    old = sensors._RouteSession(shared, old_epoch)
    shared.set_route_state(stopped=True, running=False, paused=False)
    new_epoch = shared.begin_route(1)
    assert new_epoch != old_epoch
    old.set_move_cmd(1)
    old.set_route_state(running=False, stopped=True)
    old.update_route_progress(5, 5, "stale")
    assert shared.get_move_cmd() == 0
    state = shared.get_route_state()
    assert state["running"] and not state["stopped"] and state["current_action"] != "stale"
    assert old.get_route_state()["stopped"]
    assert not old.finish(1)
    assert shared.get_route_state()["running"]


def test_user_stop_is_not_reported_as_completion(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(sensors.time, "monotonic", lambda: now[0])
    shared = SerialData()
    shared.set_lidar_obstacle(False, 9999, valid=True)
    shared.update_gps_imu(parse_gps_imu_line(GPS_LINE))
    shared.try_begin_route(2)
    shared.set_route_state(stopped=True, running=False)
    execute_route_commands(shared, [1, 1], [0, 0], [0, 0], route_prepared=True)
    state = shared.get_route_state()
    assert state["stopped"] and not state["running"]
    assert state["current_action"] != "Ho\\u00e0n th\\u00e0nh h\\u00e0nh tr\\u00ecnh!"


@pytest.mark.parametrize("angle,low,high,expected", [
    (350, -20, 20, True), (10, -20, 20, True), (180, -20, 20, False),
    (330, -40, -10, True), (10, -40, -10, False),
    (45, 30, 60, True), (90, 30, 60, False),
    (123, -180, 180, True),
])
def test_in_detection_zone_handles_negative_and_wrapping_ranges(angle, low, high, expected):
    import Read_lidar
    assert Read_lidar.in_detection_zone(angle, low, high) is expected


def test_lidar_data_configure_trims_and_applies_limits():
    import Read_lidar
    store = Read_lidar.LidarData()
    for i in range(10):
        store.add_point(i, 100 + i)
    store.configure(3, 5.0)
    assert len(store.angles) == 3 and store.dot_lifetime == 5.0
    store.add_point(1, 500)
    assert len(store.angles) == 3


def test_parse_config_values_validates_and_preserves_settings():
    import config
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "app.py").read_text(encoding="utf-8"))
    names = {"parse_config_values", "parse_boolean"}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    settings = {
        "GPS_IMU_PORT": "a", "CONTROL_PORT": "b", "LIDAR_PORT": "c",
        "TIME_PER_METER_SEC": 1.0, "DEFAULT_LATITUDE": 20.9,
        "DEFAULT_LONGITUDE": 105.7, "LIDAR_MAX_POINTS": 1000,
        "LIDAR_DOT_LIFETIME": 1.0, "LIDAR_OBSTACLE_DISTANCE": 300,
        "LIDAR_DETECTION_ANGLE_MIN": -40, "LIDAR_DETECTION_ANGLE_MAX": 40,
        "IMAGE_2D_ENABLED": True, "DETECTION_CONFIDENCE_THRESHOLD": 0.4,
        "DETECTION_IOU_THRESHOLD": 0.45,
    }
    namespace = {
        "get_setting": settings.get, "config": config, "math": math,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "app.py", "exec"), namespace)
    parse = namespace["parse_config_values"]
    assert parse({}) == settings
    with pytest.raises(ValueError):
        parse({"LIDAR_OBSTACLE_DISTANCE": 0})
    with pytest.raises(ValueError):
        parse({"LIDAR_DETECTION_ANGLE_MIN": 30, "LIDAR_DETECTION_ANGLE_MAX": 20})
    with pytest.raises(ValueError):
        parse({"LIDAR_MAX_POINTS": 0})
    with pytest.raises(ValueError):
        parse({"LIDAR_DOT_LIFETIME": float("nan")})
