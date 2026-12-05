"""AI Veto Scorecard, Regime/Exit PnL attribution, and CSV/Markdown journal exporters."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import numpy as np

from bot.data.market_data import TIMEFRAME_MS, MarketDataService
from bot.database import Database
from bot.engine.quant_lab import run_monte_carlo_simulation


def _csv_safe(val: Any) -> Any:
    """Neutralize spreadsheet formula injection (CWE-1236) for CSV string cells."""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def _sanitize_row_for_csv(row: dict[str, Any]) -> dict[str, Any]:
    return {k: _csv_safe(v) for k, v in row.items()}


def _iso_to_ms(iso_str: str) -> int | None:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:  # noqa: BLE001
        return None


def compute_ai_veto_scorecard(
    db: Database,
    market_data: MarketDataService,
    timeframe: str = "1h",
    horizon_bars: int = 4,
) -> dict[str, Any]:
    """Evaluate objectively whether Gemini/AI VETO vs APPROVE decisions added real alpha."""
    logs = db.get_ai_logs(limit=300)
    entry_actions = ("BUY_OPENED", "SHORT_OPENED", "AI_VETOED", "RISK_BLOCKED", "CORRELATION_BLOCKED")
    candidates = [
        log
        for log in logs
        if log.get("ml_signal") in ("BUY", "SELL")
        and (
            any(str(log.get("executed_action", "")).startswith(act) for act in entry_actions)
            or (log.get("ml_signal") == "BUY" and not str(log.get("executed_action", "")).endswith("_CLOSED"))
        )
    ]

    ohlcv_cache: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}

    def _get_series(sym: str, tf: str) -> tuple[np.ndarray, np.ndarray] | None:
        key = (sym, tf)
        if key in ohlcv_cache:
            return ohlcv_cache[key]
        src_key = market_data._cache_source_key(sym) if hasattr(market_data, "_cache_source_key") else market_data.exchange_id
        rows = db.get_ohlcv(src_key, sym, tf, limit=1500)
        if not rows:
            try:
                df = market_data.fetch_ohlcv(sym, timeframe=tf, limit=500, use_cache=True)
                rows = df.to_dict("records")
            except Exception:  # noqa: BLE001
                return None
        if not rows:
            return None
        ts_arr = np.array([int(r["timestamp"]) for r in rows], dtype=np.int64)
        close_arr = np.array([float(r["close"]) for r in rows], dtype=float)
        ohlcv_cache[key] = (ts_arr, close_arr)
        return ohlcv_cache[key]

    veto_total = 0
    veto_eval_rets: list[float] = []
    approve_total = 0
    approve_eval_rets: list[float] = []
    evaluations: list[dict[str, Any]] = []

    for log in candidates:
        sym = str(log.get("symbol", "")).upper()
        log_tf = str(log.get("timeframe") or timeframe)
        step_ms = TIMEFRAME_MS.get(log_tf, 3_600_000)
        ml_sig = str(log.get("ml_signal", "BUY")).upper()
        polarity = -1.0 if ml_sig == "SELL" else 1.0
        decision = str(log.get("decision", ""))
        is_veto = decision == "VETO" or log.get("executed_action") == "AI_VETOED"
        is_approve = decision in ("APPROVE", "REDUCE_SIZE")
        if is_veto:
            veto_total += 1
        elif is_approve:
            approve_total += 1
        else:
            continue

        log_ms = _iso_to_ms(str(log.get("timestamp", "")))
        sig_price = float(log.get("price", 0.0) or 0.0)
        if log_ms is None or sig_price <= 0.0:
            continue

        series = _get_series(sym, log_tf)
        if series is None:
            continue
        ts_arr, close_arr = series
        target_ms = log_ms + int(horizon_bars) * step_ms
        if len(ts_arr) == 0 or target_ms < int(ts_arr[0]):
            continue
        idx = int(np.searchsorted(ts_arr, target_ms, side="left"))
        if idx >= len(ts_arr) or abs(int(ts_arr[idx]) - target_ms) > step_ms * 2:
            continue

        fut_price = float(close_arr[idx])
        raw_ret_pct = (fut_price / sig_price - 1.0) * 100.0
        fwd_ret_pct = raw_ret_pct * polarity

        if is_veto:
            veto_eval_rets.append(fwd_ret_pct)
            outcome = "SAVED" if fwd_ret_pct <= 0.0 else "MISSED_GAIN"
        else:
            approve_eval_rets.append(fwd_ret_pct)
            outcome = "GOOD_ENTRY" if fwd_ret_pct > 0.0 else "BAD_ENTRY"

        evaluations.append(
            {
                "timestamp": log.get("timestamp"),
                "symbol": sym,
                "decision": decision,
                "source": log.get("source"),
                "price_at_signal": round(sig_price, 4),
                "price_after_horizon": round(fut_price, 4),
                "forward_return_pct": round(fwd_ret_pct, 2),
                "outcome": outcome,
            }
        )

    veto_saved = sum(1 for r in veto_eval_rets if r <= 0.0)
    veto_acc = (veto_saved / len(veto_eval_rets) * 100.0) if veto_eval_rets else 0.0
    avg_veto_ret = float(np.mean(veto_eval_rets)) if veto_eval_rets else 0.0
    avoided_loss_pct = float(sum(abs(r) for r in veto_eval_rets if r < 0.0))

    app_wins = sum(1 for r in approve_eval_rets if r > 0.0)
    app_wr = (app_wins / len(approve_eval_rets) * 100.0) if approve_eval_rets else 0.0
    avg_app_ret = float(np.mean(approve_eval_rets)) if approve_eval_rets else 0.0

    ai_value_add = (avg_app_ret - avg_veto_ret) if (veto_eval_rets and approve_eval_rets) else 0.0

    return {
        "timeframe": timeframe,
        "horizon_bars": horizon_bars,
        "total_buy_candidates": len(candidates),
        "total_vetoes": veto_total,
        "evaluated_vetoes": len(veto_eval_rets),
        "veto_saved_count": veto_saved,
        "veto_accuracy_pct": round(veto_acc, 2),
        "avg_return_after_veto_pct": round(avg_veto_ret, 2),
        "estimated_avoided_loss_pct": round(avoided_loss_pct, 2),
        "total_approved": approve_total,
        "evaluated_approved": len(approve_eval_rets),
        "approved_win_count": app_wins,
        "approved_win_rate_pct": round(app_wr, 2),
        "avg_return_after_approve_pct": round(avg_app_ret, 2),
        "ai_value_add_pct": round(ai_value_add, 2),
        "recent_evaluations": evaluations[:25],
    }


def _group_trades(trades: list[dict[str, Any]], key_fn: Any) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        buckets[str(key_fn(t))].append(t)

    rows: list[dict[str, Any]] = []
    for label, items in buckets.items():
        wins = sum(1 for x in items if float(x.get("realized_pnl", 0.0)) > 0.0)
        tot_pnl = sum(float(x.get("realized_pnl", 0.0)) for x in items)
        avg_pct = float(np.mean([float(x.get("realized_pnl_pct", 0.0)) for x in items]))
        rows.append(
            {
                "label": label,
                "trades": len(items),
                "wins": wins,
                "win_rate_pct": round(wins / len(items) * 100.0, 2),
                "total_pnl": round(tot_pnl, 2),
                "avg_pnl_pct": round(avg_pct, 2),
            }
        )
    rows.sort(key=lambda r: r["total_pnl"], reverse=True)
    return rows


def _compute_execution_quality(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize realized Maker Fill Rate %, estimated slippage (bps), and fees across executions."""
    total = len(trades)
    if total == 0:
        return {
            "total_trades": 0,
            "maker_count": 0,
            "maker_fill_rate_pct": 0.0,
            "avg_slippage_bps": 0.0,
            "total_fees_usd": 0.0,
            "total_slippage_usd": 0.0,
            "avg_spread_pct": 0.0,
            "by_broker_mode": [],
            "by_order_type": [],
        }

    def _summarize_bucket(items: list[dict[str, Any]], label_key: str, label_val: str) -> dict[str, Any]:
        n = len(items)
        makers = sum(1 for t in items if bool(t.get("maker_filled")))
        fees = sum(float(t.get("fee") or 0.0) for t in items)
        slips_usd = sum(float(t.get("slippage_cost") or 0.0) for t in items)
        pnl = sum(float(t.get("realized_pnl") or 0.0) for t in items)
        bps_vals: list[float] = []
        spreads: list[float] = []
        for t in items:
            qty = float(t.get("qty") or 0.0)
            entry_px = float(t.get("entry_price") or 0.0)
            exit_px = float(t.get("exit_price") or 0.0)
            exp_px = float(t.get("expected_price") or 0.0)
            side = str(t.get("side") or "LONG").upper()
            exit_notional = qty * exit_px
            exit_bps = (float(t.get("slippage_cost") or 0.0) / exit_notional * 10_000.0) if exit_notional > 0 else 0.0
            entry_bps = 0.0
            if exp_px > 0 and entry_px > 0:
                diff = (exp_px - entry_px) if side == "SHORT" else (entry_px - exp_px)
                entry_bps = (diff / exp_px) * 10_000.0
            bps_vals.append(entry_bps + exit_bps)
            sp = float(t.get("spread_pct") or 0.0)
            if sp > 0:
                spreads.append(sp * 100.0)
        avg_bps = sum(bps_vals) / n if n > 0 else 0.0
        avg_sp = sum(spreads) / len(spreads) if spreads else 0.0
        return {
            label_key: label_val,
            "trades": n,
            "maker_count": makers,
            "maker_fill_rate_pct": round(makers / n * 100.0, 2) if n > 0 else 0.0,
            "avg_slippage_bps": round(avg_bps, 2),
            "total_fees_usd": round(fees, 4),
            "total_slippage_usd": round(slips_usd, 4),
            "avg_spread_pct": round(avg_sp, 4),
            "total_pnl": round(pnl, 2),
        }

    overall = _summarize_bucket(trades, "bucket", "ALL")

    by_mode_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_type_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        by_mode_map[str(t.get("broker_mode") or "PAPER_LOCAL").upper()].append(t)
        by_type_map[str(t.get("order_type") or "MARKET").upper()].append(t)

    by_broker_mode = [_summarize_bucket(items, "broker_mode", k) for k, items in by_mode_map.items()]
    by_order_type = [_summarize_bucket(items, "order_type", k) for k, items in by_type_map.items()]
    by_broker_mode.sort(key=lambda x: x["trades"], reverse=True)
    by_order_type.sort(key=lambda x: x["trades"], reverse=True)

    return {
        "total_trades": overall["trades"],
        "maker_count": overall["maker_count"],
        "maker_fill_rate_pct": overall["maker_fill_rate_pct"],
        "avg_slippage_bps": overall["avg_slippage_bps"],
        "total_fees_usd": overall["total_fees_usd"],
        "total_slippage_usd": overall["total_slippage_usd"],
        "avg_spread_pct": overall["avg_spread_pct"],
        "by_broker_mode": by_broker_mode,
        "by_order_type": by_order_type,
    }


def compute_trade_analytics(db: Database) -> dict[str, Any]:
    """Compute PnL attribution by market regime, exit reason, symbol, execution quality, and Monte Carlo."""
    trades = db.get_trades(limit=500)
    ai_logs = db.get_ai_logs(limit=500)
    log_map = {int(log["id"]): log for log in ai_logs if "id" in log}
    state = db.get_account_state()

    by_reason = _group_trades(trades, lambda t: t.get("reason", "UNKNOWN"))
    by_symbol = _group_trades(trades, lambda t: t.get("symbol", "UNKNOWN"))
    by_strategy = _group_trades(trades, lambda t: t.get("strategy_id") or "TREND_RIDER")
    by_regime = _group_trades(
        trades,
        lambda t: (
            log_map.get(int(t["ai_log_id"]), {}).get("market_regime", "UNKNOWN")
            if t.get("ai_log_id") is not None
            else "UNKNOWN"
        ),
    )

    live_mc = run_monte_carlo_simulation(
        trades, initial_capital=float(state.get("initial_capital", 10000.0))
    )
    exec_quality = _compute_execution_quality(trades)

    return {
        "total_trades": len(trades),
        "by_regime": by_regime,
        "by_strategy": by_strategy,
        "by_reason": by_reason,
        "by_symbol": by_symbol,
        "live_monte_carlo": live_mc,
        "execution_quality": exec_quality,
    }


def export_trades_csv(trades: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    cols = [
        "id",
        "symbol",
        "side",
        "strategy_id",
        "broker_mode",
        "order_type",
        "maker_filled",
        "expected_price",
        "spread_pct",
        "exchange_order_id",
        "qty",
        "entry_price",
        "exit_price",
        "fee",
        "slippage_cost",
        "realized_pnl",
        "realized_pnl_pct",
        "reason",
        "opened_at",
        "closed_at",
        "ai_log_id",
    ]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for t in trades:
        writer.writerow(_sanitize_row_for_csv(t))
    return buf.getvalue()


def export_ai_logs_csv(logs: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    cols = [
        "id",
        "timestamp",
        "symbol",
        "timeframe",
        "price",
        "ml_signal",
        "ml_prob_up",
        "decision",
        "sentiment_score",
        "confidence",
        "size_multiplier",
        "market_regime",
        "model_used",
        "source",
        "executed_action",
        "key_catalysts",
        "reasoning",
    ]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in logs:
        flat = dict(row)
        if isinstance(flat.get("key_catalysts"), list):
            flat["key_catalysts"] = " | ".join(str(x) for x in flat["key_catalysts"])
        writer.writerow(_sanitize_row_for_csv(flat))
    return buf.getvalue()


def export_equity_csv(snapshots: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    cols = ["id", "timestamp", "equity", "cash", "positions_value", "drawdown_pct"]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for s in snapshots:
        writer.writerow(s)
    return buf.getvalue()


def export_weekly_journal_markdown(
    summary: dict[str, Any],
    trade_analytics: dict[str, Any],
    veto_scorecard: dict[str, Any],
    drift_overview: dict[str, Any],
    trades: list[dict[str, Any]],
    ai_logs: list[dict[str, Any]],
) -> str:
    """Render a comprehensive Markdown trading journal report in Bahasa Indonesia."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Jurnal Evaluasi Trading — Octaviq v7.3",
        f"_Dibuat otomatis pada {now_str}_",
        "",
        "## 1. Ringkasan Portofolio",
        f"- **Mode Eksekusi:** `{summary.get('mode', 'PAPER_TRADING')}`",
        f"- **Modal Awal:** `${summary.get('initial_capital', 0):,.2f}`",
        f"- **Total Ekuitas:** `${summary.get('equity', 0):,.2f}`",
        f"- **Kas Tersedia:** `${summary.get('cash', 0):,.2f}`",
        f"- **Total PnL:** `${summary.get('total_pnl', 0):+,.2f}` (`{summary.get('total_pnl_pct', 0):+.2f}%`)",
        f"- **Max Drawdown:** `{summary.get('drawdown_pct', 0):.2f}%`",
        f"- **Total Transaksi:** `{summary.get('total_trades', 0)}` · **Win Rate:** `{summary.get('win_rate_pct', 0):.1f}%` · **Profit Factor:** `{summary.get('profit_factor', 0):.2f}`",
        "",
        "## 2. AI Veto Scorecard",
        f"- **Total Kandidat BUY:** `{veto_scorecard.get('total_buy_candidates', 0)}`",
        f"- **Veto Dievaluasi:** `{veto_scorecard.get('evaluated_vetoes', 0)}` (Akurasi Penyelamatan: `{veto_scorecard.get('veto_accuracy_pct', 0):.1f}%`, Avg Return Setelah Veto: `{veto_scorecard.get('avg_return_after_veto_pct', 0):+.2f}%`)",
        f"- **Approve Dievaluasi:** `{veto_scorecard.get('evaluated_approved', 0)}` (Win Rate: `{veto_scorecard.get('approved_win_rate_pct', 0):.1f}%`, Avg Return Setelah Approve: `{veto_scorecard.get('avg_return_after_approve_pct', 0):+.2f}%`)",
        f"- **AI Value-Add (Approve − Veto):** `{veto_scorecard.get('ai_value_add_pct', 0):+.2f}%`",
        "",
        "## 3. Atribusi PnL per Rezim Pasar",
        "| Rezim Pasar | Trades | Win Rate | Total PnL ($) | Avg PnL (%) |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in trade_analytics.get("by_regime", []):
        lines.append(
            f"| {row['label']} | {row['trades']} | {row['win_rate_pct']:.1f}% | ${row['total_pnl']:+,.2f} | {row['avg_pnl_pct']:+.2f}% |"
        )
    if not trade_analytics.get("by_regime"):
        lines.append("| _Belum ada trade_ | 0 | 0.0% | $0.00 | 0.00% |")

    lines.extend(
        [
            "",
            "## 3B. Atribusi PnL per Strategy Crew",
            "| Strategy Crew | Trades | Win Rate | Total PnL ($) | Avg PnL (%) |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for row in trade_analytics.get("by_strategy", []):
        lines.append(
            f"| {row['label']} | {row['trades']} | {row['win_rate_pct']:.1f}% | ${row['total_pnl']:+,.2f} | {row['avg_pnl_pct']:+.2f}% |"
        )
    if not trade_analytics.get("by_strategy"):
        lines.append("| _Belum ada trade_ | 0 | 0.0% | $0.00 | 0.00% |")

    lines.extend(
        [
            "",
            "## 4. Atribusi PnL per Alasan Keluar",
            "| Alasan Exit | Trades | Win Rate | Total PnL ($) | Avg PnL (%) |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for row in trade_analytics.get("by_reason", []):
        lines.append(
            f"| {row['label']} | {row['trades']} | {row['win_rate_pct']:.1f}% | ${row['total_pnl']:+,.2f} | {row['avg_pnl_pct']:+.2f}% |"
        )
    if not trade_analytics.get("by_reason"):
        lines.append("| _Belum ada trade_ | 0 | 0.0% | $0.00 | 0.00% |")

    lines.extend(["", "## 5. Status Kesehatan Model & Drift"])
    for m in drift_overview.get("symbols", []):
        live_acc = f"{m['live_accuracy'] * 100:.1f}%" if m.get("live_accuracy") is not None else "N/A"
        lines.append(
            f"- **{m['symbol']} ({m['timeframe']}):** `{m['status']}` · Baseline AUC `{m['baseline_oos_auc']:.3f}` · Live Acc `{live_acc}` · {m['message']}"
        )

    lines.extend(
        [
            "",
            "## 6. 20 Transaksi Terakhir",
            "| Waktu Tutup | Simbol | Entry | Exit | PnL ($) | PnL (%) | Alasan |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for t in trades[:20]:
        lines.append(
            f"| {t['closed_at']} | {t['symbol']} | ${t['entry_price']:,.4f} | ${t['exit_price']:,.4f} | ${t['realized_pnl']:+,.2f} | {t['realized_pnl_pct']:+.2f}% | {t['reason']} |"
        )
    if not trades:
        lines.append("| _Belum ada transaksi_ | - | - | - | - | - | - |")

    lines.extend(["", f"_Total log keputusan AI tercatat: {len(ai_logs)}_"])
    return "\n".join(lines) + "\n"
