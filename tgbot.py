"""Yarko Market — Telegram bot (webhook). Saytdagi bilan bir xil baza: buyurtmalar admin panelda ko'rinadi.

Sozlash:
  1) @BotFather da bot yarating, tokenni data/telegram_token.txt fayliga yozing (yoki TELEGRAM_TOKEN muhit o'zgaruvchisi).
  2) Serverda:  python3 server/tg_setup.py https://SAYT-MANZILI   (webhookni ulaydi)
  3) Ixtiyoriy: adminga yangi buyurtma xabari kelishi uchun botga /myid yozing va chiqqan raqamni data/telegram_admin.txt ga yozing.
"""
import hashlib
import json
import os
import re
import urllib.request

import helper

PAGE = 6
CATS = helper.CAT
STATUS_UZ = helper.STATUS_UZ
_st = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS tg_cart (chat_id INTEGER NOT NULL, pid TEXT NOT NULL, qty REAL NOT NULL, PRIMARY KEY (chat_id, pid));
CREATE TABLE IF NOT EXISTS tg_user (chat_id INTEGER PRIMARY KEY, name TEXT, phone TEXT, address TEXT, lat REAL, lng REAL, state TEXT, username TEXT);
CREATE TABLE IF NOT EXISTS tg_orders (order_no INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL);
"""

MENU = {"keyboard": [["🛍 Katalog", "🔎 Qidirish"], ["🛒 Savat", "📦 Buyurtmalarim"], ["🌐 Websayt", "☎ Aloqa"]], "resize_keyboard": True}


# ---------------- Telegram API ----------------
def _token():
    t = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if t:
        return t
    try:
        with open(os.path.join(_st["data_dir"], "telegram_token.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def secret():
    return hashlib.sha256(("yarko-tg:" + _token()).encode()).hexdigest()[:32]


def api(method, **params):
    tok = _token()
    if not tok:
        return None
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/{method}", data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10 + int(params.get('timeout') or 0)) as r:
            return json.loads(r.read())
    except Exception as e:  # tarmoq xatosi botni yiqitmasin
        print("tg api xato:", method, str(e)[:120])
        return None


def send(chat, text, kb=None, **kw):
    p = {"chat_id": chat, "text": text, "parse_mode": "HTML", **kw}
    if kb is not None:
        p["reply_markup"] = kb
    return api("sendMessage", **p)


def edit(chat, mid, text, kb=None):
    p = {"chat_id": chat, "message_id": mid, "text": text, "parse_mode": "HTML"}
    if kb is not None:
        p["reply_markup"] = kb
    return api("editMessageText", **p)


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def som(n):
    return helper._som(n)


def ib(rows):
    return {"inline_keyboard": rows}


def btn(text, data=None, url=None):
    b = {"text": text}
    if url:
        b["url"] = url
    else:
        b["callback_data"] = data
    return b


# ---------------- Bazadan ----------------
def _db():
    db = _st["get_db"]()
    db.executescript(SCHEMA)
    return db


def user(db, chat):
    r = db.execute("SELECT * FROM tg_user WHERE chat_id=?", (chat,)).fetchone()
    if not r:
        db.execute("INSERT INTO tg_user (chat_id) VALUES (?)", (chat,))
        db.commit()
        r = db.execute("SELECT * FROM tg_user WHERE chat_id=?", (chat,)).fetchone()
    return r


def set_user(db, chat, **kw):
    if kw:
        db.execute("UPDATE tg_user SET " + ",".join(f"{k}=?" for k in kw) + " WHERE chat_id=?", [*kw.values(), chat])
        db.commit()


def cart(db, chat):
    return db.execute("SELECT c.pid, c.qty, p.name, p.price, p.stock, p.unit FROM tg_cart c JOIN products p ON p.id=c.pid WHERE c.chat_id=? AND p.hidden=0 ORDER BY p.name", (chat,)).fetchall()


def cart_text(db, chat):
    rows = cart(db, chat)
    if not rows:
        return "🛒 Savat bo'sh.\nMahsulot qo'shish uchun «🛍 Katalog» yoki «🔎 Qidirish» ni bosing.", None, 0
    s = _st["get_settings"](db)
    sub = sum(r["price"] * r["qty"] for r in rows)
    lines = [f"{i}. {esc(r['name'])}\n    {r['qty']:g} × {som(r['price'])} = <b>{som(r['price'] * r['qty'])}</b>" for i, r in enumerate(rows, 1)]
    txt = "🛒 <b>Savat</b>\n\n" + "\n".join(lines) + f"\n\nJami: <b>{som(sub)}</b>"
    txt += "\n🚚 Yetkazish narxi alohida, kuryerga to'lanadi." if not s["shipCost"] and not s["freeShip"] else ""
    if sub < s["minOrder"]:
        txt += f"\n⚠️ Minimal buyurtma: {som(s['minOrder'])}"
    kb = [[btn("➖", f"m:{r['pid']}"), btn(r["name"][:22], "n"), btn("➕", f"p:{r['pid']}")] for r in rows]
    kb.append([btn("🗑 Tozalash", "x"), btn("✅ Buyurtma berish", "o")])
    return txt, ib(kb), sub


def create_order(db, chat, u):
    rows = cart(db, chat)
    if not rows:
        return None, "Savat bo'sh."
    s = _st["get_settings"](db)
    db.execute("BEGIN IMMEDIATE")
    try:
        sub = 0
        for r in rows:
            p = db.execute("SELECT price, stock, name FROM products WHERE id=? AND hidden=0", (r["pid"],)).fetchone()
            if not p or r["qty"] > p["stock"]:
                db.rollback()
                return None, f"«{r['name']}» omborda yetarli emas (qoldiq: {p['stock']:g})." if p else f"«{r['name']}» endi sotuvda yo'q."
            sub += p["price"] * r["qty"]
        if sub < s["minOrder"]:
            db.rollback()
            return None, f"Minimal buyurtma summasi {som(s['minOrder'])}."
        ship = 0 if (s["freeShip"] > 0 and sub >= s["freeShip"]) else s["shipCost"]
        t = _st["now"]()
        note = "Telegram bot" + (f" (@{u['username']})" if u["username"] else "")
        cur = db.execute("INSERT INTO orders (user_id,date,status,name,phone,address,note,pay,sub,ship,total,lang,lat,lng) VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (t, "new", u["name"] or "Telegram", u["phone"], u["address"] or "—", note, "cash", sub, ship, sub + ship, "uz", u["lat"], u["lng"]))
        no = cur.lastrowid
        for r in rows:
            db.execute("INSERT INTO order_items (order_no,product_id,name,price,unit,qty) VALUES (?,?,?,?,?,?)", (no, r["pid"], r["name"], r["price"], r["unit"], r["qty"]))
            db.execute("UPDATE products SET stock=MAX(0, stock-?) WHERE id=?", (r["qty"], r["pid"]))
        db.execute("INSERT INTO order_history (order_no,date,status) VALUES (?,?,?)", (no, t, "new"))
        db.execute("INSERT INTO tg_orders (order_no,chat_id) VALUES (?,?)", (no, chat))
        db.execute("DELETE FROM tg_cart WHERE chat_id=?", (chat,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return (no, sub, ship, rows), None


def notify_admin(no, sub, ship, rows, u):
    try:
        with open(os.path.join(_st["data_dir"], "telegram_admin.txt"), encoding="utf-8") as f:
            admin = int(f.read().strip())
    except (OSError, ValueError):
        return
    items = "\n".join(f"• {esc(r['name'])} × {r['qty']:g}" for r in rows)
    send(admin, f"🆕 <b>Yangi buyurtma #{no}</b> (Telegram)\n👤 {esc(u['name'] or '')}  {esc(u['phone'] or '')}\n📍 {esc(u['address'] or '')}\n\n{items}\n\nJami: <b>{som(sub + ship)}</b>")


def notify_status(db, no, status):
    """Admin paneldan holat o'zgarganda mijozga xabar (faqat bot orqali berilgan buyurtmalar)."""
    try:
        r = db.execute("SELECT chat_id FROM tg_orders WHERE order_no=?", (no,)).fetchone()
    except Exception:
        return
    if r and _token():
        icon = {"accepted": "✅", "delivering": "🚚", "done": "🎉", "cancelled": "❌"}.get(status, "ℹ️")
        send(r["chat_id"], f"{icon} Buyurtma <b>#{no}</b>: <b>{STATUS_UZ.get(status, status)}</b>")


# ---------------- Katalog ----------------
def cats_kb():
    ids = list(CATS)
    rows, row = [], []
    for c in ids:
        row.append(btn(CATS[c], f"c:{c}:0"))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    return ib(rows)


def products_view(db, where, params, back, title):
    """where: SQL sharti, back: 'c:cat' yoki 's'. Sahifalash uchun params oxirida offset."""
    off = params[-1]
    q = "SELECT id,name,price,stock FROM products WHERE hidden=0 AND stock>0 AND " + where + " ORDER BY name LIMIT ? OFFSET ?"
    rows = db.execute(q, [*params[:-1], PAGE + 1, off]).fetchall()
    more = len(rows) > PAGE
    rows = rows[:PAGE]
    if not rows:
        return f"{title}\n\nMahsulot topilmadi.", ib([[btn("⬅️ Kategoriyalar", "cats")]])
    lines = [f"{i}. {esc(r['name'])} — <b>{som(r['price'])}</b>" for i, r in enumerate(rows, 1)]
    kb = [[btn(f"➕ {r['name'][:30]}", f"a:{r['id']}")] for r in rows]
    nav = []
    if off > 0:
        nav.append(btn("⬅️", f"{back}:{max(0, off - PAGE)}"))
    if more:
        nav.append(btn("➡️", f"{back}:{off + PAGE}"))
    if nav:
        kb.append(nav)
    kb.append([btn("🛒 Savat", "cart"), btn("📂 Kategoriyalar", "cats")])
    return f"{title}\n\n" + "\n".join(lines), ib(kb)


def search(db, q):
    rows, toks = helper._search(db, q, limit=PAGE)
    return rows


# ---------------- Handlerlar ----------------
def add_qty(db, chat, pid, d):
    p = db.execute("SELECT stock FROM products WHERE id=? AND hidden=0", (pid,)).fetchone()
    if not p:
        return "Mahsulot topilmadi"
    cur = db.execute("SELECT qty FROM tg_cart WHERE chat_id=? AND pid=?", (chat, pid)).fetchone()
    new = (cur["qty"] if cur else 0) + d
    if new <= 0:
        db.execute("DELETE FROM tg_cart WHERE chat_id=? AND pid=?", (chat, pid))
        db.commit()
        return "Savatdan olib tashlandi"
    if new > p["stock"]:
        return f"Omborda faqat {p['stock']:g} ta bor"
    db.execute("INSERT INTO tg_cart (chat_id,pid,qty) VALUES (?,?,?) ON CONFLICT(chat_id,pid) DO UPDATE SET qty=excluded.qty", (chat, pid, new))
    db.commit()
    return f"Savatda: {new:g} ta"


def show_cart(db, chat, mid=None):
    txt, kb, _ = cart_text(db, chat)
    if mid:
        edit(chat, mid, txt, kb)
    else:
        send(chat, txt, kb)


def ask_phone(chat):
    send(chat, "📞 Telefon raqamingizni yuboring (pastdagi tugma) yoki yozing: <code>+998901234567</code>",
         {"keyboard": [[{"text": "📞 Raqamni yuborish", "request_contact": True}], ["❌ Bekor qilish"]], "resize_keyboard": True, "one_time_keyboard": True})


def ask_address(chat):
    send(chat, "📍 Manzilni yozing yoki lokatsiyangizni yuboring.",
         {"keyboard": [[{"text": "📍 Lokatsiyani yuborish", "request_location": True}], ["❌ Bekor qilish"]], "resize_keyboard": True, "one_time_keyboard": True})


def confirm_view(db, chat, u):
    txt, _, sub = cart_text(db, chat)
    s = _st["get_settings"](db)
    ship_txt = "kuryerga alohida" if not s["shipCost"] and not s["freeShip"] else som(0 if (s["freeShip"] > 0 and sub >= s["freeShip"]) else s["shipCost"])
    send(chat, f"{txt.split('Jami')[0]}Jami: <b>{som(sub)}</b>\n🚚 Yetkazish: {ship_txt}\n\n👤 {esc(u['name'] or '')}\n📞 {esc(u['phone'] or '')}\n📍 {esc(u['address'] or '')}\n💵 To'lov: naqd (yetkazilganda)\n\nTasdiqlaysizmi?",
         ib([[btn("✅ Tasdiqlash", "ok"), btn("✏️ O'zgartirish", "o"), btn("❌ Bekor", "no")]]))


def my_orders(db, chat):
    rows = db.execute("SELECT o.no,o.date,o.status,o.total FROM orders o JOIN tg_orders t ON t.order_no=o.no WHERE t.chat_id=? ORDER BY o.no DESC LIMIT 6", (chat,)).fetchall()
    if not rows:
        return send(chat, "Hali buyurtmangiz yo'q.", MENU)
    send(chat, "📦 <b>Oxirgi buyurtmalaringiz</b>\n\n" + "\n".join(f"<b>#{r['no']}</b> · {str(r['date'])[:10]} · {som(r['total'])} · {STATUS_UZ.get(r['status'], r['status'])}" for r in rows), MENU)


def on_message(db, m):
    chat = m["chat"]["id"]
    tu = m.get("from", {})
    u = user(db, chat)
    if tu.get("username") and tu["username"] != u["username"]:
        set_user(db, chat, username=tu["username"]); u = user(db, chat)
    text = (m.get("text") or "").strip()
    state = u["state"] or ""

    if text in ("/start", "/menu") or text.startswith("/start "):
        set_user(db, chat, state="")
        return send(chat, f"Assalomu alaykum, <b>{esc(tu.get('first_name', ''))}</b>! 👋\n<b>Yarko Market</b> — oziq-ovqatni uyingizgacha yetkazamiz.\n\nMahsulot tanlang yoki nomini yozing (masalan: <i>sut</i>, <i>pampers</i>).", MENU)
    if text == "/myid":
        return send(chat, f"Sizning chat ID: <code>{chat}</code>")
    if text == "❌ Bekor qilish":
        set_user(db, chat, state="")
        return send(chat, "Bekor qilindi.", MENU)

    # buyurtma jarayoni
    if state == "name" and text:
        set_user(db, chat, name=text[:60], state="phone"); return ask_phone(chat)
    if state == "phone":
        ph = (m.get("contact") or {}).get("phone_number") or text
        try:
            ph = _st["normalize_phone"](ph)
        except Exception:
            return send(chat, "Raqam noto'g'ri. Masalan: <code>+998901234567</code>")
        set_user(db, chat, phone=ph, state="address"); return ask_address(chat)
    if state == "address":
        loc = m.get("location")
        if loc:
            set_user(db, chat, lat=round(loc["latitude"], 6), lng=round(loc["longitude"], 6), address="📍 Telegram lokatsiya", state="confirm")
        elif len(text) >= 3:
            set_user(db, chat, address=text[:200], lat=None, lng=None, state="confirm")
        else:
            return send(chat, "Manzil juda qisqa. Qayta yozing yoki lokatsiya yuboring.")
        send(chat, "Qabul qilindi ✅", MENU)
        return confirm_view(db, chat, user(db, chat))

    if text == "🛍 Katalog":
        return send(chat, "Kategoriyani tanlang:", cats_kb())
    if text == "🔎 Qidirish":
        set_user(db, chat, state="search")
        return send(chat, "Mahsulot nomini yozing (masalan: <i>sut</i>, <i>kofe</i>, <i>shampun</i>):")
    if text == "🛒 Savat":
        return show_cart(db, chat)
    if text == "📦 Buyurtmalarim":
        return my_orders(db, chat)
    if text == "🌐 Websayt":
        return send(chat, "Saytimiz:", ib([[{"text": "🛍 Do'konni ochish", "web_app": {"url": _st["site"]()}}]]))
    if text == "☎ Aloqa":
        s = _st["get_settings"](db)
        return send(chat, f"☎ <b>{esc(s['phone'])}</b>\n🕐 {esc(s['hours'])}", MENU)

    # qolgan har qanday matn = qidiruv
    if text and not text.startswith("/"):
        set_user(db, chat, state="")
        rows = search(db, text)
        rows = [r for r in rows if r["stock"] > 0]
        if not rows:
            return send(chat, "Hech narsa topilmadi. Boshqacha yozib ko'ring (nomlar lotin harfida: SUT, KOFE, PAMPERS) yoki «🛍 Katalog» dan tanlang.", MENU)
        lines = [f"{i}. {esc(r['name'])} — <b>{som(r['price'])}</b>" for i, r in enumerate(rows, 1)]
        kb = [[btn(f"➕ {r['name'][:30]}", f"a:{r['id']}")] for r in rows]
        kb.append([btn("🛒 Savat", "cart")])
        return send(chat, "🔎 <b>Topilgan mahsulotlar</b>\n\n" + "\n".join(lines), ib(kb))
    send(chat, "Menyudan tanlang 👇", MENU)


def on_callback(db, cb):
    chat = cb["message"]["chat"]["id"]
    mid = cb["message"]["message_id"]
    data = cb.get("data", "")
    qid = cb["id"]
    u = user(db, chat)
    ans = lambda t="": api("answerCallbackQuery", callback_query_id=qid, text=t)

    if data == "n":
        return ans()
    if data == "cats":
        ans(); return edit(chat, mid, "Kategoriyani tanlang:", cats_kb())
    if data.startswith("c:"):
        _, c, off = data.split(":")
        ans()
        t, kb = products_view(db, "cat=?", [c, int(off)], f"c:{c}", f"📂 <b>{esc(CATS.get(c, c))}</b>")
        return edit(chat, mid, t, kb)
    if data.startswith(("a:", "p:", "m:")):
        pid = data[2:]
        msg = add_qty(db, chat, pid, -1 if data[0] == "m" else 1)
        ans(msg)
        if data[0] in "pm":
            show_cart(db, chat, mid)
        return
    if data == "cart":
        ans(); return show_cart(db, chat)
    if data == "x":
        db.execute("DELETE FROM tg_cart WHERE chat_id=?", (chat,)); db.commit()
        ans("Tozalandi"); return edit(chat, mid, "🛒 Savat bo'sh.")
    if data == "o":  # buyurtma berish
        ans()
        txt, _, sub = cart_text(db, chat)
        s = _st["get_settings"](db)
        if not sub:
            return send(chat, txt, MENU)
        if sub < s["minOrder"]:
            return send(chat, f"Minimal buyurtma summasi {som(s['minOrder'])}. Yana mahsulot qo'shing.", MENU)
        if u["name"] and u["phone"]:
            set_user(db, chat, state="address")
            send(chat, f"Ma'lumotlaringiz: 👤 {esc(u['name'])}, 📞 {esc(u['phone'])}", MENU)
            return ask_address(chat)
        set_user(db, chat, state="name", name=cb["from"].get("first_name", "")[:60] or None)
        return send(chat, "👤 Ismingizni yozing:", {"remove_keyboard": True})
    if data == "no":
        set_user(db, chat, state=""); ans("Bekor qilindi")
        return edit(chat, mid, "Buyurtma bekor qilindi. Savat saqlandi.")
    if data == "ok":
        res, err = create_order(db, chat, u)
        if err:
            ans(); return send(chat, "⚠️ " + err, MENU)
        no, sub, ship, rows = res
        set_user(db, chat, state="")
        ans("Buyurtma qabul qilindi!")
        edit(chat, mid, f"✅ <b>Buyurtma #{no} qabul qilindi!</b>\nJami: <b>{som(sub + ship)}</b>\nTez orada siz bilan bog'lanamiz. Holati o'zgarsa shu yerda xabar beramiz.")
        send(chat, "Yana xarid qilish uchun menyudan foydalaning 👇", MENU)
        notify_admin(no, sub, ship, rows, user(db, chat))
        return
    ans()


# ---------------- Flask ----------------
def register(app, *, get_db, get_settings, now, normalize_phone, data_dir):
    from flask import jsonify, request
    _st.update(get_db=get_db, get_settings=get_settings, now=now, normalize_phone=normalize_phone, data_dir=data_dir)
    _st["site"] = lambda: "https://yarkomarket.pythonanywhere.com"

    @app.post("/api/tg/<key>")
    def tg_webhook(key):
        if not _token() or key != secret():
            return jsonify({"ok": False}), 404
        upd = request.get_json(silent=True) or {}
        try:
            db = _db()
            host = request.host_url.rstrip("/")
            _st["site"] = lambda: host
            if "message" in upd:
                on_message(db, upd["message"])
            elif "callback_query" in upd:
                on_callback(db, upd["callback_query"])
        except Exception as e:
            print("tg xato:", repr(e)[:300])
        return jsonify({"ok": True})
