"""
Configuration Loader Module
===========================

This module loads service configurations from YAML files.

We use YAML because:
- Human-readable and easy to edit
- Supports comments for documentation
- Common in infrastructure tooling (K8s, Prometheus, etc.)
"""

import yaml
from pathlib import Path
from typing import List
import logging

from .models import ServiceConfig, SLOConfig, BurnRateWindow
from .alerter import AlertingConfig

logger = logging.getLogger(__name__)


def load_config(config_path: str = "config.yaml") -> dict:
    """
    Load configuration from a YAML file.
    
    Args:
        config_path: Path to the configuration file
        
    Returns:
        Parsed configuration dictionary
        
    Raises:
        FileNotFoundError: If config file doesn't exist
        yaml.YAMLError: If config file is invalid YAML
    """
    path = Path(config_path)
    
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    
    with open(path, 'r') as f:
        config = yaml.safe_load(f)
    
    logger.info(f"Loaded configuration from {config_path}")
    return config


def parse_services(config: dict) -> List[ServiceConfig]:
    """
    Parse service configurations from config dictionary.
    
    Args:
        config: Configuration dictionary from YAML
        
    Returns:
        List of ServiceConfig objects
    """
    services = []
    
    for svc in config.get('services', []):
        slo_config = SLOConfig(
            availability_target=svc['slo']['availability_target'],
            latency_p99_ms=svc['slo']['latency_p99_ms'],
            error_rate_target=svc['slo']['error_rate_target'],
            window_minutes=svc['slo']['window_minutes'],
        )
        
        service = ServiceConfig(
            name=svc['name'],
            url=svc['url'],
            timeout_seconds=svc.get('timeout_seconds', 5.0),
            slo=slo_config,
        )
        
        services.append(service)
        logger.debug(f"Parsed service: {service.name}")
    
    return services


def parse_alerting_config(config: dict) -> AlertingConfig:
    """
    Parse alerting configuration from config dictionary.
    
    Args:
        config: Configuration dictionary from YAML
        
    Returns:
        AlertingConfig object
    """
    alerting = config.get('alerting', {})
    thresholds = alerting.get('burn_rate_thresholds', {})
    
    # Parse window configurations
    windows = []
    for w in alerting.get('windows', []):
        windows.append(BurnRateWindow(
            name=w['name'],
            short_window_minutes=w['short_window_minutes'],
            long_window_minutes=w['long_window_minutes'],
            burn_rate_threshold=w['burn_rate_threshold'],
        ))
    
    # Use defaults if not configured
    if not windows:
        windows = AlertingConfig().windows
    
    return AlertingConfig(
        critical_burn_rate=thresholds.get('critical', 14.4),
        warning_burn_rate=thresholds.get('warning', 6.0),
        windows=windows,
    )


def get_global_settings(config: dict) -> dict:
    """
    Extract global settings from configuration.
    
    Args:
        config: Configuration dictionary
        
    Returns:
        Dictionary with global settings
    """
    global_cfg = config.get('global', {})
    
    return {
        'check_interval_seconds': global_cfg.get('check_interval_seconds', 10),
        'metrics_retention_minutes': global_cfg.get('metrics_retention_minutes', 60),
    }


