"""测试公共工具：定位仓库根目录、读取 fixtures / tasks。"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

FIXTURES = os.path.join(ROOT, "fixtures")
TASKS_JSON = os.path.join(ROOT, "tasks", "tasks.json")
SAMPLES = os.path.join(ROOT, "eval", "samples")


def load_json(*parts: str):
    path = os.path.join(ROOT, *parts)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_fixture(rel: str) -> dict:
    with open(os.path.join(FIXTURES, rel), encoding="utf-8") as f:
        return json.load(f)


def fixture_pairs() -> list[dict]:
    return load_json("fixtures", "index.json")["pairs"]


def load_tasks() -> list[dict]:
    return load_json("tasks", "tasks.json")["tasks"]
