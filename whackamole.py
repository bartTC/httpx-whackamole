# Copyright (c) 2025 Martin Mahner
"""
Policy-based error handling for httpx HTTP operations.

This module provides a clean way to handle HTTP errors in batch processing scenarios
where some failures are acceptable and should be retried later, while others require
immediate attention.
"""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from types import TracebackType
from typing import Literal, Self

import httpx

__version__ = "1.2.0"
__all__ = ["ErrorContext", "ErrorPolicy", "HttpxWhackamole"]


@dataclass(frozen=True)
class ErrorPolicy:
    """
    Error handling policy for httpx HTTP operations.

    Defines which HTTP errors should be raised or suppressed during HTTP
    operations. Choose the mode based on what should happen when the server
    returns a status code you didn't anticipate.

    In inverted mode (the default), ``raise_for_status="all"`` raises all
    errors except the codes listed in ``suppress_for_status``. Network errors
    always propagate because they have no status code to match.

    In explicit mode, ``raise_for_status`` is a tuple of codes to raise.
    All other HTTPX errors are suppressed, including timeouts and connection
    failures. An empty tuple suppresses every HTTPX error. In this mode,
    ``suppress_for_status`` has no effect.

    Both modes accept integer status codes and ``http.HTTPStatus`` members.

    >>> from http import HTTPStatus
    >>> # Default: Raise all errors (safe by default)
    >>> policy = ErrorPolicy.default()
    >>> policy.raise_for_status
    'all'

    >>> # Suppress only 404, raise everything else
    >>> policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
    >>> policy == ErrorPolicy(suppress_for_status=(404,))
    True

    >>> # Raise only auth and rate-limit errors, retry other failures later
    >>> policy = ErrorPolicy(
    ...     raise_for_status=(HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
    ... )

    """

    raise_for_status: tuple[int, ...] | Literal["all"] = "all"
    suppress_for_status: tuple[int, ...] = ()

    @classmethod
    def default(cls) -> Self:
        """
        Return the default error handling policy that raises all errors.

        This is the safest default behavior. All HTTP and network errors will
        propagate unless explicitly suppressed. In a batch job, silently
        skipping a failed request can make an incomplete run look successful.

        Use ``ErrorPolicy.raise_all_except(...)`` when you know which failures
        you can handle gracefully. Use ``ErrorPolicy(raise_for_status=(401, 429))``
        when only a few errors need immediate attention and the caller can
        retry everything else later.
        """
        return cls(raise_for_status="all")

    @classmethod
    def raise_all_except(cls, *codes: int) -> Self:
        """
        Raise all errors except the specified HTTP status codes.

        Use this for verification scenarios where you want to distinguish
        between a missing resource and a failed lookup. A 404 can tell you
        that a file is missing. A timeout or a 500 leaves that question open
        and should reach the caller so it can retry the lookup.

        >>> from http import HTTPStatus
        >>> policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
        >>> request = httpx.Request("HEAD", "https://example.com/file")
        >>> with HttpxWhackamole(policy=policy) as handler:
        ...     httpx.Response(404, request=request).raise_for_status()
        >>> file_exists = not handler.error_occurred
        >>> file_exists
        False

        Pass several codes to suppress more than one expected failure.
        Calling this method without any codes has the same effect as
        ``ErrorPolicy.default()``.
        """
        return cls(raise_for_status="all", suppress_for_status=codes)


@dataclass(frozen=True)
class ErrorContext:
    """
    Context information passed to error callbacks.

    Provides details about the error that occurred and how it was handled.

    Attributes:
        exception: The exception that was caught
        was_suppressed: True if error was suppressed, False if it will be raised
        request: The associated HTTP request, if available
        response: The HTTP response object (only available for HTTPStatusError)

    """

    exception: BaseException
    was_suppressed: bool
    request: httpx.Request | None = None
    response: httpx.Response | None = None

    @property
    def status_code(self) -> int | None:
        """
        Get the HTTP status code if available.

        Returns:
            The HTTP status code, or None if not an HTTP status error

        """
        return self.response.status_code if self.response is not None else None


class HttpxWhackamole:
    """
    Context manager for policy-based httpx error handling.

    Selectively suppresses or raises HTTP errors based on the provided policy.
    By default, all errors propagate unless explicitly configured otherwise.

    Call ``response.raise_for_status()`` inside the block to apply the policy
    to HTTP status codes. HTTPX can also raise a network error during the
    request itself, before you have a response.

    >>> # Default: Raise all errors (safe by default)
    >>> request = httpx.Request("GET", "https://example.com/data")
    >>> response = httpx.Response(200, request=request, json={"id": 42})
    >>> with HttpxWhackamole() as handler:
    ...     _ = response.raise_for_status()
    ...     data = response.json()
    >>> data
    {'id': 42}
    >>> handler.error_occurred
    False

    When the policy suppresses an exception, execution resumes after the
    ``with`` block. Check ``handler.error_occurred`` there so the batch can
    record the failed item and continue with the next one.

    >>> # Suppress only 404 errors
    >>> from http import HTTPStatus
    >>> policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
    >>> response = httpx.Response(404, request=request)
    >>> with HttpxWhackamole(policy=policy) as handler:
    ...     response.raise_for_status()
    >>> if handler.error_occurred:
    ...     print("Resource not found, continuing...")
    Resource not found, continuing...

    Use ``on_error`` to report failures even when the policy suppresses them.
    For example, a Sentry integration can capture the original exception.
    Here a mock stands in for the SDK so the example runs offline.

    >>> from unittest.mock import Mock
    >>> sentry_sdk = Mock()
    >>> def send_to_sentry(ctx: ErrorContext):
    ...     sentry_sdk.capture_exception(ctx.exception)
    >>> with HttpxWhackamole(policy=policy, on_error=send_to_sentry):
    ...     response.raise_for_status()
    >>> error = sentry_sdk.capture_exception.call_args.args[0]
    >>> error.response is response
    True

    For a reusable configuration, define ``on_error`` and ``on_success`` on a
    subclass. A callback passed to the constructor takes precedence over the
    corresponding method for that instance.

    >>> class SentryWhackamole(HttpxWhackamole):
    ...     def on_error(self, ctx: ErrorContext):
    ...         sentry_sdk.capture_exception(ctx.exception)
    ...     def on_success(self):
    ...         sentry_sdk.add_breadcrumb(category="http", message="Request succeeded")
    >>> sentry_sdk.reset_mock()
    >>> with SentryWhackamole(policy=policy):
    ...     response.raise_for_status()
    >>> sentry_sdk.capture_exception.assert_called_once()
    >>> sentry_sdk.add_breadcrumb.assert_not_called()

    """

    error_occurred: bool
    policy: ErrorPolicy

    def __init__(
        self,
        policy: ErrorPolicy | None = None,
        on_error: Callable[[ErrorContext], None] | None = None,
        on_success: Callable[[], None] | None = None,
    ) -> None:
        """
        Initialize the error handler with an error policy and optional callbacks.

        Args:
            policy: Error handling policy (default: ErrorPolicy.default())
            on_error: Optional callback invoked when an error occurs. Receives ErrorContext.
                      Overrides class-level on_error if provided.
            on_success: Optional callback invoked when no error occurs.
                        Overrides class-level on_success if provided.

        Note:
            This class is designed to be subclassed for custom default policies and callbacks.
            Define on_error/on_success as methods in your subclass, or pass them to __init__.
            Instance parameters take precedence over class-level definitions.

        """
        self.error_occurred = False
        self.policy = policy if policy is not None else ErrorPolicy.default()

        self._on_error = (
            on_error if on_error is not None else getattr(self, "on_error", None)
        )
        self._on_success = (
            on_success if on_success is not None else getattr(self, "on_success", None)
        )

    def __enter__(self) -> Self:
        """
        Enter the context manager and reset the suppression flag.

        A handler can be reused across successive requests in a batch.
        Each block starts with a clean slate so a suppressed error from the
        previous request cannot make a successful request look like a failure.
        """
        self.error_occurred = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool:
        """
        Exit the context manager, handling exceptions based on the policy.

        A successful block invokes ``on_success``. An HTTPX error invokes
        ``on_error`` before the exception is suppressed or passed back to the
        caller. Inside the callback, use ``ctx.was_suppressed`` to see the
        policy decision. The handler updates ``error_occurred`` afterwards.

        Unrelated exceptions bypass both callbacks. Exceptions raised by a
        callback propagate to the caller, even if the policy would have
        suppressed the original HTTP error.
        """
        if exc_val is None:
            if self._on_success is not None:
                self._on_success()
            return False

        if not isinstance(exc_val, httpx.HTTPError):
            return False

        should_suppress = self._should_suppress(exc_val)
        if self._on_error is not None:
            self._on_error(self._error_context(exc_val, should_suppress))

        self.error_occurred = should_suppress
        return should_suppress

    def _should_suppress(self, error: httpx.HTTPError) -> bool:
        """
        Determine whether the policy allows the caller to skip this failure.

        A timeout has no HTTP status code. In inverted mode it cannot match
        any of the exceptions to the default rule, so it propagates. In
        explicit mode only listed status codes propagate, so the same timeout
        is suppressed.
        """
        raise_for = self.policy.raise_for_status
        if not isinstance(error, httpx.HTTPStatusError):
            return raise_for != "all"

        status = error.response.status_code
        if raise_for == "all":
            return status in self.policy.suppress_for_status
        return status not in raise_for

    @staticmethod
    def _error_context(error: httpx.HTTPError, was_suppressed: bool) -> ErrorContext:
        """
        Collect the available HTTP metadata for the error callback.

        A status error carries the response that triggered it. A transport
        error may occur before HTTPX attaches a request. In that case the
        callback still receives the original exception and policy decision,
        with ``request`` and ``response`` both set to ``None``.
        """
        request = None
        # HTTPX raises RuntimeError when the exception has no attached request.
        with suppress(RuntimeError):
            request = error.request

        response = error.response if isinstance(error, httpx.HTTPStatusError) else None
        return ErrorContext(
            exception=error,
            was_suppressed=was_suppressed,
            request=request,
            response=response,
        )
