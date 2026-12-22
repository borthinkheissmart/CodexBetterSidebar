# Codex Better Sidebar

在 Codex 右侧同时看懂两件事——子代理各自在做什么，Git 工作区改了什么。

**[下载 Windows 版](https://github.com/borthinkheissmart/CodexBetterSidebar/releases/latest) · [功能清单](功能清单.md) · [个人非商业使用许可](LICENSE)**

这是个人开发的中文界面扩展，通过本地 MCP 服务提供面板，与 OpenAI 无隶属关系。原生入口依赖客户端对工具卡片和对话标识的支持，部分版本可能只适用网页总览。

| 在哪里看 | 可以做什么 |
| --- | --- |
| 子代理 | 自动跟随当前对话。纵向拓扑图显示状态、耗时、任务标题、工作简介和昵称。点节点查看可读对话与执行记录，收起已结束任务，或向主对话提出追加任务请求。 |
| Git | 切换仓库、查看分支、增删行、文件差异和提交图。暂存、还原、提交和推送都需先预览再确认。 |
| 可选网页总览 | 同屏查看代理和 Git，手动选择会话，搜索并预览已跟踪的文本文件。 |

## Windows 快速安装

1. 准备 Codex 桌面版、[Codex CLI](https://developers.openai.com/codex/cli/)、[Python 3.12](https://www.python.org/downloads/windows/) 或兼容的更高版本，以及 [Git](https://git-scm.com/download/win)。在终端确认 `codex mcp list`、`python --version` 和 `git --version` 可以运行。无需 pip 或 Node.js。
2. 在发布页的 **Assets** 下载 [CodexBetterSidebar-v2.2.1.zip](https://github.com/borthinkheissmart/CodexBetterSidebar/releases/download/v2.2.1/CodexBetterSidebar-v2.2.1.zip)，完整解压到准备长期保留的文件夹。也可从仓库的 **Code → Download ZIP** 获取带测试的源码版。
3. 阅读[许可](LICENSE)和下方的数据说明，检查脚本，再双击 `Install.cmd`。粘贴或拖入**可信的 Git 项目目录**，例如 `D:\Projects`，回车。它决定 Git 面板可访问的范围，包括该目录及其直接子目录中的仓库。请勿选择整个磁盘或用户主目录。
4. 打开本地项目对话，在右侧点 **＋ → 打开 → …**，将 **子代理** 和 **Git** 固定。若没有出现，等当前任务结束后完全退出并重开 Codex，再检查设置中的 `better_sidebar`。原生面板无需启动网页服务。

安装脚本只为当前用户注册本地 MCP 服务，不下载依赖，不覆盖同名配置。想确认效果，可在新对话中让 Codex「用两个子代理分别概括项目目录和测试方式，只读，不改文件」，然后打开子代理面板。只有主代理时不会凭空显示子任务。

### 手动安装、升级与卸载

在解压后的目录打开终端，把示例路径改为你的项目目录，运行以下命令即可[注册 MCP 服务](https://developers.openai.com/codex/mcp/)。

```powershell
python -I -B -X utf8 install.py --workspace "D:\Projects"
```

运行 `codex mcp get better_sidebar` 检查路径。配置指向解压后的文件，安装后请保留目录。升级前关闭面板并停止可选网页服务，备份本地设置，将新版文件覆盖到原目录，再到 Codex 设置里重载 MCP。若移动目录或更换 Git 工作区，先移除旧注册再安装。

卸载时运行 `codex mcp remove better_sidebar`，如使用了网页服务再双击 `Stop.cmd`。无需删除任何项目仓库或 Codex 会话。

## 右侧原生快捷入口

Codex 通过 stdio 启动 `panels.py`。子代理面板按 Codex 传入的 `_meta.threadId` 读取当前本地对话和它的子树。没有会话选择器，缺少标识或索引时显示等待提示。Git 面板使用安装时指定的工作区，直接启动 `panels.py` 未指定 `--workspace` 时默认使用插件的上级目录。切换聊天不会切换 Git 目录。

在拓扑图上滚动滚轮可缩放，按住 **Shift** 滚动可快速上下移动。到达图的边缘时侧栏保持原位。要滚动侧栏，请把鼠标移到图外。点「适应」恢复布局。点击子代理默认打开「对话」，可查看更早的消息，切换到「执行记录」可查看命令和文件改动。

聊天可匹配同一对话树内收发双方的明文协作消息，不可读的消息合并收起。隐藏的推理、系统指令、原始工具返回值、继承的主对话和加密正文不展示。可选本地文件 `.assignments.json` 按子代理 ID 保存手工整理的「任务摘要」，仅在缺少任务原文时显示。命令和对话可能包含项目私有信息。

「交给主对话」沿用 Codex 的排队设置，提交成功后会关闭弹窗。想引导当前轮次时，先点「复制引导」，粘贴到主输入框，再用 Codex 的单次引导快捷键发送。已排队的任务请在主对话里处理，避免重复发送。

服务注册对其他项目也生效。请只保留可信代码并核对 Git 确认框中的实际仓库。客户端可能单独要求授权 `git_action`。提交和推送会沿用项目钩子，推送会发送提交到远端。分派和追加任务会向 Codex 主对话发送你确认的内容。网页的私有地址同样支持 Git 写操作，请勿外传。

## 浏览器总览

1. 在插件目录运行 `python -B server.py --workspace "D:\Projects"`，将路径替换成可信的工作区。也可双击 `Start.cmd` 使用插件上级目录。网页总览独立选择目录，不沿用安装时的 MCP 配置。保持窗口打开。
2. 如果标签页已关闭，双击 `CopyLink.cmd` 复制本机私有地址，在 Codex 右侧点击「新标签页」，粘贴到「搜索文件或输入 URL」并回车。也可从启动窗口复制完整链接。不要分享链接或 `.access` 文件。
3. 独立网页没有原生 MCP 会话上下文，因此保留会话下拉框。无指定会话时默认选最近活动的会话，切换 Codex 聊天后可手动调整。仓库选择独立于会话。
4. 点击 Git 变更文件看差异，U 代表未跟踪。历史图最多显示最近 40 条提交。文件页可搜索、展开目录和预览已跟踪文件。
5. 双击 `Stop.cmd` 停止服务。停止后刷新或关闭标签页即可清除页面上的数据。

## 数据与限制

- 卡片入口保持为 `ui://better-sidebar/show_agents.html` 和 `ui://better-sidebar/show_git.html`。客户端的入口目录与对话里的服务可能在不同时间启动，因此更新时只改变界面内容的版本标记。服务继续接受带 `v2.1.0/` 的历史地址。
- 卡片会在读取时对比本地页面版本，点击刷新也会检查更新。弹窗打开时延后更新，重新加载页面后恢复默认布局。旧版卡片需先关闭再打开，新版页脚应显示 Better Sidebar · 2.2.1。更新 Python 服务时请通过 Codex 的 MCP 设置重新加载，避免直接结束已有对话的服务进程。短暂断线时只重试读取，不自动重发消息或 Git 写操作。

- 网页服务只绑定 127.0.0.1 的 47831 端口。请仅在受信任的个人电脑和仓库使用。页面前台约 4 秒刷新一次，隐藏时降低频率。文件列表有约 10 秒缓存，文件预览为点击时的快照。
- 读取当前用户 Codex 的 state_5.sqlite 和 sessions 日志。独立网页只列出工作区及其子目录中未归档的会话。原生卡片只查询当前对话的子树。节点在本机从子代理本轮的可读消息中摘取进度短句，按日志事件推断状态，进行中超过 30 分钟没有更新时显示「久未更新」。Token 是本地记录的整棵树累计值，不表示剩余额度。客户端变更数据结构可能影响解析。
- Git 识别工作区和直接子目录中的普通 .git 目录，不支持链接工作树。行数合计包含已暂存、未暂存和可统计的未跟踪文本，重命名按删除和新增处理。未跟踪单文件超过 512 KiB 或合计读取量超过 2 MiB 时可能少计。差异预览约 96 KiB，文件预览 128 KiB，常见敏感名称和链接被过滤，未做内容级保密扫描。
- 反馈问题时请移除截图中的对话、文件路径、访问链接和密钥。请勿上传 `.access`、`.assignments.json`、会话日志或本机配置。

## 开发与许可

在源码目录运行 `python -B -m unittest discover` 和 `node test_panel.cjs` 执行测试。运行 `python -B package_release.py` 可以按文件清单生成本地安装包。

仅限个人非商业使用。可在本地修改自用，分享时请发原仓库链接。详见 [LICENSE](LICENSE)。公开仓库的站内查看和 Fork 遵循 [GitHub 服务条款](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#5-license-grant-to-other-users)。
