#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cr08_patrol_http · CR-F08 真机巡页 + HTTP 决策走查（对已启动的 backend/main.py）。

巡验链路（全部走真实 HTTP，不调用服务层函数）：
  A. 鉴权边界：未登录页面 302、未登录 API 401；observer 只读账号可翻页/读 API，
     但 POST 抬签被 require_write 挡 403（联读席只挡草稿抬签，角色边界不越权）；
  B. 蒸汽八页扫完：/login + 8 个 HTML 页（含五页核心：合格单/F0/曲线/冷却/装罐）
     + CSS/JS 资产，逐页 200 且含本页域内标记；8 个 /api/<slug> 列表与 summary 200；
  C. 决策全流程（dispatcher）：
     草稿双行纹章银灰对读 -> 联读快照七闸外仅剩 cert 自身未签 blocked_count=1
     -> POST 正本 issue 200 挂签发绿/角标绑草稿键 -> 再抬 409 occupied
     -> 抬草稿影 422 blocked（批次唯一正式集，拒因留影条）
     -> 通用状态口/新建口冒充已签发均 400 -> 沉影归档 200
     -> 归档屉见影且仍 draft 银灰 -> 快照 blocked_count=0「主链可出库」、
        正式轨=CERT-景迈03、草稿轨清空、归档轨=影；triage 含归档影提示。

用法：先起服务（scripts/cr08_patrol.sh 会自动起），再：
  /tmp/cr08venv/bin/python scripts/cr08_patrol_http.py --base-url http://127.0.0.1:13807
退出码 0 = 巡验全过。
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BATCH = "BATCH-景迈03"
BATCH_Q = urllib.parse.quote(BATCH, safe="")
CERT_MAIN = "CERT-景迈03"
CERT_SHADOW = "CERT-景迈03-影"

PAGES = {
    "login": ("/login", "登录"),
    "cans": ("/cans.html", "装罐批"),
    "vents": ("/vents.html", "排气"),
    "curves": ("/curves.html", "曲线"),
    "fzeros": ("/fzeros.html", "F0"),
    "cools": ("/cools.html", "冷却"),
    "inspections": ("/inspections.html", "商检"),
    "incubations": ("/incubations.html", "保温"),
    "certificates": ("/certificates.html", "出库合格单"),
}
API_SLUGS = ["cans", "vents", "curves", "fzeros", "cools",
             "inspections", "incubations", "certificates"]


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.fail_names: list[str] = []

    def check(self, name: str, cond: bool, detail: str = "") -> bool:
        ok = bool(cond)
        if ok:
            self.passed += 1
            print(f"  ✓ {name}")
        else:
            self.failed += 1
            self.fail_names.append(name)
            print(f"  ✗ {name}  -> {detail}")
        return ok


def request(base: str, method: str, path: str, token: str | None = None,
            body: dict | None = None):
    url = base + path
    data = json.dumps(body if body is not None else {}).encode("utf-8") if body is not None or method == "POST" else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if token:
        headers["X-Canretort-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, raw, dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        return e.code, raw, dict(e.headers or {})


def raw_status(base: str, path: str) -> tuple[int, str]:
    """不跟随重定向，取原始状态码与 Location（用于未登录 302 判定）。"""
    from urllib.parse import urlparse

    u = urlparse(base)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=15)
    try:
        conn.request("GET", path, headers={"Host": u.netloc})
        resp = conn.getresponse()
        loc = resp.getheader("Location") or ""
        resp.read()
        return resp.status, loc
    finally:
        conn.close()


def jload(raw: str) -> dict:
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:13807")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    ck = Checker()

    print("=" * 90)
    print("CR-F08 真机巡页 + HTTP 决策走查  base =", base)
    print("=" * 90)

    # ---------- A. 鉴权边界 ----------
    print("\n[A] 鉴权边界 / 角色分轨")
    code, location = raw_status(base, "/certificates.html")
    ck.check("未登录访问合格单页 -> 302 跳 /login", code == 302 and "/login" in location,
             f"code={code} location={location}")
    code, raw, _ = request(base, "GET", "/api/certificates")
    ck.check("未登录访问 API -> 401", code == 401, f"code={code} body={raw[:120]}")

    code, raw, _ = request(base, "POST", "/api/login", body={"username": "dispatcher", "password": "canretort"})
    login_d = jload(raw)
    disp = login_d.get("token")
    ck.check("dispatcher 登录拿 token", code == 200 and bool(disp), f"code={code} body={raw[:160]}")
    code, raw, _ = request(base, "POST", "/api/login", body={"username": "observer", "password": "canretort"})
    login_o = jload(raw)
    obs = login_o.get("token")
    ck.check("observer 登录拿 token", code == 200 and bool(obs), f"code={code} body={raw[:160]}")
    code, raw, _ = request(base, "GET", "/api/me", token=obs)
    ck.check("observer 角色=只读 observer", jload(raw).get("user", {}).get("role") == "observer", raw[:160])

    # ---------- B. 蒸汽八页 + 资产 + 八 API ----------
    print("\n[B] 蒸汽八页扫完（HTML + 静态资产 + 列表 API）")
    for key, (path, marker) in PAGES.items():
        token = disp if key != "login" else None
        code, raw, _ = request(base, "GET", path, token=token)
        ck.check(f"页面 {path} -> 200 且含标记「{marker}」", code == 200 and marker in raw,
                 f"code={code} len={len(raw)} marker_missing={marker not in raw}")
    for asset, marker in [("/static/css/canretort.css", "seal-draft"),
                          ("/static/js/common.js", "sealHTML"),
                          ("/static/js/pages/certificates.js", "/issue")]:
        code, raw, _ = request(base, "GET", asset, token=disp)
        ck.check(f"资产 {asset} -> 200 含 {marker}", code == 200 and marker in raw,
                 f"code={code} len={len(raw)}")
    css_code, css_raw, _ = request(base, "GET", "/static/css/canretort.css", token=disp)
    ck.check("草稿纹章 CSS 锁银灰（#e2e7eb，绝不签绿）",
             ".seal-draft" in css_raw and "#e2e7eb" in css_raw and ".seal-issued" in css_raw,
             "CSS 缺少 CR-F08 纹章锁")

    for slug in API_SLUGS:
        code, raw, _ = request(base, "GET", f"/api/{slug}", token=disp)
        d = jload(raw)
        ck.check(f"API /api/{slug} -> 200 items 列表", code == 200 and isinstance(d.get("items"), list),
                 f"code={code} body={raw[:120]}")
        code, raw, _ = request(base, "GET", f"/api/{slug}/summary", token=disp)
        ck.check(f"API /api/{slug}/summary -> 200", code == 200 and "by_status" in raw or code == 200,
                 f"code={code} body={raw[:120]}")

    # observer 可读页/API
    code, _, _ = request(base, "GET", "/api/certificates", token=obs)
    ck.check("observer 只读 GET 合格单列表 -> 200", code == 200, f"code={code}")

    # ---------- C. 决策全流程 ----------
    print("\n[C] CERT-景迈03 草稿 -> 联读拍板 -> 分轨只读 全流程")
    code, raw, _ = request(base, "GET", "/api/certificates", token=disp)
    items = jload(raw).get("items", [])
    main = next((i for i in items if i.get("cert_no") == CERT_MAIN), None)
    shadow = next((i for i in items if i.get("cert_no") == CERT_SHADOW), None)
    ck.check("列表含正本 CERT-景迈03 且为草稿银灰纹章",
             main is not None and main["status"] == "草稿"
             and main["emblem_key"] == f"draft:{CERT_MAIN}"
             and main["badge"]["tone"] == "draft" and main["badge"]["cls"] == "seal-draft",
             json.dumps(main, ensure_ascii=False)[:300])
    ck.check("列表含草稿影 CERT-景迈03-影 且同样银灰（未被错涂签绿）",
             shadow is not None and shadow["status"] == "草稿"
             and shadow["badge"]["tone"] == "draft" and shadow["badge"]["cls"] == "seal-draft",
             json.dumps(shadow, ensure_ascii=False)[:300])
    main_id = main["id"] if main else -1
    shadow_id = shadow["id"] if shadow else -1

    code, raw, _ = request(base, "GET", "/api/certificates/archive", token=disp)
    ck.check("决策前归档屉为空", code == 200 and jload(raw).get("items") == [], raw[:160])

    code, raw, _ = request(base, "GET", f"/api/gate/snapshot?batch_no={BATCH_Q}", token=disp)
    snap0 = jload(raw)
    read0 = snap0.get("readiness", {})
    blocked_codes_0 = [c["code"] for c in read0.get("blocked", [])]
    print("    决策前 readiness:", json.dumps(
        {"blocked_count": read0.get("blocked_count"), "blocked_codes": blocked_codes_0,
         "summary_zh": read0.get("summary_zh")}, ensure_ascii=False))
    ck.check("齐套主链决策前仅 cert_issued 一闸未过（七上游全绿）",
             read0.get("blocked_count") == 1 and blocked_codes_0 == ["cert_issued"],
             f"blocked={blocked_codes_0}")
    tracks0 = snap0.get("cert_tracks", {})
    ck.check("决策前分轨：formal 为空，草稿轨含正本与影且皆 draft",
             tracks0.get("formal") is None
             and {d["cert_no"] for d in tracks0.get("drafts", [])} >= {CERT_MAIN, CERT_SHADOW}
             and all(d["badge"]["tone"] == "draft" for d in tracks0.get("drafts", [])),
             json.dumps(tracks0, ensure_ascii=False)[:300])

    code, raw, _ = request(base, "GET", f"/api/gate/triage", token=disp)
    triage = jload(raw)
    ck.check("阻断队列含「草稿合格单 CERT-景迈03」提示",
             any(h.get("ref") == CERT_MAIN and h.get("kind") == "草稿合格单" for h in triage.get("items", [])),
             raw[:200])

    # 角色边界：observer 抢抬 -> 403（不产生任何票/账）
    code, raw, _ = request(base, "POST", f"/api/certificates/{main_id}/issue", token=obs, body={})
    ck.check("observer  POST 抬签 -> 403 只读账号不能写库", code == 403, f"code={code} body={raw[:160]}")

    # 正本抬签（唯一合法路径）
    code, raw, _ = request(base, "POST", f"/api/certificates/{main_id}/issue", token=disp, body={})
    issued = jload(raw)
    it = issued.get("item", {})
    print("    抬签响应:", json.dumps(
        {"http": code, "ok": issued.get("ok"), "status": it.get("status"),
         "badge": it.get("badge"), "emblem_key": it.get("emblem_key"),
         "corner_ref": it.get("corner_ref"), "issued_at": it.get("issued_at")}, ensure_ascii=False))
    ck.check("dispatcher 联读抬签正本 -> 200 ok", code == 200 and issued.get("ok") is True,
             f"code={code} body={raw[:300]}")
    ck.check("正本落「已签发」+ 签发绿纹章 + emblem_key=issued",
             it.get("status") == "已签发" and it.get("emblem_key") == "issued"
             and it.get("badge", {}).get("tone") == "issued" and it.get("badge", {}).get("cls") == "seal-issued",
             json.dumps(it, ensure_ascii=False)[:300])
    ck.check("签发函改绑草稿角标帖 corner_ref=draft:CERT-景迈03 且签发时间落账、拒因清空",
             it.get("corner_ref") == f"draft:{CERT_MAIN}" and bool(it.get("issued_at"))
             and it.get("reject_reason") == "", json.dumps(it, ensure_ascii=False)[:300])

    # 同窗/顺序重复抬签 -> 409 occupied
    code, raw, _ = request(base, "POST", f"/api/certificates/{main_id}/issue", token=disp, body={})
    dup = jload(raw)
    ck.check("正本重复抬签 -> 409 occupied（不并写）",
             code == 409 and dup.get("code") == "occupied", f"code={code} body={raw[:220]}")

    # 草稿影在同批已有正式单时抬签 -> 422 blocked，拒因留在影条且纹章保持草稿
    code, raw, _ = request(base, "POST", f"/api/certificates/{shadow_id}/issue", token=disp, body={})
    blk = jload(raw)
    sitem = blk.get("item", {})
    print("    影抬签被拒:", json.dumps(
        {"http": code, "code": blk.get("code"), "reject_reason": blk.get("reject_reason"),
         "shadow_status": sitem.get("status"), "shadow_tone": (sitem.get("badge") or {}).get("tone")},
        ensure_ascii=False))
    ck.check("草稿影抬签 -> 422 blocked（批次唯一正式集）",
             code == 422 and blk.get("code") == "blocked"
             and "已有正式签发" in (blk.get("reject_reason") or ""), f"code={code} body={raw[:300]}")
    ck.check("拒因留在草稿影条且影纹章仍银灰 draft",
             sitem.get("status") == "草稿" and bool(sitem.get("reject_reason"))
             and sitem.get("badge", {}).get("tone") == "draft", json.dumps(sitem, ensure_ascii=False)[:300])

    # 旁路尝试：通用状态口直接改已签发 -> 400
    code, raw, _ = request(base, "POST", f"/api/certificates/{main_id}/status", token=disp,
                           body={"status": "草稿"})
    ck.check("已签发正本走通用状态口回改草稿 -> 400（分轨只读）", code == 400, f"code={code} body={raw[:200]}")
    code, raw, _ = request(base, "POST", f"/api/certificates/{shadow_id}/status", token=disp,
                           body={"status": "已签发"})
    ck.check("草稿影走通用状态口冒充已签发 -> 400（抬签只能走 issue 口）", code == 400,
             f"code={code} body={raw[:200]}")
    # 新建口直接写已签发 -> 400
    code, raw, _ = request(base, "POST", "/api/certificates", token=disp,
                           body={"cert_no": "CERT-景迈03-黑户", "batch_no": BATCH,
                                 "f0_ref": "F0-JM03", "status": "已签发"})
    ck.check("新建合格单直接声明已签发 -> 400（新建只能草稿）", code == 400, f"code={code} body={raw[:200]}")

    # 旧影沉只读归档屉
    code, raw, _ = request(base, "POST", f"/api/certificates/{shadow_id}/archive", token=disp, body={})
    arc = jload(raw)
    aitem = arc.get("item", {})
    ck.check("草稿影沉归档屉 -> 200，archived=1 且状态/草稿纹章不变",
             code == 200 and arc.get("ok") is True and aitem.get("archived") == 1
             and aitem.get("status") == "草稿" and aitem.get("badge", {}).get("tone") == "draft",
             f"code={code} body={raw[:300]}")
    code, raw, _ = request(base, "GET", "/api/certificates/archive", token=disp)
    archive_items = jload(raw).get("items", [])
    ash = next((i for i in archive_items if i.get("cert_no") == CERT_SHADOW), None)
    ck.check("归档屉列表含草稿影且保持 seal-draft",
             ash is not None and ash.get("status") == "草稿" and ash.get("badge", {}).get("cls") == "seal-draft",
             raw[:260])
    code, raw, _ = request(base, "GET", "/api/certificates", token=disp)
    active = jload(raw).get("items", [])
    jm_active = [i for i in active if i.get("cert_no", "").startswith("CERT-景迈03")]
    ck.check("现行列表景迈系只剩正本 1 张已签发（正式集合不增生）",
             [i["cert_no"] for i in jm_active] == [CERT_MAIN] and jm_active[0]["status"] == "已签发",
             json.dumps([(i["cert_no"], i["status"]) for i in jm_active], ensure_ascii=False))

    # 归档影再抬签 -> 422 只读轨
    code, raw, _ = request(base, "POST", f"/api/certificates/{shadow_id}/issue", token=disp, body={})
    ck.check("归档屉影再抬签 -> 422 blocked（归档只读）",
             code == 422 and jload(raw).get("code") == "blocked", f"code={code} body={raw[:220]}")

    # 最终联读快照：七闸 + cert 全绿
    code, raw, _ = request(base, "GET", f"/api/gate/snapshot?batch_no={BATCH_Q}", token=disp)
    snap1 = jload(raw)
    read1 = snap1.get("readiness", {})
    print("    最终 readiness:", json.dumps(
        {"blocked_count": read1.get("blocked_count"), "ready_count": read1.get("ready_count"),
         "summary_zh": read1.get("summary_zh")}, ensure_ascii=False))
    ck.check("最终快照 blocked_count=0、summary=主链可出库（八闸全绿）",
             read1.get("blocked_count") == 0 and read1.get("summary_zh") == "主链可出库",
             json.dumps(read1, ensure_ascii=False)[:300])
    ck.check("最终权威 cert = CERT-景迈03 已签发",
             (snap1.get("cert") or {}).get("cert_no") == CERT_MAIN
             and (snap1.get("cert") or {}).get("status") == "已签发",
             json.dumps(snap1.get("cert"), ensure_ascii=False)[:260])
    tracks1 = snap1.get("cert_tracks", {})
    ck.check("最终分轨：formal=正本签发；drafts 空；archive=草稿影",
             (tracks1.get("formal") or {}).get("cert_no") == CERT_MAIN
             and tracks1.get("drafts") == []
             and [i["cert_no"] for i in tracks1.get("archive", [])] == [CERT_SHADOW]
             and tracks1["archive"][0]["badge"]["tone"] == "draft",
             json.dumps(tracks1, ensure_ascii=False)[:400])

    code, raw, _ = request(base, "GET", f"/api/gate/triage", token=disp)
    triage2 = jload(raw)
    kinds = {(h.get("kind"), h.get("ref")) for h in triage2.get("items", [])}
    ck.check("收尾阻断队列含「已签发 CERT-景迈03」与「归档影 CERT-景迈03-影」",
             ("已签发", CERT_MAIN) in kinds and ("归档影", CERT_SHADOW) in kinds,
             json.dumps(sorted(kinds), ensure_ascii=False)[:300])

    # ---------- 汇总 ----------
    print("\n" + "=" * 90)
    print(f"巡验结果：{ck.passed} 项通过，{ck.failed} 项失败")
    if ck.failed:
        print("失败项：" + "；".join(ck.fail_names))
    print("判定:", "PASS：巡页五页扫完，草稿合格单未冒充已签发，双轨分读/锁/票夹全部成立"
          if ck.failed == 0 else "FAIL：见上方 ✗ 明细")
    print("=" * 90)

    out = ROOT / "scripts" / "cr08_patrol.result.json"
    out.write_text(json.dumps({"base": base, "passed": ck.passed, "failed": ck.failed,
                               "fail_names": ck.fail_names}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return 0 if ck.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
