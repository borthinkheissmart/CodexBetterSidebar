"""Reviewed Git operations. Never execute a command supplied by the client."""
from __future__ import annotations

import os
import hashlib
from pathlib import Path
import secrets
import subprocess
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from gitdata import _repos, _regular, _git, _status, _GIT, get_diff
from files import _plain

_ACTIONS = {"stage": "暂存", "unstage": "取消暂存", "restore": "还原未暂存修改",
            "commit": "提交暂存区", "push": "推送到上游"}
_guard = Lock()
_pending = {}


def _destination(repo, fields):
    branch = fields["head"]
    if branch == "(detached)" or not fields.get("upstream"):
        raise ValueError("推送需要已关联上游的本地分支。")
    info = _git(repo, "for-each-ref", "--format=%(upstream:remotename)%00%(upstream:remoteref)",
                "refs/heads/" + branch).decode().strip().split("\0")
    if len(info) != 2 or not info[1].startswith("refs/heads/") or info[0].startswith("-"):
        raise ValueError("无法识别上游分支。")
    remote, ref = info
    urls = _git(repo, "remote", "get-url", "--push", "--all", remote).decode().splitlines()
    if len(urls) != 1:
        raise ValueError("仅支持单个推送目标。")
    dest = urlsplit(urls[0])
    if dest.scheme != "https" or not dest.hostname or dest.username or dest.password or dest.query or dest.fragment:
        raise ValueError("仅支持不含凭据的 HTTPS 上游地址。")
    ahead, behind = map(int, fields.get("ab", "+0 -0").split())
    if ahead <= 0 or behind:
        raise ValueError("没有可直接推送的领先提交，或分支已落后。")
    return urls[0], ref, ahead


def _plan(workspace, request):
    action, name, path, message = (request.get(k, "") for k in ("action", "repo", "path", "message"))
    if not all(isinstance(x,str) and len(x) <= 4096 and "\0" not in x for x in (action,name,path,message)):
        raise ValueError("请求参数无效。")
    repo = _repos(workspace).get(name)
    if not repo or action not in _ACTIONS:
        raise ValueError("请先选择有效的仓库和操作。")
    fields, files = _status(repo)
    head, branch = fields["oid"], fields["head"]
    if any((repo / ".git" / x).exists() for x in (
            "index.lock","MERGE_HEAD","CHERRY_PICK_HEAD","REVERT_HEAD","rebase-apply","rebase-merge","sequencer")):
        raise ValueError("仓库正在执行其他 Git 操作，请先处理。")
    if any(x in ("DD","AU","UD","UA","DU","AA","UU") for x in files.values()):
        raise ValueError("请先处理合并冲突。")
    staged = [f for f,xy in files.items() if xy[0] not in " ?"]
    extra, backup, state, patch = "", None, None, ""
    if action == "push":
        url, ref, count = _destination(repo,fields)
        extra = f"{url}\n{ref} · {count} 个提交\n将发送到远端，不会强制覆盖。"
        cmd = ["push","--no-follow-tags","--recurse-submodules=no",url,head+":"+ref]
    elif action == "commit":
        if not message.strip() or len(message) > 500 or not staged or branch == "(detached)":
            raise ValueError("提交需要本地分支、暂存文件和有效的提交说明。")
        for f in staged:
            _regular(repo, f)
        # Include every path Git would commit, even if the normal view hid a submodule.
        actual = set(_git(repo,"diff","--cached","--no-renames","--ignore-submodules=none",
                          "--name-only","-z").decode().strip("\0").split("\0"))
        if actual != set(staged):
            raise ValueError("暂存区含未显示的文件，请在 Git 中检查。")
        extra = f"{message.strip()}\n\n包含全部 {len(staged)} 个暂存文件\n" + "\n".join(staged)
        cmd = ["commit","-m",message.strip()]
    else:
        xy = files.get(path)
        if not xy:
            raise ValueError("没有对应的变更，请刷新。")
        target = _regular(repo,path)
        if target.exists():
            stat = target.stat()
            if stat.st_size > 32*1024*1024:
                raise ValueError("文件超过 32 MiB，请在 Git 客户端核对后操作。")
            with target.open("rb") as stream:
                digest = hashlib.file_digest(stream,"sha256").digest()
            state = (stat.st_ino,stat.st_size,stat.st_mtime_ns,digest)
        extra = path
        if action == "stage" and xy[1] != " ":
            cmd = ["add","--",path]
            if xy[0] not in " ?":
                extra += "\n将更新此文件已暂存的内容。"
        elif action == "unstage" and path in staged:
            cmd = (["rm","--cached","--",path] if head == "(initial)" else
                   ["restore","--staged","--",path])
            extra += "\n保留工作区文件。"
        elif action == "restore" and xy[1] in ("M","D"):
            mode = _git(repo,"ls-files","--stage","--",path)[:6]
            if mode not in (b"100644",b"100755"):
                raise ValueError("只允许还原普通文件。")
            backup = target if target.exists() else None
            cmd = ["restore","--worktree","--",path]
            extra += "\n从暂存区还原。" + ("原文件会备份到 .git/better-sidebar-backups。" if backup else "将恢复已删除的文件。")
        else:
            raise ValueError("文件状态已变化，请刷新后重试。")
        patch = get_diff(workspace,name,path)
    index = hashlib.sha256(_git(repo,"ls-files","--stage","-z")).digest()
    title = _ACTIONS[action]
    return (repo,head,branch,cmd,state,index,backup), dict(title=title,
        description=f"{name} · {branch} · {head[:8]}\n\n{extra}",patch=patch)


def _run(plan):
    repo, head, branch, cmd, state, index, backup = plan
    note = ""
    if backup:
        folder = repo / ".git" / "better-sidebar-backups"
        folder.mkdir(exist_ok=True)
        if not _plain(folder,True):
            raise ValueError("无法安全保存备份。")
        saved = folder / (secrets.token_hex(8) + ".bak")
        import shutil
        with backup.open("rb") as src, saved.open("xb") as dst:
            shutil.copyfileobj(src,dst)
        note = "\n备份保存在 " + str(saved)
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0",GCM_INTERACTIVE="never",GIT_ALLOW_PROTOCOL="https" if cmd[0]=="push" else "",
               GIT_NO_LAZY_FETCH="1")
    try:
        # Preserve commit checks, hooks and signing preferences of this trusted repository.
        result = subprocess.run([_GIT,"--no-pager","--literal-pathspecs","-C",str(repo),*cmd],
            env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            timeout=35,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired:
        raise ValueError("操作超时，请先核实仓库状态再重试。"+note)
    if result.returncode:
        raise ValueError("Git 未完成操作，请检查分支、身份、权限和仓库检查项。"+note)
    return {"message":"操作完成"+note}


def operate(workspace: Path, request: dict, owner: str):
    if not owner or not isinstance(request,dict):
        raise ValueError("操作缺少有效的对话或访问凭据。")
    with _guard:
        now = monotonic()
        for key in list(_pending):
            if _pending[key][0] <= now:
                del _pending[key]
        if "ticket" not in request:
            plan, preview = _plan(workspace,request)
            ticket = secrets.token_urlsafe(24)
            if len(_pending) >= 12:
                _pending.pop(next(iter(_pending)))
            _pending[ticket] = (now+90,owner,dict(request),plan)
            return dict(preview,ticket=ticket)
        ticket = request["ticket"]
        entry = _pending.get(ticket) if isinstance(ticket,str) else None
        if not entry or owner != entry[1]:
            raise ValueError("确认已过期，请重新预览。")
        _,_,args,expected = _pending.pop(ticket)
        plan,_ = _plan(workspace,args)
        if plan != expected:
            raise ValueError("仓库或文件发生了变化，请重新预览。")
        return _run(plan)
