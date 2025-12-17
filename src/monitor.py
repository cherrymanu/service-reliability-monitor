"""
Main Monitoring Orchestrator
============================

This module brings together all components to form the complete
SRE monitoring system.

=============================================================================
THE MONITORING CYCLE
=============================================================================

Every N seconds:
1. CHECK: Probe each service's health endpoint
2. STORE: Save results in the metrics store
3. CALCULATE: Compute current SLIs
4. EVALUATE: Check SLOs and error budgets
5. ALERT: Fire alerts if burn rate thresholds exceeded
6. DISPLAY: Show status summary

=============================================================================
DESIGN PRINCIPLES
=============================================================================

1. FAIL SAFE
   If monitoring itself fails, log and continue - don't crash.
   The worst time to have your monitoring break is during an incident.

2. INDEPENDENT CHECKS
   One service's failure doesn't affect checking others.
   Each service is checked and evaluated independently.

3. GRACEFUL SHUTDOWN
   Handle Ctrl+C and SIGTERM cleanly.
   Clean up resources before exiting.

4. OBSERVABLE
   The monitor itself is observable via logs and stats.
   You should be able to see what the monitor is doing.
"""

import time
import signal
from datetime import datetime
from typing import List, Optional, Dict
import logging
from colorama import Fore, Style, init as colorama_init

from .models import ServiceConfig, ServiceState
from .health_checker import HealthChecker, create_health_checker
from .metrics_store import MetricsStore, create_metrics_store
from .sli_calculator import SLICalculator, create_sli_calculator
from .slo_evaluator import SLOEvaluator, create_slo_evaluator
from .error_budget import ErrorBudgetCalculator, create_error_budget_calculator
from .alerter import AlertManager, AlertingConfig, create_alert_manager

# Initialize colorama
colorama_init()

# Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%H:%M:%S',
)
logger = logging.getLogger(__name__)


class ServiceReliabilityMonitor:
    """
    The main monitoring orchestrator.
    
    This class ties together all the SRE monitoring components:
    - Health checking (probing services)
    - Metrics storage (keeping history)
    - SLI calculation (measuring performance)
    - SLO evaluation (checking compliance)
    - Error budget tracking (budget consumption)
    - Burn rate alerting (detecting sustained issues)
    """
    
    def __init__(
        self,
        services: List[ServiceConfig],
        check_interval_seconds: int = 10,
        metrics_retention_minutes: int = 60,
        alerting_config: Optional[AlertingConfig] = None,
    ):
        """
        Initialize the monitoring system.
        
        Args:
            services: List of services to monitor
            check_interval_seconds: How often to check services
            metrics_retention_minutes: How long to keep metrics
            alerting_config: Configuration for alerting thresholds
        """
        self.services = services
        self.check_interval = check_interval_seconds
        
        # Initialize all components
        self.health_checker = create_health_checker()
        self.metrics_store = create_metrics_store(metrics_retention_minutes)
        self.sli_calculator = create_sli_calculator()
        self.slo_evaluator = create_slo_evaluator(
            self.metrics_store,
            self.sli_calculator,
        )
        self.error_budget_calculator = create_error_budget_calculator(
            self.metrics_store,
            self.sli_calculator,
        )
        self.alert_manager = create_alert_manager(
            self.error_budget_calculator,
            alerting_config,
        )
        
        # Track state for each service
        self.service_states: Dict[str, ServiceState] = {
            s.name: ServiceState(config=s) for s in services
        }
        
        # Control flags
        self._running = False
        self._shutdown_requested = False
    
    def start(self) -> None:
        """
        Start the monitoring loop.
        
        Runs continuously until stop() is called or process receives
        a shutdown signal (Ctrl+C, SIGTERM).
        """
        self._running = True
        self._setup_signal_handlers()
        
        self._print_startup_banner()
        
        try:
            self._run_loop()
        except KeyboardInterrupt:
            logger.info("\nShutdown requested...")
        finally:
            self._cleanup()
    
    def stop(self) -> None:
        """Request graceful shutdown."""
        self._shutdown_requested = True
        self._running = False
    
    def _setup_signal_handlers(self) -> None:
        """Set up handlers for graceful shutdown."""
        def handler(signum, frame):
            logger.info(f"\nReceived signal {signum}, shutting down...")
            self.stop()
        
        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)
    
    def _run_loop(self) -> None:
        """Main monitoring loop."""
        iteration = 0
        
        while self._running and not self._shutdown_requested:
            iteration += 1
            cycle_start = datetime.now()
            
            logger.info(f"\n{'─' * 55}")
            logger.info(f"Cycle #{iteration} - {cycle_start.strftime('%H:%M:%S')}")
            logger.info(f"{'─' * 55}")
            
            # Check each service
            for service in self.services:
                self._check_service(service)
            
            # Display status summary
            self._print_status_summary()
            
            # Sleep until next cycle
            elapsed = (datetime.now() - cycle_start).total_seconds()
            sleep_time = max(0, self.check_interval - elapsed)
            
            if sleep_time > 0 and self._running:
                time.sleep(sleep_time)
    
    def _check_service(self, service: ServiceConfig) -> None:
        """
        Perform complete check cycle for a service.
        
        1. Health check
        2. Store metrics
        3. Calculate SLI
        4. Update error budget
        5. Evaluate alerts
        """
        try:
            # 1. Health check
            result = self.health_checker.check(service)
            
            # 2. Store metrics
            self.metrics_store.store(service.name, result)
            
            # 3. Update service state
            state = self.service_states[service.name]
            state.recent_checks.append(result)
            state.last_check_time = result.timestamp
            
            # Keep only last 10 checks in state
            if len(state.recent_checks) > 10:
                state.recent_checks = state.recent_checks[-10:]
            
            # 4. Calculate SLI
            metrics = self.metrics_store.get_metrics(
                service.name,
                window_minutes=service.slo.window_minutes
            )
            state.current_sli = self.sli_calculator.calculate(metrics)
            
            # 5. Calculate error budget
            state.error_budget = self.error_budget_calculator.calculate_error_budget(
                service.name,
                service.slo
            )
            
            # 6. Evaluate alerts
            alerts = self.alert_manager.evaluate_and_alert(
                service,
                state.current_sli
            )
            state.active_alerts = alerts
            
            # Log result
            status = "✅" if result.is_successful else "❌"
            latency = f"{result.latency_ms:.0f}ms" if result.latency_ms else "N/A"
            logger.info(f"  {status} {service.name}: {result.status.value} ({latency})")
            
        except Exception as e:
            logger.error(f"  ⚠️  Error checking {service.name}: {e}")
    
    def _print_startup_banner(self) -> None:
        """Print startup information."""
        print(f"\n{Fore.CYAN}{'═' * 55}")
        print(" SERVICE RELIABILITY MONITOR")
        print(f"{'═' * 55}{Style.RESET_ALL}")
        print(f" Monitoring {len(self.services)} services")
        print(f" Check interval: {self.check_interval}s")
        print()
        
        print(f"{Fore.CYAN}Configured Services:{Style.RESET_ALL}")
        for svc in self.services:
            print(f"  • {svc.name}")
            print(f"    URL: {svc.url}")
            print(f"    SLO: {svc.slo.availability_target:.2%} availability")
            print(f"    Error Budget: {svc.slo.error_budget:.3%}")
        print()
    
    def _print_status_summary(self) -> None:
        """Print current status of all services."""
        print(f"\n{Fore.CYAN}━━━ STATUS SUMMARY ━━━{Style.RESET_ALL}")
        
        for name, state in self.service_states.items():
            if state.current_sli is None:
                print(f"  {name}: Insufficient data")
                continue
            
            sli = state.current_sli
            budget = state.error_budget
            config = state.config
            
            # Determine status color
            if budget and budget.is_exhausted:
                color = Fore.RED
                status = "BUDGET EXHAUSTED"
            elif budget and budget.is_critical:
                color = Fore.YELLOW
                status = "BUDGET LOW"
            elif sli.availability < config.slo.availability_target:
                color = Fore.YELLOW
                status = "SLO AT RISK"
            else:
                color = Fore.GREEN
                status = "HEALTHY"
            
            print(f"\n  {color}■{Style.RESET_ALL} {name} [{status}]")
            print(f"    Availability: {sli.availability:.2%} (target: {config.slo.availability_target:.2%})")
            
            if sli.latency_p99_ms:
                lat_color = Fore.GREEN if sli.latency_p99_ms <= config.slo.latency_p99_ms else Fore.RED
                print(f"    Latency p99: {lat_color}{sli.latency_p99_ms:.0f}ms{Style.RESET_ALL} (target: {config.slo.latency_p99_ms}ms)")
            
            if budget:
                bud_color = Fore.GREEN if budget.budget_remaining > 0.5 else (
                    Fore.YELLOW if budget.budget_remaining > 0.1 else Fore.RED
                )
                print(f"    Error Budget: {bud_color}{budget.budget_remaining:.1%} remaining{Style.RESET_ALL}")
                print(f"    Burn Rate: {budget.burn_rate:.1f}×")
            
            print(f"    Checks: {sli.total_checks} in last {config.slo.window_minutes}min")
        
        # Alert summary
        summary = self.alert_manager.get_summary()
        if summary['total_active'] > 0:
            print(f"\n{Fore.RED}🚨 Active Alerts: {summary['total_active']}{Style.RESET_ALL}")
        
        print()
    
    def _cleanup(self) -> None:
        """Clean up resources."""
        logger.info("Cleaning up...")
        self.health_checker.close()
        logger.info("Monitor stopped.")
    
    def get_service_state(self, name: str) -> Optional[ServiceState]:
        """Get state for a specific service."""
        return self.service_states.get(name)


def create_monitor(
    services: List[ServiceConfig],
    check_interval_seconds: int = 10,
    metrics_retention_minutes: int = 60,
    alerting_config: Optional[AlertingConfig] = None,
) -> ServiceReliabilityMonitor:
    """Factory function to create a monitor instance."""
    return ServiceReliabilityMonitor(
        services=services,
        check_interval_seconds=check_interval_seconds,
        metrics_retention_minutes=metrics_retention_minutes,
        alerting_config=alerting_config,
    )


