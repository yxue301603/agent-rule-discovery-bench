"""Verify cached sources, local environments and replay receipts. Offline only."""

import argparse
from pathlib import Path
from transfer_review.checks.common import REPO, publish
from .audit import audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=REPO.parent)
    parser.add_argument(
        "--partial", action="store_true", help="Allow still-running BOPTEST or BBOB replays."
    )
    parser.add_argument("--out", type=Path, help="Optional NEW JSON file. Existing reports are preserved.")
    args = parser.parse_args()
    data = audit(args.home, partial=args.partial)
    if args.out:
        publish(data, args.out)
    print("任务和依赖核对通过，共", len(data["tasks"]), "项。")
    print("BOPTEST 已验证", data["tasks"]["boptest"]["scenarios"], "场，当前状态", data["home_check"])
    print("三个 CLI 离线往返", data["simulated_requests"], "次。真实模型调用和新增 Test 解题均为 0。")
    print("这是准备检查。未分配正式模型、外折或条件，也没有启动正式实验。")


if __name__ == "__main__":
    main()
