"""Real-time public exchange WebSocket streams (Tickers, L2 Order Book & Public Trades) with auto-reconnect."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

from bot.data.instruments import resolve_instrument

logger = logging.getLogger(__name__)


def _filter_ws_symbols(raw_symbols: list[str] | None) -> list[str]:
    clean: list[str] = []
    for item in raw_symbols or ["BTC/USDT", "ETH/USDT", "SOL/USDT"]:
        sym = str(item or "").upper().strip()
        if not sym:
            continue
        spec = resolve_instrument(sym)
        if spec.provider == "ccxt" and "/" in spec.symbol and spec.symbol not in clean:
            clean.append(spec.symbol)
    return clean


def _to_binance_streams(symbol: str) -> list[str]:
    base = symbol.replace("/", "").replace("-", "").lower()
    return [f"{base}@miniTicker", f"{base}@depth10@100ms", f"{base}@trade"]


def _from_exchange_symbol(raw: str, watchlist: list[str]) -> str | None:
    clean = raw.upper().replace("/", "").replace("-", "")
    for sym in watchlist:
        if sym.upper().replace("/", "").replace("-", "") == clean:
            return sym.upper()
    return None


def _ms_to_hms(ts_ms: int) -> str:
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
        return dt.strftime("%H:%M:%S")
    except Exception:  # noqa: BLE001
        return "--:--:--"


class ExchangeWebSocketStream:
    """Streams real-time prices, L2 order book depth, and public trades over exchange WS."""

    def __init__(
        self,
        exchange_id: str = "binance",
        symbols: list[str] | None = None,
        on_tick: Callable[[str, float, float | None, float], Awaitable[None]] | None = None,
        throttle_sec: float = 0.85,
        on_orderbook: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
        on_trade: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
        depth_throttle_sec: float = 0.30,
        trade_throttle_sec: float = 0.16,
    ) -> None:
        self.exchange_id = exchange_id.lower().strip()
        self.symbols = _filter_ws_symbols(symbols)
        self.focus_symbol: str | None = self.symbols[0] if self.symbols else None
        self._on_tick = on_tick
        self._on_orderbook = on_orderbook
        self._on_trade = on_trade
        self.throttle_sec = float(throttle_sec)
        self.depth_throttle_sec = float(depth_throttle_sec)
        self.trade_throttle_sec = float(trade_throttle_sec)

        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

        self.connected: bool = False
        self.active_provider: str = self.exchange_id
        self._last_good_provider: str | None = None
        self._provider_cooldown_until: dict[str, float] = {}
        self.last_tick_at: float = 0.0
        self.tick_count: int = 0
        self.last_error: str | None = None
        self.latest_quotes: dict[str, dict[str, Any]] = {}
        self._last_emitted_at: dict[str, float] = {}

        # Live L2 Order Book state & Recent Trades buffer
        self._books: dict[str, dict[str, dict[float, float]]] = {}
        self._book_snapshots: dict[str, dict[str, Any]] = {}
        self._book_ts: dict[str, float] = {}
        self._last_ob_emit: dict[str, float] = {}
        self._recent_trades: dict[str, deque[dict[str, Any]]] = {}
        self._last_trade_emit: dict[str, float] = {}

    def _active_ws_symbols(self) -> list[str]:
        syms = list(self.symbols)
        if self.focus_symbol and self.focus_symbol not in syms:
            spec = resolve_instrument(self.focus_symbol)
            if spec.provider == "ccxt" and "/" in spec.symbol:
                syms.append(spec.symbol)
        return syms

    def set_focus_symbol(self, symbol: str | None) -> None:
        clean = str(symbol or "").upper().strip()
        if not clean:
            return
        spec = resolve_instrument(clean)
        if spec.provider != "ccxt" or "/" not in spec.symbol:
            return
        if spec.symbol == self.focus_symbol:
            return
        already_sub = spec.symbol in self.symbols
        self.focus_symbol = spec.symbol
        if not already_sub:
            self._reconnect_event.set()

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
            clean = _filter_ws_symbols(symbols)
            if clean != self.symbols:
                self.symbols = clean
                if clean and self.focus_symbol not in clean:
                    self.focus_symbol = clean[0]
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

    def _ordered_providers(self) -> list[str]:
        """Prioritize last known healthy provider and deprioritize geo-blocked/failing ones."""
        if self.exchange_id == "okx":
            base = ["okx", "bybit", "binance"]
        elif self.exchange_id == "bybit":
            base = ["bybit", "okx", "binance"]
        else:
            base = ["binance", "bybit", "okx"]

        if self._last_good_provider in base:
            base.remove(self._last_good_provider)
            base.insert(0, self._last_good_provider)

        now = time.time()
        healthy = [p for p in base if now >= self._provider_cooldown_until.get(p, 0.0)]
        cooled = [p for p in base if now < self._provider_cooldown_until.get(p, 0.0)]
        return healthy + cooled

    async def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            self._reconnect_event.clear()
            if not self._active_ws_symbols():
                self.connected = False
                self.active_provider = "polling_only"
                self.last_error = None
                done, pending = await asyncio.wait(
                    [
                        asyncio.create_task(self._stop_event.wait()),
                        asyncio.create_task(self._reconnect_event.wait()),
                    ],
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    task.result()
                continue
            providers = self._ordered_providers()
            for provider in providers:
                if self._stop_event.is_set():
                    return
                ticks_before = self.tick_count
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
                    if self.tick_count == ticks_before:
                        # Failed before streaming a single tick (likely geo-block/451/firewall) -> cool down 10m
                        self._provider_cooldown_until[provider] = time.time() + 600.0
                        logger.warning("WS provider %s failed handshake (%s); cooling down 10m", provider, exc)
                    else:
                        logger.info("WS stream %s disconnected after ticks (%s); reconnecting", provider, exc)

            if not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 1.8, 30.0)

    async def _consume_binance(self) -> None:
        syms = self._active_ws_symbols()
        streams: list[str] = []
        for s in syms:
            streams.extend(_to_binance_streams(s))
        url = f"wss://stream.binance.com:9443/stream?streams={'/'.join(streams)}"
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=6) as ws:
            self.connected = True
            self.last_error = None
            logger.info("Connected Binance Spot WebSocket stream (%d symbols + L2/Trades)", len(syms))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=25.0)
                except asyncio.TimeoutError:
                    continue
                await self._process_binance_message(json.loads(raw))

    async def _process_binance_message(self, msg: dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            return
        stream_name = str(msg.get("stream") or "")
        data = msg.get("data") or msg
        if not isinstance(data, dict):
            return
        syms = self._active_ws_symbols()
        raw_sym = str(data.get("s") or (stream_name.split("@", 1)[0] if stream_name else ""))
        sym = _from_exchange_symbol(raw_sym, syms)
        if not sym:
            return

        if "@depth" in stream_name or ("bids" in data and "asks" in data):
            await self._apply_orderbook_snapshot(
                sym,
                data.get("bids") or [],
                data.get("asks") or [],
                source="BINANCE_WS",
            )
            return

        if "@trade" in stream_name or data.get("e") == "trade":
            px = float(data.get("p") or 0.0)
            qty = float(data.get("q") or 0.0)
            ts_ms = int(data.get("T") or data.get("E") or int(time.time() * 1000))
            side = "SELL" if bool(data.get("m")) else "BUY"
            await self._handle_trade(sym, px, qty, side, ts_ms, str(data.get("t") or ts_ms))
            return

        close_px = float(data.get("c") or 0.0)
        open_px = float(data.get("o") or 0.0)
        if close_px <= 0:
            return
        chg_pct = ((close_px - open_px) / open_px * 100.0) if open_px > 0 else None
        await self._handle_price(
            sym,
            close_px,
            chg_pct,
            high_24h=float(data["h"]) if data.get("h") else None,
            low_24h=float(data["l"]) if data.get("l") else None,
            vol_24h_usd=float(data["q"]) if data.get("q") else None,
        )

    async def _consume_bybit(self) -> None:
        url = "wss://stream.bybit.com/v5/public/spot"
        syms = self._active_ws_symbols()
        args: list[str] = []
        for s in syms:
            raw_s = s.replace("/", "").replace("-", "").upper()
            args.extend([f"tickers.{raw_s}", f"orderbook.50.{raw_s}", f"publicTrade.{raw_s}"])
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=6) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))
            self.connected = True
            self.last_error = None
            logger.info("Connected Bybit Spot WebSocket stream (%d symbols + L2/Trades)", len(syms))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=25.0)
                except asyncio.TimeoutError:
                    await ws.send(json.dumps({"op": "ping"}))
                    continue
                await self._process_bybit_message(json.loads(raw))

    async def _process_bybit_message(self, msg: dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            return
        topic = str(msg.get("topic") or "")
        data = msg.get("data")
        syms = self._active_ws_symbols()

        if topic.startswith("orderbook.") and isinstance(data, dict):
            sym = _from_exchange_symbol(str(data.get("s") or topic.split(".")[-1]), syms)
            if not sym:
                return
            is_snapshot = str(msg.get("type") or "").lower() == "snapshot" or int(data.get("u") or 0) == 1
            await self._apply_orderbook_update(
                sym,
                data.get("b") or [],
                data.get("a") or [],
                is_snapshot=is_snapshot,
                source="BYBIT_WS",
            )
            return

        if topic.startswith("publicTrade.") and isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                sym = _from_exchange_symbol(str(item.get("s") or topic.split(".")[-1]), syms)
                if not sym:
                    continue
                px = float(item.get("p") or 0.0)
                qty = float(item.get("v") or 0.0)
                ts_ms = int(item.get("T") or int(time.time() * 1000))
                side = "BUY" if str(item.get("S") or "Buy").upper() == "BUY" else "SELL"
                await self._handle_trade(sym, px, qty, side, ts_ms, str(item.get("i") or ts_ms))
            return

        if isinstance(data, dict):
            sym = _from_exchange_symbol(str(data.get("symbol") or ""), syms)
            if not sym:
                return
            last_px = float(data.get("lastPrice") or 0.0)
            if last_px <= 0:
                return
            raw_chg = data.get("price24hPcnt")
            chg_pct = float(raw_chg) * 100.0 if raw_chg is not None else None
            await self._handle_price(
                sym,
                last_px,
                chg_pct,
                high_24h=float(data["highPrice24h"]) if data.get("highPrice24h") else None,
                low_24h=float(data["lowPrice24h"]) if data.get("lowPrice24h") else None,
                vol_24h_usd=float(data["turnover24h"]) if data.get("turnover24h") else None,
            )

    async def _consume_okx(self) -> None:
        url = "wss://ws.okx.com:8443/ws/v5/public"
        syms = self._active_ws_symbols()
        args: list[dict[str, str]] = []
        for s in syms:
            inst = s.replace("/", "-").upper()
            args.extend(
                [
                    {"channel": "tickers", "instId": inst},
                    {"channel": "books5", "instId": inst},
                    {"channel": "trades", "instId": inst},
                ]
            )
        async with websockets.connect(url, ping_interval=20, ping_timeout=15, open_timeout=6) as ws:
            await ws.send(json.dumps({"op": "subscribe", "args": args}))
            self.connected = True
            self.last_error = None
            logger.info("Connected OKX Spot WebSocket stream (%d symbols + L2/Trades)", len(syms))
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=22.0)
                except asyncio.TimeoutError:
                    await ws.send("ping")
                    continue
                if raw == "pong":
                    continue
                await self._process_okx_message(json.loads(raw))

    async def _process_okx_message(self, msg: dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            return
        rows = msg.get("data")
        if not isinstance(rows, list):
            return
        arg = msg.get("arg") or {}
        channel = str(arg.get("channel") or "tickers")
        inst_hint = str(arg.get("instId") or "")
        syms = self._active_ws_symbols()

        if channel.startswith("books"):
            for item in rows:
                sym = _from_exchange_symbol(str(item.get("instId") or inst_hint), syms)
                if not sym:
                    continue
                await self._apply_orderbook_snapshot(
                    sym,
                    item.get("bids") or [],
                    item.get("asks") or [],
                    source="OKX_WS",
                )
            return

        if channel == "trades":
            for item in rows:
                sym = _from_exchange_symbol(str(item.get("instId") or inst_hint), syms)
                if not sym:
                    continue
                px = float(item.get("px") or 0.0)
                qty = float(item.get("sz") or 0.0)
                ts_ms = int(item.get("ts") or int(time.time() * 1000))
                side = "BUY" if str(item.get("side") or "buy").upper() == "BUY" else "SELL"
                await self._handle_trade(sym, px, qty, side, ts_ms, str(item.get("tradeId") or ts_ms))
            return

        for item in rows:
            sym = _from_exchange_symbol(str(item.get("instId") or inst_hint), syms)
            if not sym:
                continue
            last_px = float(item.get("last") or 0.0)
            open_px = float(item.get("open24h") or 0.0)
            if last_px <= 0:
                continue
            chg_pct = ((last_px - open_px) / open_px * 100.0) if open_px > 0 else None
            await self._handle_price(
                sym,
                last_px,
                chg_pct,
                high_24h=float(item["high24h"]) if item.get("high24h") else None,
                low_24h=float(item["low24h"]) if item.get("low24h") else None,
                vol_24h_usd=float(item["volCcy24h"]) if item.get("volCcy24h") else None,
            )

    def _pack_orderbook(self, symbol: str, depth: int = 10, source: str = "WS_LIVE") -> dict[str, Any]:
        book = self._books.get(symbol) or {"bids": {}, "asks": {}}
        sorted_bids = sorted(book["bids"].items(), key=lambda kv: kv[0], reverse=True)
        sorted_asks = sorted(book["asks"].items(), key=lambda kv: kv[0])

        bids_out: list[dict[str, Any]] = []
        asks_out: list[dict[str, Any]] = []
        bid_usd = 0.0
        ask_usd = 0.0
        cum_b = 0.0
        cum_a = 0.0
        for idx, (px, qty) in enumerate(sorted_bids[: max(25, depth)]):
            usd = px * qty
            bid_usd += usd
            if idx < depth:
                cum_b += usd
                bids_out.append({"price": round(px, 6), "qty": round(qty, 6), "usd": round(usd, 2), "cum_usd": round(cum_b, 2)})
        for idx, (px, qty) in enumerate(sorted_asks[: max(25, depth)]):
            usd = px * qty
            ask_usd += usd
            if idx < depth:
                cum_a += usd
                asks_out.append({"price": round(px, 6), "qty": round(qty, 6), "usd": round(usd, 2), "cum_usd": round(cum_a, 2)})

        best_bid = bids_out[0]["price"] if bids_out else 0.0
        best_ask = asks_out[0]["price"] if asks_out else 0.0
        mid = (best_bid + best_ask) / 2.0 if (best_bid > 0 and best_ask > 0) else max(best_bid, best_ask)
        spread_pct = ((best_ask - best_bid) / mid) if (mid > 0 and best_ask >= best_bid) else 0.0
        tot_usd = bid_usd + ask_usd
        obi = ((bid_usd - ask_usd) / tot_usd) if tot_usd > 0 else 0.0
        return {
            "symbol": symbol,
            "source": source,
            "bids": bids_out,
            "asks": asks_out,
            "best_bid": round(best_bid, 6),
            "best_ask": round(best_ask, 6),
            "mid_price": round(mid, 6),
            "spread_pct": round(spread_pct, 6),
            "bid_depth_usd": round(bid_usd, 2),
            "ask_depth_usd": round(ask_usd, 2),
            "obi": round(obi, 4),
            "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }

    async def _apply_orderbook_snapshot(
        self, symbol: str, raw_bids: list[Any], raw_asks: list[Any], source: str = "WS_LIVE"
    ) -> None:
        bids_map: dict[float, float] = {}
        asks_map: dict[float, float] = {}
        for lvl in raw_bids:
            if len(lvl) < 2:
                continue
            px, qty = float(lvl[0]), float(lvl[1])
            if px > 0 and qty > 0:
                bids_map[px] = qty
        for lvl in raw_asks:
            if len(lvl) < 2:
                continue
            px, qty = float(lvl[0]), float(lvl[1])
            if px > 0 and qty > 0:
                asks_map[px] = qty
        self._books[symbol] = {"bids": bids_map, "asks": asks_map}
        await self._finalize_book_emit(symbol, source)

    async def _apply_orderbook_update(
        self,
        symbol: str,
        raw_bids: list[Any],
        raw_asks: list[Any],
        *,
        is_snapshot: bool = False,
        source: str = "BYBIT_WS",
    ) -> None:
        if is_snapshot or symbol not in self._books:
            await self._apply_orderbook_snapshot(symbol, raw_bids, raw_asks, source=source)
            return
        book = self._books[symbol]
        for lvl in raw_bids:
            if len(lvl) < 2:
                continue
            px, qty = float(lvl[0]), float(lvl[1])
            if px <= 0:
                continue
            if qty <= 0:
                book["bids"].pop(px, None)
            else:
                book["bids"][px] = qty
        for lvl in raw_asks:
            if len(lvl) < 2:
                continue
            px, qty = float(lvl[0]), float(lvl[1])
            if px <= 0:
                continue
            if qty <= 0:
                book["asks"].pop(px, None)
            else:
                book["asks"][px] = qty
        # Guard against stale crossed book levels after rapid delta bursts
        if book["bids"] and book["asks"]:
            best_b = max(book["bids"])
            best_a = min(book["asks"])
            if best_b >= best_a:
                book["bids"] = {p: q for p, q in book["bids"].items() if p < best_a}
            if len(book["bids"]) > 80:
                top_b = sorted(book["bids"].items(), key=lambda kv: kv[0], reverse=True)[:50]
                book["bids"] = dict(top_b)
            if len(book["asks"]) > 80:
                top_a = sorted(book["asks"].items(), key=lambda kv: kv[0])[:50]
                book["asks"] = dict(top_a)
        await self._finalize_book_emit(symbol, source)

    async def _finalize_book_emit(self, symbol: str, source: str) -> None:
        now = time.time()
        snap = self._pack_orderbook(symbol, depth=12, source=source)
        self._book_snapshots[symbol] = snap
        self._book_ts[symbol] = now
        if self._on_orderbook is not None and (now - self._last_ob_emit.get(symbol, 0.0)) >= self.depth_throttle_sec:
            self._last_ob_emit[symbol] = now
            try:
                await self._on_orderbook(symbol, snap)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WS on_orderbook handler error for %s: %s", symbol, exc)

    async def _handle_trade(
        self, symbol: str, price: float, qty: float, side: str, ts_ms: int, trade_id: str
    ) -> None:
        if price <= 0 or qty <= 0:
            return
        now = time.time()
        self.last_tick_at = now
        self.tick_count += 1
        dq = self._recent_trades.get(symbol)
        if dq is None:
            dq = deque(maxlen=50)
            self._recent_trades[symbol] = dq
        item = {
            "id": trade_id,
            "symbol": symbol,
            "price": round(price, 6),
            "qty": round(qty, 6),
            "usd": round(price * qty, 2),
            "side": side,
            "ts_ms": ts_ms,
            "time_str": _ms_to_hms(ts_ms),
        }
        dq.appendleft(item)
        if self._on_trade is not None and (now - self._last_trade_emit.get(symbol, 0.0)) >= self.trade_throttle_sec:
            self._last_trade_emit[symbol] = now
            try:
                await self._on_trade(symbol, item)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WS on_trade handler error for %s: %s", symbol, exc)

    def get_orderbook(self, symbol: str, depth: int = 10, max_age_sec: float = 5.0) -> dict[str, Any] | None:
        sym = symbol.upper().strip()
        ts = self._book_ts.get(sym, 0.0)
        if ts <= 0 or (time.time() - ts) > max_age_sec:
            return None
        if sym in self._books:
            return self._pack_orderbook(sym, depth=depth, source=self._book_snapshots.get(sym, {}).get("source", "WS_LIVE"))
        return self._book_snapshots.get(sym)

    def get_recent_trades(self, symbol: str, limit: int = 40) -> list[dict[str, Any]]:
        dq = self._recent_trades.get(symbol.upper().strip())
        if not dq:
            return []
        return list(dq)[: max(1, min(50, int(limit or 40)))]

    def get_ticker_stats(self, symbol: str) -> dict[str, Any] | None:
        return self.latest_quotes.get(symbol.upper().strip())

    async def _handle_price(
        self,
        symbol: str,
        price: float,
        change_24h_pct: float | None,
        *,
        high_24h: float | None = None,
        low_24h: float | None = None,
        vol_24h_usd: float | None = None,
    ) -> None:
        now = time.time()
        self._last_good_provider = self.active_provider
        self._provider_cooldown_until.pop(self.active_provider, None)
        self.last_tick_at = now
        self.tick_count += 1
        prev = self.latest_quotes.get(symbol) or {}
        quote_payload = {
            "symbol": symbol,
            "price": price,
            "change_24h_pct": round(change_24h_pct, 2) if change_24h_pct is not None else prev.get("change_24h_pct"),
            "high_24h": round(high_24h, 6) if (high_24h and high_24h > 0) else prev.get("high_24h"),
            "low_24h": round(low_24h, 6) if (low_24h and low_24h > 0) else prev.get("low_24h"),
            "volume_24h_usd": round(vol_24h_usd, 2) if (vol_24h_usd and vol_24h_usd > 0) else prev.get("volume_24h_usd"),
            "ts": now,
        }
        self.latest_quotes[symbol] = quote_payload
        last_emit = self._last_emitted_at.get(symbol, 0.0)
        if self._on_tick is not None and (now - last_emit) >= self.throttle_sec:
            self._last_emitted_at[symbol] = now
            try:
                await self._on_tick(symbol, price, quote_payload["change_24h_pct"], now)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WS on_tick handler error for %s: %s", symbol, exc)
