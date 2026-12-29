#!/usr/bin/env python3
# 模型：Tencent Hunyuan Hy，思考强度：未知。
"""检查 upstream 新增的 feat 提交并通过 SMTP 发邮件通知。

无状态设计：每次查询最近 --hours 小时内的提交，按 Conventional Commits
的 feat 前缀过滤，因此无需在仓库保存 last_seen 状态或产生额外提交。
环境变量（GitHub Actions 中由 Secrets 注入）：
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, MAIL_TO[, MAIL_FROM]
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import re
import smtplib
import sys
import urllib.error
import urllib.request
from email.message import EmailMessage

# 模型：Tencent Hunyuan Hy，思考强度：未知。upstream 使用 Conventional Commits，
# 标题形如 "feat: 新增..." 或 "feat(scope): ..."；同时容忍历史拼写 feta:。
FEAT_RE = re.compile(r"^(?:feat|feta)(?:\([^)]+\))?!?\s*:", re.IGNORECASE)
API_URL = "https://api.github.com/repos/Maa-Assistant-PVZ-The-best/MAAPVZ/commits"
PREFIX = "[upstream_feat_notify]"


def log(msg: str) -> None:
    """日志统一走 stderr 并带模块前缀（AGENTS.md 第 6 条）。"""
    print(f"{PREFIX} {msg}", file=sys.stderr)


def fetch_commits(since: dt.datetime, hours: int, token: str | None = None) -> list[dict]:
    """拉取上游 main 最近若干小时内的提交，按提交时间过滤。"""
    # 模型：Tencent Hunyuan Hy，思考强度：未知。GitHub API 每页最多 100 条，
    # 逐页拉取直到遇到早于时间窗口的提交，避免手动加大 --hours 时结果被截断。
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "MAAPVZ-iOS-upstream-notify",
        "X-GitHub-Api-Version": "2022-11-28",
        **({"Authorization": f"Bearer {token}"} if token else {}),
    }
    out = []
    # 模型：Tencent Hunyuan Hy，思考强度：未知。每页 30 条可避免 API 大响应被网络截断。
    for page in range(1, 21):
        params = (
            f"?sha=main&since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            f"&per_page=30&page={page}"
        )
        req = urllib.request.Request(API_URL + params, headers=headers)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.load(resp)
                break
            except http.client.IncompleteRead as exc:
                # 模型：Tencent Hunyuan Hy，思考强度：未知。大响应偶发连接截断，
                # 先用已收到的完整 JSON 部分兜底，否则重试。
                try:
                    data = json.loads(exc.partial)
                    break
                except (json.JSONDecodeError, UnicodeDecodeError):
                    if attempt == 2:
                        raise RuntimeError(f"GitHub API 响应截断: {exc}") from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                if attempt == 2:
                    raise RuntimeError(f"GitHub API 请求失败: {exc}") from exc
        if not isinstance(data, list):
            raise RuntimeError(f"GitHub API 返回异常: {str(data)[:200]}")
        if not data:
            break
        reached_end = False
        for item in data:
            commit = item.get("commit") or {}
            date_str = (commit.get("committer") or {}).get("date") or ""
            try:
                when = dt.datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            except ValueError:
                continue
            if when < cutoff:
                reached_end = True
                continue
            out.append(
                {
                    "sha": (item.get("sha") or "")[:8],
                    "title": (commit.get("message") or "").splitlines()[0].strip(),
                    "author": (commit.get("author") or {}).get("name", ""),
                    "date": when.astimezone(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
                    "url": item.get("html_url") or "",
                }
            )
        if reached_end or len(data) < 30:
            break
    return out


def build_mail(feats: list[dict], hours: int) -> EmailMessage:
    """构造 UTF-8 邮件正文。"""
    lines = [
        f"检测到 upstream 最近 {hours} 小时新增 {len(feats)} 个 feat 提交：",
        "",
    ]
    for c in feats:
        lines.append(f"- {c['sha']}  {c['date']}  {c['title']}")
        lines.append(f"  作者：{c['author']}  链接：{c['url']}")
    lines.extend(
        [
            "",
            "仓库：Maa-Assistant-PVZ-The-best/MAAPVZ (main)",
            "提示：按本项目规则先复用 iOS 已有 ROI，否则按屏幕中心锚定 x−122 换算。",
        ]
    )
    msg = EmailMessage()
    msg["Subject"] = f"【MAAPVZ upstream】新功能更新：{len(feats)} 个 feat 提交"
    msg["From"] = os.environ.get("MAIL_FROM") or os.environ["SMTP_USER"]
    msg["To"] = ", ".join(x.strip() for x in os.environ["MAIL_TO"].split(",") if x.strip())
    msg.set_content("\n".join(lines), charset="utf-8")
    return msg


def send_mail(msg: EmailMessage) -> None:
    """按端口选择 SMTP_SSL(465) 或 STARTTLS(其他端口)。"""
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT") or "465")
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASS"]
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.send_message(msg)


def main() -> int:
    # 模型：Tencent Hunyuan Hy，思考强度：未知。命令行参数支持手动回溯与干跑验证。
    ap = argparse.ArgumentParser(description="检查 upstream 新 feat 提交并邮件通知")
    ap.add_argument("--hours", type=int, default=30, help="回溯小时数（默认 30，含 6h 重叠防止 cron 漂移漏报）")
    ap.add_argument("--dry-run", action="store_true", help="只打印命中的 feat，不发邮件")
    args = ap.parse_args()

    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=args.hours)
    commits = fetch_commits(since, args.hours, os.environ.get("GITHUB_TOKEN"))
    log(f"查询窗口 {args.hours}h，共 {len(commits)} 条提交")
    feats = [c for c in commits if FEAT_RE.match(c["title"])]
    if not feats:
        log("无新 feat 提交，不发送邮件")
        return 0
    for c in feats:
        log(f"feat: {c['sha']} {c['title']}")
    if args.dry_run:
        log("dry-run 模式，跳过发送")
        return 0

    missing = [k for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "MAIL_TO") if not os.environ.get(k)]
    if missing:
        log(f"缺少邮件环境变量：{', '.join(missing)}")
        return 2
    send_mail(build_mail(feats, args.hours))
    log(f"邮件已发送至 {os.environ['MAIL_TO']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，确保 CI 日志给出清晰原因
        log(f"执行失败：{exc}")
        sys.exit(1)
