"""GiftKitAutopost — Standalone official Telegram Bot API daily publisher."""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
TG_BOT_TOKEN = (os.getenv("TG_BOT_TOKEN") or "").strip()
AUTOPOST_PASSWORD = (os.getenv("AUTOPOST_PASSWORD") or "giftkit2026").strip()
WEBAPP_URL = (os.getenv("WEBAPP_URL") or "").strip().rstrip("/")
KV_REST_API_URL = (os.getenv("KV_REST_API_URL") or os.getenv("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
KV_REST_API_TOKEN = (os.getenv("KV_REST_API_TOKEN") or os.getenv("UPSTASH_REDIS_REST_TOKEN") or "").strip()

CLOUD_KEY = "giftkit_autopost:config"
LOCAL_FILE = Path("/tmp/giftkit_autopost.json") if IS_VERCEL else (BASE_DIR / "data" / "config.json")

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "send_hour_kyiv": 12,
    "chats": [],
    "posts": [
        "Моніторинг флорів, монохромів та рідкісних моделей Telegram Gifts у реальному часі: @GiftKit_bot",
        "Перевіряйте реальну ціну (Fair Value), історію продажів та двійників 1:1 перед покупкою подарунка: @GiftKit_bot",
    ],
    "last_sent_date": "",
    "last_post_index": -1,
    "last_run_log": [],
}

async def _send_start_menu(chat_id: int | str) -> None:
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    if not token:
        return
    url = (os.getenv("WEBAPP_URL") or WEBAPP_URL).strip().rstrip("/")
    text = (
        "<b>Панель керування постами GiftKit</b>\n\n"
        "Тут можна налаштувати ваші канали/чати, варіації постів і щоденний розклад публікацій."
    )
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if url.startswith("https://"):
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": "Відкрити програму", "web_app": {"url": url}}]
            ]
        }
    else:
        payload["text"] = (
            text + "\n\nЛокальна панель: <code>http://127.0.0.1:8010</code>\n"
            "<i>Щоб відкривати прямо в Telegram, задеплойте на Vercel і додайте WEBAPP_URL=https://...</i>"
        )
    async with httpx.AsyncClient(timeout=8.0) as client:
        await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)


async def _local_poll_loop() -> None:
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    if not token or IS_VERCEL:
        return
    offset = 0
    async with httpx.AsyncClient(timeout=25.0) as client:
        try:
            await client.post(f"https://api.telegram.org/bot{token}/deleteWebhook")
        except Exception:
            pass
        while True:
            try:
                r = await client.get(
                    f"https://api.telegram.org/bot{token}/getUpdates",
                    params={"offset": offset, "timeout": 15},
                )
                if r.status_code == 200:
                    for upd in r.json().get("result") or []:
                        offset = max(offset, int(upd.get("update_id", 0)) + 1)
                        msg = upd.get("message") or {}
                        txt = str(msg.get("text") or "").strip()
                        cid = (msg.get("chat") or {}).get("id")
                        if cid and txt.startswith("/start"):
                            await _send_start_menu(cid)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(2.0)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_local_poll_loop()) if not IS_VERCEL else None
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(title="GiftKitAutopost", version="1.0.0", lifespan=_lifespan)


async def _kv_get(key: str) -> dict[str, Any] | None:
    if not (KV_REST_API_URL and KV_REST_API_TOKEN):
        return None
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.post(
                KV_REST_API_URL,
                headers={"Authorization": f"Bearer {KV_REST_API_TOKEN}"},
                json=["GET", key],
            )
            if r.status_code == 200:
                raw = r.json().get("result")
                if isinstance(raw, str) and raw:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        return parsed
    except Exception:
        pass
    return None


async def _kv_set(key: str, value: dict[str, Any]) -> bool:
    if not (KV_REST_API_URL and KV_REST_API_TOKEN):
        return False
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.post(
                KV_REST_API_URL,
                headers={"Authorization": f"Bearer {KV_REST_API_TOKEN}"},
                json=["SET", key, json.dumps(value, ensure_ascii=False)],
            )
            return r.status_code == 200
    except Exception:
        return False


def _read_local() -> dict[str, Any]:
    try:
        if LOCAL_FILE.exists():
            data = json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**DEFAULT_CONFIG, **data}
    except Exception:
        pass
    return dict(DEFAULT_CONFIG)


def _write_local(cfg: dict[str, Any]) -> None:
    try:
        LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


async def load_config() -> dict[str, Any]:
    remote = await _kv_get(CLOUD_KEY)
    if remote:
        merged = {**DEFAULT_CONFIG, **remote}
        _write_local(merged)
        return merged
    return _read_local()


async def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    _write_local(cfg)
    await _kv_set(CLOUD_KEY, cfg)
    return cfg


def _check_auth(request: Request, body_password: str | None = None) -> None:
    provided = (body_password or request.headers.get("x-autopost-password") or "").strip()
    if not provided or provided != AUTOPOST_PASSWORD:
        raise HTTPException(status_code=401, detail="Невірний пароль доступу")


async def _publish_once(post_index: int | None = None) -> dict[str, Any]:
    cfg = await load_config()
    chats: list[str] = cfg.get("chats") or []
    posts: list[str] = cfg.get("posts") or []
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()

    if not token:
        return {"ok": False, "error": "Додайте TG_BOT_TOKEN у .env або Vercel Environment Variables", "results": []}
    if not chats:
        return {"ok": False, "error": "Додайте хоча б один канал або чат", "results": []}
    if not posts:
        return {"ok": False, "error": "Додайте хоча б один варіант тексту поста", "results": []}

    if post_index is not None and 0 <= post_index < len(posts):
        chosen_idx = post_index
    else:
        last_idx = int(cfg.get("last_post_index", -1))
        candidates = [i for i in range(len(posts)) if i != last_idx] if len(posts) > 1 else [0]
        chosen_idx = random.choice(candidates)

    text = posts[chosen_idx]
    results: list[dict[str, Any]] = []
    sent_ok = 0

    async with httpx.AsyncClient(timeout=10.0) as client:
        for chat_id in chats:
            try:
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                )
                data = resp.json() if resp.content else {}
                if resp.status_code == 200 and data.get("ok"):
                    sent_ok += 1
                    results.append({"chat": chat_id, "ok": True, "detail": "Надіслано"})
                else:
                    results.append({"chat": chat_id, "ok": False, "detail": str(data.get("description") or f"HTTP {resp.status_code}")})
            except Exception as exc:
                results.append({"chat": chat_id, "ok": False, "detail": str(exc)})

    today_kyiv = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 2 * 3600))
    cfg["last_sent_date"] = today_kyiv
    cfg["last_post_index"] = chosen_idx
    cfg["last_run_log"] = [
        {
            "ts": int(time.time()),
            "date": today_kyiv,
            "post_index": chosen_idx,
            "sent_ok": sent_ok,
            "total": len(chats),
            "results": results,
        },
        *(cfg.get("last_run_log") or [])[:9],
    ]
    await save_config(cfg)
    return {"ok": sent_ok > 0, "sent_ok": sent_ok, "total": len(chats), "post_index": chosen_idx, "results": results, "config": cfg}


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> Any:
    html_path = BASE_DIR / "public" / "index.html"
    if html_path.exists():
        return FileResponse(html_path)
    return HTMLResponse("<h1>GiftKitAutopost</h1>")


@app.post("/api/login")
async def api_login(request: Request) -> dict[str, Any]:
    body = await request.json() if await request.body() else {}
    _check_auth(request, str(body.get("password") or ""))
    return {"ok": True}


@app.get("/api/config")
async def api_get_config(request: Request) -> dict[str, Any]:
    _check_auth(request)
    return {"config": await load_config()}


@app.post("/api/config")
async def api_save_config(request: Request) -> dict[str, Any]:
    _check_auth(request)
    body = await request.json() if await request.body() else {}
    cfg = await load_config()
    if "enabled" in body:
        cfg["enabled"] = bool(body["enabled"])
    if "send_hour_kyiv" in body:
        cfg["send_hour_kyiv"] = max(0, min(23, int(body["send_hour_kyiv"])))
    if "chats" in body and isinstance(body["chats"], list):
        cfg["chats"] = list(dict.fromkeys(str(c).strip() for c in body["chats"] if str(c).strip()))[:50]
    if "posts" in body and isinstance(body["posts"], list):
        cfg["posts"] = [str(p).strip() for p in body["posts"] if str(p).strip()][:20]
    return {"ok": True, "config": await save_config(cfg)}


@app.post("/api/send-now")
async def api_send_now(request: Request) -> dict[str, Any]:
    _check_auth(request)
    body = await request.json() if await request.body() else {}
    idx = body.get("post_index") if isinstance(body, dict) else None
    return await _publish_once(post_index=int(idx) if idx is not None else None)


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
async def api_cron_tick() -> dict[str, Any]:
    cfg = await load_config()
    if not cfg.get("enabled") or not cfg.get("chats") or not cfg.get("posts"):
        return {"ok": True, "ran": False, "reason": "disabled_or_empty"}
    kyiv_now = time.gmtime(time.time() + 2 * 3600)
    today_kyiv = time.strftime("%Y-%m-%d", kyiv_now)
    if cfg.get("last_sent_date") == today_kyiv:
        return {"ok": True, "ran": False, "reason": "already_sent_today"}
    if kyiv_now.tm_hour < int(cfg.get("send_hour_kyiv", 12)):
        return {"ok": True, "ran": False, "reason": "before_scheduled_hour"}
    res = await _publish_once()
    return {"ok": True, "ran": True, "result": res}


@app.post("/api/webhook")
async def api_telegram_webhook(request: Request) -> dict[str, Any]:
    upd = await request.json() if await request.body() else {}
    msg = upd.get("message") or {}
    txt = str(msg.get("text") or "").strip()
    cid = (msg.get("chat") or {}).get("id")
    if cid and txt.startswith("/start"):
        await _send_start_menu(cid)
    return {"ok": True}


@app.get("/api/setup-webhook")
async def api_setup_webhook(request: Request) -> dict[str, Any]:
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    base = (os.getenv("WEBAPP_URL") or WEBAPP_URL or str(request.base_url)).strip().rstrip("/")
    if not token or not base.startswith("https://"):
        return {"ok": False, "error": "Потрібні TG_BOT_TOKEN та https WEBAPP_URL"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(
            f"https://api.telegram.org/bot{token}/setWebhook",
            json={"url": f"{base}/api/webhook"},
        )
        return r.json()
