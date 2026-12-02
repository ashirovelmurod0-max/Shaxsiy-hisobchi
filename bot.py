# -*- coding: utf-8 -*-
"""
SHAXSIY HISOBCHI — odamlar uchun shaxsiy moliya boti (Telegram + Mini App)

Bu faylni o'zgartirish shart emas.
Sozlamalar: serverda (Railway) — "Variables" bo'limida; kompyuterda — "sozlamalar.txt" faylida.
Faqat Python'ning o'zi kerak: qo'shimcha hech narsa o'rnatilmaydi.

Imkoniyatlar:
  • Oddiy gap bilan xarajat va kirim yozish ("taksiga 25 ming", "maosh tushdi 6 mln")
  • Oddiy yozuvlar AI'siz, bot o'zi taniydi (tez va bepul); murakkablari Claude orqali
  • Toifalar va oylik limitlar (80% va 100% da ogohlantirish)
  • Hamyonlar: naqd, kartalar, dollar; ular orasida o'tkazma va valyuta almashtirish
  • Markaziy bank kursi (cbu.uz) avtomatik
  • Qarzlar: berdim / oldim / qaytardi / qaytardim, muddat eslatmasi
  • Majburiy to'lovlar: kredit, bo'lib to'lash, kommunal, internet — to'lov kuni eslatma
  • Chek, SMS, Click/Payme skrinshotini o'qish
  • Kunlik hisobot, haftalik tahlil, Excel
  • Bepul sinov muddati, obuna, admin buyruqlari, kunlik zaxira nusxa
1.1: Telegram Mini App (webapp/index.html): bosh sahifa, tarix, byudjet, qarzlar, hamyonlar
1.2: Obuna to'lovi (karta + chek, admin tasdiqlaydi), tariflar, promokodlar
"""
import base64
import calendar
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from collections import deque
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from urllib.parse import parse_qsl, urlparse
from xml.sax.saxutils import escape

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSIYA = "1.2.1"
PAPKA = os.path.dirname(os.path.abspath(__file__))
TZ = timezone(timedelta(hours=5))  # O'zbekiston vaqti (UTC+5)
HAFTA = ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"]
VALYUTALAR = {"UZS": "so'm", "USD": "$", "EUR": "€", "RUB": "rubl"}


# ───────────────────────── Sozlamalar ─────────────────────────

def toxta(xabar):
    print("\n❌ " + xabar + "\n")
    sys.exit(1)


SOZLAMA_KALITLARI = ("TELEGRAM_TOKEN", "CLAUDE_API_KEY", "ADMIN_ID", "MODEL", "BOT_NOMI", "HISOBOT_SOATI",
                     "ESLATMA_SOATI", "SINOV_KUNI", "OBUNA_KUNI", "TOLOV_MATNI", "DATA_DIR", "ZAXIRA", "PARALLEL",
                     "WEBAPP_URL", "KARTA_RAQAM", "KARTA_EGASI", "ALOQA", "NARX_1OY", "NARX_3OY", "NARX_1YIL")


def sozlamalarni_oqi():
    """Avval server o'zgaruvchilari (Railway Variables), keyin sozlamalar.txt."""
    yol = os.path.join(PAPKA, "sozlamalar.txt")
    s = {}
    if os.path.exists(yol):
        with open(yol, encoding="utf-8-sig") as f:
            for qator in f:
                qator = qator.strip()
                if not qator or qator.startswith("#") or "=" not in qator:
                    continue
                k, v = qator.split("=", 1)
                s[k.strip().upper()] = v.strip().strip('"').strip("'")
    for k in SOZLAMA_KALITLARI:
        if os.environ.get(k, "").strip():
            s[k] = os.environ[k].strip()
    if not s.get("TELEGRAM_TOKEN") and not os.path.exists(yol):
        toxta("Sozlamalar topilmadi. Serverda Variables bo'limiga TELEGRAM_TOKEN, CLAUDE_API_KEY va ADMIN_ID ni "
              "kiriting, kompyuterda esa sozlamalar.txt bot.py bilan bitta papkada turishi kerak.")
    return s


def butun(qiymat, standart):
    try:
        return int(str(qiymat).strip())
    except (TypeError, ValueError):
        return standart


S = sozlamalarni_oqi()
TELEGRAM_TOKEN = S.get("TELEGRAM_TOKEN", "")
CLAUDE_KALIT = S.get("CLAUDE_API_KEY", "")
MODEL = S.get("MODEL") or "claude-haiku-5-5"
BOT_NOMI = S.get("BOT_NOMI") or "Shaxsiy Hisobchi"
ADMINLAR = {int(x) for x in re.split(r"[,;\s]+", S.get("ADMIN_ID", "")) if x.isdigit() and int(x) > 0}
HISOBOT_SOATI = butun(S.get("HISOBOT_SOATI"), 21)
ESLATMA_SOATI = butun(S.get("ESLATMA_SOATI"), 9)
SINOV_KUNI = butun(S.get("SINOV_KUNI"), 14)
OBUNA_KUNI = butun(S.get("OBUNA_KUNI"), 30)
TOLOV_MATNI = S.get("TOLOV_MATNI") or ""  # ixtiyoriy qo'shimcha matn (obuna tugaganda ko'rsatiladi)
ZAXIRA = (S.get("ZAXIRA") or "1") != "0"
PARALLEL = max(1, butun(S.get("PARALLEL"), 8))
SERVERDA = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("PORT"))
PORT = butun(os.environ.get("PORT"), 0)
DATA_DIR = S.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or PAPKA
os.makedirs(DATA_DIR, exist_ok=True)
DB_YOL = os.path.join(DATA_DIR, "shaxsiy.db")

if not TELEGRAM_TOKEN or "BU_YERGA" in TELEGRAM_TOKEN:
    toxta("TELEGRAM_TOKEN to'ldirilmagan (BotFather bergan token).")
if not CLAUDE_KALIT or "BU_YERGA" in CLAUDE_KALIT:
    toxta("CLAUDE_API_KEY to'ldirilmagan (platform.claude.com dan olinadi).")


# ───────────────────────── Ma'lumotlar bazasi ─────────────────────────

class _Baza:
    """Har bir oqim uchun alohida ulanish — bir vaqtda ishlash xavfsiz bo'lishi uchun."""

    def __init__(self, yol):
        self.yol = yol
        self._mahalliy = threading.local()

    def ulanish(self):
        c = getattr(self._mahalliy, "c", None)
        if c is None:
            c = sqlite3.connect(self.yol, timeout=30, check_same_thread=False)
            c.execute("PRAGMA busy_timeout=30000")
            self._mahalliy.c = c
        return c

    def __getattr__(self, nom):
        return getattr(self.ulanish(), nom)


DB = _Baza(DB_YOL)
try:
    DB.execute("PRAGMA journal_mode=WAL")
except sqlite3.DatabaseError:
    pass

SXEMA = """
CREATE TABLE IF NOT EXISTS foydalanuvchilar (
    user_id   INTEGER PRIMARY KEY,
    ism       TEXT,
    username  TEXT,
    qoshilgan TEXT,
    tugash    TEXT,               -- obuna (yoki sinov) tugash sanasi
    faol      INTEGER DEFAULT 1,
    oxirgi    TEXT                -- oxirgi faollik sanasi
);
CREATE TABLE IF NOT EXISTS hamyonlar (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    hisob_id  INTEGER NOT NULL,
    nomi      TEXT NOT NULL,
    kalit     TEXT NOT NULL,
    valyuta   TEXT NOT NULL DEFAULT 'UZS',
    boshlangich REAL NOT NULL DEFAULT 0,
    asosiy    INTEGER DEFAULT 0,
    faol      INTEGER DEFAULT 1,
    UNIQUE (hisob_id, kalit)
);
CREATE TABLE IF NOT EXISTS toifalar (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    hisob_id  INTEGER NOT NULL,
    nomi      TEXT NOT NULL,
    kalit     TEXT NOT NULL,
    turi      TEXT NOT NULL DEFAULT 'xarajat',   -- xarajat / kirim
    belgi     TEXT,
    oylik_limit INTEGER,
    faol      INTEGER DEFAULT 1,
    UNIQUE (hisob_id, turi, kalit)
);
CREATE TABLE IF NOT EXISTS amallar (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    hisob_id  INTEGER NOT NULL,
    sana      TEXT NOT NULL,
    vaqt      TEXT NOT NULL,
    turi      TEXT NOT NULL,      -- xarajat / kirim / otkazma
    summa     REAL NOT NULL,      -- hamyon valyutasida
    valyuta   TEXT NOT NULL DEFAULT 'UZS',
    summa_som INTEGER,            -- hisobotlar uchun so'mdagi qiymati
    toifa_id  INTEGER,
    hamyon_id INTEGER,
    hamyon2_id INTEGER,           -- o'tkazmada: qaysi hamyonga
    summa2    REAL,               -- o'tkazmada: qabul qilgan hamyonga tushgan summa
    izoh      TEXT,
    manba     TEXT,               -- tez / ai / rasm / tolov
    tolov_id  INTEGER
);
CREATE TABLE IF NOT EXISTS qarzlar (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    hisob_id  INTEGER NOT NULL,
    kim       TEXT NOT NULL,
    kalit     TEXT NOT NULL,
    harakat   TEXT NOT NULL,      -- berdim / qaytardi / oldim / qaytardim
    summa     REAL NOT NULL,      -- +: u menga qarzdor bo'ldi (yoki men qarzimni uzdim), -: aksincha
    valyuta   TEXT NOT NULL DEFAULT 'UZS',
    hamyon_id INTEGER,
    muddat    TEXT,
    sana      TEXT NOT NULL,
    vaqt      TEXT NOT NULL,
    izoh      TEXT
);
CREATE TABLE IF NOT EXISTS tolovlar (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    hisob_id  INTEGER NOT NULL,
    nomi      TEXT NOT NULL,
    kalit     TEXT NOT NULL,
    summa     REAL NOT NULL,
    valyuta   TEXT NOT NULL DEFAULT 'UZS',
    kun       INTEGER NOT NULL,   -- oyning qaysi kuni
    toifa_id  INTEGER,
    hamyon_id INTEGER,
    qolgan    INTEGER,            -- necha marta qoldi (kredit uchun); NULL = muddatsiz
    faol      INTEGER DEFAULT 1,
    qoshilgan TEXT
);
CREATE TABLE IF NOT EXISTS tolov_holati (
    tolov_id  INTEGER NOT NULL,
    oy        TEXT NOT NULL,      -- YYYY-MM
    holat     TEXT NOT NULL,      -- tolandi / otkazildi
    amal_id   INTEGER,
    PRIMARY KEY (tolov_id, oy)
);
CREATE TABLE IF NOT EXISTS sozlar (
    hisob_id  INTEGER NOT NULL,
    soz       TEXT NOT NULL,
    toifa_id  INTEGER NOT NULL,
    PRIMARY KEY (hisob_id, soz)
);
CREATE TABLE IF NOT EXISTS sozlamalar (
    hisob_id  INTEGER NOT NULL,   -- 0 = umumiy (masalan, valyuta kursi)
    kalit     TEXT NOT NULL,
    qiymat    TEXT,
    PRIMARY KEY (hisob_id, kalit)
);
CREATE TABLE IF NOT EXISTS yuborilgan (kalit TEXT PRIMARY KEY);
CREATE INDEX IF NOT EXISTS i_amal ON amallar(hisob_id, sana);
CREATE INDEX IF NOT EXISTS i_qarz ON qarzlar(hisob_id, kalit);
CREATE INDEX IF NOT EXISTS i_tolov ON tolovlar(hisob_id);
"""


def baza_tayyorla():
    DB.executescript(SXEMA)
    DB.commit()


baza_tayyorla()


def sozlama(hisob_id, kalit, standart=None):
    r = DB.execute("SELECT qiymat FROM sozlamalar WHERE hisob_id=? AND kalit=?", (hisob_id, kalit)).fetchone()
    return r[0] if r else standart


def sozlama_yoz(hisob_id, kalit, qiymat):
    DB.execute("INSERT INTO sozlamalar (hisob_id, kalit, qiymat) VALUES (?,?,?) "
               "ON CONFLICT(hisob_id, kalit) DO UPDATE SET qiymat=excluded.qiymat", (hisob_id, kalit, str(qiymat)))
    DB.commit()


# ───────────────────────── Yordamchi funksiyalar ─────────────────────────

def hozir():
    return datetime.now(TZ)


def bugun():
    return hozir().date().isoformat()


def joriy_oy():
    return bugun()[:7]


def pul(n, valyuta="UZS"):
    """1250000 -> '1 250 000 so'm';  20.5 USD -> '20.50 $'"""
    n = float(n or 0)
    belgi = "-" if n < 0 else ""
    n = abs(n)
    if valyuta == "UZS" or n == int(n):
        matn = f"{int(round(n)):,}".replace(",", " ")
    else:
        matn = f"{n:,.2f}".replace(",", " ")
    return f"{belgi}{matn} {VALYUTALAR.get(valyuta, valyuta)}"


def sana_tekshir(s):
    if not s:
        return bugun()
    return date.fromisoformat(str(s).strip()[:10]).isoformat()


def kalit_yasa(ism):
    k = " ".join(str(ism).strip().lower().split())
    for b in ("ʻ", "ʼ", "`", "‘", "’", "´"):
        k = k.replace(b, "'")
    return k


def bir_marta(kalit):
    """Shu kalit bilan xabar hali yuborilmagan bo'lsa True qaytaradi va belgilab qo'yadi."""
    cur = DB.execute("INSERT OR IGNORE INTO yuborilgan (kalit) VALUES (?)", (kalit,))
    DB.commit()  # takror bo'lsa ham tranzaksiya yopiladi — aks holda baza qulflanib qoladi
    return cur.rowcount == 1


def tranzaksiyani_yop():
    """Xatolik sabab ochiq qolgan tranzaksiyani bekor qiladi, shunda baza boshqalar uchun qulflanmaydi."""
    try:
        if DB.ulanish().in_transaction:
            DB.rollback()
    except Exception:
        pass


def oy_kuni(oy, kun):
    """'2026-02', 31 -> '2026-02-28' (oyda bunday kun bo'lmasa — oxirgi kun)."""
    y, m = int(oy[:4]), int(oy[5:7])
    return date(y, m, min(int(kun), calendar.monthrange(y, m)[1])).isoformat()


def oy_chegaralari(matn=""):
    """'2026-11' yoki bo'sh -> (oy boshi, oy oxiri yoki bugun)"""
    m = re.search(r"(\d{4})-(\d{1,2})", matn or "")
    if m:
        y, o = int(m.group(1)), int(m.group(2))
    else:
        h = hozir().date()
        y, o = h.year, h.month
    boshi = date(y, o, 1)
    oxiri = date(y, o, calendar.monthrange(y, o)[1])
    if boshi <= hozir().date() <= oxiri:
        oxiri = hozir().date()
    return boshi.isoformat(), oxiri.isoformat()


# ───────────────────────── Valyuta kursi (Markaziy bank) ─────────────────────────

_KURS_QULF = threading.Lock()


def kurs(valyuta):
    """1 birlik valyuta necha so'm. Markaziy bank (cbu.uz) kursi, 6 soatda bir yangilanadi.
    Internet bo'lmasa — oxirgi ma'lum kurs. Umuman ma'lum bo'lmasa — None."""
    if valyuta == "UZS":
        return 1.0
    with _KURS_QULF:
        saqlangan = sozlama(0, f"kurs_{valyuta}")
        if saqlangan:
            qiymat, vaqt = saqlangan.split("|")
            if time.time() - float(vaqt) < 6 * 3600:
                return float(qiymat)
        try:
            with urllib.request.urlopen(f"https://cbu.uz/uz/arkhiv-kursov-valyut/json/{valyuta}/", timeout=15) as r:
                d = json.loads(r.read().decode("utf-8"))
            qiymat = float(str(d[0]["Rate"]).replace(",", "."))
            sozlama_yoz(0, f"kurs_{valyuta}", f"{qiymat}|{time.time()}")
            return qiymat
        except Exception as e:
            print(f"Kursni olib bo'lmadi ({valyuta}): {e}")
            return float(saqlangan.split("|")[0]) if saqlangan else None


def somga(summa, valyuta):
    k = kurs(valyuta)
    return None if k is None else int(round(float(summa) * k))


# ───────────────────────── Foydalanuvchi va obuna ─────────────────────────

STANDART_TOIFALAR = [
    ("xarajat", "🛒", "Oziq-ovqat"), ("xarajat", "🍽", "Kafe va tushlik"), ("xarajat", "🚕", "Transport"),
    ("xarajat", "🚗", "Avtomobil"), ("xarajat", "🏠", "Uy va kommunal"), ("xarajat", "📱", "Aloqa va internet"),
    ("xarajat", "👕", "Kiyim"), ("xarajat", "💊", "Sog'liq"), ("xarajat", "🎓", "Ta'lim"),
    ("xarajat", "🎉", "Ko'ngilochar"), ("xarajat", "🎁", "Sovg'alar"), ("xarajat", "👶", "Bolalar"),
    ("xarajat", "🏦", "Kredit va bo'lib to'lash"), ("xarajat", "📦", "Boshqa"),
    ("kirim", "💼", "Maosh"), ("kirim", "💻", "Qo'shimcha daromad"), ("kirim", "🎁", "Sovg'a va yordam"),
    ("kirim", "📦", "Boshqa kirim"),
]


def foydalanuvchi_qatori(user_id):
    return DB.execute("SELECT user_id, ism, username, qoshilgan, tugash, faol FROM foydalanuvchilar WHERE user_id=?",
                      (user_id,)).fetchone()


def holat(user_id):
    """'ok', 'muddat' (obuna tugagan), 'ochiq' (o'chirilgan) yoki 'yoq'."""
    r = foydalanuvchi_qatori(user_id)
    if user_id in ADMINLAR:
        return "ok" if r else "yoq"
    if not r:
        return "yoq"
    if not r[5]:
        return "ochiq"
    if r[4] and r[4] < bugun():
        return "muddat"
    return "ok"


def royxatdan_otkaz(user_id, ism, username):
    """Yangi foydalanuvchi: sinov muddati, standart hamyonlar va toifalar."""
    tugash = (hozir().date() + timedelta(days=SINOV_KUNI)).isoformat()
    DB.execute("INSERT OR IGNORE INTO foydalanuvchilar (user_id, ism, username, qoshilgan, tugash, faol, oxirgi) "
               "VALUES (?,?,?,?,?,1,?)", (user_id, ism, username, bugun(), tugash, bugun()))
    for i, (nomi, val) in enumerate((("Naqd", "UZS"), ("Karta", "UZS"))):
        DB.execute("INSERT OR IGNORE INTO hamyonlar (hisob_id, nomi, kalit, valyuta, asosiy) VALUES (?,?,?,?,?)",
                   (user_id, nomi, kalit_yasa(nomi), val, 1 if i == 0 else 0))
    for turi, belgi, nomi in STANDART_TOIFALAR:
        DB.execute("INSERT OR IGNORE INTO toifalar (hisob_id, nomi, kalit, turi, belgi) VALUES (?,?,?,?,?)",
                   (user_id, nomi, kalit_yasa(nomi), turi, belgi))
    DB.commit()
    return tugash


def admin_xabar(matn):
    for a in ADMINLAR:
        yubor(a, matn)


# ───────────────────────── Toifa va hamyonlar ─────────────────────────

def toifalar(hid, turi=None):
    q = "SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar WHERE hisob_id=? AND faol=1"
    p = [hid]
    if turi:
        q += " AND turi=?"
        p.append(turi)
    return DB.execute(q + " ORDER BY turi DESC, id", p).fetchall()


def toifa_qatori(hid, tid):
    return DB.execute("SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar WHERE id=? AND hisob_id=?",
                      (tid, hid)).fetchone()


def toifa_top(hid, nom, turi):
    k = kalit_yasa(nom or "")
    if not k:
        return None
    r = DB.execute("SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar WHERE hisob_id=? AND turi=? AND kalit=?",
                   (hid, turi, k)).fetchone()
    if r:
        return r
    r = DB.execute("SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar WHERE hisob_id=? AND turi=? AND faol=1 "
                   "AND (kalit LIKE ? OR ? LIKE '%' || kalit || '%') ORDER BY length(kalit) LIMIT 1",
                   (hid, turi, f"%{k}%", k)).fetchone()
    return r


def boshqa_toifa(hid, turi):
    nom = "Boshqa" if turi == "xarajat" else "Boshqa kirim"
    r = toifa_top(hid, nom, turi)
    if r:
        return r
    DB.execute("INSERT INTO toifalar (hisob_id, nomi, kalit, turi, belgi) VALUES (?,?,?,?,?)",
               (hid, nom, kalit_yasa(nom), turi, "📦"))
    DB.commit()
    return toifa_top(hid, nom, turi)


def toifa_nomi(r):
    return f"{r[3] or ''} {r[1]}".strip() if r else "Toifasiz"


def hamyonlar(hid):
    return DB.execute("SELECT id, nomi, valyuta, boshlangich, asosiy FROM hamyonlar WHERE hisob_id=? AND faol=1 "
                      "ORDER BY asosiy DESC, id", (hid,)).fetchall()


def hamyon_qatori(hid, hmid):
    return DB.execute("SELECT id, nomi, valyuta, boshlangich, asosiy FROM hamyonlar WHERE id=? AND hisob_id=?",
                      (hmid, hid)).fetchone()


def hamyon_top(hid, nom=None, valyuta=None):
    """Nom bo'yicha topadi; nom berilmasa — shu valyutadagi asosiy (yoki birinchi) hamyon."""
    if nom:
        k = kalit_yasa(nom)
        r = DB.execute("SELECT id, nomi, valyuta, boshlangich, asosiy FROM hamyonlar WHERE hisob_id=? AND faol=1 "
                       "AND (kalit=? OR kalit LIKE ? OR ? LIKE '%' || kalit || '%') "
                       "ORDER BY (kalit=?) DESC, length(kalit) DESC LIMIT 1", (hid, k, f"%{k}%", k, k)).fetchone()
        if r:
            return r
        # "kartadan", "humo bilan" kabi — so'z boshi bo'yicha
        for x in hamyonlar(hid):
            if kalit_yasa(x[1])[:4] and k.startswith(kalit_yasa(x[1])[:4]):
                return x
        return None
    for x in hamyonlar(hid):
        if valyuta in (None, x[2]):
            return x
    return None


def hamyon_qoldigi(hid, hmid):
    h = hamyon_qatori(hid, hmid)
    if not h:
        return 0
    q = DB.execute(
        "SELECT COALESCE(SUM(CASE WHEN turi='kirim' AND hamyon_id=:h THEN summa "
        "WHEN turi='xarajat' AND hamyon_id=:h THEN -summa "
        "WHEN turi='otkazma' AND hamyon_id=:h THEN -summa ELSE 0 END),0) + "
        "COALESCE(SUM(CASE WHEN turi='otkazma' AND hamyon2_id=:h THEN summa2 ELSE 0 END),0) "
        "FROM amallar WHERE hisob_id=:hid AND (hamyon_id=:h OR hamyon2_id=:h)", {"h": hmid, "hid": hid}).fetchone()[0]
    qz = DB.execute("SELECT COALESCE(SUM(summa),0) FROM qarzlar WHERE hisob_id=? AND hamyon_id=?",
                    (hid, hmid)).fetchone()[0]
    return h[3] + q - qz


def hamyonlar_holati(hid):
    natija, jami = [], 0
    for x in hamyonlar(hid):
        q = hamyon_qoldigi(hid, x[0])
        s = somga(q, x[2])
        natija.append({"hamyon": x[1], "valyuta": x[2], "qoldiq": round(q, 2), "somda": s, "asosiy": bool(x[4])})
        jami += s or 0
    return {"hamyonlar": natija, "jami_somda": jami}


# ───────────────────────── Yozuvlar ─────────────────────────

def amal_yoz(hid, turi, summa, valyuta, toifa_id, hamyon_id, izoh="", sana=None, manba="ai", tolov_id=None,
             hamyon2_id=None, summa2=None):
    sana = sana_tekshir(sana)
    cur = DB.execute(
        "INSERT INTO amallar (hisob_id, sana, vaqt, turi, summa, valyuta, summa_som, toifa_id, hamyon_id, "
        "hamyon2_id, summa2, izoh, manba, tolov_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (hid, sana, hozir().strftime("%H:%M"), turi, float(summa), valyuta, somga(summa, valyuta), toifa_id,
         hamyon_id, hamyon2_id, summa2, izoh or "", manba, tolov_id))
    DB.commit()
    return cur.lastrowid


def amal_qatori(hid, aid):
    return DB.execute("SELECT id, sana, turi, summa, valyuta, toifa_id, hamyon_id, izoh, summa_som FROM amallar "
                      "WHERE id=? AND hisob_id=?", (aid, hid)).fetchone()


def oylik_sarf(hid, tid, oy=None):
    oy = oy or joriy_oy()
    return int(DB.execute("SELECT COALESCE(SUM(summa_som),0) FROM amallar WHERE hisob_id=? AND turi='xarajat' "
                          "AND toifa_id=? AND substr(sana,1,7)=?", (hid, tid, oy)).fetchone()[0])


def limit_tekshir(hid, tid, sana):
    """Toifa limitining 80% yoki 100% iga yetilgan bo'lsa — ogohlantirish matni (har oyda bir marta)."""
    t = toifa_qatori(hid, tid)
    if not t or not t[4] or str(sana)[:7] != joriy_oy():
        return None
    sarf, limit = oylik_sarf(hid, tid), t[4]
    oy = joriy_oy()
    if sarf >= limit:
        bir_marta(f"limit:{hid}:{tid}:{oy}:80")
        if bir_marta(f"limit:{hid}:{tid}:{oy}:100"):
            return (f"🔴 {toifa_nomi(t)} limiti tugadi: {pul(sarf)} / {pul(limit)} "
                    f"(+{pul(sarf - limit)} oshib ketdi).")
    elif sarf >= limit * 0.8:
        if bir_marta(f"limit:{hid}:{tid}:{oy}:80"):
            return f"🟡 {toifa_nomi(t)}: limitning {sarf * 100 // limit}% i ishlatildi. Oy oxirigacha {pul(limit - sarf)} qoldi."
    return None


def bugungi_xarajat(hid):
    return int(DB.execute("SELECT COALESCE(SUM(summa_som),0) FROM amallar WHERE hisob_id=? AND turi='xarajat' "
                          "AND sana=?", (hid, bugun())).fetchone()[0])


# ───────────────────────── Qarzlar ─────────────────────────

QARZ_BELGI = {"berdim": 1, "qaytardi": -1, "oldim": -1, "qaytardim": 1}


def qarz_qoldiqlari(hid):
    """[{kim, valyuta, qoldiq (+: u menga qarzdor, -: men qarzdorman), muddat, oxirgi}]"""
    natija = []
    for kalit, val, qoldiq, oxirgi in DB.execute(
            "SELECT kalit, valyuta, SUM(summa), MAX(sana) FROM qarzlar WHERE hisob_id=? "
            "GROUP BY kalit, valyuta HAVING ABS(SUM(summa)) > 0.001 ORDER BY SUM(summa) DESC", (hid,)).fetchall():
        kim = DB.execute("SELECT kim FROM qarzlar WHERE hisob_id=? AND kalit=? ORDER BY id LIMIT 1",
                         (hid, kalit)).fetchone()[0]  # birinchi yozilgandagi ko'rinishi
        m = DB.execute("SELECT muddat FROM qarzlar WHERE hisob_id=? AND kalit=? AND valyuta=? AND muddat IS NOT NULL "
                       "ORDER BY id DESC LIMIT 1", (hid, kalit, val)).fetchone()
        natija.append({"kim": kim, "valyuta": val, "qoldiq": round(qoldiq, 2), "muddat": m[0] if m else None,
                       "oxirgi_harakat": oxirgi})
    return natija


def qarzlar_matni(hid):
    r = qarz_qoldiqlari(hid)
    if not r:
        return "Qarzlar yo'q 👍"
    menga = [x for x in r if x["qoldiq"] > 0]
    mendan = [x for x in r if x["qoldiq"] < 0]
    q = []
    if menga:
        q.append("🟢 Sizga qarzdorlar:")
        q += [f"• {x['kim']}: {pul(x['qoldiq'], x['valyuta'])}" + (f"  (muddat {x['muddat']})" if x["muddat"] else "")
              for x in menga]
    if mendan:
        if q:
            q.append("")
        q.append("🔴 Siz qarzdorsiz:")
        q += [f"• {x['kim']}: {pul(-x['qoldiq'], x['valyuta'])}" + (f"  (muddat {x['muddat']})" if x["muddat"] else "")
              for x in mendan]
    return "\n".join(q).strip()


# ───────────────────────── Majburiy to'lovlar ─────────────────────────

def tolovlar(hid, faqat_faol=True):
    return DB.execute("SELECT id, nomi, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, faol FROM tolovlar "
                      "WHERE hisob_id=?" + (" AND faol=1" if faqat_faol else "") + " ORDER BY kun, id",
                      (hid,)).fetchall()


def tolov_top(hid, nom):
    k = kalit_yasa(nom or "")
    if not k:
        return None
    return DB.execute("SELECT id, nomi, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, faol FROM tolovlar "
                      "WHERE hisob_id=? AND faol=1 AND (kalit=? OR kalit LIKE ? OR ? LIKE '%' || kalit || '%') "
                      "ORDER BY (kalit=?) DESC LIMIT 1", (hid, k, f"%{k}%", k, k)).fetchone()


def tolov_holati_ol(tid, oy):
    r = DB.execute("SELECT holat FROM tolov_holati WHERE tolov_id=? AND oy=?", (tid, oy)).fetchone()
    return r[0] if r else None


def tolovni_bajar(hid, tid, oy=None, summa=None, hamyon_id=None):
    """To'lovni 'to'landi' deb belgilaydi va xarajat sifatida yozadi. Qaytaradi: (matn, ogohlantirish)."""
    oy = oy or joriy_oy()
    t = DB.execute("SELECT id, nomi, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, faol FROM tolovlar "
                   "WHERE id=? AND hisob_id=?", (tid, hid)).fetchone()
    if not t:
        raise ValueError("to'lov topilmadi")
    if tolov_holati_ol(tid, oy) == "tolandi":
        return f"«{t[1]}» {oy} oyi uchun allaqachon to'langan deb belgilangan.", None
    summa = float(summa or t[2])
    hm = hamyon_qatori(hid, hamyon_id) if hamyon_id else None
    hm = hm or (hamyon_qatori(hid, t[6]) if t[6] else None) or hamyon_top(hid, valyuta=t[3])
    tf = t[5] if t[5] and toifa_qatori(hid, t[5]) else toifa_taxmin(hid, t[1])[0]
    aid = amal_yoz(hid, "xarajat", summa, t[3], tf, hm[0] if hm else None, t[1], manba="tolov", tolov_id=tid)
    DB.execute("INSERT OR REPLACE INTO tolov_holati (tolov_id, oy, holat, amal_id) VALUES (?,?,'tolandi',?)",
               (tid, oy, aid))
    qolgan_matn = ""
    if t[7] is not None:
        qolgan = max(0, t[7] - 1)
        DB.execute("UPDATE tolovlar SET qolgan=?, faol=? WHERE id=?", (qolgan, 1 if qolgan > 0 else 0, tid))
        qolgan_matn = f"\nQolgan to'lovlar: {qolgan} ta." if qolgan else "\n🎉 Bu oxirgi to'lov edi — tabriklayman, qarz yopildi!"
    DB.commit()
    return (f"✅ «{t[1]}» to'landi: {pul(summa, t[3])}" + (f" ({hm[1]})" if hm else "") + qolgan_matn,
            limit_tekshir(hid, tf, bugun()))


def tolovlar_matni(hid):
    r = tolovlar(hid)
    if not r:
        return ("Majburiy to'lovlar yo'q.\n\nQo'shish uchun oddiy yozing, masalan:\n"
                "• Har oyning 10-sanasida internetga 120 ming to'layman\n"
                "• Kredit 1.2 mln, har oy 5-sanada, 8 oy qoldi")
    oy = joriy_oy()
    q = ["📅 Majburiy to'lovlar:", ""]
    jami = 0
    for tid, nomi, summa, val, kun, _, _, qolgan, _ in r:
        h = tolov_holati_ol(tid, oy)
        belgi = "✅" if h == "tolandi" else ("⏭" if h == "otkazildi" else "⏳")
        q.append(f"{belgi} {kun}-sana — {nomi}: {pul(summa, val)}" + (f" ({qolgan} ta qoldi)" if qolgan else ""))
        jami += somga(summa, val) or 0
    q += ["", f"Oyiga jami: {pul(jami)}", "✅ shu oy to'langan  ⏳ kutilmoqda  ⏭ o'tkazib yuborilgan"]
    return "\n".join(q)


# ───────────────────────── Hisobotlar ─────────────────────────

def hisob(hid, dan, gacha, toifa=None, qidiruv=None):
    shart, p = "hisob_id=? AND sana BETWEEN ? AND ? AND turi IN ('xarajat','kirim')", [hid, dan, gacha]
    if toifa:
        t = toifa_top(hid, toifa, "xarajat") or toifa_top(hid, toifa, "kirim")
        if t:
            shart += " AND toifa_id=?"
            p.append(t[0])
    if qidiruv:
        shart += " AND lower(izoh) LIKE ?"
        p.append(f"%{kalit_yasa(qidiruv)}%")
    jami = {"xarajat": 0, "kirim": 0}
    for turi, s in DB.execute(f"SELECT turi, COALESCE(SUM(summa_som),0) FROM amallar WHERE {shart} GROUP BY turi", p):
        jami[turi] = int(s)
    toifa_boyicha = []
    for tid, turi, s, n in DB.execute(f"SELECT toifa_id, turi, SUM(summa_som), COUNT(*) FROM amallar WHERE {shart} "
                                      "GROUP BY toifa_id, turi ORDER BY SUM(summa_som) DESC", p):
        t = toifa_qatori(hid, tid)
        x = {"toifa": toifa_nomi(t), "turi": turi, "summa": int(s or 0), "soni": n}
        if turi == "xarajat" and jami["xarajat"]:
            x["ulush_foiz"] = round((s or 0) * 100 / jami["xarajat"])
        toifa_boyicha.append(x)
    eng_katta = [dict(sana=r[0], summa=pul(r[1], r[2]), izoh=r[3], toifa=toifa_nomi(toifa_qatori(hid, r[4])))
                 for r in DB.execute(f"SELECT sana, summa, valyuta, izoh, toifa_id FROM amallar WHERE {shart} "
                                     "AND turi='xarajat' ORDER BY summa_som DESC LIMIT 5", p)]
    kunlar = (date.fromisoformat(gacha) - date.fromisoformat(dan)).days + 1
    natija = {"davr": f"{dan} — {gacha}", "kirim": jami["kirim"], "xarajat": jami["xarajat"],
              "farq": jami["kirim"] - jami["xarajat"], "kunlik_ortacha_xarajat": jami["xarajat"] // max(kunlar, 1),
              "toifalar_boyicha": toifa_boyicha, "eng_katta_xarajatlar": eng_katta}
    if DB.execute(f"SELECT 1 FROM amallar WHERE {shart} AND summa_som IS NULL LIMIT 1", p).fetchone():
        natija["eslatma"] = "Ba'zi valyutadagi yozuvlar kurs noma'lumligi sababli hisobga kirmadi."
    return natija


def limitlar_holati(hid):
    oy = joriy_oy()
    r = []
    for tid, nomi, turi, belgi, limit in toifalar(hid, "xarajat"):
        sarf = oylik_sarf(hid, tid, oy)
        if limit or sarf:
            r.append({"toifa": f"{belgi or ''} {nomi}".strip(), "sarflandi": sarf, "limit": limit,
                      "qoldi": (limit - sarf) if limit else None,
                      "foiz": (sarf * 100 // limit) if limit else None})
    return r


def limitlar_matni(hid):
    r = [x for x in limitlar_holati(hid) if x["limit"]]
    if not r:
        return ("Hali limit qo'yilmagan.\n\nMasalan, shunday yozing:\n• Kafega oyiga 500 ming limit qo'y\n"
                "• Kiyimga oyiga 1 mln dan oshmasin")
    q = [f"🎯 Limitlar ({joriy_oy()}):", ""]
    for x in r:
        f = x["foiz"]
        belgi = "🔴" if f >= 100 else ("🟡" if f >= 80 else "🟢")
        q.append(f"{belgi} {x['toifa']}: {pul(x['sarflandi'])} / {pul(x['limit'])} ({f}%)")
    return "\n".join(q)


def hisobot_matni(hid, dan, gacha, sarlavha):
    h = hisob(hid, dan, gacha)
    q = [sarlavha, ""]
    if h["kirim"]:
        q.append(f"💰 Kirim: {pul(h['kirim'])}")
    q.append(f"💸 Xarajat: {pul(h['xarajat'])}")
    if h["kirim"]:
        q.append(f"{'➕' if h['farq'] >= 0 else '➖'} Farq: {pul(h['farq'])}")
    xr = [x for x in h["toifalar_boyicha"] if x["turi"] == "xarajat"]
    if xr:
        q += ["", "Xarajatlar toifalar bo'yicha:"]
        q += [f"• {x['toifa']}: {pul(x['summa'])} ({x.get('ulush_foiz', 0)}%)" for x in xr[:10]]
    if dan != gacha and h["xarajat"]:
        q.append(f"\nKuniga o'rtacha: {pul(h['kunlik_ortacha_xarajat'])}")
    if h.get("eslatma"):
        q.append("\n⚠️ " + h["eslatma"])
    return "\n".join(q)


def hamyonlar_matni(hid):
    h = hamyonlar_holati(hid)
    q = ["👛 Hamyonlar:", ""]
    for x in h["hamyonlar"]:
        qator = f"• {x['hamyon']}: {pul(x['qoldiq'], x['valyuta'])}"
        if x["valyuta"] != "UZS" and x["somda"] is not None:
            qator += f" (≈ {pul(x['somda'])})"
        q.append(qator + (" ⭐" if x["asosiy"] else ""))
    q += ["", f"Jami: ≈ {pul(h['jami_somda'])}", "",
          "Qoldiqni to'g'rilash: «Kartamda 3 mln bor»\nYangi hamyon: «Humo kartasi qo'sh» yoki «Dollar hamyon qo'sh»"]
    return "\n".join(q)


def haftalik_tahlil(hid):
    """Shu hafta (dushanba-yakshanba) va o'tgan haftani toifalar bo'yicha solishtiradi."""
    h = hozir().date()
    boshi = h - timedelta(days=h.weekday())
    otgan_boshi = boshi - timedelta(days=7)
    bu = hisob(hid, boshi.isoformat(), h.isoformat())
    otgan = hisob(hid, otgan_boshi.isoformat(), (boshi - timedelta(days=1)).isoformat())
    if not bu["xarajat"]:
        return None
    q = [f"📈 Haftalik tahlil ({boshi.isoformat()} — {h.isoformat()})", "",
         f"Bu hafta: {pul(bu['xarajat'])}"]
    if otgan["xarajat"]:
        f = (bu["xarajat"] - otgan["xarajat"]) * 100 // otgan["xarajat"]
        q.append(f"O'tgan hafta: {pul(otgan['xarajat'])} ({'+' if f >= 0 else ''}{f}%)")
        eski = {x["toifa"]: x["summa"] for x in otgan["toifalar_boyicha"] if x["turi"] == "xarajat"}
        osish = sorted(((x["summa"] - eski.get(x["toifa"], 0), x["toifa"], x["summa"])
                        for x in bu["toifalar_boyicha"] if x["turi"] == "xarajat"), reverse=True)
        if osish and osish[0][0] > 0:
            farq, nom, s = osish[0]
            q.append(f"\nEng ko'p o'sgan: {nom} — {pul(s)} (+{pul(farq)})")
    xr = [x for x in bu["toifalar_boyicha"] if x["turi"] == "xarajat"][:3]
    if xr:
        q.append("Eng katta toifalar: " + ", ".join(f"{x['toifa']} {x.get('ulush_foiz', 0)}%" for x in xr))
    return "\n".join(q)


# ───────────────────────── Excel ─────────────────────────

def _ustun_harfi(n):
    s = ""
    while n:
        n, q = divmod(n - 1, 26)
        s = chr(65 + q) + s
    return s


def _varaq_xml(qatorlar, kengliklar):
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
         '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
         '</sheetView></sheetViews><cols>']
    for i, w in enumerate(kengliklar, 1):
        x.append(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>')
    x.append("</cols><sheetData>")
    for r, qator in enumerate(qatorlar, 1):
        x.append(f'<row r="{r}">')
        for c, v in enumerate(qator, 1):
            ref = f"{_ustun_harfi(c)}{r}"
            uslub = ' s="1"' if r == 1 else (' s="2"' if isinstance(v, (int, float)) and not isinstance(v, bool) else "")
            if v is None or v == "":
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                x.append(f'<c r="{ref}"{uslub}><v>{v}</v></c>')
            else:
                x.append(f'<c r="{ref}" t="inlineStr"{uslub}><is><t xml:space="preserve">{escape(str(v))}</t></is></c>')
        x.append("</row>")
    x.append("</sheetData></worksheet>")
    return "".join(x)


def xlsx_yasa(varaqlar):
    """varaqlar: [(nomi, qatorlar, kengliklar), ...] -> xlsx fayl baytlari"""
    b = BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(1, len(varaqlar) + 1))
                   + "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{escape(n[:31])}" sheetId="{i}" r:id="rId{i}"/>'
                             for i, (n, _, _) in enumerate(varaqlar, 1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                             for i in range(1, len(varaqlar) + 1))
                   + f'<Relationship Id="rId{len(varaqlar) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   "</Relationships>")
        z.writestr("xl/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.##"/></numFmts>'
                   '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>'
                   '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
                   '<fill><patternFill patternType="solid"><fgColor rgb="FF2F5D50"/><bgColor indexed="64"/></patternFill></fill></fills>'
                   '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                   '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                   '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                   '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
                   '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                   '</styleSheet>')
        for i, (_, qatorlar, kengliklar) in enumerate(varaqlar, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _varaq_xml(qatorlar, kengliklar))
    return b.getvalue()



def excel_hisobot(hid, dan, gacha):
    h = hisob(hid, dan, gacha)
    umumiy = [["Ko'rsatkich", "Qiymat (so'm)"], ["Davr", f"{dan} — {gacha}"], ["Kirim", h["kirim"]],
              ["Xarajat", h["xarajat"]], ["Farq", h["farq"]], ["Kuniga o'rtacha xarajat", h["kunlik_ortacha_xarajat"]],
              [], ["Toifa", "Summa (so'm)", "Turi", "Ulush, %"]]
    for x in h["toifalar_boyicha"]:
        umumiy.append([x["toifa"], x["summa"], "Kirim" if x["turi"] == "kirim" else "Xarajat", x.get("ulush_foiz", "")])
    hm = {r[0]: r[1] for r in DB.execute("SELECT id, nomi FROM hamyonlar WHERE hisob_id=?", (hid,))}
    tf = {r[0]: toifa_nomi(r) for r in DB.execute("SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar "
                                                    "WHERE hisob_id=?", (hid,))}
    amallar = [["Sana", "Vaqt", "Turi", "Summa", "Valyuta", "So'mda", "Toifa", "Hamyon", "Izoh"]]
    nomlar = {"xarajat": "Xarajat", "kirim": "Kirim", "otkazma": "O'tkazma"}
    for r in DB.execute("SELECT sana, vaqt, turi, summa, valyuta, summa_som, toifa_id, hamyon_id, hamyon2_id, izoh "
                        "FROM amallar WHERE hisob_id=? AND sana BETWEEN ? AND ? ORDER BY sana, id", (hid, dan, gacha)):
        hamyon = hm.get(r[7], "") + (f" → {hm.get(r[8], '')}" if r[2] == "otkazma" else "")
        amallar.append([r[0], r[1], nomlar.get(r[2], r[2]), r[3], r[4], r[5] if r[2] != "otkazma" else "",
                        tf.get(r[6], ""), hamyon, r[9] or ""])
    qarz = [["Sana", "Kim", "Harakat", "Summa", "Valyuta", "Muddat", "Izoh"]]
    hr = {"berdim": "Qarz berdim", "qaytardi": "Qaytarib berdi", "oldim": "Qarz oldim", "qaytardim": "Qaytardim"}
    for r in DB.execute("SELECT sana, kim, harakat, summa, valyuta, muddat, izoh FROM qarzlar WHERE hisob_id=? "
                        "AND sana BETWEEN ? AND ? ORDER BY sana, id", (hid, dan, gacha)):
        qarz.append([r[0], r[1], hr.get(r[2], r[2]), abs(r[3]), r[4], r[5] or "", r[6] or ""])
    qoldiq = [["Kim", "Holat", "Summa", "Valyuta", "Muddat"]]
    for x in qarz_qoldiqlari(hid):
        qoldiq.append([x["kim"], "Menga qarzdor" if x["qoldiq"] > 0 else "Men qarzdorman", abs(x["qoldiq"]),
                       x["valyuta"], x["muddat"] or ""])
    hamyon = [["Hamyon", "Valyuta", "Qoldiq", "So'mda"]]
    for x in hamyonlar_holati(hid)["hamyonlar"]:
        hamyon.append([x["hamyon"], x["valyuta"], x["qoldiq"], x["somda"] if x["somda"] is not None else ""])
    return xlsx_yasa([
        ("Hisobot", umumiy, [30, 18, 12, 10]),
        ("Amallar", amallar, [12, 8, 12, 14, 9, 14, 24, 20, 34]),
        ("Qarzlar", qarz, [12, 22, 16, 14, 9, 12, 30]),
        ("Qarz qoldiqlari", qoldiq, [22, 18, 14, 9, 12]),
        ("Hamyonlar", hamyon, [22, 10, 16, 16]),
    ])


# ───────────────────────── AI'siz tez tanib olish ─────────────────────────
# "taksi 25000", "tushlikka 40 ming", "non 5k" kabi oddiy xabarlar Claude'ga yuborilmaydi:
# tez, bepul va foydalanuvchi uchun bir zumda.

KALIT_SOZLAR = {
    "Kafe va tushlik": ["tushlik", "nonushta", "kechki ovqat", "kafe", "kafeda", "restoran", "ovqat", "lavash",
                        "shashlik", "choyxona", "burger", "pizza", "pitsa", "kofe", "coffee", "evos", "kfc", "somsa",
                        "кафе", "обед", "ужин", "завтрак", "ресторан", "кофе"],
    "Oziq-ovqat": ["non", "sut", "go'sht", "gosht", "bozor", "korzinka", "makro", "havas", "meva", "sabzavot",
                   "oziq", "produkt", "tuxum", "guruch", "shakar", "yog'", "kartoshka", "хлеб", "молоко", "продукт",
                   "рынок", "базар", "мясо", "овощ", "фрукт"],
    "Transport": ["taksi", "taxi", "metro", "avtobus", "marshrutka", "yo'lkira", "yo'l kira", "такси", "метро",
                  "автобус", "проезд"],
    "Avtomobil": ["benzin", "metan", "propan", "zapravka", "moyka", "avtoyuvish", "shina", "parkovka", "бензин",
                  "мойка", "заправка", "парковка"],
    "Uy va kommunal": ["svet", "elektr", "gaz", "suv", "kommunal", "ijara", "kvartira", "musor", "свет", "газ",
                       "вода", "аренда", "коммунал", "квартир"],
    "Aloqa va internet": ["internet", "mobil", "ucell", "beeline", "uzmobile", "mobiuz", "paynet", "интернет",
                          "связь"],
    "Kiyim": ["kiyim", "krossovka", "oyoq kiyim", "ko'ylak", "shim", "kurtka", "palto", "одежда", "обувь",
              "кроссовк", "куртк"],
    "Sog'liq": ["dori", "apteka", "dorixona", "shifokor", "vrach", "klinika", "analiz", "stomatolog", "аптека",
                "лекарств", "врач", "анализ"],
    "Ta'lim": ["kurs", "kitob", "kontrakt", "repetitor", "курс", "книг", "репетитор"],
    "Ko'ngilochar": ["kino", "konsert", "playstation", "netflix", "кино", "концерт"],
    "Sovg'alar": ["sovg'a", "gul", "подарок", "цвет"],
    "Bolalar": ["bog'cha", "pampers", "o'yinchoq", "detsad", "памперс", "игрушк", "садик"],
}

# Bu so'zlar bo'lsa — xabar oddiy xarajat emas (kirim, qarz, boshqa hamyon, valyuta...), Claude'ga beriladi
TOXTA_SOZLAR = ["qarz", "qaytar", "maosh", "oylik", "ish haqi", "avans", "tushdi", "keldi", "kirim", "daromad",
                "berdim", "berdi", "$", "dollar", "usd", "euro", "evro", "€", "rubl", "karta", "kartadan", "humo",
                "uzcard", "visa", "click", "payme", "kecha", "o'tgan", "oldingi", "limit", "har oy", "har kuni",
                "?", "qancha", "nechpul", "долг", "вернул", "зарплат", "карт", "вчера", "лимит", "доллар", "сколько"]

SUMMA_RE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(mln|million|миллион\w*|млн|ming|минг|тыс\w*|k|к|so'm|som|sum|сум)?"
                      r"(?![\w])", re.IGNORECASE)


def _normalla(matn):
    m = kalit_yasa(matn)
    m = re.sub(r"(?<=\d)[  ](?=\d{3}(?!\d))", "", m)  # "25 000" -> "25000"
    return m


def summa_oqi(matn):
    """Matndagi summalar ro'yxati: [(summa, birlik_bormi, (boshi, oxiri))]"""
    natija = []
    for m in SUMMA_RE.finditer(matn):
        n = float(m.group(1).replace(",", "."))
        b = (m.group(2) or "").lower()
        if b in ("mln", "million", "млн") or b.startswith("миллион"):
            n *= 1_000_000
        elif b in ("ming", "минг", "k", "к") or b.startswith("тыс"):
            n *= 1000
        natija.append((int(round(n)), bool(b), m.span()))
    return natija


def tez_ajrat(hid, matn):
    """Oddiy bitta xarajat bo'lsa: {'summa', 'toifa_id', 'izoh', 'soz'}; aks holda None."""
    if not matn or matn.startswith("/") or len(matn) > 60:
        return None
    m = _normalla(matn)
    if any(s in m for s in TOXTA_SOZLAR):
        return None
    summalar = summa_oqi(m)
    if len(summalar) != 1:
        return None
    summa, birlik, (b, o) = summalar[0]
    if summa < 500 and not birlik:  # "taksi 25" — minglikmi? Claude so'rab oladi
        return None
    qolgan = (m[:b] + " " + m[o:]).strip(" ,.-:")
    sozlar = re.findall(r"[a-zа-яёўқғҳ']+", qolgan)
    if not sozlar or len(sozlar) > 5:
        return None
    # 1) Foydalanuvchi o'rgatgan so'zlar
    qolgan = " ".join(qolgan.split())
    for s in sozlar:
        # "taksi" o'rgatilgan bo'lsa, "taksiga", "taksida" ham mos keladi
        r = DB.execute("SELECT toifa_id FROM sozlar WHERE hisob_id=? AND ? LIKE soz || '%' "
                       "AND length(?) - length(soz) <= 4 ORDER BY length(soz) DESC LIMIT 1", (hid, s, s)).fetchone()
        if r and toifa_qatori(hid, r[0]):
            return {"summa": summa, "toifa_id": r[0], "izoh": qolgan, "soz": s}
    # 2) Standart lug'at: uzunroq kalit so'zlar avval tekshiriladi
    topildi = set()
    jumla = " ".join(sozlar)
    for toifa, kalitlar in KALIT_SOZLAR.items():
        for k in sorted(kalitlar, key=len, reverse=True):
            if " " in k:
                if k in jumla:
                    topildi.add(toifa)
            elif any(s.startswith(k) and (len(k) >= 4 or len(s) - len(k) <= 3) for s in sozlar):
                topildi.add(toifa)
    if "Kafe va tushlik" in topildi and "Oziq-ovqat" in topildi:
        topildi.discard("Oziq-ovqat")  # "kechki ovqatga non" — kafe ehtimoli yuqori emas, lekin bitta tanlaymiz
    if len(topildi) != 1:
        return None
    t = toifa_top(hid, topildi.pop(), "xarajat")
    if not t:
        return None
    return {"summa": summa, "toifa_id": t[0], "izoh": qolgan, "soz": sozlar[0]}


def toifa_taxmin(hid, nom):
    """To'lov nomidan toifani taxmin qiladi: 'Internet' -> Aloqa, 'Kredit' -> Kredit, aks holda Boshqa."""
    k = kalit_yasa(nom or "")
    if any(s in k for s in ("kredit", "nasiya", "bo'lib", "ipoteka", "alif", "uzum", "rassrochka", "кредит", "рассроч")):
        return toifa_top(hid, "Kredit va bo'lib to'lash", "xarajat") or boshqa_toifa(hid, "xarajat")
    sozlar = re.findall(r"[a-zа-яёўқғҳ']+", k)
    for toifa, kalitlar in KALIT_SOZLAR.items():
        if any(s.startswith(x) for s in sozlar for x in kalitlar if " " not in x):
            t = toifa_top(hid, toifa, "xarajat")
            if t:
                return t
    return boshqa_toifa(hid, "xarajat")


def soz_orgat(hid, soz, toifa_id):
    soz = kalit_yasa(soz or "")
    soz = re.sub(r"[^a-zа-яёўқғҳ']", "", soz)
    if len(soz) < 3:
        return
    # qo'shimchalarni olib tashlaymiz: "taksiga" -> "taksi"
    for q in ("larga", "lariga", "ga", "ka", "qa", "ni", "dan", "lar", "ning"):
        if soz.endswith(q) and len(soz) - len(q) >= 3:
            soz = soz[:-len(q)]
            break
    DB.execute("INSERT INTO sozlar (hisob_id, soz, toifa_id) VALUES (?,?,?) "
               "ON CONFLICT(hisob_id, soz) DO UPDATE SET toifa_id=excluded.toifa_id", (hid, soz, toifa_id))
    DB.commit()


def yozuv_tugmalari(aid):
    return [[{"text": "🏷 Toifa", "callback_data": f"t:{aid}"}, {"text": "👛 Hamyon", "callback_data": f"h:{aid}"},
             {"text": "↩️ Bekor", "callback_data": f"x:{aid}"}]]


def yozuv_matni(hid, aid, ogoh=None):
    a = amal_qatori(hid, aid)
    if not a:
        return "Yozuv topilmadi."
    hm = hamyon_qatori(hid, a[6]) if a[6] else None
    belgi = "💸" if a[2] == "xarajat" else "💰"
    q = [f"✅ {toifa_nomi(toifa_qatori(hid, a[5]))}: {pul(a[3], a[4])}" + (f" ({hm[1]})" if hm else "")]
    if a[7]:
        q.append(f"📝 {a[7]}")
    if a[2] == "xarajat" and a[1] == bugun():
        q.append(f"{belgi} Bugun jami: {pul(bugungi_xarajat(hid))}")
    if ogoh:
        q.append("\n" + ogoh)
    return "\n".join(q)


# ───────────────────────── Claude uchun vositalar ─────────────────────────

_VAL = {"type": "string", "enum": ["UZS", "USD", "EUR", "RUB"], "description": "Aytilmasa UZS (so'm)"}

VOSITALAR = [
    {
        "name": "amal_qosh",
        "description": "Xarajat yoki kirimni yozadi. Har bir alohida summa uchun alohida chaqiring.",
        "input_schema": {"type": "object", "properties": {
            "turi": {"type": "string", "enum": ["xarajat", "kirim"]},
            "summa": {"type": "number", "description": "Musbat son. '2 mln' = 2000000"},
            "valyuta": _VAL,
            "toifa": {"type": "string", "description": "Ro'yxatdagi toifa nomi aynan. Mos kelmasa 'Boshqa' / 'Boshqa kirim'."},
            "hamyon": {"type": "string", "description": "Hamyon nomi. Aytilmasa bo'sh qoldiring (asosiy hamyon)."},
            "izoh": {"type": "string", "description": "Qisqa izoh: 'taksi', 'Korzinka', 'noyabr maoshi'"},
            "kalit_soz": {"type": "string", "description": "Xaridning asosiy bitta so'zi (taksi, non, dori) — keyingi safar bot o'zi taniydi"},
            "sana": {"type": "string", "description": "YYYY-MM-DD. Ko'rsatilmasa bugun."},
        }, "required": ["turi", "summa"]},
    },
    {
        "name": "otkazma",
        "description": "Hamyonlar orasida pul o'tkazish: kartadan naqd yechish, kartaga pul solish, dollar almashtirish.",
        "input_schema": {"type": "object", "properties": {
            "qayerdan": {"type": "string", "description": "Hamyon nomi"},
            "qayerga": {"type": "string", "description": "Hamyon nomi"},
            "summa": {"type": "number", "description": "'qayerdan' hamyon valyutasida"},
            "olingan_summa": {"type": "number", "description": "Valyuta almashtirilganda 'qayerga' hamyonga tushgan summa. Bir xil valyutada kerak emas."},
            "izoh": {"type": "string"},
            "sana": {"type": "string"},
        }, "required": ["qayerdan", "qayerga", "summa"]},
    },
    {
        "name": "qarz_yoz",
        "description": ("Qarz harakatini yozadi. berdim = men qarz berdim; qaytardi = u menga qarzini qaytardi; "
                        "oldim = men qarz oldim; qaytardim = men qarzimni qaytardim. Bu xarajat yoki kirim EMAS."),
        "input_schema": {"type": "object", "properties": {
            "kim": {"type": "string", "description": "Odamning ismi: 'Akmal', 'Dilnoza opa'"},
            "harakat": {"type": "string", "enum": ["berdim", "qaytardi", "oldim", "qaytardim"]},
            "summa": {"type": "number"},
            "valyuta": _VAL,
            "muddat": {"type": "string", "description": "Qaytarish muddati YYYY-MM-DD (aytilgan bo'lsa)"},
            "hamyon": {"type": "string", "description": "Pul qaysi hamyondan chiqdi/kirdi. Aytilmasa bo'sh."},
            "izoh": {"type": "string"},
            "sana": {"type": "string"},
        }, "required": ["kim", "harakat", "summa"]},
    },
    {
        "name": "qarzlar_royxati",
        "description": "Kim kimga qancha qarzdor ekanini qaytaradi (qoldiq +: u menga qarzdor, -: men qarzdorman).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "hamyon_sozla",
        "description": ("Hamyon qo'shadi yoki sozlaydi: yangi hamyon (Humo, Uzcard, Dollar...), hozirgi qoldiqni to'g'rilash "
                        "('kartamda 3 mln bor'), asosiy qilish, nomini o'zgartirish yoki o'chirish."),
        "input_schema": {"type": "object", "properties": {
            "nomi": {"type": "string"},
            "yangi": {"type": "boolean", "description": "Yangi hamyon yaratish uchun true"},
            "valyuta": _VAL,
            "hozirgi_qoldiq": {"type": "number", "description": "Hamyonda hozir aynan qancha pul borligi"},
            "asosiy": {"type": "boolean", "description": "Hamyon aytilmagan yozuvlar shu hamyonga tushadi"},
            "yangi_nomi": {"type": "string"},
            "ochir": {"type": "boolean"},
        }, "required": ["nomi"]},
    },
    {
        "name": "hamyonlar_holati",
        "description": "Barcha hamyonlar qoldig'i va jami pul (so'mda).",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "toifa_sozla",
        "description": "Toifaga oylik limit qo'yadi yoki olib tashlaydi (limit=0), yangi toifa qo'shadi, nomini o'zgartiradi yoki o'chiradi.",
        "input_schema": {"type": "object", "properties": {
            "nomi": {"type": "string"},
            "turi": {"type": "string", "enum": ["xarajat", "kirim"], "description": "Standart: xarajat"},
            "oylik_limit": {"type": "integer", "description": "So'mda. 0 = limitni olib tashlash"},
            "yangi": {"type": "boolean"},
            "belgi": {"type": "string", "description": "Bitta emoji (yangi toifa uchun)"},
            "yangi_nomi": {"type": "string"},
            "ochir": {"type": "boolean"},
        }, "required": ["nomi"]},
    },
    {
        "name": "limitlar_holati",
        "description": "Shu oy har bir xarajat toifasida qancha sarflangani va limitlar.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "tolov_sozla",
        "description": ("Har oy takrorlanadigan majburiy to'lovni qo'shadi, o'zgartiradi yoki o'chiradi: kredit, bo'lib to'lash "
                        "(Uzum Nasiya, Alif), ijara, kommunal, internet, obunalar. Bot to'lov kunidan oldin eslatadi."),
        "input_schema": {"type": "object", "properties": {
            "amal": {"type": "string", "enum": ["qosh", "ozgartir", "ochir"]},
            "nomi": {"type": "string"},
            "summa": {"type": "number"},
            "valyuta": _VAL,
            "kun": {"type": "integer", "description": "Oyning qaysi sanasida (1-31)"},
            "qolgan": {"type": "integer", "description": "Necha marta to'lov qoldi (kredit). Muddatsiz bo'lsa bermang."},
            "toifa": {"type": "string"},
            "hamyon": {"type": "string"},
        }, "required": ["amal", "nomi"]},
    },
    {
        "name": "tolov_tolandi",
        "description": "Ro'yxatdagi majburiy to'lov shu oy to'langanini belgilaydi va xarajat sifatida yozadi (amal_qosh o'rniga).",
        "input_schema": {"type": "object", "properties": {
            "nomi": {"type": "string"},
            "summa": {"type": "number", "description": "Odatdagidan farq qilsa"},
            "hamyon": {"type": "string"},
        }, "required": ["nomi"]},
    },
    {
        "name": "tolovlar_royxati",
        "description": "Majburiy to'lovlar ro'yxati va shu oy qaysilari to'langani.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "hisobot",
        "description": ("Davr uchun kirim, xarajat, toifalar bo'yicha taqsimot va eng katta xarajatlar. "
                        "toifa yoki qidiruv (izohdagi so'z, masalan 'taksi') bilan torayishi mumkin."),
        "input_schema": {"type": "object", "properties": {
            "dan": {"type": "string", "description": "YYYY-MM-DD"},
            "gacha": {"type": "string", "description": "YYYY-MM-DD"},
            "toifa": {"type": "string"},
            "qidiruv": {"type": "string"},
        }, "required": ["dan", "gacha"]},
    },
    {
        "name": "excel_yubor",
        "description": "Davr uchun Excel (.xlsx) hisobot faylini Telegram orqali yuboradi.",
        "input_schema": {"type": "object", "properties": {
            "dan": {"type": "string"}, "gacha": {"type": "string"}}, "required": ["dan", "gacha"]},
    },
    {
        "name": "oxirgi_yozuvlar",
        "description": "Oxirgi yozuvlarni ID bilan qaytaradi (xatoni topish, o'chirish yoki tuzatish uchun).",
        "input_schema": {"type": "object", "properties": {"soni": {"type": "integer", "description": "Standart 10"}}},
    },
    {
        "name": "yozuvni_ochir",
        "description": "Xato yozuvni o'chiradi. ID ni avval oxirgi_yozuvlar orqali aniqlang. Tuzatish uchun: o'chirib, qayta yozing.",
        "input_schema": {"type": "object", "properties": {
            "jadval": {"type": "string", "enum": ["amal", "qarz"]},
            "id": {"type": "integer"},
        }, "required": ["jadval", "id"]},
        "cache_control": {"type": "ephemeral"},
    },
]


def _sum(k, nom="summa"):
    try:
        v = float(k.get(nom) or 0)
    except (TypeError, ValueError):
        raise ValueError(f"{nom} son bo'lishi kerak")
    if v <= 0:
        raise ValueError(f"{nom} musbat bo'lishi kerak")
    return v


def _val(k):
    v = str(k.get("valyuta") or "UZS").upper()
    return v if v in VALYUTALAR else "UZS"


def _hamyon_tanla(hid, nom, valyuta, aralash=False):
    """Hamyonni tanlaydi. Xato bo'lsa ValueError (Claude foydalanuvchiga tushuntiradi).
    aralash=True: valyutasi boshqa hamyon ham bo'laveradi (summa kurs bo'yicha aylantiriladi)."""
    if nom:
        h = hamyon_top(hid, nom)
        if not h:
            raise ValueError(f"'{nom}' hamyoni topilmadi. Bor hamyonlar: " + ", ".join(x[1] for x in hamyonlar(hid)))
        if h[2] != valyuta and not aralash:
            raise ValueError(f"'{h[1]}' hamyoni {h[2]} da, summa esa {valyuta} da. Valyutani yoki hamyonni aniqlang.")
        return h
    h = hamyon_top(hid, valyuta=valyuta)
    if not h and aralash:
        return hamyon_top(hid, valyuta="UZS")
    if not h and valyuta != "UZS":
        raise ValueError(f"{valyuta} dagi hamyon yo'q. Foydalanuvchidan so'rang: '{valyuta} hamyon' yaratilsinmi?")
    return h


def _aylantir(summa, dan, ga):
    """Kurs bo'yicha boshqa valyutaga aylantiradi."""
    kd, kg = kurs(dan), kurs(ga)
    if not kd or not kg:
        raise ValueError("valyuta kursi noma'lum — summani hamyon valyutasida so'rang")
    s = summa * kd / kg
    return round(s) if ga == "UZS" else round(s, 2)


def vositani_bajar(hid, nomi, k, navbat):
    if nomi == "amal_qosh":
        turi = k.get("turi")
        if turi not in ("xarajat", "kirim"):
            return {"xato": "turi xarajat yoki kirim bo'lishi kerak"}
        summa, val = _sum(k), _val(k)
        hm = _hamyon_tanla(hid, k.get("hamyon"), val, aralash=True)
        t = toifa_top(hid, k.get("toifa"), turi) or boshqa_toifa(hid, turi)
        sana = sana_tekshir(k.get("sana"))
        izoh, eslatma = k.get("izoh", ""), None
        if hm and hm[2] != val:  # masalan, so'mli kartadan 20$ to'lov
            asl = pul(summa, val)
            summa, val = _aylantir(summa, val, hm[2]), hm[2]
            izoh = f"{izoh} ({asl})".strip()
            eslatma = f"{asl} kurs bo'yicha {pul(summa, val)} qilib '{hm[1]}' hamyonidan yozildi"
        aid = amal_yoz(hid, turi, summa, val, t[0], hm[0] if hm else None, izoh, sana, "ai")
        if k.get("kalit_soz") and turi == "xarajat":
            soz_orgat(hid, k["kalit_soz"], t[0])
        natija = {"ok": True, "id": aid, "turi": turi, "summa": pul(summa, val), "toifa": toifa_nomi(t),
                  "hamyon": hm[1] if hm else None, "sana": sana}
        if eslatma:
            natija["eslatma"] = eslatma
        if turi == "xarajat":
            natija["bugungi_jami_xarajat"] = pul(bugungi_xarajat(hid))
            ogoh = limit_tekshir(hid, t[0], sana)
            if ogoh:
                natija["ogohlantirish"] = ogoh
        return natija

    if nomi == "otkazma":
        a, b = hamyon_top(hid, k.get("qayerdan")), hamyon_top(hid, k.get("qayerga"))
        if not a or not b:
            return {"xato": "hamyon topilmadi", "bor_hamyonlar": [x[1] for x in hamyonlar(hid)]}
        if a[0] == b[0]:
            return {"xato": "ikkala hamyon bir xil"}
        summa = _sum(k)
        if a[2] == b[2]:
            summa2 = summa
        elif k.get("olingan_summa"):
            summa2 = _sum(k, "olingan_summa")
        else:
            ka, kb = kurs(a[2]), kurs(b[2])
            if not ka or not kb:
                return {"xato": "kurs noma'lum — qancha olinganini so'rang (olingan_summa)"}
            summa2 = round(summa * ka / kb, 2)
        aid = amal_yoz(hid, "otkazma", summa, a[2], None, a[0], k.get("izoh", ""), k.get("sana"), "ai",
                       hamyon2_id=b[0], summa2=summa2)
        return {"ok": True, "id": aid, "qayerdan": f"{a[1]}: -{pul(summa, a[2])}", "qayerga": f"{b[1]}: +{pul(summa2, b[2])}",
                "qoldiqlar": {a[1]: pul(hamyon_qoldigi(hid, a[0]), a[2]), b[1]: pul(hamyon_qoldigi(hid, b[0]), b[2])}}

    if nomi == "qarz_yoz":
        kim = " ".join(str(k.get("kim", "")).split())
        harakat = k.get("harakat")
        if not kim:
            return {"xato": "ism kerak"}
        if harakat not in QARZ_BELGI:
            return {"xato": "harakat noto'g'ri"}
        summa, val = _sum(k), _val(k)
        hm = _hamyon_tanla(hid, k.get("hamyon"), val) if (k.get("hamyon") or val == "UZS") else hamyon_top(hid, valyuta=val)
        muddat = sana_tekshir(k["muddat"]) if k.get("muddat") else None
        sana = sana_tekshir(k.get("sana"))
        cur = DB.execute("INSERT INTO qarzlar (hisob_id, kim, kalit, harakat, summa, valyuta, hamyon_id, muddat, sana, vaqt, izoh) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (hid, kim, kalit_yasa(kim), harakat, QARZ_BELGI[harakat] * summa, val, hm[0] if hm else None,
                          muddat, sana, hozir().strftime("%H:%M"), k.get("izoh", "")))
        DB.commit()
        q = DB.execute("SELECT COALESCE(SUM(summa),0) FROM qarzlar WHERE hisob_id=? AND kalit=? AND valyuta=?",
                       (hid, kalit_yasa(kim), val)).fetchone()[0]
        holat_ = ("hisob-kitob yopildi" if abs(q) < 0.001 else
                  (f"{kim} sizga {pul(q, val)} qarzdor" if q > 0 else f"Siz {kim}ga {pul(-q, val)} qarzdorsiz"))
        return {"ok": True, "id": cur.lastrowid, "hozirgi_holat": holat_, "hamyon": hm[1] if hm else None,
                "muddat": muddat}

    if nomi == "qarzlar_royxati":
        return {"qarzlar": qarz_qoldiqlari(hid)}

    if nomi == "hamyon_sozla":
        nom = " ".join(str(k.get("nomi", "")).split())
        if not nom:
            return {"xato": "hamyon nomi kerak"}
        h = hamyon_top(hid, nom)
        if k.get("yangi") or not h:
            if not k.get("yangi") and not h:
                return {"xato": "hamyon topilmadi", "bor_hamyonlar": [x[1] for x in hamyonlar(hid)],
                        "maslahat": "yangi hamyon bo'lsa yangi=true bilan chaqiring"}
            if DB.execute("SELECT 1 FROM hamyonlar WHERE hisob_id=? AND kalit=?", (hid, kalit_yasa(nom))).fetchone():
                DB.execute("UPDATE hamyonlar SET faol=1, valyuta=?, boshlangich=0 WHERE hisob_id=? AND kalit=?",
                           (_val(k), hid, kalit_yasa(nom)))
            else:
                DB.execute("INSERT INTO hamyonlar (hisob_id, nomi, kalit, valyuta) VALUES (?,?,?,?)",
                           (hid, nom, kalit_yasa(nom), _val(k)))
            DB.commit()
            h = DB.execute("SELECT id, nomi, valyuta, boshlangich, asosiy FROM hamyonlar WHERE hisob_id=? AND kalit=?",
                           (hid, kalit_yasa(nom))).fetchone()
        if k.get("ochir"):
            if h[4]:
                return {"xato": "asosiy hamyonni o'chirib bo'lmaydi — avval boshqasini asosiy qiling"}
            DB.execute("UPDATE hamyonlar SET faol=0 WHERE id=?", (h[0],))
            DB.commit()
            return {"ok": True, "ochirildi": h[1]}
        if k.get("hozirgi_qoldiq") is not None:
            hozirgi = hamyon_qoldigi(hid, h[0])
            DB.execute("UPDATE hamyonlar SET boshlangich=boshlangich+? WHERE id=?",
                       (float(k["hozirgi_qoldiq"]) - hozirgi, h[0]))
        if k.get("asosiy"):
            DB.execute("UPDATE hamyonlar SET asosiy=0 WHERE hisob_id=? AND valyuta=?", (hid, h[2]))
            DB.execute("UPDATE hamyonlar SET asosiy=1 WHERE id=?", (h[0],))
        if k.get("yangi_nomi"):
            yn = " ".join(str(k["yangi_nomi"]).split())
            DB.execute("UPDATE hamyonlar SET nomi=?, kalit=? WHERE id=?", (yn, kalit_yasa(yn), h[0]))
        DB.commit()
        h = hamyon_qatori(hid, h[0])
        return {"ok": True, "hamyon": h[1], "valyuta": h[2], "qoldiq": pul(hamyon_qoldigi(hid, h[0]), h[2]),
                "asosiy": bool(h[4])}

    if nomi == "hamyonlar_holati":
        return hamyonlar_holati(hid)

    if nomi == "toifa_sozla":
        turi = k.get("turi") if k.get("turi") in ("xarajat", "kirim") else "xarajat"
        nom = " ".join(str(k.get("nomi", "")).split())
        t = toifa_top(hid, nom, turi)
        if k.get("yangi") and not (t and kalit_yasa(t[1]) == kalit_yasa(nom)):
            DB.execute("INSERT INTO toifalar (hisob_id, nomi, kalit, turi, belgi) VALUES (?,?,?,?,?) "
                       "ON CONFLICT(hisob_id, turi, kalit) DO UPDATE SET faol=1",
                       (hid, nom, kalit_yasa(nom), turi, (k.get("belgi") or "🏷")[:4]))
            DB.commit()
            t = toifa_top(hid, nom, turi)
        if not t:
            return {"xato": "toifa topilmadi", "bor_toifalar": [x[1] for x in toifalar(hid, turi)],
                    "maslahat": "yangi toifa bo'lsa yangi=true"}
        if k.get("ochir"):
            DB.execute("UPDATE toifalar SET faol=0 WHERE id=?", (t[0],))
            DB.commit()
            return {"ok": True, "ochirildi": t[1], "izoh": "eski yozuvlar saqlanadi"}
        if k.get("oylik_limit") is not None:
            lim = int(k["oylik_limit"])
            DB.execute("UPDATE toifalar SET oylik_limit=? WHERE id=?", (lim if lim > 0 else None, t[0]))
        if k.get("yangi_nomi"):
            yn = " ".join(str(k["yangi_nomi"]).split())
            DB.execute("UPDATE toifalar SET nomi=?, kalit=? WHERE id=?", (yn, kalit_yasa(yn), t[0]))
        DB.commit()
        t = toifa_qatori(hid, t[0])
        sarf = oylik_sarf(hid, t[0])
        return {"ok": True, "toifa": toifa_nomi(t), "oylik_limit": pul(t[4]) if t[4] else None,
                "shu_oy_sarflandi": pul(sarf), "qoldi": pul(t[4] - sarf) if t[4] else None}

    if nomi == "limitlar_holati":
        return {"oy": joriy_oy(), "toifalar": limitlar_holati(hid)}

    if nomi == "tolov_sozla":
        amal = k.get("amal")
        nom = " ".join(str(k.get("nomi", "")).split())
        if amal == "qosh":
            summa, val = _sum(k), _val(k)
            kun = butun(k.get("kun"), 0)
            if not 1 <= kun <= 31:
                return {"xato": "oyning qaysi kunida to'lanishini so'rang (1-31)"}
            hm = _hamyon_tanla(hid, k.get("hamyon"), val) if k.get("hamyon") else None
            t = (toifa_top(hid, k.get("toifa"), "xarajat") if k.get("toifa") else None) or toifa_taxmin(hid, nom)
            qolgan = butun(k.get("qolgan"), 0) or None
            cur = DB.execute("INSERT INTO tolovlar (hisob_id, nomi, kalit, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, qoshilgan) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?)", (hid, nom, kalit_yasa(nom), summa, val, kun,
                                                             t[0] if t else None, hm[0] if hm else None, qolgan, bugun()))
            DB.commit()
            return {"ok": True, "id": cur.lastrowid, "tolov": nom, "summa": pul(summa, val), "kun": kun,
                    "qolgan": qolgan, "izoh": f"Har oy {kun}-sanadan bir kun oldin va o'sha kuni eslataman"}
        t = tolov_top(hid, nom)
        if not t:
            return {"xato": "to'lov topilmadi", "bor_tolovlar": [x[1] for x in tolovlar(hid)]}
        if amal == "ochir":
            DB.execute("UPDATE tolovlar SET faol=0 WHERE id=?", (t[0],))
            DB.commit()
            return {"ok": True, "ochirildi": t[1]}
        if k.get("summa"):
            DB.execute("UPDATE tolovlar SET summa=? WHERE id=?", (_sum(k), t[0]))
        if k.get("kun"):
            DB.execute("UPDATE tolovlar SET kun=? WHERE id=?", (max(1, min(31, butun(k["kun"], t[4]))), t[0]))
        if k.get("qolgan") is not None:
            DB.execute("UPDATE tolovlar SET qolgan=? WHERE id=?", (butun(k["qolgan"], 0) or None, t[0]))
        if k.get("toifa"):
            tf = toifa_top(hid, k["toifa"], "xarajat")
            if tf:
                DB.execute("UPDATE tolovlar SET toifa_id=? WHERE id=?", (tf[0], t[0]))
        if k.get("hamyon"):
            hm = _hamyon_tanla(hid, k["hamyon"], t[3])
            DB.execute("UPDATE tolovlar SET hamyon_id=? WHERE id=?", (hm[0], t[0]))
        DB.commit()
        t = tolov_top(hid, t[1])
        return {"ok": True, "tolov": t[1], "summa": pul(t[2], t[3]), "kun": t[4], "qolgan": t[7]}

    if nomi == "tolov_tolandi":
        t = tolov_top(hid, k.get("nomi"))
        if not t:
            return {"xato": "to'lov topilmadi", "bor_tolovlar": [x[1] for x in tolovlar(hid)]}
        hm = _hamyon_tanla(hid, k["hamyon"], t[3]) if k.get("hamyon") else None
        matn, ogoh = tolovni_bajar(hid, t[0], summa=k.get("summa"), hamyon_id=hm[0] if hm else None)
        natija = {"ok": "allaqachon" not in matn, "natija": matn}
        if ogoh:
            natija["ogohlantirish"] = ogoh
        return natija

    if nomi == "tolovlar_royxati":
        oy = joriy_oy()
        return {"oy": oy, "tolovlar": [dict(nomi=t[1], summa=pul(t[2], t[3]), kun=t[4], qolgan=t[7],
                                            shu_oy=tolov_holati_ol(t[0], oy) or "kutilmoqda") for t in tolovlar(hid)]}

    if nomi == "hisobot":
        dan, gacha = sana_tekshir(k.get("dan")), sana_tekshir(k.get("gacha"))
        if dan > gacha:
            dan, gacha = gacha, dan
        return hisob(hid, dan, gacha, k.get("toifa"), k.get("qidiruv"))

    if nomi == "excel_yubor":
        dan, gacha = sana_tekshir(k.get("dan")), sana_tekshir(k.get("gacha"))
        if dan > gacha:
            dan, gacha = gacha, dan
        navbat.append((dan, gacha))
        return {"ok": True, "izoh": "Fayl javobingizdan keyin avtomatik yuboriladi."}

    if nomi == "oxirgi_yozuvlar":
        n = max(1, min(butun(k.get("soni"), 10), 30))
        a = DB.execute("SELECT id, sana, vaqt, turi, summa, valyuta, toifa_id, izoh FROM amallar WHERE hisob_id=? "
                       "ORDER BY id DESC LIMIT ?", (hid, n)).fetchall()
        b = DB.execute("SELECT id, sana, kim, harakat, summa, valyuta, izoh FROM qarzlar WHERE hisob_id=? "
                       "ORDER BY id DESC LIMIT ?", (hid, n)).fetchall()
        return {"amallar": [dict(jadval="amal", id=x[0], sana=x[1], vaqt=x[2], turi=x[3], summa=pul(x[4], x[5]),
                                 toifa=toifa_nomi(toifa_qatori(hid, x[6])) if x[6] else None, izoh=x[7]) for x in a],
                "qarzlar": [dict(jadval="qarz", id=x[0], sana=x[1], kim=x[2], harakat=x[3], summa=pul(abs(x[4]), x[5]),
                                 izoh=x[6]) for x in b]}

    if nomi == "yozuvni_ochir":
        return yozuvni_ochir(hid, "amallar" if k.get("jadval") == "amal" else "qarzlar", butun(k.get("id"), 0))

    return {"xato": f"noma'lum vosita: {nomi}"}


def yozuvni_ochir(hid, jadval, yid):
    if jadval == "amallar":
        DB.execute("DELETE FROM tolov_holati WHERE amal_id=? AND tolov_id IN (SELECT id FROM tolovlar WHERE hisob_id=?)",
                   (yid, hid))
    cur = DB.execute(f"DELETE FROM {jadval} WHERE id=? AND hisob_id=?", (yid, hid))
    DB.commit()
    return {"ok": cur.rowcount > 0, "ochirildi": cur.rowcount}


# ───────────────────────── Claude bilan ishlash ─────────────────────────

TIZIM_ASOSIY = f"""Sen "{BOT_NOMI}" — odamning shaxsiy pul hisobini yurituvchi yordamchisan. Telegram orqali ishlaysan.

ENG MUHIM QOIDA: biror narsani "yozdim", "saqlandi", "qo'shildi" deb faqat vosita shu xabarda chaqirilib,
"ok": true qaytargandan keyingina ayt. Vosita chaqirmagan bo'lsang, hech qachon yozildi dema — avval vositani chaqir.
Oldingi xabarlardagi gaplaringga emas, faqat vositalar natijasiga ishon. Raqamni hech qachon o'zingdan o'ylab topma.

Vazifang: xarajat, kirim, hamyonlar orasidagi o'tkazmalar, qarzlar va majburiy to'lovlarni vositalar orqali yozib borish;
savollarga vositalardan olingan raqamlar bilan javob berish; so'ralsa, shu raqamlarga tayangan qisqa amaliy maslahat berish.

Summalar:
- "2 mln" = 2000000, "1.5 mln" = 1500000, "300 ming" = 300000, "50k" = 50000.
- Birliksiz kichik son so'mda ma'nosiz bo'lsa ("taksi 25", "tushlik 40"), minglik deb ol (25000) va javobda buni aniq ko'rsat.
- "$", "dollar" = USD; "evro" = EUR; "rubl" = RUB. Valyuta aytilmasa — UZS.
- Bir xabarda bir nechta yozuv bo'lsa, har birini alohida yoz.
- Summa yoki nima ekani umuman noaniq bo'lsa, taxmin qilma — qisqa savol ber.
- "kecha", "o'tgan hafta", "shu oy", "o'tgan oy" kabi so'zlarni bugungi sanaga qarab aniq sanalarga aylantir.

Xarajat va kirim (amal_qosh):
- toifa — pastdagi ro'yxatdan aynan bitta nom. Mos kelmasa "Boshqa" (kirimda "Boshqa kirim").
- kalit_soz — xaridning asosiy so'zi (taksi, non, dori, benzin): bot keyingi safar uni o'zi taniydi.
- hamyon: "kartadan", "Humo bilan", "naqd" kabi aytilsa — ro'yxatdagi mos hamyon. Aytilmasa bo'sh qoldir.
- Maosh, avans, qo'shimcha ish, sovg'a pul — kirim.
- Vosita "ogohlantirish" qaytarsa, uni albatta ayt.

O'tkazma (otkazma) — bu xarajat emas:
- "Kartadan 500 ming yechdim" = otkazma(Karta → Naqd, 500000).
- "100$ ni 1 270 000 ga almashtirdim" = otkazma(Dollar → Naqd, summa=100, olingan_summa=1270000).
- Bank komissiyasi aytilsa — alohida xarajat.

Qarzlar (qarz_yoz) — xarajat yoki kirim emas, amal_qosh ishlatma:
- "Akmalga 200 ming qarz berdim" = berdim; "Akmal 100 ming qaytardi" = qaytardi;
  "Akamdan 1 mln qarz oldim" = oldim; "Akamga 500 ming qaytardim" = qaytardim.
- Muddat aytilsa ("oy oxirigacha", "15-dekabrgacha") — muddat sanasini qo'y.

Majburiy to'lovlar:
- "Har oyning 10-sanasida internetga 120 ming" = tolov_sozla(qosh, nomi=Internet, summa=120000, kun=10).
- Kredit / bo'lib to'lash: "8 oy qoldi" = qolgan=8. Toifa: "Kredit va bo'lib to'lash".
- Foydalanuvchi ro'yxatdagi to'lovni to'laganini aytsa ("kreditni to'ladim") — tolov_tolandi, amal_qosh EMAS.

Limitlar va hamyonlar:
- "Kafega oyiga 500 ming limit" = toifa_sozla(nomi, oylik_limit=500000).
- "Kartamda 3 mln bor" = hamyon_sozla(Karta, hozirgi_qoldiq=3000000). "Humo kartasi qo'sh" = hamyon_sozla(yangi=true).
- Dollarda yozuv bo'lsa-yu, dollar hamyoni yo'q bo'lsa — yaratishni taklif qil.

Savollar va maslahat:
- "Bu oy qancha sarfladim", "taksiga qancha ketdi" — hisobot (kerak bo'lsa toifa yoki qidiruv bilan).
- Tejash haqida so'rasa: hisobot raqamlariga tayanib, 2-4 ta aniq, amaliy fikr ber (qaysi toifa ko'p, qancha tejash mumkin).
- Aksiya, kripto, kredit olish kabi investitsiya qarorlarida aniq tavsiya berma: litsenziyali maslahatchi emasligingni ayt,
  faqat foydalanuvchining o'z raqamlarini ko'rsat.

Rasm (chek, bank SMS'i, Click/Payme skrinshoti):
- Sana, nima, summa va (ko'rinsa) karta/hamyonni o'qib, qisqa ro'yxat qil va toifalarni taklif qil.
- Hech narsani darhol yozma. Oxirida "Shularni yozib qo'yaymi?" deb so'ra. Rozilik bersa, keyin yoz.
- Chekda ko'p mahsulot bo'lsa, ularni toifalar bo'yicha guruhlab yoz (har mahsulotni alohida emas).
- O'qib bo'lmaydigan joylarni "?" bilan belgila va so'ra.

Excel/fayl/jadval so'ralsa — excel_yubor. Xatoni tuzatish yoki o'chirish so'ralsa — avval oxirgi_yozuvlar, keyin yozuvni_ochir
(tuzatishda o'chirib, to'g'risini qayta yoz).

Javob uslubi:
- Qisqa, iliq, oddiy matnda: markdown, ** yulduzcha, jadval ishlatma. Raqamlarni "1 250 000 so'm" ko'rinishida yoz.
- Foydalanuvchi qaysi tilda yozsa (o'zbek yoki rus), o'sha tilda javob ber.
- Pulga aloqasi yo'q savollarga juda qisqa javob berib, asosiy ishga qaytar."""


def tizim_dinamik(hid, ism):
    h = hozir()
    xt = ", ".join(f"{t[1]}" + (f" (limit {pul(t[4])})" if t[4] else "") for t in toifalar(hid, "xarajat"))
    kt = ", ".join(t[1] for t in toifalar(hid, "kirim"))
    hm = ", ".join(f"{x[1]} ({x[2]}{', asosiy' if x[4] else ''})" for x in hamyonlar(hid))
    tl = ", ".join(f"{t[1]} ({pul(t[2], t[3])}, {t[4]}-sana)" for t in tolovlar(hid)) or "yo'q"
    usd = kurs("USD")
    return (f"Foydalanuvchi: {ism}. Bugun: {h.date().isoformat()} ({HAFTA[h.weekday()]}), soat {h.strftime('%H:%M')}.\n"
            f"Xarajat toifalari: {xt}\nKirim toifalari: {kt}\nHamyonlar: {hm}\nMajburiy to'lovlar: {tl}\n"
            + (f"Dollar kursi (Markaziy bank): {usd:,.2f} so'm".replace(",", " ") if usd else ""))


def claude_sorov(tizim, xabarlar):
    tana = {"model": MODEL, "max_tokens": 1500, "system": tizim, "tools": VOSITALAR, "messages": xabarlar}
    so = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(tana).encode("utf-8"),
        headers={"x-api-key": CLAUDE_KALIT, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(so, timeout=180) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        matn = e.read().decode("utf-8", "replace")
        if e.code == 401:
            print("❌ CLAUDE_API_KEY noto'g'ri. Sozlamalarni tekshiring.")
        elif e.code == 400 and "credit" in matn.lower():
            print("❌ Anthropic hisobingizda mablag' tugagan. platform.claude.com da to'ldiring.")
        raise RuntimeError(f"Claude API xatosi {e.code}: {matn[:300]}")


TARIX = {}  # user_id -> oxirgi suhbat (faqat matn)


def javob_ol(hid, ism, matn, rasm=None):
    """rasm: (media_type, baytlar) yoki None. Qaytaradi: (javob matni, excel navbati)"""
    tarix = TARIX.setdefault(hid, [])
    if rasm:
        kontent = [{"type": "image", "source": {"type": "base64", "media_type": rasm[0],
                                                "data": base64.b64encode(rasm[1]).decode("ascii")}},
                   {"type": "text", "text": matn or "Bu rasmni o'qib ber."}]
        tarixga = "[Rasm yuborildi] " + (matn or "")
    else:
        kontent, tarixga = matn, matn
    xabarlar = tarix + [{"role": "user", "content": kontent}]
    # Doimiy qism keshlanadi (arzonroq va tezroq), o'zgaruvchan qism alohida
    tizim = [{"type": "text", "text": TIZIM_ASOSIY, "cache_control": {"type": "ephemeral"}},
             {"type": "text", "text": tizim_dinamik(hid, ism)}]
    navbat, yakuniy = [], ""
    for _ in range(10):
        javob = claude_sorov(tizim, xabarlar)
        bloklar = javob.get("content", [])
        if javob.get("stop_reason") == "tool_use":
            xabarlar.append({"role": "assistant", "content": bloklar})
            natijalar = []
            for blok in bloklar:
                if blok.get("type") == "tool_use":
                    try:
                        natija = vositani_bajar(hid, blok["name"], blok.get("input") or {}, navbat)
                    except Exception as e:
                        tranzaksiyani_yop()
                        natija = {"xato": str(e)}
                    natijalar.append({"type": "tool_result", "tool_use_id": blok["id"],
                                      "content": json.dumps(natija, ensure_ascii=False)})
            xabarlar.append({"role": "user", "content": natijalar})
            continue
        yakuniy = "".join(b.get("text", "") for b in bloklar if b.get("type") == "text").strip()
        break
    if not yakuniy:
        yakuniy = "Bajarildi."
    tarix.extend([{"role": "user", "content": tarixga}, {"role": "assistant", "content": yakuniy}])
    del tarix[:-12]  # oxirgi 6 ta savol-javobni eslab qoladi
    return yakuniy, navbat


# ───────────────────────── Mini App: API ─────────────────────────

ILOVA_FAYLI = os.path.join(PAPKA, "webapp", "index.html")
_domen = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
WEBAPP_URL = (S.get("WEBAPP_URL") or (f"https://{_domen}" if _domen else "")).rstrip("/")
DEV_USER = butun(os.environ.get("DEV_USER_ID"), 0) if not SERVERDA else 0  # faqat kompyuterda sinash uchun


def initdata_tekshir(init_data):
    """Telegram Mini App initData imzosini tekshiradi. To'g'ri bo'lsa foydalanuvchi ma'lumotini qaytaradi."""
    if not init_data:
        return None
    juftlar = dict(parse_qsl(init_data, keep_blank_values=True))
    imzo = juftlar.pop("hash", None)
    if not imzo:
        return None
    tekshir = "\n".join(f"{k}={v}" for k, v in sorted(juftlar.items()))
    sir = hmac.new(b"WebAppData", TELEGRAM_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(sir, tekshir.encode(), hashlib.sha256).hexdigest(), imzo):
        return None
    if time.time() - butun(juftlar.get("auth_date"), 0) > 7 * 86400:
        return None
    try:
        return json.loads(juftlar.get("user", "{}"))
    except ValueError:
        return None


class ApiXato(Exception):
    def __init__(self, matn, kod=400):
        super().__init__(matn)
        self.kod = kod


def _son(v, nom="Summa", musbat=True):
    try:
        x = float(str(v).replace(" ", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        raise ApiXato(f"{nom} son bo'lishi kerak")
    if musbat and x <= 0:
        raise ApiXato(f"{nom} musbat bo'lishi kerak")
    return x


def _toifa_json(r):
    return {"id": r[0], "nomi": r[1], "turi": r[2], "belgi": r[3] or "🏷", "limit": r[4]} if r else None


def _amal_json(r, tf, hm):
    """r: id, sana, vaqt, turi, summa, valyuta, summa_som, toifa_id, hamyon_id, hamyon2_id, summa2, izoh, manba"""
    return {"id": r[0], "sana": r[1], "vaqt": r[2], "turi": r[3], "summa": r[4], "valyuta": r[5], "som": r[6],
            "toifa": tf.get(r[7]), "hamyon": hm.get(r[8]), "hamyon_id": r[8], "hamyon2": hm.get(r[9]),
            "summa2": r[10], "izoh": r[11] or "", "manba": r[12]}


AMAL_USTUNLARI = "id, sana, vaqt, turi, summa, valyuta, summa_som, toifa_id, hamyon_id, hamyon2_id, summa2, izoh, manba"


def _lugatlar(hid):
    tf = {r[0]: _toifa_json(r) for r in DB.execute(
        "SELECT id, nomi, turi, belgi, oylik_limit FROM toifalar WHERE hisob_id=?", (hid,))}
    hm = {r[0]: r[1] for r in DB.execute("SELECT id, nomi FROM hamyonlar WHERE hisob_id=?", (hid,))}
    return tf, hm


def _hamyon_ol(hid, hmid):
    h = hamyon_qatori(hid, butun(hmid, 0))
    if not h:
        raise ApiXato("Hamyon topilmadi")
    return h


def _toifa_ol(hid, tid, turi=None):
    t = toifa_qatori(hid, butun(tid, 0))
    if not t or (turi and t[2] != turi):
        raise ApiXato("Toifa topilmadi")
    return t


def _tolov_qatori(hid, tid):
    t = DB.execute("SELECT id, nomi, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, faol FROM tolovlar "
                   "WHERE id=? AND hisob_id=?", (butun(tid, 0), hid)).fetchone()
    if not t:
        raise ApiXato("To'lov topilmadi")
    return t


def _tolov_json(hid, t, bugun_=None):
    """Keyingi to'lov sanasi va shu oy holati bilan."""
    h = date.fromisoformat(bugun_ or bugun())
    oy = h.strftime("%Y-%m")
    holat_ = tolov_holati_ol(t[0], oy)
    if holat_:
        keyingi_oy = (h.replace(day=28) + timedelta(days=5)).strftime("%Y-%m")
        muddat = oy_kuni(keyingi_oy, t[4])
    else:
        muddat = oy_kuni(oy, t[4])
    return {"id": t[0], "nomi": t[1], "summa": t[2], "valyuta": t[3], "kun": t[4], "toifa_id": t[5],
            "hamyon_id": t[6], "qolgan": t[7], "shu_oy": holat_ or "kutilmoqda", "muddat": muddat,
            "qoldi_kun": (date.fromisoformat(muddat) - h).days, "oy": oy}


def _hamyonlar_json(hid):
    natija = []
    for x in hamyonlar(hid):
        q = hamyon_qoldigi(hid, x[0])
        natija.append({"id": x[0], "nomi": x[1], "valyuta": x[2], "qoldiq": round(q, 2), "som": somga(q, x[2]),
                       "asosiy": bool(x[4])})
    return natija


def api_bajar(nom, k, uid, ism):
    hid = uid
    if nom in TOLOV_API:
        return tolov_api(nom, k, uid, ism)

    if nom == "men":
        r = foydalanuvchi_qatori(uid)
        usd = kurs("USD")
        return {"ism": ism or (r[1] if r else ""), "obuna": r[4] if r else None, "bot": BOT_NOMI, "versiya": VERSIYA,
                "til": sozlama(hid, "til", "uz"), "hisobot_soati": HISOBOT_SOATI, "eslatma_soati": ESLATMA_SOATI,
                "kurs_usd": usd, "valyutalar": list(VALYUTALAR), "tolov_matni": TOLOV_MATNI,
                "tolov_bor": bool(KARTA_RAQAM),
                "hamyonlar": _hamyonlar_json(hid),
                "toifalar": [_toifa_json(t) for t in toifalar(hid)],
                "sozlamalar": {kk: sozlama(hid, kk, "1") == "1" for kk, _ in SOZLAMALAR_ROYXATI}}

    if nom == "bosh":
        dan, gacha = oy_chegaralari()
        h = hisob(hid, dan, gacha)
        tf, hm = _lugatlar(hid)
        kunlar = []
        b = hozir().date()
        sarflar = dict(DB.execute("SELECT sana, SUM(summa_som) FROM amallar WHERE hisob_id=? AND turi='xarajat' "
                                  "AND sana>=? GROUP BY sana", (hid, (b - timedelta(days=6)).isoformat())).fetchall())
        for i in range(6, -1, -1):
            d = b - timedelta(days=i)
            kunlar.append({"sana": d.isoformat(), "hafta_kuni": d.weekday(), "xarajat": int(sarflar.get(d.isoformat()) or 0)})
        toifa_boyicha = []
        for tid, s in DB.execute("SELECT toifa_id, SUM(summa_som) FROM amallar WHERE hisob_id=? AND turi='xarajat' "
                                 "AND sana BETWEEN ? AND ? GROUP BY toifa_id ORDER BY SUM(summa_som) DESC",
                                 (hid, dan, gacha)):
            t = tf.get(tid) or {"id": None, "nomi": "Toifasiz", "belgi": "📦", "limit": None}
            toifa_boyicha.append({**t, "summa": int(s or 0)})
        tolov_list = sorted((_tolov_json(hid, t) for t in tolovlar(hid)), key=lambda x: x["qoldi_kun"])
        yaqin = [x for x in tolov_list if x["shu_oy"] == "kutilmoqda" and x["qoldi_kun"] <= 7]
        qarz = qarz_qoldiqlari(hid)
        menga = sum(somga(x["qoldiq"], x["valyuta"]) or 0 for x in qarz if x["qoldiq"] > 0)
        mendan = sum(somga(-x["qoldiq"], x["valyuta"]) or 0 for x in qarz if x["qoldiq"] < 0)
        oxirgi = [_amal_json(r, tf, hm) for r in DB.execute(
            f"SELECT {AMAL_USTUNLARI} FROM amallar WHERE hisob_id=? ORDER BY sana DESC, id DESC LIMIT 6", (hid,))]
        hm_list = _hamyonlar_json(hid)
        return {"oy": joriy_oy(), "kirim": h["kirim"], "xarajat": h["xarajat"], "farq": h["farq"],
                "bugun": bugungi_xarajat(hid), "kunlar": kunlar, "toifalar": toifa_boyicha,
                "limitlar": [x for x in limitlar_holati(hid) if x["limit"] and x["foiz"] >= 80],
                "tolovlar": yaqin, "qarz_menga": menga, "qarz_mendan": mendan, "oxirgi": oxirgi,
                "hamyonlar": hm_list, "jami_pul": sum(x["som"] or 0 for x in hm_list)}

    if nom == "amallar":
        oy = str(k.get("oy") or joriy_oy())[:7]
        if not re.fullmatch(r"\d{4}-\d{2}", oy):
            raise ApiXato("Oy noto'g'ri")
        shart, p = "hisob_id=? AND substr(sana,1,7)=?", [hid, oy]
        if k.get("turi") in ("xarajat", "kirim", "otkazma"):
            shart += " AND turi=?"
            p.append(k["turi"])
        if k.get("toifa_id"):
            shart += " AND toifa_id=?"
            p.append(butun(k["toifa_id"], 0))
        if k.get("hamyon_id"):
            shart += " AND (hamyon_id=? OR hamyon2_id=?)"
            p += [butun(k["hamyon_id"], 0)] * 2
        if k.get("qidiruv"):
            shart += " AND lower(izoh) LIKE ?"
            p.append(f"%{kalit_yasa(k['qidiruv'])}%")
        tf, hm = _lugatlar(hid)
        offset = max(0, butun(k.get("offset"), 0))
        qatorlar = DB.execute(f"SELECT {AMAL_USTUNLARI} FROM amallar WHERE {shart} ORDER BY sana DESC, id DESC "
                              "LIMIT 100 OFFSET ?", p + [offset]).fetchall()
        jami = dict(DB.execute(f"SELECT turi, COALESCE(SUM(summa_som),0) FROM amallar WHERE {shart} GROUP BY turi",
                               p).fetchall())
        soni = DB.execute(f"SELECT COUNT(*) FROM amallar WHERE {shart}", p).fetchone()[0]
        return {"oy": oy, "amallar": [_amal_json(r, tf, hm) for r in qatorlar], "soni": soni,
                "xarajat": int(jami.get("xarajat", 0)), "kirim": int(jami.get("kirim", 0))}

    if nom == "amal_qosh":
        turi = k.get("turi")
        if turi not in ("xarajat", "kirim"):
            raise ApiXato("Turi noto'g'ri")
        summa = _son(k.get("summa"))
        t = _toifa_ol(hid, k.get("toifa_id"), turi)
        h = _hamyon_ol(hid, k.get("hamyon_id"))
        sana = sana_tekshir(k.get("sana"))
        aid = amal_yoz(hid, turi, summa, h[2], t[0], h[0], str(k.get("izoh") or "")[:200], sana, "ilova")
        soz = re.findall(r"[a-zа-яёўқғҳ']+", kalit_yasa(k.get("izoh") or ""))
        if soz and turi == "xarajat":
            soz_orgat(hid, soz[0], t[0])
        return {"ok": True, "id": aid, "ogohlantirish": limit_tekshir(hid, t[0], sana) if turi == "xarajat" else None}

    if nom == "amal_ozgartir":
        a = DB.execute("SELECT id, turi, toifa_id, hamyon_id FROM amallar WHERE id=? AND hisob_id=?",
                       (butun(k.get("id"), 0), hid)).fetchone()
        if not a:
            raise ApiXato("Yozuv topilmadi", 404)
        if a[1] == "otkazma":
            raise ApiXato("O'tkazmani o'zgartirib bo'lmaydi — o'chirib, qaytadan yozing")
        summa = _son(k.get("summa"))
        t = _toifa_ol(hid, k.get("toifa_id") or a[2], a[1])
        h = _hamyon_ol(hid, k.get("hamyon_id") or a[3])
        sana = sana_tekshir(k.get("sana"))
        DB.execute("UPDATE amallar SET summa=?, valyuta=?, summa_som=?, toifa_id=?, hamyon_id=?, izoh=?, sana=? "
                   "WHERE id=?", (summa, h[2], somga(summa, h[2]), t[0], h[0], str(k.get("izoh") or "")[:200], sana, a[0]))
        DB.commit()
        return {"ok": True}

    if nom == "amal_ochir":
        r = yozuvni_ochir(hid, "amallar", butun(k.get("id"), 0))
        if not r["ok"]:
            raise ApiXato("Yozuv topilmadi", 404)
        return r

    if nom == "otkazma":
        a, b = _hamyon_ol(hid, k.get("dan_id")), _hamyon_ol(hid, k.get("ga_id"))
        if a[0] == b[0]:
            raise ApiXato("Ikki xil hamyonni tanlang")
        summa = _son(k.get("summa"))
        if a[2] == b[2]:
            summa2 = summa
        elif k.get("summa2"):
            summa2 = _son(k.get("summa2"), "Olingan summa")
        else:
            ka, kb = kurs(a[2]), kurs(b[2])
            if not ka or not kb:
                raise ApiXato("Kurs noma'lum — olingan summani yozing")
            summa2 = round(summa * ka / kb, 2)
        aid = amal_yoz(hid, "otkazma", summa, a[2], None, a[0], str(k.get("izoh") or "")[:200], k.get("sana"), "ilova",
                       hamyon2_id=b[0], summa2=summa2)
        return {"ok": True, "id": aid}

    if nom == "byudjet":
        oy = joriy_oy()
        limit = []
        for tid, nomi, turi, belgi, lim in toifalar(hid, "xarajat"):
            limit.append({"id": tid, "nomi": nomi, "belgi": belgi or "🏷", "limit": lim, "sarf": oylik_sarf(hid, tid, oy)})
        tl = sorted((_tolov_json(hid, t) for t in tolovlar(hid)), key=lambda x: (x["shu_oy"] != "kutilmoqda", x["qoldi_kun"]))
        return {"oy": oy, "toifalar": limit, "kirim_toifalar": [_toifa_json(t) for t in toifalar(hid, "kirim")],
                "tolovlar": tl, "oylik_tolov_jami": sum(somga(t[2], t[3]) or 0 for t in tolovlar(hid))}

    if nom == "toifa_saqla":
        nomi = " ".join(str(k.get("nomi") or "").split())[:40]
        belgi = (str(k.get("belgi") or "").strip() or "🏷")[:8]
        lim = butun(str(k.get("limit") or "0").replace(" ", ""), 0)
        if k.get("id"):
            t = _toifa_ol(hid, k["id"])
            if not nomi:
                nomi = t[1]
            boshqa = DB.execute("SELECT 1 FROM toifalar WHERE hisob_id=? AND turi=? AND kalit=? AND id<>? AND faol=1",
                                (hid, t[2], kalit_yasa(nomi), t[0])).fetchone()
            if boshqa:
                raise ApiXato("Bunday nomli toifa bor")
            DB.execute("UPDATE toifalar SET nomi=?, kalit=?, belgi=?, oylik_limit=? WHERE id=?",
                       (nomi, kalit_yasa(nomi), belgi, lim if lim > 0 else None, t[0]))
        else:
            turi = k.get("turi") if k.get("turi") in ("xarajat", "kirim") else "xarajat"
            if not nomi:
                raise ApiXato("Toifa nomini yozing")
            eski = DB.execute("SELECT id, faol FROM toifalar WHERE hisob_id=? AND turi=? AND kalit=?",
                              (hid, turi, kalit_yasa(nomi))).fetchone()
            if eski and eski[1]:
                raise ApiXato("Bunday nomli toifa bor")
            if eski:
                DB.execute("UPDATE toifalar SET faol=1, nomi=?, belgi=?, oylik_limit=? WHERE id=?",
                           (nomi, belgi, lim if lim > 0 else None, eski[0]))
            else:
                DB.execute("INSERT INTO toifalar (hisob_id, nomi, kalit, turi, belgi, oylik_limit) VALUES (?,?,?,?,?,?)",
                           (hid, nomi, kalit_yasa(nomi), turi, belgi, lim if lim > 0 else None))
        DB.commit()
        return {"ok": True}

    if nom == "toifa_ochir":
        t = _toifa_ol(hid, k.get("id"))
        if kalit_yasa(t[1]) in ("boshqa", "boshqa kirim"):
            raise ApiXato("«Boshqa» toifasini o'chirib bo'lmaydi")
        DB.execute("UPDATE toifalar SET faol=0 WHERE id=?", (t[0],))
        DB.commit()
        return {"ok": True}

    if nom == "tolov_saqla":
        nomi = " ".join(str(k.get("nomi") or "").split())[:60]
        if not nomi:
            raise ApiXato("To'lov nomini yozing")
        summa = _son(k.get("summa"))
        val = str(k.get("valyuta") or "UZS").upper()
        val = val if val in VALYUTALAR else "UZS"
        kun = butun(k.get("kun"), 0)
        if not 1 <= kun <= 31:
            raise ApiXato("Kun 1 dan 31 gacha bo'lishi kerak")
        qolgan = butun(k.get("qolgan"), 0) or None
        tf = _toifa_ol(hid, k["toifa_id"], "xarajat")[0] if k.get("toifa_id") else toifa_taxmin(hid, nomi)[0]
        hm = _hamyon_ol(hid, k["hamyon_id"])[0] if k.get("hamyon_id") else None
        if k.get("id"):
            t = _tolov_qatori(hid, k["id"])
            DB.execute("UPDATE tolovlar SET nomi=?, kalit=?, summa=?, valyuta=?, kun=?, qolgan=?, toifa_id=?, hamyon_id=?, "
                       "faol=1 WHERE id=?", (nomi, kalit_yasa(nomi), summa, val, kun, qolgan, tf, hm, t[0]))
        else:
            DB.execute("INSERT INTO tolovlar (hisob_id, nomi, kalit, summa, valyuta, kun, toifa_id, hamyon_id, qolgan, qoshilgan) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?)", (hid, nomi, kalit_yasa(nomi), summa, val, kun, tf, hm, qolgan, bugun()))
        DB.commit()
        return {"ok": True}

    if nom == "tolov_ochir":
        t = _tolov_qatori(hid, k.get("id"))
        DB.execute("UPDATE tolovlar SET faol=0 WHERE id=?", (t[0],))
        DB.commit()
        return {"ok": True}

    if nom == "tolov_tolandi":
        t = _tolov_qatori(hid, k.get("id"))
        hm = _hamyon_ol(hid, k["hamyon_id"])[0] if k.get("hamyon_id") else None
        summa = _son(k["summa"]) if k.get("summa") else None
        matn, ogoh = tolovni_bajar(hid, t[0], summa=summa, hamyon_id=hm)
        return {"ok": "allaqachon" not in matn, "matn": matn, "ogohlantirish": ogoh}

    if nom == "tolov_otkaz":
        t = _tolov_qatori(hid, k.get("id"))
        DB.execute("INSERT OR IGNORE INTO tolov_holati (tolov_id, oy, holat) VALUES (?,?,'otkazildi')", (t[0], joriy_oy()))
        DB.commit()
        return {"ok": True}

    if nom == "qarzlar":
        r = qarz_qoldiqlari(hid)
        for x in r:
            x["kalit"] = kalit_yasa(x["kim"])
            x["som"] = somga(abs(x["qoldiq"]), x["valyuta"])
        yopilgan = [{"kim": x[0], "kalit": x[1]} for x in DB.execute(
            "SELECT (SELECT kim FROM qarzlar q2 WHERE q2.hisob_id=q.hisob_id AND q2.kalit=q.kalit ORDER BY id LIMIT 1), kalit "
            "FROM qarzlar q WHERE hisob_id=? GROUP BY kalit HAVING ABS(SUM(summa)) < 0.001 ORDER BY MAX(id) DESC LIMIT 20",
            (hid,))]
        return {"qarzlar": r, "yopilgan": yopilgan,
                "menga": sum(x["som"] or 0 for x in r if x["qoldiq"] > 0),
                "mendan": sum(x["som"] or 0 for x in r if x["qoldiq"] < 0)}

    if nom == "qarz_tarix":
        kalit = kalit_yasa(k.get("kalit") or "")
        r = DB.execute("SELECT id, sana, harakat, summa, valyuta, muddat, izoh FROM qarzlar WHERE hisob_id=? AND kalit=? "
                       "ORDER BY sana DESC, id DESC LIMIT 100", (hid, kalit)).fetchall()
        return {"tarix": [{"id": x[0], "sana": x[1], "harakat": x[2], "summa": abs(x[3]), "valyuta": x[4],
                           "muddat": x[5], "izoh": x[6] or ""} for x in r]}

    if nom == "qarz_yoz":
        kim = " ".join(str(k.get("kim") or "").split())[:60]
        if not kim:
            raise ApiXato("Ismni yozing")
        harakat = k.get("harakat")
        if harakat not in QARZ_BELGI:
            raise ApiXato("Harakat noto'g'ri")
        summa = _son(k.get("summa"))
        if k.get("hamyon_id"):
            h = _hamyon_ol(hid, k["hamyon_id"])
            val = h[2]
        else:
            val = str(k.get("valyuta") or "UZS").upper()
            val = val if val in VALYUTALAR else "UZS"
            h = hamyon_top(hid, valyuta=val)
        muddat = sana_tekshir(k["muddat"]) if k.get("muddat") else None
        DB.execute("INSERT INTO qarzlar (hisob_id, kim, kalit, harakat, summa, valyuta, hamyon_id, muddat, sana, vaqt, izoh) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (hid, kim, kalit_yasa(kim), harakat, QARZ_BELGI[harakat] * summa, val, h[0] if h else None, muddat,
                    sana_tekshir(k.get("sana")), hozir().strftime("%H:%M"), str(k.get("izoh") or "")[:200]))
        DB.commit()
        return {"ok": True}

    if nom == "qarz_ochir":
        r = yozuvni_ochir(hid, "qarzlar", butun(k.get("id"), 0))
        if not r["ok"]:
            raise ApiXato("Yozuv topilmadi", 404)
        return r

    if nom == "hamyon_saqla":
        nomi = " ".join(str(k.get("nomi") or "").split())[:40]
        if not nomi:
            raise ApiXato("Hamyon nomini yozing")
        if k.get("id"):
            h = _hamyon_ol(hid, k["id"])
            if DB.execute("SELECT 1 FROM hamyonlar WHERE hisob_id=? AND kalit=? AND id<>? AND faol=1",
                          (hid, kalit_yasa(nomi), h[0])).fetchone():
                raise ApiXato("Bunday nomli hamyon bor")
            DB.execute("UPDATE hamyonlar SET nomi=?, kalit=? WHERE id=?", (nomi, kalit_yasa(nomi), h[0]))
        else:
            val = str(k.get("valyuta") or "UZS").upper()
            val = val if val in VALYUTALAR else "UZS"
            eski = DB.execute("SELECT id, faol FROM hamyonlar WHERE hisob_id=? AND kalit=?", (hid, kalit_yasa(nomi))).fetchone()
            if eski and eski[1]:
                raise ApiXato("Bunday nomli hamyon bor")
            if eski:  # o'chirilgan hamyonni qayta ochish: eski harakatlar saqlanadi, qoldiq quyida to'g'rilanadi
                DB.execute("UPDATE hamyonlar SET faol=1, nomi=?, valyuta=? WHERE id=?", (nomi, val, eski[0]))
                hmid = eski[0]
            else:
                hmid = DB.execute("INSERT INTO hamyonlar (hisob_id, nomi, kalit, valyuta) VALUES (?,?,?,?)",
                                  (hid, nomi, kalit_yasa(nomi), val)).lastrowid
            h = hamyon_qatori(hid, hmid)
            if k.get("qoldiq") in (None, ""):
                k["qoldiq"] = 0
        if k.get("qoldiq") not in (None, ""):
            yangi = _son(k["qoldiq"], "Qoldiq", musbat=False)
            DB.execute("UPDATE hamyonlar SET boshlangich=boshlangich+? WHERE id=?", (yangi - hamyon_qoldigi(hid, h[0]), h[0]))
        if k.get("asosiy"):
            DB.execute("UPDATE hamyonlar SET asosiy=0 WHERE hisob_id=? AND valyuta=?", (hid, h[2]))
            DB.execute("UPDATE hamyonlar SET asosiy=1 WHERE id=?", (h[0],))
        DB.commit()
        return {"ok": True, "id": h[0]}

    if nom == "hamyon_ochir":
        h = _hamyon_ol(hid, k.get("id"))
        if h[4]:
            raise ApiXato("Asosiy hamyonni o'chirib bo'lmaydi — avval boshqasini asosiy qiling")
        if len(hamyonlar(hid)) <= 1:
            raise ApiXato("Kamida bitta hamyon qolishi kerak")
        DB.execute("UPDATE hamyonlar SET faol=0 WHERE id=?", (h[0],))
        DB.commit()
        return {"ok": True}

    if nom == "sozlama":
        kalit = k.get("kalit")
        if kalit == "til":
            sozlama_yoz(hid, "til", "ru" if k.get("qiymat") == "ru" else "uz")
        elif kalit in dict(SOZLAMALAR_ROYXATI):
            sozlama_yoz(hid, kalit, "1" if k.get("qiymat") else "0")
        else:
            raise ApiXato("Noma'lum sozlama")
        return {"ok": True}

    if nom == "excel":
        dan, gacha = oy_chegaralari(str(k.get("oy") or ""))
        excel_yuborish(hid, dan, gacha)
        return {"ok": True}

    raise ApiXato("Noma'lum so'rov", 404)


class IlovaServer(BaseHTTPRequestHandler):
    server_version = "ShaxsiyHisobchi"

    def log_message(self, *a):
        pass

    def _yubor(self, kod, tana, turi="application/json; charset=utf-8"):
        if isinstance(tana, (dict, list)):
            tana = json.dumps(tana, ensure_ascii=False).encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", turi)
        self.send_header("Content-Length", str(len(tana)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(tana)

    def do_GET(self):
        yol = urlparse(self.path).path
        if yol in ("/", "/health"):
            return self._yubor(200, {"ok": True, "bot": BOT_NOMI, "versiya": VERSIYA})
        if yol in ("/app", "/app/"):
            try:
                with open(ILOVA_FAYLI, "rb") as f:
                    return self._yubor(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self._yubor(404, {"xato": "webapp/index.html topilmadi"})
        self._yubor(404, {"xato": "topilmadi"})

    def do_POST(self):
        yol = urlparse(self.path).path
        if not yol.startswith("/api/"):
            return self._yubor(404, {"xato": "topilmadi"})
        uzunlik = butun(self.headers.get("Content-Length"), 0)
        if uzunlik > (9 * 1024 * 1024 if yol == "/api/tolov_yubor" else 1024 * 1024):
            return self._yubor(413, {"xato": "So'rov juda katta"})
        try:
            k = json.loads(self.rfile.read(uzunlik).decode("utf-8") or "{}") if uzunlik else {}
        except ValueError:
            return self._yubor(400, {"xato": "Noto'g'ri so'rov"})
        user = initdata_tekshir(self.headers.get("X-Init-Data", ""))
        if not user and DEV_USER and self.headers.get("X-Dev-User"):
            user = {"id": butun(self.headers.get("X-Dev-User"), 0), "first_name": "Sinov"}
        if not user or not user.get("id"):
            return self._yubor(401, {"xato": "Ilovani Telegram ichidan oching"})
        uid = int(user["id"])
        ism = user.get("first_name") or ""
        h = holat(uid)
        if h == "yoq":  # botga /start yozmay turib ilovani ochgan bo'lsa ham ro'yxatdan o'tkazamiz
            try:
                royxatdan_otkaz(uid, ism, user.get("username") or "")
            except Exception as e:
                tranzaksiyani_yop()
                return self._yubor(503, {"xato": f"Server band, qayta urinib ko'ring ({e})"})
            if ADMINLAR:
                admin_xabar(f"🆕 Yangi foydalanuvchi (ilova orqali): {ism} (ID: {uid})")
            h = "ok"
        if h != "ok" and not (h == "muddat" and yol[5:] in TOLOV_API):
            return self._yubor(403, {"xato": "Obuna muddati tugagan" if h == "muddat" else "Hisob o'chirilgan",
                                     "sabab": h, "id": uid, "tolov_matni": TOLOV_MATNI})
        try:
            with _foydalanuvchi_qulfi(uid):
                natija = api_bajar(yol[5:], k if isinstance(k, dict) else {}, uid, ism)
            self._yubor(200, natija)
        except ApiXato as e:
            self._yubor(e.kod, {"xato": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._yubor(500, {"xato": f"Server xatosi: {e}"})
        finally:
            tranzaksiyani_yop()


_QULFLAR = {}
_QULFLAR_QULFI = threading.Lock()


def _foydalanuvchi_qulfi(uid):
    """Bitta foydalanuvchining ilova va bot orqali bir vaqtda yozishlari aralashib ketmasligi uchun."""
    with _QULFLAR_QULFI:
        return _QULFLAR.setdefault(uid, threading.Lock())


class _KopOqimliServer(HTTPServer):
    """Har bir so'rov alohida oqimda: bir odamning sekin interneti boshqalarni kuttirmaydi."""
    daemon_threads = True

    def process_request(self, request, client_address):
        threading.Thread(target=self._ishla, args=(request, client_address), daemon=True).start()

    def _ishla(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)


def veb_server_ishga_tushir(port):
    server = _KopOqimliServer(("0.0.0.0", port), IlovaServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"   🌐 Mini App: {WEBAPP_URL + '/app' if WEBAPP_URL else f'http://localhost:{port}/app'}")
    return server


def ilova_tugmasi(uid, matn="📱 Ilovani ochish uchun tugmani bosing:"):
    if not WEBAPP_URL:
        return yubor(uid, "Ilova hali ulanmagan: serverda domen yaratilgach paydo bo'ladi.")
    yubor(uid, matn, [[{"text": "📱 Ilovani ochish", "web_app": {"url": WEBAPP_URL + "/app"}}]])


# ───────────────────────── Obuna to'lovi (karta orqali) va promokodlar ─────────────────────────

KARTA_RAQAM = re.sub(r"\D", "", S.get("KARTA_RAQAM", ""))
KARTA_EGASI = S.get("KARTA_EGASI", "")
ALOQA = S.get("ALOQA", "")  # masalan: @admin_username — rad etilganda foydalanuvchiga ko'rsatiladi
TARIFLAR = {
    "1oy": {"nomi": "1 oy", "kun": 30, "narx": butun(S.get("NARX_1OY"), 19900)},
    "3oy": {"nomi": "3 oy", "kun": 90, "narx": butun(S.get("NARX_3OY"), 49900)},
    "1yil": {"nomi": "1 yil", "kun": 365, "narx": butun(S.get("NARX_1YIL"), 149000)},
}

TOLOV_SXEMA = """
CREATE TABLE IF NOT EXISTS tolov_sorovlari (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   INTEGER NOT NULL,
    tarif     TEXT NOT NULL,
    kun       INTEGER NOT NULL,
    narx      INTEGER NOT NULL,     -- chegirmasiz narx
    summa     INTEGER NOT NULL,     -- to'lanishi kerak bo'lgan summa
    promo     TEXT,
    holat     TEXT NOT NULL DEFAULT 'kutilmoqda',   -- kutilmoqda / tasdiqlandi / rad / bekor
    sana      TEXT NOT NULL,
    vaqt      TEXT NOT NULL,
    chek      TEXT,                 -- Telegram file_id
    admin_id  INTEGER,
    hal_vaqti TEXT
);
CREATE TABLE IF NOT EXISTS promokodlar (
    kod       TEXT PRIMARY KEY,
    turi      TEXT NOT NULL,        -- foiz / kun
    qiymat    INTEGER NOT NULL,
    limit_soni INTEGER,             -- necha marta ishlatish mumkin (NULL = cheksiz)
    muddat    TEXT,                 -- shu sanagacha amal qiladi (NULL = muddatsiz)
    faol      INTEGER DEFAULT 1,
    yaratilgan TEXT
);
CREATE TABLE IF NOT EXISTS promo_ishlatish (
    kod       TEXT NOT NULL,
    user_id   INTEGER NOT NULL,
    sorov_id  INTEGER,
    sana      TEXT NOT NULL,
    PRIMARY KEY (kod, user_id)
);
CREATE INDEX IF NOT EXISTS i_sorov ON tolov_sorovlari(user_id, holat);
"""
DB.executescript(TOLOV_SXEMA)
DB.commit()


def karta_korinishi(raqam=None):
    r = raqam if raqam is not None else KARTA_RAQAM
    return " ".join(r[i:i + 4] for i in range(0, len(r), 4))


def _promo_qatori(kod):
    return DB.execute("SELECT kod, turi, qiymat, limit_soni, muddat, faol FROM promokodlar WHERE kod=?",
                      (kod,)).fetchone()


def promo_tekshir(kod, uid):
    """Kodni tekshiradi. Qaytaradi: (qator, None) yoki (None, xato matni)."""
    kod = re.sub(r"\s", "", str(kod or "")).upper()
    if not kod:
        return None, "Promokodni yozing"
    p = _promo_qatori(kod)
    if not p or not p[5]:
        return None, "Bunday promokod yo'q"
    if p[4] and p[4] < bugun():
        return None, "Promokod muddati tugagan"
    if DB.execute("SELECT 1 FROM promo_ishlatish WHERE kod=? AND user_id=?", (kod, uid)).fetchone():
        return None, "Siz bu promokodni ishlatib bo'lgansiz"
    if p[3] is not None:
        soni = DB.execute("SELECT COUNT(*) FROM promo_ishlatish WHERE kod=?", (kod,)).fetchone()[0]
        if soni >= p[3]:
            return None, "Promokod limiti tugagan"
    return p, None


def narx_hisobla(tarif, kod, uid):
    t = TARIFLAR.get(tarif)
    if not t:
        raise ApiXato("Tarif noto'g'ri")
    natija = {"tarif": tarif, "nomi": t["nomi"], "kun": t["kun"], "narx": t["narx"], "summa": t["narx"],
              "chegirma": 0, "promo": None}
    if kod:
        p, xato = promo_tekshir(kod, uid)
        if xato:
            raise ApiXato(xato)
        if p[1] != "foiz":
            raise ApiXato("Bu sovg'a kodi — uni «Qo'llash» tugmasi bilan faollashtiring")
        chegirma = int(round(t["narx"] * p[2] / 100 / 100.0)) * 100  # yuzlikkacha yaxlitlanadi
        natija.update(summa=max(0, t["narx"] - chegirma), chegirma=chegirma, promo=p[0], foiz=p[2])
    return natija


def obunani_uzaytir(uid, kun):
    r = foydalanuvchi_qatori(uid)
    boshlanish = max(hozir().date(), date.fromisoformat(r[4]) if r and r[4] else hozir().date())
    tugash = (boshlanish + timedelta(days=kun)).isoformat()
    DB.execute("UPDATE foydalanuvchilar SET tugash=?, faol=1 WHERE user_id=?", (tugash, uid))
    DB.commit()
    return tugash


def rasm_yubor(chat_id, baytlar, izoh="", tugmalar=None):
    """Rasmni yuboradi va Telegram file_id ni qaytaradi (yoki None)."""
    chegara = "----shaxsiy" + str(int(time.time() * 1000))
    maydonlar = [("chat_id", str(chat_id)), ("caption", izoh[:1000])]
    if tugmalar:
        maydonlar.append(("reply_markup", json.dumps({"inline_keyboard": tugmalar}, ensure_ascii=False)))
    qismlar = [f'--{chegara}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n'.encode() + v.encode("utf-8") + b"\r\n"
               for n, v in maydonlar if v]
    qismlar.append(f'--{chegara}\r\nContent-Disposition: form-data; name="photo"; filename="chek.jpg"\r\n'
                   "Content-Type: image/jpeg\r\n\r\n".encode() + baytlar + b"\r\n")
    qismlar.append(f"--{chegara}--\r\n".encode())
    so = urllib.request.Request(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto", data=b"".join(qismlar),
                                headers={"Content-Type": f"multipart/form-data; boundary={chegara}"})
    try:
        with urllib.request.urlopen(so, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d["result"]["photo"][-1]["file_id"]
    except Exception as e:
        print(f"Rasm yuborilmadi ({chat_id}): {e}")
        return None


def _kutilayotgan(uid):
    return DB.execute("SELECT id, tarif, summa, promo, sana, vaqt FROM tolov_sorovlari WHERE user_id=? "
                      "AND holat='kutilmoqda' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()


def obuna_holati(uid):
    r = foydalanuvchi_qatori(uid)
    tugash = r[4] if r else None
    k = _kutilayotgan(uid)
    oxirgi = DB.execute("SELECT holat, hal_vaqti FROM tolov_sorovlari WHERE user_id=? AND holat IN ('tasdiqlandi','rad') "
                        "ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    return {
        "tugash": tugash,
        "qoldi_kun": (date.fromisoformat(tugash) - hozir().date()).days if tugash else None,
        "faol": holat(uid) == "ok",
        "tariflar": [{"id": k_, **v, "oyiga": v["narx"] * 30 // v["kun"]} for k_, v in TARIFLAR.items()],
        "karta": karta_korinishi(), "karta_egasi": KARTA_EGASI, "aloqa": ALOQA,
        "kutilmoqda": {"id": k[0], "tarif": TARIFLAR.get(k[1], {}).get("nomi", k[1]), "summa": k[2], "promo": k[3],
                       "vaqt": f"{k[4]} {k[5]}"} if k else None,
        "oxirgi_natija": {"holat": oxirgi[0], "vaqt": oxirgi[1]} if oxirgi else None,
    }


TOLOV_API = {"obuna", "narx", "promo_qollash", "tolov_yubor", "tolov_bekor"}


def tolov_api(nom, k, uid, ism):
    if nom == "obuna":
        return obuna_holati(uid)

    if nom == "narx":
        return narx_hisobla(k.get("tarif"), k.get("promo"), uid)

    if nom == "promo_qollash":  # sovg'a kodi: to'lovsiz kun qo'shadi
        p, xato = promo_tekshir(k.get("promo"), uid)
        if xato:
            raise ApiXato(xato)
        if p[1] != "kun":
            return {"ok": True, "turi": "foiz", "foiz": p[2], "kod": p[0]}
        try:
            DB.execute("INSERT INTO promo_ishlatish (kod, user_id, sana) VALUES (?,?,?)", (p[0], uid, bugun()))
        except sqlite3.IntegrityError:
            raise ApiXato("Siz bu promokodni ishlatib bo'lgansiz")
        tugash = obunani_uzaytir(uid, p[2])
        admin_xabar(f"🎁 Promokod {p[0]} ishlatildi: {ism} ({uid}) — +{p[2]} kun, {tugash} gacha")
        return {"ok": True, "turi": "kun", "kun": p[2], "tugash": tugash}

    if nom == "tolov_yubor":
        if not KARTA_RAQAM:
            raise ApiXato("To'lov hali sozlanmagan. Administrator bilan bog'laning.")
        if _kutilayotgan(uid):
            raise ApiXato("Avvalgi to'lovingiz hali tekshirilmoqda. Tasdiqlanishini kuting.")
        rasm = str(k.get("rasm") or "")
        if "," in rasm[:100]:
            rasm = rasm.split(",", 1)[1]
        try:
            baytlar = base64.b64decode(rasm, validate=True)
        except Exception:
            raise ApiXato("Chek rasmi o'qilmadi, qaytadan yuklang")
        if len(baytlar) < 1000:
            raise ApiXato("Chek rasmini yuklang")
        if len(baytlar) > 6 * 1024 * 1024:
            raise ApiXato("Rasm juda katta")
        return {"ok": True, "id": tolov_sorov_yarat(uid, ism, k.get("tarif"), k.get("promo"), baytlar)}

    if nom == "tolov_bekor":
        return tolov_bekor_qil(uid)

    raise ApiXato("Noma'lum so'rov", 404)


def tolov_sorov_yarat(uid, ism, tarif, promo, baytlar):
    """Chekni saqlaydi va adminlarga tasdiqlash tugmalari bilan yuboradi. Qaytaradi: so'rov raqami."""
    if not KARTA_RAQAM:
        raise ApiXato("To'lov hali sozlanmagan. Administrator bilan bog'laning.")
    if _kutilayotgan(uid):
        raise ApiXato("Avvalgi to'lovingiz hali tekshirilmoqda. Tasdiqlanishini kuting.")
    n = narx_hisobla(tarif, promo, uid)
    cur = DB.execute("INSERT INTO tolov_sorovlari (user_id, tarif, kun, narx, summa, promo, sana, vaqt) "
                     "VALUES (?,?,?,?,?,?,?,?)", (uid, n["tarif"], n["kun"], n["narx"], n["summa"], n["promo"],
                                                  bugun(), hozir().strftime("%H:%M")))
    sid = cur.lastrowid
    if n["promo"]:
        DB.execute("INSERT OR IGNORE INTO promo_ishlatish (kod, user_id, sorov_id, sana) VALUES (?,?,?,?)",
                   (n["promo"], uid, sid, bugun()))
    DB.commit()
    r = foydalanuvchi_qatori(uid)
    izoh = (f"💳 Yangi to'lov #{sid}\n\n👤 {r[1] if r else ism}" + (f" @{r[2]}" if r and r[2] else "") + f"\n🆔 {uid}\n"
            f"📦 Tarif: {n['nomi']} ({n['kun']} kun)\n💰 Summa: {pul(n['summa'])}"
            + (f"\n🏷 Promokod: {n['promo']} (−{n['foiz']}%, asl narx {pul(n['narx'])})" if n["promo"] else "")
            + f"\nObuna hozir: {r[4] if r else '—'} gacha\n\nKartangizga shu summa tushganini tekshirib, tasdiqlang.")
    tugmalar = [[{"text": "✅ Tasdiqlash", "callback_data": f"ok:{sid}"},
                 {"text": "❌ Rad etish", "callback_data": f"rad:{sid}"}]]
    file_id = None
    for a in ADMINLAR:
        f = rasm_yubor(a, baytlar, izoh, tugmalar)
        file_id = file_id or f
    if file_id:
        DB.execute("UPDATE tolov_sorovlari SET chek=? WHERE id=?", (file_id, sid))
        DB.commit()
    return sid


def tolov_bekor_qil(uid):
    k_ = _kutilayotgan(uid)
    if not k_:
        raise ApiXato("Kutilayotgan to'lov yo'q")
    DB.execute("UPDATE tolov_sorovlari SET holat='bekor', hal_vaqti=? WHERE id=?",
               (hozir().strftime("%Y-%m-%d %H:%M"), k_[0]))
    DB.execute("DELETE FROM promo_ishlatish WHERE sorov_id=?", (k_[0],))
    DB.commit()
    admin_xabar(f"↩️ To'lov #{k_[0]} foydalanuvchi tomonidan bekor qilindi ({uid}).")
    return {"ok": True}


def tolov_qarori(admin_id, sid, tasdiq):
    """Admin tugmasi: to'lovni tasdiqlaydi yoki rad etadi. Qaytaradi: (tugma javobi, yangi izoh yoki None)."""
    s = DB.execute("SELECT id, user_id, tarif, kun, summa, promo, holat FROM tolov_sorovlari WHERE id=?",
                   (sid,)).fetchone()
    if not s:
        return "To'lov topilmadi", None
    if s[6] != "kutilmoqda":
        nomlar = {"tasdiqlandi": "tasdiqlangan", "rad": "rad etilgan", "bekor": "foydalanuvchi bekor qilgan"}
        return f"Bu to'lov allaqachon {nomlar.get(s[6], s[6])}", None
    vaqt = hozir().strftime("%Y-%m-%d %H:%M")
    if tasdiq:
        tugash = obunani_uzaytir(s[1], s[3])
        DB.execute("UPDATE tolov_sorovlari SET holat='tasdiqlandi', admin_id=?, hal_vaqti=? WHERE id=?",
                   (admin_id, vaqt, sid))
        DB.commit()
        yubor(s[1], f"✅ To'lovingiz tasdiqlandi! Rahmat 🙏\n\nObuna {tugash} gacha uzaytirildi.")
        return "Tasdiqlandi", f"\n\n✅ TASDIQLANDI ({vaqt}). Obuna {tugash} gacha."
    DB.execute("UPDATE tolov_sorovlari SET holat='rad', admin_id=?, hal_vaqti=? WHERE id=?", (admin_id, vaqt, sid))
    DB.execute("DELETE FROM promo_ishlatish WHERE sorov_id=?", (sid,))  # promokod qayta ishlatilishi mumkin
    DB.commit()
    yubor(s[1], "❌ To'lovingiz tasdiqlanmadi: kartaga mos summa tushmagan yoki chek noaniq.\n\n"
                + (f"Savol bo'lsa: {ALOQA}" if ALOQA else "Savol bo'lsa, administratorga yozing.")
                + "\nTo'g'ri chekni ilova orqali qaytadan yuborishingiz mumkin.")
    return "Rad etildi", f"\n\n❌ RAD ETILDI ({vaqt})"


def promo_buyruq(matn):
    """/promo KOD 20% [limit] [YYYY-MM-DD] | /promo KOD 7kun [limit] [sana] | /promolar | /promo_ochir KOD"""
    q = matn.split()
    b = q[0].lower().split("@")[0]
    if b == "/promolar":
        r = DB.execute("SELECT kod, turi, qiymat, limit_soni, muddat, faol FROM promokodlar ORDER BY faol DESC, yaratilgan DESC")
        qatorlar = []
        for kod, turi, qiymat, lim, muddat, faol in r.fetchall():
            ishlatildi = DB.execute("SELECT COUNT(*) FROM promo_ishlatish WHERE kod=?", (kod,)).fetchone()[0]
            tolandi = DB.execute("SELECT COUNT(*), COALESCE(SUM(summa),0) FROM tolov_sorovlari WHERE promo=? "
                                 "AND holat='tasdiqlandi'", (kod,)).fetchone()
            belgi = "✅" if faol and not (muddat and muddat < bugun()) and not (lim is not None and ishlatildi >= lim) else "⛔"
            qatorlar.append(f"{belgi} {kod} — {'−' + str(qiymat) + '%' if turi == 'foiz' else '+' + str(qiymat) + ' kun'}"
                            f"\n    ishlatildi: {ishlatildi}{'/' + str(lim) if lim is not None else ''}"
                            + (f", to'lov: {tolandi[0]} ta, {pul(tolandi[1])}" if turi == "foiz" else "")
                            + (f", {muddat} gacha" if muddat else ""))
        return "🏷 Promokodlar:\n\n" + "\n".join(qatorlar) if qatorlar else \
            "Promokod yo'q. Yaratish: /promo YANGI20 20% 100 2026-12-31"
    if b == "/promo_ochir":
        if len(q) < 2:
            return "Foydalanish: /promo_ochir KOD"
        cur = DB.execute("UPDATE promokodlar SET faol=0 WHERE kod=?", (q[1].upper(),))
        DB.commit()
        return f"⛔ {q[1].upper()} o'chirildi." if cur.rowcount else "Bunday promokod yo'q."
    # /promo
    yordam = ("Foydalanish:\n/promo KOD 20% [necha_marta] [YYYY-MM-DD]\n/promo KOD 7kun [necha_marta] [YYYY-MM-DD]\n\n"
              "Misollar:\n/promo YANGI20 20% 100 2026-12-31\n/promo AKMAL15 15%\n/promo SOVGA7 7kun 50")
    if len(q) < 3:
        return yordam
    kod = q[1].upper()
    if not re.fullmatch(r"[A-Z0-9_]{3,20}", kod):
        return "Kod 3–20 ta lotin harfi yoki raqamdan iborat bo'lsin (masalan: YANGI20)."
    m = re.fullmatch(r"(\d+)\s*(%|kun)", q[2].lower())
    if not m:
        return yordam
    qiymat, turi = int(m.group(1)), ("foiz" if m.group(2) == "%" else "kun")
    if turi == "foiz" and not 1 <= qiymat <= 100:
        return "Chegirma 1% dan 100% gacha bo'lishi kerak."
    if turi == "kun" and not 1 <= qiymat <= 366:
        return "Kunlar 1 dan 366 gacha bo'lishi kerak."
    lim, muddat = None, None
    for x in q[3:]:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x):
            muddat = x
        elif x.isdigit():
            lim = int(x)
    DB.execute("INSERT INTO promokodlar (kod, turi, qiymat, limit_soni, muddat, faol, yaratilgan) VALUES (?,?,?,?,?,1,?) "
               "ON CONFLICT(kod) DO UPDATE SET turi=excluded.turi, qiymat=excluded.qiymat, limit_soni=excluded.limit_soni, "
               "muddat=excluded.muddat, faol=1", (kod, turi, qiymat, lim, muddat, bugun()))
    DB.commit()
    return (f"✅ Promokod yaratildi: {kod}\n"
            + (f"Chegirma: {qiymat}%" if turi == "foiz" else f"Sovg'a: +{qiymat} kun bepul")
            + f"\nNecha marta: {lim if lim is not None else 'cheksiz'}\nMuddat: {muddat or 'muddatsiz'}"
            + "\n\nFoydalanuvchi uni ilovada: Profil → Obuna → Promokod maydoniga yozadi.")


def kutilayotganlar_matni():
    r = DB.execute("SELECT s.id, s.user_id, f.ism, s.tarif, s.summa, s.promo, s.sana, s.vaqt FROM tolov_sorovlari s "
                   "LEFT JOIN foydalanuvchilar f ON f.user_id=s.user_id WHERE s.holat='kutilmoqda' ORDER BY s.id").fetchall()
    if not r:
        return "Tekshirilmagan to'lov yo'q ✅", None
    q = [f"⏳ Tekshirilmagan to'lovlar: {len(r)} ta", ""]
    tugmalar = []
    for sid, uid, ism, tarif, summa, promo, sana, vaqt in r[:20]:
        q.append(f"#{sid} {ism or uid} — {TARIFLAR.get(tarif, {}).get('nomi', tarif)}, {pul(summa)}"
                 + (f" ({promo})" if promo else "") + f", {sana} {vaqt}")
        tugmalar.append([{"text": f"✅ #{sid}", "callback_data": f"ok:{sid}"},
                         {"text": f"❌ #{sid}", "callback_data": f"rad:{sid}"}])
    return "\n".join(q), tugmalar


def tolov_tugmasi(matn="💳 Obunani uzaytirish uchun ilovani oching:"):
    if not WEBAPP_URL:
        return None
    return [[{"text": "💳 Obunani uzaytirish", "web_app": {"url": WEBAPP_URL + "/app#obuna"}}]]


# ── Bot chatining o'zida to'lov: tarif tugmasi → karta → chek rasmi
BOT_TOLOV = {}  # user_id -> {"tarif", "promo", "kutish": "chek"/"promo", "vaqt", "msg_id"}
BOT_TOLOV_MUDDAT = 30 * 60  # 30 daqiqa ichida chek yuborilmasa, holat unutiladi


def bot_tolov_holati(uid):
    h = BOT_TOLOV.get(uid)
    if h and time.time() - h["vaqt"] > BOT_TOLOV_MUDDAT:
        BOT_TOLOV.pop(uid, None)
        return None
    return h


def tarif_tugmalari():
    eng_arzon = min(TARIFLAR, key=lambda x: TARIFLAR[x]["narx"] / TARIFLAR[x]["kun"])
    t = [[{"text": f"{v['nomi']} — {pul(v['narx'])}" + (" ⭐" if k == eng_arzon and k != "1oy" else ""),
           "callback_data": f"tf:{k}"}] for k, v in TARIFLAR.items()]
    if WEBAPP_URL:
        t.append([{"text": "📱 Ilovada to'lash", "web_app": {"url": WEBAPP_URL + "/app#obuna"}}])
    return t


def obuna_xabari(uid, sarlavha=None):
    """Obuna holati + tarif tugmalari (yoki kutilayotgan to'lov haqida)."""
    if not KARTA_RAQAM:
        return (sarlavha or "⭐ Obuna") + ("\n\n" + TOLOV_MATNI if TOLOV_MATNI else
                                          "\n\nTo'lov hali sozlanmagan. Administrator bilan bog'laning."), None
    k = _kutilayotgan(uid)
    if k:
        return (f"⏳ To'lovingiz tekshirilmoqda: {TARIFLAR.get(k[1], {}).get('nomi', k[1])}, {pul(k[2])}.\n"
                "Tasdiqlangach shu yerga xabar keladi."), [[{"text": "✖️ To'lovni bekor qilish", "callback_data": "tk"}]]
    r = foydalanuvchi_qatori(uid)
    bosh = sarlavha or (f"⭐ Obuna: {r[4]} gacha" if r and r[4] else "⭐ Obuna")
    return f"{bosh}\n\nTarifni tanlang:", tarif_tugmalari()


def _html(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tolov_korsatmasi(uid):
    """Tanlangan tarif uchun karta va summa (HTML) + tugmalar."""
    h = BOT_TOLOV[uid]
    n = narx_hisobla(h["tarif"], h.get("promo"), uid)
    q = [f"📦 <b>{_html(n['nomi'])}</b> ({n['kun']} kun)"]
    if n["promo"]:
        q.append(f"🏷 {_html(n['promo'])}: −{n['foiz']}% (<s>{_html(pul(n['narx']))}</s>)")
    q += [f"💰 To'lanadi: <b>{_html(pul(n['summa']))}</b>", "",
          "1️⃣ Shu kartaga o'tkazing (raqamni bosib nusxalang):",
          f"<code>{_html(karta_korinishi())}</code>" + (f"\n{_html(KARTA_EGASI)}" if KARTA_EGASI else ""), "",
          "2️⃣ O'tkazma chekini (skrinshot) <b>shu chatga rasm qilib</b> yuboring."]
    tugmalar = [[{"text": "🏷 Promokod kiritish", "callback_data": "pk"}] if not n["promo"] else [],
                [{"text": "⬅️ Boshqa tarif", "callback_data": "tl"}, {"text": "✖️ Bekor", "callback_data": "tb"}]]
    return "\n".join(q), [t for t in tugmalar if t]


def bot_tolov_tugmasi(uid, tur, q, chat_id, msg_id):
    """tf:<tarif> / pk / tl / tb / tk tugmalari. Qaytaradi: tugma javobi matni."""
    if tur == "tf" and len(q) == 2 and q[1] in TARIFLAR:
        if _kutilayotgan(uid):
            matn, tug = obuna_xabari(uid)
            tahrirla(chat_id, msg_id, matn, tug)
            return ""
        eski = bot_tolov_holati(uid) or {}
        BOT_TOLOV[uid] = {"tarif": q[1], "promo": eski.get("promo"), "kutish": "chek", "vaqt": time.time(), "msg_id": msg_id}
        try:
            matn, tug = tolov_korsatmasi(uid)
        except ApiXato:  # promokod endi yaroqsiz bo'lsa
            BOT_TOLOV[uid]["promo"] = None
            matn, tug = tolov_korsatmasi(uid)
        tahrirla(chat_id, msg_id, matn, tug, html=True)
        return ""
    if tur == "pk":
        h = bot_tolov_holati(uid)
        if not h:
            return "Avval tarifni tanlang"
        h.update(kutish="promo", vaqt=time.time())
        yubor(uid, "🏷 Promokodni yozing:")
        return ""
    if tur == "tl":
        BOT_TOLOV.pop(uid, None)
        matn, tug = obuna_xabari(uid)
        tahrirla(chat_id, msg_id, matn, tug)
        return ""
    if tur == "tb":
        BOT_TOLOV.pop(uid, None)
        tahrirla(chat_id, msg_id, "To'lov bekor qilindi. Kerak bo'lsa: /obuna")
        return ""
    if tur == "tk":
        try:
            tolov_bekor_qil(uid)
        except ApiXato as e:
            return str(e)
        tahrirla(chat_id, msg_id, "↩️ To'lov bekor qilindi. Qayta to'lash: /obuna")
        return "Bekor qilindi"
    return None


def bot_tolov_xabari(xabar, uid, ism, matn):
    """To'lov jarayonidagi foydalanuvchining xabari (chek rasmi yoki promokod). Ishlansa True."""
    h = bot_tolov_holati(uid)
    if not h:
        return False
    rasmli = bool(xabar.get("photo") or (xabar.get("document") or {}).get("mime_type", "").startswith("image/"))
    if h["kutish"] == "promo" and matn and not matn.startswith("/") and not rasmli:
        kod = matn.strip().upper()
        try:
            p, xato = promo_tekshir(kod, uid)
            if xato:
                raise ApiXato(xato)
            if p[1] == "kun":
                DB.execute("INSERT INTO promo_ishlatish (kod, user_id, sana) VALUES (?,?,?)", (p[0], uid, bugun()))
                tugash = obunani_uzaytir(uid, p[2])
                BOT_TOLOV.pop(uid, None)
                admin_xabar(f"🎁 Promokod {p[0]} ishlatildi: {ism} ({uid}) — +{p[2]} kun, {tugash} gacha")
                yubor(uid, f"🎁 Sovg'a! Obunangizga {p[2]} kun qo'shildi — {tugash} gacha.")
                return True
            h.update(promo=p[0], kutish="chek", vaqt=time.time())
            matn_, tug = tolov_korsatmasi(uid)
            yubor(uid, "✅ Promokod qo'llandi!\n\n" + matn_, tug, html=True)
        except ApiXato as e:
            h.update(kutish="chek")
            yubor(uid, f"❌ {e}\n\nBoshqa kod yozish uchun «🏷 Promokod kiritish» tugmasini qayta bosing yoki chekni yuboring.")
        return True
    if rasmli:
        try:
            rasm = rasm_yukla(xabar)
        except Exception:
            yubor(uid, "Rasmni yuklab bo'lmadi (5 MB dan oshmasin). Qayta yuboring.")
            return True
        if not rasm:
            return False
        try:
            sid = tolov_sorov_yarat(uid, ism, h["tarif"], h.get("promo"), rasm[1])
        except ApiXato as e:
            yubor(uid, f"❌ {e}")
            return True
        BOT_TOLOV.pop(uid, None)
        yubor(uid, f"✅ Chek qabul qilindi (#{sid}). Tekshirilgach shu yerga xabar keladi — odatda bir necha soat ichida.",
              [[{"text": "✖️ To'lovni bekor qilish", "callback_data": "tk"}]])
        return True
    return False


def tarif_matni():
    return "\n".join(f"• {v['nomi']} — {pul(v['narx'])}" for v in TARIFLAR.values())


# ───────────────────────── Telegram ─────────────────────────

def tg(metod, kutish=60, **params):
    so = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{metod}",
        data=json.dumps(params).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(so, timeout=kutish) as r:
        return json.loads(r.read().decode("utf-8"))


def yubor(chat_id, matn, tugmalar=None, html=False):
    matn = matn or "..."
    qismlar = [matn] if html else [matn[i:i + 4000] for i in range(0, len(matn), 4000)]
    for n, qism in enumerate(qismlar):
        params = {"chat_id": chat_id, "text": qism}
        if html:
            params["parse_mode"] = "HTML"
        if tugmalar and n == len(qismlar) - 1:
            params["reply_markup"] = {"inline_keyboard": tugmalar}
        try:
            tg("sendMessage", **params)
        except urllib.error.HTTPError as e:
            if e.code == 403:  # foydalanuvchi botni bloklagan
                return False
            print(f"Xabar yuborilmadi ({chat_id}): {e}")
        except Exception as e:
            print(f"Xabar yuborilmadi ({chat_id}): {e}")
    return True


def tahrirla(chat_id, msg_id, matn, tugmalar=None, html=False):
    params = {"chat_id": chat_id, "message_id": msg_id, "text": matn or "..."}
    if html:
        params["parse_mode"] = "HTML"
    if tugmalar:
        params["reply_markup"] = {"inline_keyboard": tugmalar}
    try:
        tg("editMessageText", **params)
    except urllib.error.HTTPError as e:
        if "not modified" not in e.read().decode("utf-8", "replace"):
            print(f"Tahrirlab bo'lmadi: {e}")
    except Exception as e:
        print(f"Tahrirlab bo'lmadi: {e}")


def fayl_yubor(chat_id, fayl_nomi, baytlar, izoh="",
               turi="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
    chegara = "----shaxsiy" + str(int(time.time() * 1000))
    qismlar = []
    for nom, qiymat in (("chat_id", str(chat_id)), ("caption", izoh)):
        if qiymat:
            qismlar.append(f'--{chegara}\r\nContent-Disposition: form-data; name="{nom}"\r\n\r\n'.encode()
                           + qiymat.encode("utf-8") + b"\r\n")
    qismlar.append(f'--{chegara}\r\nContent-Disposition: form-data; name="document"; filename="{fayl_nomi}"\r\n'
                   f"Content-Type: {turi}\r\n\r\n".encode() + baytlar + b"\r\n")
    qismlar.append(f"--{chegara}--\r\n".encode())
    so = urllib.request.Request(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendDocument", data=b"".join(qismlar),
                                headers={"Content-Type": f"multipart/form-data; boundary={chegara}"})
    try:
        with urllib.request.urlopen(so, timeout=120) as r:
            r.read()
    except Exception as e:
        print(f"Fayl yuborilmadi ({chat_id}): {e}")
        yubor(chat_id, "Faylni yuborishda xatolik bo'ldi. Birozdan keyin qayta urinib ko'ring.")


def excel_yuborish(hid, dan, gacha):
    nom = f"hisobot_{dan}_{gacha}.xlsx" if dan != gacha else f"hisobot_{dan}.xlsx"
    fayl_yubor(hid, nom, excel_hisobot(hid, dan, gacha), f"📊 {dan} — {gacha}")


def fayl_yukla(file_id, chegara=20 * 1024 * 1024):
    f = tg("getFile", file_id=file_id)["result"]
    if f.get("file_size", 0) > chegara:
        raise ValueError("katta")
    with urllib.request.urlopen(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{f['file_path']}", timeout=90) as r:
        return r.read(), f.get("file_path", "").lower()


def rasm_yukla(xabar):
    """Xabardagi rasmni yuklab oladi: (media_type, baytlar) yoki None."""
    file_id, media = None, "image/jpeg"
    if xabar.get("photo"):
        file_id = xabar["photo"][-1]["file_id"]
    elif xabar.get("document", {}).get("mime_type", "") in ("image/jpeg", "image/png", "image/webp"):
        file_id = xabar["document"]["file_id"]
        media = xabar["document"]["mime_type"]
    if not file_id:
        return None
    baytlar, yol = fayl_yukla(file_id, 5 * 1024 * 1024)
    if yol.endswith(".png"):
        media = "image/png"
    elif yol.endswith(".webp"):
        media = "image/webp"
    return media, baytlar


# ───────────────────────── Matnlar ─────────────────────────

YORDAM = """Men sizning shaxsiy hisobchingizman. Menga oddiy tilda yozing:

💸 Xarajat:
• Taksi 25 ming
• Tushlikka 40k ketdi
• Korzinkadan 350 ming, kartadan

💰 Kirim:
• Maosh tushdi 6 mln

👛 Hamyonlar:
• Kartamda 3 mln bor
• Kartadan 500 ming yechdim
• 100$ ni 1 270 000 ga almashtirdim

🤝 Qarzlar:
• Akmalga 200 ming qarz berdim, oy oxirigacha
• Akmal 100 ming qaytardi

📅 Majburiy to'lovlar:
• Har oyning 10-sanasida internetga 120 ming
• Kredit 1.2 mln, har oy 5-sanada, 8 oy qoldi

🎯 Limit:
• Kafega oyiga 500 ming limit qo'y

📸 Chek, bank SMS'i yoki Click/Payme skrinshotini yuboring — o'qib beraman.

❓ Savollar:
• Bu oy qancha sarfladim?
• Pulim qayerga ketyapti?
• Qanday tejasam bo'ladi?

Buyruqlar:
/bugun — bugungi hisobot
/oy — shu oy hisoboti
/hamyonlar — qoldiqlar
/limitlar — limitlar holati
/qarzlar — qarzlar
/tolovlar — majburiy to'lovlar
/excel — shu oy Excel fayli
/sozlamalar — eslatmalarni yoqish/o'chirish
/app — 📱 ilova (grafiklar, tarix, byudjet)
/obuna — ⭐ obuna va to'lov
/yordam — shu yo'riqnoma

Har kuni soat {soat}:00 da kunlik hisobotni o'zim yuboraman."""

YORDAM_ADMIN = """👑 Admin buyruqlari:

/uzaytir ID KUN — obunani uzaytirish (masalan: /uzaytir 123456789 30)
/ochir ID — foydalanuvchini o'chirish (ma'lumotlari saqlanadi)
/foydalanuvchilar — oxirgi 30 ta foydalanuvchi
/statistika — umumiy raqamlar
/xabar MATN — barcha faol foydalanuvchilarga xabar

💳 To'lovlar:
/kutilayotgan — tekshirilmagan to'lovlar
(yangi to'lov chek rasmi bilan o'zi keladi — «✅ Tasdiqlash» ni bosing)

🏷 Promokodlar:
/promo YANGI20 20% 100 2026-12-31 — 20% chegirma, 100 marta, sanagacha
/promo SOVGA7 7kun 50 — 7 kun bepul (sovg'a), 50 marta
/promolar — barcha kodlar va statistikasi
/promo_ochir KOD — o'chirish
/tiklash — zaxira nusxadan bazani tiklash
/admin — shu ro'yxat"""

SOZLAMALAR_ROYXATI = [
    ("kunlik_hisobot", "🌙 Kunlik hisobot"),
    ("haftalik", "📈 Yakshanba: haftalik tahlil"),
    ("tolov_eslatma", "📅 To'lov eslatmalari"),
    ("qarz_eslatma", "🤝 Qarz muddati eslatmasi"),
]


def sozlamalar_tugmalari(hid):
    return [[{"text": ("✅ " if sozlama(hid, k, "1") == "1" else "❌ ") + nom, "callback_data": f"s:{k}"}]
            for k, nom in SOZLAMALAR_ROYXATI]


# ───────────────────────── Buyruqlar ─────────────────────────

def admin_buyruq(user_id, matn):
    q = matn.split(maxsplit=2)
    b = q[0].lower().split("@")[0]

    if b == "/admin":
        return YORDAM_ADMIN

    if b in ("/promo", "/promolar", "/promo_ochir"):
        return promo_buyruq(matn)

    if b == "/kutilayotgan":
        t, tugmalar = kutilayotganlar_matni()
        yubor(user_id, t, tugmalar)
        return ""

    if b == "/uzaytir":
        q = matn.split()
        if len(q) < 3 or not q[1].isdigit() or not q[2].isdigit():
            return "Foydalanish: /uzaytir 123456789 30"
        uid, kun = int(q[1]), int(q[2])
        r = foydalanuvchi_qatori(uid)
        if not r:
            return "Bunday foydalanuvchi topilmadi. U avval botga /start yozishi kerak."
        boshlanish = max(hozir().date(), date.fromisoformat(r[4]) if r[4] else hozir().date())
        tugash = (boshlanish + timedelta(days=kun)).isoformat()
        DB.execute("UPDATE foydalanuvchilar SET tugash=?, faol=1 WHERE user_id=?", (tugash, uid))
        DB.commit()
        yubor(uid, f"✅ Obunangiz {tugash} gacha uzaytirildi. Rahmat!")
        return f"✅ {r[1]} ({uid}) obunasi {tugash} gacha uzaytirildi."

    if b == "/ochir":
        q = matn.split()
        if len(q) < 2 or not q[1].isdigit():
            return "Foydalanish: /ochir 123456789"
        DB.execute("UPDATE foydalanuvchilar SET faol=0 WHERE user_id=?", (int(q[1]),))
        DB.commit()
        return f"⛔ {q[1]} o'chirildi (ma'lumotlari saqlanadi). Qayta yoqish: /uzaytir {q[1]} 30"

    if b == "/foydalanuvchilar":
        r = DB.execute("SELECT user_id, ism, username, qoshilgan, tugash, oxirgi FROM foydalanuvchilar "
                       "ORDER BY qoshilgan DESC, rowid DESC LIMIT 30").fetchall()
        if not r:
            return "Hali foydalanuvchi yo'q."
        q = ["👥 Oxirgi foydalanuvchilar:", ""]
        for uid, ism, un, qosh, tug, ox in r:
            belgi = {"ok": "✅", "muddat": "⏰", "ochiq": "⛔"}.get(holat(uid), "❔")
            q.append(f"{belgi} {ism}" + (f" @{un}" if un else "") + f" — {uid}\n    {qosh} dan, obuna {tug}, oxirgi {ox}")
        return "\n".join(q)

    if b == "/statistika":
        jami = DB.execute("SELECT COUNT(*) FROM foydalanuvchilar").fetchone()[0]
        h7 = (hozir().date() - timedelta(days=7)).isoformat()
        faol7 = DB.execute("SELECT COUNT(*) FROM foydalanuvchilar WHERE oxirgi>=?", (h7,)).fetchone()[0]
        yangi7 = DB.execute("SELECT COUNT(*) FROM foydalanuvchilar WHERE qoshilgan>=?", (h7,)).fetchone()[0]
        amal_ok = DB.execute("SELECT COUNT(*) FROM foydalanuvchilar WHERE faol=1 AND tugash>=?", (bugun(),)).fetchone()[0]
        yozuv = DB.execute("SELECT COUNT(*), SUM(manba='tez') FROM amallar WHERE sana>=?", (h7,)).fetchone()
        return (f"📊 Statistika\n\nJami foydalanuvchi: {jami}\nObunasi amal qilmoqda: {amal_ok}\n"
                f"Oxirgi 7 kunda faol: {faol7}\nOxirgi 7 kunda yangi: {yangi7}\n"
                f"Oxirgi 7 kunda yozuvlar: {yozuv[0]} (shundan AI'siz: {yozuv[1] or 0})")

    if b == "/xabar":
        if len(q) < 2:
            return "Foydalanish: /xabar Matn (barcha faol foydalanuvchilarga boradi)"
        matn_ = matn.split(maxsplit=1)[1]
        idlar = [r[0] for r in DB.execute("SELECT user_id FROM foydalanuvchilar WHERE faol=1").fetchall()]
        yetdi = 0
        for uid in idlar:
            if yubor(uid, matn_):
                yetdi += 1
            time.sleep(0.05)  # Telegram cheklovi: sekundiga ~30 xabar
        return f"📨 Xabar {yetdi} / {len(idlar)} kishiga yuborildi."

    return None


def foydalanuvchi_buyruq(hid, matn):
    b = matn.split()[0].lower().split("@")[0]
    if b == "/bugun":
        return hisobot_matni(hid, bugun(), bugun(), f"📊 Bugun ({bugun()})"), None
    if b == "/oy":
        dan, gacha = oy_chegaralari()
        return hisobot_matni(hid, dan, gacha, f"📊 Shu oy ({dan} — {gacha})"), None
    if b == "/hamyonlar":
        return hamyonlar_matni(hid), None
    if b == "/limitlar":
        return limitlar_matni(hid), None
    if b == "/qarzlar":
        return qarzlar_matni(hid), None
    if b == "/tolovlar":
        return tolovlar_matni(hid), None
    if b == "/sozlamalar":
        return "⚙️ Sozlamalar (bosib yoqing/o'chiring):", sozlamalar_tugmalari(hid)
    if b == "/excel":
        dan, gacha = oy_chegaralari(matn)
        excel_yuborish(hid, dan, gacha)
        return "", None
    return None


# ───────────────────────── Tugmalar ─────────────────────────

def tugma_bosildi(cb):
    uid = cb["from"]["id"]
    data = cb.get("data", "")
    msg = cb.get("message") or {}
    chat_id, msg_id = msg.get("chat", {}).get("id", uid), msg.get("message_id")
    javob = ""
    try:
        q = data.split(":")
        tur = q[0]
        if tur in ("ok", "rad") and len(q) == 2:
            if uid not in ADMINLAR:
                javob = "Faqat admin uchun"
                return
            javob, qoshimcha = tolov_qarori(uid, butun(q[1], 0), tur == "ok")
            if qoshimcha and msg_id:
                eski = msg.get("caption") or msg.get("text") or ""
                metod = "editMessageCaption" if msg.get("photo") else "editMessageText"
                try:
                    tg(metod, chat_id=chat_id, message_id=msg_id, **({"caption": (eski + qoshimcha)[:1024]}
                       if metod == "editMessageCaption" else {"text": (eski + qoshimcha)[:4000]}))
                except Exception as e:
                    print(f"Xabarni yangilab bo'lmadi: {e}")
            return
        if tur in ("tf", "pk", "tl", "tb", "tk") and holat(uid) in ("ok", "muddat"):
            j = bot_tolov_tugmasi(uid, tur, q, chat_id, msg_id)
            if j is not None:
                javob = j
                return
        if holat(uid) != "ok":
            javob = "Obuna faol emas"
            return
        if tur == "s" and len(q) == 2:
            yangi = "0" if sozlama(uid, q[1], "1") == "1" else "1"
            sozlama_yoz(uid, q[1], yangi)
            tahrirla(chat_id, msg_id, "⚙️ Sozlamalar (bosib yoqing/o'chiring):", sozlamalar_tugmalari(uid))
            return
        if tur in ("tp", "to") and len(q) == 3:
            tid, oy = int(q[1]), q[2]
            if tur == "tp":
                matn, ogoh = tolovni_bajar(uid, tid, oy)
                tahrirla(chat_id, msg_id, matn + (f"\n\n{ogoh}" if ogoh else ""))
            else:
                t = DB.execute("SELECT nomi FROM tolovlar WHERE id=? AND hisob_id=?", (tid, uid)).fetchone()
                if t:
                    DB.execute("INSERT OR IGNORE INTO tolov_holati (tolov_id, oy, holat) VALUES (?,?,'otkazildi')",
                               (tid, oy))
                    DB.commit()
                    tahrirla(chat_id, msg_id, f"⏭ «{t[0]}» {oy} oyi uchun o'tkazib yuborildi. Boshqa eslatmayman.")
            return
        aid = int(q[1]) if len(q) > 1 and q[1].isdigit() else 0
        a = amal_qatori(uid, aid)
        if not a:
            javob = "Yozuv topilmadi (o'chirilgan bo'lishi mumkin)"
            return
        if tur == "x":
            yozuvni_ochir(uid, "amallar", aid)
            tahrirla(chat_id, msg_id, f"↩️ Bekor qilindi: {pul(a[3], a[4])}" + (f" — {a[7]}" if a[7] else ""))
        elif tur == "t":
            tlar = toifalar(uid, a[2] if a[2] in ("xarajat", "kirim") else "xarajat")
            tugmalar, qator = [], []
            for t in tlar:
                qator.append({"text": toifa_nomi(t), "callback_data": f"ts:{aid}:{t[0]}"})
                if len(qator) == 2:
                    tugmalar.append(qator)
                    qator = []
            if qator:
                tugmalar.append(qator)
            tahrirla(chat_id, msg_id, yozuv_matni(uid, aid) + "\n\nQaysi toifa?", tugmalar)
        elif tur == "ts" and len(q) == 3:
            t = toifa_qatori(uid, int(q[2]))
            if t:
                DB.execute("UPDATE amallar SET toifa_id=? WHERE id=?", (t[0], aid))
                DB.commit()
                soz = re.findall(r"[a-zа-яёўқғҳ']+", kalit_yasa(a[7] or ""))
                if soz and a[2] == "xarajat":
                    soz_orgat(uid, soz[0], t[0])
                tahrirla(chat_id, msg_id, yozuv_matni(uid, aid, limit_tekshir(uid, t[0], a[1]))
                         + ("\n\n💡 Eslab qoldim: keyingi safar o'zim shu toifaga yozaman." if soz else ""),
                         yozuv_tugmalari(aid))
        elif tur == "h":
            hlar = [h for h in hamyonlar(uid) if h[2] == a[4]]
            tugmalar = [[{"text": ("• " if h[0] == a[6] else "") + h[1], "callback_data": f"hs:{aid}:{h[0]}"}] for h in hlar]
            tahrirla(chat_id, msg_id, yozuv_matni(uid, aid) + "\n\nQaysi hamyondan?", tugmalar)
        elif tur == "hs" and len(q) == 3:
            h = hamyon_qatori(uid, int(q[2]))
            if h and h[2] == a[4]:
                DB.execute("UPDATE amallar SET hamyon_id=? WHERE id=?", (h[0], aid))
                DB.commit()
            tahrirla(chat_id, msg_id, yozuv_matni(uid, aid), yozuv_tugmalari(aid))
    except Exception as e:
        traceback.print_exc()
        javob = f"Xatolik: {e}"
    finally:
        try:
            tg("answerCallbackQuery", callback_query_id=cb["id"], text=javob[:190])
        except Exception:
            pass


# ───────────────────────── Xabarlarni ishlash ─────────────────────────

def xabarni_ishla(xabar):
    if xabar["chat"].get("type") != "private":
        return
    uid = xabar["chat"]["id"]
    kimdan = xabar.get("from", {})
    ism = kimdan.get("first_name", "") or "Do'stim"
    matn = (xabar.get("text") or xabar.get("caption") or "").strip()
    admin = uid in ADMINLAR
    hujjat = xabar.get("document") or {}

    # Bazani tiklash (faqat admin)
    if admin and matn.lower().startswith("/tiklash"):
        if not hujjat:
            return yubor(uid, "Bazani tiklash: zaxira .db faylini shu chatga FAYL sifatida yuboring va izohiga "
                              "/tiklash deb yozing.\n\n⚠️ Hozirgi barcha ma'lumotlar o'sha fayldagisi bilan almashtiriladi "
                              "(hozirgi holatning nusxasi avtomatik saqlab qo'yiladi).")
        yubor(uid, "⏳ Baza tiklanmoqda...")
        try:
            return yubor(uid, bazani_tikla(fayl_yukla(hujjat["file_id"])[0]))
        except Exception as e:
            traceback.print_exc()
            return yubor(uid, f"Tiklab bo'lmadi: {e}")

    if admin and matn.startswith("/"):
        j = admin_buyruq(uid, matn)
        if j is not None:
            return yubor(uid, j) if j else None

    h = holat(uid)
    if h == "yoq":
        tugash = royxatdan_otkaz(uid, ism, kimdan.get("username", ""))
        yubor(uid, f"Assalomu alaykum, {ism}! 👋\n\n"
                   f"Men — {BOT_NOMI}. Pulingiz qayerga ketayotganini kuzatib, tejashga yordam beraman.\n\n"
                   f"🎁 {SINOV_KUNI} kun bepul: {tugash} gacha.\n\n"
                   "Boshlash uchun birinchi xarajatingizni yozing, masalan:\n• Taksi 25 ming\n• Tushlikka 40k\n\n"
                   "Barcha imkoniyatlar: /yordam")
        if ADMINLAR:
            admin_xabar(f"🆕 Yangi foydalanuvchi: {ism}" + (f" @{kimdan['username']}" if kimdan.get("username") else "")
                        + f" (ID: {uid})")
        if not matn or matn.startswith("/"):
            return
        h = "ok"
    if h in ("ok", "muddat") and bot_tolov_xabari(xabar, uid, ism, matn):
        return
    if h != "ok":
        if h == "muddat":
            m_, t_ = obuna_xabari(uid, "⏰ Obuna muddati tugagan. Ma'lumotlaringiz saqlanib turibdi.")
            return yubor(uid, m_, t_)
        return yubor(uid, "⛔ Hisobingiz o'chirilgan. Administrator bilan bog'laning.")

    DB.execute("UPDATE foydalanuvchilar SET oxirgi=? WHERE user_id=?", (bugun(), uid))
    DB.commit()

    if matn.startswith("/"):
        b = matn.split()[0].lower().split("@")[0]
        if b in ("/app", "/ilova"):
            return ilova_tugmasi(uid)
        if b == "/obuna":
            m_, t_ = obuna_xabari(uid)
            return yubor(uid, m_, t_)
        if b in ("/start", "/yordam", "/help"):
            r = foydalanuvchi_qatori(uid)
            t = YORDAM.format(soat=HISOBOT_SOATI) + (f"\n\nObuna: {r[4]} gacha." if r and r[4] else "")
            if admin:
                t += "\n\n👑 Admin buyruqlari: /admin"
            return yubor(uid, t)
        j = foydalanuvchi_buyruq(uid, matn)
        if j is not None:
            return yubor(uid, j[0], j[1]) if j[0] else None
        return yubor(uid, "Bunday buyruq yo'q. /yordam")

    # Oddiy xarajat — AI'siz
    if not xabar.get("photo") and not hujjat:
        t = tez_ajrat(uid, matn)
        # "internet 120 ming" — ro'yxatdagi majburiy to'lov bo'lsa, uni "to'landi" deb belgilaymiz
        tl = tolov_top(uid, t["soz"]) if t else None
        if tl and tl[3] == "UZS" and not tolov_holati_ol(tl[0], joriy_oy()):
            javob, ogoh = tolovni_bajar(uid, tl[0], summa=t["summa"])
            javob += f"\n\n{ogoh}" if ogoh else ""
            TARIX.setdefault(uid, []).extend([{"role": "user", "content": matn}, {"role": "assistant", "content": javob}])
            return yubor(uid, javob)
        if t:
            hm = hamyon_top(uid, valyuta="UZS")
            aid = amal_yoz(uid, "xarajat", t["summa"], "UZS", t["toifa_id"], hm[0] if hm else None, t["izoh"],
                           manba="tez")
            javob = yozuv_matni(uid, aid, limit_tekshir(uid, t["toifa_id"], bugun()))
            TARIX.setdefault(uid, []).extend([{"role": "user", "content": matn},
                                              {"role": "assistant", "content": f"{javob} [yozuv ID {aid}]"}])
            del TARIX[uid][:-12]
            return yubor(uid, javob, yozuv_tugmalari(aid))

    rasm = None
    if xabar.get("photo") or hujjat:
        try:
            rasm = rasm_yukla(xabar)
        except ValueError:
            return yubor(uid, "Rasm juda katta (5 MB dan oshmasin). Kichikroq qilib yuboring.")
        except Exception as e:
            print(f"Rasm yuklanmadi: {e}")
            return yubor(uid, "Rasmni yuklab bo'lmadi, qayta yuboring.")
        if not rasm:
            return yubor(uid, "Rasm (JPG/PNG) va matnni tushunaman.")

    if not matn and not rasm:
        if xabar.get("voice") or xabar.get("audio"):
            return yubor(uid, "🎤 Ovozli xabarlar keyingi versiyada qo'shiladi. Hozircha yozib yuboring ✍️")
        return yubor(uid, "Hozircha matn va rasmlarni tushunaman. Iltimos, yozib yuboring ✍️")

    try:
        tg("sendChatAction", chat_id=uid, action="typing")
    except Exception:
        pass
    try:
        javob, navbat = javob_ol(uid, ism, matn, rasm)
        yubor(uid, javob)
        for dan, gacha in navbat[:3]:
            excel_yuborish(uid, dan, gacha)
    except Exception as e:
        print(f"Xatolik: {e}")
        yubor(uid, "Kechirasiz, xatolik yuz berdi. Birozdan keyin qayta urinib ko'ring.")


# ───────────────────────── Kunlik ishlar ─────────────────────────

def faol_foydalanuvchilar():
    return [r[0] for r in DB.execute("SELECT user_id FROM foydalanuvchilar WHERE faol=1").fetchall()
            if holat(r[0]) == "ok"]


def ertalabki_eslatmalar():
    """To'lov kuni va qarz muddati eslatmalari (ESLATMA_SOATI dan keyin, har biri bir marta)."""
    h = hozir().date()
    kun = h.isoformat()
    for uid in faol_foydalanuvchilar():
        try:
            if sozlama(uid, "tolov_eslatma", "1") == "1":
                for tid, nomi, summa, val, tkun, _, _, qolgan, _ in tolovlar(uid):
                    for oy in {h.strftime("%Y-%m"), (h + timedelta(days=1)).strftime("%Y-%m"),
                               (h.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")}:
                        muddat = date.fromisoformat(oy_kuni(oy, tkun))
                        if tolov_holati_ol(tid, oy):
                            continue
                        qoldi = (muddat - h).days
                        if qoldi == 1:
                            sarlavha = f"📅 Ertaga to'lov: {nomi}"
                        elif qoldi == 0:
                            sarlavha = f"📅 Bugun to'lov kuni: {nomi}"
                        elif qoldi == -3:
                            sarlavha = f"⚠️ To'lov 3 kun kechikdi: {nomi}"
                        else:
                            continue
                        if muddat < date.fromisoformat(
                                (DB.execute("SELECT qoshilgan FROM tolovlar WHERE id=?", (tid,)).fetchone()[0] or kun)):
                            continue  # to'lov qo'shilishidan oldingi muddatlar uchun eslatmaymiz
                        if bir_marta(f"tolov:{tid}:{oy}:{qoldi}"):
                            yubor(uid, f"{sarlavha}\n{pul(summa, val)}, {muddat.isoformat()}"
                                       + (f"\nQolgan to'lovlar: {qolgan} ta" if qolgan else ""),
                                  [[{"text": "✅ To'landi", "callback_data": f"tp:{tid}:{oy}"},
                                    {"text": "⏭ Bu oy emas", "callback_data": f"to:{tid}:{oy}"}]])
            if sozlama(uid, "qarz_eslatma", "1") == "1":
                for x in qarz_qoldiqlari(uid):
                    if not x["muddat"]:
                        continue
                    qoldi = (date.fromisoformat(x["muddat"]) - h).days
                    if qoldi not in (1, 0, -3):
                        continue
                    if not bir_marta(f"qarz:{uid}:{kalit_yasa(x['kim'])}:{x['valyuta']}:{x['muddat']}:{qoldi}"):
                        continue
                    qachon = {1: "ertaga", 0: "bugun", -3: "3 kun oldin"}[qoldi]
                    if x["qoldiq"] > 0:
                        yubor(uid, f"🤝 {x['kim']} sizga {pul(x['qoldiq'], x['valyuta'])} qarzdor — qaytarish muddati "
                                   f"{qachon} ({x['muddat']}).")
                    else:
                        yubor(uid, f"🤝 Siz {x['kim']}ga {pul(-x['qoldiq'], x['valyuta'])} qarzdorsiz — qaytarish muddati "
                                   f"{qachon} ({x['muddat']}).")
        except Exception:
            traceback.print_exc()


def kechki_hisobotlar():
    h = hozir()
    kun = h.date().isoformat()

    # Obuna eslatmalari
    for uid, tugash in DB.execute("SELECT user_id, tugash FROM foydalanuvchilar WHERE faol=1 AND tugash IS NOT NULL "
                                  "AND tugash >= ?", ((h.date() - timedelta(days=1)).isoformat(),)).fetchall():
        if uid in ADMINLAR:
            continue
        qoldi = (date.fromisoformat(tugash) - h.date()).days
        if qoldi in (3, 1) and bir_marta(f"obuna:{uid}:{tugash}:{qoldi}"):
            m_, t_ = obuna_xabari(uid, f"⏰ Obunangiz {qoldi} kundan keyin ({tugash}) tugaydi.")
            yubor(uid, m_, t_)
        elif qoldi < 0 and bir_marta(f"obuna:{uid}:{tugash}:tugadi"):
            m_, t_ = obuna_xabari(uid, "⛔ Obuna muddati tugadi. Ma'lumotlaringiz saqlanib turibdi.")
            yubor(uid, m_, t_)
            admin_xabar(f"⛔ Obunasi tugadi: {uid}. Uzaytirish: /uzaytir {uid} {OBUNA_KUNI}")

    for uid in faol_foydalanuvchilar():
        if not bir_marta(f"hisobot:{uid}:{kun}"):
            continue
        try:
            qismlar = []
            if sozlama(uid, "kunlik_hisobot", "1") == "1":
                bor = DB.execute("SELECT COUNT(*) FROM amallar WHERE hisob_id=? AND sana=?", (uid, kun)).fetchone()[0]
                if bor:
                    qismlar.append(hisobot_matni(uid, kun, kun, f"🌙 Bugungi hisobot ({kun})"))
                    lim = [x for x in limitlar_holati(uid) if x["limit"] and x["foiz"] >= 80]
                    if lim:
                        qismlar.append("🎯 Limitga yaqin:\n" + "\n".join(
                            f"• {x['toifa']}: {x['foiz']}% ({pul(x['qoldi'])} qoldi)" for x in lim))
                else:
                    oxirgi = DB.execute("SELECT MAX(sana) FROM amallar WHERE hisob_id=?", (uid,)).fetchone()[0]
                    # 3 kundan ortiq yozmagan odamni har kuni bezovta qilmaymiz
                    if not oxirgi or (h.date() - date.fromisoformat(oxirgi)).days <= 3:
                        qismlar.append("🌙 Bugun hali hech narsa yozilmadi. Bugungi xarajatlarni yozib qo'yasizmi? "
                                       "Masalan: «tushlik 40 ming, taksi 25 ming»")
            if h.weekday() == 6 and sozlama(uid, "haftalik", "1") == "1":
                t = haftalik_tahlil(uid)
                if t:
                    qismlar.append(t)
            if qismlar:
                yubor(uid, "\n\n".join(qismlar))
            time.sleep(0.05)
        except Exception:
            traceback.print_exc()

    if ZAXIRA and ADMINLAR and bir_marta(f"zaxira:{kun}"):
        try:
            baytlar = baza_nusxasi()
            for a in ADMINLAR:
                fayl_yubor(a, f"shaxsiy_{kun}.db", baytlar,
                           f"💾 Zaxira nusxa ({kun}). Saqlab qo'ying. Tiklash: faylni \"/tiklash\" izohi bilan yuboring.",
                           turi="application/octet-stream")
        except Exception:
            traceback.print_exc()


def rejali_ishlar():
    """Fon oqimi: har daqiqada eslatma va hisobot vaqtini tekshiradi."""
    while True:
        try:
            h = hozir()
            if h.hour >= ESLATMA_SOATI and bir_marta(f"ertalab:{h.date().isoformat()}"):
                ertalabki_eslatmalar()
            if h.hour >= HISOBOT_SOATI and bir_marta(f"kechqurun:{h.date().isoformat()}"):
                kechki_hisobotlar()
        except Exception:
            traceback.print_exc()
        finally:
            tranzaksiyani_yop()
        time.sleep(60)


# ───────────────────────── Zaxira nusxa va tiklash ─────────────────────────

def baza_nusxasi():
    vaqtinchalik = os.path.join(DATA_DIR, f".nusxa_{int(time.time() * 1000)}.db")
    try:
        manzil = sqlite3.connect(vaqtinchalik)
        DB.ulanish().backup(manzil)
        manzil.close()
        with open(vaqtinchalik, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(vaqtinchalik)
        except OSError:
            pass


def bazani_tikla(baytlar):
    if not baytlar.startswith(b"SQLite format 3"):
        return "Bu fayl baza emas. Botdan kelgan shaxsiy_....db faylini yuboring."
    vaqtinchalik = os.path.join(DATA_DIR, f".tiklash_{int(time.time() * 1000)}.db")
    with open(vaqtinchalik, "wb") as f:
        f.write(baytlar)
    try:
        manba = sqlite3.connect(vaqtinchalik)
        jadvallar = {r[0] for r in manba.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "foydalanuvchilar" not in jadvallar or "hamyonlar" not in jadvallar:
            manba.close()
            return "Faylda Shaxsiy Hisobchi bazasi topilmadi (bu do'kon botining bazasi bo'lishi mumkin)."
        eski = os.path.join(DATA_DIR, f"shaxsiy_tiklashdan_oldin_{hozir().strftime('%Y%m%d_%H%M%S')}.db")
        with open(eski, "wb") as f:
            f.write(baza_nusxasi())
        manba.backup(DB.ulanish())
        manba.close()
        baza_tayyorla()
        TARIX.clear()
        n = DB.execute("SELECT COUNT(*) FROM amallar").fetchone()[0]
        u = DB.execute("SELECT COUNT(*) FROM foydalanuvchilar").fetchone()[0]
        return f"✅ Baza tiklandi: {u} ta foydalanuvchi, {n} ta yozuv.\nOldingi holat ham saqlab qo'yildi: {os.path.basename(eski)}"
    finally:
        try:
            os.remove(vaqtinchalik)
        except OSError:
            pass


# ───────────────────────── Bir vaqtda ko'p odamga xizmat ─────────────────────────

class Navbat:
    """Har bir foydalanuvchining xabarlari ketma-ket, turli foydalanuvchilarniki parallel ishlanadi."""

    def __init__(self, parallel):
        self.sem = threading.Semaphore(parallel)
        self.qulf = threading.Lock()
        self.navbatlar = {}

    def qosh(self, kalit, fn, *args):
        with self.qulf:
            q = self.navbatlar.get(kalit)
            if q is not None:
                q.append((fn, args))
                return
            self.navbatlar[kalit] = deque([(fn, args)])
        threading.Thread(target=self._ishla, args=(kalit,), daemon=True).start()

    def _ishla(self, kalit):
        while True:
            with self.qulf:
                q = self.navbatlar[kalit]
                if not q:
                    del self.navbatlar[kalit]
                    return
                fn, args = q.popleft()
            with self.sem:
                try:
                    fn(*args)
                except Exception:
                    traceback.print_exc()
                finally:
                    tranzaksiyani_yop()


# ───────────────────────── Asosiy sikl ─────────────────────────

def main():
    try:
        men = tg("getMe")["result"]
    except urllib.error.HTTPError as e:
        toxta(f"TELEGRAM_TOKEN noto'g'ri (Telegram javobi: {e.code}). Sozlamalarni tekshiring.")
    except Exception as e:
        toxta(f"Telegram'ga ulanib bo'lmadi: {e}\nInternetni tekshiring.")
    try:
        tg("setMyCommands", commands=[
            {"command": "bugun", "description": "Bugungi hisobot"},
            {"command": "oy", "description": "Shu oy hisoboti"},
            {"command": "hamyonlar", "description": "Hamyonlar qoldig'i"},
            {"command": "limitlar", "description": "Limitlar holati"},
            {"command": "qarzlar", "description": "Qarzlar"},
            {"command": "tolovlar", "description": "Majburiy to'lovlar"},
            {"command": "excel", "description": "Excel hisobot"},
            {"command": "sozlamalar", "description": "Eslatmalar sozlamasi"},
            {"command": "app", "description": "📱 Ilovani ochish"},
            {"command": "obuna", "description": "⭐ Obuna va to'lov"},
            {"command": "yordam", "description": "Yo'riqnoma"},
        ])
    except Exception:
        pass
    port = PORT or butun(os.environ.get("WEB_PORT"), 0) or (8080 if os.environ.get("RAILWAY_ENVIRONMENT") else 0)
    if port:
        veb_server_ishga_tushir(port)
    if WEBAPP_URL:
        try:
            tg("setChatMenuButton", menu_button={"type": "web_app", "text": "Ilova",
                                                 "web_app": {"url": WEBAPP_URL + "/app"}})
        except Exception as e:
            print(f"   Menyu tugmasini o'rnatib bo'lmadi: {e}")
    hajmsiz = SERVERDA and not (S.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"))
    if hajmsiz:
        print("   ⚠️⚠️  DIQQAT: serverda doimiy disk (Volume) ulanmagan! Har yangilanishda baza O'CHIB KETADI.")
    if SERVERDA:
        admin_xabar(f"🚀 {BOT_NOMI} serverda ishga tushdi (versiya {VERSIYA})."
                    + ("\n📱 Ilova tayyor: pastdagi «Ilova» tugmasini bosing." if WEBAPP_URL else
                       "\n📱 Ilova uchun Railway'da domen yarating (Settings → Networking → Generate Domain).")
                    + ("\n\n⚠️ DIQQAT: doimiy disk (Volume) ulanmagan — yangilanishda ma'lumotlar o'chib ketadi! "
                       "Railway'da Volume qo'shing." if hajmsiz else ""))
    print(f"✅ {BOT_NOMI} ishga tushdi: @{men['username']}  (versiya {VERSIYA})")
    print(f"   Model: {MODEL} | Adminlar: {', '.join(map(str, ADMINLAR)) or 'belgilanmagan'} | "
          f"Eslatmalar: {ESLATMA_SOATI}:00 | Kunlik hisobot: {HISOBOT_SOATI}:00 | Sinov: {SINOV_KUNI} kun")
    if not ADMINLAR:
        print("   ⚠️  ADMIN_ID belgilanmagan. Botga /start yozing, ID raqamingizni sozlamalarga qo'ying.")
    print("   To'xtatish uchun bu oynani yoping (yoki Ctrl+C).\n")

    threading.Thread(target=rejali_ishlar, daemon=True).start()
    navbat = Navbat(PARALLEL)
    offset = 0
    while True:
        try:
            yangilar = tg("getUpdates", kutish=40, offset=offset, timeout=25,
                          allowed_updates=["message", "callback_query"])
            for u in yangilar.get("result", []):
                offset = u["update_id"] + 1
                if "message" in u:
                    navbat.qosh(u["message"]["chat"]["id"], xabarni_ishla, u["message"])
                elif "callback_query" in u:
                    navbat.qosh(u["callback_query"]["from"]["id"], tugma_bosildi, u["callback_query"])
        except KeyboardInterrupt:
            print("Bot to'xtatildi.")
            break
        except urllib.error.HTTPError as e:
            if e.code == 409:
                print("❌ DIQQAT: shu bot boshqa joyda ham ishlab turibdi! Botni faqat BITTA joydan ishga tushiring.")
                time.sleep(10)
            else:
                print(f"Ulanishda muammo: {e}. 5 soniyadan keyin qayta urinaman...")
                time.sleep(5)
        except Exception as e:
            print(f"Ulanishda muammo: {e}. 5 soniyadan keyin qayta urinaman...")
            time.sleep(5)


if __name__ == "__main__":
    main()
