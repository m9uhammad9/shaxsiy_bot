import asyncio, os
from urllib.parse import urlencode
from aiogram import Bot, Dispatcher, F
from aiogram.types import (Message, ReplyKeyboardMarkup, KeyboardButton,
                           InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo)

import billiard

TOKEN = os.environ["BOT_TOKEN"]
OWNER = int(os.getenv("OWNER_ID", "6328362853"))

kb = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[[KeyboardButton(text="🎱 Bilyard")]])

dp = Dispatcher()
dp.message.filter(F.from_user.id == OWNER)  # faqat siz uchun; do'st havola orqali kiradi

@dp.message()
async def show_billiard(m: Message):
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN")
    if not domain:
        return await m.answer("Bilyard uchun Railway'da servisga domen ulash kerak.", reply_markup=kb)
    # eski menyu tugmalarini yangisiga almashtiradi
    await m.answer("🎱 Bilyardxona", reply_markup=kb)
    code = billiard.new_code()
    lines, buttons = ["Zal tayyor, ikkita stol bor. Do'stingizga stol havolasini yuboring:"], []
    for n in (1, 2):
        url = f"https://{domain}/?room={code}&stol={n}"
        share = "https://t.me/share/url?" + urlencode({"url": url, "text": "Bilyard o'ynaymizmi?"})
        lines.append(f"{n}-stol: {url}")
        buttons.append([InlineKeyboardButton(text=f"🎱 {n}-stol", web_app=WebAppInfo(url=url)),
                        InlineKeyboardButton(text="👥 Yuborish", url=share)])
    await m.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

async def main():
    await billiard.start_web()
    await dp.start_polling(Bot(TOKEN))

if __name__ == "__main__":
    asyncio.run(main())
