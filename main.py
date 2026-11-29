import asyncio
import os
from urllib.parse import quote

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    BufferedInputFile
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "black-forest-labs/flux.1-schnell")
VIDEO_MODEL = os.getenv("VIDEO_MODEL", "google/veo-3.1-fast")
API_BASE = "https://gen.pollinations.ai"

if not BOT_TOKEN:
    raise RuntimeError("Не задан TELEGRAM_BOT_TOKEN")

bot = Bot(BOT_TOKEN)
dp = Dispatcher()


class PromptState(StatesGroup):
    waiting_image = State()
    waiting_video = State()


def menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎨 Создать фото", callback_data="make_image")],
        [InlineKeyboardButton(text="🎬 Создать видео (5 сек.)", callback_data="make_video")],
        [InlineKeyboardButton(text="ℹ️ Помощь", callback_data="help")]
    ])


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "✨ Добро пожаловать в AI Creator!\n\n"
        "Я помогу создать изображение или короткое видео по твоему описанию.\n"
        "Выбери действие ниже:",
        reply_markup=menu()
    )


@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "Как пользоваться:\n"
        "1. Нажми «Создать фото» или «Создать видео».\n"
        "2. Напиши подробное описание.\n"
        "3. Дождись результата.\n\n"
        "Видео запрашивается с длительностью 5 секунд. "
        "Фактическая поддержка такой длительности зависит от выбранной модели."
    )


@dp.callback_query(F.data == "help")
async def help_button(call: CallbackQuery):
    await call.answer()
    await call.message.answer(
        "Выбери фото или видео, затем отправь текстовое описание.",
        reply_markup=menu()
    )


@dp.callback_query(F.data == "make_image")
async def image_button(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(PromptState.waiting_image)
    await call.message.answer("🎨 Опиши изображение, которое нужно создать:")


@dp.callback_query(F.data == "make_video")
async def video_button(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(PromptState.waiting_video)
    await call.message.answer(
        "🎬 Опиши видео. Я запрошу длительность ровно 5 секунд:"
    )


def auth_headers():
    return {"Authorization": f"Bearer {API_KEY}"}


async def fetch_media(url: str, timeout_seconds: int = 300):
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, headers=auth_headers()) as response:
            if response.status == 402:
                raise RuntimeError(
                    "У API закончился доступный баланс или лимит. "
                    "Генерация не выполнена; проверь условия и баланс провайдера."
                )
            if response.status == 401:
                raise RuntimeError("API-ключ отсутствует или недействителен.")
            if response.status == 429:
                raise RuntimeError("Слишком много запросов. Попробуй позже.")
            if response.status >= 400:
                body = (await response.text())[:500]
                raise RuntimeError(f"Ошибка API ({response.status}): {body}")
            content_type = response.headers.get("Content-Type", "")
            data = await response.read()
            return data, content_type


async def generate_image(prompt: str):
    url = (
        f"{API_BASE}/image/{quote(prompt, safe='')}"
        f"?model={quote(IMAGE_MODEL, safe='/')}&width=1024&height=1024"
    )
    return await fetch_media(url)


async def generate_video(prompt: str):
    url = (
        f"{API_BASE}/video/{quote(prompt, safe='')}"
        f"?model={quote(VIDEO_MODEL, safe='/')}&duration=5"
    )
    return await fetch_media(url, timeout_seconds=300)


@dp.message(PromptState.waiting_image, F.text)
async def image_prompt(message: Message, state: FSMContext):
    prompt = message.text.strip()
    if len(prompt) < 3:
        await message.answer("Добавь немного больше деталей в описание.")
        return
    if not API_KEY:
        await state.clear()
        await message.answer(
            "⚠️ Генерация пока не подключена.\n"
            "Нужен POLLINATIONS_API_KEY в настройках запуска бота. "
            "Без ключа я не буду притворяться, что создал фото."
        )
        return

    status = await message.answer("⏳ Создаю изображение…")
    try:
        data, content_type = await generate_image(prompt)
        ext = "png" if "png" in content_type else "jpg"
        await message.answer_photo(
            BufferedInputFile(data, filename=f"ai_creator.{ext}"),
            caption="✨ Готово — AI Creator"
        )
    except Exception as exc:
        await message.answer(f"Не удалось создать фото.\n{exc}")
    finally:
        await status.delete()
        await state.clear()


@dp.message(PromptState.waiting_video, F.text)
async def video_prompt(message: Message, state: FSMContext):
    prompt = message.text.strip()
    if len(prompt) < 3:
        await message.answer("Добавь немного больше деталей в описание.")
        return
    if not API_KEY:
        await state.clear()
        await message.answer(
            "⚠️ Генерация пока не подключена.\n"
            "Нужен POLLINATIONS_API_KEY в настройках запуска бота. "
            "Без ключа я не буду отправлять пустой или поддельный ролик."
        )
        return

    status = await message.answer(
        "⏳ Генерирую видео. Это может занять несколько минут…"
    )
    try:
        data, content_type = await generate_video(prompt)
        if "video" not in content_type and not data[:4] == b"\x00\x00\x00\x18":
            # Some MP4 files use other valid box sizes; Telegram will validate the file.
            pass
        await message.answer_video(
            BufferedInputFile(data, filename="ai_creator_5s.mp4"),
            caption="🎬 Результат AI Creator"
        )
    except Exception as exc:
        await message.answer(
            "Не удалось создать видео.\n"
            f"{exc}\n\n"
            "Важно: не каждая модель поддерживает ровно 5 секунд. "
            "Если модель отклоняет длительность, потребуется выбрать другую."
        )
    finally:
        await status.delete()
        await state.clear()


@dp.message()
async def fallback(message: Message):
    await message.answer("Выбери действие в меню:", reply_markup=menu())


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
