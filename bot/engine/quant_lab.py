"""Quantitative research lab: Multi-Asset Portfolio Backtester, Walk-Forward Optimizer & Monte Carlo."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from bot.ml.model import SignalModelManager
from bot.ml.regime import blend_signal_with_regime
from bot.quant import (
    bayesian_fuse_probability,
    find_post_macro_event,
    generate_macro_events_for_range,
    select_crew_strategy,
)
from bot.risk.risk_manager import RiskManager, RiskParams

BARS_PER_YEAR: dict[str, float] = {
    "1s": 31_536_000.0,
    "1m": 525_600.0,
    "3m": 175_200.0,
    "5m": 105_120.0,
    "15m": 35_040.0,
    "30m": 17_520.0,
    "1h": 8_760.0,
    "2h": 4_380.0,
    "4h": 2_190.0,
    "6h": 1_460.0,
    "12h": 730.0,
    "1d": 365.0,
    "3d": 121.7,
    "1w": 52.0,
    "1M": 12.0,
}


def _ms_to_iso(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).replace(microsecond=0).isoformat()


def _ms_to_date(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def run_monte_carlo_simulation(
    trades: list[dict[str, Any]],
    initial_capital: float = 10000.0,
    simulations: int = 1000,
    ruin_drawdown_pct: float = 30.0,
    seed: int = 42,
) -> dict[str, Any]:
    """Bootstrap realized trade returns to quantify tail risk, drawdown, and ruin probability."""
    if len(trades) < 2:
        return {
            "available": False,
            "simulations": 0,
            "trades_per_path": len(trades),
            "reason": "Minimal 2 transaksi diperlukan untuk simulasi Monte Carlo.",
        }

    cap = max(float(initial_capital), 1.0)
    ordered_trades = sorted(
        trades,
        key=lambda t: (
            str(t.get("closed_at") or t.get("opened_at") or ""),
            int(t.get("exit_time") or 0),
        ),
    )
    running_eq = cap
    rel_returns: list[float] = []
    for t in ordered_trades:
        pnl = float(t.get("realized_pnl", 0.0))
        r_k = float(np.clip(pnl / max(running_eq, 1.0), -0.95, 5.0))
        rel_returns.append(r_k)
        running_eq = max(1.0, running_eq + pnl)
    trade_returns = np.array(rel_returns, dtype=float)
    n_trades = len(trade_returns)
    sims = int(max(100, simulations))

    rng = np.random.default_rng(seed)
    sampled = rng.choice(trade_returns, size=(sims, n_trades), replace=True)
    growth = np.cumprod(1.0 + sampled, axis=1)
    paths = np.column_stack([np.full((sims, 1), cap, dtype=float), cap * growth])

    running_peaks = np.maximum.accumulate(paths, axis=1)
    drawdowns = (running_peaks - paths) / np.maximum(running_peaks, 1e-9) * 100.0
    max_dds = np.max(drawdowns, axis=1)
    final_equities = paths[:, -1]
    total_returns = (final_equities / cap - 1.0) * 100.0

    # Downsample equity fan to <= 40 evenly spaced steps for dashboard charting
    step_indices = np.unique(np.linspace(0, n_trades, min(n_trades + 1, 40), dtype=int))
    fan = []
    for idx in step_indices:
        col = paths[:, idx]
        fan.append(
            {
                "step": int(idx),
                "p05": round(float(np.percentile(col, 5)), 2),
                "p25": round(float(np.percentile(col, 25)), 2),
                "p50": round(float(np.percentile(col, 50)), 2),
                "p75": round(float(np.percentile(col, 75)), 2),
                "p95": round(float(np.percentile(col, 95)), 2),
            }
        )

    # Export 24 real stratified bootstrap trajectories (P02..P98 by final equity) for Ruin Cone visualization
    order = np.argsort(final_equities)
    n_samples = min(24, sims)
    pick_q = np.linspace(0.02, 0.98, n_samples)
    pick_idx = np.unique(np.clip((pick_q * (sims - 1)).astype(int), 0, sims - 1))
    sample_paths: list[list[float]] = []
    for pos_i in pick_idx:
        sim_row = paths[int(order[pos_i]), step_indices]
        sample_paths.append([round(float(v), 2) for v in sim_row])

    return {
        "available": True,
        "simulations": sims,
        "trades_per_path": n_trades,
        "ruin_threshold_pct": round(float(ruin_drawdown_pct), 1),
        "median_final_equity": round(float(np.percentile(final_equities, 50)), 2),
        "p05_final_equity": round(float(np.percentile(final_equities, 5)), 2),
        "p95_final_equity": round(float(np.percentile(final_equities, 95)), 2),
        "median_return_pct": round(float(np.percentile(total_returns, 50)), 2),
        "p05_return_pct": round(float(np.percentile(total_returns, 5)), 2),
        "p95_return_pct": round(float(np.percentile(total_returns, 95)), 2),
        "median_max_drawdown_pct": round(float(np.percentile(max_dds, 50)), 2),
        "p95_max_drawdown_pct": round(float(np.percentile(max_dds, 95)), 2),
        "prob_profit_pct": round(float(np.mean(final_equities > cap) * 100.0), 2),
        "prob_ruin_pct": round(float(np.mean(max_dds >= ruin_drawdown_pct) * 100.0), 2),
        "percentile_fan": fan,
        "sample_paths": sample_paths,
    }


def _close_trade_dict(
    symbol: str,
    pos: dict[str, Any],
    close_qty: float,
    raw_exit_price: float,
    reason: str,
    ts_ms: int,
    risk: RiskManager,
    part_entry_fee: float,
    part_margin: float | None = None,
    fx_rate: float = 1.0,
) -> tuple[dict[str, Any], float, float]:
    """Compute exit proceeds, fee, and trade dictionary for full or partial exit."""
    fx = max(1e-9, float(fx_rate or 1.0))
    exit_price, exit_fee, _ = risk.apply_exit_costs(raw_exit_price, close_qty, fx_rate=fx)
    lev = max(1, int(pos.get("leverage", 1) or 1))
    margin_part = float(
        part_margin if part_margin is not None else ((close_qty * pos["entry_price"] * fx) / lev)
    )
    pnl, pnl_pct = risk.compute_pnl(
        side="LONG",
        entry_price=pos["entry_price"],
        exit_price=exit_price,
        qty=close_qty,
        entry_fee=part_entry_fee,
        exit_fee=exit_fee,
        margin_used=margin_part,
        fx_rate=fx,
    )
    proceeds = max(0.0, margin_part + part_entry_fee + pnl)
    trade = {
        "symbol": symbol,
        "side": "LONG",
        "qty": round(close_qty, 6),
        "entry_price": round(pos["entry_price"], 4),
        "exit_price": round(exit_price, 4),
        "fee": round(part_entry_fee + exit_fee, 4),
        "realized_pnl": round(pnl, 2),
        "realized_pnl_pct": round(pnl_pct, 2),
        "reason": reason,
        "regime": pos.get("regime", "SIDEWAYS"),
        "strategy_id": pos.get("strategy_id", "TREND_RIDER"),
        "opened_at": pos["opened_at"],
        "closed_at": _ms_to_iso(ts_ms),
        "entry_time": pos["entry_time"],
        "exit_time": ts_ms // 1000,
    }
    return trade, proceeds, exit_fee


def run_portfolio_backtest(
    model_manager: SignalModelManager,
    symbol_dfs: dict[str, pd.DataFrame],
    timeframe: str,
    initial_capital: float = 10000.0,
    buy_prob_threshold: float | None = None,
    sell_prob_threshold: float | None = None,
    risk_params: RiskParams | None = None,
    n_splits: int = 5,
    enable_regime_switching: bool | None = None,
    enable_ev_gate: bool = False,
    enable_kelly_sizing: bool = False,
    enable_strategy_crew: bool = False,
    enable_bayesian_fusion: bool = False,
    fx_rates_by_symbol: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Simulate a shared-capital multi-asset portfolio strictly out-of-sample."""
    from bot.data.instruments import resolve_instrument

    if not symbol_dfs:
        raise ValueError("Minimal 1 simbol diperlukan untuk Portfolio Backtest.")
    fx_map = {str(k).upper().strip(): max(1e-9, float(v or 1.0)) for k, v in (fx_rates_by_symbol or {}).items()}

    base_rp = risk_params or RiskParams()
    risk = RiskManager(
        replace(
            base_rp,
            enable_ev_gate=bool(enable_ev_gate),
            enable_kelly_sizing=bool(enable_kelly_sizing),
        )
    )
    apply_ev_kelly = bool(enable_ev_gate or enable_kelly_sizing)
    buy_thr = buy_prob_threshold if buy_prob_threshold is not None else model_manager.buy_prob_threshold
    sell_thr = sell_prob_threshold if sell_prob_threshold is not None else model_manager.sell_prob_threshold
    use_regime = (
        model_manager.enable_regime_switching
        if enable_regime_switching is None
        else bool(enable_regime_switching)
    )

    dedup_map: dict[str, pd.DataFrame] = {}
    for s, df in symbol_dfs.items():
        clean_s = s.upper().strip()
        if clean_s not in dedup_map:
            dedup_map[clean_s] = df
    symbols = list(dedup_map.keys())
    btc_ref_df = dedup_map.get("BTC/USDT")
    per_sym_data: dict[str, dict[str, Any]] = {}
    first_oos_timestamps: list[int] = []

    for sym_u, raw_df in dedup_map.items():
        use_btc = btc_ref_df if (sym_u != "BTC/USDT" and resolve_instrument(sym_u).asset_class == "crypto") else None
        wf = model_manager.train_walk_forward(
            symbol=sym_u,
            timeframe=timeframe,
            ohlcv_df=raw_df,
            n_splits=n_splits,
            save=False,
            btc_df=use_btc,
        )
        valid_mask = wf.oos_probabilities.notna()
        if valid_mask.sum() < 15:
            raise ValueError(f"Bar Out-Of-Sample terlalu sedikit untuk {sym_u}.")
        first_idx = int(np.flatnonzero(valid_mask.to_numpy())[0])
        sim_df = wf.featured_df.iloc[first_idx:].copy()
        sim_df["oos_prob"] = wf.oos_probabilities.iloc[first_idx:].values
        sim_df = sim_df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        first_oos_timestamps.append(int(sim_df["timestamp"].iloc[0]))
        per_sym_data[sym_u] = {
            "df": sim_df,
            "metrics": wf.metrics,
        }

    # Start when ALL assets have entered their OOS window so equal-weight benchmark is synchronized
    common_start_ts = max(first_oos_timestamps)
    all_ts_set: set[int] = set()
    aligned: dict[str, pd.DataFrame] = {}
    close_series_map: dict[str, pd.Series] = {}

    for sym_u, info in per_sym_data.items():
        sub = info["df"][info["df"]["timestamp"] >= common_start_ts].copy()
        if len(sub) < 15:
            raise ValueError(f"Irisan timestamp OOS antar aset terlalu pendek untuk {sym_u} ({len(sub)} bar).")
        all_ts_set.update(sub["timestamp"].astype(int).tolist())
        aligned[sym_u] = sub.set_index("timestamp")

    timeline = sorted(all_ts_set)
    n_bars = len(timeline)
    if n_bars < 15:
        raise ValueError("Timeline gabungan portofolio terlalu pendek (< 15 bar).")

    # Reindex prices causally onto shared timeline, keeping has_bar & un-ffilled oos_prob
    has_bar_map: dict[str, dict[int, bool]] = {}
    for sym_u in symbols:
        orig_df = aligned[sym_u]
        orig_ts = set(int(t) for t in orig_df.index)
        has_bar_map[sym_u] = {int(ts): (int(ts) in orig_ts) for ts in timeline}
        raw_probs = orig_df["oos_prob"].reindex(timeline)
        re = orig_df.reindex(timeline).ffill()
        re["oos_prob"] = raw_probs
        aligned[sym_u] = re
        close_series_map[sym_u] = re["close"].pct_change().dropna()

    valid_timeline = [
        ts for ts in timeline if all(pd.notna(aligned[s].loc[ts, "close"]) for s in symbols)
    ]
    if len(valid_timeline) < 15:
        raise ValueError("Timeline gabungan portofolio tanpa NaN terlalu pendek (< 15 bar).")
    timeline = valid_timeline
    n_bars = len(timeline)
    for sym_u in symbols:
        aligned[sym_u] = aligned[sym_u].loc[timeline]
        close_series_map[sym_u] = aligned[sym_u]["close"].pct_change().dropna()

    # Pairwise correlation matrix of bar returns across assets
    ret_df = pd.DataFrame(close_series_map).dropna()
    corr_matrix: dict[str, dict[str, float]] = {}
    if len(ret_df) >= 5 and len(symbols) >= 1:
        corr = ret_df.corr().fillna(0.0)
        for s1 in symbols:
            corr_matrix[s1] = {s2: round(float(corr.loc[s1, s2]), 3) for s2 in symbols}

    first_closes = {sym_u: float(aligned[sym_u]["close"].iloc[0]) for sym_u in symbols}

    cash = float(initial_capital)
    peak_equity = float(initial_capital)
    day_start_equity = float(initial_capital)
    current_day = _ms_to_date(int(timeline[0]))

    positions: dict[str, dict[str, Any]] = {}
    pending_buys: list[dict[str, Any]] = []
    pending_sells: set[str] = set()
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    total_fees = 0.0
    max_dd = 0.0
    macro_events = (
        generate_macro_events_for_range(
            datetime.fromtimestamp(int(timeline[0]) / 1000.0, tz=timezone.utc),
            datetime.fromtimestamp(int(timeline[-1]) / 1000.0, tz=timezone.utc),
        )
        if len(timeline) > 0
        else []
    )

    for i, ts_ms in enumerate(timeline):
        bar_day = _ms_to_date(int(ts_ms))
        if bar_day != current_day:
            current_day = bar_day
            open_val = sum(
                float(pos.get("margin_used", 0.0))
                + (float(aligned[sym_u].loc[ts_ms, "open"]) - pos["entry_price"]) * pos["qty"] * fx_map.get(sym_u, 1.0)
                for sym_u, pos in positions.items()
            )
            day_start_equity = cash + open_val

        # 1a. Execute pending SELLs at bar open first to free capital & slots
        for sym_u in list(pending_sells):
            if sym_u not in positions:
                continue
            pos = positions.pop(sym_u)
            bar_open = float(aligned[sym_u].loc[ts_ms, "open"])
            trade, proceeds, exit_fee = _close_trade_dict(
                sym_u,
                pos,
                pos["qty"],
                bar_open,
                "ML_SELL_SIGNAL",
                int(ts_ms),
                risk,
                pos["entry_fee"],
                part_margin=float(pos.get("margin_used", 0.0)),
                fx_rate=fx_map.get(sym_u, 1.0),
            )
            cash += proceeds
            total_fees += exit_fee
            trades.append(trade)
        pending_sells.clear()

        # 1b. Execute pending BUYs ranked by highest probability
        if pending_buys:
            pending_buys.sort(key=lambda item: item["prob"], reverse=True)
            for cand in pending_buys:
                sym_u = cand["symbol"]
                if sym_u in positions:
                    continue
                bar_open = float(aligned[sym_u].loc[ts_ms, "open"])
                bar_atr = cand["atr"]
                cur_equity = cash + sum(
                    float(p.get("margin_used", 0.0))
                    + (float(aligned[s].loc[ts_ms, "open"]) - p["entry_price"]) * p["qty"] * fx_map.get(s, 1.0)
                    for s, p in positions.items()
                )
                plan = risk.plan_long_entry(
                    symbol=sym_u,
                    market_price=bar_open,
                    atr=bar_atr,
                    cash=cash,
                    equity=cur_equity,
                    peak_equity=max(peak_equity, cur_equity),
                    day_start_equity=day_start_equity,
                    open_positions_count=len(positions),
                    kill_switch=False,
                    ai_size_multiplier=cand["size_mult"],
                    win_prob=cand["prob"] if apply_ev_kelly else None,
                    funding_rate=cand.get("funding_rate", 0.0),
                    sl_mult_factor=cand.get("sl_mult_factor", 1.0),
                    tp_mult_factor=cand.get("tp_mult_factor", 1.0),
                    tp1_mult_factor=cand.get("tp1_mult_factor", 1.0),
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                if plan.approved:
                    cash -= plan.margin_required + plan.fee
                    total_fees += plan.fee
                    positions[sym_u] = {
                        "qty": plan.qty,
                        "entry_price": plan.entry_price,
                        "entry_fee": plan.fee,
                        "leverage": plan.leverage,
                        "margin_used": plan.margin_required,
                        "stop_loss": plan.stop_loss,
                        "tp1_price": plan.tp1_price,
                        "tp1_hit": False,
                        "take_profit": plan.take_profit,
                        "highest_price": bar_open,
                        "atr": bar_atr,
                        "opened_at": _ms_to_iso(int(ts_ms)),
                        "entry_time": int(ts_ms) // 1000,
                        "regime": cand["regime"],
                        "strategy_id": cand.get("strategy_id", "TREND_RIDER"),
                        "trailing_mult_factor": cand.get("trailing_mult_factor", 1.0),
                    }
            pending_buys.clear()

        # 2. Intra-bar exits (SL -> Partial TP1 -> TP2 -> Trailing Stop) only on real bars
        for sym_u in list(positions.keys()):
            if not has_bar_map[sym_u].get(int(ts_ms), True):
                continue
            pos = positions[sym_u]
            row = aligned[sym_u].loc[ts_ms]
            bar_open = float(row["open"])
            bar_high = float(row["high"])
            bar_low = float(row["low"])
            bar_close = float(row["close"])
            bar_atr = float(row["atr_14"]) if "atr_14" in row and pd.notna(row["atr_14"]) else pos["atr"]

            if bar_low <= pos["stop_loss"]:
                raw_exit = min(bar_open, pos["stop_loss"]) if bar_open < pos["stop_loss"] else pos["stop_loss"]
                trade, proceeds, exit_fee = _close_trade_dict(
                    sym_u,
                    pos,
                    pos["qty"],
                    raw_exit,
                    "STOP_LOSS",
                    int(ts_ms),
                    risk,
                    pos["entry_fee"],
                    part_margin=float(pos.get("margin_used", 0.0)),
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                cash += proceeds
                total_fees += exit_fee
                trades.append(trade)
                positions.pop(sym_u)
                continue

            tp1_triggered_now = False
            if not pos["tp1_hit"]:
                pt = risk.evaluate_partial_tp1(
                    entry_price=pos["entry_price"],
                    current_stop_loss=pos["stop_loss"],
                    tp1_price=pos["tp1_price"],
                    tp1_hit=pos["tp1_hit"],
                    qty=pos["qty"],
                    bar_high=bar_high,
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                if pt.triggered:
                    tp1_triggered_now = True
                    frac = pt.close_qty / max(pos["qty"], 1e-12)
                    part_fee = pos["entry_fee"] * frac
                    part_margin = float(pos.get("margin_used", 0.0)) * frac
                    trade, proceeds, exit_fee = _close_trade_dict(
                        sym_u,
                        pos,
                        pt.close_qty,
                        pt.raw_exit_price,
                        "PARTIAL_TP1",
                        int(ts_ms),
                        risk,
                        part_fee,
                        part_margin=part_margin,
                        fx_rate=fx_map.get(sym_u, 1.0),
                    )
                    cash += proceeds
                    total_fees += exit_fee
                    trades.append(trade)
                    pos["qty"] = pt.remaining_qty
                    pos["entry_fee"] -= part_fee
                    pos["margin_used"] = max(0.0, float(pos.get("margin_used", 0.0)) - part_margin)
                    pos["tp1_hit"] = True
                    pos["stop_loss"] = pt.new_stop_loss

            if bar_high >= pos["take_profit"]:
                raw_exit = max(bar_open, pos["take_profit"]) if bar_open > pos["take_profit"] else pos["take_profit"]
                trade, proceeds, exit_fee = _close_trade_dict(
                    sym_u,
                    pos,
                    pos["qty"],
                    raw_exit,
                    "TAKE_PROFIT",
                    int(ts_ms),
                    risk,
                    pos["entry_fee"],
                    part_margin=float(pos.get("margin_used", 0.0)),
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                cash += proceeds
                total_fees += exit_fee
                trades.append(trade)
                positions.pop(sym_u)
                continue

            if tp1_triggered_now and bar_close <= pos["stop_loss"]:
                trade, proceeds, exit_fee = _close_trade_dict(
                    sym_u,
                    pos,
                    pos["qty"],
                    pos["stop_loss"],
                    "STOP_LOSS_BE",
                    int(ts_ms),
                    risk,
                    pos["entry_fee"],
                    part_margin=float(pos.get("margin_used", 0.0)),
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                cash += proceeds
                total_fees += exit_fee
                trades.append(trade)
                positions.pop(sym_u)
                continue

            new_sl, new_high = risk.update_trailing_stop(
                entry_price=pos["entry_price"],
                current_stop_loss=pos["stop_loss"],
                highest_price=pos["highest_price"],
                current_high=bar_high,
                atr=bar_atr,
                trailing_mult_factor=float(pos.get("trailing_mult_factor", 1.0)),
            )
            pos["stop_loss"] = new_sl
            pos["highest_price"] = new_high

        # 3. Close remaining open positions on final bar
        if i == n_bars - 1 and positions:
            for sym_u in list(positions.keys()):
                pos = positions.pop(sym_u)
                bar_close = float(aligned[sym_u].loc[ts_ms, "close"])
                trade, proceeds, exit_fee = _close_trade_dict(
                    sym_u,
                    pos,
                    pos["qty"],
                    bar_close,
                    "END_OF_BACKTEST",
                    int(ts_ms),
                    risk,
                    pos["entry_fee"],
                    part_margin=float(pos.get("margin_used", 0.0)),
                    fx_rate=fx_map.get(sym_u, 1.0),
                )
                cash += proceeds
                total_fees += exit_fee
                trades.append(trade)

        # 4. Mark-to-market portfolio equity & Equal-Weight Buy & Hold benchmark
        pos_value = sum(
            float(pos.get("margin_used", 0.0))
            + (float(aligned[sym_u].loc[ts_ms, "close"]) - pos["entry_price"]) * pos["qty"] * fx_map.get(sym_u, 1.0)
            for sym_u, pos in positions.items()
        )
        equity = cash + pos_value
        peak_equity = max(peak_equity, equity)
        dd_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        max_dd = max(max_dd, dd_pct)

        bh_ratios = [
            float(aligned[sym_u].loc[ts_ms, "close"]) / first_closes[sym_u]
            for sym_u in symbols
            if first_closes[sym_u] > 0
        ]
        benchmark = initial_capital * (float(np.mean(bh_ratios)) if bh_ratios else 1.0)

        equity_curve.append(
            {
                "time": int(ts_ms) // 1000,
                "timestamp": _ms_to_iso(int(ts_ms)),
                "equity": round(equity, 2),
                "benchmark": round(benchmark, 2),
                "drawdown_pct": round(dd_pct, 2),
            }
        )

        # 5. Evaluate next-bar signals at bar i close
        if i < n_bars - 1:
            for sym_u in symbols:
                row = aligned[sym_u].loc[ts_ms]
                p_up = row.get("oos_prob", np.nan)
                if pd.isna(p_up):
                    continue
                row_dict = row.to_dict()
                bar_deriv = {
                    "funding_rate": float(row_dict["funding_rate"])
                    if "funding_rate" in row_dict and pd.notna(row_dict["funding_rate"])
                    else 0.0,
                    "oi_change_24h": float(row_dict["oi_change_24h"])
                    if "oi_change_24h" in row_dict and pd.notna(row_dict["oi_change_24h"])
                    else 0.0,
                    "fear_greed_index": float(row_dict["fear_greed"])
                    if "fear_greed" in row_dict and pd.notna(row_dict["fear_greed"])
                    else 50.0,
                }
                if use_regime:
                    reg = blend_signal_with_regime(
                        ml_prob=float(p_up),
                        row=row_dict,
                        base_buy_threshold=buy_thr,
                        base_sell_threshold=sell_thr,
                        enable_regime_switching=True,
                    )
                    score_prob = reg.blended_prob
                    eff_buy_t = reg.effective_buy_threshold
                    eff_sell_t = reg.effective_sell_threshold
                    size_mult = reg.regime_size_factor
                    reg_label = reg.regime
                else:
                    score_prob = float(p_up)
                    eff_buy_t = buy_thr
                    eff_sell_t = sell_thr
                    size_mult = 1.0
                    reg_label = "ENSEMBLE_ONLY"

                if enable_bayesian_fusion:
                    b_res = bayesian_fuse_probability(
                        prior_prob=score_prob, derivatives=bar_deriv, enabled=True
                    )
                    score_prob = b_res.posterior_prob

                sig = "BUY" if score_prob >= eff_buy_t else ("SELL" if score_prob <= eff_sell_t else "HOLD")

                if sym_u not in positions and sig == "BUY":
                    bar_dt = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=timezone.utc)
                    post_macro = (
                        find_post_macro_event(sym_u, bar_dt, events=macro_events)
                        if macro_events
                        else None
                    )
                    crew_sel = select_crew_strategy(
                        regime=reg_label,
                        signal=sig,
                        derivatives=bar_deriv,
                        all_trades=list(reversed(trades)),
                        enabled=enable_strategy_crew,
                        technicals=row_dict,
                        macro_post_event=post_macro,
                    )
                    if enable_strategy_crew and not crew_sel.allowed:
                        continue
                    bar_atr = (
                        float(row["atr_14"])
                        if "atr_14" in row and pd.notna(row["atr_14"])
                        else float(row["close"]) * 0.015
                    )
                    pending_buys.append(
                        {
                            "symbol": sym_u,
                            "prob": score_prob,
                            "atr": bar_atr,
                            "size_mult": size_mult * (crew_sel.size_multiplier if enable_strategy_crew else 1.0),
                            "regime": reg_label,
                            "strategy_id": crew_sel.strategy_id,
                            "sl_mult_factor": crew_sel.sl_mult_factor if enable_strategy_crew else 1.0,
                            "tp_mult_factor": crew_sel.tp_mult_factor if enable_strategy_crew else 1.0,
                            "tp1_mult_factor": crew_sel.tp1_mult_factor if enable_strategy_crew else 1.0,
                            "trailing_mult_factor": crew_sel.trailing_mult_factor if enable_strategy_crew else 1.0,
                            "funding_rate": bar_deriv["funding_rate"],
                        }
                    )
                elif sym_u in positions and sig == "SELL":
                    pending_sells.add(sym_u)

    # Portfolio performance statistics
    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
    total_return_pct = (final_equity / initial_capital - 1.0) * 100.0
    final_benchmark = equity_curve[-1]["benchmark"] if equity_curve else initial_capital
    bh_return_pct = (final_benchmark / initial_capital - 1.0) * 100.0

    eq_arr = np.array([pt["equity"] for pt in equity_curve], dtype=float)
    bar_returns = np.diff(eq_arr) / np.maximum(eq_arr[:-1], 1e-9) if len(eq_arr) > 2 else np.array([])
    ann_factor = BARS_PER_YEAR.get(timeframe, 8_760.0)
    sharpe = 0.0
    sortino = 0.0
    if len(bar_returns) > 2:
        std = float(np.std(bar_returns, ddof=1))
        if std > 1e-12:
            sharpe = float(np.mean(bar_returns) / std * np.sqrt(ann_factor))
        downside_diff = np.minimum(bar_returns, 0.0)
        d_std = float(np.sqrt(np.mean(downside_diff ** 2)))
        if d_std > 1e-12:
            sortino = float(np.mean(bar_returns) / d_std * np.sqrt(ann_factor))

    wins = [t for t in trades if t["realized_pnl"] > 0]
    losses = [t for t in trades if t["realized_pnl"] <= 0]
    win_rate_pct = (len(wins) / len(trades) * 100.0) if trades else 0.0
    gross_profit = sum(t["realized_pnl"] for t in wins)
    gross_loss = abs(sum(t["realized_pnl"] for t in losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.99 if gross_profit > 0 else 0.0)

    per_asset: list[dict[str, Any]] = []
    for sym_u in symbols:
        sym_trades = [t for t in trades if t["symbol"] == sym_u]
        sym_wins = [t for t in sym_trades if t["realized_pnl"] > 0]
        sym_pnl = sum(t["realized_pnl"] for t in sym_trades)
        per_asset.append(
            {
                "symbol": sym_u,
                "trades": len(sym_trades),
                "win_rate_pct": round((len(sym_wins) / len(sym_trades) * 100.0) if sym_trades else 0.0, 2),
                "realized_pnl": round(sym_pnl, 2),
                "oos_roc_auc": round(float(per_sym_data[sym_u]["metrics"].get("oos_roc_auc", 0.5)), 4),
            }
        )

    monte_carlo = run_monte_carlo_simulation(trades, initial_capital=initial_capital)

    return {
        "symbols": symbols,
        "timeframe": timeframe,
        "initial_capital": round(initial_capital, 2),
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_return_pct, 2),
        "buy_and_hold_return_pct": round(bh_return_pct, 2),
        "sharpe_ratio": round(sharpe, 3),
        "sortino_ratio": round(sortino, 3),
        "max_drawdown_pct": round(max_dd, 2),
        "win_rate_pct": round(win_rate_pct, 2),
        "profit_factor": round(profit_factor, 3),
        "total_trades": len(trades),
        "total_fees": round(total_fees, 2),
        "oos_bars": n_bars,
        "max_open_positions": risk.params.max_open_positions,
        "per_asset": per_asset,
        "correlation_matrix": corr_matrix,
        "monte_carlo": monte_carlo,
        "equity_curve": equity_curve,
        "trades": trades,
    }


def run_walk_forward_optimizer(
    model_manager: SignalModelManager,
    symbol: str,
    timeframe: str,
    ohlcv_df: pd.DataFrame,
    initial_capital: float = 10000.0,
    base_risk_params: RiskParams | None = None,
    enable_regime_switching: bool | None = None,
    n_splits: int = 5,
    enable_ev_gate: bool = False,
    enable_kelly_sizing: bool = False,
    enable_strategy_crew: bool = False,
    enable_bayesian_fusion: bool = False,
    fx_rate: float = 1.0,
) -> dict[str, Any]:
    """Optimize risk/threshold hyperparameters on OOS optimization slice & validate on unseen holdout."""
    from bot.engine.backtester import simulate_oos_backtest

    sym = symbol.upper().strip()
    wf = model_manager.train_walk_forward(
        symbol=sym,
        timeframe=timeframe,
        ohlcv_df=ohlcv_df,
        n_splits=n_splits,
        save=False,
    )
    use_regime = (
        model_manager.enable_regime_switching
        if enable_regime_switching is None
        else bool(enable_regime_switching)
    )
    valid_pos = np.flatnonzero(wf.oos_probabilities.notna().to_numpy())
    if len(valid_pos) < 60:
        raise ValueError(
            f"Bar Out-Of-Sample ({len(valid_pos)}) belum cukup untuk nested optimizer (minimal 60)."
        )

    split_idx = int(len(valid_pos) * 0.65)
    split_bar = int(valid_pos[split_idx])
    first_bar = int(valid_pos[0])

    opt_df = wf.featured_df.iloc[first_bar:split_bar].reset_index(drop=True)
    opt_probs = wf.oos_probabilities.iloc[first_bar:split_bar].reset_index(drop=True)

    hold_df = wf.featured_df.iloc[split_bar:].reset_index(drop=True)
    hold_probs = wf.oos_probabilities.iloc[split_bar:].reset_index(drop=True)

    if len(opt_df) < 30 or len(hold_df) < 25:
        raise ValueError("Irisan optimasi atau holdout terlalu pendek untuk evaluasi objektif.")

    base = base_risk_params or RiskParams()
    trials: list[dict[str, Any]] = []

    for buy_thr in (0.53, 0.56, 0.60):
        for sl_mult in (1.5, 2.0, 2.5):
            for tp_mult in (2.5, 3.5):
                for use_ptp in (False, True):
                    rp = replace(
                        base,
                        atr_sl_mult=sl_mult,
                        atr_tp_mult=tp_mult,
                        enable_partial_tp=use_ptp,
                        atr_tp1_mult=min(base.atr_tp1_mult, tp_mult * 0.6),
                    )
                    rep = simulate_oos_backtest(
                        symbol=sym,
                        timeframe=timeframe,
                        featured_df=opt_df,
                        oos_probabilities=opt_probs,
                        initial_capital=initial_capital,
                        buy_prob_threshold=buy_thr,
                        sell_prob_threshold=model_manager.sell_prob_threshold,
                        risk_params=rp,
                        enable_regime_switching=use_regime,
                        allow_short=bool(base.market_type == "futures" and base.enable_short_selling),
                        enable_ev_gate=enable_ev_gate,
                        enable_kelly_sizing=enable_kelly_sizing,
                        enable_strategy_crew=enable_strategy_crew,
                        enable_bayesian_fusion=enable_bayesian_fusion,
                        fx_rate=fx_rate,
                    )
                    calmar_like = rep.total_return_pct / max(rep.max_drawdown_pct, 2.0)
                    trade_penalty = 2.0 if rep.total_trades < 4 else 0.0
                    score = 0.5 * float(np.clip(rep.sharpe_ratio, -5.0, 10.0)) + 0.5 * calmar_like - trade_penalty
                    trials.append(
                        {
                            "buy_prob_threshold": buy_thr,
                            "atr_sl_mult": sl_mult,
                            "atr_tp_mult": tp_mult,
                            "enable_partial_tp": use_ptp,
                            "score": round(score, 3),
                            "return_pct": round(rep.total_return_pct, 2),
                            "sharpe_ratio": round(rep.sharpe_ratio, 3),
                            "max_drawdown_pct": round(rep.max_drawdown_pct, 2),
                            "win_rate_pct": round(rep.win_rate_pct, 2),
                            "profit_factor": round(rep.profit_factor, 3),
                            "total_trades": rep.total_trades,
                        }
                    )

    trials.sort(key=lambda t: t["score"], reverse=True)
    best = trials[0]

    best_rp = replace(
        base,
        atr_sl_mult=best["atr_sl_mult"],
        atr_tp_mult=best["atr_tp_mult"],
        enable_partial_tp=best["enable_partial_tp"],
        atr_tp1_mult=min(base.atr_tp1_mult, best["atr_tp_mult"] * 0.6),
    )
    holdout_rep = simulate_oos_backtest(
        symbol=sym,
        timeframe=timeframe,
        featured_df=hold_df,
        oos_probabilities=hold_probs,
        initial_capital=initial_capital,
        buy_prob_threshold=best["buy_prob_threshold"],
        sell_prob_threshold=model_manager.sell_prob_threshold,
        risk_params=best_rp,
        enable_regime_switching=use_regime,
        allow_short=bool(base.market_type == "futures" and base.enable_short_selling),
        enable_ev_gate=enable_ev_gate,
        enable_kelly_sizing=enable_kelly_sizing,
        enable_strategy_crew=enable_strategy_crew,
        enable_bayesian_fusion=enable_bayesian_fusion,
        fx_rate=fx_rate,
    )

    gen_warning = bool(
        (holdout_rep.total_return_pct < 0.0 and best["return_pct"] > 2.0)
        or (best["sharpe_ratio"] - holdout_rep.sharpe_ratio) > 2.5
    )

    return {
        "symbol": sym,
        "timeframe": timeframe,
        "combinations_tested": len(trials),
        "opt_bars": len(opt_df),
        "holdout_bars": len(hold_df),
        "model_metrics": wf.metrics,
        "best_params": {
            "buy_prob_threshold": best["buy_prob_threshold"],
            "atr_sl_mult": best["atr_sl_mult"],
            "atr_tp_mult": best["atr_tp_mult"],
            "enable_partial_tp": best["enable_partial_tp"],
        },
        "opt_metrics": best,
        "holdout_metrics": {
            "return_pct": round(holdout_rep.total_return_pct, 2),
            "buy_and_hold_return_pct": round(holdout_rep.buy_and_hold_return_pct, 2),
            "sharpe_ratio": round(holdout_rep.sharpe_ratio, 3),
            "max_drawdown_pct": round(holdout_rep.max_drawdown_pct, 2),
            "win_rate_pct": round(holdout_rep.win_rate_pct, 2),
            "profit_factor": round(holdout_rep.profit_factor, 3),
            "total_trades": holdout_rep.total_trades,
        },
        "generalization_warning": gen_warning,
        "top_trials": trials[:10],
    }
