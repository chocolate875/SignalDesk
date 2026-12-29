"""Interactive cleanup for the data directory used by the desktop app."""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from .launcher import active_instance, claim_instance, stop_desktop
from .security import data_directory

DATABASE = "signaldesk.sqlite3"
CACHE_MODE = "cache"
BACKTEST_CACHE_MODE = "backtest-cache"
FULL_MODE = "all"
_DELETE_SIM_CACHE_SQL = (
    "DELETE FROM kv WHERE key LIKE 'exp-result:%' "
    "OR key LIKE 'python-sim-cache:%' "
    "OR key LIKE 'bt-sim-cache:%' "
    "OR key LIKE 'horizon-cache:%' "
    "OR key IN ('python-sim-cache-index', 'bt-sim-cache-index', 'horizon-cache-index')"
)
DATABASE_FILES = (DATABASE, f"{DATABASE}-wal", f"{DATABASE}-shm", f"{DATABASE}-journal")
CREDENTIAL_FILES = tuple(
    f"credentials/{service}.{suffix}"
    for service in ("longport", "longbridge_client", "qq", "serverchan", "bark")
    for suffix in ("encrypted", "tmp")
)
EXPORT_DIRS = ("codex-exports", "agent-exports")


def _check_paths(directory: Path, files: tuple[str, ...], folders: tuple[str, ...]) -> None:
    for name in (*files, *folders):
        path = directory / name
        # An override may point at a directory shared with other applications.
        if path.resolve() != path or path.is_symlink() or path.is_junction():
            raise RuntimeError(f"清理路径经过符号链接或目录联接，请核对：{path}")
        if path.exists() and not (path.is_dir() if name in folders else path.is_file()):
            raise RuntimeError(f"清理路径的文件类型异常，请核对：{path}")


def clean_data(directory: Path, *, cache_only: bool, backtest_only: bool = False) -> str:
    directory = directory.resolve()
    if not directory.exists():
        return "没有找到本地数据目录。"

    only_db = cache_only or backtest_only
    files = DATABASE_FILES if only_db else (*DATABASE_FILES, *CREDENTIAL_FILES)
    folders = () if only_db else ("credentials", *EXPORT_DIRS)
    checked_files = ("instance.lock", *files)
    _check_paths(directory, checked_files, folders)
    if active_instance(directory) is not None:
        stop_desktop(directory)

    # Use the same lock as both the tray and headless entry points.
    with claim_instance(directory, 0) as maintenance:
        if maintenance is None:
            raise RuntimeError("SignalDesk 正在运行或启动，请退出后重试。")
        _check_paths(directory, checked_files, folders)
        if backtest_only:
            database = directory / DATABASE
            if not database.exists():
                return "没有找到本地数据库。"
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True)) as db, db:
                bar_count = db.execute(
                    "DELETE FROM bars WHERE source IN ('backtest-live-fwd-v3', 'backtest-demo')"
                ).rowcount
                sim_count = db.execute(_DELETE_SIM_CACHE_SQL).rowcount
                db.execute("INSERT INTO kv VALUES('simulation-generation','1') "
                           "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
            return (
                f"已清理 {bar_count:,} 条回测临时 K 线缓存与 {sim_count:,} 条仿真结果缓存，"
                "自选持仓、设置与实验账本记录已保留。"
            )
        if cache_only:
            database = directory / DATABASE
            if not database.exists():
                return "没有找到本地数据库。"
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True)) as db, db:
                bar_count = db.execute("DELETE FROM bars").rowcount
                sim_count = db.execute(_DELETE_SIM_CACHE_SQL).rowcount
                db.execute("INSERT INTO kv VALUES('simulation-generation','1') "
                           "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
            if sim_count:
                return f"已清理 {bar_count:,} 条 K 线缓存与 {sim_count:,} 条仿真结果缓存。下次实盘同步会重新拉取。"
            return f"已清理 {bar_count:,} 条 K 线缓存。下次实盘同步会重新拉取。"

        for name in files:
            (directory / name).unlink(missing_ok=True)
        for name in EXPORT_DIRS:
            path = directory / name
            if path.exists():
                shutil.rmtree(path)
        return "已重置本地数据。下次启动会重新创建数据库。"


def main() -> None:
    parser = argparse.ArgumentParser(description="清理 SignalDesk 本地数据")
    parser.add_argument(
        "mode", nargs="?", choices=(CACHE_MODE, BACKTEST_CACHE_MODE, FULL_MODE),
        help="cache 清理所有市场 K 线与仿真结果缓存，backtest-cache 仅清理回测临时 K 线与仿真结果缓存，all 重置数据库与凭据",
    )
    args = parser.parse_args()
    directory = data_directory().resolve()
    print(f"SignalDesk 数据目录\n{directory}\n")
    mode = args.mode
    try:
        if mode is None:
            print("1. 只清理全部 K 线与仿真结果缓存")
            print("2. 只清理回测临时 K 线与仿真结果缓存")
            print("3. 重置全部本地数据（不含项目内 strategies/ 策略脚本）")
            mode = {"1": CACHE_MODE, "2": BACKTEST_CACHE_MODE, "3": FULL_MODE}.get(
                input("请选择，直接回车取消：").strip()
            )
        if mode is None:
            print("已取消。")
            return
        cache_only = mode == CACHE_MODE
        backtest_only = mode == BACKTEST_CACHE_MODE
        if backtest_only:
            print(
                "将删除回测临时 K 线缓存（backtest-live-fwd-v3 / backtest-demo）及全部策略/脚本/多起点持久化仿真缓存。"
                "自选、持仓和实验记录本身保留。"
            )
        elif cache_only:
            print("将删除所有市场的本地 K 线缓存及仿真结果快照缓存。设定、持仓分类、自选和凭据会保留。")
        else:
            print("将删除数据库（包括设置、持仓分类、自选、实验账本、提醒记录和缓存）及券商与 QQ 凭据。")
        print("确认后会停止这个数据目录正在运行的 SignalDesk。")
        if input("输入 CLEAN 确认清理：").strip() != "CLEAN":
            print("已取消。")
            return
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        return

    try:
        print(clean_data(directory, cache_only=cache_only, backtest_only=backtest_only))
    except (OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"清理未完成。{error}\n")


if __name__ == "__main__":
    main()
