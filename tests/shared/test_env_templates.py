"""양식 파일(.env.example)에 실제 값이 들어가면 커밋을 막는 검사(scripts/setup/check_env_templates.py, .githooks/pre-commit)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "setup"))

import check_env_templates as check  # noqa: E402

FAKE_SECRET = "zz-not-a-real-secret-9f3a"


@pytest.mark.parametrize("line, name", [
    (f"NEO4J_PASSWORD={FAKE_SECRET}", "NEO4J_PASSWORD"),
    (f"OPENAI_API_KEY={FAKE_SECRET}", "OPENAI_API_KEY"),
    (f'GEMINI_API_KEY="{FAKE_SECRET}"', "GEMINI_API_KEY"),
    (f"export SUBTITLE_MCP_TOKEN={FAKE_SECRET}", "SUBTITLE_MCP_TOKEN"),
    (f"LUMI_PASSWORD = {FAKE_SECRET}  # 설명", "LUMI_PASSWORD"),
    ("NEO4J_URI=neo4j+s://abcd1234.databases.neo4j.io", "NEO4J_URI"),
    ("NEO4J_USERNAME=neo4j", "NEO4J_USERNAME"),
    ("NEO4J_DATABASE=neo4j", "NEO4J_DATABASE"),
    ("AURA_INSTANCEID=abcd1234", "AURA_INSTANCEID"),
    ("COLAB_API_SECRET=x", "COLAB_API_SECRET"),
    # 이름이 비밀 항목이 아니어도 값이 키·접속 주소 모양이면 거부
    ("LUMI_MCP_URL=sk-abcdefghijklmnopqrstuv", "LUMI_MCP_URL"),
    ("LUMI_SOMETHING=AIzaSyA1234567890abcdefghijk", "LUMI_SOMETHING"),
    ("LUMI_GRAPH=bolt://localhost:7687", "LUMI_GRAPH"),
])
def test_filled_secret_is_found(line, name):
    assert check.filled_secrets(f"# 머리말\nLUMI_PORT=8000\n{line}\n") == [(3, name)]


@pytest.mark.parametrize("line", [
    "NEO4J_PASSWORD=",
    "OPENAI_API_KEY=   ",
    'GEMINI_API_KEY=""',
    "GEMINI_API_KEY=''",
    "COLAB_API_TOKEN=  # Colab 서버 토큰",
    f"# OPENAI_API_KEY={FAKE_SECRET}",
    f"   # NEO4J_PASSWORD={FAKE_SECRET}",
    "LUMI_PORT=8000",
    "LUMI_ALLOWED_DIRS=media;data/web_player/videos",
    "LUMI_MCP_URL=http://127.0.0.1:8000/mcp",
    "LUMI_USERNAME=lumi",
    "LUMI_KG_BACKEND=json",
    "NEO4J_URI=",
    "NEO4J_DATABASE=  # 비우면 neo4j",
    "# 주소 형식: neo4j+s://<인스턴스>.databases.neo4j.io",
    "그냥 설명 줄",
])
def test_empty_secret_or_plain_setting_passes(line):
    assert check.filled_secrets(line + "\n") == []


def test_repository_templates_have_no_secret_values():
    """훅을 건너뛴 커밋도 전체 테스트에서 걸리게 하는 안전망."""
    assert check.violations(ROOT, staged=False) == []
    for path in check.TEMPLATES:
        assert (ROOT / path).is_file(), path


def test_report_names_file_line_and_key_but_never_the_value(tmp_path, capsys, monkeypatch):
    (tmp_path / "apps" / "web_player").mkdir(parents=True)
    (tmp_path / ".env.example").write_text(f"LUMI_PORT=8000\nNEO4J_PASSWORD={FAKE_SECRET}\n", encoding="utf-8")
    (tmp_path / "apps" / "web_player" / ".env.example").write_text(f"OPENAI_API_KEY={FAKE_SECRET}\n", encoding="utf-8")
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.main([]) == 1
    err = capsys.readouterr().err
    assert ".env.example:2 NEO4J_PASSWORD" in err
    assert "apps/web_player/.env.example:1 OPENAI_API_KEY" in err
    assert FAKE_SECRET not in err


def test_missing_template_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    assert check.main([]) == 0


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없습니다.")
def test_pre_commit_hook_blocks_staged_secret_values(tmp_path):
    """실제 git 커밋으로 훅을 돌린다: 스테이징된 내용 기준으로 거부하고, 값을 비우면 통과."""
    repo = tmp_path / "repo"
    repo.mkdir()
    hooks = (ROOT / ".githooks").as_posix()
    env = {**os.environ, "LUMI_HOOK_PYTHON": sys.executable}

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                              cwd=repo, env=env, capture_output=True)

    def commit(message):
        process = git("commit", "-q", "-m", message)
        return process.returncode, process.stderr.decode("utf-8", errors="replace")

    assert git("init", "-q").returncode == 0
    assert git("config", "core.hooksPath", hooks).returncode == 0
    template = repo / ".env.example"

    template.write_text("LUMI_PORT=8000\nNEO4J_PASSWORD=\n", encoding="utf-8")
    git("add", ".env.example")
    code, err = commit("빈 양식")
    assert code == 0, err

    template.write_text(f"LUMI_PORT=8000\nNEO4J_PASSWORD={FAKE_SECRET}\n", encoding="utf-8")
    git("add", ".env.example")
    code, err = commit("값이 든 양식")
    assert code != 0
    assert ".env.example:2 NEO4J_PASSWORD" in err
    assert FAKE_SECRET not in err

    # 작업 트리만 비우고 스테이징하지 않으면 여전히 거부(커밋되는 것은 인덱스 내용)
    template.write_text("LUMI_PORT=8001\nNEO4J_PASSWORD=\n", encoding="utf-8")
    code, err = commit("작업 트리만 비움")
    assert code != 0
    git("add", ".env.example")
    code, err = commit("값을 비움")
    assert code == 0, err

    (repo / "apps" / "web_player").mkdir(parents=True)
    (repo / "apps" / "web_player" / ".env.example").write_text(f"OPENAI_API_KEY={FAKE_SECRET}\n", encoding="utf-8")
    git("add", "apps/web_player/.env.example")
    code, err = commit("웹 양식에 값")
    assert code != 0
    assert "apps/web_player/.env.example:1 OPENAI_API_KEY" in err
    assert FAKE_SECRET not in err


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없습니다.")
def test_pre_commit_hook_on_the_real_template_blocks_filled_neo4j_values(tmp_path):
    """저장소의 .env.example(Neo4j 항목 이름만, K-5)은 커밋되고, Neo4j 값 넷을 채우면 넷 다 막힌다."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "LUMI_HOOK_PYTHON": sys.executable}

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                              cwd=repo, env=env, capture_output=True)

    assert git("init", "-q").returncode == 0
    assert git("config", "core.hooksPath", (ROOT / ".githooks").as_posix()).returncode == 0
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "LUMI_KG_BACKEND=json" in text
    template = repo / ".env.example"
    template.write_text(text, encoding="utf-8")
    git("add", ".env.example")
    done = git("commit", "-q", "-m", "양식")
    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    filled = {"NEO4J_URI": "neo4j+s://abcd1234.databases.neo4j.io", "NEO4J_USERNAME": "neo4j",
              "NEO4J_PASSWORD": FAKE_SECRET, "NEO4J_DATABASE": "neo4j"}
    for name, value in filled.items():
        text = text.replace(f"\n{name}=\n", f"\n{name}={value}\n")
    template.write_text(text, encoding="utf-8")
    git("add", ".env.example")
    blocked = git("commit", "-q", "-m", "값이 든 양식")
    err = blocked.stderr.decode("utf-8", errors="replace")
    assert blocked.returncode != 0
    assert all(f" {name}" in err for name in filled) and "LUMI_KG_BACKEND" not in err
    assert FAKE_SECRET not in err and "abcd1234" not in err
