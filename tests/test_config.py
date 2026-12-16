"""Configuration and clean-startup tests."""

from dataclasses import replace

import pytest

from patlive_mcp.config import ConfigError, PatliveConfig
from patlive_mcp.server import main


def test_missing_token_names_required_environment_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PATLIVE_AUTH_TOKEN", raising=False)

    with pytest.raises(ConfigError, match="PATLIVE_AUTH_TOKEN is required"):
        PatliveConfig.from_env()


def test_main_exits_cleanly_without_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PATLIVE_AUTH_TOKEN", raising=False)

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "PATLIVE_AUTH_TOKEN" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.test/v2/",
        "https://:443/v2/",
        "https://user:private@api.example.test/v2/",
        "https://@api.example.test/v2/",
        "https://api.example.test/v2/?token=private",
        "https://api.example.test/v2/#private",
        "https://api.example.test/v2/?",
        "https://api.example.test/v2/#",
        "https://api.example.test:bad/v2/",
        "https://api.example.test:65536/v2/",
        "https://api.example.test:0/v2/",
        "https://api.example.test:/v2/",
        "https://bad host.test/v2/",
        "https://bad\thost.test/v2/",
        "https://bad..test/v2/",
        "https://-bad.test/v2/",
        "https://bad%2ftest/v2/",
        "https://bad\\host.test/v2/",
        "https://192.0.2.999/v2/",
        "https://[::1/v2/",
        "https://[::1]extra/v2/",
        "https://[v1.example]/v2/",
    ],
)
def test_reject_invalid_endpoint(url: str) -> None:
    with pytest.raises(ConfigError, match="HTTPS") as error:
        replace(PatliveConfig.from_env(), base_url=url)
    assert "private" not in str(error.value)


@pytest.mark.parametrize("host", ["api-1.example.test", "192.0.2.1", "[2001:db8::1]"])
def test_valid_endpoint_with_port(host: str) -> None:
    url = f"https://{host}:8443/v2/"
    config = replace(PatliveConfig.from_env(), base_url=url)
    assert config.base_url == url
