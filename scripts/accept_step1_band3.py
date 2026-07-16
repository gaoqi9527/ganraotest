"""Step1 单点验收兼容入口（旧文件名）。

说明：
- 主实现已迁移到 `accept_step1_single_point.py`
- 保留本脚本以兼容历史命令
"""

from __future__ import annotations

import asyncio
async def main() -> int:
    from accept_step1_single_point import main as real_main
    return await real_main()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
