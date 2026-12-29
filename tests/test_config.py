import pytest

from invoice_mcp import config


def test_server_and_approve_command_share_one_folder(monkeypatch, tmp_path):
    (tmp_path / "project").mkdir()
    env_file = tmp_path / "project" / ".env"
    env_file.write_text("")
    monkeypatch.setattr(config, "find_dotenv", lambda: str(env_file))
    monkeypatch.delenv("STATE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert config.state_dir() == (tmp_path / "project" / "state").resolve()


def test_missing_settings_are_named_and_the_secret_is_not_printed(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    for name in ("ERPNEXT_URL", "ERPNEXT_API_KEY"):
        monkeypatch.setenv(name, "http://x")
    monkeypatch.delenv("ERPNEXT_API_SECRET", raising=False)
    with pytest.raises(SystemExit, match="ERPNEXT_API_SECRET"):
        config.load_config()
    monkeypatch.setenv("ERPNEXT_API_SECRET", "very-secret")
    assert "very-secret" not in repr(config.load_config())
