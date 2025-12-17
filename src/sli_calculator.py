"""
SLI Calculator Module
=====================

This module calculates Service Level Indicators (SLIs) from raw health
check data.

=============================================================================
WHAT ARE SLIs?
=============================================================================

Service Level Indicators are quantitative measurements of service behavior.
They are the "ground truth" of how your service is actually performing.

Common SLIs:
- AVAILABILITY: What percentage of requests succeeded?
- LATENCY: How long did requests take to complete?
- ERROR RATE: What percentage of requests failed?

=============================================================================
THE SLI CALCULATION PROCESS
=============================================================================

1. Collect raw events (health check results in our case)
2. Define what counts as "good" vs "bad" events
3. Aggregate events over a time window
4. Calculate the indicator value

For Availability SLI:
   - Good events: Health checks that returned HTTP 2xx
   - Bad events: Health checks that failed or returned non-2xx
   - Formula: availability = good_events / total_events

=============================================================================
WHY PERCENTILES FOR LATENCY?
=============================================================================

We use percentiles (p50, p99) instead of averages because averages lie!

Example - Three requests with latencies: 100ms, 100ms, 10000ms

   Average: (100 + 100 + 10000) / 3 = 3400ms
   → "Average latency is 3.4 seconds" (sounds bad)
   
   Median (p50): 100ms  
   → "Typical user sees 100ms" (most users are fine)
   
   p99: 10000ms
   → "1% of users wait 10+ seconds" (reveals the problem!)

The average hides that most users are fine BUT some have terrible experience.

COMMON PERCENTILES:
- p50 (median): What does the typical user see?
- p90: What do 10% of users experience as worse?
- p99: What do the worst 1% of users experience?
- p99.9: Extreme outliers (useful for critical services)
"""

from datetime import datetime
from typing import List, Optional
import numpy as np
import logging

from .models import HealthCheckResult, SLIMetrics, HealthStatus

logger = logging.getLogger(__name__)


class SLICalculator:
    """
    Calculates Service Level Indicators from health check results.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ SLI CALCULATION PIPELINE                                            │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │   Raw Health Checks                                                 │
    │   [✓] [✓] [✗] [✓] [✓] [✓] [✗] [✓] [✓] [✓]                           │
    │                     │                                               │
    │                     ▼                                               │
    │   ┌─────────────────────────────────┐                               │
    │   │      Aggregate over window      │                               │
    │   └─────────────────────────────────┘                               │
    │                     │                                               │
    │                     ▼                                               │
    │   ┌─────────────────────────────────┐                               │
    │   │ Availability = 8/10 = 80%       │                               │
    │   │ Error Rate = 2/10 = 20%         │                               │
    │   │ Latency p50 = 150ms             │                               │
    │   │ Latency p99 = 450ms             │                               │
    │   └─────────────────────────────────┘                               │
    │                     │                                               │
    │                     ▼                                               │
    │              SLIMetrics object                                      │
    └─────────────────────────────────────────────────────────────────────┘
    """
    
    def calculate(
        self,
        results: List[HealthCheckResult],
        window_start: Optional[datetime] = None,
        window_end: Optional[datetime] = None
    ) -> Optional[SLIMetrics]:
        """
        Calculate SLI metrics from a list of health check results.
        
        This is the main entry point. It calculates:
        1. Availability (success rate)
        2. Error rate (failure rate)
        3. Latency percentiles (p50, p99)
        
        Args:
            results: List of health check results to analyze
            window_start: Start of measurement window (auto-detected if None)
            window_end: End of measurement window (auto-detected if None)
            
        Returns:
            SLIMetrics with calculated values, or None if no data
        """
        if not results:
            logger.debug("No results provided for SLI calculation")
            return None
        
        # ─────────────────────────────────────────────────────────────────
        # DETERMINE TIME WINDOW
        # ─────────────────────────────────────────────────────────────────
        if window_start is None:
            window_start = min(r.timestamp for r in results)
        if window_end is None:
            window_end = max(r.timestamp for r in results)
        
        # ─────────────────────────────────────────────────────────────────
        # CALCULATE AVAILABILITY AND ERROR RATE
        # ─────────────────────────────────────────────────────────────────
        total_checks = len(results)
        successful_checks = sum(1 for r in results if r.is_successful)
        failed_checks = total_checks - successful_checks
        
        availability = successful_checks / total_checks
        error_rate = failed_checks / total_checks
        
        # ─────────────────────────────────────────────────────────────────
        # CALCULATE LATENCY PERCENTILES
        # ─────────────────────────────────────────────────────────────────
        # Only use latency from SUCCESSFUL checks.
        # Why? Failed requests don't have meaningful latency:
        # - Connection failures have no latency
        # - Timeouts have artificial latency (the timeout value)
        # - Error responses may have very fast latency (immediate 500)
        
        latencies = [
            r.latency_ms for r in results
            if r.latency_ms is not None and r.is_successful
        ]
        
        latency_p50 = None
        latency_p99 = None
        
        if latencies:
            latency_p50 = float(np.percentile(latencies, 50))
            latency_p99 = float(np.percentile(latencies, 99))
        
        return SLIMetrics(
            availability=availability,
            error_rate=error_rate,
            latency_p50_ms=latency_p50,
            latency_p99_ms=latency_p99,
            total_checks=total_checks,
            window_start=window_start,
            window_end=window_end,
        )
    
    def calculate_availability(self, results: List[HealthCheckResult]) -> float:
        """
        Calculate availability SLI.
        
        ┌─────────────────────────────────────────────────────────────────┐
        │ AVAILABILITY FORMULA                                            │
        ├─────────────────────────────────────────────────────────────────┤
        │                                                                 │
        │                    successful_checks                            │
        │   availability = ─────────────────────                          │
        │                      total_checks                               │
        │                                                                 │
        │ What counts as successful?                                      │
        │   ✓ HTTP 2xx response received                                  │
        │   ✓ Response received within timeout                            │
        │   ✓ No connection errors                                        │
        │                                                                 │
        │ What counts as failed?                                          │
        │   ✗ HTTP 4xx or 5xx response                                    │
        │   ✗ Connection timeout                                          │
        │   ✗ Connection refused / DNS failure                            │
        └─────────────────────────────────────────────────────────────────┘
        
        Args:
            results: List of health check results
            
        Returns:
            Availability as a float between 0.0 and 1.0
        """
        if not results:
            return 0.0
        
        successful = sum(1 for r in results if r.is_successful)
        return successful / len(results)
    
    def calculate_error_rate(self, results: List[HealthCheckResult]) -> float:
        """
        Calculate error rate SLI.
        
        Error rate is the complement of availability:
           error_rate = 1 - availability
           error_rate = failed_checks / total_checks
        
        We track both because:
        - SLOs often stated as availability ("99.9% available")
        - Error budgets calculated from error rate ("0.1% errors allowed")
        
        Args:
            results: List of health check results
            
        Returns:
            Error rate as a float between 0.0 and 1.0
        """
        if not results:
            return 1.0  # No data = assume the worst
        
        failed = sum(1 for r in results if not r.is_successful)
        return failed / len(results)
    
    def calculate_latency_percentile(
        self,
        results: List[HealthCheckResult],
        percentile: float
    ) -> Optional[float]:
        """
        Calculate a specific latency percentile.
        
        Args:
            results: List of health check results
            percentile: Which percentile to calculate (0-100)
            
        Returns:
            Latency in milliseconds, or None if no valid data
            
        Example:
            # Get 99th percentile latency
            p99 = calculator.calculate_latency_percentile(results, 99)
            
            # Get median latency
            median = calculator.calculate_latency_percentile(results, 50)
        """
        latencies = [
            r.latency_ms for r in results
            if r.latency_ms is not None and r.is_successful
        ]
        
        if not latencies:
            return None
        
        return float(np.percentile(latencies, percentile))
    
    def get_status_breakdown(
        self,
        results: List[HealthCheckResult]
    ) -> dict:
        """
        Break down results by status type.
        
        Useful for understanding the nature of failures:
        - Timeouts suggest latency/capacity issues
        - Connection errors suggest infrastructure problems
        - HTTP errors suggest application bugs
        
        Args:
            results: List of health check results
            
        Returns:
            Dictionary with counts and percentages by status
        """
        total = len(results)
        if total == 0:
            return {'total': 0}
        
        healthy = sum(1 for r in results if r.status == HealthStatus.HEALTHY)
        unhealthy = sum(1 for r in results if r.status == HealthStatus.UNHEALTHY)
        timeout = sum(1 for r in results if r.status == HealthStatus.TIMEOUT)
        
        return {
            'total': total,
            'healthy': healthy,
            'unhealthy': unhealthy,
            'timeout': timeout,
            'healthy_pct': healthy / total,
            'unhealthy_pct': unhealthy / total,
            'timeout_pct': timeout / total,
        }


def create_sli_calculator() -> SLICalculator:
    """Factory function to create an SLICalculator instance."""
    return SLICalculator()


