"""
Metrics Store Module
====================

This module provides in-memory storage for health check results with
rolling time windows.

=============================================================================
WHY ROLLING WINDOWS?
=============================================================================

In SRE, we rarely care about "all time" metrics. Instead, we care about:
- How is the service performing RIGHT NOW?
- How has it performed over the last hour/day/week?

Rolling windows let us:
1. FOCUS ON RECENT DATA: More relevant for current alerting decisions
2. ALLOW RECOVERY: Past failures don't haunt the service forever
3. BOUND MEMORY: Old data is automatically removed

Example:
    With a 30-minute rolling window, a service that was down for 1 minute
    30 minutes ago no longer affects current SLI calculations.

=============================================================================
IMPLEMENTATION NOTES
=============================================================================

For simplicity, we use in-memory storage with periodic cleanup.

In production, you'd use a time-series database like:
- Prometheus
- InfluxDB
- TimescaleDB

But for learning and clarity, in-memory storage is perfect.
It makes the rolling window concept explicit and easy to understand.
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional
from collections import defaultdict
import threading
import logging

from .models import HealthCheckResult

logger = logging.getLogger(__name__)


class MetricsStore:
    """
    In-memory storage for health check metrics with rolling time windows.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ HOW ROLLING WINDOWS WORK                                            │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │ Time ─────────────────────────────────────────────────────────────► │
    │                                                                     │
    │ Checks: ● ● ● ● ● ● ● ● ● ● ● ● ● ● ● ● ● ● ● ●                     │
    │                                                                     │
    │         └─────── 30-minute window ──────┘                           │
    │                                         ▲                           │
    │                                         │                           │
    │                                        NOW                          │
    │                                                                     │
    │ As time passes:                                                     │
    │ - New checks are added at the right                                 │
    │ - Old checks "fall off" the left                                    │
    │ - Window always contains the most recent N minutes                  │
    │                                                                     │
    │ This is called a "rolling" or "sliding" window.                     │
    └─────────────────────────────────────────────────────────────────────┘
    
    THREAD SAFETY:
    This store uses a lock to ensure thread safety because:
    - Health checks might run in background threads
    - Multiple services might be checked concurrently
    - Reads and writes might happen simultaneously
    """
    
    def __init__(self, retention_minutes: int = 60):
        """
        Initialize the metrics store.
        
        Args:
            retention_minutes: How long to keep metrics before cleanup.
                              This should be at least as long as your
                              longest SLO window or alerting window.
        """
        self.retention_minutes = retention_minutes
        
        # Storage: service_name -> list of check results
        # Using defaultdict so we don't need to check if key exists
        self._metrics: Dict[str, List[HealthCheckResult]] = defaultdict(list)
        
        # Lock for thread-safe access
        self._lock = threading.RLock()
    
    def store(self, service_name: str, result: HealthCheckResult) -> None:
        """
        Store a health check result.
        
        Args:
            service_name: The service this result belongs to
            result: The health check result to store
            
        Note:
            Results are stored in chronological order.
            Old results are cleaned up lazily during store operations.
        """
        with self._lock:
            self._metrics[service_name].append(result)
            
            # Lazy cleanup: remove old metrics occasionally
            # More efficient than a separate cleanup thread
            self._cleanup_old_metrics(service_name)
    
    def get_metrics(
        self,
        service_name: str,
        window_minutes: Optional[int] = None
    ) -> List[HealthCheckResult]:
        """
        Get metrics for a service within a time window.
        
        Args:
            service_name: The service to get metrics for
            window_minutes: How far back to look (None = all retained)
            
        Returns:
            List of health check results within the window,
            sorted chronologically (oldest first)
            
        Example:
            # Get last 5 minutes of checks for API Gateway
            checks = store.get_metrics("API Gateway", window_minutes=5)
            
            # Get all retained metrics
            all_checks = store.get_metrics("API Gateway")
        """
        with self._lock:
            all_metrics = self._metrics.get(service_name, [])
            
            if window_minutes is None:
                return list(all_metrics)  # Return a copy
            
            # Calculate the cutoff time
            cutoff = datetime.now() - timedelta(minutes=window_minutes)
            
            # Filter to only metrics within the window
            return [m for m in all_metrics if m.timestamp >= cutoff]
    
    def get_metrics_between(
        self,
        service_name: str,
        start_time: datetime,
        end_time: datetime
    ) -> List[HealthCheckResult]:
        """
        Get metrics for a service between specific timestamps.
        
        Useful for calculating SLIs over specific time ranges,
        especially for multi-window burn rate calculations.
        
        Args:
            service_name: The service to get metrics for
            start_time: Start of the time range (inclusive)
            end_time: End of the time range (inclusive)
            
        Returns:
            List of health check results within the range
        """
        with self._lock:
            all_metrics = self._metrics.get(service_name, [])
            return [
                m for m in all_metrics
                if start_time <= m.timestamp <= end_time
            ]
    
    def get_latest(self, service_name: str) -> Optional[HealthCheckResult]:
        """
        Get the most recent health check result for a service.
        
        Args:
            service_name: The service to get the latest result for
            
        Returns:
            The most recent result, or None if no metrics exist
        """
        with self._lock:
            metrics = self._metrics.get(service_name, [])
            return metrics[-1] if metrics else None
    
    def get_check_count(
        self,
        service_name: str,
        window_minutes: Optional[int] = None
    ) -> int:
        """
        Get the number of checks stored for a service.
        
        Args:
            service_name: The service to count checks for
            window_minutes: Time window (None = all retained)
            
        Returns:
            Number of health checks in the window
        """
        return len(self.get_metrics(service_name, window_minutes))
    
    def _cleanup_old_metrics(self, service_name: str) -> None:
        """
        Remove metrics older than the retention period.
        
        Called automatically during store() operations.
        
        Why cleanup?
        - Prevent unbounded memory growth
        - Old metrics aren't useful for SLI calculations
        - Keeps query performance consistent
        """
        cutoff = datetime.now() - timedelta(minutes=self.retention_minutes)
        
        before_count = len(self._metrics[service_name])
        self._metrics[service_name] = [
            m for m in self._metrics[service_name]
            if m.timestamp >= cutoff
        ]
        after_count = len(self._metrics[service_name])
        
        removed = before_count - after_count
        if removed > 0:
            logger.debug(f"Cleaned up {removed} old metrics for {service_name}")
    
    def clear(self, service_name: Optional[str] = None) -> None:
        """
        Clear stored metrics.
        
        Args:
            service_name: Service to clear (None = clear all)
        """
        with self._lock:
            if service_name:
                self._metrics[service_name] = []
            else:
                self._metrics.clear()
    
    def get_all_service_names(self) -> List[str]:
        """Get names of all services with stored metrics."""
        with self._lock:
            return list(self._metrics.keys())
    
    def get_storage_stats(self) -> Dict:
        """
        Get statistics about stored metrics (for debugging).
        
        Returns:
            Dictionary with storage statistics
        """
        with self._lock:
            return {
                'total_services': len(self._metrics),
                'total_metrics': sum(len(m) for m in self._metrics.values()),
                'retention_minutes': self.retention_minutes,
                'per_service': {
                    name: len(metrics)
                    for name, metrics in self._metrics.items()
                }
            }


def create_metrics_store(retention_minutes: int = 60) -> MetricsStore:
    """Factory function to create a MetricsStore instance."""
    return MetricsStore(retention_minutes=retention_minutes)


