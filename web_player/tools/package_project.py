import argparse
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description="Package the web player sources.")
parser.add_argument("--output", type=Path, default=root / "LUMI-webplayer.zip")
destination = parser.parse_args().output
folders = {"web", "server", "subtitle_mcp", "colab", "tests", "tools", "deploy"}
top = {"README.md", "LUMI-preview.html", "requirements.txt", "requirements-dev.txt", ".env.example", ".gitignore", ".dockerignore", "Dockerfile", "compose.yaml", "start.ps1", "start.cmd"}
files = []
for path in sorted(root.rglob("*")):
    if not path.is_file():
        continue
    relative = path.relative_to(root)
    if any(part in {"__pycache__", ".pytest_cache", ".venv", "node_modules", ".git"} for part in relative.parts):
        continue
    if (len(relative.parts) == 1 and path.name in top) or relative.parts[0] in folders:
        files.append((path, "웹플레이어/" + relative.as_posix()))
# V2.5 M8: the chatbot asks the root MCP server; the old ../MCP and ../RAG packages are not packaged.
# Spec 12 P1: the LUMI runner and engine code live in the top-level lumi_engine package (server/engine_link.py).
for path in sorted((root.parent / "lumi_engine").rglob("*")):
    if path.is_file() and "__pycache__" not in path.parts:
        files.append((path, "lumi_engine/" + path.relative_to(root.parent / "lumi_engine").as_posix()))
subtitle_docs = root.parent / "자동 자막" / "README.md"
if subtitle_docs.is_file():
    files.append((subtitle_docs, "자동 자막/README.md"))
with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
    for path, name in files:
        archive.write(path, name)
with ZipFile(destination) as archive:
    assert archive.testzip() is None
    assert not any("/data/" in name or name.endswith("/.env") for name in archive.namelist())
print(f"Packaged {len(files)} files ({destination.stat().st_size:,} bytes)")
