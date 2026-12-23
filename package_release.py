"""Build a portable, allowlisted ZIP without copying local state or Git history."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from panels import VERSION

ROOT = Path(__file__).resolve().parent
FILES = (
    "LICENSE", "README.md", "功能清单.md", "Install.cmd", "install.py",
    "Start.cmd", "CopyLink.cmd", "Stop.cmd", "panels.py", "server.py",
    "activity.py", "sessions.py", "files.py", "gitdata.py", "gitcontext.py", "gitops.py", "agent_limit.py", "delegation.py", "planner.py",
    "icon.svg", "index.html", "style.css", "app.js", "panel.js", "features.js",
)


def build():
    target = ROOT / "dist" / f"CodexBetterSidebar-v{VERSION}.zip"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            path = ROOT / name
            if not path.is_file() or path.resolve().parent != ROOT or path.is_symlink():
                raise ValueError(f"Invalid release file: {name}")
            data = path.read_bytes()
            if name.endswith(".cmd"):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            archive.writestr(f"CodexBetterSidebar/{name}", data)
    return target


if __name__ == "__main__":
    print(build())
