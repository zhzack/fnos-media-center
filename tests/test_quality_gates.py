"""Tests for M1 file size whitelist gate and module boundary AST gate."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_repo_passes_file_size_and_module_boundary_gates() -> None:
    size_gate = _load("check_file_size", "scripts/check_file_size.py")
    boundary_gate = _load("check_module_boundaries", "scripts/check_module_boundaries.py")

    errors, _ = size_gate.check(REPO_ROOT, REPO_ROOT / "scripts" / "file_size_baseline.json")
    assert errors == []
    assert boundary_gate.check(REPO_ROOT) == []


def test_file_size_gate_enforces_only_down_never_up(tmp_path: Path) -> None:
    size_gate = _load("check_file_size_tmp", "scripts/check_file_size.py")

    (tmp_path / "apps").mkdir()
    legacy = tmp_path / "apps" / "legacy.py"
    legacy.write_text("x = 1\n" * 650, encoding="utf-8")

    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(json.dumps({"apps/legacy.py": 650}), encoding="utf-8")

    # 1. 基线持平 -> 通过
    errors, _ = size_gate.check(tmp_path, baseline_file)
    assert errors == []

    # 2. 基线文件缩减 -> 通过并提示
    legacy.write_text("x = 1\n" * 620, encoding="utf-8")
    errors, notices = size_gate.check(tmp_path, baseline_file)
    assert errors == []
    assert any("行数已下降" in n for n in notices)

    # 3. 基线文件膨胀 -> 失败
    legacy.write_text("x = 1\n" * 651, encoding="utf-8")
    errors, _ = size_gate.check(tmp_path, baseline_file)
    assert len(errors) == 1 and "继续膨胀" in errors[0]

    # 4. 恢复基线，新增超限 .vue -> 失败
    legacy.write_text("x = 1\n" * 650, encoding="utf-8")
    new_vue = tmp_path / "apps" / "NewBig.vue"
    new_vue.write_text("<template><div/></template>\n" * 505, encoding="utf-8")
    errors, _ = size_gate.check(tmp_path, baseline_file)
    assert len(errors) == 1 and "NewBig.vue" in errors[0]


def test_module_boundary_gate_blocks_illegal_imports_and_bare_except(tmp_path: Path) -> None:
    boundary_gate = _load("check_module_boundaries_tmp", "scripts/check_module_boundaries.py")

    pkg_dir = tmp_path / "packages" / "media_core"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "bad.py").write_text("from spatial_album import store\n", encoding="utf-8")

    album_pkg = tmp_path / "apps" / "album" / "app" / "server" / "spatial_album"
    (album_pkg / "photo").mkdir(parents=True)
    (album_pkg / "cinema").mkdir(parents=True)

    # 允许导入其它域的 contract 与 platform
    (album_pkg / "photo" / "good.py").write_text(
        "from spatial_album.cinema.contract import CinemaQuery\n"
        "from spatial_album.platform import get_request_id\n",
        encoding="utf-8",
    )
    # 禁止直接导入其它域内部模块 + 禁止裸 except Exception: pass
    (album_pkg / "photo" / "bad.py").write_text(
        "from spatial_album.cinema import repo\n"
        "from ..cinema.service import MovieSvc\n"
        "def f():\n"
        "    try:\n"
        "        return 1\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )

    problems = boundary_gate.check(tmp_path)
    assert any("packages/media_core/bad.py" in p for p in problems)
    assert any("photo/bad.py:1" in p for p in problems)
    assert any("photo/bad.py:2" in p for p in problems)
    assert any("photo/bad.py:6" in p for p in problems)
    assert not any("photo/good.py" in p for p in problems)


def test_frontend_boundary_gate_blocks_cross_domain_and_design_to_domain_imports(tmp_path: Path) -> None:
    boundary_gate = _load("check_module_boundaries_fe_tmp", "scripts/check_module_boundaries.py")
    fe_src = tmp_path / "apps" / "album" / "frontend" / "src"
    (fe_src / "domains" / "cinema" / "composables").mkdir(parents=True)
    (fe_src / "domains" / "photo").mkdir(parents=True)
    (fe_src / "design" / "patterns").mkdir(parents=True)

    (fe_src / "domains" / "cinema" / "composables" / "good.ts").write_text(
        "import PageHeader from '@/design/patterns/PageHeader.vue';\n"
        "import { foo } from './other';\n",
        encoding="utf-8",
    )
    (fe_src / "domains" / "cinema" / "composables" / "bad.ts").write_text(
        "import { p } from '@/domains/photo/store';\n"
        "import { q } from '../../photo/api';\n",
        encoding="utf-8",
    )
    (fe_src / "design" / "patterns" / "BadCard.vue").write_text(
        "<script setup lang=\"ts\">\n"
        "import { x } from '../../domains/cinema/composables/good';\n"
        "</script>\n",
        encoding="utf-8",
    )

    problems = boundary_gate.check(tmp_path)
    assert any("domains/cinema/composables/bad.ts:1" in p for p in problems)
    assert any("domains/cinema/composables/bad.ts:2" in p for p in problems)
    assert any("design/patterns/BadCard.vue:2" in p for p in problems)
    assert not any("domains/cinema/composables/good.ts" in p for p in problems)
