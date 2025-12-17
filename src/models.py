"""
Data Models for Service Reliability Monitoring
===============================================

This module defines the core data structures used throughout the monitoring system.
Each class represents a key SRE concept with detailed explanations.

=============================================================================
KEY SRE CONCEPTS
=============================================================================

1. SERVICE LEVEL INDICATOR (SLI)
   ─────────────────────────────
   A quantitative measure of some aspect of the level of service provided.
   
   Think of SLIs as the "vital signs" of your service.
   
   Examples:
   - Availability: What percentage of requests succeed?
   - Latency: How long do requests take?
   - Error Rate: What percentage of requests fail?
   
   SLIs answer: "How is my service actually performing right now?"

2. SERVICE LEVEL OBJECTIVE (SLO)
   ─────────────────────────────
   A target value or range for an SLI measured over a time period.
   
   SLOs are the promises you make about your service's reliability.
   
   Examples:
   - "99.9% of requests will succeed over a 30-day window"
   - "99th percentile latency will be under 500ms"
   
   SLOs answer: "What level of reliability do we promise to deliver?"

3. ERROR BUDGET
   ────────────
   The amount of unreliability you can tolerate while still meeting your SLO.
   
   Formula: Error Budget = 1 - SLO Target
   
   Example:
   - SLO: 99.9% availability
   - Error Budget: 0.1% (about 43 minutes of downtime per month)
   
   Error budgets answer: "How much failure can we afford?"
   
   Why error budgets matter:
   - They make reliability a quantifiable, spendable resource
   - Teams can "spend" budget on risky feature launches
   - When budget is low, focus shifts to reliability

4. BURN RATE
   ──────────
   How fast you're consuming your error budget relative to the expected rate.
   
   Formula: Burn Rate = Actual Error Rate / Allowed Error Rate
   
   Interpretation:
   - 1.0x = Sustainable (budget lasts exactly the SLO window)
   - 2.0x = Consuming twice as fast (budget lasts half as long)
   - 14.4x = Critical! (30-day budget exhausted in ~2 days)
   
   Burn rates answer: "At this pace, will we break our SLO promise?"
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional, List


# =============================================================================
# HEALTH CHECK MODELS
# =============================================================================

class HealthStatus(Enum):
    """
    Result of a single health check probe.
    
    In SRE terms, each health check is an "event" that will be classified
    as either "good" or "bad" for SLI calculation.
    """
    HEALTHY = "healthy"      # Service responded successfully (2xx status)
    UNHEALTHY = "unhealthy"  # Service returned error or connection failed
    TIMEOUT = "timeout"      # Request timed out (latency issue)


@dataclass
class HealthCheckResult:
    """
    Result of a single health check probe.
    
    This is the raw data we collect from each probe. Many of these results
    are aggregated over time windows to calculate SLIs.
    
    Attributes:
        timestamp: When the check occurred (UTC)
        status: Whether the check passed or failed
        latency_ms: Response time in milliseconds (None if failed)
        status_code: HTTP status code received (None if connection failed)
        error_message: Description of failure (None if successful)
    """
    timestamp: datetime
    status: HealthStatus
    latency_ms: Optional[float] = None
    status_code: Optional[int] = None
    error_message: Optional[str] = None
    
    @property
    def is_successful(self) -> bool:
        """
        Determine if this check counts as a "good event" for SLI calculation.
        
        A check is successful if the service responded with HTTP 2xx.
        This is used when calculating availability:
        
            availability = count(successful) / count(total)
        """
        return self.status == HealthStatus.HEALTHY


# =============================================================================
# CONFIGURATION MODELS
# =============================================================================

@dataclass
class SLOConfig:
    """
    Service Level Objective configuration.
    
    This defines what reliability targets a service must meet.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ WHY THESE SPECIFIC METRICS?                                         │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ AVAILABILITY: The most fundamental metric.                          │
    │   "Is the service responding at all?"                               │
    │                                                                     │
    │ LATENCY (p99): We use 99th percentile, not average, because:        │
    │   - Averages hide outliers                                          │
    │   - p99 shows what the worst 1% of users experience                 │
    │   - If p99 is 5 seconds, 1 in 100 users waits 5+ seconds!           │
    │                                                                     │
    │ ERROR RATE: Even if available, is it returning correct responses?   │
    │   - A 500 error is "available" but not "working"                    │
    │                                                                     │
    │ WINDOW: SLOs are ALWAYS measured over a time period.                │
    │   - Without windows, one failure violates 99.9% SLO forever         │
    │   - Windows allow services to recover                               │
    │   - Common windows: 7 days, 30 days, rolling                        │
    └─────────────────────────────────────────────────────────────────────┘
    """
    availability_target: float  # Target availability (e.g., 0.999 = 99.9%)
    latency_p99_ms: float       # 99th percentile latency target in ms
    error_rate_target: float    # Maximum acceptable error rate (e.g., 0.001)
    window_minutes: int         # Time window for SLO evaluation
    
    @property
    def error_budget(self) -> float:
        """
        Calculate the error budget from the availability target.
        
        Error Budget = 1 - SLO Target
        
        Example:
            availability_target = 0.999 (99.9%)
            error_budget = 0.001 (0.1%)
            
        This 0.1% is the "budget" of unreliability we're allowed to have.
        Over a 30-day month, 0.1% = ~43 minutes of downtime allowed.
        """
        return 1.0 - self.availability_target


@dataclass
class ServiceConfig:
    """
    Configuration for a single monitored service.
    
    Combines the endpoint to check with its reliability requirements.
    """
    name: str                # Human-readable service name
    url: str                 # HTTP endpoint to probe
    timeout_seconds: float   # Max time to wait for response
    slo: SLOConfig           # Reliability targets


# =============================================================================
# SLI METRICS
# =============================================================================

@dataclass
class SLIMetrics:
    """
    Calculated Service Level Indicators for a time window.
    
    These are the actual measured values computed from raw health check data.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ HOW SLIs ARE CALCULATED                                             │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ AVAILABILITY = successful_checks / total_checks                     │
    │                                                                     │
    │   Example: 990 successful out of 1000 checks = 99.0% availability   │
    │                                                                     │
    │ ERROR RATE = failed_checks / total_checks                           │
    │                                                                     │
    │   Note: availability + error_rate = 1.0 (they're complements)       │
    │                                                                     │
    │ LATENCY p99 = 99th percentile of successful response times          │
    │                                                                     │
    │   Why only successful? Failed requests don't have meaningful        │
    │   latency - they either failed immediately or timed out.            │
    └─────────────────────────────────────────────────────────────────────┘
    """
    availability: float              # Fraction of successful checks (0.0 to 1.0)
    error_rate: float                # Fraction of failed checks (0.0 to 1.0)
    latency_p50_ms: Optional[float]  # Median latency (typical experience)
    latency_p99_ms: Optional[float]  # 99th percentile (worst 1%)
    total_checks: int                # Number of checks in the window
    window_start: datetime           # Start of measurement window
    window_end: datetime             # End of measurement window
    
    def meets_availability_slo(self, target: float) -> bool:
        """Check if availability meets or exceeds the SLO target."""
        return self.availability >= target
    
    def meets_latency_slo(self, target_ms: float) -> bool:
        """Check if p99 latency meets the SLO target (lower is better)."""
        if self.latency_p99_ms is None:
            return False  # No latency data means we can't confirm compliance
        return self.latency_p99_ms <= target_ms
    
    def meets_error_rate_slo(self, target: float) -> bool:
        """Check if error rate is at or below the SLO target."""
        return self.error_rate <= target


# =============================================================================
# ERROR BUDGET STATUS
# =============================================================================

@dataclass
class ErrorBudgetStatus:
    """
    Current status of the error budget for a service.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ THE ERROR BUDGET CONCEPT                                            │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ Think of error budget like a spending budget:                       │
    │                                                                     │
    │ • You have a fixed amount to "spend" over a period (e.g., month)    │
    │ • Each failure "spends" some of your budget                         │
    │ • When budget is exhausted, you've violated your SLO                │
    │                                                                     │
    │ Example with 99.9% SLO over 30 days:                                │
    │   Total budget: 0.1% = 43.2 minutes                                 │
    │   Day 1: 5 minutes downtime → Budget consumed: 11.6%                │
    │   Day 5: 10 minutes downtime → Budget consumed: 34.7%               │
    │   Budget remaining: 53.7%                                           │
    │                                                                     │
    │ BURN RATE tells you how fast you're spending:                       │
    │   - burn_rate = 1.0 → On track to use exactly 100% by month end     │
    │   - burn_rate = 2.0 → Will exhaust budget in 15 days                │
    │   - burn_rate = 10.0 → Will exhaust budget in 3 days!               │
    └─────────────────────────────────────────────────────────────────────┘
    """
    total_budget: float       # Total error budget (1 - SLO target)
    budget_consumed: float    # Fraction of budget used (0.0 to 1.0+)
    budget_remaining: float   # Fraction of budget left (0.0 to 1.0)
    burn_rate: float          # Current burn rate multiplier
    time_to_exhaustion_minutes: Optional[float]  # Estimated time until empty
    
    @property
    def is_exhausted(self) -> bool:
        """Check if the error budget is completely exhausted."""
        return self.budget_remaining <= 0
    
    @property
    def is_critical(self) -> bool:
        """Check if budget is critically low (<10% remaining)."""
        return self.budget_remaining < 0.10


# =============================================================================
# ALERTING MODELS
# =============================================================================

class AlertSeverity(Enum):
    """
    Alert severity levels based on burn rate thresholds.
    
    These map to incident response practices:
    - CRITICAL: Immediate response, likely SLO breach imminent
    - WARNING: Elevated risk, investigate soon
    - INFO: Notable but not immediately actionable
    """
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Alert:
    """
    An alert generated by the monitoring system.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ WHAT MAKES A GOOD ALERT?                                            │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ 1. ACTIONABLE: Someone can do something about it                    │
    │    Bad: "CPU is at 80%" (So what? Is that bad?)                     │
    │    Good: "Budget burn rate 14x - SLO breach in 2 days"              │
    │                                                                     │
    │ 2. TIMELY: Fired early enough to prevent SLO breach                 │
    │    We use burn rate to predict future impact                        │
    │                                                                     │
    │ 3. ACCURATE: Low false positive rate                                │
    │    Multi-window checking filters out brief spikes                   │
    │                                                                     │
    │ Traditional alerting: "error_rate > 1%" → ALERT!                    │
    │   Problem: Brief spikes trigger alerts constantly (alert fatigue)   │
    │                                                                     │
    │ Our approach: "burn_rate > 14.4 for 5min AND 60min" → ALERT!        │
    │   Only fires when there's sustained impact threatening the SLO      │
    └─────────────────────────────────────────────────────────────────────┘
    """
    timestamp: datetime
    service_name: str
    severity: AlertSeverity
    title: str
    description: str
    burn_rate: float
    budget_remaining: float
    sli_metrics: SLIMetrics


@dataclass
class BurnRateWindow:
    """
    Configuration for a burn rate evaluation window.
    
    Multi-window alerting uses paired windows:
    - Short window: Detects recent problems quickly
    - Long window: Confirms the problem is sustained
    
    Alert fires only when BOTH windows exceed the threshold.
    """
    name: str
    short_window_minutes: int
    long_window_minutes: int
    burn_rate_threshold: float


# =============================================================================
# SERVICE STATE
# =============================================================================

@dataclass
class ServiceState:
    """
    Complete monitoring state for a single service.
    
    This aggregates all monitoring data, making it easy to get
    a complete picture of service health at a glance.
    """
    config: ServiceConfig
    recent_checks: List[HealthCheckResult] = field(default_factory=list)
    current_sli: Optional[SLIMetrics] = None
    error_budget: Optional[ErrorBudgetStatus] = None
    active_alerts: List[Alert] = field(default_factory=list)
    last_check_time: Optional[datetime] = None


