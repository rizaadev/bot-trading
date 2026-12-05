"""Octaviq v7.3 Quantitative Intelligence Modules (Bayesian Fusion, EV/Kelly, Vetting, Crew, Telemetry)."""

from bot.quant.ev_kelly import EVEvaluation, compute_side_win_prob, evaluate_ev_and_kelly
from bot.quant.macro_calendar import (
    MacroEvent,
    MacroGuardResult,
    evaluate_macro_event_guard,
    find_post_macro_event,
    generate_macro_events_for_range,
)
from bot.quant.signal_fusion import BayesianFusionResult, bayesian_fuse_probability
from bot.quant.strategy_crew import (
    CREW_DEFINITIONS,
    CrewSelection,
    build_crew_overview,
    get_crew_sl_tp_factors,
    select_crew_strategy,
)
from bot.quant.telemetry import (
    DecisionFunnelTracker,
    PipelineStatusTracker,
    compute_equity_milestones,
    compute_watchlist_correlation_matrix,
)
from bot.quant.vetting import VettingResult, VettingThresholds, evaluate_pre_trade_vetting

__all__ = [
    "BayesianFusionResult",
    "bayesian_fuse_probability",
    "EVEvaluation",
    "compute_side_win_prob",
    "evaluate_ev_and_kelly",
    "VettingThresholds",
    "VettingResult",
    "evaluate_pre_trade_vetting",
    "CREW_DEFINITIONS",
    "CrewSelection",
    "get_crew_sl_tp_factors",
    "select_crew_strategy",
    "build_crew_overview",
    "DecisionFunnelTracker",
    "PipelineStatusTracker",
    "compute_watchlist_correlation_matrix",
    "compute_equity_milestones",
    "MacroEvent",
    "MacroGuardResult",
    "evaluate_macro_event_guard",
    "find_post_macro_event",
    "generate_macro_events_for_range",
]
