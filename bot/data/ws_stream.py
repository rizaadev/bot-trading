"""Real-time public exchange WebSocket ticker stream (Binance & Bybit Spot) with auto-reconnect."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

logger = logging.getLogger(__name__)


def _to_binance_stream(symbol: str) -> str:
    return symbol.replace("/", "").replace("-", "").lower() + "@miniTicker"


def _from_exchange_symbol(raw: str, watchlist: list[str]) -> str | None:
    clean = raw.upper().replace("/", "").replace("-", "")
    for sym in watchlist:
        if sym.upper().replace("/", "").replace("-", "") == clean:
            return sym.upper()
    return None


class ExchangeWebSocketStream:
    """Streams real-time spot prices over public exchange WebSocket with exponential backoff."""

    def __init__(
        self,
        exchange_id: str = "binance",
        symbols: list[str] | None = None,
        on_tick: Callable[[str, float, float | None, float], Awaitable[None]] | None = None,
        throttle_sec: float = 1.2,
    ) -> None:
        self.exchange_id = exchange_id.lower().strip()
        self.symbols = [s.upper().strip() for s in (symbols or ["BTC/USDT", "ETH/USDT", "SOL/USDT"]) if s.strip()]
        self._on_tick = on_tick
        self.throttle_sec = float(throttle_sec)

        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

        self.connected: bool = False
        self.active_provider: str = self.exchange_id
        self.last_tick_at: float = 0.0
        self.tick_count: int = 0
        self.last_error: str | None = None
        self.latest_quotes: dict[str, dict[str, Any]] = {}
        self._last_emitted_at: dict[str, float] = {}

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._reconnect_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="exchange-ws-stream")

    async def stop(self) -> None:
        self._stop_event.set()
        self._reconnect_event.set()
        self.connected = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def reconfigure(self, exchange_id: str | None = None, symbols: list[str] | None = None) -> None:
        changed = False
        if exchange_id is not None and exchange_id.lower().strip() != self.exchange_id:
            self.exchange_id = exchange_id.lower().strip()
            changed = True
        if symbols is not None:
            clean = [s.upper().strip() for s in symbols if s.strip()]
            if clean and clean != self.symbols:
                self.symbols = clean
                changed = True
        if changed:
            self._reconnect_event.set()

    def status_dict(self) -> dict[str, Any]:
        now = time.time()
        age_sec = round(now - self.last_tick_at, 1) if self.last_tick_at > 0 else None
        return {
            "connected": self.connected,
            "provider": self.active_provider,
            "symbols": list(self.symbols),
            "tick_count": self.tick_count,
            "last_tick_age_sec": age_sec,
            "last_error": self.last_error,
        }

    async def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            self._reconnect_event.clear()
            if self.exchange_id == "okx":
                providers = ["okx", "binance", "bybit"]
            elif self.exchange_id == "bybit":
                providers = ["bybit", "okx", "binance"]
            else:
                providers = ["binance", "okx", "bybit"]
            for provider in providers:
                if self._stop_event.is_set():
                    return
                try:
                    self.active_provider = provider
                    if provider == "binance":
                        await self._consume_binance()
                    elif provider == "okx":
                        await self._consume_okx()
                    else:
                        await self._consume_bybit()
                    backoff = 2.0
                    break
                except asyncio.CancelledError:
                    self.connected = False
                    raise
                except Exception as exc:  # noqa: BLE001
                    self.connected = False
                    self.last_error = f"{provider}: {exc}"
                    logger.debug("WS stream %s disconnected: %s", provider, exc)

            if not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 1.8, 30.0)

    async def _consume_binance(self) -> None:
        streams = "/".join(_to_binance_stream(s) for s in self.symbols)
        url = f"wss://stream.binance.com:9443/stream?streams={streams}"
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
            self.connected = True
            self.last_error = None
            logger.info("Connected Binance Spot WebSocket stream (%d symbols)", len(self.symbols))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=25.0)
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                data = msg.get("data") or msg
                raw_sym = str(data.get("s") or "")
                sym = _from_exchange_symbol(raw_sym, self.symbols)
                if not sym:
                    continue
                close_px = float(data.get("c") or 0.0)
                open_px = float(data.get("o") or 0.0)
                if close_px <= 0:
                    continue
                chg_pct = ((close_px - open_px) / open_px * 100.0) if open_px > 0 else None
                await self._handle_price(sym, close_px, chg_pct)

    async def _consume_bybit(self) -> None:
        url = "wss://stream.bybit.com/v5/public/spot"
        args = [f"tickers.{s.replace('/', '').upper()}" for s in self.symbols]
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))
            self.connected = True
            self.last_error = None
            logger.info("Connected Bybit Spot WebSocket stream (%d symbols)", len(self.symbols))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=25.0)
                except asyncio.TimeoutError:
                    await ws.send(json.dumps({"op": "ping"}))
                    continue
                msg = json.loads(raw)
                data = msg.get("data")
                if not isinstance(data, dict):
                    continue
                sym = _from_exchange_symbol(str(data.get("symbol") or ""), self.symbols)
                if not sym:
                    continue
                last_px = float(data.get("lastPrice") or 0.0)
                if last_px <= 0:
                    continue
                raw_chg = data.get("price24hPcnt")
                chg_pct = float(raw_chg) * 100.0 if raw_chg is not None else None
                await self._handle_price(sym, last_px, chg_pct)

    async def _consume_okx(self) -> None:
        url = "wss://ws.okx.com:8443/ws/v5/public"
        args = [{"channel": "tickers", "instId": s.replace("/", "-").upper()} for s in self.symbols]
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))
            self.connected = True
            self.last_error = None
            logger.info("Connected OKX Spot WebSocket stream (%d symbols)", len(self.symbols))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=22.0)
                except asyncio.TimeoutError:
                    await ws.send("ping")
                    continue
                if raw == "pong":
                    continue
                msg = json.loads(raw)
                rows = msg.get("data")
                if not isinstance(rows, list):
                    continue
                for item in rows:
                    sym = _from_exchange_symbol(str(item.get("instId") or ""), self.symbols)
                    if not sym:
                        continue
                    last_px = float(item.get("last") or 0.0)
                    open_px = float(item.get("open24h") or 0.0)
                    if last_px <= 0:
                        continue
                    chg_pct = ((last_px - open_px) / open_px * 100.0) if open_px > 0 else None
                    await self._handle_price(sym, last_px, chg_pct)

    async def _handle_price(self, symbol: str, price: float, change_24h_pct: float | None) -> None:
        now = time.time()
        self.last_tick_at = now
        self.tick_count += 1
        self.latest_quotes[symbol] = {
            "symbol": symbol,
            "price": price,
            "change_24h_pct": round(change_24h_pct, 2) if change_24h_pct is not None else None,
            "ts": now,
        }
        last_emit = self._last_emitted_at.get(symbol, 0.0)
        if self._on_tick is not None and (now - last_emit) >= self.throttle_sec:
            self._last_emitted_at[symbol] = now
            try:
                await self._on_tick(symbol, price, change_24h_pct, now)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WS on_tick handler error for %s: %s", symbol, exc)
