from pathlib import Path

import pytest
from dotenv import dotenv_values

from app.config import BACKEND_DIR, Settings, build_settings
from app.utils.exceptions import ConfigurationError

REQUIRED = [
    "S3_BUCKET_NAME",
    "BEDROCK_KNOWLEDGE_BASE_ID",
    "BEDROCK_DATA_SOURCE_ID",
    "AWS_CONTEXT_AGENT_CONTEXT_ID",
    "AWS_CONTEXT_CONNECTION_NAME",
]


def make(**overrides) -> Settings:
    values = dict(
        s3_bucket_name="bucket-name",
        bedrock_knowledge_base_id="KB",
        bedrock_data_source_id="DS",
        aws_context_agent_context_id="ac-1",
        aws_context_connection_name="conn",
    )
    values.update(overrides)
    return Settings(**values)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("", ""), ("docs", "docs/"), ("/docs/sub", "docs/sub/"), ("docs/", "docs/"), ("  docs  ", "docs/")],
)
def test_s3_prefix_is_normalised(raw, expected):
    assert make(s3_prefix=raw).s3_prefix == expected


def test_cors_origins_cover_localhost_and_loopback():
    assert make(frontend_origin="http://localhost:5173").cors_origins == [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]
    assert make(frontend_origin="http://127.0.0.1:5173/").cors_origins == [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]


def test_cors_origin_for_other_hosts_is_kept_exactly():
    assert make(frontend_origin="https://app.example.com/").cors_origins == ["https://app.example.com"]


@pytest.mark.parametrize("seconds", [0, 59, 901])
def test_preview_expiry_must_stay_short(seconds):
    with pytest.raises(ValueError):
        make(preview_url_expiry_seconds=seconds)


def test_settings_are_immutable():
    with pytest.raises(ValueError):
        make().s3_bucket_name = "other"  # type: ignore[misc]


def test_missing_required_variables_are_listed_by_their_env_names(monkeypatch):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ConfigurationError) as info:
        build_settings(env_file=None)
    message = str(info.value)
    for name in REQUIRED:
        assert name in message
    assert ".env.example" in message


def test_invalid_preview_expiry_in_the_environment_is_reported(monkeypatch):
    monkeypatch.setenv("PREVIEW_URL_EXPIRY_SECONDS", "5")
    with pytest.raises(ConfigurationError) as info:
        build_settings(env_file=None)
    assert "PREVIEW_URL_EXPIRY_SECONDS" in str(info.value)


def test_an_explicit_mapping_is_used_instead_of_the_process_environment(monkeypatch):
    """Integration tests read backend/.env this way, unaffected by variables set for the unit tests."""
    monkeypatch.setenv("S3_BUCKET_NAME", "from-the-process")
    settings = build_settings(
        environ={
            "S3_BUCKET_NAME": "from-the-mapping", "BEDROCK_KNOWLEDGE_BASE_ID": "KB", "BEDROCK_DATA_SOURCE_ID": "DS",
            "AWS_CONTEXT_AGENT_CONTEXT_ID": "ac-1", "AWS_CONTEXT_CONNECTION_NAME": "conn", "S3_PREFIX": "p",
        }
    )
    assert settings.s3_bucket_name == "from-the-mapping" and settings.s3_prefix == "p/"
    with pytest.raises(ConfigurationError):
        build_settings(environ={})  # an empty mapping means missing configuration


def test_env_file_values_are_used_when_the_environment_is_empty(monkeypatch, tmp_path: Path):
    for name in REQUIRED + ["S3_PREFIX"]:
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "S3_BUCKET_NAME=from-file-bucket",
                "S3_PREFIX=a/b",
                "BEDROCK_KNOWLEDGE_BASE_ID=KBFILE",
                "BEDROCK_DATA_SOURCE_ID=DSFILE",
                "AWS_CONTEXT_AGENT_CONTEXT_ID=ac-file",
                "AWS_CONTEXT_CONNECTION_NAME=conn-file",
            ]
        ),
        encoding="utf-8",
    )
    settings = build_settings(env_file=env_file)
    assert settings.s3_bucket_name == "from-file-bucket"
    assert settings.s3_prefix == "a/b/"
    # build_settings() loads the file into os.environ; undo it so other tests are unaffected.
    for name in REQUIRED + ["S3_PREFIX"]:
        monkeypatch.delenv(name, raising=False)


def test_env_example_matches_the_existing_aws_resources_and_is_valid(monkeypatch):
    """backend/.env.example must hold exactly the resource IDs given in the project brief."""
    example = dotenv_values(BACKEND_DIR / ".env.example")
    assert example == {
        "AWS_REGION": "us-east-1",
        "S3_BUCKET_NAME": "finance-document-agent-poc-106611079163",
        "S3_PREFIX": "finance-document-agent-poc/",
        "BEDROCK_KNOWLEDGE_BASE_ID": "SW7YW3JPGC",
        "BEDROCK_DATA_SOURCE_ID": "JUP9M9R26N",
        "AWS_CONTEXT_AGENT_CONTEXT_ID": "ac-REPLACE_WITH_THE_32_HEX_DIGITS_OF_YOUR_AGENT_CONTEXT_ID",  # a placeholder: the real id lives only in .env
        "AWS_CONTEXT_CONNECTION_NAME": "finance-document-connection",
        "FRONTEND_ORIGIN": "http://localhost:5173",
    }
    for key, value in example.items():
        monkeypatch.setenv(key, value)
    settings = build_settings(env_file=None)
    assert settings.s3_prefix == "finance-document-agent-poc/"
    assert settings.aws_region == "us-east-1"


def test_env_example_has_no_credential_variables_and_env_is_git_ignored():
    example_text = (BACKEND_DIR / ".env.example").read_text(encoding="utf-8").upper()
    for forbidden in ("ACCESS_KEY", "SECRET", "SESSION_TOKEN", "AKIA"):
        assert forbidden not in example_text
    assert ".env" in (BACKEND_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in (BACKEND_DIR.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
