import ast
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from flask import Flask, jsonify, redirect, request, session, url_for

import network_info


def test_live_interface_addresses_and_client_route(monkeypatch):
    monkeypatch.setattr(network_info.sys, 'platform', 'linux')
    monkeypatch.setattr(network_info, 'local_ipv4_addresses', lambda: ['10.0.0.2'])
    monkeypatch.setattr(network_info.socket, 'gethostname', lambda: 'pi')
    monkeypatch.setattr(network_info.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        stdout='192.168.8.101 10.0.0.2 127.0.0.1 169.254.1.2 0.0.0.0 ::1 bad'))
    sock = MagicMock()
    sock.__enter__.return_value.getsockname.return_value = ('192.168.8.101', 1234)
    monkeypatch.setattr(network_info.socket, 'socket', lambda *a: sock)
    assert network_info.get_network_info('192.168.8.100') == {
        'hostname': 'pi', 'addresses': ['192.168.8.101', '10.0.0.2'], 'ssh_user': 'pi'}


def test_missing_interfaces_do_not_invent_an_ip(monkeypatch):
    monkeypatch.setattr(network_info.sys, 'platform', 'linux')
    monkeypatch.setattr(network_info, 'local_ipv4_addresses', lambda: [])
    def unavailable(*a, **k):
        raise OSError('unavailable')
    monkeypatch.setattr(network_info.subprocess, 'run', unavailable)
    monkeypatch.setattr(network_info.socket, 'socket', unavailable)
    assert network_info.get_network_info('192.168.8.100')['addresses'] == []


def test_addresses_are_read_again_after_dhcp_change(monkeypatch):
    monkeypatch.setattr(network_info.sys, 'platform', 'win32')
    current = ['192.168.8.100']
    monkeypatch.setattr(network_info, 'local_ipv4_addresses', lambda: current[:])
    assert network_info.get_network_info('127.0.0.1')['addresses'] == current
    current[:] = ['192.168.8.101']
    assert network_info.get_network_info('127.0.0.1')['addresses'] == current


def test_endpoint_requires_login_and_disables_cache():
    # Import actual routes without starting serial/GPIO threads from app.py.
    path = Path(__file__).resolve().parents[1] / 'app.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in {'config_login_required', 'network_info'}]
    app = Flask(__name__)
    app.secret_key = 'test'
    calls = []
    def info(peer):
        calls.append(peer)
        return {'hostname': 'pi', 'addresses': ['192.168.8.101'], 'ssh_user': 'pi'}
    namespace = dict(globals(), app=app, get_network_info=info)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)
    client = app.test_client()
    assert client.get('/networkInfo').status_code == 401
    assert not calls
    with client.session_transaction() as s:
        s['config_authenticated'] = True
    response = client.get('/networkInfo')
    assert response.status_code == 200
    assert response.json['addresses'] == ['192.168.8.101']
    assert response.headers['Cache-Control'] == 'no-store'
    assert calls == ['127.0.0.1']
