"""Operational features (no AWS): liveness, request ids, the access log, and the single-flight graph build."""
from __future__ import annotations

import logging
import threading
import time

import pytest

from app.dependencies import provide_graph_service
from app.logging_config import LOG_FORMAT
from app.main import create_app
from app.request_context import RequestIdFilter, choose_request_id, current_request_id
from app.schemas.graph import GraphResponse
from app.services.graph_service import GraphService
from app.utils.exceptions import AwsThrottled
from tests.helpers import local_test_client, make_settings


@pytest.fixture()
def client():
    return local_test_client(create_app(make_settings()), raise_server_exceptions=False)


# =========================================================================== #
# Liveness
# =========================================================================== #
def test_live_answers_without_touching_aws(client, monkeypatch):
    """A test that sends a real AWS request fails (conftest). Stopping the AWS clients altogether proves none is made."""
    import app.dependencies as deps

    monkeypatch.setattr(deps, "get_aws_clients", lambda: pytest.fail("the liveness endpoint created an AWS client"))
    response = client.get("/api/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive", "service": "finance-document-intelligence", "version": response.json()["version"]}
    assert response.headers["cache-control"] == "no-store"


def test_live_is_protected_like_every_other_route():
    app = create_app(make_settings())
    assert local_test_client(app).get("/api/live", headers={"Host": "evil.example"}).status_code == 403
    assert local_test_client(app).get("/api/live", headers={"Origin": "http://evil.example"}).status_code == 403


def test_live_is_published_and_health_is_unchanged(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert "get" in paths["/api/live"] and "get" in paths["/api/health"]


# =========================================================================== #
# Request ids
# =========================================================================== #
def test_every_response_gets_a_request_id(client):
    first = client.get("/api/live").headers["x-request-id"]
    second = client.get("/api/nope").headers["x-request-id"]
    assert len(first) == 32 and first != second


def test_a_safe_client_request_id_is_kept_and_an_unsafe_one_replaced(client):
    assert client.get("/api/live", headers={"X-Request-ID": "demo-request-0001"}).headers["x-request-id"] == "demo-request-0001"
    for bad in ("short", "has spaces in it", "x" * 65, "line\\nbreak-0001", "<script>alert(1)</script>", "../../etc/passwd"):
        returned = client.get("/api/live", headers={"X-Request-ID": bad}).headers["x-request-id"]
        assert returned != bad and len(returned) == 32, bad


@pytest.mark.parametrize("value,kept", [("abcdefgh", True), ("A.b_c-1234", True), ("x" * 64, True), ("abcdefg", False), ("x" * 65, False), ("a b c d e f", False), (None, False), ("", False)])
def test_choose_request_id(value, kept):
    chosen = choose_request_id(value)
    assert (chosen == value) is kept


def test_refused_requests_still_get_a_request_id_and_a_log_line(client, caplog):
    with caplog.at_level(logging.INFO, logger="finance_intelligence"):
        response = client.get("/api/live", headers={"Host": "evil.example"})
    assert response.status_code == 403 and len(response.headers["x-request-id"]) == 32
    assert any("status=403" in r.getMessage() and "path=/api/live" in r.getMessage() for r in caplog.records if r.name == "finance_intelligence.access")


def test_a_preflight_gets_a_request_id_too(client):
    response = client.options("/api/documents/upload", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"})
    assert response.status_code == 200 and "x-request-id" in response.headers


def test_the_request_id_is_in_the_log_lines_written_during_the_request(client, caplog):
    """The id travels with the request into the route (thread pool included) and back out."""
    app = create_app(make_settings())
    seen: list[str] = []

    class Spy:
        def get_graph(self, refresh=False):
            seen.append(current_request_id())
            logging.getLogger("finance_intelligence.graph").warning("inside the route")
            raise AwsThrottled("slow down")

    app.dependency_overrides[provide_graph_service] = lambda: Spy()
    with caplog.at_level(logging.INFO, logger="finance_intelligence"):
        response = local_test_client(app, raise_server_exceptions=False).get("/api/graph", headers={"X-Request-ID": "trace-me-0001"})
    assert response.status_code == 429 and seen == ["trace-me-0001"]
    record = next(r for r in caplog.records if r.getMessage() == "inside the route")
    assert RequestIdFilter().filter(record) and record.request_id == "trace-me-0001"
    assert current_request_id() == "-"  # reset after the request


# =========================================================================== #
# Access log
# =========================================================================== #
def test_one_access_line_per_api_request_with_method_path_status_and_duration(client, caplog):
    with caplog.at_level(logging.INFO, logger="finance_intelligence.access"):
        client.get("/api/live")
        client.get("/")  # not an /api path: not logged
    lines = [r.getMessage() for r in caplog.records if r.name == "finance_intelligence.access"]
    assert len(lines) == 1
    assert lines[0].startswith("request method=GET path=/api/live status=200 duration_ms=")


def test_the_access_log_has_no_query_string_and_no_headers(client, caplog):
    with caplog.at_level(logging.INFO, logger="finance_intelligence.access"):
        client.post(
            "/api/documents/upload?category=invoices&filename=SECRET-NAME.pdf",
            content=b"x",
            headers={"Content-Type": "text/plain", "Authorization": "Bearer SECRET-TOKEN", "Cookie": "s=SECRET-COOKIE"},
        )
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "path=/api/documents/upload status=415" in text
    for secret in ("SECRET-NAME", "SECRET-TOKEN", "SECRET-COOKIE", "filename=", "Bearer"):
        assert secret not in text


def test_the_log_format_names_the_request_id():
    assert "request_id=%(request_id)s" in LOG_FORMAT
    record = logging.LogRecord("finance_intelligence.x", logging.INFO, __file__, 1, "hello", None, None)
    assert RequestIdFilter().filter(record) is True and record.request_id == "-"
    assert "request_id=- hello" in logging.Formatter(LOG_FORMAT).format(record)


# =========================================================================== #
# Single-flight graph build
# =========================================================================== #
def _graph(complete: bool = True) -> GraphResponse:
    return GraphResponse(agent_context_id="ac-test", nodes=[], edges=[], node_type_counts={}, truncated=False, complete=complete, notes=[])


class SlowBuilds:
    """Replaces GraphService._build: counts builds and holds each one until released."""

    def __init__(self, complete: bool = True, fail_first: bool = False) -> None:
        self.calls = 0
        self.release = threading.Event()
        self.started = threading.Event()
        self.complete = complete
        self.fail_first = fail_first

    def __call__(self) -> GraphResponse:
        self.calls += 1
        self.started.set()
        assert self.release.wait(5), "a build was never released"
        if self.fail_first and self.calls == 1:
            raise AwsThrottled("throttled")
        return _graph(self.complete)


def _service(builds: SlowBuilds) -> GraphService:
    service = GraphService(context=None)  # type: ignore[arg-type]  # _build is replaced, so the context is never used
    service._build = builds  # type: ignore[method-assign]
    return service


def _run_together(service: GraphService, refresh_flags: list[bool], builds: SlowBuilds):
    results: list[object] = [None] * len(refresh_flags)

    def call(index: int, refresh: bool) -> None:
        try:
            results[index] = service.get_graph(refresh=refresh)
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            results[index] = exc

    threads = [threading.Thread(target=call, args=(i, flag)) for i, flag in enumerate(refresh_flags)]
    threads[0].start()
    assert builds.started.wait(5)
    for thread in threads[1:]:
        thread.start()
    time.sleep(0.2)  # every other request is now waiting for the running build
    builds.release.set()
    for thread in threads:
        thread.join(5)
    return results


def test_concurrent_cold_requests_share_one_build():
    builds = SlowBuilds()
    results = _run_together(_service(builds), [False] * 6, builds)
    assert builds.calls == 1
    assert all(isinstance(r, GraphResponse) for r in results)
    assert len({id(r) for r in results}) == 6  # each caller gets its own copy


def test_concurrent_refreshes_share_the_build_that_was_running():
    builds = SlowBuilds()
    results = _run_together(_service(builds), [True, True, False, True], builds)
    assert builds.calls == 1 and all(isinstance(r, GraphResponse) for r in results)


def test_a_refresh_after_a_build_finished_still_reads_aws_again():
    builds = SlowBuilds()
    builds.release.set()
    service = _service(builds)
    service.get_graph()
    service.get_graph()  # cached
    assert builds.calls == 1
    service.get_graph(refresh=True)
    assert builds.calls == 2


def test_a_failed_build_is_not_shared_the_next_request_builds_again():
    builds = SlowBuilds(fail_first=True)
    results = _run_together(_service(builds), [False, False], builds)
    assert isinstance(results[0], AwsThrottled)
    assert isinstance(results[1], GraphResponse)
    assert builds.calls == 2


def test_an_incomplete_graph_is_shared_with_waiters_but_never_cached():
    builds = SlowBuilds(complete=False)
    service = _service(builds)
    results = _run_together(service, [False, False, False], builds)
    assert builds.calls == 1 and all(r.complete is False for r in results)
    service.get_graph()  # not cached, so a later request builds again
    assert builds.calls == 2


def test_the_cache_still_answers_without_taking_the_lock_for_long():
    builds = SlowBuilds()
    builds.release.set()
    service = _service(builds)
    service.get_graph()
    assert service._build_lock.acquire(blocking=False)
    try:
        started = time.perf_counter()
        result = service.get_graph()  # cache hit: must not wait for the lock
        assert time.perf_counter() - started < 0.5 and result.complete
    finally:
        service._build_lock.release()
