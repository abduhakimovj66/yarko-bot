"""Yarko Market — Telegram bot (alohida ishlaydigan, long polling).
Sayt serveri tekin hostingda Telegramga chiqa olmasa, bot istalgan boshqa joyda (kompyuter, boshqa hosting) ishlaydi
va saytning ochiq API'si orqali ishlaydi: katalogni oladi, buyurtmani saytga yuboradi (admin panelda ko'rinadi).

Ishga tushirish:  python server/bot_remote.py
Sozlash (muhit o'zgaruvchisi yoki data/ papkadagi fayl):
  TELEGRAM_TOKEN   yoki data/telegram_token.txt   — BotFather tokeni
  YARKO_SITE       (ixtiyoriy) sayt manzili, standart https://yarkomarket.pythonanywhere.com
  data/telegram_admin.txt (ixtiyoriy) — yangi buyurtma xabari keladigan chat ID (botga /myid yozing)
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tgbot  # noqa: E402

import tempfile  # noqa: E402

_proj_data = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DATA = os.environ.get("BOT_DATA") or (_proj_data if os.path.isdir(_proj_data) else tempfile.gettempdir())
os.makedirs(DATA, exist_ok=True)
SITE = os.environ.get("YARKO_SITE", "https://yarkomarket.pythonanywhere.com").rstrip("/")
DB = os.path.join(DATA, "tg_remote.db")
SETTINGS = {"freeShip": 0, "shipCost": 0, "minOrder": 0, "phone": "", "hours": ""}

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (id TEXT PRIMARY KEY, name TEXT, price REAL, unit TEXT, cat TEXT, img TEXT, stock REAL, hidden INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders (no INTEGER PRIMARY KEY, date TEXT, status TEXT, total REAL, phone TEXT);
"""


def get_db():
    db = sqlite3.connect(DB, timeout=20)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA + tgbot.SCHEMA)
    return db


def http(path, data=None, timeout=30):
    req = urllib.request.Request(SITE + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def sync_catalog():
    code, d = http("/api/catalog", timeout=60)
    if code != 200:
        print("katalog olinmadi:", code)
        return
    SETTINGS.update({k: v for k, v in d.get("settings", {}).items() if v is not None})
    db = get_db()
    db.execute("DELETE FROM products")
    db.executemany("INSERT INTO products (id,name,price,unit,cat,img,stock,hidden) VALUES (?,?,?,?,?,?,?,0)",
                   [(p["id"], p["name"], p["price"], p["unit"], p["cat"], p.get("img"), p["stock"]) for p in d["products"] if not p.get("hidden")])
    db.commit()
    db.close()
    print("katalog yangilandi:", len(d["products"]), "ta mahsulot")


def normalize_phone(v):
    digits = re.sub(r"\D", "", str(v or ""))
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) != 12 or not digits.startswith("998"):
        raise ValueError("phone")
    return "+" + digits


def create_order(db, chat, u):
    rows = tgbot.cart(db, chat)
    if not rows:
        return None, "Savat bo'sh."
    note = "Telegram bot" + (f" (@{u['username']})" if u["username"] else "")
    payload = {"items": [{"id": r["pid"], "qty": r["qty"]} for r in rows], "name": u["name"] or "Telegram", "phone": u["phone"],
               "address": u["address"] or "—", "note": note, "pay": "cash", "lang": "uz"}
    if u["lat"] is not None and u["lng"] is not None:
        payload.update(lat=u["lat"], lng=u["lng"])
    code, d = http("/api/orders", payload)
    if code != 201:
        sync_catalog()
        msg = d.get("message") or d.get("error") or "Buyurtma yuborilmadi"
        return None, f"{msg}. Savatni tekshirib qayta urinib ko'ring."
    no, sub, ship = d["no"], d["sub"], d["ship"]
    db.execute("INSERT OR REPLACE INTO tg_orders (order_no, chat_id) VALUES (?,?)", (no, chat))
    db.execute("INSERT OR REPLACE INTO orders (no,date,status,total,phone) VALUES (?,?,?,?,?)", (no, time.strftime("%Y-%m-%d"), "new", sub + ship, u["phone"]))
    db.execute("DELETE FROM tg_cart WHERE chat_id=?", (chat,))
    db.commit()
    sync_catalog()
    return (no, sub, ship, rows), None


def poll_statuses():
    db = get_db()
    for o in db.execute("SELECT o.no,o.status,o.phone,t.chat_id FROM orders o JOIN tg_orders t ON t.order_no=o.no WHERE o.status NOT IN ('done','cancelled')").fetchall():
        code, d = http(f"/api/order-status?no={o['no']}&phone={urllib.request.quote(o['phone'])}", timeout=20)
        if code == 200 and d.get("status") and d["status"] != o["status"]:
            db.execute("UPDATE orders SET status=? WHERE no=?", (d["status"], o["no"]))
            db.commit()
            icon = {"accepted": "✅", "delivering": "🚚", "done": "🎉", "cancelled": "❌"}.get(d["status"], "ℹ️")
            tgbot.send(o["chat_id"], f"{icon} Buyurtma <b>#{o['no']}</b>: <b>{tgbot.STATUS_UZ.get(d['status'], d['status'])}</b>")
    db.close()


def init():
    tgbot._st.update(get_db=lambda: (lambda d: (d.executescript(tgbot.SCHEMA), d)[1])(get_db()), get_settings=lambda db: SETTINGS, now=lambda: time.strftime("%Y-%m-%d %H:%M:%S"),
                     normalize_phone=normalize_phone, data_dir=DATA, site=lambda: SITE)
    tgbot.create_order = create_order


def main():
    init()
    if not tgbot._token():
        sys.exit("Token topilmadi: data/telegram_token.txt faylini yarating yoki TELEGRAM_TOKEN ni bering.")
    me = tgbot.api("getMe")
    if not me or not me.get("ok"):
        sys.exit("Telegramga ulanib bo'lmadi yoki token noto'g'ri.")
    print("Bot ishga tushdi: @" + me["result"]["username"])
    tgbot.api("deleteWebhook")
    tgbot.api("setMyCommands", commands=[{"command": "start", "description": "Menyu"}, {"command": "myid", "description": "Chat ID"}])
    tgbot.api("setChatMenuButton", menu_button={"type": "web_app", "text": "🛍 Do'kon", "web_app": {"url": SITE}})
    sync_catalog()
    offset, last_sync, last_poll = 0, time.time(), 0
    while True:
        r = tgbot.api("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
        if time.time() - last_sync > 300:
            sync_catalog(); last_sync = time.time()
        if time.time() - last_poll > 60:
            try:
                poll_statuses()
            except Exception as e:
                print("holat tekshirish xatosi:", repr(e)[:150])
            last_poll = time.time()
        if not r or not r.get("ok"):
            time.sleep(3)
            continue
        for upd in r["result"]:
            offset = upd["update_id"] + 1
            try:
                db = tgbot._db()
                if "message" in upd:
                    tgbot.on_message(db, upd["message"])
                elif "callback_query" in upd:
                    tgbot.on_callback(db, upd["callback_query"])
                db.close()
            except Exception as e:
                print("xato:", repr(e)[:300])


if __name__ == "__main__":
    main()
