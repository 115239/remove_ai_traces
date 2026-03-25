#!/usr/bin/env python3
"""
清洗 JSONL 数据中的 Markdown AI 痕迹：
1. 删除 **text** 加粗标记 → text
2. 转换 ## / ### / #### 标题 → 一、/ 1. / (1) 中文编号格式
3. 删除 --- 分隔线
4. 保留 markdown 表格不动

适配 JSONL 格式，递归清洗所有字符串字段。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple


# ==================== 全局配置：修改输入输出路径 ====================
DEFAULT_INPUT_FILE = "datasets/gene_with_rubrics_clean.jsonl"
DEFAULT_OUTPUT_FILE = "datasets/gene_with_rubrics_clean_clean_markdown.jsonl"
# =================================================================


CHINESE_NUMBERS = [
    "一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
]


def to_chinese_number(n: int) -> str:
    """将数字转换为中文编号，支持超过20的数字"""
    if n <= 0:
        return "零"
    if n <= len(CHINESE_NUMBERS):
        return CHINESE_NUMBERS[n - 1]

    # 超过20的情况：使用中文数字组合（二十一、二十二...）
    tens = n // 10
    units = n % 10
    if tens <= 10:
        result = CHINESE_NUMBERS[tens - 1] + "十"
    else:
        result = to_chinese_number(tens) + "十"
    if units > 0:
        result += CHINESE_NUMBERS[units - 1]
    return result


@dataclass
class CleanStats:
    """详细统计信息"""
    bold: int = 0
    heading: int = 0
    hr: int = 0
    rows: int = 0
    changed_rows: int = 0
    errors: int = 0
    # 按字段统计
    field_stats: Dict[str, Dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))

    def to_dict(self) -> dict:
        return {
            "bold": self.bold,
            "heading": self.heading,
            "hr": self.hr,
            "rows": self.rows,
            "changed_rows": self.changed_rows,
            "errors": self.errors,
            "field_stats": dict(self.field_stats),
        }


def remove_bold(text: str) -> Tuple[str, int]:
    """删除 **text** 加粗标记"""
    # 修复：使用非贪婪匹配，处理跨行情况
    count = len(re.findall(r"\*\*[^*]+?\*\*", text, re.DOTALL))
    result = re.sub(r"\*\*([^*]+?)\*\*", r"\1", text, flags=re.DOTALL)
    return result, count


def find_table_regions(lines: List[str]) -> List[Tuple[int, int]]:
    """
    识别表格区域，返回 (start, end) 列表
    表格定义：连续多行以 | 开头和结尾的行
    """
    regions = []
    i = 0
    n = len(lines)

    while i < n:
        stripped = lines[i].strip()
        # 表格行特征：以 | 开头和结尾
        if stripped.startswith("|") and stripped.endswith("|"):
            start = i
            # 向前查找（允许中间有分隔行如 |---|）
            while i < n:
                line = lines[i].strip()
                if not line:
                    break
                # 表格行或分隔行
                if (line.startswith("|") and line.endswith("|")) or re.match(r"^\|[-:|\s]+\|$", line):
                    i += 1
                else:
                    break
            regions.append((start, i))
        else:
            i += 1

    return regions


def is_in_table(idx: int, table_regions: List[Tuple[int, int]]) -> bool:
    """检查给定行索引是否在表格区域内"""
    for start, end in table_regions:
        if start <= idx < end:
            return True
    return False


def convert_headings(text: str) -> Tuple[str, int]:
    """
    转换 markdown 标题为中文编号格式：
    - ## Title → 一、Title
    - ### Title → 1. Title
    - #### Title → (1) Title
    计数器在遇到上级标题时重置，且超过20时层级编号也相应变化
    """
    lines = text.split("\n")
    result_lines = []
    h2_count = 0
    h3_count = 0
    h4_count = 0
    total_converted = 0

    for line in lines:
        stripped = line.strip()
        converted = False

        # #### 标题（三级，必须先检查长的）
        m = re.match(r"^####\s+(.+)$", stripped)
        if m:
            h4_count += 1
            total_converted += 1
            title = m.group(1)
            # 如果标题已有数字编号开头（如 "1. xxx"），去掉原编号再加新编号
            title = re.sub(r"^\d+[\.\、\)\）]\s*", "", title)
            result_lines.append(f"({h4_count}) {title}")
            converted = True

        # ### 标题（二级）
        if not converted:
            m = re.match(r"^###\s+(.+)$", stripped)
            if m:
                h3_count += 1
                h4_count = 0  # 重置下级计数器
                total_converted += 1
                title = m.group(1)
                title = re.sub(r"^\d+[\.\、\)\）]\s*", "", title)
                result_lines.append(f"{h3_count}. {title}")
                converted = True

        # ## 标题（一级）
        if not converted:
            m = re.match(r"^##\s+(.+)$", stripped)
            if m:
                h2_count += 1
                h3_count = 0  # 重置下级计数器
                h4_count = 0
                total_converted += 1
                title = m.group(1)
                title = re.sub(r"^\d+[\.\、\)\）]\s*", "", title)
                num = to_chinese_number(h2_count)
                result_lines.append(f"{num}、{title}")
                converted = True

        # # 标题（单个井号，直接去掉 # 保留原文）
        if not converted:
            m = re.match(r"^#\s+(.+)$", stripped)
            if m:
                total_converted += 1
                result_lines.append(m.group(1))
                converted = True

        if not converted:
            result_lines.append(line)

    return "\n".join(result_lines), total_converted


def remove_hr(text: str) -> Tuple[str, int]:
    """删除 --- 分隔线（独立成行的，且不在表格上下文中）"""
    lines = text.split("\n")
    table_regions = find_table_regions(lines)
    result_lines = []
    count = 0

    for i, line in enumerate(lines):
        stripped = line.strip()
        # 仅匹配独立的 --- 分隔线（3个以上连续减号，非表格分隔行）
        if re.match(r"^-{3,}$", stripped) and not is_in_table(i, table_regions):
            count += 1
            # 删除该行（不添加到结果）
            continue
        result_lines.append(line)

    return "\n".join(result_lines), count


def clean_text(text: str) -> Tuple[str, Dict[str, int]]:
    """对单个文本字段执行全部清洗规则"""
    stats = {"bold": 0, "heading": 0, "hr": 0}

    text, n = remove_bold(text)
    stats["bold"] = n

    text, n = convert_headings(text)
    stats["heading"] = n

    text, n = remove_hr(text)
    stats["hr"] = n

    return text, stats


def recursive_clean(obj: Any, stats: CleanStats, field_path: str = "", changed_fields: Dict[str, Dict[str, int]] = None) -> Any:
    """
    递归清洗所有字符串字段

    Args:
        obj: 要清洗的对象（dict, list, str 或其他）
        stats: 统计信息
        field_path: 当前字段路径，用于统计
        changed_fields: 记录被修改的字段路径

    Returns:
        清洗后的对象
    """
    if changed_fields is None:
        changed_fields = {}

    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            new_path = f"{field_path}.{key}" if field_path else key
            result[key] = recursive_clean(value, stats, new_path, changed_fields)
        return result

    elif isinstance(obj, list):
        return [recursive_clean(item, stats, field_path, changed_fields) for item in obj]

    elif isinstance(obj, str):
        cleaned, field_stats = clean_text(obj)
        if cleaned != obj:
            # 记录该字段的修改
            for stat_name, count in field_stats.items():
                if count > 0:
                    changed_fields[field_path] = changed_fields.get(field_path, {})
                    changed_fields[field_path][stat_name] = changed_fields[field_path].get(stat_name, 0) + count
                    stats.field_stats[field_path][stat_name] += count
            return cleaned
        return obj

    else:
        return obj


def process_file(input_path: Path, output_path: Path, dry_run: bool = False) -> CleanStats:
    """
    处理单个 JSONL 文件

    Args:
        input_path: 输入文件路径
        output_path: 输出文件路径
        dry_run: 如果为 True，不实际写入文件

    Returns:
        统计信息
    """
    stats = CleanStats()
    results = []
    changed_rows_detail = []  # 记录哪些行被修改

    # 检查输入文件是否存在
    if not input_path.exists():
        print(f"[错误] 输入文件不存在: {input_path}", file=sys.stderr)
        stats.errors += 1
        return stats

    try:
        with open(input_path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue

                stats.rows += 1

                try:
                    item = json.loads(line)
                except json.JSONDecodeError as e:
                    print(f"[错误] 第 {line_no} 行 JSON 解析失败: {e}", file=sys.stderr)
                    stats.errors += 1
                    continue

                # 递归清洗所有字符串字段
                changed_fields = {}
                item = recursive_clean(item, stats, "", changed_fields)

                if changed_fields:
                    stats.changed_rows += 1
                    changed_rows_detail.append({
                        "line": line_no,
                        "fields": changed_fields,
                    })

                    # 累积到总统计
                    for field_path, field_stat in changed_fields.items():
                        for stat_name, count in field_stat.items():
                            setattr(stats, stat_name, getattr(stats, stat_name) + count)

                results.append(item)

    except UnicodeDecodeError as e:
        print(f"[错误] 文件编码错误: {e}", file=sys.stderr)
        stats.errors += 1
        return stats
    except Exception as e:
        print(f"[错误] 读取文件时发生错误: {e}", file=sys.stderr)
        stats.errors += 1
        return stats

    # 写入输出文件（如果不是 dry-run）
    if not dry_run:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                for item in results:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[错误] 写入文件时发生错误: {e}", file=sys.stderr)
            stats.errors += 1
            return stats

    # 打印详细报告
    print(f"\n{'=' * 60}")
    mode_str = "[DRY-RUN 模式]" if dry_run else ""
    print(f"处理文件: {input_path} {mode_str}")
    print(f"{'=' * 60}")
    print(f"总行数: {stats.rows}")
    print(f"修改行数: {stats.changed_rows}")
    print(f"错误数: {stats.errors}")
    print(f"\n清洗统计:")
    print(f"  - 删除加粗: {stats.bold} 处")
    print(f"  - 转换标题: {stats.heading} 处")
    print(f"  - 删除分隔线: {stats.hr} 处")

    if stats.changed_rows > 0:
        print(f"\n被修改的行号（前10个）: ", end="")
        preview = [str(r['line']) for r in changed_rows_detail[:10]]
        print(", ".join(preview), end="")
        if len(changed_rows_detail) > 10:
            print(f" ... (共 {len(changed_rows_detail)} 个)")
        else:
            print()

        # 按字段统计（显示前10个被修改最多的字段）
        if stats.field_stats:
            print(f"\n字段修改统计（前10）:")
            sorted_fields = sorted(
                stats.field_stats.items(),
                key=lambda x: sum(x[1].values()),
                reverse=True
            )[:10]
            for field_path, field_stat in sorted_fields:
                total = sum(field_stat.values())
                detail = ", ".join([f"{k}={v}" for k, v in field_stat.items()])
                print(f"  - {field_path}: {total} 处 ({detail})")

    if not dry_run and stats.errors == 0:
        print(f"\n输出文件: {output_path}")

    return stats


def parse_args() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="清洗 JSONL 数据中的 Markdown AI 痕迹",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""
示例:
  %(prog)s                    # 使用默认路径
  %(prog)s input.jsonl output.jsonl
  %(prog)s --dry-run          # 预览默认路径的改动
        """
    )
    parser.add_argument(
        "input",
        type=str,
        nargs="?",
        default=None,
        help=f"输入 JSONL 文件路径（默认: {DEFAULT_INPUT_FILE}）"
    )
    parser.add_argument(
        "output",
        type=str,
        nargs="?",
        default=None,
        help=f"输出 JSONL 文件路径（默认: {DEFAULT_OUTPUT_FILE}）"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅分析并打印统计信息，不写入文件"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # 使用命令行参数或默认配置
    input_path = Path(args.input) if args.input else Path(DEFAULT_INPUT_FILE)
    output_path = Path(args.output) if args.output else Path(DEFAULT_OUTPUT_FILE)

    # 处理文件
    stats = process_file(input_path, output_path, dry_run=args.dry_run)

    # 如果有错误，返回非零退出码
    if stats.errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
