"""양식 파일(.env.example)에 실제 비밀 값이 들어갔는지 검사한다.

검사 대상: 루트 `.env.example`, `apps/web_player/.env.example`.
거부 조건
- 비밀 항목(이름에 KEY·PASSWORD·SECRET·TOKEN·CREDENTIAL이 들어가거나 NEO4J_·AURA_로 시작)에 값이 있음
- 어떤 항목이든 값이 실제 키·접속 주소 모양(sk-…, AIza…, neo4j+s://… 등)임
빈 값(`KEY=`, `KEY=""`, `KEY=  # 설명`)은 통과한다.

두 곳에서 같은 규칙을 쓴다.
- pre-commit 훅(`.githooks/pre-commit`): 커밋 직전에 **스테이징된** 내용을 검사해 위반이면 커밋을 막는다.
  훅 켜기(체크아웃마다 한 번): `git config core.hooksPath .githooks`
- 인자 없이 실행: 작업 트리의 양식 파일을 검사한다(훅을 건너뛴 경우의 안전망).

값은 어디에도 출력하지 않는다. 파일·줄 번호·항목 이름만 알린다.

    python scripts/setup/check_env_templates.py           # 작업 트리 검사
    python scripts/setup/check_env_templates.py --staged  # 스테이징된 내용 검사(훅이 쓰는 방식)
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # 저장소 루트(scripts/<분류>/)
TEMPLATES = (".env.example", "apps/web_player/.env.example")

SECRET_NAME = re.compile(r"(?:^|_)(?:KEY|PASSWORD|PASSWD|SECRET|TOKEN|CREDENTIALS?)(?:_|$)")
SECRET_PREFIXES = ("NEO4J_", "AURA_")
SECRET_VALUE = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}"  # OpenAI
    r"|AIza[0-9A-Za-z_-]{20,}"  # Google(Gemini)
    r"|(?:neo4j|bolt)(?:\+s|\+ssc)?://"  # Neo4j 접속 주소
    r"|[0-9a-f]{8}\.databases\.neo4j\.io"  # AuraDB 인스턴스 주소
)
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def is_secret_name(name: str) -> bool:
    upper = name.upper()
    return upper.startswith(SECRET_PREFIXES) or bool(SECRET_NAME.search(upper))


def value_of(raw: str) -> str:
    """dotenv 방식으로 값만 꺼낸다: 따옴표 안, 또는 따옴표 없으면 ` #` 뒤 주석을 뗀 나머지."""
    raw = raw.strip()
    if raw.startswith("#"):
        return ""
    if raw[:1] in {'"', "'"}:
        end = raw.find(raw[0], 1)
        return raw[1:end] if end > 0 else raw[1:]
    return re.split(r"\s#", raw, maxsplit=1)[0].strip()


def filled_secrets(text: str) -> list[tuple[int, str]]:
    """값이 들어간 비밀 항목의 (줄 번호, 항목 이름). 값은 돌려주지 않는다."""
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        match = ASSIGNMENT.match(line)
        if not match:
            continue
        name, value = match.group(1), value_of(match.group(2))
        if value and (is_secret_name(name) or SECRET_VALUE.search(value)):
            found.append((number, name))
    return found


def staged_text(path: str, cwd: Path) -> str | None:
    """스테이징된(인덱스) 내용. 인덱스에 없는 파일이면 None."""
    process = subprocess.run(["git", "show", f":{path}"], cwd=cwd, capture_output=True)
    if process.returncode != 0:
        return None
    return process.stdout.decode("utf-8", errors="replace")


def working_text(path: str, cwd: Path) -> str | None:
    file = cwd / path
    return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None


def violations(cwd: Path, staged: bool) -> list[str]:
    read = staged_text if staged else working_text
    problems = []
    for path in TEMPLATES:
        text = read(path, cwd)
        if text is None:
            continue
        problems.extend(f"{path}:{number} {name}" for number, name in filled_secrets(text))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="양식 파일(.env.example)의 비밀 항목에 값이 있는지 검사")
    parser.add_argument("--staged", action="store_true", help="작업 트리 대신 스테이징된 내용을 검사")
    args = parser.parse_args(argv)
    if args.staged:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        cwd = Path(top.stdout.strip()) if top.returncode == 0 else Path.cwd()
    else:
        cwd = ROOT
    problems = violations(cwd, args.staged)
    if not problems:
        return 0
    print("양식 파일에 실제 값이 들어 있어 커밋을 막았습니다. 값을 비우고 이름만 남기세요.", file=sys.stderr)
    print("(template has secret values; blank them)", file=sys.stderr)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
