"""
Health Checker Module
=====================

This module performs health checks against service endpoints.

=============================================================================
WHAT IS A HEALTH CHECK?
=============================================================================

A health check (or "probe") is a request sent to a service to determine if
it's functioning correctly. The simplest form is an HTTP GET request that
expects a successful response.

WHAT WE MEASURE:
────────────────
1. SUCCESS/FAILURE: Did we get a valid response?
2. LATENCY: How long did the request take?
3. STATUS CODE: What HTTP status was returned?

These measurements become the raw data for SLI calculation.

=============================================================================
DESIGN PRINCIPLES
=============================================================================

1. FAIL SAFE
   Health checks should never crash the monitoring system.
   All errors are caught and converted to structured results.

2. NON-DESTRUCTIVE
   We use GET requests only (no side effects on the service).
   Health checks should be safe to run frequently.

3. INDEPENDENT
   Each check is independent - no shared state between checks.
   One service's failure doesn't affect checking others.

4. OBSERVABLE
   All check results are logged for debugging.
   We track different failure modes separately.
"""

import requests
from datetime import datetime
from typing import Optional
import logging

from .models import HealthCheckResult, HealthStatus, ServiceConfig

logger = logging.getLogger(__name__)


class HealthChecker:
    """
    Performs HTTP health checks against service endpoints.
    
    This is the "probe" component of the monitoring system. It sends
    requests and records results without making judgments about whether
    the results are good or bad. That evaluation happens later in the
    SLI calculator.
    
    ┌─────────────────────────────────────────────────────────────────────┐
    │ HEALTH CHECK FLOW                                                   │
    ├─────────────────────────────────────────────────────────────────────┤
    │                                                                     │
    │   ┌─────────┐    HTTP GET     ┌─────────┐                           │
    │   │ Monitor │ ──────────────► │ Service │                           │
    │   └─────────┘                 └─────────┘                           │
    │        │                           │                                │
    │        │  Record:                  │  Response:                     │
    │        │  - Timestamp              │  - Status Code                 │
    │        │  - Latency                │  - Body (ignored)              │
    │        │  - Success/Failure        │                                │
    │        ▼                           │                                │
    │   ┌─────────────────┐              │                                │
    │   │ HealthCheckResult│◄────────────┘                                │
    │   └─────────────────┘                                               │
    └─────────────────────────────────────────────────────────────────────┘
    """
    
    def __init__(self):
        """
        Initialize the health checker with a requests session.
        
        We use a Session for connection pooling - more efficient when
        making repeated requests to the same hosts.
        """
        self.session = requests.Session()
        
        # Identify ourselves in request headers
        self.session.headers.update({
            'User-Agent': 'SRE-Monitor/1.0 (Health Check)',
            'Accept': '*/*',
        })
    
    def check(self, service: ServiceConfig) -> HealthCheckResult:
        """
        Perform a single health check against a service.
        
        This method:
        1. Sends an HTTP GET request to the service URL
        2. Measures the response time
        3. Determines success/failure based on status code
        4. Returns a structured result object
        
        Args:
            service: Configuration for the service to check
            
        Returns:
            HealthCheckResult containing all probe data
            
        Note:
            This method NEVER raises exceptions. All errors are captured
            in the result object. This is crucial for monitoring stability.
            
            Why? If an exception escaped, it could:
            - Crash the monitoring loop
            - Prevent other services from being checked
            - Create a monitoring gap during incidents (worst time!)
        """
        timestamp = datetime.now()
        
        try:
            # ─────────────────────────────────────────────────────────────
            # PERFORM THE HTTP REQUEST
            # ─────────────────────────────────────────────────────────────
            start_time = datetime.now()
            
            response = self.session.get(
                service.url,
                timeout=service.timeout_seconds,
                allow_redirects=False,  # Treat redirects as failures
            )
            
            end_time = datetime.now()
            latency_ms = (end_time - start_time).total_seconds() * 1000
            
            # ─────────────────────────────────────────────────────────────
            # DETERMINE SUCCESS OR FAILURE
            # ─────────────────────────────────────────────────────────────
            # Convention: 2xx status codes = healthy
            # Everything else (3xx, 4xx, 5xx) = unhealthy
            #
            # Why no redirects? A health endpoint that redirects is
            # usually misconfigured. Better to catch this early.
            
            if 200 <= response.status_code < 300:
                return HealthCheckResult(
                    timestamp=timestamp,
                    status=HealthStatus.HEALTHY,
                    latency_ms=latency_ms,
                    status_code=response.status_code,
                    error_message=None,
                )
            else:
                return HealthCheckResult(
                    timestamp=timestamp,
                    status=HealthStatus.UNHEALTHY,
                    latency_ms=latency_ms,
                    status_code=response.status_code,
                    error_message=f"HTTP {response.status_code}",
                )
        
        except requests.Timeout:
            # ─────────────────────────────────────────────────────────────
            # TIMEOUT: Service didn't respond in time
            # ─────────────────────────────────────────────────────────────
            # This is a specific type of failure that indicates latency
            # issues rather than the service being completely down.
            
            logger.warning(
                f"Timeout checking {service.name} "
                f"(>{service.timeout_seconds}s)"
            )
            
            return HealthCheckResult(
                timestamp=timestamp,
                status=HealthStatus.TIMEOUT,
                latency_ms=service.timeout_seconds * 1000,
                status_code=None,
                error_message=f"Timeout after {service.timeout_seconds}s",
            )
        
        except requests.ConnectionError as e:
            # ─────────────────────────────────────────────────────────────
            # CONNECTION ERROR: Can't reach the service at all
            # ─────────────────────────────────────────────────────────────
            # This could be:
            # - DNS resolution failure
            # - Network unreachable
            # - Connection refused (service not running)
            
            logger.warning(f"Connection error for {service.name}: {e}")
            
            return HealthCheckResult(
                timestamp=timestamp,
                status=HealthStatus.UNHEALTHY,
                latency_ms=None,
                status_code=None,
                error_message=f"Connection failed: {str(e)[:100]}",
            )
        
        except Exception as e:
            # ─────────────────────────────────────────────────────────────
            # UNEXPECTED ERROR: Something else went wrong
            # ─────────────────────────────────────────────────────────────
            # Catch-all to ensure monitoring never crashes.
            # Log the full error for debugging.
            
            logger.error(
                f"Unexpected error checking {service.name}: {e}",
                exc_info=True
            )
            
            return HealthCheckResult(
                timestamp=timestamp,
                status=HealthStatus.UNHEALTHY,
                latency_ms=None,
                status_code=None,
                error_message=f"Error: {str(e)[:100]}",
            )
    
    def close(self):
        """Clean up resources (close the HTTP session)."""
        self.session.close()


def create_health_checker() -> HealthChecker:
    """Factory function to create a HealthChecker instance."""
    return HealthChecker()


