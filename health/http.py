"""Bounded retries for requests that are safe to repeat."""

import math
import time
from email.utils import parsedate_to_datetime

import httpx


class RequestFailed(RuntimeError):
    pass


def request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    timeout: float,
    retry_count: int = 0,
    retry_delay: float = 5,
    sleep=time.sleep,
    now=time.time,
    save_retry_at=None,
    **kwargs,
) -> httpx.Response:
    retries = retry_count if method.upper() in ("GET", "HEAD") else 0
    delay = retry_delay
    for attempt in range(retries + 1):
        try:
            response = client.request(
                method, url, timeout=timeout, follow_redirects=False, **kwargs
            )
        except httpx.RequestError:
            if attempt == retries:
                raise RequestFailed("HTTP request failed") from None
            wait = delay
        else:
            received_at = now()
            server_delay = retry_after(response, received_at)
            if server_delay and save_retry_at:
                # Shutdown can interrupt even a short in-process backoff.
                save_retry_at(received_at + server_delay)
            status = response.status_code
            if (
                attempt == retries
                or (status != 429 and not 500 <= status <= 599)
                or server_delay > timeout
            ):
                return response
            wait = max(delay, server_delay)
        sleep(wait)
        delay *= 2
    raise AssertionError("Negative retry count")


def retry_after(response: httpx.Response, now: float) -> float:
    """Return the server's requested delay in seconds for a transient error."""
    status = response.status_code
    if status != 429 and not 500 <= status <= 599:
        return 0
    value = response.headers.get("Retry-After", "0")
    try:
        delay = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            delay = date.timestamp() - now if date.tzinfo is not None else 0
        except (ValueError, OverflowError, OSError):
            return 0
    return delay if math.isfinite(delay) and delay > 0 else 0
