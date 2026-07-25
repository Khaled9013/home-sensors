"""
router.py — the page and the API for the Home Sensors app.

Paths here are relative: the app is mounted at /apps/ir_sender, so "/" below is
that page and "/api/devices" is /apps/ir_sender/api/devices. Every route checks
that the signed-in user is allowed to use this app.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect

from app import models
from app.auth import authenticate_ws, require_app_access
from app.templating import render

from . import service, state, structure_codec
from .sender import send_ir

log = logging.getLogger("ir_sender.router")

router = APIRouter()

SLUG = "ir_sender"
_access = require_app_access(SLUG)


# ── shared helpers ──────────────────────────────────────────────────────────────

async def _body_dict(request: Request) -> dict:
    """Read the body as a dict, whether it arrived as JSON or as a form."""
    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        try:
            data = await request.json()
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}
    form = await request.form()
    return dict(form)


def _get_device_or_404(esp_id: int):
    dev = models.get_device(esp_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="unknown device")
    return dev


def _get_definition_or_404(esp_id: int) -> dict:
    definition = models.get_definition(esp_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="no definition uploaded for this device")
    return definition


# ── page ─────────────────────────────────────────────────────────────────────────

@router.get("/")
async def index(request: Request, user=Depends(_access)):
    return render(
        request,
        "apps/ir_sender/index.html",
        user=user,
        active_slug=SLUG,
        devices=state.all_devices_view(),
    )


# ── device list / scan ────────────────────────────────────────────────────────────

@router.get("/api/devices")
async def api_devices(user=Depends(_access)):
    return state.all_devices_view()


@router.post("/api/scan")
async def api_scan(user=Depends(_access)):
    await service.scan_now()
    return {"ok": True}


@router.post("/api/devices/{esp_id}/rename")
async def api_rename(esp_id: int, request: Request, user=Depends(_access)):
    _get_device_or_404(esp_id)
    body = await _body_dict(request)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    models.rename_device(esp_id, name)
    await service.hub.notify_devices()
    return state.device_view(models.get_device(esp_id))


# ── definition upload / fetch ─────────────────────────────────────────────────────

@router.post("/api/devices/{esp_id}/definition")
async def api_upload_definition(esp_id: int, request: Request, user=Depends(_access)):
    _get_device_or_404(esp_id)

    ctype = request.headers.get("content-type", "")
    if "multipart/form-data" in ctype:
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail="multipart upload must include a 'file' field")
        text = (await upload.read()).decode("utf-8", errors="replace")
    else:
        text = (await request.body()).decode("utf-8", errors="replace")

    if not text.strip():
        raise HTTPException(status_code=400, detail="empty upload")

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid JSON: {e}")

    if not isinstance(parsed, dict) or "schema_version" not in parsed:
        raise HTTPException(status_code=400, detail="missing schema_version")
    commands = parsed.get("commands")
    if not isinstance(commands, list):
        raise HTTPException(status_code=400, detail="missing commands[] list")

    models.set_definition(esp_id, text)
    await service.hub.notify_devices()
    return {
        "ok": True,
        "commands": [c.get("name") for c in commands if isinstance(c, dict) and c.get("name")],
    }


@router.get("/api/devices/{esp_id}/definition")
async def api_get_definition(esp_id: int, user=Depends(_access)):
    _get_device_or_404(esp_id)
    definition = _get_definition_or_404(esp_id)

    commands = [
        c["name"] for c in definition.get("commands", []) if isinstance(c, dict) and c.get("name")
    ]
    last_sent = models.get_last_sent(esp_id)
    frequency = definition.get("frequency")

    structure_view = None
    structure = definition.get("structure")
    if structure:
        current = structure_codec.current_field_values(
            structure, last_sent["raw"] if last_sent else None
        )
        structure_view = {
            "fields": [
                {"name": f["name"], "range": f.get("range"), "current": current.get(f["name"])}
                for f in structure.get("fields", [])
            ]
        }

    return {
        "esp_id": esp_id,
        "frequency": frequency,
        "commands": commands,
        "structure": structure_view,
        "last_sent": last_sent,
    }


# ── send a command ─────────────────────────────────────────────────────────────────

@router.post("/api/devices/{esp_id}/send")
async def api_send(esp_id: int, request: Request, user=Depends(_access)):
    dev = _get_device_or_404(esp_id)
    if not dev["ip"]:
        raise HTTPException(status_code=400, detail="device has no known IP yet")
    definition = _get_definition_or_404(esp_id)

    body = await _body_dict(request)
    command_name = body.get("command")
    if not command_name:
        raise HTTPException(status_code=400, detail="command is required")

    cmd = next(
        (
            c
            for c in definition.get("commands", [])
            if isinstance(c, dict) and c.get("name") == command_name
        ),
        None,
    )
    if cmd is None:
        raise HTTPException(status_code=404, detail=f"unknown command '{command_name}'")

    frequency = definition.get("frequency", 38000)
    result = await send_ir(dev["ip"], frequency, cmd["raw"])
    if result.get("ok"):
        models.set_last_sent(esp_id, frequency, cmd["raw"])
    return result


# ── stateful field edit ───────────────────────────────────────────────────────────

@router.post("/api/devices/{esp_id}/field")
async def api_field_edit(esp_id: int, request: Request, user=Depends(_access)):
    dev = _get_device_or_404(esp_id)
    if not dev["ip"]:
        raise HTTPException(status_code=400, detail="device has no known IP yet")
    definition = _get_definition_or_404(esp_id)

    structure = definition.get("structure")
    if not structure:
        # Normal for a file that only lists whole commands.
        raise HTTPException(status_code=400, detail="no editable fields for this device")

    body = await _body_dict(request)
    field_name = body.get("field")
    value = body.get("value")
    if not field_name or value is None:
        raise HTTPException(status_code=400, detail="field and value are required")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="value must be an integer")

    last_sent = models.get_last_sent(esp_id)
    if last_sent is not None:
        base_raw, frequency = last_sent["raw"], last_sent["frequency"]
    else:
        commands = definition.get("commands", [])
        if not commands:
            raise HTTPException(status_code=400, detail="no base command available to derive state from")
        base_raw = commands[0]["raw"]
        frequency = definition.get("frequency", 38000)

    try:
        new_raw = structure_codec.apply_field_edit(structure, base_raw, field_name, value)
    except structure_codec.StructureError as e:
        raise HTTPException(status_code=400, detail=str(e))

    result = await send_ir(dev["ip"], frequency, new_raw)
    if result.get("ok"):
        models.set_last_sent(esp_id, frequency, new_raw)
    result["field"] = field_name
    result["value"] = value
    return result


# ── websocket ──────────────────────────────────────────────────────────────────────

@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    user = await authenticate_ws(websocket)
    if user is None or not models.user_can_access(user, SLUG):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    await service.hub.connect(websocket)
    try:
        await websocket.send_json({"type": "devices", "devices": state.all_devices_view()})
        while True:
            # Nothing is expected from the browser; just wait until it leaves.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        service.hub.disconnect(websocket)
