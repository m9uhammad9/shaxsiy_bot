import asyncio, os, re, sqlite3
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

import billiard

TOKEN = os.environ["BOT_TOKEN"]
OWNER = int(os.getenv("OWNER_ID", "6328362853"))
TZ = ZoneInfo("Asia/Tashkent")

db = sqlite3.connect(os.getenv("DB_PATH", "data.db"))
db.executescript("""
CREATE TABLE IF NOT EXISTS money(id INTEGER PRIMARY KEY, day TEXT, amount INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, day TEXT, time TEXT, text TEXT, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS habits(id INTEGER PRIMARY KEY, time TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
""")

def q(sql, *args):
    with db:
        return db.execute(sql, args).fetchall()

def get(key, default=""):
    r = q("SELECT value FROM settings WHERE key=?", key)
    return r[0][0] if r else default

def put(key, value):
    q("INSERT OR REPLACE INTO settings VALUES(?,?)", key, value)

def today():
    return datetime.now(TZ).strftime("%Y-%m-%d")

def fmt(n):
    return f"{n:,}".replace(",", " ") + " so'm"

def report(prefix, title):
    rows = q("SELECT amount, note FROM money WHERE day LIKE ?", prefix + "%")
    out = sum(-a for a, _ in rows if a < 0)
    inc = sum(a for a, _ in rows if a > 0)
    lines = [f"💰 {title}", f"Chiqim: {fmt(out)}", f"Kirim: {fmt(inc)}"]
    lines += [f"• {n}: {fmt(-a)}" for a, n in rows if a < 0][-20:]
    return "\n".join(lines)

def plan():
    day = today()
    # har kungi ishlarni bugunga bir marta qo'shish
    for hid, t, text in q("SELECT id, time, text FROM habits"):
        if not q("SELECT 1 FROM tasks WHERE day=? AND time=? AND text=?", day, t, text):
            q("INSERT INTO tasks(day,time,text) VALUES(?,?,?)", day, t, text)
    rows = q("SELECT id, time, text, done FROM tasks WHERE day=? OR (day<? AND done=0) ORDER BY time", day, day)
    lines = [f"📋 Bugungi reja ({day})"]
    lines += [f"{'✅' if d else '▫️'} {i}. {t} {x}".replace("  ", " ") for i, t, x, d in rows]
    if not rows:
        lines.append("Hali vazifa yo'q. Masalan: v 09:00 sport")
    return "\n".join(lines)

kb = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
    [KeyboardButton(text="📋 Reja"), KeyboardButton(text="💰 Bugun")],
    [KeyboardButton(text="📊 Oy"), KeyboardButton(text="↩️ Oxirgisini o'chirish")],
    [KeyboardButton(text="🎱 Bilyard")],
])

HELP = """Xarajat: 25000 tushlik  yoki  25 ming taksi
Kirim: +3000000 oylik
Vazifa: v 09:00 sport  (vaqt ixtiyoriy)
Har kungi ish: h 06:30 yugurish
Har kungi ishni bekor qilish: /stop yugurish
Bajarildi: ok 3
Ertalabki reja vaqti: /vaqt 07:00
Do'st bilan bilyard: 🎱 Bilyard"""

dp = Dispatcher()
dp.message.filter(F.from_user.id == OWNER)  # faqat siz uchun

@dp.message(Command("start", "help"))
async def start(m: Message):
    await m.answer(HELP, reply_markup=kb)

@dp.message(Command("vaqt"))
async def set_time(m: Message, command: CommandObject):
    try:
        t = datetime.strptime((command.args or "").strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        return await m.answer("Format: /vaqt 07:00")
    put("time", t)
    await m.answer(f"Reja har kuni {t} da keladi.")

@dp.message(Command("stop"))
async def stop_habit(m: Message, command: CommandObject):
    name = (command.args or "").strip()
    q("DELETE FROM habits WHERE text=?", name)
    q("DELETE FROM tasks WHERE text=? AND done=0", name)
    await m.answer("O'chirildi.")

@dp.message(F.text == "📋 Reja")
async def show_plan(m: Message):
    await m.answer(plan())

@dp.message(F.text == "💰 Bugun")
async def show_day(m: Message):
    await m.answer(report(today(), "Bugun"))

@dp.message(F.text == "📊 Oy")
async def show_month(m: Message):
    await m.answer(report(today()[:7], "Shu oy"))

@dp.message(F.text == "↩️ Oxirgisini o'chirish")
async def undo(m: Message):
    r = q("SELECT id, amount, note FROM money ORDER BY id DESC LIMIT 1")
    if not r:
        return await m.answer("Yozuv yo'q.")
    q("DELETE FROM money WHERE id=?", r[0][0])
    await m.answer(f"O'chirildi: {r[0][2]} {fmt(abs(r[0][1]))}")

@dp.message(F.text == "🎱 Bilyard")
async def show_billiard(m: Message):
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN")
    if not domain:
        return await m.answer("Bilyard uchun Railway'da servisga domen ulash kerak.")
    code = billiard.new_code()
    lines, buttons = ["Zal tayyor, ikkita stol bor. Do'stingizga stol havolasini yuboring:"], []
    for n in (1, 2):
        url = f"https://{domain}/?room={code}&stol={n}"
        share = "https://t.me/share/url?" + urlencode({"url": url, "text": "Bilyard o'ynaymizmi?"})
        lines.append(f"{n}-stol: {url}")
        buttons.append([InlineKeyboardButton(text=f"🎱 {n}-stol", web_app=WebAppInfo(url=url)),
                        InlineKeyboardButton(text="👥 Yuborish", url=share)])
    await m.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@dp.message(F.text)
async def text_in(m: Message):
    s = m.text.strip()
    if x := re.fullmatch(r"ok\s+(\d+)", s, re.I):
        q("UPDATE tasks SET done=1 WHERE id=?", int(x[1]))
        return await m.answer(plan())
    if x := re.fullmatch(r"([vh])\s+(?:(\d{1,2}:\d{2})\s+)?(.+)", s, re.I):
        kind, t, text = x[1].lower(), (x[2] or "").zfill(5) if x[2] else "", x[3]
        if kind == "h":
            q("INSERT INTO habits(time,text) VALUES(?,?)", t, text)
        else:
            q("INSERT INTO tasks(day,time,text) VALUES(?,?,?)", today(), t, text)
        return await m.answer(plan())
    if x := re.fullmatch(r"(\+)?\s*(\d[\d ]*)\s*(ming|mln)?\s+(.+)", s, re.I):
        mult = {"ming": 1000, "mln": 1000000}.get((x[3] or "").lower(), 1)
        amount = int(x[2].replace(" ", "")) * mult
        q("INSERT INTO money(day,amount,note) VALUES(?,?,?)", today(), amount if x[1] else -amount, x[4])
        return await m.answer(f"✅ Yozildi: {x[4]} {fmt(amount)}")
    await m.answer("Tushunmadim.\n\n" + HELP, reply_markup=kb)

async def morning(bot: Bot):
    while True:
        now = datetime.now(TZ)
        if now.strftime("%H:%M") >= get("time", "07:00") and get("sent") != today():
            try:
                month = report(today()[:7], "Shu oy").split("\n")[:3]
                await bot.send_message(OWNER, "Xayrli tong!\n\n" + plan() + "\n\n" + "\n".join(month))
                put("sent", today())
            except Exception as e:
                print("Yuborilmadi:", e)
        await asyncio.sleep(30)

async def main():
    bot = Bot(TOKEN)
    task = asyncio.create_task(morning(bot))
    await billiard.start_web()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
