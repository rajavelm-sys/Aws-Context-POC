"""Shared pytest configuration.

Unit tests must never reach real AWS. Four protections are applied here:

1. Application settings use obvious test values (set before the app is imported).
2. For every test that is not marked ``integration``, the AWS config / credential
   files are pointed at non-existent paths and the metadata service is disabled, so
   an accidental AWS call fails with "no credentials" instead of using the
   developer's real identity.
3. botocore's HTTP layer and ``urllib.request.urlopen`` raise if anything tries to actually send a
   request. (Stubbed responses are returned before sending, so they are unaffected.)
4. The per-process service singletons (and their caches) are cleared between tests.
"""

from __future__ import annotations

import os
import tempfile

# Must be set before "app.main" is imported (it builds the app at import time).
_TEST_ENV = {
    "AWS_REGION": "us-east-1",
    "S3_BUCKET_NAME": "test-finance-bucket",
    "S3_PREFIX": "test-prefix/",
    "BEDROCK_KNOWLEDGE_BASE_ID": "KBTEST0001",
    "BEDROCK_DATA_SOURCE_ID": "DSTEST0001",
    "AWS_CONTEXT_AGENT_CONTEXT_ID": "ac-test-context",
    "AWS_CONTEXT_CONNECTION_NAME": "test-connection",
    "FRONTEND_ORIGIN": "http://localhost:5173",
    "PREVIEW_URL_EXPIRY_SECONDS": "300",
    # Never the real database file: the comparison feature stores conversations here.
    "COMPARISON_DB_PATH": os.path.join(tempfile.mkdtemp(prefix="fdi-test-"), "comparison.db"),
    "OPERATIONS_DB_PATH": os.path.join(tempfile.mkdtemp(prefix="fdi-test-"), "operations.db"),
}
os.environ.update(_TEST_ENV)

import urllib.request  # noqa: E402

import pytest  # noqa: E402
from botocore.httpsession import URLLib3Session  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import dependencies  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.helpers import local_test_client  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_from_real_aws(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path):
    if request.node.get_closest_marker("integration"):
        yield
        return

    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "no-aws-config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "no-aws-credentials"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)

    def blocked_send(*_args, **_kwargs):
        raise AssertionError("A unit test tried to send a real AWS request. Stub the call instead.")

    def blocked_urlopen(*_args, **_kwargs):
        raise AssertionError("A unit test tried to make a real HTTP request. Inject a fake instead.")

    monkeypatch.setattr(URLLib3Session, "send", blocked_send)
    monkeypatch.setattr(urllib.request, "urlopen", blocked_urlopen)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", blocked_urlopen)  # build_opener() paths too
    yield


@pytest.fixture(autouse=True)
def _inspect_pdfs_in_process(monkeypatch: pytest.MonkeyPatch):
    """Check upload PDFs in this process. Starting a process per test would be slow; the tests of the isolated
    runner itself (tests/test_pdf_validation.py) switch back to the real one."""
    from app.utils import pdf_inspector, validators

    monkeypatch.setattr(validators, "_run_inspection", pdf_inspector.inspect)


@pytest.fixture(autouse=True)
def _reset_service_singletons():
    """Services are cached per process; clear them so one test's cache never reaches another."""
    yield
    for name in dir(dependencies):
        value = getattr(dependencies, name)
        if name.startswith("_") and hasattr(value, "cache_clear"):
            value.cache_clear()


@pytest.fixture()
def client() -> TestClient:
    return local_test_client(create_app())
