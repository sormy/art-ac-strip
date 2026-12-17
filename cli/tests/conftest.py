import pytest


@pytest.fixture(autouse=True)
def _config_home(tmp_path, monkeypatch) -> None:
    """No test reads or writes the real ~/.config (the last-picked strip lives there)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
