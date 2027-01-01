# [![httpx-whackamole](https://raw.githubusercontent.com/bartTC/httpx-whackamole/main/.github/header.svg)](https://barttc.github.io/httpx-whackamole/ "Play the game")

A policy-based error handling pattern for httpx HTTP operations. The "whackamole" pattern lets you selectively suppress or raise HTTP errors based on configurable policies - like the whack-a-mole game where you decide which errors to "whack" (suppress) and which to let through.

## Background

This module was built for a common use case: processing tens of thousands of API requests where some failures are inevitable and acceptable. When you're making 50,000 HTTP calls, network timeouts, temporary 503s, and rate limits aren't bugs—they're statistical certainties.

The key insight is distinguishing between errors that need immediate attention (authentication failures, invalid API keys) and transient issues that will resolve themselves (network hiccups, temporary server overload). The whackamole pattern lets you explicitly declare this distinction, turning 40 lines of error handling into 6 lines of clear intent.

Best of all, it's safe by default - all errors are raised unless you explicitly choose to suppress them. No accidental error swallowing.

### When to Use This Pattern

✅ **Good for:**

- API clients with varying error tolerance
- Batch processing where some failures are acceptable
- Verification operations (checking if resources exist)
- Services that need resilience to transient failures
- Retry logic implementation
- Multi-service orchestration where partial failures are OK

❌ **Not ideal for:**

- Critical operations where all errors must be handled explicitly
- Debugging scenarios where you need full error details
- Simple scripts with straightforward error handling
- When you need different handling for the same error in different contexts

## Installation

Requires Python 3.11 or newer. CI tests Python 3.11 through 3.15.

```bash
# Using uv
uv add httpx-whackamole

# Or with pip
pip install httpx-whackamole
```

## Quick Start

Call `response.raise_for_status()` inside the `with` block. If the policy suppresses an exception, execution resumes **after** the block. Check `handler.error_occurred` there.

```python
from http import HTTPStatus
import httpx
from whackamole import HttpxWhackamole, ErrorPolicy

# Default policy: Raise all errors (safe by default)
with HttpxWhackamole() as handler:
    response = httpx.get("https://api.example.com/data")
    response.raise_for_status()
    # All errors will be raised unless you specify a policy

# To suppress specific errors, use a custom policy
policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
with HttpxWhackamole(policy=policy) as handler:
    response = httpx.get("https://api.example.com/data")
    response.raise_for_status()
    # Only 404 errors will be suppressed

if handler.error_occurred:
    print("Request failed with a 404")
```

## Usage Patterns

### Example: Batch Processing

```python
# Processing 50,000 files from an API
def sync_remote_files(file_ids: list[str]) -> dict[str, bool]:
    """Sync thousands of files, gracefully handling transient failures."""
    # Only fail on auth issues - everything else can be retried next run
    policy = ErrorPolicy(raise_for_status=(HTTPStatus.UNAUTHORIZED,))
    results = {}

    for file_id in file_ids:  # e.g., 50,000 files
        with HttpxWhackamole(policy=policy) as handler:
            response = httpx.get(f"https://api.example.com/files/{file_id}")
            response.raise_for_status()
            process_file(response.json())

        results[file_id] = not handler.error_occurred

    return results
```

### Comparison: Vanilla httpx vs HttpxWhackamole

#### Vanilla httpx

```python
import httpx
from http import HTTPStatus


def fetch_data(url: str):
    """Fetch data, raising only auth and rate-limit errors."""
    try:
        response = httpx.get(url, timeout=30.0)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as e:
        # Only raise critical errors, suppress everything else
        if e.response.status_code == HTTPStatus.UNAUTHORIZED:
            raise  # Auth failure - must be fixed immediately
        elif e.response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            raise  # Rate limit - needs backoff logic
        else:
            # All other status codes (404, 500, etc.) - suppress
            return None
    except httpx.RequestError:
        # Network errors, timeouts, protocol errors - all transient, suppress
        return None
```

#### With HttpxWhackamole

```python
import httpx
from http import HTTPStatus
from whackamole import HttpxWhackamole, ErrorPolicy

# Central policy. Raise only critical errors.
policy = ErrorPolicy(
    raise_for_status=(HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
)


def fetch_data(url: str):
    """Fetch data, raising only auth and rate-limit errors."""
    with HttpxWhackamole(policy=policy):
        response = httpx.get(url, timeout=30.0)
        response.raise_for_status()
        return response.json()
    return None
```

### API Overview

```python
from whackamole import HttpxWhackamole, ErrorPolicy, ErrorContext
from http import HTTPStatus
import httpx

policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
with HttpxWhackamole(policy=policy) as handler:
    response = httpx.get(url)
    response.raise_for_status()

if handler.error_occurred:
    print("Resource not found")

# Policies accept integers and HTTPStatus members.
ErrorPolicy.default()  # Propagate every error
ErrorPolicy.raise_all_except(404, 503)  # Suppress only these codes
ErrorPolicy(raise_for_status=(401, 429))  # Also suppress network errors


# Optional: Add callbacks for error tracking (e.g., Sentry)
def on_error(ctx: ErrorContext):
    sentry_sdk.capture_exception(ctx.exception)


with HttpxWhackamole(policy=policy, on_error=on_error):
    response = httpx.get(url)
    response.raise_for_status()


# Or use subclassing for reusable configurations
class SentryWhackamole(HttpxWhackamole):
    def on_error(self, ctx: ErrorContext):
        sentry_sdk.capture_exception(ctx.exception)
```

### 1. Default Policy (Safe by Default)

By default, all errors are raised to ensure no errors are accidentally suppressed:

```python
with HttpxWhackamole() as handler:
    response = httpx.get(url)
    response.raise_for_status()
    # All HTTP and network errors will be raised
```

To suppress non-critical errors and only raise critical ones:

```python
# Only raise critical errors (401, 429)
policy = ErrorPolicy(
    raise_for_status=(HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
)
with HttpxWhackamole(policy=policy) as handler:
    response = httpx.get(url)
    response.raise_for_status()
    # 500, 503, network errors, etc. are suppressed
```

### 2. Verification Pattern

Distinguish between permanent failures (404) and transient issues:

```python
# Raise everything EXCEPT 404
policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)

with HttpxWhackamole(policy=policy) as handler:
    response = httpx.get(url)
    response.raise_for_status()

if handler.error_occurred:
    # File doesn't exist (404) - expected case
    print("File not found")
# Any other error (500, network) propagates up
```

### 3. Custom Policy

Define exactly which errors to raise:

```python
# Only raise specific critical errors
policy = ErrorPolicy(
    raise_for_status=(
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.SERVICE_UNAVAILABLE,
    )
)

with HttpxWhackamole(policy=policy) as handler:
    response = httpx.post(url, json=data)
    response.raise_for_status()
```

### 4. Inverted Mode (Multiple Suppressions)

Suppress multiple expected errors:

```python
# Suppress 404, 403, and 503
policy = ErrorPolicy.raise_all_except(
    HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN, HTTPStatus.SERVICE_UNAVAILABLE
)

with HttpxWhackamole(policy=policy) as handler:
    response = httpx.get(url)
    response.raise_for_status()
```

## Real-World Examples

### API Client with Retry Logic

```python
import asyncio


async def fetch_with_retry(url: str, max_retries: int = 3):
    """Fetch data with automatic retry for transient errors."""
    # Only raise critical errors, suppress transient ones for retry
    policy = ErrorPolicy(
        raise_for_status=(HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
    )

    async with httpx.AsyncClient() as client:
        for attempt in range(max_retries):
            with HttpxWhackamole(policy=policy):
                response = await client.get(url)
                response.raise_for_status()
                return response.json()

            # Transient error occurred, wait before retry
            if attempt < max_retries - 1:
                await asyncio.sleep(2**attempt)

    return None  # All retries exhausted
```

### File Verification

```python
def verify_remote_file_exists(url: str) -> bool:
    """Check if a remote file exists without failing on 404."""
    policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)

    with HttpxWhackamole(policy=policy) as handler:
        response = httpx.head(url)
        response.raise_for_status()
    return not handler.error_occurred
```

### Batch Processing

```python
from typing import Any


def process_urls(urls: list[str]) -> dict[str, Any]:
    """Process multiple URLs, continuing on non-critical errors."""
    # Suppress all errors except authentication issues
    policy = ErrorPolicy(raise_for_status=(HTTPStatus.UNAUTHORIZED,))
    results = {}

    for url in urls:
        with HttpxWhackamole(policy=policy) as handler:
            response = httpx.get(url)
            response.raise_for_status()
        results[url] = None if handler.error_occurred else response.json()

    return results
```

## Custom Error Handling with Callbacks

Execute custom code on errors or successful requests using callbacks. This is particularly useful for integrating error tracking services like Sentry, logging metrics, or adding custom observability.

### Sentry Integration Example

**Approach 1: Using Subclassing (Recommended)**

```python
import sentry_sdk
from whackamole import HttpxWhackamole, ErrorContext, ErrorPolicy


class SentryWhackamole(HttpxWhackamole):
    """Handler that automatically sends errors to Sentry."""

    def on_error(self, ctx: ErrorContext):
        """Send errors to Sentry with appropriate severity."""
        level = "warning" if ctx.was_suppressed else "error"
        sentry_sdk.capture_exception(ctx.exception, level=level)

    def on_success(self):
        """Track successful requests (optional)."""
        sentry_sdk.add_breadcrumb(category="http", message="Request succeeded")


# Use it just like HttpxWhackamole
policy = ErrorPolicy(raise_for_status=(HTTPStatus.UNAUTHORIZED,))
with SentryWhackamole(policy=policy) as handler:
    response = httpx.get(url)
    response.raise_for_status()
```

**Approach 2: Using Callback Functions**

```python
def send_to_sentry(ctx: ErrorContext):
    """Send error to Sentry with appropriate severity level."""
    if ctx.was_suppressed:
        # Non-critical error - log as warning
        sentry_sdk.capture_exception(ctx.exception, level="warning")
    else:
        # Critical error - log as error
        sentry_sdk.capture_exception(ctx.exception, level="error")


policy = ErrorPolicy(raise_for_status=(HTTPStatus.UNAUTHORIZED,))
with HttpxWhackamole(policy=policy, on_error=send_to_sentry) as handler:
    response = httpx.get(url)
    response.raise_for_status()
```

### ErrorContext Reference

The `ErrorContext` object passed to `on_error` callbacks provides:

```python
@dataclass
class ErrorContext:
    exception: BaseException  # The caught exception
    was_suppressed: bool  # True if suppressed, False if will be raised
    request: httpx.Request | None  # The HTTP request (when available)
    response: httpx.Response | None  # The HTTP response (HTTPStatusError only)

    @property
    def status_code(self) -> int | None:
        """HTTP status code if available."""
```

### When Callbacks Are Invoked

- **`on_error`**: Called for ALL HTTP errors (both suppressed and raised)
  - `ctx.was_suppressed=True`: Error was suppressed (non-critical)
  - `ctx.was_suppressed=False`: Error will be raised (critical)
- **`on_success`**: Called when no error occurred
- **Not called**: For non-HTTP exceptions (e.g., `ValueError`)

### Error Types Handled

- **HTTPStatusError**: Non-2xx responses passed to `raise_for_status()`, including redirects
- **Network errors**: Timeouts, connection failures
- **Non-HTTP errors**: Propagated unchanged (e.g., ValueError)

## Development

Run the checks locally with [uv](https://docs.astral.sh/uv/).

```bash
uv run --python 3.15 pytest --cov=whackamole --cov-branch --cov-report=term-missing
./runtests.sh -q  # Run on every supported Python version
uv run ruff check .
uv run ruff format --check .
uv run mypy whackamole.py tests.py
```

See the [Changelog](CHANGELOG.md) for a full list of changes.
