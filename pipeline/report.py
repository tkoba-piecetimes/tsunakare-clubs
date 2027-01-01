# -*- coding: utf-8 -*-
"""取り込みの失敗の出し方。"""
import os
import sys


def report_failure(title: str, message: str) -> None:
    """取り込みの失敗を標準エラー・Actions の注意・ジョブの要約に出す。"""
    msg = " ".join(message.split())
    print(f"[warn] {msg}", file=sys.stderr)
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::error title={title}::" + msg.replace("%", "%25"))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### {title}\n\n{msg}\n")
