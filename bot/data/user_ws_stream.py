"""Private Exchange User Data WebSocket Stream (Binance Spot/Futures & Bybit v5).

Provides deterministic, offline-testable event parsers and an async authenticated
WebSocket client for real-time order fill, stop-loss trigger, and balance sync.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import websockets

logger = logging.getLogger(__name__)


@dataclass
class UserExecutionEvent:
    """Normalized private execution or wallet balance update from an exchange."""

    event_type: str  # "ORDER_UPDATE" | "BALANCE_UPDATE"
    exchange: str  # "binance" | "bybit"
    symbol: str = ""
    side: str = ""  # "BUY" | "SELL"
    order_id: str = ""
    client_order_id: str = ""
    order_type: str = ""
    status: str = ""  # "NEW" | "PARTIALLY_FILLED" | "FILLED" | "CANCELED" | "REJECTED"
    filled_qty: float = 0.0
    last_fill_qty: float = 0.0
    avg_price: float = 0.0
    fee: float = 0.0
    fee_asset: str = ""
    usdt_free: float | None = None
    usdt_total: float | None = None
    timestamp: int = 0


def _normalize_raw_symbol(raw: str) -> str:
    clean = raw.strip().upper().split(":", 1)[0]
    if "/" in clean:
        return clean
    for quote in ("USDT", "USDC", "BUSD", "FDUSD"):
        if clean.endswith(quote) and len(clean) > len(quote):
            return f"{clean[:-len(quote)]}/{quote}"
    return clean


def parse_binance_spot_event(payload: dict[str, Any]) -> UserExecutionEvent | None:
    """Parse Binance Spot User Data Stream JSON payload (legacy or WS-API v3 wrapped)."""
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("event"), dict):
        payload = payload["event"]
    ev = str(payload.get("e") or "")
    if ev == "executionReport":
        sym = _normalize_raw_symbol(str(payload.get("s") or ""))
        cum_qty = float(payload.get("z") or 0.0)
        last_qty = float(payload.get("l") or 0.0)
        last_px = float(payload.get("L") or payload.get("p") or 0.0)
        cum_quote = float(payload.get("Z") or 0.0)
        avg_px = (cum_quote / cum_qty) if (cum_qty > 0 and cum_quote > 0) else last_px
        return UserExecutionEvent(
            event_type="ORDER_UPDATE",
            exchange="binance",
            symbol=sym,
            side=str(payload.get("S") or "").upper(),
            order_id=str(payload.get("i") or ""),
            client_order_id=str(payload.get("c") or ""),
            order_type=str(payload.get("o") or "").upper(),
            status=str(payload.get("X") or "").upper(),
            filled_qty=cum_qty,
            last_fill_qty=last_qty,
            avg_price=avg_px,
            fee=float(payload.get("n") or 0.0),
            fee_asset=str(payload.get("N") or ""),
            timestamp=int(payload.get("E") or payload.get("T") or 0),
        )

    if ev == "outboundAccountPosition":
        usdt_free: float | None = None
        usdt_total: float | None = None
        for bal in payload.get("B") or []:
            if str(bal.get("a") or "").upper() == "USDT":
                free_v = float(bal.get("f") or 0.0)
                locked_v = float(bal.get("l") or 0.0)
                usdt_free = free_v
                usdt_total = free_v + locked_v
                break
        if usdt_free is not None:
            return UserExecutionEvent(
                event_type="BALANCE_UPDATE",
                exchange="binance",
                usdt_free=usdt_free,
                usdt_total=usdt_total,
                timestamp=int(payload.get("E") or 0),
            )
    return None


def parse_binance_futures_event(payload: dict[str, Any]) -> UserExecutionEvent | None:
    """Parse Binance USD-M Futures User Data Stream JSON payload."""
    if not isinstance(payload, dict):
        return None
    ev = str(payload.get("e") or "")
    if ev == "ORDER_TRADE_UPDATE":
        o = payload.get("o") or {}
        if not isinstance(o, dict):
            return None
        sym = _normalize_raw_symbol(str(o.get("s") or ""))
        avg_px = float(o.get("ap") or o.get("L") or o.get("p") or 0.0)
        return UserExecutionEvent(
            event_type="ORDER_UPDATE",
            exchange="binance",
            symbol=sym,
            side=str(o.get("S") or "").upper(),
            order_id=str(o.get("i") or ""),
            client_order_id=str(o.get("c") or ""),
            order_type=str(o.get("o") or o.get("ot") or "").upper(),
            status=str(o.get("X") or "").upper(),
            filled_qty=float(o.get("z") or 0.0),
            last_fill_qty=float(o.get("l") or 0.0),
            avg_price=avg_px,
            fee=float(o.get("n") or 0.0),
            fee_asset=str(o.get("N") or "USDT"),
            timestamp=int(payload.get("E") or o.get("T") or 0),
        )

    if ev == "ACCOUNT_UPDATE":
        a = payload.get("a") or {}
        for bal in a.get("B") or []:
            if str(bal.get("a") or "").upper() == "USDT":
                wb = float(bal.get("wb") or 0.0)
                cw = float(bal.get("cw") or wb)
                return UserExecutionEvent(
                    event_type="BALANCE_UPDATE",
                    exchange="binance",
                    usdt_free=cw,
                    usdt_total=wb,
                    timestamp=int(payload.get("E") or 0),
                )
    return None


def parse_bybit_private_event(payload: dict[str, Any]) -> list[UserExecutionEvent]:
    """Parse Bybit v5 Private Stream execution or wallet message into normalized events."""
    if not isinstance(payload, dict):
        return []
    topic = str(payload.get("topic") or "").lower()
    data = payload.get("data") or []
    if not isinstance(data, list):
        return []

    events: list[UserExecutionEvent] = []
    if "execution" in topic:
        for item in data:
            exec_qty = float(item.get("execQty") or 0.0)
            leaves_qty = float(item.get("leavesQty") or 0.0)
            order_qty = float(item.get("orderQty") or 0.0)
            status = "FILLED" if leaves_qty <= 0 and exec_qty > 0 else "PARTIALLY_FILLED"
            # On final fill of a multi-fill execution, report cumulative orderQty so closing checks match position qty
            cum_filled = order_qty if (status == "FILLED" and order_qty >= exec_qty) else exec_qty
            stop_type = str(item.get("stopOrderType") or "").strip().upper()
            raw_ord_type = str(item.get("orderType") or "").strip().upper()
            eff_ord_type = stop_type if (stop_type and stop_type != "UNKNOWN") else raw_ord_type
            events.append(
                UserExecutionEvent(
                    event_type="ORDER_UPDATE",
                    exchange="bybit",
                    symbol=_normalize_raw_symbol(str(item.get("symbol") or "")),
                    side=str(item.get("side") or "").upper(),
                    order_id=str(item.get("orderId") or ""),
                    client_order_id=str(item.get("orderLinkId") or ""),
                    order_type=eff_ord_type,
                    status=status,
                    filled_qty=cum_filled,
                    last_fill_qty=exec_qty,
                    avg_price=float(item.get("execPrice") or 0.0),
                    fee=float(item.get("execFee") or 0.0),
                    fee_asset=str(item.get("feeCurrency") or "USDT"),
                    timestamp=int(item.get("execTime") or 0),
                )
            )
    elif "wallet" in topic:
        for acct in data:
            for coin in acct.get("coin") or []:
                if str(coin.get("coin") or "").upper() == "USDT":
                    wb = float(coin.get("walletBalance") or 0.0)
                    avail = float(coin.get("availableToWithdraw") or wb)
                    events.append(
                        UserExecutionEvent(
                            event_type="BALANCE_UPDATE",
                            exchange="bybit",
                            usdt_free=avail,
                            usdt_total=wb,
                            timestamp=int(payload.get("creationTime") or 0),
                        )
                    )
    return events


class ExchangeUserDataStream:
    """Manages authenticated Exchange Private User Data WebSocket for instant fill/SL sync."""

    def __init__(
        self,
        execution_mode: str = "PAPER_LOCAL",
        exchange_id: str = "binance",
        market_type: str = "spot",
        api_key: str = "",
        api_secret: str = "",
        enabled: bool = True,
        on_event: Callable[[UserExecutionEvent], Awaitable[None]] | None = None,
    ) -> None:
        self.execution_mode = execution_mode.strip().upper()
        self.exchange_id = exchange_id.strip().lower()
        self.market_type = "futures" if market_type.strip().lower() == "futures" else "spot"
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.enabled = bool(enabled)
        self._on_event = on_event

        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

        self.connected: bool = False
        self.event_count: int = 0
        self.last_event_at: float = 0.0
        self.last_error: str | None = None

    @property
    def should_run(self) -> bool:
        return bool(
            self.enabled
            and self.execution_mode in ("EXCHANGE_TESTNET", "EXCHANGE_LIVE")
            and self.api_key
            and self.api_secret
        )

    async def start(self) -> None:
        if not self.should_run:
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._reconnect_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="exchange-user-ws")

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

    async def reconfigure(
        self,
        execution_mode: str,
        exchange_id: str,
        market_type: str,
        api_key: str,
        api_secret: str,
        enabled: bool,
    ) -> None:
        clean_mode = execution_mode.strip().upper()
        clean_ex = exchange_id.strip().lower()
        clean_mt = "futures" if market_type.strip().lower() == "futures" else "spot"
        changed = (
            clean_mode != self.execution_mode
            or clean_ex != self.exchange_id
            or clean_mt != self.market_type
            or api_key.strip() != self.api_key
            or api_secret.strip() != self.api_secret
            or bool(enabled) != self.enabled
        )
        self.execution_mode = clean_mode
        self.exchange_id = clean_ex
        self.market_type = clean_mt
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.enabled = bool(enabled)

        if not self.should_run:
            await self.stop()
        elif changed:
            if self._task is None or self._task.done():
                await self.start()
            else:
                self._reconnect_event.set()

    def status_dict(self) -> dict[str, Any]:
        age_sec = round(time.time() - self.last_event_at, 1) if self.last_event_at > 0 else None
        return {
            "enabled": self.enabled,
            "active": self.should_run,
            "connected": self.connected,
            "exchange": self.exchange_id,
            "market_type": self.market_type,
            "mode": self.execution_mode,
            "event_count": self.event_count,
            "last_event_age_sec": age_sec,
            "last_error": self.last_error,
        }

    async def _run_loop(self) -> None:
        backoff = 3.0
        while not self._stop_event.is_set() and self.should_run:
            self._reconnect_event.clear()
            try:
                if self.exchange_id == "bybit":
                    await self._consume_bybit_private()
                else:
                    await self._consume_binance_private()
                backoff = 3.0
            except asyncio.CancelledError:
                self.connected = False
                raise
            except Exception as exc:  # noqa: BLE001
                self.connected = False
                self.last_error = str(exc)
                logger.warning("Private User WS (%s/%s) error: %s", self.exchange_id, self.market_type, exc)

            if not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2.0, 60.0)

    def _binance_endpoints(self) -> tuple[str, str]:
        is_testnet = self.execution_mode == "EXCHANGE_TESTNET"
        if self.market_type == "futures":
            if is_testnet:
                return "https://testnet.binancefuture.com/fapi/v1/listenKey", "wss://stream.binancefuture.com/ws"
            return "https://fapi.binance.com/fapi/v1/listenKey", "wss://fstream.binance.com/ws"
        if is_testnet:
            return "https://testnet.binance.vision/api/v3/userDataStream", "wss://ws-api.testnet.binance.vision/ws-api/v3"
        return "https://api.binance.com/api/v3/userDataStream", "wss://stream.binance.com:9443/ws"

    async def _consume_binance_private(self) -> None:
        if self.market_type == "spot":
            await self._consume_binance_spot_ws_api()
            return

        rest_url, ws_base = self._binance_endpoints()
        headers = {"X-MBX-APIKEY": self.api_key}
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.post(rest_url, headers=headers)
            resp.raise_for_status()
            listen_key = str(resp.json().get("listenKey") or "")
            if not listen_key:
                raise RuntimeError("Binance tidak mengembalikan listenKey.")

            ws_url = f"{ws_base}/{listen_key}"
            keepalive_task = asyncio.create_task(
                self._binance_keepalive(http, rest_url, headers, listen_key)
            )
            try:
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
                    self.connected = True
                    self.last_error = None
                    logger.info("Connected Binance FUTURES Private User Data WS")
                    while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                        except asyncio.TimeoutError:
                            continue
                        payload = json.loads(raw)
                        ev = parse_binance_futures_event(payload)
                        if ev is not None:
                            await self._dispatch_event(ev)
            finally:
                keepalive_task.cancel()
                try:
                    await keepalive_task
                except asyncio.CancelledError:
                    pass

    async def _consume_binance_spot_ws_api(self) -> None:
        """Connect to Binance Spot WS-API v3 via userDataStream.subscribe.signature."""
        is_testnet = self.execution_mode == "EXCHANGE_TESTNET"
        time_url = (
            "https://testnet.binance.vision/api/v3/time"
            if is_testnet
            else "https://api.binance.com/api/v3/time"
        )
        ws_url = (
            "wss://ws-api.testnet.binance.vision/ws-api/v3"
            if is_testnet
            else "wss://ws-api.binance.com:443/ws-api/v3"
        )

        srv_ts = int(time.time() * 1000)
        try:
            async with httpx.AsyncClient(timeout=8.0) as http:
                t_resp = await http.get(time_url)
                if t_resp.status_code == 200:
                    srv_ts = int(t_resp.json().get("serverTime") or srv_ts)
        except Exception:  # noqa: BLE001
            pass

        qs = f"apiKey={self.api_key}&timestamp={srv_ts}"
        sig = hmac.new(self.api_secret.encode("utf-8"), qs.encode("utf-8"), hashlib.sha256).hexdigest()
        sub_req = {
            "id": "octaviq-sub-1",
            "method": "userDataStream.subscribe.signature",
            "params": {"apiKey": self.api_key, "timestamp": srv_ts, "signature": sig},
        }

        async with websockets.connect(ws_url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
            await ws.send(json.dumps(sub_req))
            ack_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            ack = json.loads(ack_raw)
            if int(ack.get("status") or 0) != 200:
                raise RuntimeError(f"Binance Spot WS-API subscribe failed: {ack}")
            self.connected = True
            self.last_error = None
            logger.info("Connected Binance SPOT Private User Data WS-API v3 (%s)", "TESTNET" if is_testnet else "LIVE")
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                except asyncio.TimeoutError:
                    continue
                payload = json.loads(raw)
                ev = parse_binance_spot_event(payload)
                if ev is not None:
                    await self._dispatch_event(ev)

    async def _binance_keepalive(
        self,
        http: httpx.AsyncClient,
        rest_url: str,
        headers: dict[str, str],
        listen_key: str,
    ) -> None:
        while not self._stop_event.is_set() and not self._reconnect_event.is_set():
            await asyncio.sleep(25 * 60)
            try:
                await http.put(rest_url, headers=headers, params={"listenKey": listen_key})
            except Exception as exc:  # noqa: BLE001
                logger.debug("Binance listenKey keepalive failed: %s", exc)

    async def _consume_bybit_private(self) -> None:
        is_testnet = self.execution_mode == "EXCHANGE_TESTNET"
        ws_url = (
            "wss://stream-testnet.bybit.com/v5/private"
            if is_testnet
            else "wss://stream.bybit.com/v5/private"
        )
        time_url = (
            "https://api-testnet.bybit.com/v5/market/time"
            if is_testnet
            else "https://api.bybit.com/v5/market/time"
        )
        base_ms = int(time.time() * 1000)
        try:
            async with httpx.AsyncClient(timeout=8.0) as http:
                t_resp = await http.get(time_url)
                if t_resp.status_code == 200:
                    t_json = t_resp.json()
                    base_ms = int(
                        t_json.get("time")
                        or (int((t_json.get("result") or {}).get("timeSecond") or 0) * 1000)
                        or base_ms
                    )
        except Exception:  # noqa: BLE001
            pass
        expires = base_ms + 20000
        sig_payload = f"GET/realtime{expires}".encode("utf-8")
        signature = hmac.new(self.api_secret.encode("utf-8"), sig_payload, hashlib.sha256).hexdigest()

        async with websockets.connect(ws_url, ping_interval=20, ping_timeout=15, open_timeout=10) as ws:
            await ws.send(json.dumps({"op": "auth", "args": [self.api_key, expires, signature]}))
            auth_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            auth_ack = json.loads(auth_raw)
            if not auth_ack.get("success", False):
                raise RuntimeError(f"Bybit Private WS auth rejected: {auth_ack.get('ret_msg') or auth_ack}")
            await ws.send(json.dumps({"op": "subscribe", "args": ["execution", "wallet"]}))
            self.connected = True
            self.last_error = None
            logger.info("Connected Bybit Private User Data WS")
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=20.0)
                except asyncio.TimeoutError:
                    await ws.send(json.dumps({"op": "ping"}))
                    continue
                payload = json.loads(raw)
                for ev in parse_bybit_private_event(payload):
                    await self._dispatch_event(ev)

    async def _dispatch_event(self, ev: UserExecutionEvent) -> None:
        self.event_count += 1
        self.last_event_at = time.time()
        if self._on_event is not None:
            try:
                await self._on_event(ev)
            except Exception as exc:  # noqa: BLE001
                logger.warning("User WS event callback error: %s", exc)
