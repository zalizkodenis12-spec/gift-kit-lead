"""GiftKitAutopost — Standalone official Telegram Bot API publisher with generator, photos & queue."""

from __future__ import annotations

import asyncio
import base64
import html as _html
import json
import os
import random
import re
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
    "watch_channels": [],
    "recent_chat_messages": [],
    "timers": [],
    "posts": [
        "Зробив безкоштовний інструмент для перевірки флорів, монохромів і реальної ціни Telegram Gifts: @GiftKit_app. Хто торгує подарунками — можете зацінити.",
        "Перевіряйте Fair Value, історію продажів і двійників 1:1 перед покупкою подарунка в @GiftKit_app, щоб не переплачувати за звичайні моделі.",
    ],
    "last_sent_date": "",
    "last_post_index": -1,
    "last_run_log": [],
}

# Natural, casual Ukrainian chat-style short templates (no stiff AI tone)
POST_TEMPLATES: dict[str, list[str]] = {
    "announce": [
        "зробив безкоштовний чекер @GiftKit_app шоб не гадати по флору і зразу бачити чистий плюс кому треба заходьте",
        "якшо лінь вручну моніторити стакан гляньте @GiftKit_app там і монохроми і двійники 1 в 1 показує безплатно",
        "короче закинув у @GiftKit_app фільтр по всіх фонах і оцінку переплати хто крутить гіфти зацініть",
        "хто активно фліпає подарунки можете затестити @GiftKit_app зробив для себе безкоштовно там норм флор моделей рахує",
    ],
    "find": [
        "та хз дивись по флору самої моделі якщо переплата більше 15 проц то довго висіти буде я в @GiftKit_app зазвичай чекаю шоб не прогадать",
        "якшо чисто під фліп то норм але комісію враховуй бо в мінус підеш глянь в @GiftKit_app там сразу чистий плюс рахує",
        "пацани хто шарить за цю колекцію бачив такий лот в @GiftKit_app шо скажете брати під фліп чи скип",
        "зацініть варіант чистий монохром біля флора випав хто брав такі недавно як швидко забирають",
        "ну таке колекція прикольна но флор щас просяде через пару годин інфа сотка",
        "оце топ моделька вже погнав чекать стакан поки не розібрали",
    ],
    "analytics": [
        "монохроми біля флора зараз забирають найшвидше головне не переплачувати більше 15 проц до флора самої моделі",
        "перед покупкою рідкісного фону завжди звіряю останні продажі в @GiftKit_app бо стакан часто завищений",
        "якщо брати під оренду то краще чекать окупність в @GiftKit_app шоб розуміти за скільки днів вийдеш в плюс",
        "по двійникам 1 в 1 в @GiftKit_app зразу видно чи є попит на такий колір чи буде тиждень висіти",
    ],
    "discuss": [
        "які колекції зараз найшвидше улітають на вашу думку бо по обємах бачу зовсім різну картину",
        "на чому зараз простіше крутити банк на дешевих монохромах до 15 тон чи на рідкісних моделях",
        "хто як дивиться на переплату за красиві номери типу 777 або 12345 реально швидко забирають чи довго стоять",
    ],
}

QUICK_REPLIES: list[str] = [
    "та норм тема головне по флору моделі дивитись",
    "згоден теж так думаю по стакану зараз саме воно",
    "якщо без великої переплати то можна спокійно брати",
    "та хз я б ще трохи почекав поки стакан заспокоїться",
    "дякую за думку якраз теж на це дивився",
    "ну да логічно комісія зараз сильно рішає",
]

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
            f"на тему Telegram Gifts / NFT та інструменту @GiftKit_app. "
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
                result_obj = data.get("result")
                msg_id = None
                if isinstance(result_obj, dict):
                    msg_id = result_obj.get("message_id")
                elif isinstance(result_obj, list) and result_obj:
                    msg_id = result_obj[0].get("message_id")
                return {"chat": chat_id, "ok": True, "detail": "Надіслано", "message_id": msg_id}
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
    if "timers" in body and isinstance(body["timers"], list):
        cfg["timers"] = body["timers"][:20]
    if "watch_channels" in body and isinstance(body["watch_channels"], list):
        cfg["watch_channels"] = list(
            dict.fromkeys(str(c).strip().lstrip("@").replace("https://t.me/", "").strip("/") for c in body["watch_channels"] if str(c).strip())
        )[:30]
    if "posts" in body and isinstance(body["posts"], list):
        cfg["posts"] = [str(p).strip() for p in body["posts"] if str(p).strip()][:20]
    return {"ok": True, "config": await save_config(cfg)}


async def _fetch_public_channel_posts(username: str, limit: int = 5) -> list[dict[str, Any]]:
    """Read latest public posts from https://t.me/s/{username} (read-only public web preview)."""
    clean = username.strip().lstrip("@").replace("https://t.me/", "").strip("/")
    if not clean:
        return []
    posts: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            r = await client.get(
                f"https://t.me/s/{clean}",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            )
            if r.status_code != 200:
                return []
            page = r.text
            # Extract each message block with data-post="channel/123"
            blocks = re.findall(
                r'data-post="([^"]+/\d+)"(.*?)(?=data-post="|$)',
                page,
                flags=re.S,
            )
            for post_ref, block in blocks[-limit:]:
                txt_m = re.search(
                    r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                    block,
                    flags=re.S,
                )
                if not txt_m:
                    continue
                raw_txt = re.sub(r"<br\s*/?>", "\n", txt_m.group(1))
                clean_txt = _html.unescape(re.sub(r"<[^>]+>", "", raw_txt)).strip()
                if not clean_txt:
                    continue
                time_m = re.search(r'datetime="([^"]+)"', block)
                dt_str = time_m.group(1)[:16].replace("T", " ") if time_m else ""
                posts.append(
                    {
                        "id": post_ref,
                        "channel": f"@{clean}",
                        "url": f"https://t.me/{post_ref}?comment=1",
                        "text": clean_txt[:360],
                        "date": dt_str,
                    }
                )
    except Exception:
        return []
    posts.reverse()
    return posts


@app.get("/api/watch-feed")
async def api_watch_feed(request: Request) -> dict[str, Any]:
    """Fetch latest public posts from user's watched channels for manual review & reply."""
    _check_auth(request)
    cfg = await load_config()
    channels: list[str] = cfg.get("watch_channels") or []
    if not channels:
        return {"ok": True, "items": []}
    batches = await asyncio.gather(*[_fetch_public_channel_posts(ch, limit=4) for ch in channels[:15]])
    merged: list[dict[str, Any]] = []
    for b in batches:
        merged.extend(b)
    merged.sort(key=lambda x: x.get("date") or "", reverse=True)
    return {"ok": True, "items": merged[:30]}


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
    reply_mode = str(body.get("reply_mode") or "off").strip().lower()  # off | react | reply

    if not chat_id:
        raise HTTPException(status_code=400, detail="Не вказано чат")
    if not text and not photos:
        raise HTTPException(status_code=400, detail="Додайте текст або фото")

    final_text = await _generate_short_post(topic=topic, base_text=text, exclude=text) if (variate and text) else text
    res = await _send_to_single_chat(chat_id, final_text, photos)

    cfg = await load_config()
    if res.get("ok") and res.get("message_id") and reply_mode in {"react", "reply", "mixed"}:
        tracked = cfg.get("tracked_posts") or {}
        if not isinstance(tracked, dict):
            tracked = {}
        tracked[str(res["message_id"])] = reply_mode
        # Keep latest 60 tracked post IDs
        if len(tracked) > 60:
            for old_k in list(tracked.keys())[:-60]:
                tracked.pop(old_k, None)
        cfg["tracked_posts"] = tracked
    today_kyiv = time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 2 * 3600))
    cfg["last_run_log"] = [
        {"date": today_kyiv, "chat": chat_id, "ok": res["ok"], "detail": res["detail"], "preview": final_text[:60]},
        *(cfg.get("last_run_log") or [])[:19],
    ]
    await save_config(cfg)
    return {**res, "sent_text": final_text, "config": cfg}


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
async def api_cron_tick() -> dict[str, Any]:
    """24/7 Cloud Timer Runner: executes any due daily timers independently of user's device."""
    cfg = await load_config()
    timers: list[dict[str, Any]] = cfg.get("timers") or []
    kyiv_tm = time.gmtime(time.time() + 2 * 3600)
    today_kyiv = time.strftime("%Y-%m-%d", kyiv_tm)
    now_hhmm = f"{kyiv_tm.tm_hour:02d}:{kyiv_tm.tm_min:02d}"

    ran_timers: list[dict[str, Any]] = []
    changed = False

    for t in timers:
        if not isinstance(t, dict) or not t.get("enabled", True):
            continue
        target_hhmm = str(t.get("time_kyiv") or "12:00").strip()
        if str(t.get("last_sent_date") or "") == today_kyiv:
            continue
        if now_hhmm < target_hhmm:
            continue

        chats = t.get("chats") or cfg.get("chats") or []
        if not chats:
            continue

        action_type = str(t.get("action_type") or "post").strip().lower()  # post | reply_msg
        topic = str(t.get("topic") or "find").strip()
        custom_text = str(t.get("text") or "").strip()
        reply_mode = str(t.get("reply_mode") or "mixed").strip().lower()
        tracked = cfg.get("tracked_posts") or {}
        if not isinstance(tracked, dict):
            tracked = {}

        sent_ok = 0
        if action_type == "reply_msg":
            # Reply to a random recent unanswered message inside user's bot-connected chats
            recent_msgs: list[dict[str, Any]] = cfg.get("recent_chat_messages") or []
            replied_ids: set[str] = set(str(x) for x in (cfg.get("replied_msg_ids") or []))
            candidates = [
                m for m in recent_msgs
                if isinstance(m, dict)
                and m.get("chat_id")
                and m.get("message_id")
                and str(m.get("message_id")) not in replied_ids
            ]
            if candidates:
                picked = random.choice(candidates)
                reply_txt = await _generate_short_post(topic=topic, base_text=custom_text, exclude="")
                token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
                if token:
                    async with httpx.AsyncClient(timeout=12.0) as client:
                        r = await client.post(
                            f"https://api.telegram.org/bot{token}/sendMessage",
                            json={
                                "chat_id": picked["chat_id"],
                                "text": reply_txt,
                                "reply_to_message_id": int(picked["message_id"]),
                            },
                        )
                        data = r.json() if r.content else {}
                        ok = r.status_code == 200 and bool(data.get("ok"))
                        if ok:
                            sent_ok = 1
                            replied_ids.add(str(picked["message_id"]))
                            cfg["replied_msg_ids"] = list(replied_ids)[-100:]
                            new_mid = (data.get("result") or {}).get("message_id")
                            if new_mid and reply_mode in {"react", "reply", "mixed"}:
                                tracked[str(new_mid)] = reply_mode
                        cfg["last_run_log"] = [
                            {
                                "date": f"{today_kyiv} {now_hhmm}",
                                "chat": f"[Таймер-відповідь {target_hhmm}] {picked.get('chat_title', '')}",
                                "ok": ok,
                                "detail": "Надіслано" if ok else str(data.get("description") or f"HTTP {r.status_code}"),
                                "preview": reply_txt[:60],
                            },
                            *(cfg.get("last_run_log") or [])[:19],
                        ]
        else:
            prev_txt = ""
            for idx, ch in enumerate(chats[:20]):
                post_txt = await _generate_short_post(
                    topic=topic,
                    base_text=custom_text if (custom_text and idx > 0) else "",
                    exclude=prev_txt or custom_text,
                ) if (idx > 0 or not custom_text) else custom_text
                prev_txt = post_txt
                res = await _send_to_single_chat(str(ch), post_txt, [])
                if res.get("ok"):
                    sent_ok += 1
                    if res.get("message_id") and reply_mode in {"react", "reply", "mixed"}:
                        tracked[str(res["message_id"])] = reply_mode
                cfg["last_run_log"] = [
                    {
                        "date": f"{today_kyiv} {now_hhmm}",
                        "chat": f"[Таймер {target_hhmm}] {ch}",
                        "ok": res.get("ok", False),
                        "detail": res.get("detail", ""),
                        "preview": post_txt[:60],
                    },
                    *(cfg.get("last_run_log") or [])[:19],
                ]

        t["last_sent_date"] = today_kyiv
        cfg["tracked_posts"] = tracked
        changed = True
        ran_timers.append({"id": t.get("id"), "time": target_hhmm, "type": action_type, "sent_ok": sent_ok, "total": 1 if action_type == "reply_msg" else len(chats)})

    if changed:
        await save_config(cfg)

    return {"ok": True, "kyiv_time": f"{today_kyiv} {now_hhmm}", "ran_timers": ran_timers}


@app.post("/api/reply-chat-message")
async def api_reply_chat_message(request: Request) -> dict[str, Any]:
    """Reply to a specific message in one of user's bot-connected chats and auto-track replies to it."""
    _check_auth(request)
    body = await request.json() if await request.body() else {}
    chat_id = body.get("chat_id")
    reply_to_id = body.get("message_id")
    text = str(body.get("text") or "").strip()
    reply_mode = str(body.get("reply_mode") or "mixed").strip().lower()
    token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
    if not token or not chat_id or not reply_to_id or not text:
        raise HTTPException(status_code=400, detail="Потрібні chat_id, message_id та текст")

    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "reply_to_message_id": int(reply_to_id)},
        )
        data = r.json() if r.content else {}
        if r.status_code != 200 or not data.get("ok"):
            return {"ok": False, "detail": str(data.get("description") or f"HTTP {r.status_code}")}
        sent_mid = (data.get("result") or {}).get("message_id")
        cfg = await load_config()
        if sent_mid and reply_mode in {"react", "reply", "mixed"}:
            tracked = cfg.get("tracked_posts") or {}
            if not isinstance(tracked, dict):
                tracked = {}
            tracked[str(sent_mid)] = reply_mode
            cfg["tracked_posts"] = tracked
            await save_config(cfg)
        return {"ok": True, "message_id": sent_mid}


@app.post("/api/webhook")
async def api_telegram_webhook(request: Request) -> dict[str, Any]:
    upd = await request.json() if await request.body() else {}
    msg = upd.get("message") or {}
    txt = str(msg.get("text") or "").strip()
    chat_obj = msg.get("chat") or {}
    cid = chat_obj.get("id")
    mid = msg.get("message_id")
    if cid and txt.startswith("/start"):
        await _send_start_menu(cid)
        return {"ok": True}

    # Save incoming group/supergroup messages from user's bot-connected chats for "Повідомлення в чатах" tab
    chat_type = str(chat_obj.get("type") or "")
    sender = msg.get("from") or {}
    if cid and mid and txt and chat_type in {"group", "supergroup"} and not sender.get("is_bot"):
        cfg = await load_config()
        recent = cfg.get("recent_chat_messages") or []
        if not isinstance(recent, list):
            recent = []
        chat_title = str(chat_obj.get("title") or chat_obj.get("username") or cid)
        chat_user = str(chat_obj.get("username") or "")
        author = str(sender.get("username") or sender.get("first_name") or "Учасник")
        msg_url = f"https://t.me/{chat_user}/{mid}" if chat_user else ""
        recent.insert(
            0,
            {
                "chat_id": cid,
                "chat_title": chat_title,
                "message_id": mid,
                "author": f"@{author}" if sender.get("username") else author,
                "text": txt[:320],
                "date": time.strftime("%H:%M", time.gmtime(time.time() + 2 * 3600)),
                "url": msg_url,
            },
        )
        cfg["recent_chat_messages"] = recent[:30]
        await save_config(cfg)

    # Auto-react or short human reply ONLY when someone replies to our bot's tracked post/reply
    reply_to = msg.get("reply_to_message") or {}
    replied_id = str(reply_to.get("message_id") or "")
    if cid and mid and replied_id:
        cfg = await load_config()
        tracked = cfg.get("tracked_posts") or {}
        mode = tracked.get(replied_id) if isinstance(tracked, dict) else None
        token = (os.getenv("TG_BOT_TOKEN") or TG_BOT_TOKEN).strip()
        if mode and token:
            action = random.choice(["react", "reply"]) if mode == "mixed" else mode
            async with httpx.AsyncClient(timeout=8.0) as client:
                if action == "react":
                    emoji = random.choice(["👍", "🔥"])
                    await client.post(
                        f"https://api.telegram.org/bot{token}/setMessageReaction",
                        json={"chat_id": cid, "message_id": mid, "reaction": [{"type": "emoji", "emoji": emoji}]},
                    )
                elif action == "reply":
                    reply_txt = random.choice(QUICK_REPLIES)
                    r_sent = await client.post(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": cid, "text": reply_txt, "reply_to_message_id": mid},
                    )
                    if r_sent.status_code == 200:
                        new_mid = (r_sent.json().get("result") or {}).get("message_id")
                        if new_mid:
                            tracked[str(new_mid)] = mode
                            cfg["tracked_posts"] = tracked
                            await save_config(cfg)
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
