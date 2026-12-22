"""Register the local panels with the Codex CLI, without replacing an existing entry."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description="Register Better Sidebar in Codex.")
    parser.add_argument("--workspace", type=Path, help="Trusted repository or projects folder")
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        raise SystemExit("请安装 Python 3.12 或更高版本。")
    cli = shutil.which("codex.exe") or shutil.which("codex")
    if not cli:
        raise SystemExit("未找到 Codex CLI。请先确保能在终端运行 codex mcp list。")
    if not shutil.which("git"):
        raise SystemExit("未找到 Git，请先安装 Git 并将它加入 PATH。")
    panels = Path(__file__).resolve().with_name("panels.py")
    if not panels.is_file():
        raise SystemExit("缺少 panels.py，请先完整解压下载包。")
    check = subprocess.run([cli, "mcp", "list", "--json"], stdout=subprocess.PIPE)
    if check.returncode:
        raise SystemExit("无法检查 Codex MCP 配置，未安装。")
    servers = json.loads(check.stdout)
    if any(item["name"] == "better_sidebar" for item in servers):
        raise SystemExit("better_sidebar 已注册，未覆盖。升级或迁移请参阅 README.md。")

    workspace = args.workspace
    if workspace is None:
        print("将为当前用户注册子代理和 Git 面板。子代理面板会读取当前对话的本地记录。")
        print("Git 面板可以查看和操作指定目录及其直接子目录中的 Git 仓库。")
        value = input("请输入可信的项目目录（可拖入文件夹，直接回车取消）> ").strip().strip('"')
        if not value:
            return
        workspace = Path(value)
    workspace = workspace.expanduser().resolve()
    if not workspace.is_dir():
        raise SystemExit("项目目录不存在，未安装。")
    command = [cli, "mcp", "add", "better_sidebar", "--", sys.executable, "-B",
               str(panels), "--workspace", str(workspace)]
    if Path(cli).suffix.lower() in (".cmd", ".bat") and any(
            char in arg for arg in command for char in '&|<>^%!\r\n"'):
        raise SystemExit("命令脚本不支持此路径中的特殊字符，请改用 codex.exe。")
    print("程序目录", panels.parent)
    print("Git 目录", workspace)
    if subprocess.run(command).returncode:
        raise SystemExit("注册失败，请检查 Codex CLI 的提示。")
    print("已注册。请在 Codex 右侧新标签页的「打开」菜单中固定「子代理」和「Git」。")


if __name__ == "__main__":
    main()
