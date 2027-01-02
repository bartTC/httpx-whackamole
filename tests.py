# Copyright (c) 2025 Martin Mahner
"""Tests for HTTPX error policies, handler state, and callbacks."""

from http import HTTPStatus
from unittest.mock import Mock

import httpx
import pytest
from pytest_httpx import HTTPXMock

from whackamole import ErrorContext, ErrorPolicy, HttpxWhackamole


def make_response(status: int) -> httpx.Response:
    """Build a response that can raise a real HTTPX status error."""
    return httpx.Response(status, request=httpx.Request("GET", "https://example.com"))


def test_error_policy_default() -> None:
    """The default policy has no exceptions."""
    assert ErrorPolicy.default() == ErrorPolicy(
        raise_for_status="all", suppress_for_status=()
    )


@pytest.mark.parametrize("status", [302, 401, 403, 404, 429, 500])
def test_default_propagates_status_errors(status: int) -> None:
    """The default handler propagates the original response."""
    response = make_response(status)
    with pytest.raises(httpx.HTTPStatusError) as raised, HttpxWhackamole() as handler:
        response.raise_for_status()

    assert raised.value.response is response
    assert not handler.error_occurred


@pytest.mark.parametrize(
    "error_type", [httpx.ReadTimeout, httpx.ConnectTimeout, httpx.WriteTimeout]
)
def test_default_propagates_network_errors(
    error_type: type[httpx.TimeoutException],
) -> None:
    """Network failures retain their identity."""
    error = error_type("Timeout")
    with pytest.raises(error_type) as raised, HttpxWhackamole() as handler:
        raise error

    assert raised.value is error
    assert not handler.error_occurred


def test_non_http_errors_bypass_policy_and_callbacks() -> None:
    """Even a suppress-all policy leaves unrelated exceptions alone."""
    on_error = Mock()
    on_success = Mock()
    policy = ErrorPolicy(raise_for_status=())
    error = ValueError("Malformed data")
    with (
        pytest.raises(ValueError, match="Malformed data") as raised,
        HttpxWhackamole(policy, on_error=on_error, on_success=on_success) as handler,
    ):
        raise error

    assert raised.value is error
    assert not handler.error_occurred
    on_error.assert_not_called()
    on_success.assert_not_called()


@pytest.mark.parametrize("status", [404, 403, 503])
def test_raise_all_except_matches_integer_statuses(status: int) -> None:
    """
    Verify that an ``HTTPStatus`` can be compared directly to an integer in HTTPX.

    Callers often configure the policy with named members such as
    ``HTTPStatus.NOT_FOUND``, while HTTPX reports the integer 404. Exercise
    the comparison through the handler so a mismatch would let an expected
    error escape the block.
    """
    policy = ErrorPolicy.raise_all_except(
        HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN, HTTPStatus.SERVICE_UNAVAILABLE
    )
    with HttpxWhackamole(policy) as handler:
        make_response(status).raise_for_status()

    assert handler.error_occurred


@pytest.mark.parametrize("codes", [(404,), (404, 403, 503)])
def test_raise_all_except_propagates_other_statuses(codes: tuple[int, ...]) -> None:
    """A 500 propagates unless it is explicitly suppressed."""
    policy = ErrorPolicy.raise_all_except(*codes)
    with (
        pytest.raises(httpx.HTTPStatusError) as raised,
        HttpxWhackamole(policy) as handler,
    ):
        make_response(500).raise_for_status()

    assert raised.value.response.status_code == 500
    assert not handler.error_occurred


def test_raise_all_except_propagates_network_errors() -> None:
    """A timeout must never be treated as a missing resource."""
    policy = ErrorPolicy.raise_all_except(HTTPStatus.NOT_FOUND)
    error = httpx.ConnectTimeout("Timeout")
    with (
        pytest.raises(httpx.ConnectTimeout) as raised,
        HttpxWhackamole(policy) as handler,
    ):
        raise error

    assert raised.value is error
    assert not handler.error_occurred


def test_status_policy_requires_raise_for_status() -> None:
    """Returning a response alone leaves the block successful."""
    on_error = Mock()
    on_success = Mock()
    with HttpxWhackamole(
        ErrorPolicy.raise_all_except(404), on_error=on_error, on_success=on_success
    ) as handler:
        response = make_response(404)

    assert response.status_code == 404
    assert not handler.error_occurred
    on_success.assert_called_once_with()
    on_error.assert_not_called()


@pytest.mark.parametrize("status", [401, 429])
def test_explicit_policy_raises_listed_statuses(
    httpx_mock: HTTPXMock, status: int
) -> None:
    """A real client reports both authentication and rate-limit failures."""
    httpx_mock.add_response(status_code=status)
    policy = ErrorPolicy(
        raise_for_status=(HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
    )

    with (
        pytest.raises(httpx.HTTPStatusError) as raised,
        HttpxWhackamole(policy) as handler,
    ):
        httpx.get("https://example.com/data").raise_for_status()

    assert raised.value.response.status_code == status
    assert not handler.error_occurred


@pytest.mark.parametrize("status", [404, 500])
@pytest.mark.parametrize(
    "codes",
    [
        (HTTPStatus.UNAUTHORIZED,),
        (HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS),
    ],
)
def test_batch_records_failed_and_successful_requests(
    httpx_mock: HTTPXMock, status: int, codes: tuple[int, ...]
) -> None:
    """Suppressed errors resume after the block and preserve the next result."""
    httpx_mock.add_response(status_code=status)
    httpx_mock.add_response(json={"id": 2})
    policy = ErrorPolicy(raise_for_status=codes)
    results = []
    with httpx.Client() as client:
        for index in (1, 2):
            with HttpxWhackamole(policy) as handler:
                response = client.get(f"https://example.com/{index}")
                response.raise_for_status()
            results.append(None if handler.error_occurred else response.json())

    assert results == [None, {"id": 2}]


def test_reused_handler_resets_after_suppressed_error() -> None:
    """An earlier suppression cannot mark a later request as failed."""
    handler = HttpxWhackamole(ErrorPolicy.raise_all_except(404))
    with handler:
        make_response(404).raise_for_status()
    assert handler.error_occurred

    with handler:
        assert not handler.error_occurred
        make_response(200).raise_for_status()
    assert not handler.error_occurred


def test_suppressed_status_callback_receives_original_request_and_response() -> None:
    """Exactly one error callback gets the context for the failed request."""
    errors: list[ErrorContext] = []
    on_success = Mock()
    response = make_response(404)
    with HttpxWhackamole(
        ErrorPolicy(raise_for_status=()), on_error=errors.append, on_success=on_success
    ) as handler:
        response.raise_for_status()

    (ctx,) = errors
    assert isinstance(ctx.exception, httpx.HTTPStatusError)
    assert ctx.was_suppressed
    assert ctx.status_code == 404
    assert ctx.request is response.request
    assert ctx.response is response
    assert handler.error_occurred
    on_success.assert_not_called()


def test_propagated_status_callback_receives_original_exception() -> None:
    """Reporting the error preserves the exception seen by the caller."""
    errors: list[ErrorContext] = []
    response = make_response(500)
    with (
        pytest.raises(httpx.HTTPStatusError) as raised,
        HttpxWhackamole(on_error=errors.append),
    ):
        response.raise_for_status()

    assert errors == [
        ErrorContext(
            raised.value,
            was_suppressed=False,
            request=response.request,
            response=response,
        )
    ]
    assert errors[0].status_code == 500


def test_explicit_policy_suppresses_timeout_with_request() -> None:
    """A nonempty status list still suppresses transport errors."""
    errors: list[ErrorContext] = []
    request = httpx.Request("GET", "https://example.com")
    error = httpx.ReadTimeout("Timeout", request=request)
    with HttpxWhackamole(
        ErrorPolicy(raise_for_status=(401,)), on_error=errors.append
    ) as handler:
        raise error

    assert handler.error_occurred
    assert errors == [ErrorContext(error, was_suppressed=True, request=request)]
    assert errors[0].status_code is None


@pytest.mark.parametrize("error_type", [httpx.HTTPError, httpx.ReadTimeout])
def test_callback_preserves_error_without_request(
    error_type: type[httpx.HTTPError],
) -> None:
    """Missing request metadata must not mask a propagated HTTP error."""
    errors: list[ErrorContext] = []
    error = error_type("No request")
    with pytest.raises(error_type) as raised, HttpxWhackamole(on_error=errors.append):
        raise error

    assert raised.value is error
    assert errors == [ErrorContext(error, was_suppressed=False)]


def test_callback_reports_suppressed_timeout_without_request() -> None:
    """The policy still applies if the timeout has no associated request."""
    errors: list[ErrorContext] = []
    error = httpx.ConnectTimeout("Timeout")
    with HttpxWhackamole(
        ErrorPolicy(raise_for_status=()), on_error=errors.append
    ) as handler:
        raise error

    assert handler.error_occurred
    assert errors == [ErrorContext(error, was_suppressed=True)]


def test_success_callback_runs_only_on_success() -> None:
    """A successful block signals success exactly once."""
    on_success = Mock()
    on_error = Mock()
    with HttpxWhackamole(on_success=on_success, on_error=on_error) as handler:
        make_response(200).raise_for_status()

    assert not handler.error_occurred
    on_success.assert_called_once_with()
    on_error.assert_not_called()


def test_callbacks_via_subclassing() -> None:
    """Subclass methods receive the correct outcome for each block."""
    events: list[int | str | None] = []

    class CustomWhackamole(HttpxWhackamole):
        def on_error(self, ctx: ErrorContext) -> None:
            events.append(ctx.status_code)

        def on_success(self) -> None:
            events.append("success")

    with CustomWhackamole(ErrorPolicy.raise_all_except(404)):
        make_response(404).raise_for_status()
    with CustomWhackamole():
        make_response(200).raise_for_status()

    assert events == [404, "success"]


@pytest.mark.parametrize("truthy", [True, False], ids=["truthy", "falsy"])
def test_instance_callbacks_override_class_callbacks(truthy: bool) -> None:
    """Explicit callbacks take precedence over both subclass methods."""

    class Callback(Mock):
        def __bool__(self) -> bool:
            return truthy

    on_error = Callback()
    on_success = Callback()

    class CustomWhackamole(HttpxWhackamole):
        def on_error(self, ctx: ErrorContext) -> None:
            pytest.fail(f"Subclass error callback ran for {ctx.exception}")

        def on_success(self) -> None:
            pytest.fail("Subclass success callback ran")

    handler = CustomWhackamole(
        ErrorPolicy.raise_all_except(404), on_error=on_error, on_success=on_success
    )
    with handler:
        make_response(404).raise_for_status()
    with handler:
        make_response(200).raise_for_status()

    on_error.assert_called_once()
    on_success.assert_called_once_with()


def test_callback_failure_propagates_even_when_http_error_is_suppressed() -> None:
    """A callback failure cannot be mistaken for missing request metadata."""
    error = httpx.ReadTimeout("Timeout")
    on_error = Mock(side_effect=RuntimeError("Reporting failed"))
    with (
        pytest.raises(RuntimeError, match="Reporting failed") as raised,
        HttpxWhackamole(ErrorPolicy(raise_for_status=()), on_error=on_error),
    ):
        raise error

    assert raised.value.__context__ is error
