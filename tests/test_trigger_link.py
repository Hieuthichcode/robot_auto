import pytest

import control_link
from control_link import ControlLink
from control_protocol import ControlFlags


class Shared:
    def get_control_snapshot(self):
        return {"lidar_valid": False, "lidar_detected": True, "route_running": False}


@pytest.fixture
def link(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(control_link.time, "monotonic", lambda: now[0])
    link = ControlLink(Shared())
    link._set_connected(True)
    link._startup_complete = True
    link._consume_diagnostics(b"status=STOP CH1=1500 CH2=1500 pi_frames=5 seedSpeed=0 aux_proto=2 trigger=0\n")
    return link, now


def test_trigger_lease_is_independent_of_lidar_and_expires(link):
    link, now = link
    link.request_trigger(True, link.get_status()["link_generation"])
    command = link._build_command(False)
    assert command.flags & ControlFlags.STOP_REQUEST  # traction still stopped
    assert command.trigger_active
    now[0] += 0.201
    assert not link._build_command(False).trigger_active


def test_stop_and_startup_suppress_trigger(link):
    link, _ = link
    generation = link.get_status()["link_generation"]
    link.request_trigger(True, generation)
    assert not link._build_command(True).trigger_active
    link.request_trigger(False)
    assert not link._build_command(False).trigger_active
    link.request_trigger(True, generation)
    link.request_stop()
    assert not link._build_command(False).trigger_active


def test_reconnect_clears_lease_and_rejects_old_generation(link):
    link, _ = link
    generation = link.get_status()["link_generation"]
    link.request_trigger(True, generation)
    link._set_connected(False)
    link._set_connected(True)
    link._startup_complete = True
    link._consume_diagnostics(b"status=STOP CH1=1500 CH2=1500 pi_frames=5 seedSpeed=0 aux_proto=2\n")
    assert not link._build_command(False).trigger_active
    with pytest.raises(RuntimeError):
        link.request_trigger(True, generation)


def test_old_firmware_or_stale_diagnostics_cannot_enable_trigger(link):
    link, now = link
    generation = link.get_status()["link_generation"]
    now[0] += 1.1
    with pytest.raises(RuntimeError):
        link.request_trigger(True, generation)
    link._set_connected(False)
    link._set_connected(True)
    link._startup_complete = True
    link._consume_diagnostics(b"status=STOP CH1=1500 CH2=1500 pi_frames=5 seedSpeed=0\n")
    assert not link.get_status()["trigger_ready"]
    with pytest.raises(RuntimeError):
        link.request_trigger(True, link.get_status()["link_generation"])
