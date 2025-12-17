#!/usr/bin/env python3
"""
Service Reliability Monitoring Tool
====================================

A lightweight implementation of SRE monitoring principles:
- Service Level Indicators (SLIs)
- Service Level Objectives (SLOs)
- Error Budgets and Burn Rates
- Multi-window Alerting

Usage:
    python main.py                    # Run with config.yaml
    python main.py --demo             # Run with demo services
    python main.py --explain          # Show SRE concepts
    python main.py --config my.yaml   # Use custom config

Author: SRE Learning Project
"""

import argparse
import sys
import logging
from pathlib import Path

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from src.config_loader import (
    load_config,
    parse_services,
    parse_alerting_config,
    get_global_settings,
)
from src.monitor import create_monitor
from src.models import ServiceConfig, SLOConfig

logger = logging.getLogger(__name__)


def create_demo_services() -> list:
    """
    Create demo services for testing.
    
    Uses httpbin.org which provides various HTTP endpoints for testing.
    """
    return [
        # Healthy service - should always respond
        ServiceConfig(
            name="Healthy API",
            url="https://httpbin.org/get",
            timeout_seconds=5,
            slo=SLOConfig(
                availability_target=0.99,
                latency_p99_ms=1000,
                error_rate_target=0.01,
                window_minutes=5,
            ),
        ),
        
        # Slow service - tests latency SLOs
        ServiceConfig(
            name="Slow Service",
            url="https://httpbin.org/delay/2",
            timeout_seconds=5,
            slo=SLOConfig(
                availability_target=0.95,
                latency_p99_ms=3000,
                error_rate_target=0.05,
                window_minutes=5,
            ),
        ),
        
        # Failing service - demonstrates alerts
        ServiceConfig(
            name="Failing Service",
            url="https://httpbin.org/status/500",
            timeout_seconds=3,
            slo=SLOConfig(
                availability_target=0.99,
                latency_p99_ms=500,
                error_rate_target=0.01,
                window_minutes=5,
            ),
        ),
    ]


def print_banner():
    """Print welcome banner."""
    banner = """
╔════════════════════════════════════════════════════════════╗
║     SERVICE RELIABILITY MONITORING TOOL                    ║
║     ─────────────────────────────────────                  ║
║     An SRE Principles Demonstration                        ║
╠════════════════════════════════════════════════════════════╣
║  Concepts Implemented:                                     ║
║  • SLIs (Service Level Indicators)                         ║
║  • SLOs (Service Level Objectives)                         ║
║  • Error Budgets                                           ║
║  • Burn Rate-based Alerting                                ║
║  • Multi-window Alert Validation                           ║
╠════════════════════════════════════════════════════════════╣
║  Press Ctrl+C to stop                                      ║
╚════════════════════════════════════════════════════════════╝
"""
    print(banner)


def print_concepts():
    """Print explanation of SRE concepts."""
    explanation = """
┌──────────────────────────────────────────────────────────────┐
│                    SRE CONCEPTS EXPLAINED                    │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│  📊 SERVICE LEVEL INDICATOR (SLI)                            │
│     A metric that measures service behavior.                 │
│     Examples: availability, latency, error rate              │
│                                                              │
│     Formula: availability = successful_requests / total      │
│                                                              │
│  🎯 SERVICE LEVEL OBJECTIVE (SLO)                            │
│     A target value for an SLI over a time period.            │
│     Example: "99.9% availability over 30 days"               │
│                                                              │
│  💰 ERROR BUDGET                                             │
│     The allowable unreliability: (1 - SLO target)            │
│     Example: 99.9% SLO → 0.1% error budget                   │
│              = ~43 minutes downtime per month                │
│                                                              │
│  🔥 BURN RATE                                                │
│     How fast error budget is being consumed.                 │
│     Formula: burn_rate = actual_errors / allowed_errors      │
│                                                              │
│     Interpretation:                                          │
│     • 1.0× = sustainable (budget lasts full period)          │
│     • 2.0× = twice as fast (budget lasts half as long)       │
│     • 14.4× = critical! (30-day budget gone in ~2 days)      │
│                                                              │
│  🚨 MULTI-WINDOW ALERTING                                    │
│     Check burn rate over short AND long windows.             │
│     Alert only when BOTH exceed threshold.                   │
│     This filters out brief spikes, reducing alert fatigue.   │
│                                                              │
│  WHY THIS MATTERS                                            │
│  ─────────────────                                           │
│  Traditional: "Alert if error_rate > 1%"                     │
│  → Alerts on every brief spike → ALERT FATIGUE               │
│                                                              │
│  SRE approach: "Alert if burn_rate > 14× sustained"          │
│  → Only alerts on issues that threaten SLO compliance        │
│  → Fewer, more meaningful alerts                             │
│                                                              │
└──────────────────────────────────────────────────────────────┘
"""
    print(explanation)


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Service Reliability Monitoring Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                    Run with default config.yaml
  python main.py --demo             Run with demo services
  python main.py --explain          Show SRE concepts explanation
  python main.py --config my.yaml   Run with custom config file
        """
    )
    
    parser.add_argument(
        '--config', '-c',
        type=str,
        default='config.yaml',
        help='Path to configuration file (default: config.yaml)'
    )
    
    parser.add_argument(
        '--demo', '-d',
        action='store_true',
        help='Run with demo services (uses httpbin.org)'
    )
    
    parser.add_argument(
        '--interval', '-i',
        type=int,
        default=10,
        help='Check interval in seconds (default: 10)'
    )
    
    parser.add_argument(
        '--explain', '-e',
        action='store_true',
        help='Print SRE concepts and exit'
    )
    
    parser.add_argument(
        '--verbose', '-v',
        action='store_true',
        help='Enable verbose logging'
    )
    
    args = parser.parse_args()
    
    # Set logging level
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Print banner
    print_banner()
    
    # Explain mode
    if args.explain:
        print_concepts()
        return 0
    
    # Load configuration
    try:
        if args.demo:
            logger.info("Running in DEMO mode")
            services = create_demo_services()
            check_interval = args.interval
            alerting_config = None
        else:
            logger.info(f"Loading config from {args.config}")
            config = load_config(args.config)
            services = parse_services(config)
            alerting_config = parse_alerting_config(config)
            settings = get_global_settings(config)
            check_interval = settings.get('check_interval_seconds', args.interval)
        
        if not services:
            logger.error("No services configured!")
            return 1
        
        # Print concepts
        print_concepts()
        
        # Create and start monitor
        monitor = create_monitor(
            services=services,
            check_interval_seconds=check_interval,
            metrics_retention_minutes=60,
            alerting_config=alerting_config,
        )
        
        logger.info("Starting monitor...")
        monitor.start()
        
    except FileNotFoundError as e:
        logger.error(f"Configuration error: {e}")
        logger.info("Use --demo flag to run with demo services")
        return 1
    except KeyboardInterrupt:
        logger.info("Interrupted")
        return 0
    except Exception as e:
        logger.exception(f"Fatal error: {e}")
        return 1
    
    return 0


if __name__ == "__main__":
    sys.exit(main())


