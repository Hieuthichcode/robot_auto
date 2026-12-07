"""Admin-only manual motor controls, independent of robot serial startup."""

import hmac
from functools import wraps
from pathlib import Path
import secrets

from flask import Blueprint, jsonify, redirect, render_template_string, request, session


def create_stepper_blueprint(controller, trigger_controller):
    bp = Blueprint("stepper", __name__)
    root = Path(__file__).resolve().parent
    stepper_html = (root / "stepper_web.html").read_text(encoding="utf-8")

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("config_authenticated"):
                if request.path == "/stepper":
                    return redirect("/config/login")
                return jsonify(success=False, message="Cần đăng nhập quản trị viên"), 401
            if request.method == "POST":
                token = request.headers.get("X-CSRF-Token", "") or request.form.get("csrf_token", "")
                expected = session.get("admin_csrf", "")
                if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
                    return jsonify(success=False, message="Phiên xác thực không hợp lệ; tải lại trang"), 403
            return view(*args, **kwargs)
        return wrapped

    @bp.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @bp.post("/stepper/logout")
    @admin_required
    def logout():
        clients = session.pop("stepper_clients", [])
        session.pop("config_authenticated", None)
        session.pop("admin_csrf", None)
        try:
            controller.unregister(clients)
        finally:
            trigger_controller.unregister(clients)
        return redirect("/")

    @bp.get("/stepper")
    @admin_required
    def page():
        client_id = secrets.token_hex(16)
        controller.register(client_id)
        trigger_controller.register(client_id)
        if not session.get("admin_csrf"):
            session["admin_csrf"] = secrets.token_hex(32)
        # Limit signed cookie size while permitting a few open control tabs.
        session["stepper_clients"] = (session.get("stepper_clients", []) + [client_id])[-8:]
        return render_template_string(stepper_html, client_id=client_id,
                                      csrf_token=session["admin_csrf"])

    @bp.get("/stepper/status")
    @admin_required
    def status():
        return jsonify(success=True, **controller.status(), trigger=trigger_controller.status())

    @bp.post("/stepper/command")
    @bp.post("/stepper/trigger")
    @bp.post("/stepper/speed")
    @admin_required
    def command():
        data = request.get_json(silent=True)
        if data is None:
            data = request.form.to_dict()
            try:
                data["sequence"] = int(data.get("sequence", ""))
            except (TypeError, ValueError):
                pass
        if not isinstance(data, dict):
            return jsonify(success=False, message="Lệnh không hợp lệ"), 400
        if data.get("client_id") not in session.get("stepper_clients", []):
            return jsonify(success=False, message="Trang điều khiển không hợp lệ; tải lại trang"), 403
        try:
            if request.path == "/stepper/speed":
                result = controller.set_speed(data["client_id"], data.get("sequence"), data.get("pulse_hz"))
            elif request.path == "/stepper/trigger":
                active = data.get("active")
                if not request.is_json and active in ("true", "false"):
                    active = active == "true"
                result = trigger_controller.set_active(data["client_id"], data.get("sequence"), active, data.get("renew", False))
                trigger_controller.start_worker()
            else:
                result = controller.command(data["client_id"], data.get("sequence"), data.get("direction"), data.get("renew", False))
                controller.start_worker()
            return jsonify(success=True, **result)
        except ValueError as exc:
            return jsonify(success=False, message=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(success=False, message=str(exc)), 503

    return bp
