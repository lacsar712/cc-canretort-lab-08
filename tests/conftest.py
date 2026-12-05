# -*- coding: utf-8 -*-
"""pytest 引导（CR-F08 收口）。

- 保证 backend/ 在 sys.path（测试文件自身也会插入，这里兜底从任意 cwd 运行）；
- 为整目录运行提供一个可写的临时 CANRETORT_DATA（尊重外部已注入的环境变量，
  例如容器里的 /data）。三个 test_cr_f08_pub_* 红档各自用 monkeypatch 把
  db.DATA/db.DB_PATH 隔离到 tmp_path，不受此默认值影响。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

os.environ.setdefault("CANRETORT_DATA", tempfile.mkdtemp(prefix="canretort_pytest_"))
