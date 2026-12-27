"""去重与旧库迁移测试（使用临时数据库，不碰真实 data/history.db）。

验证:
  1. 旧版表结构（无 hash 列 + 完全重复行）连接时自动迁移: 回填 hash、合并重复
  2. 相同语言对+相同源文重复 add → 只有一条，且字段更新为最新
  3. 不同源文互不影响
"""
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import history

# 重定向到临时库
TEST_DB = ROOT / "data" / "history-dedup-test.db"
if TEST_DB.exists():
    TEST_DB.unlink()
history.DB_PATH = TEST_DB

# ---- 1. 伪造旧版数据库：无 hash 列，含两条完全重复的记录 ----
con = sqlite3.connect(TEST_DB)
con.execute(
    """CREATE TABLE records (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           created TEXT NOT NULL,
           direction TEXT NOT NULL,
           source TEXT NOT NULL,
           target TEXT NOT NULL,
           segments INTEGER NOT NULL,
           elapsed REAL NOT NULL,
           status TEXT NOT NULL
       )"""
)
old = (
    "2026-11-28 10:00:00",
    "英文 → 中文",
    "The old duplicated text.",
    "旧重复文本。",
    1,
    0.5,
    "完成",
)
con.execute(
    "INSERT INTO records (created, direction, source, target, segments, elapsed, status)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)",
    old,
)
con.execute(
    "INSERT INTO records (created, direction, source, target, segments, elapsed, status)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)",
    old,
)
con.commit()
con.close()

# 触发迁移
recs = history.search()
assert len(recs) == 1, f"重复记录未合并: {len(recs)} 条"
assert recs[0]["hash"], "hash 未回填"
print("[1] 旧库迁移 OK: 2 条重复合并为 1 条, hash 已回填")

# ---- 2. 相同内容重复 add → 原地更新 ----
r1 = history.add(
    direction="英文 → 中文",
    source="Hello dedup world.",
    target="第一次的译文",
    segments=1,
    elapsed=0.1,
    status="完成",
)
r2 = history.add(
    direction="英文 → 中文",
    source="Hello dedup world.",
    target="第二次的译文",
    segments=2,
    elapsed=0.3,
    status="已中断",
)
assert r1 == r2, f"重复翻译产生了新记录: {r1} vs {r2}"
recs = history.search("Hello dedup world")
assert len(recs) == 1, f"应有 1 条, 实际 {len(recs)} 条"
assert recs[0]["target"] == "第二次的译文", recs[0]["target"]
assert recs[0]["status"] == "已中断", recs[0]["status"]
assert recs[0]["segments"] == 2
print("[2] 去重 OK: 同文重翻原地更新 (id 不变, 译文/状态/段数已刷新)")

# ---- 3. 不同源文互不影响 ----
r3 = history.add(
    direction="英文 → 中文",
    source="Different text entirely.",
    target="另一条",
    segments=1,
    elapsed=0.1,
    status="完成",
)
assert r3 != r1
# 迁移保留的旧记录 1 条 + "Hello dedup world" 1 条 + "Different text" 1 条
assert len(history.search()) == 3, len(history.search())
print("[3] 不同源文各自成条 OK (库内共 3 条)")

# 清理
TEST_DB.unlink()
print("去重/迁移测试通过 [OK]")
