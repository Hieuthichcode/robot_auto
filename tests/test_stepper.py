import ast
import hmac
import secrets
from functools import wraps
import sys
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, jsonify, redirect, render_template_string, request, session, url_for
import pytest

from stepper_control import PigpioStepper, StepperController
from stepper_routes import create_stepper_blueprint
from hold_output import HoldOutputController, NanoHoldOutput


class Backend:
    pulse_hz = 400

    def __init__(self):
        self.initialized = 0
        self.stops = 0
        self.bursts = []
        self.is_busy = False

    def initialize(self):
        self.initialized += 1

    def stop(self):
        self.stops += 1
        self.is_busy = False

    def busy(self):
        return self.is_busy

    def burst(self, direction):
        self.bursts.append(direction)
        self.is_busy = True

    def close(self):
        self.stop()


@pytest.fixture
def rig():
    now = [0.0]
    backend = Backend()
    control = StepperController(backend, clock=lambda: now[0])
    control.register("one")
    control.register("two")
    return control, backend, now


def test_no_gpio_on_startup_or_idle_stop(rig):
    control, backend, _ = rig
    control.tick()
    control.command("one", 0, "stop")
    assert backend.initialized == 0
    assert backend.bursts == []


def test_heartbeat_expiry_stops_and_does_not_restart_on_late_renewal(rig):
    control, backend, now = rig
    control.command("one", 0, "forward")
    control.tick()
    assert backend.bursts == ["forward"]
    now[0] = 0.3
    control.command("one", 1, "forward", renew=True)
    now[0] = 0.91
    control.tick()
    assert control.status()["direction"] == "stop"
    with pytest.raises(ValueError, match="hết hạn"):
        control.command("one", 2, "forward", renew=True)
    assert len(backend.bursts) == 1


def test_late_start_cannot_override_newer_stop(rig):
    control, backend, _ = rig
    control.command("one", 2, "stop")
    control.command("one", 1, "forward")
    control.tick()
    assert backend.initialized == 0
    assert backend.bursts == []


def test_direction_change_stops_previous_wave_before_new_burst(rig):
    control, backend, _ = rig
    control.command("one", 0, "forward")
    control.tick()
    stops = backend.stops
    control.command("one", 1, "reverse")
    assert backend.stops == stops + 1
    control.tick()
    assert backend.bursts == ["forward", "reverse"]


def test_busy_wave_is_not_restarted_by_heartbeat(rig):
    control, backend, _ = rig
    control.command("one", 0, "forward")
    control.tick()
    control.command("one", 1, "forward", renew=True)
    control.tick()
    assert backend.bursts == ["forward"]


def test_another_page_cannot_take_over_but_can_stop(rig):
    control, backend, _ = rig
    control.command("one", 0, "forward")
    with pytest.raises(ValueError, match="trang khác"):
        control.command("two", 0, "reverse")
    control.command("two", 1, "stop")
    with pytest.raises(ValueError, match="hết hạn"):
        control.command("one", 1, "forward", renew=True)
    assert control.status()["direction"] == "stop"


@pytest.mark.parametrize("sequence,direction", [(True, "forward"), (-1, "forward"), (1.2, "forward"), (0, "invalid")])
def test_invalid_commands_do_not_touch_gpio(rig, sequence, direction):
    control, backend, _ = rig
    with pytest.raises(ValueError):
        control.command("one", sequence, direction)
    assert backend.initialized == 0


def test_backend_error_latches_stopped_state(rig):
    control, backend, _ = rig
    control.command("one", 0, "forward")

    def fail():
        raise RuntimeError("Disconnected")

    backend.busy = fail
    control.tick()
    assert control.status()["direction"] == "stop"
    assert "Disconnected" in control.status()["error"]
    with pytest.raises(RuntimeError):
        control.command("one", 1, "forward")


class FakePi:
    connected = True

    def __init__(self):
        self.waves = []
        self.levels = {}
        self.sent = []

    def write(self, pin, level):
        self.levels[pin] = level
        return 0

    def set_mode(self, *args): return 0
    def wave_add_new(self): return 0
    def wave_add_generic(self, pulses):
        self.waves.append(pulses)
        return len(pulses)
    def wave_create(self): return len(self.waves) - 1
    def wave_send_once(self, wave):
        self.sent.append(wave)
        return 1
    def wave_tx_busy(self): return 0
    def wave_tx_stop(self): return 0
    def wave_delete(self, wave): return 0
    def stop(self): pass


def test_hardware_wave_is_finite_and_finishes_disabled(monkeypatch):
    pi = FakePi()
    monkeypatch.setitem(sys.modules, "pigpio", SimpleNamespace(
        pi=lambda: pi, OUTPUT=1, pulse=lambda on, off, delay: (on, off, delay)))
    backend = PigpioStepper()
    backend.initialize()
    assert pi.levels == {23: 1, 24: 0, 25: 0}
    assert len(pi.waves) == 2
    for wave in pi.waves:
        assert 100_000 <= sum(pulse[2] for pulse in wave) < 110_000
        assert wave[-1] == (1 << 23, 1 << 24, 20)
        assert sum(bool(on & (1 << 24)) for on, _, _ in wave) == 40
    assert pi.waves[0][0][0] & (1 << 25)
    assert pi.waves[1][0][1] & (1 << 25)
    backend.burst("forward")
    assert pi.sent == [0]
    backend.close()
    assert pi.levels[23] == 1
    assert pi.levels[24] == 0


@pytest.fixture
def web(rig, monkeypatch):
    control, backend, now = rig
    monkeypatch.setattr(control, "start_worker", lambda: None)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.testing = True
    trigger = HoldOutputController(Backend(), clock=lambda: now[0])
    monkeypatch.setattr(trigger, "start_worker", lambda: None)
    app.register_blueprint(create_stepper_blueprint(control, trigger))
    root = Path(__file__).resolve().parents[1]
    # Execute the existing login/logout functions without importing app.py,
    # which starts serial threads and other physical devices at import time.
    tree = ast.parse((root / "app.py").read_text(encoding="utf-8"))
    names = {"config_login_required", "config_login", "config_logout"}
    definitions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = dict(globals(), app=app, CONFIG_PASSWORD="0123",
                     stepper_controller=control, trigger_controller=trigger,
                     config_login_html_template=(root / "config_login.html").read_text(encoding="utf-8"))
    exec(compile(ast.Module(body=definitions, type_ignores=[]), "app.py", "exec"), namespace)

    @app.get("/config")
    def config_page():
        return "config"

    dashboard = (Path(__file__).resolve().parents[1] / "map.html").read_text(encoding="utf-8")

    @app.get("/")
    def index():
        return render_template_string(dashboard, DEFAULT_LATITUDE=0, DEFAULT_LONGITUDE=0)

    return app.test_client(), control, backend, trigger


def login(client):
    response = client.post("/config/login", data={"password": "0123"})
    assert response.status_code == 302
    response = client.get("/stepper")
    assert response.status_code == 200
    with client.session_transaction() as session:
        return session["stepper_clients"][-1], session["admin_csrf"]


def test_admin_visibility_and_direct_route_protection(web):
    client, _, backend, _ = web
    assert b'id="btnStepper"' not in client.get("/").data
    assert client.get("/stepper").status_code == 302
    assert client.get("/stepper/status").status_code == 401
    assert client.post("/stepper/command", json={"direction": "forward"}).status_code == 401
    client.post("/config/login", data={"password": "wrong"})
    assert b'id="btnStepper"' not in client.get("/").data
    login(client)
    assert b'id="btnStepper"' in client.get("/").data
    assert backend.initialized == 0


def test_commands_require_csrf_and_valid_page(web):
    client, _, backend, _ = web
    client_id, csrf = login(client)
    data = {"client_id": client_id, "sequence": 0, "direction": "forward"}
    assert client.post("/stepper/command", json=data).status_code == 403
    headers = {"X-CSRF-Token": csrf}
    assert client.post("/stepper/command", json={**data, "client_id": "forged"}, headers=headers).status_code == 403
    assert backend.initialized == 0
    assert client.post("/stepper/command", json=data, headers=headers).status_code == 200
    assert backend.initialized == 1


def test_logout_stops_and_revokes_inflight_commands(web):
    client, control, backend, trigger = web
    client_id, csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    client.post("/stepper/command", json={"client_id": client_id, "sequence": 0, "direction": "forward"}, headers=headers)
    control.tick()
    assert client.post("/stepper/logout", data={"csrf_token": csrf}).status_code == 302
    assert control.status()["direction"] == "stop"
    with pytest.raises(ValueError):
        control.command(client_id, 1, "forward")
    assert b'id="btnStepper"' not in client.get("/").data
    assert client.post("/stepper/command", json={}, headers=headers).status_code == 401


def test_beacon_stop_accepts_form_data(web):
    client, control, _, _ = web
    client_id, csrf = login(client)
    control.command(client_id, 0, "forward")
    response = client.post("/stepper/command", data={
        "client_id": client_id, "sequence": "1", "direction": "stop", "csrf_token": csrf})
    assert response.status_code == 200
    assert control.status()["direction"] == "stop"


def test_trigger_requires_login_csrf_and_explicit_boolean(web):
    client, _, _, trigger = web
    assert client.post("/stepper/trigger", json={"active": True}).status_code == 401
    client_id, csrf = login(client)
    data = {"client_id": client_id, "sequence": 0, "active": True}
    assert client.post("/stepper/trigger", json=data).status_code == 403
    headers = {"X-CSRF-Token": csrf}
    assert client.post("/stepper/trigger", json={**data, "active": "yes"}, headers=headers).status_code == 400
    assert client.post("/stepper/trigger", json=data, headers=headers).status_code == 200
    assert trigger.status()["active"]
    response = client.post("/stepper/trigger", data={
        "client_id": client_id, "sequence": "1", "active": "false", "csrf_token": csrf})
    assert response.status_code == 200
    assert not trigger.status()["active"]


@pytest.mark.parametrize("logout_path", ["/stepper/logout", "/config/logout"])
def test_both_logout_routes_stop_motor_and_trigger(web, logout_path):
    client, control, _, trigger = web
    client_id, csrf = login(client)
    control.command(client_id, 0, "forward")
    trigger.set_active(client_id, 0, True)
    assert client.post(logout_path, data={"csrf_token": csrf}).status_code == 302
    assert control.status()["direction"] == "stop"
    assert not trigger.status()["active"]
    with pytest.raises(ValueError):
        trigger.set_active(client_id, 1, True)
    assert client.get("/stepper/status").status_code == 401


def test_trigger_release_and_timeout_cannot_be_reversed_by_old_commands():
    now = [0.0]
    trigger = HoldOutputController(Backend(), clock=lambda: now[0])
    trigger.register("page")
    trigger.set_active("page", 0, True)
    trigger.tick()
    trigger.set_active("page", 2, False)
    trigger.set_active("page", 1, True)
    assert not trigger.status()["active"]
    trigger.set_active("page", 3, True)
    now[0] = 1.0
    trigger.tick()
    assert not trigger.status()["active"]
    with pytest.raises(ValueError):
        trigger.set_active("page", 4, True, renew=True)


class FakeControlLink:
    def __init__(self):
        self.ready = True
        self.generation = 1
        self.requests = []

    def get_status(self):
        return {"trigger_ready": self.ready, "link_generation": self.generation}

    def request_trigger(self, active, generation=None):
        if active and (not self.ready or generation != self.generation):
            raise RuntimeError("Link changed")
        self.requests.append(active)


def test_nano_backend_requires_ready_link_and_clears_output_on_release():
    link = FakeControlLink()
    backend = NanoHoldOutput(link)
    link.ready = False
    with pytest.raises(RuntimeError):
        backend.initialize()
    assert link.requests == []
    link.ready = True
    backend.initialize()
    backend.burst("forward")
    backend.stop()
    assert link.requests == [True, False]


def test_nano_reconnect_requires_release_and_new_press():
    link = FakeControlLink()
    control = HoldOutputController(NanoHoldOutput(link))
    control.register("page")
    control.set_active("page", 0, True)
    control.tick()
    link.generation += 1
    control.tick()
    assert not control.status()["active"]
    with pytest.raises(ValueError):
        control.set_active("page", 1, True, renew=True)
    control.set_active("page", 2, False)
    control.set_active("page", 3, True)
    control.tick()
    assert control.status()["active"]
    assert not control.status()["confirmed"]
    assert link.requests[-1] is True


def test_speed_persists_and_rebuilds_wave_only_on_next_press(tmp_path, monkeypatch):
    pi = FakePi()
    monkeypatch.setitem(sys.modules, "pigpio", SimpleNamespace(
        pi=lambda: pi, OUTPUT=1, pulse=lambda on, off, delay: (on, off, delay)))
    path = tmp_path / 'stepper_settings.json'
    controller = StepperController(PigpioStepper(), settings_path=path)
    controller.register('page')
    controller.command('page', 0, 'forward')
    controller.command('page', 1, 'stop')
    controller.set_speed('page', 2, 800)
    assert controller.status()['pulse_hz'] == 800
    assert controller.status()['ready'] is False
    assert pi.sent == []  # Saving never moves the motor.
    controller.command('page', 3, 'reverse')
    assert sum(bool(on & (1 << 24)) for on, _, _ in pi.waves[-1]) == 80
    controller.close()
    restored = StepperController(PigpioStepper(), settings_path=path)
    assert restored.status()['pulse_hz'] == 800
    assert restored.status()['ready'] is False


@pytest.mark.parametrize('speed', [True, 49, 2001, 400.5, '400', None])
def test_invalid_speed_never_changes_hardware(rig, speed):
    control, backend, _ = rig
    with pytest.raises(ValueError):
        control.set_speed('one', 0, speed)
    assert backend.initialized == 0
    assert control.status()['pulse_hz'] == 400


def test_speed_change_rejected_while_moving_and_for_stale_commands(rig):
    control, backend, _ = rig
    control.command('one', 0, 'forward')
    with pytest.raises(ValueError, match='dừng'):
        control.set_speed('two', 1, 800)
    assert control.status()['pulse_hz'] == 400
    control.command('one', 2, 'stop')
    with pytest.raises(ValueError, match='cũ'):
        control.set_speed('one', 1, 800)
    control.set_speed('one', 3, 800)
    control.command('one', 2, 'forward')
    assert control.status()['direction'] == 'stop'


def test_speed_route_requires_admin_csrf_and_registered_page(web):
    client, control, backend, _ = web
    assert client.post('/stepper/speed', json={}).status_code == 401
    client_id, csrf = login(client)
    data = {'client_id':client_id, 'sequence':0, 'pulse_hz':600}
    assert client.post('/stepper/speed', json=data).status_code == 403
    response = client.post('/stepper/speed', json=data, headers={'X-CSRF-Token':csrf})
    assert response.status_code == 200
    assert response.json['pulse_hz'] == 600
    assert backend.initialized == 0
