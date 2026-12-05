# -*- coding: utf-8 -*-
"""罐头杀菌釜台 · aiohttp 多 HTML 真翻页 + JSON API。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from aiohttp import web

from auth import ensure_users, login, user_of
from db import ensure_db
from seed import seed_data
from session_util import COOKIE, current_user, require_login, require_write
from services import batch_gate, cert_svc
from services.policy import policy_bundle

FRONTEND = Path(os.environ.get("CANRETORT_FRONTEND") or str(Path(__file__).resolve().parents[1] / "frontend"))
PAGE_SLUGS = [
    "cans",
    "vents",
    "curves",
    "fzeros",
    "cools",
    "inspections",
    "incubations",
    "certificates",
]
API_MAP = {
    "cans": "can_svc",
    "vents": "vent_svc",
    "curves": "curve_svc",
    "fzeros": "fzero_svc",
    "cools": "cool_svc",
    "inspections": "insp_svc",
    "incubations": "incu_svc",
    "certificates": "cert_svc",
}


def json_response(data, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data, ensure_ascii=False),
        status=status,
        content_type="application/json",
        charset="utf-8",
    )


async def read_json(request: web.Request) -> dict:
    try:
        data = await request.json()
    except Exception as exc:
        raise web.HTTPBadRequest(text=json.dumps({"error": "请求体不是 JSON"}, ensure_ascii=False)) from exc
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text=json.dumps({"error": "请求体须为对象"}, ensure_ascii=False))
    return data


def html_file(name: str) -> web.Response:
    path = FRONTEND / name
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.Response(text=path.read_text(encoding="utf-8"), content_type="text/html", charset="utf-8")


async def page_login(_request: web.Request) -> web.Response:
    return html_file("login.html")


async def page_home(request: web.Request) -> web.Response:
    if not current_user(request):
        raise web.HTTPFound("/login")
    return html_file("cans.html")


def _page_handler(name: str):
    async def _handler(request: web.Request) -> web.Response:
        if not current_user(request):
            raise web.HTTPFound("/login")
        return html_file(name)

    return _handler


async def api_login(request: web.Request) -> web.Response:
    body = await read_json(request)
    token = login(str(body.get("username") or ""), str(body.get("password") or ""))
    if not token:
        return json_response({"error": "用户名或密码错误"}, 401)
    resp = json_response({"ok": True, "user": user_of(token), "token": token})
    resp.set_cookie(COOKIE, token, httponly=True, path="/", max_age=12 * 3600)
    return resp


async def api_logout(_request: web.Request) -> web.Response:
    resp = json_response({"ok": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def api_me(request: web.Request) -> web.Response:
    u = require_login(request)
    return json_response({"user": u})


async def api_policy(request: web.Request) -> web.Response:
    require_login(request)
    return json_response(policy_bundle())


async def api_snapshot(request: web.Request) -> web.Response:
    require_login(request)
    batch_no = request.rel_url.query.get("batch_no") or ""
    return json_response(batch_gate.snapshot(batch_no))


async def api_triage(request: web.Request) -> web.Response:
    require_login(request)
    return json_response(batch_gate.triage())


async def api_board(request: web.Request) -> web.Response:
    require_login(request)
    return json_response(batch_gate.board())


async def api_cert_archive_list(request: web.Request) -> web.Response:
    require_login(request)
    return json_response({"items": cert_svc.list_archive()})


async def api_cert_issue(request: web.Request) -> web.Response:
    """联读席签发：唯一把合格单抬成已签发的 HTTP 口。

    阻塞式 SQLite 占用锁事务放到线程池，使同窗两路 HTTP 抢抬签也能真并发争用锁。
    """
    u = require_write(request)
    item_id = int(request.match_info["item_id"])
    await read_json(request)  # 允许空/任意 body；行为以会话角色与服务端闸为准
    loop = asyncio.get_running_loop()
    try:
        item = await loop.run_in_executor(
            None, lambda: batch_gate.joint_issue_cert(item_id, u["username"])
        )
    except cert_svc.CertIssueOccupied as e:
        return json_response(
            {"error": str(e), "code": "occupied", "item": e.item}, status=409
        )
    except cert_svc.CertIssueBlocked as e:
        return json_response(
            {"error": str(e), "code": "blocked", "reject_reason": e.reason, "item": e.item},
            status=422,
        )
    except ValueError as e:
        return web.HTTPBadRequest(text=json.dumps({"error": str(e)}, ensure_ascii=False))
    return json_response({"ok": True, "item": item})


async def api_cert_archive(request: web.Request) -> web.Response:
    u = require_write(request)
    item_id = int(request.match_info["item_id"])
    try:
        item = cert_svc.archive_cert(item_id, u["username"])
    except ValueError as e:
        raise web.HTTPBadRequest(text=json.dumps({"error": str(e)}, ensure_ascii=False)) from e
    return json_response({"ok": True, "item": item})


def api_list_factory(slug: str):
    async def _h(request: web.Request):
        require_login(request)
        mod = API_MAP[slug]
        from importlib import import_module

        svc = import_module(f"services.{mod}")
        return json_response({"items": svc.list_items()})

    return _h


def api_sum_factory(slug: str):
    async def _h(request: web.Request):
        require_login(request)
        mod = API_MAP[slug]
        from importlib import import_module

        svc = import_module(f"services.{mod}")
        return json_response(svc.summarize())

    return _h


def api_create_factory(slug: str):
    async def _h(request: web.Request):
        u = require_write(request)
        mod = API_MAP[slug]
        from importlib import import_module

        svc = import_module(f"services.{mod}")
        body = await read_json(request)
        try:
            item = svc.create_item(body, u["username"])
        except ValueError as e:
            raise web.HTTPBadRequest(text=json.dumps({"error": str(e)}, ensure_ascii=False))
        return json_response({"item": item})

    return _h


def api_status_factory(slug: str):
    async def _h(request: web.Request):
        u = require_write(request)
        mod = API_MAP[slug]
        from importlib import import_module

        svc = import_module(f"services.{mod}")
        body = await read_json(request)
        item_id = int(request.match_info["item_id"])
        try:
            item = svc.update_status(item_id, str(body.get("status") or ""), u["username"])
        except ValueError as e:
            raise web.HTTPBadRequest(text=json.dumps({"error": str(e)}, ensure_ascii=False))
        return json_response({"item": item})

    return _h


async def static_handler(request: web.Request) -> web.Response:
    rel = request.match_info.get("path", "")
    base = FRONTEND.resolve()
    fp = (FRONTEND / rel).resolve()
    if not str(fp).startswith(str(base)):
        raise web.HTTPForbidden()
    if not fp.is_file():
        raise web.HTTPNotFound()
    ctype = "application/octet-stream"
    if fp.suffix == ".css":
        ctype = "text/css"
    elif fp.suffix == ".js":
        ctype = "application/javascript"
    charset = "utf-8" if ctype != "application/octet-stream" else None
    return web.Response(body=fp.read_bytes(), content_type=ctype, charset=charset)


def create_app() -> web.Application:
    ensure_users()
    ensure_db()
    seed_data()
    app = web.Application()
    app.router.add_get("/login", page_login)
    app.router.add_get("/", page_home)
    for slug in PAGE_SLUGS:
        app.router.add_get(f"/{slug}.html", _page_handler(f"{slug}.html"))
    app.router.add_post("/api/login", api_login)
    app.router.add_post("/api/logout", api_logout)
    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/policy", api_policy)
    app.router.add_get("/api/gate/snapshot", api_snapshot)
    app.router.add_get("/api/gate/triage", api_triage)
    app.router.add_get("/api/gate/board", api_board)
    # CR-F08 联读席签发 / 归档屉（合格单专用，优先于通用状态口）
    app.router.add_get("/api/certificates/archive", api_cert_archive_list)
    app.router.add_post("/api/certificates/{item_id}/issue", api_cert_issue)
    app.router.add_post("/api/certificates/{item_id}/archive", api_cert_archive)
    app.router.add_get("/static/{path:.*}", static_handler)
    for slug in API_MAP:
        app.router.add_get(f"/api/{slug}", api_list_factory(slug))
        app.router.add_get(f"/api/{slug}/summary", api_sum_factory(slug))
        app.router.add_post(f"/api/{slug}", api_create_factory(slug))
        app.router.add_post(f"/api/{slug}/{{item_id}}/status", api_status_factory(slug))
    return app