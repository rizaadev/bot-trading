"""Thread-safe SQLite persistence for OHLCV, derivatives, paper/testnet portfolio, drift & AI logs."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Database:
    """SQLite database manager with WAL mode, thread lock, and clean Windows connection closing."""

    def __init__(self, db_path: Path | str, initial_capital: float = 10000.0) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initial_capital = float(initial_capital)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ohlcv_cache (
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY (exchange, symbol, timeframe, timestamp)
                );

                CREATE INDEX IF NOT EXISTS idx_ohlcv_lookup
                ON ohlcv_cache (exchange, symbol, timeframe, timestamp DESC);

                CREATE TABLE IF NOT EXISTS derivatives_cache (
                    symbol TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    value REAL NOT NULL,
                    PRIMARY KEY (symbol, metric, timestamp)
                );

                CREATE INDEX IF NOT EXISTS idx_deriv_lookup
                ON derivatives_cache (symbol, metric, timestamp DESC);

                CREATE TABLE IF NOT EXISTS account_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    initial_capital REAL NOT NULL,
                    cash REAL NOT NULL,
                    peak_equity REAL NOT NULL,
                    day_start_equity REAL NOT NULL,
                    day_start_date TEXT NOT NULL,
                    kill_switch INTEGER NOT NULL DEFAULT 0,
                    bot_running INTEGER NOT NULL DEFAULT 0,
                    last_daily_summary_date TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS positions (
                    symbol TEXT PRIMARY KEY,
                    qty REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    highest_price REAL NOT NULL,
                    atr_at_entry REAL NOT NULL,
                    opened_at TEXT NOT NULL,
                    ai_log_id INTEGER,
                    notes TEXT DEFAULT '',
                    broker_mode TEXT DEFAULT 'PAPER_LOCAL',
                    exchange_order_id TEXT DEFAULT '',
                    tp1_price REAL NOT NULL DEFAULT 0.0,
                    tp1_hit INTEGER NOT NULL DEFAULT 0,
                    initial_qty REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    fee REAL NOT NULL,
                    slippage_cost REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    realized_pnl_pct REAL NOT NULL,
                    reason TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    ai_log_id INTEGER,
                    broker_mode TEXT DEFAULT 'PAPER_LOCAL',
                    exchange_order_id TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    equity REAL NOT NULL,
                    cash REAL NOT NULL,
                    positions_value REAL NOT NULL,
                    drawdown_pct REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    ml_prob_up REAL NOT NULL,
                    ml_signal TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    sentiment_score REAL NOT NULL,
                    confidence REAL NOT NULL,
                    size_multiplier REAL NOT NULL,
                    market_regime TEXT NOT NULL,
                    catalysts_json TEXT NOT NULL,
                    reasoning TEXT NOT NULL,
                    model_used TEXT NOT NULL,
                    source TEXT NOT NULL,
                    price REAL NOT NULL,
                    executed_action TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS model_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    trigger_reason TEXT NOT NULL,
                    oos_roc_auc REAL NOT NULL,
                    lgbm_auc REAL NOT NULL,
                    xgb_auc REAL NOT NULL,
                    oos_accuracy REAL NOT NULL,
                    samples INTEGER NOT NULL,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS prediction_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    predicted_at TEXT NOT NULL,
                    bar_timestamp INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    prob_up REAL NOT NULL,
                    predicted_up INTEGER NOT NULL,
                    horizon_bars INTEGER NOT NULL,
                    target_return_pct REAL NOT NULL,
                    evaluated INTEGER NOT NULL DEFAULT 0,
                    actual_price REAL,
                    actual_up INTEGER,
                    is_correct INTEGER,
                    evaluated_at TEXT,
                    UNIQUE(symbol, timeframe, bar_timestamp)
                );

                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS quant_telemetry_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    funnel_json TEXT NOT NULL DEFAULT '{}',
                    pipeline_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS open_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT UNIQUE NOT NULL,
                    exchange_order_id TEXT DEFAULT '',
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL DEFAULT 'LONG',
                    qty REAL NOT NULL,
                    limit_price REAL NOT NULL,
                    stop_loss REAL NOT NULL DEFAULT 0.0,
                    take_profit REAL NOT NULL DEFAULT 0.0,
                    tp1_price REAL NOT NULL DEFAULT 0.0,
                    atr_at_entry REAL NOT NULL DEFAULT 0.0,
                    leverage INTEGER NOT NULL DEFAULT 1,
                    margin_reserved REAL NOT NULL DEFAULT 0.0,
                    strategy_id TEXT NOT NULL DEFAULT 'TREND_RIDER',
                    notes TEXT DEFAULT '',
                    ai_log_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    broker_mode TEXT NOT NULL DEFAULT 'PAPER_LOCAL',
                    expected_price REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS price_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    condition TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    note TEXT DEFAULT '',
                    triggered INTEGER NOT NULL DEFAULT 0,
                    triggered_price REAL DEFAULT 0.0,
                    triggered_at TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe migrations for pre-existing v1/v2/v3 databases
            self._ensure_column(conn, "account_state", "last_daily_summary_date", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "account_state", "consecutive_losses", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "account_state", "loss_cooldown_until", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "positions", "broker_mode", "TEXT DEFAULT 'PAPER_LOCAL'")
            self._ensure_column(conn, "positions", "exchange_order_id", "TEXT DEFAULT ''")
            self._ensure_column(conn, "positions", "tp1_price", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "positions", "tp1_hit", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "positions", "initial_qty", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "positions", "sl_order_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "positions", "tp_order_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "positions", "client_order_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "positions", "side", "TEXT NOT NULL DEFAULT 'LONG'")
            self._ensure_column(conn, "positions", "leverage", "INTEGER NOT NULL DEFAULT 1")
            self._ensure_column(conn, "positions", "margin_used", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "positions", "liquidation_price", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "positions", "strategy_id", "TEXT NOT NULL DEFAULT 'TREND_RIDER'")
            self._ensure_column(conn, "positions", "order_type", "TEXT NOT NULL DEFAULT 'MARKET'")
            self._ensure_column(conn, "positions", "maker_filled", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "positions", "expected_price", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "positions", "spread_pct", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "trades", "broker_mode", "TEXT DEFAULT 'PAPER_LOCAL'")
            self._ensure_column(conn, "trades", "exchange_order_id", "TEXT DEFAULT ''")
            self._ensure_column(conn, "trades", "strategy_id", "TEXT NOT NULL DEFAULT 'TREND_RIDER'")
            self._ensure_column(conn, "trades", "order_type", "TEXT NOT NULL DEFAULT 'MARKET'")
            self._ensure_column(conn, "trades", "maker_filled", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "trades", "expected_price", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "trades", "spread_pct", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column(conn, "prediction_outcomes", "archived", "INTEGER NOT NULL DEFAULT 0")

            row = conn.execute("SELECT id FROM account_state WHERE id = 1").fetchone()
            if row is None:
                now = utc_now_iso()
                today = utc_today_str()
                conn.execute(
                    """
                    INSERT INTO account_state (
                        id, initial_capital, cash, peak_equity, day_start_equity,
                        day_start_date, kill_switch, bot_running, last_daily_summary_date, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, 0, 0, '', ?)
                    """,
                    (
                        self._initial_capital,
                        self._initial_capital,
                        self._initial_capital,
                        self._initial_capital,
                        today,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO equity_snapshots (timestamp, equity, cash, positions_value, drawdown_pct)
                    VALUES (?, ?, ?, 0.0, 0.0)
                    """,
                    (now, self._initial_capital, self._initial_capital),
                )

    # ---------------- Account State ----------------

    def get_account_state(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM account_state WHERE id = 1").fetchone()
            data = dict(row)
            data["kill_switch"] = bool(data["kill_switch"])
            data["bot_running"] = bool(data["bot_running"])
            return data

    def update_account_state(self, **fields: Any) -> dict[str, Any]:
        allowed = {
            "initial_capital",
            "cash",
            "peak_equity",
            "day_start_equity",
            "day_start_date",
            "kill_switch",
            "bot_running",
            "last_daily_summary_date",
            "consecutive_losses",
            "loss_cooldown_until",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_account_state()
        if "kill_switch" in updates:
            updates["kill_switch"] = int(bool(updates["kill_switch"]))
        if "bot_running" in updates:
            updates["bot_running"] = int(bool(updates["bot_running"]))
        updates["updated_at"] = utc_now_iso()

        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values())
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE account_state SET {set_clause} WHERE id = 1", params)
        return self.get_account_state()

    def reset_account(self, initial_capital: float | None = None) -> dict[str, Any]:
        cap = float(initial_capital if initial_capital is not None else self._initial_capital)
        now = utc_now_iso()
        today = utc_today_str()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM positions")
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM equity_snapshots")
            conn.execute("DELETE FROM ai_logs")
            conn.execute("DELETE FROM prediction_outcomes")
            conn.execute("DELETE FROM quant_telemetry_state")
            conn.execute(
                """
                UPDATE account_state
                SET initial_capital = ?, cash = ?, peak_equity = ?,
                    day_start_equity = ?, day_start_date = ?,
                    kill_switch = 0, bot_running = 0, last_daily_summary_date = '',
                    consecutive_losses = 0, loss_cooldown_until = '', updated_at = ?
                WHERE id = 1
                """,
                (cap, cap, cap, cap, today, now),
            )
            conn.execute(
                """
                INSERT INTO equity_snapshots (timestamp, equity, cash, positions_value, drawdown_pct)
                VALUES (?, ?, ?, 0.0, 0.0)
                """,
                (now, cap, cap),
            )
        return self.get_account_state()

    # ---------------- OHLCV Cache ----------------

    def upsert_ohlcv(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        rows: list[tuple[int, float, float, float, float, float]],
    ) -> int:
        if not rows:
            return 0
        payload = [
            (exchange, symbol, timeframe, int(ts), float(o), float(h), float(l), float(c), float(v))
            for ts, o, h, l, c, v in rows
        ]
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO ohlcv_cache (
                    exchange, symbol, timeframe, timestamp, open, high, low, close, volume
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(exchange, symbol, timeframe, timestamp) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume
                """,
                payload,
            )
        return len(payload)

    def get_ohlcv(
        self, exchange: str, symbol: str, timeframe: str, limit: int = 1000
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, open, high, low, close, volume
                FROM ohlcv_cache
                WHERE exchange = ? AND symbol = ? AND timeframe = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (exchange, symbol, timeframe, int(limit)),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---------------- Derivatives & Sentiment Cache ----------------

    def upsert_derivatives(
        self, symbol: str, metric: str, rows: list[tuple[int, float]]
    ) -> int:
        if not rows:
            return 0
        payload = [(symbol.upper(), metric, int(ts), float(val)) for ts, val in rows]
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO derivatives_cache (symbol, metric, timestamp, value)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(symbol, metric, timestamp) DO UPDATE SET
                    value = excluded.value
                """,
                payload,
            )
        return len(payload)

    def get_derivatives(
        self, symbol: str, metric: str, limit: int = 1000
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, value
                FROM derivatives_cache
                WHERE symbol = ? AND metric = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (symbol.upper(), metric, int(limit)),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---------------- Positions ----------------

    def get_positions(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM positions ORDER BY opened_at ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["tp1_hit"] = bool(d.get("tp1_hit", 0))
                out.append(d)
            return out

    def get_position(self, symbol: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM positions WHERE symbol = ?", (symbol,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["tp1_hit"] = bool(d.get("tp1_hit", 0))
            return d

    def upsert_position(
        self,
        symbol: str,
        qty: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        highest_price: float,
        atr_at_entry: float,
        opened_at: str | None = None,
        ai_log_id: int | None = None,
        notes: str = "",
        broker_mode: str = "PAPER_LOCAL",
        exchange_order_id: str = "",
        tp1_price: float = 0.0,
        tp1_hit: bool = False,
        initial_qty: float | None = None,
        sl_order_id: str = "",
        tp_order_id: str = "",
        client_order_id: str = "",
        side: str = "LONG",
        leverage: int = 1,
        margin_used: float = 0.0,
        liquidation_price: float = 0.0,
        strategy_id: str = "TREND_RIDER",
        order_type: str = "MARKET",
        maker_filled: bool = False,
        expected_price: float = 0.0,
        spread_pct: float = 0.0,
    ) -> None:
        opened = opened_at or utc_now_iso()
        init_q = float(initial_qty if initial_qty is not None and initial_qty > 0 else qty)
        clean_side = "SHORT" if str(side).upper() == "SHORT" else "LONG"
        lev = max(1, int(leverage or 1))
        m_used = float(margin_used if margin_used and margin_used > 0 else (qty * entry_price) / lev)
        clean_strat = str(strategy_id or "TREND_RIDER").strip().upper() or "TREND_RIDER"
        clean_order_type = str(order_type or "MARKET").strip().upper() or "MARKET"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO positions (
                    symbol, qty, entry_price, stop_loss, take_profit,
                    highest_price, atr_at_entry, opened_at, ai_log_id, notes,
                    broker_mode, exchange_order_id, tp1_price, tp1_hit, initial_qty,
                    sl_order_id, tp_order_id, client_order_id,
                    side, leverage, margin_used, liquidation_price, strategy_id,
                    order_type, maker_filled, expected_price, spread_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    qty = excluded.qty,
                    entry_price = excluded.entry_price,
                    stop_loss = excluded.stop_loss,
                    take_profit = excluded.take_profit,
                    highest_price = excluded.highest_price,
                    atr_at_entry = excluded.atr_at_entry,
                    ai_log_id = excluded.ai_log_id,
                    notes = excluded.notes,
                    broker_mode = excluded.broker_mode,
                    exchange_order_id = excluded.exchange_order_id,
                    tp1_price = excluded.tp1_price,
                    tp1_hit = excluded.tp1_hit,
                    initial_qty = excluded.initial_qty,
                    sl_order_id = excluded.sl_order_id,
                    tp_order_id = excluded.tp_order_id,
                    client_order_id = excluded.client_order_id,
                    side = excluded.side,
                    leverage = excluded.leverage,
                    margin_used = excluded.margin_used,
                    liquidation_price = excluded.liquidation_price,
                    strategy_id = excluded.strategy_id,
                    order_type = excluded.order_type,
                    maker_filled = excluded.maker_filled,
                    expected_price = excluded.expected_price,
                    spread_pct = excluded.spread_pct
                """,
                (
                    symbol,
                    float(qty),
                    float(entry_price),
                    float(stop_loss),
                    float(take_profit),
                    float(highest_price),
                    float(atr_at_entry),
                    opened,
                    ai_log_id,
                    notes,
                    broker_mode,
                    exchange_order_id,
                    float(tp1_price),
                    int(bool(tp1_hit)),
                    init_q,
                    sl_order_id,
                    tp_order_id,
                    client_order_id,
                    clean_side,
                    lev,
                    m_used,
                    float(liquidation_price or 0.0),
                    clean_strat,
                    clean_order_type,
                    int(bool(maker_filled)),
                    float(expected_price or 0.0),
                    float(spread_pct or 0.0),
                ),
            )

    def update_position_protection(
        self,
        symbol: str,
        stop_loss: float,
        take_profit: float,
        sl_order_id: str | None = None,
        tp_order_id: str | None = None,
        highest_price: float | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically update SL/TP and protective order IDs on an active position."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM positions WHERE symbol = ?", (symbol,)).fetchone()
            if row is None:
                return None
            new_sl_oid = row["sl_order_id"] if sl_order_id is None else sl_order_id
            new_tp_oid = row["tp_order_id"] if tp_order_id is None else tp_order_id
            new_high = row["highest_price"] if highest_price is None else float(highest_price)
            new_notes = row["notes"] if notes is None else notes
            conn.execute(
                """
                UPDATE positions
                SET stop_loss = ?, take_profit = ?, sl_order_id = ?, tp_order_id = ?,
                    highest_price = ?, notes = ?
                WHERE symbol = ?
                """,
                (float(stop_loss), float(take_profit), new_sl_oid, new_tp_oid, float(new_high), new_notes, symbol),
            )
            updated = conn.execute("SELECT * FROM positions WHERE symbol = ?", (symbol,)).fetchone()
            return dict(updated) if updated else None

    def delete_position(self, symbol: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))

    # ---------------- Trades ----------------

    def insert_trade(
        self,
        symbol: str,
        side: str,
        qty: float,
        entry_price: float,
        exit_price: float,
        fee: float,
        slippage_cost: float,
        realized_pnl: float,
        realized_pnl_pct: float,
        reason: str,
        opened_at: str,
        closed_at: str | None = None,
        ai_log_id: int | None = None,
        broker_mode: str = "PAPER_LOCAL",
        exchange_order_id: str = "",
        strategy_id: str = "TREND_RIDER",
        order_type: str = "MARKET",
        maker_filled: bool = False,
        expected_price: float = 0.0,
        spread_pct: float = 0.0,
    ) -> int:
        closed = closed_at or utc_now_iso()
        clean_strat = str(strategy_id or "TREND_RIDER").strip().upper() or "TREND_RIDER"
        clean_order_type = str(order_type or "MARKET").strip().upper() or "MARKET"
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO trades (
                    symbol, side, qty, entry_price, exit_price, fee, slippage_cost,
                    realized_pnl, realized_pnl_pct, reason, opened_at, closed_at,
                    ai_log_id, broker_mode, exchange_order_id, strategy_id,
                    order_type, maker_filled, expected_price, spread_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    symbol,
                    side,
                    float(qty),
                    float(entry_price),
                    float(exit_price),
                    float(fee),
                    float(slippage_cost),
                    float(realized_pnl),
                    float(realized_pnl_pct),
                    reason,
                    opened_at,
                    closed,
                    ai_log_id,
                    broker_mode,
                    exchange_order_id,
                    clean_strat,
                    clean_order_type,
                    int(bool(maker_filled)),
                    float(expected_price or 0.0),
                    float(spread_pct or 0.0),
                ),
            )
            return int(cur.lastrowid)

    def get_trades(self, limit: int = 100, symbol: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM trades WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                    (symbol, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM trades ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [dict(r) for r in rows]

    # ---------------- Equity Snapshots ----------------

    def insert_equity_snapshot(
        self,
        equity: float,
        cash: float,
        positions_value: float,
        drawdown_pct: float,
        timestamp: str | None = None,
    ) -> None:
        ts = timestamp or utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO equity_snapshots (timestamp, equity, cash, positions_value, drawdown_pct)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ts, float(equity), float(cash), float(positions_value), float(drawdown_pct)),
            )

    def get_equity_snapshots(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, timestamp, equity, cash, positions_value, drawdown_pct
                FROM equity_snapshots
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---------------- AI Logs ----------------

    def insert_ai_log(
        self,
        symbol: str,
        timeframe: str,
        ml_prob_up: float,
        ml_signal: str,
        decision: str,
        sentiment_score: float,
        confidence: float,
        size_multiplier: float,
        market_regime: str,
        key_catalysts: list[str],
        reasoning: str,
        model_used: str,
        source: str,
        price: float,
        executed_action: str,
        timestamp: str | None = None,
    ) -> int:
        ts = timestamp or utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO ai_logs (
                    timestamp, symbol, timeframe, ml_prob_up, ml_signal, decision,
                    sentiment_score, confidence, size_multiplier, market_regime,
                    catalysts_json, reasoning, model_used, source, price, executed_action
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    symbol,
                    timeframe,
                    float(ml_prob_up),
                    ml_signal,
                    decision,
                    float(sentiment_score),
                    float(confidence),
                    float(size_multiplier),
                    market_regime,
                    json.dumps(key_catalysts, ensure_ascii=False),
                    reasoning,
                    model_used,
                    source,
                    float(price),
                    executed_action,
                ),
            )
            return int(cur.lastrowid)

    def get_ai_logs(self, limit: int = 50, symbol: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM ai_logs WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                    (symbol, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ai_logs ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        parsed: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["key_catalysts"] = json.loads(item.pop("catalysts_json", "[]"))
            except json.JSONDecodeError:
                item["key_catalysts"] = []
            parsed.append(item)
        return parsed

    # ---------------- Model History & Prediction Outcomes (Drift Monitor) ----------------

    def insert_model_history(
        self,
        symbol: str,
        timeframe: str,
        trigger_reason: str,
        oos_roc_auc: float,
        lgbm_auc: float,
        xgb_auc: float,
        oos_accuracy: float,
        samples: int,
        notes: str = "",
        timestamp: str | None = None,
    ) -> int:
        ts = timestamp or utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO model_history (
                    timestamp, symbol, timeframe, trigger_reason,
                    oos_roc_auc, lgbm_auc, xgb_auc, oos_accuracy, samples, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    symbol.upper(),
                    timeframe,
                    trigger_reason,
                    float(oos_roc_auc),
                    float(lgbm_auc),
                    float(xgb_auc),
                    float(oos_accuracy),
                    int(samples),
                    notes,
                ),
            )
            return int(cur.lastrowid)

    def get_model_history(self, symbol: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM model_history WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                    (symbol.upper(), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM model_history ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    def record_prediction_outcome(
        self,
        symbol: str,
        timeframe: str,
        bar_timestamp: int,
        entry_price: float,
        prob_up: float,
        horizon_bars: int,
        target_return_pct: float,
        predicted_at: str | None = None,
    ) -> None:
        ts = predicted_at or utc_now_iso()
        pred_up = 1 if prob_up >= 0.5 else 0
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO prediction_outcomes (
                    symbol, timeframe, predicted_at, bar_timestamp, entry_price,
                    prob_up, predicted_up, horizon_bars, target_return_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    symbol.upper(),
                    timeframe,
                    ts,
                    int(bar_timestamp),
                    float(entry_price),
                    float(prob_up),
                    pred_up,
                    int(horizon_bars),
                    float(target_return_pct),
                ),
            )

    def get_pending_predictions(self, symbol: str, timeframe: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM prediction_outcomes
                WHERE symbol = ? AND timeframe = ? AND evaluated = 0
                ORDER BY bar_timestamp ASC
                """,
                (symbol.upper(), timeframe),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_prediction_evaluated(
        self,
        prediction_id: int,
        actual_price: float,
        actual_up: int,
        is_correct: int,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE prediction_outcomes
                SET evaluated = 1, actual_price = ?, actual_up = ?,
                    is_correct = ?, evaluated_at = ?
                WHERE id = ?
                """,
                (float(actual_price), int(actual_up), int(is_correct), utc_now_iso(), int(prediction_id)),
            )

    def get_evaluated_predictions(
        self, symbol: str, timeframe: str, limit: int = 100, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            arch_clause = "" if include_archived else " AND COALESCE(archived, 0) = 0"
            rows = conn.execute(
                f"""
                SELECT * FROM prediction_outcomes
                WHERE symbol = ? AND timeframe = ? AND evaluated = 1 AND is_correct IS NOT NULL{arch_clause}
                ORDER BY bar_timestamp DESC
                LIMIT ?
                """,
                (symbol.upper(), timeframe, int(limit)),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def archive_evaluated_predictions(self, symbol: str, timeframe: str) -> int:
        """Archive past drift evaluations after retraining so the new model gets a clean window."""
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE prediction_outcomes
                SET archived = 1
                WHERE symbol = ? AND timeframe = ? AND COALESCE(archived, 0) = 0
                """,
                (symbol.upper(), timeframe),
            )
            return int(cur.rowcount or 0)

    # ---------------- Runtime Settings ----------------

    def get_runtime_settings(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM runtime_settings").fetchall()
        out: dict[str, Any] = {}
        for row in rows:
            try:
                out[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                out[row["key"]] = row["value"]
        return out

    # ---------------- Quant Telemetry Persistence (v7.3) ----------------

    def save_quant_telemetry_state(
        self, funnel_state: dict[str, Any], pipeline_state: dict[str, Any]
    ) -> None:
        now = utc_now_iso()
        f_json = json.dumps(funnel_state or {}, ensure_ascii=False)
        p_json = json.dumps(pipeline_state or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO quant_telemetry_state (id, funnel_json, pipeline_json, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    funnel_json = excluded.funnel_json,
                    pipeline_json = excluded.pipeline_json,
                    updated_at = excluded.updated_at
                """,
                (f_json, p_json, now),
            )

    def get_quant_telemetry_state(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM quant_telemetry_state WHERE id = 1").fetchone()
        if row is None:
            return {"funnel": {}, "pipeline": {}, "updated_at": ""}
        try:
            funnel = json.loads(row["funnel_json"] or "{}")
        except json.JSONDecodeError:
            funnel = {}
        try:
            pipeline = json.loads(row["pipeline_json"] or "{}")
        except json.JSONDecodeError:
            pipeline = {}
        return {"funnel": funnel, "pipeline": pipeline, "updated_at": str(row["updated_at"] or "")}

    def set_runtime_settings(self, values: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO runtime_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                [(k, json.dumps(v)) for k, v in values.items()],
            )

    # ---------------- Resting Limit GTC Open Orders (v8.4) ----------------

    def upsert_open_order(
        self,
        client_order_id: str,
        symbol: str,
        side: str,
        qty: float,
        limit_price: float,
        stop_loss: float = 0.0,
        take_profit: float = 0.0,
        tp1_price: float = 0.0,
        atr_at_entry: float = 0.0,
        leverage: int = 1,
        margin_reserved: float = 0.0,
        strategy_id: str = "TREND_RIDER",
        notes: str = "",
        ai_log_id: int | None = None,
        status: str = "OPEN",
        broker_mode: str = "PAPER_LOCAL",
        exchange_order_id: str = "",
        expected_price: float = 0.0,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        clean_side = "SHORT" if str(side).upper() == "SHORT" else "LONG"
        clean_strat = str(strategy_id or "TREND_RIDER").strip().upper() or "TREND_RIDER"
        clean_status = str(status or "OPEN").strip().upper() or "OPEN"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO open_orders (
                    client_order_id, exchange_order_id, symbol, side, qty, limit_price,
                    stop_loss, take_profit, tp1_price, atr_at_entry, leverage, margin_reserved,
                    strategy_id, notes, ai_log_id, status, broker_mode, expected_price,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(client_order_id) DO UPDATE SET
                    exchange_order_id = CASE WHEN excluded.exchange_order_id != '' THEN excluded.exchange_order_id ELSE open_orders.exchange_order_id END,
                    limit_price = excluded.limit_price,
                    qty = excluded.qty,
                    stop_loss = excluded.stop_loss,
                    take_profit = excluded.take_profit,
                    tp1_price = excluded.tp1_price,
                    margin_reserved = excluded.margin_reserved,
                    status = excluded.status,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    client_order_id,
                    exchange_order_id,
                    symbol,
                    clean_side,
                    float(qty),
                    float(limit_price),
                    float(stop_loss or 0.0),
                    float(take_profit or 0.0),
                    float(tp1_price or 0.0),
                    float(atr_at_entry or 0.0),
                    max(1, int(leverage or 1)),
                    float(margin_reserved or 0.0),
                    clean_strat,
                    notes,
                    ai_log_id,
                    clean_status,
                    broker_mode,
                    float(expected_price or 0.0),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM open_orders WHERE client_order_id = ?", (client_order_id,)
            ).fetchone()
            return dict(row)

    def get_open_orders(
        self,
        status: str | None = "OPEN",
        symbol: str | None = None,
        broker_mode: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status.upper())
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol)
        if broker_mode:
            clauses.append("broker_mode = ?")
            params.append(broker_mode)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM open_orders {where} ORDER BY id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_open_order_by_client_id(self, client_order_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM open_orders WHERE client_order_id = ?", (client_order_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_open_order_by_exchange_id(self, exchange_order_id: str) -> dict[str, Any] | None:
        if not exchange_order_id:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM open_orders WHERE exchange_order_id = ?", (exchange_order_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_open_order_status(
        self, client_order_id: str, status: str, exchange_order_id: str | None = None
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        clean_status = str(status or "OPEN").strip().upper()
        with self._lock, self._connect() as conn:
            if exchange_order_id:
                conn.execute(
                    "UPDATE open_orders SET status = ?, exchange_order_id = ?, updated_at = ? WHERE client_order_id = ?",
                    (clean_status, exchange_order_id, now, client_order_id),
                )
            else:
                conn.execute(
                    "UPDATE open_orders SET status = ?, updated_at = ? WHERE client_order_id = ?",
                    (clean_status, now, client_order_id),
                )
            row = conn.execute(
                "SELECT * FROM open_orders WHERE client_order_id = ?", (client_order_id,)
            ).fetchone()
        return dict(row) if row else None

    def delete_open_order(self, client_order_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM open_orders WHERE client_order_id = ?", (client_order_id,))

    # ---------------- Real-Time Price Alerts (v8.4) ----------------

    def create_price_alert(
        self, symbol: str, condition: str, target_price: float, note: str = ""
    ) -> dict[str, Any]:
        now = utc_now_iso()
        clean_cond = "BELOW" if str(condition).upper() == "BELOW" else "ABOVE"
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO price_alerts (symbol, condition, target_price, note, triggered, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (symbol.upper(), clean_cond, float(target_price), note.strip(), now),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ?", (int(cur.lastrowid),)
            ).fetchone()
            return dict(row)

    def get_price_alerts(
        self, active_only: bool = False, symbol: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if active_only:
            clauses.append("triggered = 0")
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM price_alerts {where} ORDER BY triggered ASC, id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_price_alert_triggered(
        self, alert_id: int, triggered_price: float
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET triggered = 1, triggered_price = ?, triggered_at = ?
                WHERE id = ? AND triggered = 0
                """,
                (float(triggered_price), now, int(alert_id)),
            )
            row = conn.execute("SELECT * FROM price_alerts WHERE id = ?", (int(alert_id),)).fetchone()
        return dict(row) if row else None

    def delete_price_alert(self, alert_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM price_alerts WHERE id = ?", (int(alert_id),))
            return int(cur.rowcount or 0) > 0
