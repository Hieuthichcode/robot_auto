"""Exercise the actual Flask handlers without opening hardware at app import."""
import ast
from functools import wraps
import hmac
from pathlib import Path
import secrets
from types import SimpleNamespace
import threading
from unittest.mock import Mock

import pytest
from flask import Flask, Response, jsonify, redirect, request, session, url_for


@pytest.fixture
def rig():
    app = Flask(__name__)
    app.secret_key = "test"
    state = {"released": False, "ready": False, "generation": ""}
    probe = Mock(side_effect=lambda role, port: {
        "success": {"gps_imu": "ACM1", "lidar": "ACM0", "controller": "USB0"}[role] == port,
        "message": "probe result",
    })
    control = SimpleNamespace(stop=Mock(return_value=True), set_port=Mock(), start=Mock())
    lidar = SimpleNamespace(stop_lidar=Mock(return_value=True),
                            start_lidar_thread=Mock(return_value=True),
                            lidar_data=SimpleNamespace(clear_all=Mock()))
    thread = SimpleNamespace(join=Mock(), is_alive=Mock(return_value=False))
    new_thread = SimpleNamespace(start=Mock(), join=Mock(), is_alive=Mock(return_value=False))
    runtime = {"GPS_IMU_PORT": "ACM0", "LIDAR_PORT": "ACM1", "CONTROL_PORT": "USB0"}
    env = dict(app=app, wraps=wraps, hmac=hmac, secrets=secrets, request=request,
               session=session, jsonify=jsonify, Response=Response, redirect=redirect,
               url_for=url_for, serial_config_lock=threading.RLock(),
               serial_reconfiguration=state,
               ACTIVE_SERIAL_PORTS={"gps_imu": "ACM0", "lidar": "ACM1", "controller": "USB0"},
               SERIAL_SETTING_KEYS={"gps_imu": "GPS_IMU_PORT", "lidar": "LIDAR_PORT", "controller": "CONTROL_PORT"},
               DEVICE_LABELS={"gps_imu": "GPS/IMU", "lidar": "Lidar", "controller": "ESP32"},
               shared_data=SimpleNamespace(invalidate_motion_for_link_loss=Mock(), set_lidar_obstacle=Mock()),
               stepper_controller=SimpleNamespace(stop=Mock()),
               trigger_controller=SimpleNamespace(stop=Mock()),
               gps_stop_event=threading.Event(), t=thread, control_link=control, Read_lidar=lidar,
               probe_serial_port=probe, LIDAR_BAUDRATE=115200,
               threading=SimpleNamespace(Event=threading.Event, Thread=Mock(return_value=new_thread)),
               start_serial_thread=Mock(), parse_config_values=lambda data: dict(data),
               save_settings_to_json=Mock(return_value=True),
               apply_config_values=Mock(side_effect=runtime.update), get_setting=runtime.get,
               available_serial_ports=lambda: [{"device": p} for p in ["ACM0", "ACM1", "USB0"]],
               active_device_test_result=Mock(return_value={"success": False, "message": "old owner"}))
    names = {"config_login_required", "serial_config_locked", "serial_ports_need_reconnect",
             "stop_serial_connections", "apply_live_config", "save_config_permanent", "save_config_runtime",
             "require_verified_serial_changes", "release_serial_ports", "test_serial_port",
             "list_serial_ports", "start_lidar", "start_route"}
    tree = ast.parse((Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "app.py", "exec"), env)
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(config_authenticated=True, admin_csrf="token")
    return SimpleNamespace(app=app, client=client, env=env, state=state, probe=probe,
                           lidar=lidar, control=control, thread=thread, new_thread=new_thread, runtime=runtime)


def release(rig):
    return rig.client.post("/releaseSerialPorts", headers={"X-CSRF-Token": "token"})


def test_swapped_sensor_ports_can_be_verified_after_release(rig):
    # Before releasing, the old owner blocks Lidar on the former GPS port.
    assert rig.client.post("/testSerialPort", json={"device_type": "lidar", "port": "ACM0"}).status_code == 422
    assert release(rig).status_code == 200
    assert rig.env["gps_stop_event"].is_set()
    rig.thread.join.assert_called_once()
    rig.control.stop.assert_called_once_with(wait=True)
    rig.lidar.stop_lidar.assert_called_once_with(wait=True)
    assert rig.client.get("/listSerialPorts").json["active"] == {}
    for role, port in [("gps_imu", "ACM1"), ("lidar", "ACM0"), ("controller", "USB0")]:
        assert rig.client.post("/testSerialPort", json={"device_type": role, "port": port}).json["success"]
    with rig.client.session_transaction() as s:
        verified = dict(s)
    with rig.app.test_request_context():
        session.update(verified)
        values = {"GPS_IMU_PORT": "ACM1", "LIDAR_PORT": "ACM0", "CONTROL_PORT": "USB0"}
        rig.env["require_verified_serial_changes"](values)
        assert rig.env["serial_ports_need_reconnect"](values)


def test_release_requires_login_and_csrf(rig):
    assert rig.client.post("/releaseSerialPorts").status_code == 403
    with rig.client.session_transaction() as s:
        s.clear()
    assert release(rig).status_code == 401
    rig.control.stop.assert_not_called()


def test_probe_waits_for_old_readers_to_exit(rig):
    rig.thread.is_alive.return_value = True
    assert release(rig).status_code == 409
    assert rig.client.post("/testSerialPort", json={"device_type": "lidar", "port": "ACM0"}).status_code == 409
    rig.probe.assert_not_called()
    rig.thread.is_alive.return_value = False
    assert release(rig).status_code == 200


def test_lidar_page_cannot_restart_old_reader_during_reconfiguration(rig):
    release(rig)
    assert rig.client.post("/startLidar").status_code == 409
    assert rig.client.post("/startRoute").status_code == 409
    rig.lidar.start_lidar_thread.assert_not_called()


def test_release_requires_recheck_even_for_unchanged_port_names(rig):
    release(rig)
    with rig.app.test_request_context():
        # An old session's checks cannot authorize a different USB attachment.
        session["verified_serial_ports"] = {"gps_imu": "ACM0", "lidar": "ACM1", "controller": "USB0"}
        values = {"GPS_IMU_PORT": "ACM0", "LIDAR_PORT": "ACM1", "CONTROL_PORT": "USB0"}
        with pytest.raises(ValueError, match="kiểm tra"):
            rig.env["require_verified_serial_changes"](values)
        assert rig.env["serial_ports_need_reconnect"](values)


def test_wrong_device_is_still_rejected_after_release(rig):
    release(rig)
    result = rig.client.post("/testSerialPort", json={"device_type": "gps_imu", "port": "ACM0"})
    assert result.status_code == 422
    with rig.client.session_transaction() as s:
        assert "gps_imu" not in s["verified_serial_ports"]


def test_gps_reader_closes_port_when_stop_is_requested(monkeypatch):
    import Read_Serial
    event = threading.Event()
    port = Mock()
    port.__enter__ = Mock(return_value=port)
    port.__exit__ = Mock(return_value=False)
    port.readline.side_effect = lambda: (event.set() or b"")
    monkeypatch.setattr(Read_Serial.serial, "Serial", Mock(return_value=port))
    shared = Read_Serial.SerialData()
    Read_Serial.start_serial_thread(shared, "ACM0", stop_event=event)
    port.__exit__.assert_called_once()
    assert not shared.get_gps_imu_status()["data_fresh"]


def verify_swapped_ports(rig):
    assert release(rig).status_code == 200
    for role, port in [("gps_imu", "ACM1"), ("lidar", "ACM0"), ("controller", "USB0")]:
        assert rig.client.post("/testSerialPort", json={"device_type": role, "port": port}).json["success"]
    return {"GPS_IMU_PORT": "ACM1", "LIDAR_PORT": "ACM0", "CONTROL_PORT": "USB0"}


@pytest.mark.parametrize("endpoint", ["/saveConfigPermanent", "/saveConfigRuntime"])
def test_save_reopens_selected_ports_without_restarting_server(rig, endpoint):
    values = verify_swapped_ports(rig)
    old_event = rig.env["gps_stop_event"]
    result = rig.client.post(endpoint, json=values).json
    assert result["success"] and result["serial_reconnected"] and not result["restart_required"]
    assert rig.client.get("/listSerialPorts").json["active"] == {
        "gps_imu": "ACM1", "lidar": "ACM0", "controller": "USB0"}
    assert not rig.state["released"]
    rig.control.set_port.assert_called_once_with("USB0")
    rig.control.start.assert_called_once()
    rig.lidar.start_lidar_thread.assert_called_once_with("ACM0", 115200)
    assert rig.env["threading"].Thread.call_args.kwargs["args"][1] == "ACM1"
    assert old_event.is_set() and rig.env["gps_stop_event"] is not old_event
    assert not rig.env["gps_stop_event"].is_set()
    rig.new_thread.start.assert_called_once()
    assert rig.runtime == values
    if endpoint.endswith("Permanent"):
        rig.env["save_settings_to_json"].assert_called_once_with(values)
    else:
        rig.env["save_settings_to_json"].assert_not_called()


def test_disk_failure_keeps_running_connections_and_runtime_unchanged(rig):
    rig.env["save_settings_to_json"].return_value = False
    result = rig.client.post("/saveConfigPermanent", json=rig.runtime).json
    assert not result["success"]
    rig.control.stop.assert_not_called()
    rig.env["apply_config_values"].assert_not_called()


def test_saving_other_settings_does_not_interrupt_serial(rig):
    result = rig.client.post("/saveConfigPermanent", json=rig.runtime).json
    assert result["success"] and not result["serial_reconnected"]
    rig.control.stop.assert_not_called()
    rig.control.start.assert_not_called()


def test_cannot_start_new_owners_until_old_thread_exits(rig):
    values = verify_swapped_ports(rig)
    rig.thread.is_alive.return_value = True
    result = rig.client.post("/saveConfigPermanent", json=values).json
    assert not result["success"] and result["settings_saved"]
    rig.new_thread.start.assert_not_called()
    rig.control.start.assert_not_called()
    assert rig.state["released"] and not rig.state["ready"]


def test_failed_start_closes_partial_workers_and_does_not_claim_applied(rig):
    values = verify_swapped_ports(rig)
    rig.lidar.start_lidar_thread.side_effect = RuntimeError("failed start")
    result = rig.client.post("/saveConfigPermanent", json=values).json
    assert not result["success"] and result["settings_saved"]
    assert rig.state["released"]
    assert rig.env["gps_stop_event"].is_set()
    rig.new_thread.join.assert_called_once()
    rig.control.start.assert_not_called()
    assert rig.env["ACTIVE_SERIAL_PORTS"]["gps_imu"] == "ACM0"


def test_controller_port_change_resets_trigger_and_rejects_live_worker():
    from control_link import ControlLink
    from Read_Serial import SerialData
    control = ControlLink(SerialData(), port="old")
    control._thread = SimpleNamespace(is_alive=lambda: True)
    with pytest.raises(RuntimeError):
        control.set_port("new")
    assert control.get_status()["port"] == "old"
    control._thread = None
    control._trigger_deadline = 1000
    control._startup_complete = True
    control._identified = True
    control._sequence = 100
    control.set_port("new")
    assert control.get_status()["port"] == "new"
    assert not control.get_status()["trigger_ready"]
    assert control._trigger_deadline == 0 and control._sequence == 0
