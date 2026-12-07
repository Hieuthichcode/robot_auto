from unittest.mock import Mock

import mdns_service as mdns


def test_windows_does_not_claim_robot_hostname(monkeypatch):
    monkeypatch.delenv('ROBOT_MDNS_ENABLED', raising=False)
    monkeypatch.setattr(mdns.sys, 'platform', 'win32')
    constructor = Mock()
    monkeypatch.setattr(mdns, 'Zeroconf', constructor)
    service = mdns.MdnsAdvertiser(80)
    assert service.start() is False
    service.stop()
    constructor.assert_not_called()


def test_native_avahi_owns_control_hostname(monkeypatch):
    monkeypatch.delenv('ROBOT_MDNS_ENABLED', raising=False)
    monkeypatch.setattr(mdns.sys, 'platform', 'linux')
    monkeypatch.setattr(mdns.Path, 'read_text', lambda self: '[server]\nhost-name=control\n')
    assert mdns.python_mdns_enabled() is False


def test_linux_without_config_keeps_legacy_support(monkeypatch):
    monkeypatch.delenv('ROBOT_MDNS_ENABLED', raising=False)
    monkeypatch.setattr(mdns.sys, 'platform', 'linux')
    monkeypatch.setattr(mdns.Path, 'read_text', lambda self: '[server]\n#host-name=control\n')
    assert mdns.python_mdns_enabled() is True


def test_explicit_override(monkeypatch):
    monkeypatch.setattr(mdns.sys, 'platform', 'win32')
    monkeypatch.setenv('ROBOT_MDNS_ENABLED', '1')
    assert mdns.python_mdns_enabled() is True
    monkeypatch.setenv('ROBOT_MDNS_ENABLED', '0')
    assert mdns.python_mdns_enabled() is False
