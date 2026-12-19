"""GiftKitAutopost — Standalone official Telegram Bot API publisher with generator, photos & queue."""

from __future__ import annotations

import asyncio
import base64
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
WEBAPP_URL = (os.getenv("WEBAPP_URL") or "https://gift-kit-lead.vercel.app").strip().rstrip("/")
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
KV_REST_API_URL = (os.getenv("KV_REST_API_URL") or os.getenv("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
KV_REST_API_TOKEN = (os.getenv("KV_REST_API_TOKEN") or os.getenv("UPSTASH_REDIS_REST_TOKEN") or "").strip()

CLOUD_KEY = "giftkit_autopost:config"
LOCAL_FILE = Path("/tmp/giftkit_autopost.json") if IS_VERCEL else (BASE_DIR / "data" / "config.json")

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "send_hour_kyiv": 12,
    "chats": [],
    "posts": [
        "Зробив безкоштовний інструмент для перевірки флорів, монохромів і реальної ціни Telegram Gifts: @GiftKit_bot. Хто торгує подарунками — можете зацінити.",
        "Перевіряйте Fair Value, історію продажів і двійників 1:1 перед покупкою подарунка в @GiftKit_bot, щоб не переплачувати за звичайні моделі.",
    ],
    "last_sent_date": "",
    "last_post_index": -1,
    "last_run_log": [],
}

# Short (1-3 sentence) Ukrainian NFT / GiftKit post pools by topic
POST_TEMPLATES: dict[str, list[str]] = {
    "announce": [
        "Зробив безкоштовний сервіс @GiftKit_bot для аналізу Telegram Gifts. Показує реальний флор моделей, монохроми, двійників 1:1 та історію продажів.",
        "Якщо шукаєте подарунки під фліп без зайвих таблиць — потестіть @GiftKit_bot. Там безкоштовний сканер по маркетах, оцінка Fair Value і фільтр по всіх фонах.",
        "Оновили @GiftKit_bot: додали пошук по всіх колекціях, перевірку переплати до флора моделі та розрахунок окупності оренди. Користуйтесь безкоштовно.",
        "Зібрав в одному міні-застосунку @GiftKit_bot сканер лотів, аналітику крафтів і пошук однакових по вигляду NFT. Заходьте глянути, доступ відкритий для всіх.",
        "Хто активно крутить Telegram-подарунки — зацініть @GiftKit_bot. Швидко рахує чистий профіт після комісій і одразу показує, за скільки реально продається модель.",
    ],
    "find": [
        "Тільки що глянув цей подарунок через @GiftKit_bot — цікаво виглядає по флору моделі. Як думаєте, варто брати під фліп чи краще пропустити?",
        "Натрапив на такий лот у сканері @GiftKit_bot, по оцінці виходить непоганий запас до Fair Value. Хтось уже брав цю колекцію останнім часом?",
        "Зацініть варіант, який випав у @GiftKit_bot — фон і модель лягли максимально чисто. Скільки б дали за такий на перепродажі?",
        "Перевірив цей екземпляр у @GiftKit_bot: по рідкості йде вище середнього, а ціна майже по флору колекції. Брали б у портфель на пару тижнів?",
    ],
    "analytics": [
        "Помітив по аналітиці в @GiftKit_bot, що монохроми біля флора зараз забирають найшвидше. Головне не переплачувати більше 15% до флора самої моделі.",
        "Перед покупкою рідкісного фону завжди звіряйте останні 3-5 продажів у @GiftKit_bot. Стакан часто завищений, а реальні угоди проходять помітно нижче.",
        "Короткий лайфхак по фліпу: у @GiftKit_bot можна відкрити вкладку двійників 1:1 і одразу побачити, за скільки стоять точно такі самі по кольору подарунки.",
        "Якщо берете подарунки під здачу в оренду, чекайте окупність у @GiftKit_bot — там одразу видно середню ставку за добу і за скільки днів вийдете в плюс.",
    ],
    "discuss": [
        "Які колекції Telegram Gifts зараз найліквідніші на вашу думку? Сам відстежую об'єми та продажі за 24г у @GiftKit_bot, цікаво порівняти з вашим досвідом.",
        "На чому зараз простіше робити оборот — на дешевих монохромах до 15 TON чи на рідкісних моделях? Зазвичай фільтрую обидва варіанти в @GiftKit_bot.",
        "Хто як оцінює переплату за красиві номери? У @GiftKit_bot залишив фільтр тільки на послідовні й солідні цифри типу 777 або 12345, бо решта довго висить.",
    ],
}

VARIATION_OPENERS = [
    "",
    "До речі, ",
    "Коротко по темі: ",
    "Хто ще не бачив — ",
    "З особистого досвіду: ",
]

VARIATION_ENDINGS = [
    "",
    " Як вам такий варіант?",
    " Напишіть, що думаєте.",
    " Може комусь стане в пригоді.",
]


async def _send_start_menu(chat_id: int | str) -> None:
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    if not token:
        return
    url = (os.getenv("WEBAPP_URL") or WEBAPP_URL).strip().rstrip("/")
    text = (
        "<b>Панель керування постами GiftKit</b>\n\n"
        "Генератор коротких постів, завантаження фото, вибір ваших каналів/чатів і публікація через Bot API."
    )
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if url.startswith("https://"):
        payload["reply_markup"] = {
            "inline_keyboard": [[{"text": "Відкрити програму", "web_app": {"url": url}}]]
        }
    else:
        payload["text"] = text + "\n\nЛокальна панель: <code>http://127.0.0.1:8010</code>"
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


app = FastAPI(title="GiftKitAutopost", version="2.0.0", lifespan=_lifespan)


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


async def _generate_short_post(topic: str, base_text: str = "", exclude: str = "") -> str:
    """Generate a short (1-3 sentences) natural Ukrainian NFT/GiftKit post or light variation."""
    key = (os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY).strip()
    if key:
        prompt = (
            f"Напиши короткий живий пост українською (строго 1–3 коротких речення, без емодзі, без хештегів) "
            f"на тему Telegram Gifts / NFT та інструменту @GiftKit_bot. "
            f"Категорія: {topic}. "
            + (f"Зроби легку свіжу варіацію цього тексту (інші формулювання, той самий зміст): {base_text}" if base_text else "")
        )
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}",
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                )
                if r.status_code == 200:
                    cands = r.json().get("candidates") or []
                    if cands:
                        txt = str(cands[0]["content"]["parts"][0].get("text") or "").strip()
                        if txt and txt != exclude:
                            return txt[:480]
        except Exception:
            pass

    # Fast local variation engine (zero API latency, always fresh)
    if base_text.strip():
        opener = random.choice(VARIATION_OPENERS)
        ending = random.choice(VARIATION_ENDINGS)
        core = base_text.strip()
        if opener and core[0].isupper() and not core.startswith(("NFT", "TON", "GiftKit", "@")):
            core = core[0].lower() + core[1:]
        candidate = f"{opener}{core}{ending}".strip()
        if candidate != exclude:
            return candidate

    pool = POST_TEMPLATES.get(topic) or [p for lst in POST_TEMPLATES.values() for p in lst]
    choices = [p for p in pool if p != exclude] or pool
    return random.choice(choices)


async def _send_to_single_chat(chat_id: str, text: str, photos: list[dict[str, str]]) -> dict[str, Any]:
    """Send text or photos+caption to a single chat via official Telegram Bot API."""
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    if not token:
        return {"chat": chat_id, "ok": False, "detail": "TG_BOT_TOKEN не налаштований"}

    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            if not photos:
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                )
            elif len(photos) == 1:
                raw_b64 = photos[0].get("data") or ""
                if "," in raw_b64:
                    raw_b64 = raw_b64.split(",", 1)[1]
                img_bytes = base64.b64decode(raw_b64)
                fname = photos[0].get("name") or "photo.jpg"
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data={"chat_id": chat_id, "caption": text[:1024]},
                    files={"photo": (fname, img_bytes, "image/jpeg")},
                )
            else:
                media = []
                files = {}
                for idx, ph in enumerate(photos[:10]):
                    raw_b64 = ph.get("data") or ""
                    if "," in raw_b64:
                        raw_b64 = raw_b64.split(",", 1)[1]
                    img_bytes = base64.b64decode(raw_b64)
                    attach_name = f"photo_{idx}"
                    fname = ph.get("name") or f"photo_{idx}.jpg"
                    files[attach_name] = (fname, img_bytes, "image/jpeg")
                    item: dict[str, Any] = {"type": "photo", "media": f"attach://{attach_name}"}
                    if idx == 0 and text:
                        item["caption"] = text[:1024]
                    media.append(item)
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMediaGroup",
                    data={"chat_id": chat_id, "media": json.dumps(media, ensure_ascii=False)},
                    files=files,
                )

            data = resp.json() if resp.content else {}
            if resp.status_code == 200 and data.get("ok"):
                return {"chat": chat_id, "ok": True, "detail": "Надіслано"}
            return {"chat": chat_id, "ok": False, "detail": str(data.get("description") or f"HTTP {resp.status_code}")}
        except Exception as exc:
            return {"chat": chat_id, "ok": False, "detail": str(exc)}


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


@app.post("/api/generate-post")
async def api_generate_post(request: Request) -> dict[str, Any]:
    _check_auth(request)
    body = await request.json() if await request.body() else {}
    topic = str(body.get("topic") or "announce").strip()
    base_text = str(body.get("base_text") or "").strip()
    exclude = str(body.get("exclude") or "").strip()
    text = await _generate_short_post(topic=topic, base_text=base_text, exclude=exclude)
    return {"ok": True, "text": text}


@app.post("/api/send-one")
async def api_send_one(request: Request) -> dict[str, Any]:
    """Send one post (text + optional photos) to one selected chat, with optional light variation."""
    _check_auth(request)
    body = await request.json() if await request.body() else {}
    chat_id = str(body.get("chat") or "").strip()
    text = str(body.get("text") or "").strip()
    photos = body.get("photos") if isinstance(body.get("photos"), list) else []
    variate = bool(body.get("variate", False))
    topic = str(body.get("topic") or "announce").strip()

    if not chat_id:
        raise HTTPException(status_code=400, detail="Не вказано чат")
    if not text and not photos:
        raise HTTPException(status_code=400, detail="Додайте текст або фото")

    final_text = await _generate_short_post(topic=topic, base_text=text, exclude=text) if (variate and text) else text
    res = await _send_to_single_chat(chat_id, final_text, photos)

    cfg = await load_config()
    today_kyiv = time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 2 * 3600))
    cfg["last_run_log"] = [
        {"date": today_kyiv, "chat": chat_id, "ok": res["ok"], "detail": res["detail"], "preview": final_text[:60]},
        *(cfg.get("last_run_log") or [])[:19],
    ]
    await save_config(cfg)
    return {**res, "sent_text": final_text, "config": cfg}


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
