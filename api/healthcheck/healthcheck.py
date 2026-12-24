"""Uptime check of the API (template.yaml, HealthCheckFunction), run every 5 minutes by EventBridge.

It calls GET /health/db through API Gateway, the way a user's request arrives, and publishes the
metric HealthCheckSucceeded (1 or 0) that the alarm ApiDownAlarm watches. A run that cannot publish
leaves no data point, which the alarm also counts as down, so a broken checker is not silence.

Standard library and boto3 only (both in the Lambda runtime): nothing to package.
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Any

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Below the function's own timeout (template.yaml, 30 s), with room for a cold start of the API,
# which opens its first database connection here.
REQUEST_TIMEOUT_S = 20
METRIC_NAME = "HealthCheckSucceeded"
# The longest body worth reading: the API answers {"status": "ok"}.
MAX_BODY = 1024


def check(url: str, timeout: float = REQUEST_TIMEOUT_S) -> tuple[bool, str]:
    """(healthy, what happened). Healthy is a 200 whose body is exactly {"status": "ok"}."""
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1:"):
        return False, f"refusing to call {url!r}: not https"
    request = urllib.request.Request(url, headers={"user-agent": "crm-healthcheck"})  # noqa: S310 (checked above)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (checked above)
            status = response.status
            body = response.read(MAX_BODY)
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} after {_ms(started)} ms"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, f"no answer after {_ms(started)} ms: {e}"
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if status != 200 or payload != {"status": "ok"}:
        return False, f"HTTP {status} with an unexpected body after {_ms(started)} ms"
    return True, f"ok in {_ms(started)} ms"


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def handler(event: dict[str, Any], context: Any, cloudwatch: Any = None) -> dict[str, Any]:
    url = os.environ["HEALTH_URL"]
    healthy, detail = check(url)
    if healthy:
        logger.info("health check %s: %s", url, detail)
    else:
        logger.error("health check %s FAILED: %s", url, detail)
    # A failure to publish raises: the run fails and leaves no data point (the alarm treats it as down).
    (cloudwatch or boto3.client("cloudwatch")).put_metric_data(
        Namespace=os.environ["METRIC_NAMESPACE"],
        MetricData=[
            {
                "MetricName": METRIC_NAME,
                "Dimensions": [{"Name": "Stack", "Value": os.environ["METRIC_STACK"]}],
                "Value": 1 if healthy else 0,
                "Unit": "Count",
            }
        ],
    )
    return {"healthy": healthy, "detail": detail}
