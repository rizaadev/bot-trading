"""Production execution broker: PAPER_LOCAL, verified EXCHANGE_TESTNET, and .env-armed EXCHANGE_LIVE.

Features:
- Idempotent clientOrderId + network-timeout order recovery (prevents duplicate fills).
- Pre-trade exchange market rules (minNotional, minAmount) + live bid-ask spread guard.
- MARKET, LIMIT_IOC, and SMART_MAKER (orderbook imbalance + limit-chasing + IOC fallback) execution.
- Exchange-native protective Stop-Loss placement, Break-Even/Trailing replacement, and cancellation.
- Live exchange balance & open-order reconciliation against local SQLite portfolio.
- Hard safety locks on EXCHANGE_LIVE (requires LIVE_TRADING_ARMED=true in .env + USD caps).
"""

from __future__ import annotations

import inspect
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import ccxt

logger = logging.getLogger(__name__)

ALLOWED_MODES = ("PAPER_LOCAL", "EXCHANGE_TESTNET", "EXCHANGE_LIVE")
SUPPORTED_EXCHANGES = ("binance", "bybit")
ALLOWED_ORDER_TYPES = ("MARKET", "LIMIT_IOC", "SMART_MAKER")


@dataclass
class OrderExecutionResult:
    broker_mode: str
    exchange: str
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: float
    fill_price: float
    notional: float
    fee: float
    slippage_cost: float
    exchange_order_id: str = ""
    client_order_id: str = ""
    sl_order_id: str = ""
    tp_order_id: str = ""
    order_type: str = "MARKET"
    spread_pct: float = 0.0
    ob_imbalance: float = 0.0
    maker_filled: bool = False
    status: str = "FILLED"
    note: str = ""


@dataclass
class PreflightResult:
    ok: bool
    reason: str = "OK"
    precise_qty: float = 0.0
    spread_pct: float = 0.0
    ob_imbalance: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    min_amount: float = 0.0
    min_notional: float = 0.0


@dataclass
class ReconciliationReport:
    mode: str
    exchange: str
    synced: bool
    timestamp: str
    exchange_usdt_free: float = 0.0
    exchange_usdt_total: float = 0.0
    open_orders_count: int = 0
    closed_externally: list[dict[str, Any]] = field(default_factory=list)
    missing_sl_symbols: list[str] = field(default_factory=list)
    discrepancies: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "exchange": self.exchange,
            "synced": self.synced,
            "timestamp": self.timestamp,
            "exchange_usdt_free": round(self.exchange_usdt_free, 4),
            "exchange_usdt_total": round(self.exchange_usdt_total, 4),
            "open_orders_count": self.open_orders_count,
            "closed_externally": self.closed_externally,
            "missing_sl_symbols": self.missing_sl_symbols,
            "discrepancies": self.discrepancies,
            "error": self.error,
        }


class ExecutionBroker:
    """Executes orders across PAPER_LOCAL, sandbox-verified TESTNET, or .env-armed LIVE."""

    def __init__(
        self,
        mode: str = "PAPER_LOCAL",
        testnet_exchange: str = "binance",
        api_key: str = "",
        api_secret: str = "",
        fee_rate: float = 0.001,
        injected_client: Any | None = None,
        live_trading_armed: bool = False,
        live_exchange: str = "binance",
        live_api_key: str = "",
        live_api_secret: str = "",
        live_max_order_usd: float = 100.0,
        live_max_total_exposure_usd: float = 500.0,
        order_type: str = "MARKET",
        enable_exchange_native_sl_tp: bool = True,
        max_spread_pct: float = 0.0035,
        market_type: str = "spot",
        futures_leverage: int = 1,
        smart_maker_wait_sec: float = 1.2,
        smart_maker_max_chases: int = 2,
    ) -> None:
        self.live_trading_armed = bool(live_trading_armed)
        self.mode = self._validate_mode(mode, self.live_trading_armed)
        self.testnet_exchange = self._validate_exchange(testnet_exchange)
        self.live_exchange = self._validate_exchange(live_exchange)
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.live_api_key = live_api_key.strip()
        self.live_api_secret = live_api_secret.strip()
        self.live_max_order_usd = float(live_max_order_usd)
        self.live_max_total_exposure_usd = float(live_max_total_exposure_usd)
        self.order_type = order_type.strip().upper() if order_type else "MARKET"
        if self.order_type not in ALLOWED_ORDER_TYPES:
            self.order_type = "MARKET"
        self.enable_exchange_native_sl_tp = bool(enable_exchange_native_sl_tp)
        self.max_spread_pct = float(max_spread_pct)
        self.market_type = "futures" if str(market_type).strip().lower() == "futures" else "spot"
        self.futures_leverage = max(1, min(5, int(futures_leverage or 1)))
        self.smart_maker_wait_sec = max(0.0, float(smart_maker_wait_sec))
        self.smart_maker_max_chases = max(1, int(smart_maker_max_chases))
        self.fee_rate = float(fee_rate)
        self._injected_client = injected_client
        self._client: Any | None = None
        self._futures_configured: set[tuple[str, int]] = set()

    @staticmethod
    def _validate_mode(mode: str, live_armed: bool) -> str:
        clean = mode.strip().upper()
        if clean not in ALLOWED_MODES:
            raise ValueError(
                f"Mode eksekusi tidak diizinkan: {mode}. Pilihan valid: {ALLOWED_MODES}."
            )
        if clean == "EXCHANGE_LIVE" and not live_armed:
            raise ValueError(
                "Mode EXCHANGE_LIVE tidak diizinkan sebelum LIVE_TRADING_ARMED=true diatur secara eksplisit di .env."
            )
        return clean

    @staticmethod
    def _validate_exchange(exchange_id: str) -> str:
        clean = exchange_id.strip().lower()
        if clean not in SUPPORTED_EXCHANGES:
            raise ValueError(f"Exchange tidak didukung: {exchange_id}. Pilihan: {SUPPORTED_EXCHANGES}")
        return clean

    @property
    def active_exchange_name(self) -> str:
        if self.mode == "EXCHANGE_LIVE":
            return self.live_exchange
        if self.mode == "EXCHANGE_TESTNET":
            return self.testnet_exchange
        return "local_paper"

    @property
    def has_testnet_credentials(self) -> bool:
        return bool(self._injected_client is not None or (self.api_key and self.api_secret))

    @property
    def has_live_credentials(self) -> bool:
        return bool(self._injected_client is not None or (self.live_api_key and self.live_api_secret))

    def reconfigure(
        self,
        mode: str | None = None,
        testnet_exchange: str | None = None,
        api_key: str | None = None,
        api_secret: str | None = None,
        fee_rate: float | None = None,
        live_trading_armed: bool | None = None,
        live_exchange: str | None = None,
        live_api_key: str | None = None,
        live_api_secret: str | None = None,
        live_max_order_usd: float | None = None,
        live_max_total_exposure_usd: float | None = None,
        order_type: str | None = None,
        enable_exchange_native_sl_tp: bool | None = None,
        max_spread_pct: float | None = None,
        market_type: str | None = None,
        futures_leverage: int | None = None,
    ) -> None:
        reset_client = False
        if live_trading_armed is not None:
            self.live_trading_armed = bool(live_trading_armed)
        if market_type is not None:
            clean_mt = "futures" if str(market_type).strip().lower() == "futures" else "spot"
            if clean_mt != self.market_type:
                self.market_type = clean_mt
                reset_client = True
        if futures_leverage is not None:
            lev = max(1, min(5, int(futures_leverage or 1)))
            if lev != self.futures_leverage:
                self.futures_leverage = lev
                self._futures_configured.clear()
        if mode is not None:
            new_mode = self._validate_mode(mode, self.live_trading_armed)
            if new_mode != self.mode:
                self.mode = new_mode
                reset_client = True
        if testnet_exchange is not None:
            new_ex = self._validate_exchange(testnet_exchange)
            if new_ex != self.testnet_exchange:
                self.testnet_exchange = new_ex
                reset_client = True
        if live_exchange is not None:
            new_lex = self._validate_exchange(live_exchange)
            if new_lex != self.live_exchange:
                self.live_exchange = new_lex
                reset_client = True
        if api_key is not None and api_key.strip() != self.api_key:
            self.api_key = api_key.strip()
            reset_client = True
        if api_secret is not None and api_secret.strip() != self.api_secret:
            self.api_secret = api_secret.strip()
            reset_client = True
        if live_api_key is not None and live_api_key.strip() != self.live_api_key:
            self.live_api_key = live_api_key.strip()
            reset_client = True
        if live_api_secret is not None and live_api_secret.strip() != self.live_api_secret:
            self.live_api_secret = live_api_secret.strip()
            reset_client = True
        if live_max_order_usd is not None:
            self.live_max_order_usd = float(live_max_order_usd)
        if live_max_total_exposure_usd is not None:
            self.live_max_total_exposure_usd = float(live_max_total_exposure_usd)
        if order_type is not None and order_type.strip().upper() in ALLOWED_ORDER_TYPES:
            self.order_type = order_type.strip().upper()
        if enable_exchange_native_sl_tp is not None:
            self.enable_exchange_native_sl_tp = bool(enable_exchange_native_sl_tp)
        if max_spread_pct is not None:
            self.max_spread_pct = float(max_spread_pct)
        if fee_rate is not None:
            self.fee_rate = float(fee_rate)
        if reset_client:
            self._client = None
            self._futures_configured.clear()

    def _get_exchange_client(self, force_testnet: bool = False) -> Any:
        """Instantiate CCXT client for verified Testnet OR explicitly armed Live exchange."""
        if self._injected_client is not None:
            return self._injected_client

        use_live = (self.mode == "EXCHANGE_LIVE") and not force_testnet
        target_ex = self.live_exchange if use_live else self.testnet_exchange
        default_type = (
            ("swap" if target_ex == "bybit" else "future")
            if self.market_type == "futures"
            else "spot"
        )
        if use_live:
            if not self.live_trading_armed:
                raise RuntimeError("SAFETY ABORT: LIVE_TRADING_ARMED tidak aktif di .env.")
            if not (self.live_api_key and self.live_api_secret):
                raise RuntimeError(
                    f"LIVE_API_KEY & LIVE_API_SECRET untuk {self.live_exchange.upper()} belum diisi."
                )
            if self._client is None:
                exchange_cls = getattr(ccxt, self.live_exchange)
                live_client = exchange_cls(
                    {
                        "apiKey": self.live_api_key,
                        "secret": self.live_api_secret,
                        "enableRateLimit": True,
                        "timeout": 15000,
                        "options": {
                            "defaultType": default_type,
                            "adjustForTimeDifference": True,
                            "recvWindow": 10000,
                        },
                    }
                )
                try:
                    if hasattr(live_client, "load_time_difference"):
                        live_client.load_time_difference()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Live load_time_difference skipped: %s", exc)
                self._client = live_client
            return self._client

        if not (self.api_key and self.api_secret):
            raise RuntimeError(
                f"API Key & Secret {self.testnet_exchange.upper()} Testnet belum diisi di Settings."
            )

        if self._client is None:
            exchange_cls = getattr(ccxt, self.testnet_exchange)
            client = exchange_cls(
                {
                    "apiKey": self.api_key,
                    "secret": self.api_secret,
                    "enableRateLimit": True,
                    "timeout": 15000,
                    "options": {
                        "defaultType": default_type,
                        "adjustForTimeDifference": True,
                        "recvWindow": 10000,
                    },
                }
            )
            if (
                self.testnet_exchange == "binance"
                and self.market_type == "futures"
                and hasattr(client, "enable_demo_trading")
            ):
                client.enable_demo_trading(True)
            else:
                client.set_sandbox_mode(True)
            api_urls = str(client.urls.get("api", "")).lower()
            if (
                "testnet" not in api_urls
                and "sandbox" not in api_urls
                and "binancefuture" not in api_urls
                and "demo-fapi" not in api_urls
                and "demo-api" not in api_urls
                and "api-demo" not in api_urls
            ):
                raise RuntimeError(
                    f"SAFETY ABORT: Gagal memverifikasi URL sandbox/testnet untuk {self.testnet_exchange}: {api_urls}"
                )
            try:
                if hasattr(client, "load_time_difference"):
                    client.load_time_difference()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Testnet load_time_difference skipped: %s", exc)
            self._client = client
        return self._client

    def _ensure_futures_margin_and_leverage(self, client: Any, symbol: str) -> None:
        if self.market_type != "futures":
            return
        key = (symbol, self.futures_leverage)
        if key in self._futures_configured:
            return
        try:
            if hasattr(client, "set_margin_mode"):
                client.set_margin_mode("isolated", symbol)
        except Exception as exc:  # noqa: BLE001
            logger.debug("set_margin_mode(isolated) skipped for %s: %s", symbol, exc)
        try:
            if hasattr(client, "set_leverage"):
                client.set_leverage(self.futures_leverage, symbol)
        except Exception as exc:  # noqa: BLE001
            logger.debug("set_leverage(%dx) skipped for %s: %s", self.futures_leverage, symbol, exc)
        self._futures_configured.add(key)

    def test_testnet_connection(self) -> dict[str, Any]:
        """Verify active exchange (Testnet or Live) credentials and non-zero balances."""
        try:
            client = self._get_exchange_client(force_testnet=(self.mode != "EXCHANGE_LIVE"))
            bal = client.fetch_balance()
            totals = bal.get("total", {}) or {}
            free = bal.get("free", {}) or {}
            assets = {
                asset: {
                    "total": round(float(amount), 6),
                    "free": round(float(free.get(asset, 0.0) or 0.0), 6),
                }
                for asset, amount in totals.items()
                if amount is not None and float(amount) > 0
            }
            usdt_free = float(free.get("USDT", 0.0) or 0.0)
            return {
                "connected": True,
                "mode": self.mode,
                "exchange": self.active_exchange_name if self.mode != "PAPER_LOCAL" else self.testnet_exchange,
                "market_type": self.market_type,
                "futures_2way_ready": bool(self.market_type == "futures" and usdt_free >= 10.0),
                "sandbox_verified": self.mode != "EXCHANGE_LIVE",
                "balances": assets,
                "error": None,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "connected": False,
                "mode": self.mode,
                "exchange": self.active_exchange_name if self.mode != "PAPER_LOCAL" else self.testnet_exchange,
                "market_type": self.market_type,
                "futures_2way_ready": False,
                "sandbox_verified": False,
                "balances": {},
                "error": str(exc),
            }

    @staticmethod
    def _new_client_order_id(symbol: str, side: str) -> str:
        clean_sym = symbol.replace("/", "").replace("-", "").upper()[:10]
        return f"octaviq_{clean_sym}_{side[0]}_{uuid.uuid4().hex[:10]}"

    def _client_order_params(self, client_order_id: str) -> dict[str, Any]:
        ex = self.active_exchange_name
        if ex == "bybit":
            return {"orderLinkId": client_order_id}
        return {"newClientOrderId": client_order_id}

    def _exchange_symbol(self, client: Any, symbol: str) -> str:
        """Map canonical BASE/QUOTE to CCXT perpetual symbol (BASE/QUOTE:QUOTE) when on Futures."""
        sym = symbol.upper().strip()
        if self.market_type == "futures" and "/" in sym and ":" not in sym:
            quote = sym.split("/", 1)[1]
            perp_sym = f"{sym}:{quote}"
            try:
                if not getattr(client, "markets", None) and hasattr(client, "load_markets"):
                    client.load_markets()
                markets = getattr(client, "markets", None) or {}
                if perp_sym in markets:
                    return perp_sym
            except Exception as exc:  # noqa: BLE001
                logger.debug("Market symbol mapping fallback for %s: %s", sym, exc)
        return sym

    def _resolve_order_filled(
        self, client: Any, ex_symbol: str, order: dict[str, Any], fallback_qty: float
    ) -> tuple[float, float | None, float | None]:
        """Resolve true filled qty without misreading explicit 0.0 as falsy."""
        raw_filled = order.get("filled")
        status = str(order.get("status") or "").lower()
        oid = str(order.get("id") or "")

        if raw_filled is None and oid and hasattr(client, "fetch_order"):
            try:
                params = {"acknowledged": True} if self.active_exchange_name == "bybit" else {}
                refreshed = client.fetch_order(oid, ex_symbol, params) if params else client.fetch_order(oid, ex_symbol)
                if isinstance(refreshed, dict):
                    order = refreshed
                    raw_filled = order.get("filled")
                    status = str(order.get("status") or "").lower()
            except Exception as exc:  # noqa: BLE001
                logger.debug("fetch_order fill lookup skipped for %s (%s): %s", oid, ex_symbol, exc)

        if raw_filled is not None:
            filled = float(raw_filled)
        elif status in ("canceled", "cancelled", "rejected", "expired"):
            filled = 0.0
        else:
            filled = float(order.get("amount") or fallback_qty)

        avg = order.get("average") or order.get("price")
        cost = order.get("cost")
        return filled, (float(avg) if avg is not None else None), (float(cost) if cost is not None else None)

    def _exchange_has_open_position(self, client: Any, ex_symbol: str, symbol: str, pos_side: str) -> bool:
        """Check if exchange currently holds a non-zero position/balance for this symbol."""
        try:
            if self.market_type == "futures" and hasattr(client, "fetch_positions"):
                positions = client.fetch_positions([ex_symbol]) or []
                for p in positions:
                    contracts = abs(float(p.get("contracts") or 0.0))
                    info_sz = abs(float((p.get("info") or {}).get("size") or 0.0))
                    if contracts > 0.0 or info_sz > 0.0:
                        return True
                return False
            if hasattr(client, "fetch_balance"):
                bal = client.fetch_balance() or {}
                base = symbol.split("/", 1)[0].upper()
                tot = float((bal.get("total") or {}).get(base, 0.0) or 0.0)
                return tot > 0.0
        except Exception as exc:  # noqa: BLE001
            logger.debug("Exchange open-position check failed for %s: %s", ex_symbol, exc)
        return True

    def preflight_buy_check(
        self,
        symbol: str,
        qty: float,
        market_price: float,
        current_total_exposure_usd: float = 0.0,
    ) -> PreflightResult:
        """Validate live hard caps, exchange minNotional/minAmount, and orderbook spread."""
        notional = qty * market_price
        if self.mode == "EXCHANGE_LIVE":
            if not self.live_trading_armed:
                return PreflightResult(ok=False, reason="EXCHANGE_LIVE tidak di-arm di .env.")
            if notional > self.live_max_order_usd:
                return PreflightResult(
                    ok=False,
                    reason=(
                        f"Order live ${notional:.2f} melebihi batas keras LIVE_MAX_ORDER_USD "
                        f"(${self.live_max_order_usd:.2f})."
                    ),
                )
            if (current_total_exposure_usd + notional) > self.live_max_total_exposure_usd:
                return PreflightResult(
                    ok=False,
                    reason=(
                        f"Total eksposur live ${(current_total_exposure_usd + notional):.2f} "
                        f"melebihi batas LIVE_MAX_TOTAL_EXPOSURE_USD (${self.live_max_total_exposure_usd:.2f})."
                    ),
                )

        if self.mode == "PAPER_LOCAL":
            return PreflightResult(ok=True, precise_qty=qty)

        client = self._get_exchange_client()
        ex_symbol = self._exchange_symbol(client, symbol)
        precise_qty = self._format_amount(client, ex_symbol, qty)
        min_amount = 0.0
        min_notional = 0.0

        try:
            if not getattr(client, "markets", None) and hasattr(client, "load_markets"):
                client.load_markets()
            mkt = (getattr(client, "markets", None) or {}).get(ex_symbol) or {}
            limits = mkt.get("limits") or {}
            min_amount = float(((limits.get("amount") or {}).get("min")) or 0.0)
            min_notional = float(((limits.get("cost") or {}).get("min")) or 0.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Market metadata lookup skipped for %s: %s", ex_symbol, exc)

        if min_amount > 0 and precise_qty < min_amount:
            return PreflightResult(
                ok=False,
                reason=f"Qty {precise_qty} di bawah batas minimum exchange ({min_amount}).",
                precise_qty=precise_qty,
                min_amount=min_amount,
                min_notional=min_notional,
            )
        if min_notional > 0 and (precise_qty * market_price) < min_notional:
            return PreflightResult(
                ok=False,
                reason=f"Notional ${(precise_qty * market_price):.2f} di bawah minNotional exchange (${min_notional:.2f}).",
                precise_qty=precise_qty,
                min_amount=min_amount,
                min_notional=min_notional,
            )

        ob = self._analyze_orderbook(client, ex_symbol)
        bid = ob["bid"]
        ask = ob["ask"]
        spread_pct = ob["spread_pct"]
        ob_imbalance = ob["imbalance"]
        if spread_pct > 0 and spread_pct > self.max_spread_pct:
            return PreflightResult(
                ok=False,
                reason=(
                    f"Orderbook spread terlalu lebar ({spread_pct * 100:.2f}% > batas "
                    f"{self.max_spread_pct * 100:.2f}%)."
                ),
                precise_qty=precise_qty,
                spread_pct=spread_pct,
                ob_imbalance=ob_imbalance,
                bid=bid,
                ask=ask,
                min_amount=min_amount,
                min_notional=min_notional,
            )

        return PreflightResult(
            ok=True,
            precise_qty=precise_qty,
            spread_pct=spread_pct,
            ob_imbalance=ob_imbalance,
            bid=bid,
            ask=ask,
            min_amount=min_amount,
            min_notional=min_notional,
        )

    @staticmethod
    def _analyze_orderbook(client: Any, symbol: str, depth: int = 5) -> dict[str, float]:
        """Compute top-of-book bid/ask/spread and bid-ask volume imbalance [-1..+1]."""
        try:
            if hasattr(client, "fetch_order_book"):
                ob = client.fetch_order_book(symbol, depth)
                bids = ob.get("bids") or []
                asks = ob.get("asks") or []
                if bids and asks:
                    bid = float(bids[0][0])
                    ask = float(asks[0][0])
                    mid = (bid + ask) / 2.0
                    spread = ((ask - bid) / mid) if (mid > 0 and ask >= bid) else 0.0
                    bid_vol = sum(float(lv[1]) for lv in bids[:depth] if len(lv) >= 2)
                    ask_vol = sum(float(lv[1]) for lv in asks[:depth] if len(lv) >= 2)
                    tot = bid_vol + ask_vol
                    imb = ((bid_vol - ask_vol) / tot) if tot > 0 else 0.0
                    return {
                        "bid": bid,
                        "ask": ask,
                        "mid": mid,
                        "spread_pct": spread,
                        "bid_vol": bid_vol,
                        "ask_vol": ask_vol,
                        "imbalance": round(imb, 4),
                    }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Order book analysis fallback for %s: %s", symbol, exc)
        return {
            "bid": 0.0,
            "ask": 0.0,
            "mid": 0.0,
            "spread_pct": 0.0,
            "bid_vol": 0.0,
            "ask_vol": 0.0,
            "imbalance": 0.0,
        }

    @staticmethod
    def _measure_spread(client: Any, symbol: str) -> tuple[float, float, float]:
        """Measure top-of-book bid/ask spread without failing mock clients lacking fetch_order_book."""
        ob = ExecutionBroker._analyze_orderbook(client, symbol, depth=5)
        return ob["bid"], ob["ask"], ob["spread_pct"]

    def _recover_order_by_client_id(self, client: Any, symbol: str, client_order_id: str) -> dict[str, Any] | None:
        """Lookup an order after network timeout to guarantee idempotency."""
        try:
            if hasattr(client, "fetch_orders"):
                recent = client.fetch_orders(symbol, limit=15) or []
                for o in reversed(recent):
                    info = o.get("info") or {}
                    cid = str(o.get("clientOrderId") or info.get("clientOrderId") or info.get("orderLinkId") or "")
                    if cid == client_order_id:
                        return o
            if hasattr(client, "fetch_open_orders"):
                opens = client.fetch_open_orders(symbol) or []
                for o in opens:
                    info = o.get("info") or {}
                    cid = str(o.get("clientOrderId") or info.get("clientOrderId") or info.get("orderLinkId") or "")
                    if cid == client_order_id:
                        return o
        except Exception as exc:  # noqa: BLE001
            logger.warning("Order recovery lookup failed for %s (%s): %s", symbol, client_order_id, exc)
        return None

    def _submit_smart_maker_order(
        self,
        client: Any,
        symbol: str,
        side: Literal["BUY", "SELL"],
        precise_qty: float,
        ref_price: float,
        client_order_id: str,
        reduce_only: bool = False,
    ) -> tuple[dict[str, Any], bool, float]:
        """Attempt post-only / best-bid(ask) limit chases before falling back to IOC/Market."""
        if not hasattr(client, "create_order"):
            fallback = self._submit_standard_order(
                client, symbol, side, precise_qty, ref_price, client_order_id, reduce_only, force_ioc=True
            )
            return fallback, False, 0.0

        ob = self._analyze_orderbook(client, symbol)
        imbalance = float(ob.get("imbalance", 0.0))
        adverse_pressure = (side == "BUY" and imbalance > 0.65) or (side == "SELL" and imbalance < -0.65)
        max_chases = 1 if adverse_pressure else self.smart_maker_max_chases

        remaining = float(precise_qty)
        total_filled = 0.0
        total_cost = 0.0
        maker_filled_qty = 0.0
        last_order_id = ""
        last_fee: dict[str, Any] = {}

        for attempt in range(max_chases):
            if remaining <= 0:
                break
            if attempt > 0:
                ob = self._analyze_orderbook(client, symbol)
            raw_limit = ob["bid"] if side == "BUY" and ob["bid"] > 0 else (
                ob["ask"] if side == "SELL" and ob["ask"] > 0 else ref_price
            )
            limit_price = self._format_price(client, symbol, raw_limit)
            chase_cid = f"{client_order_id}_m{attempt}"
            params = self._client_order_params(chase_cid)
            if reduce_only and self.market_type == "futures":
                params["reduceOnly"] = True

            placed: dict[str, Any] | None = None
            post_only_tif = "PostOnly" if self.active_exchange_name == "bybit" else "GTX"
            for tif in (post_only_tif, "GTC"):
                try:
                    attempt_params = {**params, "timeInForce": tif}
                    placed = client.create_order(
                        symbol, "limit", side.lower(), self._format_amount(client, symbol, remaining), limit_price, attempt_params
                    )
                    break
                except (ccxt.NetworkError, ccxt.RequestTimeout, TimeoutError) as exc:
                    logger.warning("Smart maker timeout on %s (%s); recovering order...", symbol, chase_cid)
                    recovered = self._recover_order_by_client_id(client, symbol, chase_cid)
                    if recovered is not None:
                        placed = recovered
                        break
                    logger.debug("Smart maker TIF %s timeout unrecovered for %s: %s", tif, symbol, exc)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Smart maker TIF %s rejected for %s: %s", tif, symbol, exc)

            if placed is None:
                break

            oid = str(placed.get("id", ""))
            last_order_id = oid or last_order_id
            status = str(placed.get("status", "")).lower()
            filled_now = float(placed.get("filled") or 0.0)
            avg_now = float(placed.get("average") or placed.get("price") or limit_price)

            if status not in ("closed", "filled") and filled_now < remaining and oid:
                if self.smart_maker_wait_sec > 0:
                    time.sleep(self.smart_maker_wait_sec)
                if hasattr(client, "fetch_order"):
                    try:
                        fo_params = {"acknowledged": True} if self.active_exchange_name == "bybit" else {}
                        refreshed = client.fetch_order(oid, symbol, fo_params) if fo_params else client.fetch_order(oid, symbol)
                        if refreshed:
                            placed = refreshed
                            filled_now = float(refreshed.get("filled") or 0.0)
                            avg_now = float(refreshed.get("average") or refreshed.get("price") or limit_price)
                            status = str(refreshed.get("status", "")).lower()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("fetch_order during smart maker failed for %s: %s", symbol, exc)

            if filled_now > 0:
                use_qty = min(remaining, filled_now)
                total_filled += use_qty
                maker_filled_qty += use_qty
                total_cost += float(placed.get("cost") or (use_qty * avg_now))
                remaining = max(0.0, remaining - use_qty)
                if placed.get("fee"):
                    last_fee = placed["fee"]

            if remaining <= precise_qty * 0.01 or status in ("closed", "filled"):
                avg_px = (total_cost / total_filled) if total_filled > 0 else limit_price
                return (
                    {
                        "id": last_order_id,
                        "filled": total_filled,
                        "amount": total_filled,
                        "average": avg_px,
                        "price": avg_px,
                        "cost": total_cost,
                        "fee": last_fee,
                        "status": "closed",
                    },
                    True,
                    imbalance,
                )

            if oid and hasattr(client, "cancel_order"):
                try:
                    client.cancel_order(oid, symbol)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("cancel_order during smart maker failed for %s: %s", oid, exc)
                    # Reconcile last-millisecond fill before retrying or falling back to IOC
                    if hasattr(client, "fetch_order"):
                        try:
                            fo_params = {"acknowledged": True} if self.active_exchange_name == "bybit" else {}
                            after_cancel = (
                                client.fetch_order(oid, symbol, fo_params)
                                if fo_params
                                else client.fetch_order(oid, symbol)
                            )
                            if isinstance(after_cancel, dict):
                                late_filled = float(after_cancel.get("filled") or 0.0)
                                delta_filled = max(0.0, late_filled - filled_now)
                                if delta_filled > 0:
                                    use_late = min(remaining, delta_filled)
                                    late_px = float(after_cancel.get("average") or after_cancel.get("price") or limit_price)
                                    total_filled += use_late
                                    maker_filled_qty += use_late
                                    total_cost += use_late * late_px
                                    remaining = max(0.0, remaining - use_late)
                        except Exception:  # noqa: BLE001
                            pass

        if remaining > 0:
            rem_qty = self._format_amount(client, symbol, remaining)
            fb_cid = f"{client_order_id}_ioc"
            fb = self._submit_standard_order(
                client, symbol, side, rem_qty, ref_price, fb_cid, reduce_only, force_ioc=True
            )
            fb_filled, fb_px_opt, fb_cost_opt = self._resolve_order_filled(client, symbol, fb, rem_qty)
            if fb_filled <= 0.0 and reduce_only:
                # Closing an open position must not get stranded by a tight IOC limit -> market close fallback
                fb_mkt = self._submit_standard_order(
                    client, symbol, side, rem_qty, ref_price, f"{client_order_id}_mkt", reduce_only, force_ioc=False
                )
                fb = fb_mkt
                fb_filled, fb_px_opt, fb_cost_opt = self._resolve_order_filled(client, symbol, fb_mkt, rem_qty)
            fb_px = fb_px_opt if (fb_px_opt and fb_px_opt > 0) else ref_price
            fb_cost = fb_cost_opt if (fb_cost_opt and fb_cost_opt > 0) else (fb_filled * fb_px)
            total_filled += fb_filled
            total_cost += fb_cost
            last_order_id = str(fb.get("id") or last_order_id)
            if fb.get("fee"):
                last_fee = fb["fee"]

        avg_px = (total_cost / total_filled) if total_filled > 0 else ref_price
        mostly_maker = total_filled > 0 and (maker_filled_qty / total_filled) >= 0.5
        return (
            {
                "id": last_order_id,
                "filled": total_filled,
                "amount": total_filled,
                "average": avg_px,
                "price": avg_px,
                "cost": total_cost,
                "fee": last_fee,
                "status": "closed",
            },
            mostly_maker,
            imbalance,
        )

    def _submit_standard_order(
        self,
        client: Any,
        symbol: str,
        side: Literal["BUY", "SELL"],
        precise_qty: float,
        ref_price: float,
        client_order_id: str,
        reduce_only: bool = False,
        force_ioc: bool = False,
        explicit_limit_price: float | None = None,
        force_market: bool = False,
    ) -> dict[str, Any]:
        params = self._client_order_params(client_order_id)
        if reduce_only and self.market_type == "futures":
            params["reduceOnly"] = True
        try:
            if explicit_limit_price is not None and explicit_limit_price > 0 and hasattr(client, "create_order"):
                limit_price = self._format_price(client, symbol, float(explicit_limit_price))
                ioc_params = {**params, "timeInForce": "IOC"}
                return client.create_order(symbol, "limit", side.lower(), precise_qty, limit_price, ioc_params)

            if not force_market and (force_ioc or self.order_type == "LIMIT_IOC") and hasattr(client, "create_order"):
                cap_mult = (1.0 + self.max_spread_pct) if side == "BUY" else max(0.5, 1.0 - self.max_spread_pct)
                limit_price = self._format_price(client, symbol, ref_price * cap_mult)
                ioc_params = {**params, "timeInForce": "IOC"}
                return client.create_order(symbol, "limit", side.lower(), precise_qty, limit_price, ioc_params)

            fn = client.create_market_buy_order if side == "BUY" else client.create_market_sell_order
            sig = inspect.signature(fn)
            if len(sig.parameters) >= 3 or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                return fn(symbol, precise_qty, params)
            return fn(symbol, precise_qty)
        except (ccxt.NetworkError, ccxt.RequestTimeout, TimeoutError) as exc:
            logger.warning(
                "Network timeout on %s %s (%s); checking exchange for idempotent recovery...",
                side,
                symbol,
                client_order_id,
            )
            recovered = self._recover_order_by_client_id(client, symbol, client_order_id)
            if recovered is not None:
                logger.info("Recovered order %s from exchange after timeout.", recovered.get("id"))
                return recovered
            raise exc

    def _submit_exchange_order(
        self,
        client: Any,
        symbol: str,
        side: Literal["BUY", "SELL"],
        precise_qty: float,
        ref_price: float,
        client_order_id: str,
        reduce_only: bool = False,
        limit_price: float | None = None,
        force_order_type: str | None = None,
    ) -> dict[str, Any]:
        eff_ot = str(force_order_type or self.order_type).upper()
        if limit_price is not None and limit_price > 0:
            return self._submit_standard_order(
                client=client,
                symbol=symbol,
                side=side,
                precise_qty=precise_qty,
                ref_price=ref_price,
                client_order_id=client_order_id,
                reduce_only=reduce_only,
                explicit_limit_price=limit_price,
            )
        if eff_ot == "SMART_MAKER":
            order, maker_hit, imbalance = self._submit_smart_maker_order(
                client=client,
                symbol=symbol,
                side=side,
                precise_qty=precise_qty,
                ref_price=ref_price,
                client_order_id=client_order_id,
                reduce_only=reduce_only,
            )
            order["_maker_filled"] = maker_hit
            order["_ob_imbalance"] = imbalance
            return order
        return self._submit_standard_order(
            client=client,
            symbol=symbol,
            side=side,
            precise_qty=precise_qty,
            ref_price=ref_price,
            client_order_id=client_order_id,
            reduce_only=reduce_only,
            force_ioc=(eff_ot == "LIMIT_IOC"),
            force_market=(eff_ot == "MARKET"),
        )

    def execute_entry(
        self,
        pos_side: Literal["LONG", "SHORT"],
        symbol: str,
        qty: float,
        market_price: float,
        expected_entry: float,
        expected_fee: float,
        expected_slippage: float,
        stop_loss: float = 0.0,
        take_profit: float = 0.0,
        current_total_exposure_usd: float = 0.0,
        limit_price: float | None = None,
        force_order_type: str | None = None,
    ) -> OrderExecutionResult:
        """Execute a LONG (BUY) or SHORT (SELL) entry on local paper, Testnet, or armed Live."""
        clean_pos_side = "SHORT" if str(pos_side).upper() == "SHORT" else "LONG"
        order_side: Literal["BUY", "SELL"] = "SELL" if clean_pos_side == "SHORT" else "BUY"
        client_oid = self._new_client_order_id(symbol, order_side)
        eff_ot = str(force_order_type or self.order_type).upper()

        if self.mode == "PAPER_LOCAL":
            is_limit = limit_price is not None and limit_price > 0
            is_maker = is_limit or eff_ot == "SMART_MAKER"
            sim_px = float(limit_price) if is_limit else (market_price if eff_ot == "SMART_MAKER" else expected_entry)
            sim_fee = (expected_fee * 0.4) if is_maker else expected_fee
            sim_slip = 0.0 if is_maker else expected_slippage
            return OrderExecutionResult(
                broker_mode="PAPER_LOCAL",
                exchange="local_paper",
                symbol=symbol,
                side=order_side,
                qty=qty,
                fill_price=sim_px,
                notional=qty * sim_px,
                fee=sim_fee,
                slippage_cost=sim_slip,
                exchange_order_id="",
                client_order_id=client_oid,
                order_type="LIMIT" if is_limit else eff_ot,
                maker_filled=is_maker,
                status="FILLED",
                note=f"Simulated local {clean_pos_side} paper fill ({'LIMIT' if is_limit else eff_ot})",
            )

        pre = self.preflight_buy_check(
            symbol=symbol,
            qty=qty,
            market_price=market_price,
            current_total_exposure_usd=current_total_exposure_usd,
        )
        if not pre.ok:
            raise RuntimeError(f"Pre-trade check ditolak ({symbol} {clean_pos_side}): {pre.reason}")

        client = self._get_exchange_client()
        ex_symbol = self._exchange_symbol(client, symbol)
        self._ensure_futures_margin_and_leverage(client, ex_symbol)
        order = self._submit_exchange_order(
            client=client,
            symbol=ex_symbol,
            side=order_side,
            precise_qty=pre.precise_qty,
            ref_price=market_price,
            client_order_id=client_oid,
            reduce_only=False,
            limit_price=limit_price,
            force_order_type=eff_ot,
        )
        filled_qty, avg_opt, cost_opt = self._resolve_order_filled(client, ex_symbol, order, pre.precise_qty)
        if filled_qty <= 0:
            raise RuntimeError(
                f"Order {'LIMIT @ ' + str(limit_price) if limit_price else eff_ot} untuk {symbol} tidak terisi langsung (filled=0)."
            )

        fill_price = avg_opt if (avg_opt and avg_opt > 0) else expected_entry
        notional = cost_opt if (cost_opt and cost_opt > 0) else (filled_qty * fill_price)
        fee_info = order.get("fee") or {}
        fee_cost = float(fee_info.get("cost") or (notional * self.fee_rate))
        if fee_info.get("currency") and fee_info.get("currency") != "USDT":
            fee_cost = notional * self.fee_rate

        sl_order_id = ""
        tp_order_id = ""
        if self.enable_exchange_native_sl_tp and stop_loss > 0:
            prot = self.place_protective_orders(
                symbol=symbol,
                qty=filled_qty,
                stop_loss=stop_loss,
                take_profit=take_profit if take_profit > 0 else None,
                pos_side=clean_pos_side,
            )
            sl_order_id = prot.get("sl_order_id", "")
            tp_order_id = prot.get("tp_order_id", "")

        slip = (
            max(0.0, filled_qty * (market_price - fill_price))
            if clean_pos_side == "SHORT"
            else max(0.0, filled_qty * (fill_price - market_price))
        )
        return OrderExecutionResult(
            broker_mode=self.mode,
            exchange=self.active_exchange_name,
            symbol=symbol,
            side=order_side,
            qty=filled_qty,
            fill_price=fill_price,
            notional=notional,
            fee=fee_cost,
            slippage_cost=slip,
            exchange_order_id=str(order.get("id", "")),
            client_order_id=client_oid,
            sl_order_id=sl_order_id,
            tp_order_id=tp_order_id,
            order_type="LIMIT" if (limit_price is not None and limit_price > 0) else eff_ot,
            spread_pct=pre.spread_pct,
            ob_imbalance=float(order.get("_ob_imbalance", pre.ob_imbalance)),
            maker_filled=bool(order.get("_maker_filled", False)),
            status=str(order.get("status", "closed")).upper(),
            note=f"Executed {clean_pos_side} on {self.active_exchange_name.upper()} ({self.mode})",
        )

    def execute_exit(
        self,
        pos_side: Literal["LONG", "SHORT"],
        symbol: str,
        qty: float,
        raw_exit_price: float,
        expected_exit: float,
        expected_fee: float,
        expected_slippage: float,
        sl_order_id: str = "",
        tp_order_id: str = "",
    ) -> OrderExecutionResult:
        """Close a LONG (SELL) or SHORT (BUY-to-cover) position locally or on exchange."""
        clean_pos_side = "SHORT" if str(pos_side).upper() == "SHORT" else "LONG"
        order_side: Literal["BUY", "SELL"] = "BUY" if clean_pos_side == "SHORT" else "SELL"
        client_oid = self._new_client_order_id(symbol, order_side)

        if self.mode == "PAPER_LOCAL":
            is_maker = self.order_type == "SMART_MAKER"
            sim_px = raw_exit_price if is_maker else expected_exit
            sim_fee = (expected_fee * 0.4) if is_maker else expected_fee
            sim_slip = 0.0 if is_maker else expected_slippage
            return OrderExecutionResult(
                broker_mode="PAPER_LOCAL",
                exchange="local_paper",
                symbol=symbol,
                side=order_side,
                qty=qty,
                fill_price=sim_px,
                notional=qty * sim_px,
                fee=sim_fee,
                slippage_cost=sim_slip,
                exchange_order_id="",
                client_order_id=client_oid,
                order_type=self.order_type,
                maker_filled=is_maker,
                status="FILLED",
                note=f"Simulated local {clean_pos_side} exit fill ({self.order_type})",
            )

        if sl_order_id or tp_order_id:
            self.cancel_protective_orders(symbol, sl_order_id=sl_order_id, tp_order_id=tp_order_id)

        client = self._get_exchange_client()
        ex_symbol = self._exchange_symbol(client, symbol)
        precise_qty = self._format_amount(client, ex_symbol, qty)
        try:
            order = self._submit_exchange_order(
                client=client,
                symbol=ex_symbol,
                side=order_side,
                precise_qty=precise_qty,
                ref_price=raw_exit_price,
                client_order_id=client_oid,
                reduce_only=(self.market_type == "futures"),
            )
        except Exception as exc:  # noqa: BLE001
            err_l = str(exc).lower()
            is_missing_pos_err = any(
                tok in err_l
                for tok in ("insufficient", "170131", "110017", "position is zero", "reduceonly", "reduce_only", "zero")
            )
            if is_missing_pos_err and not self._exchange_has_open_position(client, ex_symbol, symbol, clean_pos_side):
                logger.warning(
                    "Exchange holds 0 open position for %s (%s); closing stale local record cleanly.",
                    ex_symbol,
                    exc,
                )
                return OrderExecutionResult(
                    broker_mode=self.mode,
                    exchange=self.active_exchange_name,
                    symbol=symbol,
                    side=order_side,
                    qty=qty,
                    fill_price=raw_exit_price,
                    notional=qty * raw_exit_price,
                    fee=0.0,
                    slippage_cost=0.0,
                    exchange_order_id="",
                    client_order_id=client_oid,
                    order_type=self.order_type,
                    status="PHANTOM_SYNC_CLOSED",
                    note="Posisi di bursa sudah 0 — catatan lokal disinkronkan/ditutup bersih.",
                )
            raise

        filled_qty, avg_opt, cost_opt = self._resolve_order_filled(client, ex_symbol, order, precise_qty)
        if filled_qty <= 0.0:
            # Closing an open position MUST NOT fabricate a fill on 0-filled IOC -> retry with reduce-only MARKET
            try:
                mkt_order = self._submit_standard_order(
                    client=client,
                    symbol=ex_symbol,
                    side=order_side,
                    precise_qty=precise_qty,
                    ref_price=raw_exit_price,
                    client_order_id=f"{client_oid}_mfb",
                    reduce_only=(self.market_type == "futures"),
                    force_ioc=False,
                )
                filled_qty, avg_opt, cost_opt = self._resolve_order_filled(client, ex_symbol, mkt_order, precise_qty)
                if filled_qty > 0.0:
                    order = mkt_order
            except Exception as mkt_exc:  # noqa: BLE001
                logger.warning("Market close fallback failed for %s: %s", ex_symbol, mkt_exc)

        if filled_qty <= 0.0:
            raise RuntimeError(
                f"Order penutupan {symbol} tidak terisi (filled=0); posisi lokal dipertahankan agar tidak desinkronisasi."
            )
        fill_price = avg_opt if (avg_opt and avg_opt > 0) else expected_exit
        notional = cost_opt if (cost_opt and cost_opt > 0) else (filled_qty * fill_price)
        fee_info = order.get("fee") or {}
        fee_cost = float(fee_info.get("cost") or (notional * self.fee_rate))
        if fee_info.get("currency") and fee_info.get("currency") != "USDT":
            fee_cost = notional * self.fee_rate

        slip = (
            max(0.0, filled_qty * (fill_price - raw_exit_price))
            if clean_pos_side == "SHORT"
            else max(0.0, filled_qty * (raw_exit_price - fill_price))
        )
        return OrderExecutionResult(
            broker_mode=self.mode,
            exchange=self.active_exchange_name,
            symbol=symbol,
            side=order_side,
            qty=filled_qty,
            fill_price=fill_price,
            notional=notional,
            fee=fee_cost,
            slippage_cost=slip,
            exchange_order_id=str(order.get("id", "")),
            client_order_id=client_oid,
            order_type=self.order_type,
            ob_imbalance=float(order.get("_ob_imbalance", 0.0)),
            maker_filled=bool(order.get("_maker_filled", False)),
            status=str(order.get("status", "closed")).upper(),
            note=f"Closed {clean_pos_side} on {self.active_exchange_name.upper()} ({self.mode})",
        )

    def execute_buy(
        self,
        symbol: str,
        qty: float,
        market_price: float,
        expected_entry: float,
        expected_fee: float,
        expected_slippage: float,
        stop_loss: float = 0.0,
        take_profit: float = 0.0,
        current_total_exposure_usd: float = 0.0,
    ) -> OrderExecutionResult:
        """Backward-compatible helper executing a LONG entry."""
        return self.execute_entry(
            pos_side="LONG",
            symbol=symbol,
            qty=qty,
            market_price=market_price,
            expected_entry=expected_entry,
            expected_fee=expected_fee,
            expected_slippage=expected_slippage,
            stop_loss=stop_loss,
            take_profit=take_profit,
            current_total_exposure_usd=current_total_exposure_usd,
        )

    def execute_sell(
        self,
        symbol: str,
        qty: float,
        raw_exit_price: float,
        expected_exit: float,
        expected_fee: float,
        expected_slippage: float,
        sl_order_id: str = "",
        tp_order_id: str = "",
    ) -> OrderExecutionResult:
        """Backward-compatible helper closing a LONG position."""
        return self.execute_exit(
            pos_side="LONG",
            symbol=symbol,
            qty=qty,
            raw_exit_price=raw_exit_price,
            expected_exit=expected_exit,
            expected_fee=expected_fee,
            expected_slippage=expected_slippage,
            sl_order_id=sl_order_id,
            tp_order_id=tp_order_id,
        )

    def place_limit_gtc_order(
        self,
        pos_side: Literal["LONG", "SHORT"],
        symbol: str,
        qty: float,
        limit_price: float,
        current_total_exposure_usd: float = 0.0,
    ) -> dict[str, Any]:
        """Submit a resting Limit GTC order on PAPER_LOCAL or verified Testnet/Live."""
        clean_pos_side = "SHORT" if str(pos_side).upper() == "SHORT" else "LONG"
        order_side: Literal["BUY", "SELL"] = "SELL" if clean_pos_side == "SHORT" else "BUY"
        client_oid = self._new_client_order_id(symbol, order_side)

        if self.mode == "PAPER_LOCAL":
            return {
                "broker_mode": "PAPER_LOCAL",
                "exchange": "local_paper",
                "symbol": symbol,
                "side": order_side,
                "qty": float(qty),
                "limit_price": float(limit_price),
                "client_order_id": client_oid,
                "exchange_order_id": "",
                "status": "OPEN",
                "filled_qty": 0.0,
                "fill_price": float(limit_price),
                "fee": 0.0,
                "spread_pct": 0.0,
            }

        pre = self.preflight_buy_check(
            symbol=symbol,
            qty=qty,
            market_price=float(limit_price),
            current_total_exposure_usd=current_total_exposure_usd,
        )
        if not pre.ok:
            raise RuntimeError(f"Pre-trade Limit GTC check ditolak ({symbol} {clean_pos_side}): {pre.reason}")

        client = self._get_exchange_client()
        ex_symbol = self._exchange_symbol(client, symbol)
        self._ensure_futures_margin_and_leverage(client, ex_symbol)
        fmt_px = self._format_price(client, ex_symbol, float(limit_price))
        params = {**self._client_order_params(client_oid), "timeInForce": "GTC"}

        try:
            order = client.create_order(ex_symbol, "limit", order_side.lower(), pre.precise_qty, fmt_px, params)
        except (ccxt.NetworkError, ccxt.RequestTimeout, TimeoutError) as exc:
            recovered = self._recover_order_by_client_id(client, ex_symbol, client_oid)
            if recovered is None:
                raise exc
            order = recovered

        status_raw = str(order.get("status") or "open").lower()
        filled_qty = float(order.get("filled") or 0.0)
        avg_px = float(order.get("average") or order.get("price") or fmt_px)
        fee_info = order.get("fee") or {}
        fee_cost = float(fee_info.get("cost") or 0.0)
        is_filled = status_raw in ("closed", "filled") and filled_qty > 0
        return {
            "broker_mode": self.mode,
            "exchange": self.active_exchange_name,
            "symbol": symbol,
            "side": order_side,
            "qty": pre.precise_qty,
            "limit_price": fmt_px,
            "client_order_id": client_oid,
            "exchange_order_id": str(order.get("id") or ""),
            "status": "FILLED" if is_filled else "OPEN",
            "filled_qty": filled_qty,
            "fill_price": avg_px,
            "fee": fee_cost,
            "spread_pct": pre.spread_pct,
        }

    def fetch_order_status(
        self, symbol: str, exchange_order_id: str = "", client_order_id: str = ""
    ) -> dict[str, Any] | None:
        """Query single resting order state safely from exchange for GTC reconciliation."""
        if self.mode == "PAPER_LOCAL":
            return None
        try:
            client = self._get_exchange_client()
            ex_symbol = self._exchange_symbol(client, symbol)
            order: dict[str, Any] | None = None
            if exchange_order_id and hasattr(client, "fetch_order"):
                try:
                    order = client.fetch_order(exchange_order_id, ex_symbol)
                except Exception:  # noqa: BLE001
                    order = None
            if order is None and client_order_id:
                order = self._recover_order_by_client_id(client, ex_symbol, client_order_id)
            if not isinstance(order, dict):
                return None
            raw_status = str(order.get("status") or "open").lower()
            filled_qty = float(order.get("filled") or 0.0)
            avg_px = float(order.get("average") or order.get("price") or 0.0)
            norm = (
                "FILLED"
                if raw_status in ("closed", "filled") and filled_qty > 0
                else "CANCELED"
                if raw_status in ("canceled", "cancelled", "rejected", "expired")
                else "OPEN"
            )
            fee_info = order.get("fee") or {}
            return {
                "status": norm,
                "exchange_order_id": str(order.get("id") or exchange_order_id or ""),
                "filled_qty": filled_qty,
                "avg_price": avg_px,
                "fee": float(fee_info.get("cost") or 0.0),
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("fetch_order_status failed for %s (%s): %s", symbol, exchange_order_id or client_order_id, exc)
            return None

    def cancel_exchange_order(
        self, symbol: str, exchange_order_id: str = "", client_order_id: str = ""
    ) -> dict[str, Any]:
        """Cancel a resting Limit GTC order on exchange, checking whether it already filled first."""
        if self.mode == "PAPER_LOCAL":
            return {"canceled": True, "already_filled": False, "filled_qty": 0.0, "avg_price": 0.0}

        client = self._get_exchange_client()
        ex_symbol = self._exchange_symbol(client, symbol)
        try:
            oid = exchange_order_id or client_order_id
            params: dict[str, Any] = {}
            if not exchange_order_id and client_order_id:
                params = (
                    {"orderLinkId": client_order_id}
                    if self.active_exchange_name == "bybit"
                    else {"origClientOrderId": client_order_id}
                )
            if hasattr(client, "cancel_order") and oid:
                if params:
                    client.cancel_order(oid, ex_symbol, params)
                else:
                    client.cancel_order(oid, ex_symbol)
            return {"canceled": True, "already_filled": False, "filled_qty": 0.0, "avg_price": 0.0}
        except Exception as exc:  # noqa: BLE001
            st = self.fetch_order_status(symbol, exchange_order_id, client_order_id)
            if st and st.get("status") == "FILLED":
                return {
                    "canceled": False,
                    "already_filled": True,
                    "filled_qty": float(st.get("filled_qty") or 0.0),
                    "avg_price": float(st.get("avg_price") or 0.0),
                }
            if st and st.get("status") == "CANCELED":
                return {"canceled": True, "already_filled": False, "filled_qty": 0.0, "avg_price": 0.0}
            raise RuntimeError(f"Gagal membatalkan order GTC {symbol}: {exc}") from exc

    def place_protective_orders(
        self,
        symbol: str,
        qty: float,
        stop_loss: float,
        take_profit: float | None = None,
        pos_side: str = "LONG",
    ) -> dict[str, str]:
        """Place exchange-native Stop-Loss order symmetrically for LONG or SHORT positions."""
        if self.mode == "PAPER_LOCAL" or not self.enable_exchange_native_sl_tp or stop_loss <= 0:
            return {"sl_order_id": "", "tp_order_id": ""}

        client = self._get_exchange_client()
        if not hasattr(client, "create_order"):
            return {"sl_order_id": "", "tp_order_id": ""}

        is_short = str(pos_side).upper() == "SHORT"
        close_side = "buy" if is_short else "sell"
        ex_symbol = self._exchange_symbol(client, symbol)
        sl_id = ""
        try:
            p_qty = self._format_amount(client, ex_symbol, qty)
            stop_px = self._format_price(client, ex_symbol, stop_loss)
            limit_px = self._format_price(
                client, ex_symbol, stop_loss * (1.004 if is_short else 0.996)
            )
            cid = self._new_client_order_id(symbol, "SL")
            params: dict[str, Any] = {
                **self._client_order_params(cid),
                "stopPrice": stop_px,
                "triggerPrice": stop_px,
                "timeInForce": "GTC",
            }
            if self.market_type == "futures":
                params["reduceOnly"] = True
                if self.active_exchange_name == "bybit":
                    # Bybit v5 conditional market stop: triggerDirection 1=rising (SHORT SL), 2=falling (LONG SL)
                    params["triggerDirection"] = 1 if is_short else 2
                    params.pop("stopPrice", None)
                    ord_type = "market"
                    order = client.create_order(ex_symbol, ord_type, close_side, p_qty, None, params)
                else:
                    ord_type = "STOP_MARKET"
                    order = client.create_order(ex_symbol, ord_type, close_side, p_qty, None, params)
            else:
                ord_type = "STOP_LOSS_LIMIT"
                order = client.create_order(ex_symbol, ord_type, close_side, p_qty, limit_px, params)
            sl_id = str(order.get("id", ""))
            logger.info(
                "Placed exchange-native %s SL order %s for %s @ %.4f",
                pos_side,
                sl_id,
                symbol,
                stop_px,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Exchange-native SL placement skipped/failed for %s: %s", symbol, exc)

        return {"sl_order_id": sl_id, "tp_order_id": ""}

    def cancel_protective_orders(self, symbol: str, sl_order_id: str = "", tp_order_id: str = "") -> None:
        if self.mode == "PAPER_LOCAL":
            return
        client = self._get_exchange_client()
        if not hasattr(client, "cancel_order"):
            return
        ex_symbol = self._exchange_symbol(client, symbol)
        for oid in (sl_order_id, tp_order_id):
            if not oid:
                continue
            try:
                client.cancel_order(oid, ex_symbol)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Cancel protective order %s (%s) ignored: %s", oid, symbol, exc)

    def replace_stop_loss_order(
        self,
        symbol: str,
        qty: float,
        new_stop_loss: float,
        old_sl_order_id: str = "",
        pos_side: str = "LONG",
    ) -> str:
        """Atomically move exchange-native SL (Break-Even on TP1 or Trailing Stop)."""
        if self.mode == "PAPER_LOCAL" or not self.enable_exchange_native_sl_tp:
            return old_sl_order_id
        if old_sl_order_id:
            self.cancel_protective_orders(symbol, sl_order_id=old_sl_order_id)
        prot = self.place_protective_orders(
            symbol=symbol, qty=qty, stop_loss=new_stop_loss, pos_side=pos_side
        )
        return prot.get("sl_order_id", "")

    def reconcile_portfolio(
        self,
        local_positions: list[dict[str, Any]],
        local_cash: float,
    ) -> ReconciliationReport:
        """Compare local SQLite positions & cash against real exchange balances & open orders."""
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        if self.mode == "PAPER_LOCAL":
            return ReconciliationReport(
                mode="PAPER_LOCAL",
                exchange="local_paper",
                synced=True,
                timestamp=now_iso,
                exchange_usdt_free=local_cash,
                exchange_usdt_total=local_cash,
            )

        try:
            client = self._get_exchange_client()
            bal = client.fetch_balance()
            totals = bal.get("total", {}) or {}
            free = bal.get("free", {}) or {}
            ex_usdt_free = float(free.get("USDT", 0.0) or 0.0)
            ex_usdt_total = float(totals.get("USDT", 0.0) or 0.0)

            open_orders_by_sym: dict[str, list[dict[str, Any]]] = {}
            total_open_orders = 0
            if hasattr(client, "fetch_open_orders"):
                for pos in local_positions:
                    sym = pos["symbol"]
                    ex_sym = self._exchange_symbol(client, sym)
                    try:
                        ords = client.fetch_open_orders(ex_sym) or []
                        open_orders_by_sym[sym] = ords
                        total_open_orders += len(ords)
                    except Exception:  # noqa: BLE001
                        open_orders_by_sym[sym] = []

            closed_externally: list[dict[str, Any]] = []
            missing_sl_symbols: list[str] = []
            discrepancies: list[str] = []

            futures_pos_map: dict[str, dict[str, Any]] = {}
            futures_positions_fetched = False
            if self.market_type == "futures" and hasattr(client, "fetch_positions"):
                try:
                    # Bybit v5 rejects >1 symbol arrays; query all open positions when multiple or on Bybit
                    if self.active_exchange_name == "bybit" or len(local_positions) != 1:
                        raw_positions = client.fetch_positions() or []
                    else:
                        ex_s0 = self._exchange_symbol(client, local_positions[0]["symbol"])
                        raw_positions = client.fetch_positions([ex_s0]) or []
                    futures_positions_fetched = True
                    for fp in raw_positions:
                        contracts = abs(float(fp.get("contracts") or fp.get("positionAmt") or 0.0))
                        if contracts > 0 and fp.get("symbol"):
                            norm_key = str(fp["symbol"]).upper().split(":", 1)[0]
                            futures_pos_map[norm_key] = fp
                except Exception as exc:  # noqa: BLE001
                    logger.debug("fetch_positions failed during reconcile: %s", exc)

            for pos in local_positions:
                sym = pos["symbol"]
                pos_side = str(pos.get("side", "LONG")).upper()
                local_qty = float(pos.get("qty", 0.0))

                if self.market_type == "futures":
                    if futures_positions_fetched:
                        fp = futures_pos_map.get(sym.upper())
                        ex_qty = abs(float((fp or {}).get("contracts") or (fp or {}).get("positionAmt") or 0.0))
                        if local_qty > 0 and ex_qty < (local_qty * 0.15):
                            closed_externally.append({"symbol": sym, "side": pos_side, "local_qty": local_qty, "exchange_qty": ex_qty})
                            discrepancies.append(f"{sym} ({pos_side}): posisi futures tertutup di exchange.")
                            continue
                else:
                    base_asset = sym.split("/")[0].upper()
                    ex_base_qty = float(totals.get(base_asset, 0.0) or 0.0)
                    # Base balance near zero means SL/TP or manual exit filled on exchange while offline
                    if local_qty > 0 and ex_base_qty < (local_qty * 0.15):
                        closed_externally.append(
                            {
                                "symbol": sym,
                                "side": pos_side,
                                "local_qty": local_qty,
                                "exchange_qty": ex_base_qty,
                            }
                        )
                        discrepancies.append(
                            f"{sym}: posisi lokal {local_qty:.6f}, saldo exchange {ex_base_qty:.6f} (kemungkinan SL/TP terpicu di exchange)."
                        )
                        continue

                    if abs(ex_base_qty - local_qty) > max(local_qty * 0.05, 1e-6):
                        discrepancies.append(
                            f"{sym}: selisih qty lokal ({local_qty:.6f}) vs exchange ({ex_base_qty:.6f})."
                        )

                if self.enable_exchange_native_sl_tp:
                    ords = open_orders_by_sym.get(sym, [])
                    expected_close_side = "buy" if pos_side == "SHORT" else "sell"
                    has_close_order = any(str(o.get("side", "")).lower() == expected_close_side for o in ords)
                    if not has_close_order and not pos.get("sl_order_id"):
                        missing_sl_symbols.append(sym)

            if abs(ex_usdt_free - local_cash) > max(2.0, local_cash * 0.02):
                discrepancies.append(
                    f"USDT drift: lokal ${local_cash:.2f} vs exchange free ${ex_usdt_free:.2f}."
                )

            return ReconciliationReport(
                mode=self.mode,
                exchange=self.active_exchange_name,
                synced=(len(discrepancies) == 0 and len(missing_sl_symbols) == 0),
                timestamp=now_iso,
                exchange_usdt_free=ex_usdt_free,
                exchange_usdt_total=ex_usdt_total,
                open_orders_count=total_open_orders,
                closed_externally=closed_externally,
                missing_sl_symbols=missing_sl_symbols,
                discrepancies=discrepancies,
            )
        except Exception as exc:  # noqa: BLE001
            return ReconciliationReport(
                mode=self.mode,
                exchange=self.active_exchange_name,
                synced=False,
                timestamp=now_iso,
                error=str(exc),
                discrepancies=[f"Gagal rekonsiliasi exchange: {exc}"],
            )

    @staticmethod
    def _format_amount(client: Any, symbol: str, qty: float) -> float:
        try:
            if not getattr(client, "markets", None) and hasattr(client, "load_markets"):
                client.load_markets()
            return float(client.amount_to_precision(symbol, qty))
        except Exception:  # noqa: BLE001
            return round(float(qty), 6)

    @staticmethod
    def _format_price(client: Any, symbol: str, price: float) -> float:
        try:
            if not getattr(client, "markets", None) and hasattr(client, "load_markets"):
                client.load_markets()
            return float(client.price_to_precision(symbol, price))
        except Exception:  # noqa: BLE001
            return round(float(price), 6)
