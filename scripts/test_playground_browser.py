"""Optional browser check with temporary PostgreSQL, a fake LLM and installed Chrome."""

import asyncio
import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pgserver
import pytest
import uvicorn
from playwright.async_api import async_playwright, expect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.chat import get_provider
from app.db.database import create_session_factory
from app.llm.provider import Completion, ProviderError, StreamChunk, TokenUsage
from app.main import app
from scripts.test_conversations_postgres import migrate


class FakeChat:
    async def generate(self, messages):
        return Completion("JSON reply", TokenUsage(7, 2, 9))

    async def stream(self, messages):
        yield StreamChunk("Partial")
        if messages[-1]["content"] == "stop":
            await asyncio.sleep(15)
        if messages[-1]["content"] == "fail":
            raise ProviderError
        yield StreamChunk(" reply 🌍\n<b>text</b>", TokenUsage(8, 4, 12))


@pytest.mark.asyncio
async def test_browser(monkeypatch):
    with TemporaryDirectory() as tmp, pgserver.get_server(Path(tmp) / "db") as server:
        url = make_url(server.get_uri()).set(drivername="postgresql+asyncpg")
        engine = create_async_engine(url)
        try:
            async with engine.begin() as db:
                await db.run_sync(migrate)
            monkeypatch.setattr(app.state, "session_factory", create_session_factory(engine),
                                raising=False)
            monkeypatch.setitem(app.dependency_overrides, get_provider, FakeChat)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                config = uvicorn.Config(app, lifespan="off", log_level="error")
                web = uvicorn.Server(config)
                task = asyncio.create_task(web.serve(sockets=[sock]))
                try:
                    async with asyncio.timeout(10):
                        while not web.started:
                            if task.done():
                                await task
                            await asyncio.sleep(0.02)
                    async with async_playwright() as pw:
                        browser = await pw.chromium.launch(channel="chrome", headless=True)
                        page = await browser.new_page()
                        page.set_default_timeout(5000)
                        errors = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        await page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}/playground")
                        await exercise(page)
                        assert not errors
                        await browser.close()
                finally:
                    web.should_exit = True
                    await task
        finally:
            await engine.dispose()


async def exercise(page):
    await expect(page.locator("#action")).to_have_text("Create agent")
    await page.click("#action")
    await page.fill("#name", "Guide")
    await page.fill("#prompt", "Answer briefly.")
    await page.click("#save")
    await page.click("#editAgent")
    await page.fill("#name", "Local guide")
    await page.click("#save")
    await page.click("#newChat")
    await expect(page.locator("#title")).to_have_text("Chat with Local guide")

    async def send(text):
        await page.fill("#input", text)
        await page.click("#send")

    await send("<img src=x onerror=alert(1)>")
    await expect(page.locator("#tokensUsed")).to_have_text("12")
    await expect(page.locator("#ttft")).to_contain_text("ms")
    await expect(page.locator(".assistant p")).to_have_text("Partial reply 🌍\n<b>text</b>")
    assert await page.locator("#messages img, #messages b").count() == 0
    await page.uncheck("#stream")
    await send("second")
    await expect(page.locator("#tokensUsed")).to_have_text("9")
    await expect(page.locator("#ttft")).to_have_text("—")
    await expect(page.locator("#latency")).to_contain_text("ms")
    await page.click("#newChat")
    await page.locator("nav button").last.click()
    await expect(page.locator("article")).to_have_count(4)
    await page.reload()
    await expect(page.locator("article")).to_have_count(4)
    await expect(page.locator("#stream")).not_to_be_checked()
    await page.check("#stream")
    await send("stop")
    await expect(page.locator(".assistant p").last).to_have_text("Partial")
    await page.click("#stop")
    await expect(page.locator("#notice")).to_contain_text("Generation stopped")
    await expect(page.locator("article")).to_have_count(5)
    await send("fail")
    await expect(page.locator("#notice")).to_contain_text("could not finish")
    await expect(page.locator("article")).to_have_count(6)
    await page.click("#add")
    await page.fill("#name", "Other")
    await page.fill("#prompt", "Hi")
    await page.click("#save")
    await expect(page.locator("nav button")).to_have_count(0)
    await page.select_option("#agents", label="Local guide")
    await expect(page.locator("nav button")).to_have_count(2)
    await page.set_viewport_size({"width": 375, "height": 756})
    await page.click("#menu")
    await page.locator("nav button").last.click()
    await expect(page.locator("article")).to_have_count(6)
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Force every possible byte boundary, including the middle of a UTF-8 character.
    parsed = await page.evaluate(r"""async () => {
        const {readEvents} = await import('/playground/stream.js');
        const bytes = new TextEncoder().encode('event: delta\r\ndata: {"text":"🌍"}\r\n\r\nevent: done\ndata: {}\n\n');
        const stream = new ReadableStream({start(c) {
            for (const byte of bytes) c.enqueue(Uint8Array.of(byte));
            c.close();
        }});
        const result = [];
        for await (const item of readEvents(stream)) result.push(item);
        return result;
    }""")
    assert parsed == [{"name": "delta", "data": {"text": "🌍"}}, {"name": "done", "data": {}}]
