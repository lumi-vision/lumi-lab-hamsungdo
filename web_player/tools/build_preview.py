from base64 import b64encode
from hashlib import sha256
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]
web = root / "web"
index = web / "index.html"
source = index.read_text(encoding="utf-8")
# Keep the served page and the standalone preview on the same asset revision. Every local script and the
# stylesheet carry one, so a browser takes a changed file without a hard reload.
assets = re.compile(r'"/assets/(theme\.js|styles\.css|hazard-display\.js|danger-skip\.js|engine-label\.js|'
                    r'job-progress\.js|chat-reply\.js|app\.js)(?:\?v=[0-9a-f]+)?"')
def revision_of(path):
    # Git may check a file out with CRLF (core.autocrlf); hash the LF form so every checkout gets the same revision.
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


def versioned_asset(match):
    name = match.group(1)
    return f'"/assets/{name}?v={revision_of(web / name)}"'

versioned = assets.sub(versioned_asset, source)
if versioned != source:
    index.write_text(versioned, encoding="utf-8", newline="\n")
html = assets.sub(r'"/assets/\1"', source)

for name in ("logo-light.png", "logo-dark.png", "icon-light.png", "icon-dark.png", "touch-icon.png"):
    encoded = b64encode((web / name).read_bytes()).decode("ascii")
    html = html.replace("/assets/" + name, "data:image/png;base64," + encoded)

theme = (web / "theme.js").read_text(encoding="utf-8")
html = html.replace('<script src="/assets/theme.js"></script>', "<script>" + theme + "</script>")
css = (root / "web" / "styles.css").read_text(encoding="utf-8")
script = "\n".join(
    (root / "web" / name).read_text(encoding="utf-8")
    for name in ("local.js", "hazard-display.js", "danger-skip.js", "engine-label.js", "job-progress.js", "chat-reply.js", "app.js")
)
html = html.replace('<link rel="stylesheet" href="/assets/styles.css">', "<style>" + css + "</style>")
for name in ("hazard-display.js", "danger-skip.js", "engine-label.js", "job-progress.js", "chat-reply.js", "app.js"):
    html = html.replace(f'<script defer src="/assets/{name}"></script>', "")
html = html.replace("</body>", "<script>" + script.replace("</script", "<\\/script") + "</script></body>")
(root / "LUMI-preview.html").write_text(html, encoding="utf-8", newline="\n")
