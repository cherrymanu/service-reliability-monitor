"""
Error Budget & Burn Rate Calculator
====================================

This module implements error budget tracking and burn rate calculations -
the core of SRE-style monitoring that reduces alert fatigue.

=============================================================================
WHAT IS AN ERROR BUDGET?
=============================================================================

An error budget is the maximum unreliability a service can have while
still meeting its SLO.

    Error Budget = 1 - SLO Target

Example:
    SLO: 99.9% availability
    Error Budget: 1 - 0.999 = 0.001 (0.1%)
    
    Over 30 days: 0.1% × 30 × 24 × 60 = 43.2 minutes of downtime allowed

=============================================================================
WHY ERROR BUDGETS MATTER
=============================================================================

Error budgets transform reliability from a vague concept into a
QUANTIFIABLE, SPENDABLE RESOURCE.

WITHOUT Error Budgets:
    Dev: "Can we ship this risky feature?"
    SRE: "It might cause problems..."
    Dev: "But we really need it!"
    → Conflict, frustration

WITH Error Budgets:
    Dev: "Can we ship this risky feature?"
    SRE: "We have 80% budget remaining. What's the risk estimate?"
    Dev: "About 10% of budget worst case"
    SRE: "Go ahead, we can afford it"
    → Data-driven decision

=============================================================================
WHAT IS BURN RATE?
=============================================================================

Burn rate measures HOW FAST you're consuming your error budget compared
to the sustainable rate.

    Burn Rate = Actual Error Rate / Allowed Error Rate

Interpretation:
    burn_rate = 1.0  → Sustainable (budget lasts exactly the SLO window)
    burn_rate = 2.0  → Budget consumed 2× faster (lasts half as long)
    burn_rate = 0.5  → Budget consumed slowly (have extra margin)
    burn_rate = 14.4 → CRITICAL! 30-day budget exhausted in ~2 days

=============================================================================
WHY BURN RATE FOR ALERTING?
=============================================================================

Traditional alerting:
    "Alert if error_rate > 1%"
    Problem: Brief spikes trigger alerts even if they don't threaten SLO
    Result: ALERT FATIGUE - engineers ignore alerts

Burn rate alerting:
    "Alert if budget being consumed 14× faster for sustained period"
    Why better: Focuses on SUSTAINED issues that actually threaten SLO
    Result: Fewer, more meaningful alerts

=============================================================================
MULTI-WINDOW BURN RATE
=============================================================================

Google SRE recommends checking burn rate over multiple windows:

    Short window (5 min):  Detects recent problems
    Long window (60 min):  Confirms problem is sustained

Alert only when BOTH windows show elevated burn rate.

Why both?
- Short window alone: Would alert on brief spikes (false positives)
- Long window alone: Would be slow to detect new problems
- Both together: Catches sustained issues quickly, ignores blips
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import logging

from .models import ErrorBudgetStatus, SLOConfig, BurnRateWindow
from .metrics_store import MetricsStore
from .sli_calculator import SLICalculator

logger = logging.getLogger(__name__)


@dataclass
class BurnRateResult:
    """Result of burn rate calculation for a single time window."""
    window_minutes: int
    error_rate: float
    burn_rate: float
    exceeds_threshold: bool
    threshold: float


@dataclass
class MultiWindowBurnRate:
    """
    Result of multi-window burn rate evaluation.
    
    Both short and long windows must exceed threshold for alert to fire.
    This filtering dramatically reduces false positives.
    """
    window_config: BurnRateWindow
    short_window: BurnRateResult
    long_window: BurnRateResult
    should_alert: bool  # True only if BOTH windows exceed threshold


class ErrorBudgetCalculator:
    """
    Calculates error budget consumption and burn rates.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ ERROR BUDGET VISUALIZATION                                          │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ SLO: 99.9% availability over 30 days                                │
    │ Error Budget: 0.1% = 43.2 minutes                                   │
    │                                                                     │
    │ Budget gauge:                                                       │
    │ ┌──────────────────────────────────────────────────────────────┐    │
    │ │████████████████████████████████████░░░░░░░░░░░░░░░░░░░░░░░░░░│    │
    │ └──────────────────────────────────────────────────────────────┘    │
    │  0%                    60% consumed                          100%   │
    │                         ▲                                           │
    │                         │                                           │
    │                    Current state                                    │
    │                                                                     │
    │ Burn rate = 2.0×                                                    │
    │ At this rate, remaining 40% will be consumed in:                    │
    │ (0.4 / 2.0) × 30 days = 6 days                                      │
    └─────────────────────────────────────────────────────────────────────┘
    """
    
    def __init__(
        self,
        metrics_store: MetricsStore,
        sli_calculator: SLICalculator
    ):
        """
        Initialize the error budget calculator.
        
        Args:
            metrics_store: Store containing health check metrics
            sli_calculator: Calculator for computing SLIs
        """
        self.metrics_store = metrics_store
        self.sli_calculator = sli_calculator
    
    def calculate_error_budget(
        self,
        service_name: str,
        slo: SLOConfig
    ) -> Optional[ErrorBudgetStatus]:
        """
        Calculate current error budget status for a service.
        
        Args:
            service_name: Name of the service
            slo: SLO configuration with targets
            
        Returns:
            ErrorBudgetStatus with budget consumption and burn rate
        """
        metrics = self.metrics_store.get_metrics(
            service_name,
            window_minutes=slo.window_minutes
        )
        
        if not metrics:
            logger.debug(f"No metrics for error budget: {service_name}")
            return None
        
        sli = self.sli_calculator.calculate(metrics)
        if sli is None:
            return None
        
        # ─────────────────────────────────────────────────────────────────
        # CALCULATE ERROR BUDGET COMPONENTS
        # ─────────────────────────────────────────────────────────────────
        total_budget = slo.error_budget  # = 1 - availability_target
        actual_error_rate = sli.error_rate
        
        # Budget consumed = actual_error_rate / allowed_error_rate
        # If < 1.0: within budget
        # If > 1.0: over budget (SLO violated)
        if total_budget > 0:
            budget_consumed = actual_error_rate / total_budget
        else:
            # SLO is 100% - any error exhausts budget
            budget_consumed = float('inf') if actual_error_rate > 0 else 0.0
        
        budget_remaining = max(0.0, 1.0 - budget_consumed)
        
        # ─────────────────────────────────────────────────────────────────
        # CALCULATE BURN RATE
        # ─────────────────────────────────────────────────────────────────
        burn_rate = self._calculate_burn_rate(actual_error_rate, total_budget)
        
        # ─────────────────────────────────────────────────────────────────
        # ESTIMATE TIME TO EXHAUSTION
        # ─────────────────────────────────────────────────────────────────
        # If burning faster than sustainable, estimate when budget runs out
        time_to_exhaustion = None
        if burn_rate > 1.0 and budget_remaining > 0:
            # Time = remaining_fraction / excess_burn_rate × window
            excess_rate = burn_rate - 1.0
            time_to_exhaustion = (budget_remaining / excess_rate) * slo.window_minutes
        
        return ErrorBudgetStatus(
            total_budget=total_budget,
            budget_consumed=min(budget_consumed, 1.0),  # Cap display at 100%
            budget_remaining=budget_remaining,
            burn_rate=burn_rate,
            time_to_exhaustion_minutes=time_to_exhaustion,
        )
    
    def _calculate_burn_rate(
        self,
        actual_error_rate: float,
        allowed_error_rate: float
    ) -> float:
        """
        Calculate burn rate from actual and allowed error rates.
        
        ┌─────────────────────────────────────────────────────────────────┐
        │ BURN RATE FORMULA                                               │
        ├─────────────────────────────────────────────────────────────────┤
        │                                                                 │
        │                     actual_error_rate                           │
        │   burn_rate = ───────────────────────────                       │
        │                    allowed_error_rate                           │
        │                                                                 │
        │ Interpretation:                                                 │
        │   1.0  = Sustainable (budget lasts exactly the window)          │
        │   2.0  = 2× faster (budget lasts half the window)               │
        │   14.4 = 30-day budget exhausted in ~2 days                     │
        │   36.0 = 30-day budget exhausted in ~20 hours                   │
        └─────────────────────────────────────────────────────────────────┘
        
        Args:
            actual_error_rate: Current observed error rate
            allowed_error_rate: Maximum allowed (error budget)
            
        Returns:
            Burn rate multiplier
        """
        if allowed_error_rate <= 0:
            # 100% SLO means any error is infinite burn rate
            return float('inf') if actual_error_rate > 0 else 0.0
        
        return actual_error_rate / allowed_error_rate
    
    def calculate_burn_rate_for_window(
        self,
        service_name: str,
        slo: SLOConfig,
        window_minutes: int,
        threshold: float
    ) -> Optional[BurnRateResult]:
        """
        Calculate burn rate for a specific time window.
        
        Used for multi-window alerting.
        
        Args:
            service_name: Name of the service
            slo: SLO configuration
            window_minutes: Time window to evaluate
            threshold: Burn rate threshold for alerting
            
        Returns:
            BurnRateResult for this window
        """
        metrics = self.metrics_store.get_metrics(
            service_name,
            window_minutes=window_minutes
        )
        
        if not metrics:
            return None
        
        sli = self.sli_calculator.calculate(metrics)
        if sli is None:
            return None
        
        burn_rate = self._calculate_burn_rate(sli.error_rate, slo.error_budget)
        
        return BurnRateResult(
            window_minutes=window_minutes,
            error_rate=sli.error_rate,
            burn_rate=burn_rate,
            exceeds_threshold=burn_rate > threshold,
            threshold=threshold,
        )
    
    def evaluate_multi_window(
        self,
        service_name: str,
        slo: SLOConfig,
        window_config: BurnRateWindow
    ) -> Optional[MultiWindowBurnRate]:
        """
        Evaluate burn rate using multi-window approach.
        
        ┌─────────────────────────────────────────────────────────────────┐
        │ MULTI-WINDOW BURN RATE STRATEGY                                 │
        ├─────────────────────────────────────────────────────────────────┤
        │                                                                 │
        │ Time ──────────────────────────────────────────────────────────►│
        │                                                                 │
        │ Long window (60 min):                                           │
        │ └────────────────────────────────────────────────────────┘      │
        │                                                                 │
        │ Short window (5 min):                                           │
        │                                          └────────────────┘     │
        │                                                                 │
        │ Alert fires only when BOTH windows exceed threshold:            │
        │   - Brief spike: Short high, Long normal → NO ALERT             │
        │   - Sustained issue: Short high, Long high → ALERT!             │
        │   - Recovering: Short normal, Long high → NO ALERT              │
        │                                                                 │
        │ This filters out transient issues that don't threaten SLO.      │
        └─────────────────────────────────────────────────────────────────┘
        
        Args:
            service_name: Name of the service
            slo: SLO configuration
            window_config: Multi-window configuration
            
        Returns:
            MultiWindowBurnRate with evaluation for both windows
        """
        # Calculate burn rate for short window
        short_result = self.calculate_burn_rate_for_window(
            service_name,
            slo,
            window_config.short_window_minutes,
            window_config.burn_rate_threshold,
        )
        
        # Calculate burn rate for long window
        long_result = self.calculate_burn_rate_for_window(
            service_name,
            slo,
            window_config.long_window_minutes,
            window_config.burn_rate_threshold,
        )
        
        if short_result is None or long_result is None:
            return None
        
        # Alert only if BOTH windows exceed threshold
        should_alert = (
            short_result.exceeds_threshold and
            long_result.exceeds_threshold
        )
        
        return MultiWindowBurnRate(
            window_config=window_config,
            short_window=short_result,
            long_window=long_result,
            should_alert=should_alert,
        )


def create_error_budget_calculator(
    metrics_store: MetricsStore,
    sli_calculator: SLICalculator
) -> ErrorBudgetCalculator:
    """Factory function to create an ErrorBudgetCalculator instance."""
    return ErrorBudgetCalculator(metrics_store, sli_calculator)


# =============================================================================
# REFERENCE: Common burn rate thresholds
# =============================================================================
# These values are from Google SRE recommendations.
# They represent how quickly a 30-day budget would be exhausted.

BURN_RATE_REFERENCE = {
    36.0: "~20 hours (immediate emergency)",
    14.4: "~2 days (critical)",
    6.0: "~5 days (warning)",
    3.0: "~10 days (elevated)",
    1.0: "30 days (sustainable)",
    0.5: "60 days (healthy buffer)",
}


