import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT, Settings


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """Tests must not depend on the developer's environment or .env file."""
    for name in [*Settings.model_fields, "langfuse_host"]:
        monkeypatch.delenv(name.upper(), raising=False)


def make_settings() -> Settings:
    return Settings(_env_file=None)


def test_loads_without_api_keys():
    settings = make_settings()

    assert settings.anthropic_api_key.get_secret_value() == ""
    assert settings.confidence_threshold == 0.80


@pytest.mark.parametrize(
    "host, used",
    [("localhost", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"), ("db", "db")],
)
def test_local_db_hosts_allowed(monkeypatch, host, used):
    monkeypatch.setenv("SANDBOX_DB_HOST", host)

    assert make_settings().sandbox_db_host == used


@pytest.mark.parametrize(
    "host",
    ["prod-db.example.test", "10.0.0.5", "0.0.0.0", "localhost.example.test", "localhost,evil"],
)
def test_other_db_hosts_rejected(monkeypatch, host):
    monkeypatch.setenv("SANDBOX_DB_HOST", host)

    with pytest.raises(ValidationError, match="SANDBOX_DB_HOST"):
        make_settings()


@pytest.mark.parametrize("variable", ["SANDBOX_DB_NAME", "SANDBOX_DB_USER"])
@pytest.mark.parametrize(
    "value", ["host=prod.example.test dbname=x", "postgresql://prod.example.test/x"]
)
def test_connection_string_smuggling_rejected(monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.parametrize("value", ["-0.1", "1.5"])
def test_threshold_must_be_a_fraction(monkeypatch, value):
    monkeypatch.setenv("CONFIDENCE_THRESHOLD", value)

    with pytest.raises(ValidationError):
        make_settings()


def test_secrets_are_masked(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-test-key")
    monkeypatch.setenv("SANDBOX_DB_PASSWORD", "dummy-test-password")

    shown = repr(make_settings())

    assert "dummy-test-key" not in shown
    assert "dummy-test-password" not in shown


def test_relative_paths_resolve_from_repo_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    settings = make_settings()

    assert settings.runs_dir == REPO_ROOT / "data" / "runs"
    assert settings.app_db_path == REPO_ROOT / "data" / "app.sqlite"


@pytest.mark.parametrize("variable", ["LANGFUSE_BASE_URL", "LANGFUSE_HOST"])
@pytest.mark.parametrize("from_file", [True, False])
def test_langfuse_server_accepts_both_names(monkeypatch, tmp_path, variable, from_file):
    url = "https://langfuse.example.test"
    env_file = None
    if from_file:
        env_file = tmp_path / ".env"
        env_file.write_text(f"{variable}={url}\n", encoding="utf-8")
    else:
        monkeypatch.setenv(variable, url)

    assert Settings(_env_file=env_file).langfuse_base_url == url


def test_langfuse_base_url_wins_over_older_name(monkeypatch):
    monkeypatch.setenv("LANGFUSE_HOST", "https://old.example.test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://new.example.test")

    assert make_settings().langfuse_base_url == "https://new.example.test"


def test_env_file_is_read_from_config_folder():
    assert Settings.model_config["env_file"] == REPO_ROOT / "config" / ".env"
    assert (REPO_ROOT / "config" / ".env.example").is_file()
