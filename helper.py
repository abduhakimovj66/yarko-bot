"""Yarko Market — AI'siz (qoidalarga asoslangan) yordamchi. Pul ketmaydi, internet kerak emas.

Sayt rejimi: yetkazib berish, ish vaqti, to'lov, buyurtma, mahsulot qidirish (narx, qoldiq).
Admin rejimi: statistika, buyurtmalar, qoldiq, panel bo'yicha qadam-baqadam yo'riqnomalar.
"""
import re
import time

STATUS_UZ = {"new": "Yangi", "accepted": "Qabul qilindi", "delivering": "Yetkazilmoqda", "done": "Yetkazildi", "cancelled": "Bekor qilindi"}
CAT = {"dairy": "Sut va tuxum", "baby": "Bolalar uchun", "coffee": "Qahva va choy", "sweets": "Shirinliklar", "snacks": "Sneklar",
       "grocery": "Bakaleya", "oil": "Yog' va souslar", "canned": "Konservalar", "drinks": "Ichimliklar", "household": "Maishiy kimyo",
       "care": "Gigiyena va go'zallik", "pets": "Uy hayvonlari", "stationery": "Kanselyariya", "other": "Boshqa"}

STOP = set("""narx narxi narxlari narxlar qancha turadi bormi bor yoqmi nima necha so'm som sotiladi sotib olmoqchiman kerak menga
qidir top toping ko'rsat korsat ayt haqida uchun va yoki the a цена цены сколько стоит есть найди покажи мне нужен нужна для price prices how much find show me
do you have is are of""".split())


def _n(s):
    s = str(s).lower()
    for ch in "ʻʼ’‘`´":
        s = s.replace(ch, "'")
    return s


def _has(s, words):
    return any(w in s for w in words)


def _som(n):
    return f"{int(n):,}".replace(",", " ") + " so'm"


# ---------- matnlar (uz / ru / en) ----------
def _t(lang, uz, ru, en):
    return {"uz": uz, "ru": ru, "en": en}.get(lang, uz)


_CYR = dict(zip("абвгдезийклмнопрстуфхъыьэ", ["a", "b", "v", "g", "d", "e", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "kh", "", "y", "", "e"]))
_CYR.update({"ё": "yo", "ж": "j", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ю": "yu", "я": "ya", "қ": "q", "ғ": "g'", "ў": "o'", "ҳ": "h"})
# so'z -> mahsulot nomlarida uchraydigan variantlar
ALIAS = {"sut": ["sut", "moloko"], "moloko": ["moloko", "sut"], "qahva": ["kofe", "coffee", "qahva"], "kofe": ["kofe", "coffee"], "choy": ["choy", "chay", "chai"],
         "chay": ["choy", "chay", "chai"], "non": ["non", "xleb", "lavash"], "shakar": ["shakar", "saxar"], "saxar": ["shakar", "saxar"], "yog'": ["yog", "maslo", "oil"],
         "yog": ["yog", "maslo"], "maslo": ["maslo", "yog"], "go'sht": ["myaso", "kolbasa", "sosiska"], "tuxum": ["tuxum", "yaytso"], "pishloq": ["sir", "pishloq"], "sir": ["sir", "pishloq"],
         "taglik": ["pampers", "podguz", "taglik"], "shampun": ["shampun", "shampoo"], "sovun": ["sovun", "milo", "mylo"], "kukun": ["poroshok", "avtomat", "kukun"], "poroshok": ["poroshok", "avtomat"],
         "suv": ["suv", "voda", "water"], "sharbat": ["sok", "sharbat", "juice"], "konfet": ["konfet", "candy"], "shokolad": ["shokolad", "chocolate"]}


def _translit(s):
    return "".join(_CYR.get(ch, ch) for ch in s)


def _search(db, query, admin=False, limit=6):
    toks = [t for t in re.split(r"[^\w']+", _translit(_n(query))) if len(t) > 1 and t not in STOP and _translit(t) not in STOP][:5]
    if not toks:
        return [], toks
    base = "SELECT id,name,price,unit,cat,stock,hidden FROM products WHERE " + ("" if admin else "hidden=0 AND ")

    def run(groups):
        cond = " AND ".join("(" + " OR ".join("LOWER(name) LIKE ?" for _ in g) + ")" for g in groups)
        return db.execute(base + cond + " ORDER BY stock>0 DESC, name LIMIT ?", [f"%{w}%" for g in groups for w in g] + [limit]).fetchall()

    rows = run([ALIAS.get(t, [t]) for t in toks])
    if not rows and len(toks) > 1:
        rows = run([ALIAS.get(toks[0], [toks[0]])])
    return rows, toks


def _plist(rows, lang, admin=False):
    out = []
    for r in rows:
        stock = (_t(lang, "bor", "в наличии", "in stock") if r["stock"] > 0 else _t(lang, "tugagan", "нет в наличии", "out of stock"))
        extra = f", qoldiq: {r['stock']:g}" if admin else ""
        out.append(f"- **{r['name']}** — {_som(r['price'])} ({stock}{extra})")
    return "\n".join(out)


def shop_reply(q, lang, db, s):
    n = _n(q)
    if _has(n, ["salom", "assalom", "привет", "здравств", "hello", "hi "]) and len(n) < 25 or n in ("hi", "hello"):
        return _t(lang, "Salom! Mahsulot nomini yozing (masalan: *sut*, *pampers*, *kofe*) yoki yetkazib berish, ish vaqti, buyurtma haqida so'rang.",
                  "Здравствуйте! Напишите название товара (например: *молоко*, *pampers*) или спросите о доставке, часах работы, заказе.",
                  "Hi! Type a product name (e.g. *milk*, *pampers*) or ask about delivery, opening hours or ordering.")
    if _has(n, ["rahmat", "спасибо", "thank"]):
        return _t(lang, "Marhamat! Yana savol bo'lsa yozing.", "Пожалуйста! Если есть ещё вопросы — пишите.", "You're welcome! Ask if you need anything else.")
    if _has(n, ["yetkaz", "dostav", "доставк", "delivery", "deliver", "olib kel"]):
        free = s["freeShip"] > 0
        cost = s["shipCost"] > 0
        if not cost and not free:
            uz = "Yetkazib berish narxi buyurtma summasiga qo'shilmaydi: u kuryerga alohida to'lanadi."
            ru = "Стоимость доставки не входит в сумму заказа: она оплачивается курьеру отдельно."
            en = "Delivery is not included in the order total: it is paid to the courier separately."
        else:
            uz = f"Yetkazib berish: **{_som(s['shipCost'])}**." if not free else f"Yetkazib berish: **{_som(s['freeShip'])}** dan yuqori buyurtmalarda bepul, undan kam bo'lsa **{_som(s['shipCost'])}**."
            ru = f"Стоимость доставки: **{_som(s['shipCost'])}**." if not free else f"Доставка бесплатна при заказе от **{_som(s['freeShip'])}**, иначе **{_som(s['shipCost'])}**."
            en = f"Delivery costs **{_som(s['shipCost'])}**." if not free else f"Delivery is free for orders over **{_som(s['freeShip'])}**, otherwise **{_som(s['shipCost'])}**."
        return _t(lang, uz + f" Minimal buyurtma: **{_som(s['minOrder'])}**. Ish vaqti: {s['hours']}.", ru + f" Минимальный заказ: **{_som(s['minOrder'])}**. Время работы: {s['hours']}.", en + f" Minimum order: **{_som(s['minOrder'])}**. Hours: {s['hours']}.")
    if _has(n, ["minimal", "eng kam", "минимал", "minimum"]):
        return _t(lang, f"Minimal buyurtma summasi: **{_som(s['minOrder'])}**.", f"Минимальная сумма заказа: **{_som(s['minOrder'])}**.", f"Minimum order: **{_som(s['minOrder'])}**.")
    if _has(n, ["ish vaqt", "soat", "qachon ochiq", "ochiq", "vaqti", "telefon", "raqam", "aloqa", "bog'lan", "manzil", "график", "часы", "работа", "время", "телефон", "контакт", "связ", "hours", "open", "phone", "contact", "call"]):
        tg = f"\nTelegram: {s['telegram']}" if s.get("telegram") else ""
        return _t(lang, f"Ish vaqti: **{s['hours']}**\nTelefon: **{s['phone']}**{tg}", f"Время работы: **{s['hours']}**\nТелефон: **{s['phone']}**{tg}", f"Opening hours: **{s['hours']}**\nPhone: **{s['phone']}**{tg}")
    if _has(n, ["to'lov", "tolov", "naqd", "karta", "оплат", "наличн", "payment", "cash", "card", "pay "]):
        return _t(lang, "To'lov buyurtma rasmiylashtirishda tanlanadi (naqd yoki karta bilan, yetkazib berilganda). Aniq usullarni «Rasmiylashtirish» oynasida ko'rasiz.",
                  "Способ оплаты выбирается при оформлении заказа (наличными или картой при доставке). Доступные способы видны в окне «Оформить».",
                  "You choose the payment method at checkout (cash or card on delivery). The available options are shown in the checkout window.")
    if _has(n, ["buyurtma", "zakaz", "заказ", "order", "savat", "корзин", "cart", "rasmiylash", "sotib ol", "qanday ol"]) and not _search(db, q)[0]:
        return _t(lang, "Buyurtma berish:\n- Mahsulotdagi «+» tugmasi bilan savatga qo'shing\n- Yuqoridagi «Savat» tugmasini bosing\n- «Rasmiylashtirish» da ism, telefon va manzilni kiriting\n- Buyurtma holatini «Shaxsiy kabinet»da kuzatasiz",
                  "Как заказать:\n- Добавьте товары в корзину кнопкой «+»\n- Нажмите «Корзина» вверху\n- В «Оформить» укажите имя, телефон и адрес\n- Статус заказа виден в «Личном кабинете»",
                  "How to order:\n- Add items with the “+” button\n- Open the cart at the top\n- Press Checkout and enter name, phone and address\n- Track the order in your account")
    if _has(n, ["kabinet", "ro'yxatdan", "royxat", "parol", "login", "кабинет", "регистр", "пароль", "account", "register", "password"]):
        return _t(lang, "Shaxsiy kabinet (yuqoridagi odam belgisi): ro'yxatdan o'tish, kirish, buyurtmalar tarixi va ma'lumotlarni o'zgartirish.",
                  "Личный кабинет (значок человека вверху): регистрация, вход, история заказов и изменение данных.",
                  "Account (person icon at the top): sign up, log in, order history and profile changes.")
    if _has(n, ["til", "язык", "language", "rejim", "tungi", "dark", "тема", "theme", "sevimli", "избранн", "favorite"]):
        return _t(lang, "Yuqori o'ng burchakda: til tanlash (UZ/RU/EN), kunduzgi/tungi rejim va ♥ sevimlilar tugmalari bor.",
                  "Вверху справа: выбор языка (UZ/RU/EN), дневной/ночной режим и ♥ избранное.",
                  "Top right: language (UZ/RU/EN), light/dark mode and the ♥ favorites button.")
    rows, toks = _search(db, q)
    if rows:
        return _t(lang, "Topilgan mahsulotlar:\n", "Найденные товары:\n", "Found products:\n") + _plist(rows, lang) + _t(lang, "\n\nSavatga qo'shish uchun qidiruv oynasidan foydalaning.", "\n\nДобавить в корзину можно через поиск вверху.", "\n\nUse the search bar to add them to the cart.")
    if toks:
        return _t(lang, f"«{' '.join(toks)}» bo'yicha mahsulot topilmadi. Boshqacha yozib ko'ring (nomlar lotin harfida, masalan: SUT, KOFE, PAMPERS).",
                  f"По запросу «{' '.join(toks)}» ничего не найдено. Попробуйте иначе (названия на латинице: SUT, KOFE, PAMPERS).",
                  f"Nothing found for “{' '.join(toks)}”. Try another spelling (names are in Latin letters: SUT, KOFE, PAMPERS).")
    return _t(lang, "Mahsulot nomini yozing yoki yetkazib berish, ish vaqti, to'lov, buyurtma haqida so'rang.",
              "Напишите название товара или спросите о доставке, часах работы, оплате, заказе.",
              "Type a product name or ask about delivery, hours, payment or ordering.")


GUIDES = [
    (["zaxira", "backup", "nusxa", "tiklash"], "Zaxira nusxa: **Sozlamalar** bo'limida «Zaxira nusxa» qismi bor. U yerda nusxa olish, yuklab olish va avvalgisini tiklash mumkin. Server ham har kuni data/backups papkasiga nusxa saqlaydi."),
    (["parol", "login"], "Admin login/parol: **Sozlamalar → Admin login va parol**. Joriy parolni kiriting, yangisini yozing va saqlang. Standart `admin/admin` ni albatta almashtiring."),
    (["qo'sh", "qosh", "yangi mahsulot", "add"], "Mahsulot qo'shish:\n- **Mahsulotlar** bo'limiga kiring\n- O'ng yuqoridagi «+ Mahsulot qo'shish» ni bosing\n- Nom, narx, kategoriya, qoldiq va rasmni kiriting\n- «Saqlash» ni bosing"),
    (["rasm", "foto", "image"], "Rasm yuklash: **Mahsulotlar** → mahsulotni tanlang (tahrirlash) → rasm maydonidan fayl tanlang → «Saqlash». Rasmsiz mahsulotlarni filtrdan «Rasmsiz» deb tanlab topasiz."),
    (["yashir", "ko'rinmas", "hide"], "Yashirish: **Mahsulotlar** → mahsulotni tahrirlash → «Do'konda ko'rinadi» belgisini o'chiring. Yashirilgan mahsulot saytda ko'rinmaydi, o'chmaydi."),
    (["o'chir", "ochir", "delete"], "O'chirish: **Mahsulotlar** da bir yoki bir nechta mahsulotni tanlab o'chirish tugmasini bosing (tasdiq so'raladi). Buyurtmani o'chirish: **Buyurtmalar** → buyurtma → o'chirish. Ehtiyot bo'ling, qaytarib bo'lmaydi."),
    (["narx", "price", "o'zgart", "tahrir"], "Narx yoki ma'lumotni o'zgartirish: **Mahsulotlar** → mahsulotni tanlab tahrirlash oynasida narx/qoldiqni yozing → «Saqlash»."),
    (["csv", "yuklab", "export"], "CSV: **Mahsulotlar** bo'limi tepasidagi «⬇ CSV» tugmasi mahsulotlar ro'yxatini fayl qilib yuklab beradi."),
    (["holat", "status", "qabul", "yetkazil"], "Buyurtma holati: **Buyurtmalar** → buyurtmani oching → holatni tanlang: Yangi → Qabul qilindi → Yetkazilmoqda → Yetkazildi (yoki Bekor qilindi)."),
    (["mijoz", "blok", "customer"], "Mijozlar: **Mijozlar** bo'limida ro'yxat, bloklash (mijoz saytga kira olmaydi) va hisobni o'chirish bor. Buyurtmalar tarixda qoladi."),
    (["sozlama", "bepul", "minimal", "telefon", "ish vaqti", "setting"], "Sozlamalar: **Sozlamalar** bo'limida do'kon nomi, telefon, Telegram, ish vaqti, bepul yetkazish chegarasi, yetkazish narxi, minimal buyurtma va «kam qoldiq» chegarasi o'zgartiriladi."),
    (["kategor"], "Kategoriya: mahsulotni tahrirlaganda «Kategoriya» ro'yxatidan tanlanadi. Ro'yxatni filtrlash uchun **Mahsulotlar** tepasidagi kategoriya tanlagichidan foydalaning."),
]


OVERVIEW = ("Admin panel bo'limlari (chap menyu):\n- **Bosh sahifa**: bugungi va jami tushum, o'rtacha chek, eng ko'p sotilganlar, kam qolgan mahsulotlar\n"
            "- **Buyurtmalar**: holatni o'zgartirish, o'chirish\n- **Mijozlar**: ro'yxat, bloklash\n- **Mahsulotlar**: qo'shish, tahrirlash, rasm, yashirish, o'chirish, CSV\n"
            "- **Sozlamalar**: do'kon ma'lumotlari, yetkazish narxi, minimal buyurtma, admin parol, zaxira nusxa\n\nMen statistika va qoldiqni ayta olaman, qolganini qadam-baqadam tushuntiraman.")


def _stats(db):
    by = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM orders GROUP BY status")}
    rev = db.execute("SELECT COALESCE(SUM(total),0) s FROM orders WHERE status='done'").fetchone()["s"]
    tr = db.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) s FROM orders WHERE substr(date,1,10)=?", (time.strftime("%Y-%m-%d"),)).fetchone()
    states = ", ".join(f"{STATUS_UZ.get(k, k)}: {v}" for k, v in by.items()) or "buyurtma yo'q"
    return (f"**Statistika**\n- Bugun: {tr['n']} ta buyurtma, {_som(tr['s'])}\n- Yangi (kutayotgan): {by.get('new', 0)} ta\n- Holatlar bo'yicha: {states}\n- Yetkazilgan buyurtmalar tushumi: {_som(rev)}\n"
            f"- Mahsulotlar: {db.execute('SELECT COUNT(*) c FROM products').fetchone()['c']} ta, mijozlar: {db.execute('SELECT COUNT(*) c FROM users').fetchone()['c']} ta")


def admin_reply(q, db, s):
    n = _n(q)
    if _has(n, ["salom", "assalom", "привет", "hello"]) and len(n) < 25:
        return "Salom! Statistika (*bugun nechta buyurtma*), qoldiq (*tugagan mahsulotlar*), mahsulot qidirish yoki panel bo'yicha yo'riqnoma (*mahsulot qanday qo'shiladi*) so'rang."
    if _has(n, ["admin panel", "panel nima", "qanday ishlaydi", "bo'limlar", "imkoniyat", "nima qila", "yordam", "nimalar"]):
        return OVERVIEW
    if _has(n, ["kategoriya qo'sh", "yangi kategoriya", "kategoriya yarat"]):
        return "Kategoriyalar tayyor (14 ta) va panelda qo'shib bo'lmaydi. Mahsulotni tahrirlaganda kategoriyani tanlaysiz."
    if _has(n, ["dastavka", "dostavka", "yetkaz", "bepul", "minimal buyurtma", "telefon", "ish vaqti"]) and _has(n, ["qayer", "qanday", "o'zgar", "almash", "qo'y", "sozla"]):
        return GUIDES[10][1] + "\nYetkazish narxi 0 bo'lsa, u jami summaga qo'shilmaydi (kuryerga alohida to'lanadi)."
    if _has(n, ["bekor", "holat", "status", "qabul qil", "tasdiq"]) and _has(n, ["buyurtma", "zakaz"]) and _has(n, ["qanday", "qayer", "qil"]):
        return "Buyurtmani bekor qilish yoki holatini o'zgartirish: **Buyurtmalar** → buyurtmani oching → holatni tanlang (Yangi → Qabul qilindi → Yetkazilmoqda → Yetkazildi yoki **Bekor qilindi**)."
    if _has(n, ["ko'p sotil", "eng ko'p", "ommabop", "top mahsulot", "bestseller"]):
        rows = db.execute("SELECT name, SUM(qty) q, SUM(qty*price) s FROM order_items GROUP BY name ORDER BY q DESC LIMIT 8").fetchall()
        return "Eng ko'p sotilganlar:\n" + "\n".join(f"- **{r['name']}** — {r['q']:g} dona, {_som(r['s'])}" for r in rows) if rows else "Hali sotuv yo'q."
    if _has(n, ["rasmsiz", "rasmi yo'q", "rasm yo'q"]) and not _has(n, ["qanday", "qayer"]):
        rows = db.execute("SELECT name,price,unit,cat,stock,hidden FROM products WHERE img IS NULL OR img='' ORDER BY name LIMIT 15").fetchall()
        cnt = db.execute("SELECT COUNT(*) c FROM products WHERE img IS NULL OR img=''").fetchone()["c"]
        return f"Rasmsiz mahsulotlar: **{cnt}** ta" + (":\n" + _plist(rows, "uz", True) if rows else ".") + "\nRasm qo'shish: **Mahsulotlar** → «Rasmsiz» filtri → tahrirlash → rasm yuklash."
    if _has(n, ["nechta mijoz", "mijozlar soni", "mijoz bor", "mijozlar bor"]):
        return f"Ro'yxatdan o'tgan mijozlar: **{db.execute('SELECT COUNT(*) c FROM users').fetchone()['c']}** ta. Ro'yxat: **Mijozlar** bo'limida."
    if _has(n, ["hisobot", "report", "tushum grafik", "grafik"]):
        return "Hisobot **Bosh sahifa**da: bugungi va jami tushum, o'rtacha chek, oxirgi 14 kunlik tushum grafigi, eng ko'p sotilganlar. Raqamlarni ayttirib ham olishingiz mumkin: *bugungi tushum*.\n\n" + _stats(db)
    if _has(n, ["saqla", "ma'lumot"]) and _has(n, ["qanday", "qayer", "xavfsiz", "yo'qol"]):
        return GUIDES[0][1]
    for keys, text in GUIDES:
        if _has(n, keys) and _has(n, ["qanday", "qayerda", "qaerda", "nima", "yo'riq", "kerak", "how", "как", "qo'sh", "o'zgart", "o'chir", "yashir", "tiklash", "olinadi", "yuklab", "almash"]):
            return text
    if _has(n, ["tugagan", "qoldiq", "kam qol", "ombor", "stock", "tugab", "tovar qolmagan"]):
        lim = int(s.get("lowStock", 5))
        only_out = _has(n, ["tugagan", "tugab"])
        rows = db.execute("SELECT name,price,unit,cat,stock,hidden FROM products WHERE " + ("stock<=0" if only_out else "stock<=?") + " ORDER BY stock, name LIMIT 15", () if only_out else (lim,)).fetchall()
        if not rows:
            return "Qoldig'i kam yoki tugagan mahsulot yo'q."
        return ("Tugagan mahsulotlar" if only_out else f"Qoldig'i {lim} yoki undan kam mahsulotlar") + " (eng ko'pi 15 ta):\n" + _plist(rows, "uz", True)
    if _has(n, ["oxirgi", "ro'yxat", "royxat", "so'nggi", "recent"]) and _has(n, ["buyurtma", "zakaz", "order"]):
        rows = db.execute("SELECT no,date,status,name,total FROM orders ORDER BY no DESC LIMIT 8").fetchall()
        if not rows:
            return "Hali buyurtma yo'q."
        return "Oxirgi buyurtmalar:\n" + "\n".join(f"- **#{r['no']}** — {r['name']}, {_som(r['total'])}, {STATUS_UZ.get(r['status'], r['status'])} ({str(r['date'])[:10]})" for r in rows)
    if _has(n, ["buyurtma", "sotuv", "tushum", "statistik", "bugun", "foyda", "order", "sales", "daromad", "yangi buyurtma"]):
        return _stats(db)
    rows, toks = _search(db, q, admin=True, limit=8)
    if rows:
        return "Topilgan mahsulotlar:\n" + _plist(rows, "uz", True)
    for keys, text in GUIDES:
        if _has(n, keys):
            return text
    return ("Savolni tushunmadim. Men quyidagilarni bilaman:\n- *Bugun nechta buyurtma bor?*, *oxirgi buyurtmalar*, *eng ko'p sotilgan*\n- *Tugagan mahsulotlar*, *rasmsiz mahsulotlar*, *nechta mijoz bor*\n"
            "- Mahsulot nomi (qoldiq va narxini ko'rsataman)\n- *Mahsulot qanday qo'shiladi?*, *zaxira nusxa*, *parolni almashtirish*, *buyurtmani bekor qilish*, *admin panel nima*\n\n"
            "Erkin savollarga javob berish uchun haqiqiy AI (Claude API kaliti) kerak.")
