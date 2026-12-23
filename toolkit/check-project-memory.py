"""Resolve one project memory scope before using its notes."""

import argparse
import json
from pathlib import Path


MEMORY_DIR = Path("0_协同工作区") / "3_记忆"


def resolve(project_root, project_key, fiscal_year, business_line):
    root = project_root.resolve(strict=True)
    memory = (root / MEMORY_DIR).resolve(strict=True)
    if not memory.is_relative_to(root):
        raise ValueError("项目记忆目录越出项目根")

    scope_file = (memory / "scope.json").resolve(strict=True)
    if not scope_file.is_relative_to(memory):
        raise ValueError("记忆登记文件越出项目记忆目录")
    scope = json.loads(scope_file.read_text(encoding="utf-8-sig"))
    if scope["project_key"] != project_key or scope["business_line"] != business_line:
        raise ValueError("项目标识或业务类型不匹配")

    period_scope = scope["periods"].get(fiscal_year)
    if period_scope is None:
        raise ValueError("期间未登记")
    if "identity_file" in scope:
        identity_file = (root / scope["identity_file"]).resolve(strict=True)
        if not identity_file.is_relative_to(root):
            raise ValueError("项目身份文件越出项目根")
        identity = json.loads(identity_file.read_text(encoding="utf-8-sig"))
        if identity["project_id"] != project_key or identity["period"] != period_scope["identity_period"]:
            raise ValueError("项目身份文件的项目编号或期间与记忆登记不一致")
    if "work_folder" in period_scope:
        work_folder = (root / period_scope["work_folder"]).resolve(strict=True)
        if not work_folder.is_dir() or not work_folder.is_relative_to(root):
            raise ValueError("本期财务报表审计目录无效")

    index = (memory / period_scope["index"]).resolve(strict=True)
    if not index.is_file() or not index.is_relative_to(memory):
        raise ValueError("记忆索引越出项目记忆目录")
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--year", required=True)
    parser.add_argument("--business-line", required=True)
    args = parser.parse_args()
    try:
        index = resolve(args.root, args.project, args.year, args.business_line)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"拒绝读取项目记忆：{exc}\n")
    print(index)


if __name__ == "__main__":
    main()
