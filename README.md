# Service Reliability Monitoring Tool

A lightweight implementation of Site Reliability Engineering (SRE) monitoring principles.

## Overview

This tool demonstrates how SRE teams reason about reliability trade-offs and incident detection using:

- **Service Level Indicators (SLIs)** - Quantitative measures of service behavior
- **Service Level Objectives (SLOs)** - Target values for SLIs over time periods  
- **Error Budgets** - The allowable amount of unreliability
- **Burn Rate Alerting** - Detecting sustained reliability degradation

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    Service Reliability Monitor                   │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐       │
│  │   Health     │───▶│   Metrics    │───▶│     SLI      │       │
│  │   Checker    │    │    Store     │    │  Calculator  │       │
│  └──────────────┘    └──────────────┘    └──────────────┘       │
│                                                 │                │
│                                                 ▼                │
│                                          ┌──────────────┐        │
│                                          │     SLO      │        │
│                                          │  Evaluator   │        │
│                                          └──────────────┘        │
│                                                 │                │
│                                                 ▼                │
│                     ┌──────────────┐    ┌──────────────┐        │
│                     │ Error Budget │───▶│    Alert     │        │
│                     │  Calculator  │    │   Manager    │        │
│                     └──────────────┘    └──────────────┘        │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run with demo services
python main.py --demo

# Run with configuration file
python main.py --config config.yaml

# Show SRE concepts explanation
python main.py --explain
```

## Key Concepts

### Service Level Indicator (SLI)

A quantitative measure of service behavior.

```
availability = successful_checks / total_checks
error_rate = failed_checks / total_checks
latency_p99 = 99th percentile response time
```

### Service Level Objective (SLO)

A target value for an SLI over a time period.

Example: "99.9% availability over 30 days"

### Error Budget

The allowable unreliability while still meeting SLO.

```
error_budget = 1 - SLO_target
Example: 99.9% SLO → 0.1% error budget → ~43 min/month downtime allowed
```

### Burn Rate

How fast error budget is being consumed.

```
burn_rate = actual_error_rate / allowed_error_rate

Interpretation:
- 1.0× = sustainable
- 14.4× = 30-day budget exhausted in ~2 days (critical!)
```

### Multi-Window Alerting

Alert only when burn rate is high over BOTH short AND long windows.
This filters out brief spikes and reduces alert fatigue.

## Project Structure

```
├── main.py                 # CLI entry point
├── config.yaml             # Service configuration
├── requirements.txt        # Dependencies
└── src/
    ├── models.py           # Data structures
    ├── health_checker.py   # HTTP probes
    ├── metrics_store.py    # Rolling window storage
    ├── sli_calculator.py   # SLI computation
    ├── slo_evaluator.py    # SLO compliance
    ├── error_budget.py     # Budget & burn rate
    ├── alerter.py          # Multi-window alerting
    ├── config_loader.py    # YAML parsing
    └── monitor.py          # Main orchestrator
```

## Configuration

Edit `config.yaml` to define services and their SLOs:

```yaml
services:
  - name: "My API"
    url: "https://api.example.com/health"
    timeout_seconds: 5
    slo:
      availability_target: 0.999     # 99.9%
      latency_p99_ms: 500
      error_rate_target: 0.001
      window_minutes: 30

alerting:
  burn_rate_thresholds:
    critical: 14.4    # ~2 days to exhaust budget
    warning: 6.0      # ~5 days to exhaust budget
```

## Why Burn Rate Alerting?

**Traditional Alerting:**
```
if error_rate > 0.1%:
    alert()
```
Problem: Brief spikes trigger alerts → Alert fatigue

**SRE Approach:**
```
if burn_rate > 14.4× for 5min AND 60min:
    alert()
```
Benefit: Only alerts on sustained issues that threaten SLO

## Learning Outcomes

By exploring this project, you will understand:

1. How SLIs and SLOs influence alerting decisions
2. How burn rate alerting reduces alert fatigue
3. Why multi-window checking reduces false positives
4. SRE principles of reliability, simplicity, and safety

## Further Reading

- [Google SRE Book](https://sre.google/sre-book/service-level-objectives/)
- [Alerting on SLOs](https://sre.google/workbook/alerting-on-slos/)


