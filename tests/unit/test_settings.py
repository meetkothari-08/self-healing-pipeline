import re
from pathlib import Path

import pytest

from healer.cli import init_env
from healer.settings import Env, load_config, require_user_agent


def test_config_file_is_valid():
    live, evaluation = load_config("live"), load_config("eval")
    assert live.kafka.partitions == 3
    assert live.checks["volume_band"]["window_min"] == 5
    assert evaluation.checks["volume_band"]["window_min"] == 2
    assert evaluation.checks["volume_band"]["low_ratio"] == 0.4  # inherited


@pytest.mark.parametrize("agent", ["", "x/0.1 (Your Name; you@example.com)"])
def test_placeholder_user_agent_is_refused(agent):
    with pytest.raises(ValueError):
        require_user_agent(Env(_env_file=None, wiki_user_agent=agent))


def test_init_env_fills_passwords_and_never_overwrites(tmp_path, monkeypatch):
    (tmp_path / ".env.example").write_text(Path(".env.example").read_text(encoding="utf-8"))
    monkeypatch.chdir(tmp_path)
    init_env()
    first = Path(".env").read_text()
    passwords = re.findall(r"^\w+_PASSWORD=(.*)$", first, re.MULTILINE)
    assert len(set(passwords)) == 5 and all(len(p) >= 32 for p in passwords)
    init_env()
    assert Path(".env").read_text() == first


def test_empty_values_have_no_comment_on_their_line():
    """Docker Compose would read `KEY=   # comment` as the value "# comment"."""
    template = Path(".env.example").read_text(encoding="utf-8")
    assert re.findall(r"^\w+=[ \t]+#.*$", template, re.MULTILINE) == []
