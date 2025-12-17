"""
SLO Evaluator Module
====================

This module evaluates whether services are meeting their Service Level
Objectives (SLOs).

=============================================================================
WHAT ARE SLOs?
=============================================================================

Service Level Objectives are targets for your SLIs over a time period.
They define the reliability promises you make to your users.

Examples:
- "99.9% of requests will succeed over a 30-day window"
- "99th percentile latency will be under 500ms"
- "Monthly error rate will be below 0.1%"

=============================================================================
SLO COMPONENTS
=============================================================================

Every SLO has four parts:

1. THE METRIC (SLI): What we're measuring
   → Availability, latency, error rate

2. THE TARGET: What value we're aiming for
   → 99.9%, <500ms, <0.1%

3. THE WINDOW: Time period for measurement
   → 30 days, 7 days, rolling

4. THE COMPARISON: How to evaluate
   → Greater than, less than, equal to

=============================================================================
WHY SLOs MATTER
=============================================================================

SLOs create shared understanding:
- USERS know what to expect from the service
- ENGINEERS know when action is needed
- BUSINESS can make informed decisions about reliability investments

Without SLOs:
  Dev: "The service had 99.5% uptime this month"
  Manager: "Is that good or bad?"
  Dev: "...I don't know?"

With SLOs:
  Dev: "The service had 99.5% uptime against a 99.9% SLO"
  Manager: "We missed our target - what's the plan?"
  Dev: "We've identified the root cause and have a fix ready"
"""

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional
import logging

from .models import SLIMetrics, SLOConfig, ServiceConfig
from .sli_calculator import SLICalculator
from .metrics_store import MetricsStore

logger = logging.getLogger(__name__)


@dataclass
class SLOEvaluationResult:
    """
    Result of evaluating a service against its SLOs.
    
    This captures everything you need to know about SLO compliance:
    - Is each SLO being met?
    - What are the actual values vs targets?
    - How much margin (buffer) exists before violation?
    """
    service_name: str
    timestamp: datetime
    window_minutes: int
    
    # Availability SLO evaluation
    availability_target: float
    availability_actual: float
    availability_met: bool
    availability_margin: float  # Positive = buffer, Negative = violation
    
    # Latency SLO evaluation
    latency_target_ms: float
    latency_actual_ms: Optional[float]
    latency_met: bool
    latency_margin_ms: Optional[float]  # Positive = under target
    
    # Error rate SLO evaluation
    error_rate_target: float
    error_rate_actual: float
    error_rate_met: bool
    error_rate_margin: float  # Positive = under target
    
    # Overall status
    all_slos_met: bool
    total_checks: int
    
    def format_summary(self) -> str:
        """Generate a human-readable summary of SLO compliance."""
        status = "✅ ALL SLOs MET" if self.all_slos_met else "❌ SLO VIOLATION"
        
        lines = [
            f"",
            f"{'═' * 55}",
            f" SLO Evaluation: {self.service_name}",
            f"{'═' * 55}",
            f" Status: {status}",
            f" Window: {self.window_minutes} min ({self.total_checks} checks)",
            f"",
            f" 📊 AVAILABILITY",
            f"    Target:  {self.availability_target:.2%}",
            f"    Actual:  {self.availability_actual:.2%}",
            f"    Status:  {'✅' if self.availability_met else '❌'}",
            f"    Margin:  {self.availability_margin:+.3%}",
            f"",
            f" ⏱️  LATENCY (p99)",
            f"    Target:  {self.latency_target_ms:.0f}ms",
        ]
        
        if self.latency_actual_ms is not None:
            lines.extend([
                f"    Actual:  {self.latency_actual_ms:.0f}ms",
                f"    Status:  {'✅' if self.latency_met else '❌'}",
                f"    Margin:  {self.latency_margin_ms:+.0f}ms",
            ])
        else:
            lines.append(f"    Actual:  N/A (no successful checks)")
        
        lines.extend([
            f"",
            f" 🚫 ERROR RATE",
            f"    Target:  ≤{self.error_rate_target:.3%}",
            f"    Actual:  {self.error_rate_actual:.3%}",
            f"    Status:  {'✅' if self.error_rate_met else '❌'}",
            f"    Margin:  {self.error_rate_margin:+.3%}",
            f"{'═' * 55}",
        ])
        
        return "\n".join(lines)


class SLOEvaluator:
    """
    Evaluates services against their defined Service Level Objectives.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ SLO EVALUATION FLOW                                                 │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │   1. Fetch metrics from store for the SLO window                    │
    │                         │                                           │
    │                         ▼                                           │
    │   2. Calculate current SLIs using SLI calculator                    │
    │                         │                                           │
    │                         ▼                                           │
    │   3. Compare each SLI against its target                            │
    │      ┌────────────────┬────────────────┬────────────────┐           │
    │      │ Availability   │ Latency p99    │ Error Rate     │           │
    │      │ actual ≥ target│ actual ≤ target│ actual ≤ target│           │
    │      └────────────────┴────────────────┴────────────────┘           │
    │                         │                                           │
    │                         ▼                                           │
    │   4. Calculate margin (buffer before violation)                     │
    │                         │                                           │
    │                         ▼                                           │
    │   5. Return comprehensive evaluation result                         │
    └─────────────────────────────────────────────────────────────────────┘
    """
    
    def __init__(
        self,
        metrics_store: MetricsStore,
        sli_calculator: SLICalculator
    ):
        """
        Initialize the SLO evaluator.
        
        Args:
            metrics_store: Store containing health check metrics
            sli_calculator: Calculator for computing SLIs
        """
        self.metrics_store = metrics_store
        self.sli_calculator = sli_calculator
    
    def evaluate(self, service: ServiceConfig) -> Optional[SLOEvaluationResult]:
        """
        Evaluate a service against its defined SLOs.
        
        Args:
            service: Service configuration with SLO definitions
            
        Returns:
            SLOEvaluationResult with compliance status,
            or None if insufficient data
        """
        slo = service.slo
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 1: Fetch metrics for the SLO time window
        # ─────────────────────────────────────────────────────────────────
        metrics = self.metrics_store.get_metrics(
            service.name,
            window_minutes=slo.window_minutes
        )
        
        if not metrics:
            logger.warning(f"No metrics available for {service.name}")
            return None
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 2: Calculate current SLIs
        # ─────────────────────────────────────────────────────────────────
        sli = self.sli_calculator.calculate(metrics)
        if sli is None:
            return None
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 3: Evaluate availability SLO
        # ─────────────────────────────────────────────────────────────────
        # Availability must be >= target
        availability_met = sli.availability >= slo.availability_target
        availability_margin = sli.availability - slo.availability_target
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 4: Evaluate latency SLO
        # ─────────────────────────────────────────────────────────────────
        # Latency (p99) must be <= target (lower is better)
        if sli.latency_p99_ms is not None:
            latency_met = sli.latency_p99_ms <= slo.latency_p99_ms
            latency_margin = slo.latency_p99_ms - sli.latency_p99_ms
        else:
            latency_met = False  # Can't confirm compliance without data
            latency_margin = None
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 5: Evaluate error rate SLO
        # ─────────────────────────────────────────────────────────────────
        # Error rate must be <= target (lower is better)
        error_rate_met = sli.error_rate <= slo.error_rate_target
        error_rate_margin = slo.error_rate_target - sli.error_rate
        
        # ─────────────────────────────────────────────────────────────────
        # STEP 6: Determine overall compliance
        # ─────────────────────────────────────────────────────────────────
        all_met = availability_met and latency_met and error_rate_met
        
        return SLOEvaluationResult(
            service_name=service.name,
            timestamp=datetime.now(),
            window_minutes=slo.window_minutes,
            availability_target=slo.availability_target,
            availability_actual=sli.availability,
            availability_met=availability_met,
            availability_margin=availability_margin,
            latency_target_ms=slo.latency_p99_ms,
            latency_actual_ms=sli.latency_p99_ms,
            latency_met=latency_met,
            latency_margin_ms=latency_margin,
            error_rate_target=slo.error_rate_target,
            error_rate_actual=sli.error_rate,
            error_rate_met=error_rate_met,
            error_rate_margin=error_rate_margin,
            all_slos_met=all_met,
            total_checks=sli.total_checks,
        )
    
    def evaluate_all(
        self,
        services: List[ServiceConfig]
    ) -> List[SLOEvaluationResult]:
        """
        Evaluate all services against their SLOs.
        
        Args:
            services: List of service configurations
            
        Returns:
            List of evaluation results (may be shorter if some lack data)
        """
        results = []
        for service in services:
            result = self.evaluate(service)
            if result:
                results.append(result)
        return results
    
    def get_compliance_summary(
        self,
        services: List[ServiceConfig]
    ) -> dict:
        """
        Get a high-level compliance summary across all services.
        
        Useful for dashboards or quick status checks.
        
        Args:
            services: List of service configurations
            
        Returns:
            Summary dictionary with compliance statistics
        """
        results = self.evaluate_all(services)
        
        if not results:
            return {
                'total_services': len(services),
                'evaluated': 0,
                'compliant': 0,
                'non_compliant': 0,
                'compliance_rate': 0.0,
            }
        
        compliant = sum(1 for r in results if r.all_slos_met)
        
        return {
            'total_services': len(services),
            'evaluated': len(results),
            'compliant': compliant,
            'non_compliant': len(results) - compliant,
            'compliance_rate': compliant / len(results),
            'services': {
                r.service_name: {
                    'compliant': r.all_slos_met,
                    'availability': r.availability_actual,
                    'latency_p99': r.latency_actual_ms,
                    'error_rate': r.error_rate_actual,
                }
                for r in results
            }
        }


def create_slo_evaluator(
    metrics_store: MetricsStore,
    sli_calculator: SLICalculator
) -> SLOEvaluator:
    """Factory function to create an SLOEvaluator instance."""
    return SLOEvaluator(metrics_store, sli_calculator)


