"""
Alert Manager Module
====================

This module implements burn rate-based alerting that dramatically reduces
alert fatigue compared to traditional threshold-based monitoring.

=============================================================================
THE ALERT FATIGUE PROBLEM
=============================================================================

Traditional monitoring:
    Rule: "Alert if error_rate > 0.1%"
    
    Reality:
    - Brief network blip at 2am → ALERT!
    - 30-second deploy → ALERT!
    - One bad request out of 1000 → ALERT!
    
    Result:
    - Engineers get 50 alerts per day
    - Most alerts are noise (don't actually threaten SLO)
    - Engineers start ignoring alerts
    - Real incidents get missed because "probably another false alarm"
    
    This is ALERT FATIGUE - and it's dangerous.

=============================================================================
THE SRE APPROACH: BURN RATE ALERTING
=============================================================================

Instead of alerting on raw error rates, we alert on BURN RATE:
    "Is this problem consuming our error budget fast enough to matter?"

Key insight:
    A brief spike of errors is not a problem if:
    - It doesn't threaten our SLO commitment
    - We have plenty of error budget remaining
    
    But sustained elevated errors ARE a problem even if error rate is "low":
    - A 2× burn rate means we'll break SLO in half the time

=============================================================================
MULTI-WINDOW ALERTING
=============================================================================

We check burn rate over BOTH short and long windows:

    ┌─────────────────────────────────────────────────────────────────────┐
    │ MULTI-WINDOW DECISION MATRIX                                        │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │                │ Long Window LOW  │ Long Window HIGH │              │
    │ ───────────────┼──────────────────┼──────────────────│              │
    │ Short HIGH     │ NO ALERT         │ ALERT! ✓         │              │
    │                │ (brief spike)    │ (sustained issue)│              │
    │ ───────────────┼──────────────────┼──────────────────│              │
    │ Short LOW      │ NO ALERT         │ NO ALERT         │              │
    │                │ (all good)       │ (recovering)     │              │
    └─────────────────────────────────────────────────────────────────────┘
    
This approach:
- Catches sustained issues quickly (short window is high)
- Confirms issue is real, not transient (long window is also high)
- Avoids alerting on brief spikes or while recovering

=============================================================================
SEVERITY LEVELS
=============================================================================

Different burn rates warrant different response urgency:

    CRITICAL (14.4× burn rate):
        - 30-day budget exhausted in ~2 days
        - Requires immediate response
        - Likely to cause SLO breach if not addressed
    
    WARNING (6× burn rate):
        - 30-day budget exhausted in ~5 days
        - Investigate soon, but not drop-everything urgent
        - Time to diagnose properly before taking action
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Dict
import logging
from colorama import Fore, Style, init as colorama_init

from .models import Alert, AlertSeverity, SLIMetrics, ServiceConfig, BurnRateWindow
from .error_budget import ErrorBudgetCalculator, MultiWindowBurnRate
from .metrics_store import MetricsStore
from .sli_calculator import SLICalculator

logger = logging.getLogger(__name__)

# Initialize colorama for colored console output
colorama_init()


@dataclass
class AlertingConfig:
    """Configuration for the alerting system."""
    critical_burn_rate: float = 14.4  # ~2 days to exhaust 30-day budget
    warning_burn_rate: float = 6.0    # ~5 days to exhaust 30-day budget
    
    # Default multi-window configurations
    windows: List[BurnRateWindow] = field(default_factory=lambda: [
        BurnRateWindow(
            name="fast_burn",
            short_window_minutes=5,
            long_window_minutes=60,
            burn_rate_threshold=14.4,
        ),
        BurnRateWindow(
            name="slow_burn",
            short_window_minutes=30,
            long_window_minutes=360,
            burn_rate_threshold=6.0,
        ),
    ])


@dataclass
class ActiveAlert:
    """Tracks an alert that is currently firing."""
    alert: Alert
    first_fired: datetime
    last_fired: datetime
    fire_count: int = 1


class AlertManager:
    """
    Manages alerts based on burn rate analysis.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ ALERT MANAGER RESPONSIBILITIES                                      │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ 1. EVALUATE: Run multi-window burn rate analysis                    │
    │                                                                     │
    │ 2. DECIDE: Should an alert fire based on thresholds?                │
    │                                                                     │
    │ 3. DEDUPLICATE: Don't send the same alert repeatedly                │
    │                                                                     │
    │ 4. FORMAT: Create clear, actionable alert messages                  │
    │                                                                     │
    │ 5. OUTPUT: Display alerts with appropriate severity formatting      │
    └─────────────────────────────────────────────────────────────────────┘
    """
    
    def __init__(
        self,
        error_budget_calculator: ErrorBudgetCalculator,
        config: Optional[AlertingConfig] = None
    ):
        """
        Initialize the alert manager.
        
        Args:
            error_budget_calculator: Calculator for burn rate analysis
            config: Alerting thresholds and windows
        """
        self.calculator = error_budget_calculator
        self.config = config or AlertingConfig()
        
        # Track active alerts for deduplication
        self._active_alerts: Dict[str, List[ActiveAlert]] = {}
        
        # Keep alert history for analysis
        self._alert_history: List[Alert] = []
    
    def evaluate_and_alert(
        self,
        service: ServiceConfig,
        current_sli: Optional[SLIMetrics] = None
    ) -> List[Alert]:
        """
        Evaluate a service and generate any necessary alerts.
        
        This is the main entry point. It:
        1. Runs multi-window burn rate analysis for each configured window
        2. Determines if alerts should fire
        3. Creates and outputs new alerts
        
        Args:
            service: Service to evaluate
            current_sli: Pre-calculated SLI metrics (optional)
            
        Returns:
            List of new alerts generated (may be empty)
        """
        new_alerts = []
        
        # Evaluate each configured alert window
        for window_config in self.config.windows:
            result = self.calculator.evaluate_multi_window(
                service.name,
                service.slo,
                window_config,
            )
            
            if result is None:
                continue
            
            if result.should_alert:
                alert = self._create_alert(service, result, current_sli)
                if alert and self._should_fire(service.name, alert):
                    new_alerts.append(alert)
                    self._display_alert(alert)
        
        return new_alerts
    
    def _create_alert(
        self,
        service: ServiceConfig,
        burn_rate_result: MultiWindowBurnRate,
        sli: Optional[SLIMetrics]
    ) -> Optional[Alert]:
        """Create an alert from burn rate analysis results."""
        
        # Determine severity based on burn rate
        burn_rate = burn_rate_result.short_window.burn_rate
        if burn_rate >= self.config.critical_burn_rate:
            severity = AlertSeverity.CRITICAL
        elif burn_rate >= self.config.warning_burn_rate:
            severity = AlertSeverity.WARNING
        else:
            severity = AlertSeverity.INFO
        
        # Get error budget status
        budget_status = self.calculator.calculate_error_budget(
            service.name,
            service.slo
        )
        budget_remaining = budget_status.budget_remaining if budget_status else 0.0
        
        # Create alert title and description
        window_name = burn_rate_result.window_config.name
        title = f"High burn rate: {window_name}"
        
        description = self._format_description(burn_rate_result, budget_status, service)
        
        # Get SLI if not provided
        if sli is None:
            metrics = self.calculator.metrics_store.get_metrics(
                service.name,
                window_minutes=service.slo.window_minutes
            )
            sli = self.calculator.sli_calculator.calculate(metrics) if metrics else None
        
        if sli is None:
            return None
        
        return Alert(
            timestamp=datetime.now(),
            service_name=service.name,
            severity=severity,
            title=title,
            description=description,
            burn_rate=burn_rate,
            budget_remaining=budget_remaining,
            sli_metrics=sli,
        )
    
    def _format_description(
        self,
        result: MultiWindowBurnRate,
        budget_status,
        service: ServiceConfig
    ) -> str:
        """Format a detailed alert description."""
        short = result.short_window
        long = result.long_window
        
        lines = [
            f"Error budget burning at {short.burn_rate:.1f}× normal rate.",
            f"",
            f"Multi-window analysis:",
            f"  • Short ({short.window_minutes}min): {short.burn_rate:.1f}× burn rate",
            f"  • Long ({long.window_minutes}min): {long.burn_rate:.1f}× burn rate",
            f"",
        ]
        
        if budget_status:
            lines.append(f"Budget remaining: {budget_status.budget_remaining:.1%}")
            if budget_status.time_to_exhaustion_minutes:
                hours = budget_status.time_to_exhaustion_minutes / 60
                lines.append(f"Time to exhaustion: {hours:.1f} hours at current rate")
        
        lines.extend([
            f"",
            f"SLO: {service.slo.availability_target:.2%} over {service.slo.window_minutes}min",
        ])
        
        return "\n".join(lines)
    
    def _should_fire(self, service_name: str, alert: Alert) -> bool:
        """
        Check if alert should fire (deduplication logic).
        
        We avoid firing duplicate alerts by tracking active alerts.
        """
        if service_name not in self._active_alerts:
            self._active_alerts[service_name] = []
        
        # Check for existing alert of same severity
        for active in self._active_alerts[service_name]:
            if active.alert.severity == alert.severity:
                # Update existing alert
                active.last_fired = datetime.now()
                active.fire_count += 1
                return False  # Don't fire duplicate
        
        # New alert - track it
        self._active_alerts[service_name].append(ActiveAlert(
            alert=alert,
            first_fired=datetime.now(),
            last_fired=datetime.now(),
        ))
        
        self._alert_history.append(alert)
        return True
    
    def _display_alert(self, alert: Alert) -> None:
        """Display an alert to console with colored formatting."""
        
        # Color mapping by severity
        colors = {
            AlertSeverity.CRITICAL: Fore.RED,
            AlertSeverity.WARNING: Fore.YELLOW,
            AlertSeverity.INFO: Fore.BLUE,
        }
        color = colors.get(alert.severity, Fore.WHITE)
        
        # Format the output
        print(f"\n{color}{'═' * 60}")
        print(f"🚨 ALERT: {alert.severity.value.upper()}")
        print(f"{'═' * 60}{Style.RESET_ALL}")
        print(f"{color}Service:{Style.RESET_ALL}  {alert.service_name}")
        print(f"{color}Title:{Style.RESET_ALL}    {alert.title}")
        print(f"{color}Time:{Style.RESET_ALL}     {alert.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"{color}Burn Rate:{Style.RESET_ALL} {alert.burn_rate:.1f}×")
        print(f"{color}Budget:{Style.RESET_ALL}   {alert.budget_remaining:.1%} remaining")
        print(f"\n{color}Details:{Style.RESET_ALL}")
        for line in alert.description.split('\n'):
            print(f"  {line}")
        print(f"{color}{'═' * 60}{Style.RESET_ALL}\n")
    
    def get_active_alerts(self) -> Dict[str, List[ActiveAlert]]:
        """Get all currently active alerts."""
        return dict(self._active_alerts)
    
    def get_alert_history(self) -> List[Alert]:
        """Get alert history."""
        return list(self._alert_history)
    
    def clear_alerts(self, service_name: Optional[str] = None) -> None:
        """Clear active alerts."""
        if service_name:
            self._active_alerts.pop(service_name, None)
        else:
            self._active_alerts.clear()
    
    def get_summary(self) -> dict:
        """Get summary of alert status."""
        total_active = sum(len(a) for a in self._active_alerts.values())
        
        by_severity = {s: 0 for s in AlertSeverity}
        for alerts in self._active_alerts.values():
            for active in alerts:
                by_severity[active.alert.severity] += 1
        
        return {
            'total_active': total_active,
            'total_history': len(self._alert_history),
            'by_severity': {s.value: c for s, c in by_severity.items()},
            'services_alerting': list(self._active_alerts.keys()),
        }


def create_alert_manager(
    error_budget_calculator: ErrorBudgetCalculator,
    config: Optional[AlertingConfig] = None
) -> AlertManager:
    """Factory function to create an AlertManager instance."""
    return AlertManager(error_budget_calculator, config)


