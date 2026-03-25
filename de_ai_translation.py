#!/usr/bin/env python3
"""JSONL文本去AI痕迹润色脚本。

核心功能：对JSONL中指定字段的文本进行去AI痕迹润色（三轮改写法）
可选功能：通过开关启用SP(System Prompt)专项处理

输出：
  - {output_file}          — 润色后的数据
  - {output_file}_report.json — 统计报告
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from openai import OpenAI
from config import config

# ════════════════════════════════════════════════════════════════
# 全局配置
# ════════════════════════════════════════════════════════════════

# 输入输出文件路径
INPUT_FILE = "datasets/input.jsonl"
OUTPUT_FILE = "datasets/output.jsonl"

# 要润色的目标字段名（JSONL每行JSON的顶层字段）
TARGET_FIELD = "text"

# 是否启用SP处理（需要数据含conversations结构且有system角色）
ENABLE_SP_PROCESSING = False

# 检测模式开关：True=先检测再重写，False=全量重写
CHECK_BEFORE_REWRITE = True

# ════════════════════════════════════════════════════════════════
# 内部配置
# ════════════════════════════════════════════════════════════════

CONFIG = {
    "model": config.MODEL,
    "temperature": 0.3,
    "max_tokens": 16096,
    "max_retries": 3,
    "api_timeout": 120,
    "max_workers": config.WORKERS,
}

_active_calls = 0
_active_calls_lock = threading.Lock()
_write_lock = threading.Lock()

# ════════════════════════════════════════════════════════════════
# AI痕迹正则（用于SP处理）
# ════════════════════════════════════════════════════════════════

AI_TRACE_PATTERNS = [
    re.compile(r"[（(]注意[：:].*(?:边框|绘制|分隔|格式)[）)]?"),
    re.compile(r"自定义编号格式"),
    re.compile(r"(?:一级|二级)(?:列表|编号|标题).*用.*[（(]"),
    re.compile(r"表头和数据行之间.*(?:双线|分隔)"),
    re.compile(r"输出语气保持"),
    re.compile(r"(?:边框|表格线)请使用.*(?:\+|[\-\—]|[=＝]|[|｜]).*绘制"),
    re.compile(r"[（(].*(?:务必|必须|请确保).*(?:格式|编号|排版|缩进).*[）)]"),
]

AI_TRACE_KEYWORDS = [
    "核心指令", "格式约束",
    "请严格按照以下格式", "请按如下格式输出",
    "请务必确保", "输出需满足以下约束",
    "输出约束",
]

AI_TRACE_COMBO_PATTERNS = [
    re.compile(r"约束条件.*(?:格式|输出|编号|排版)"),
    re.compile(r"(?:格式|输出|编号|排版).*约束条件"),
]

# ════════════════════════════════════════════════════════════════
# SP专项问题检测
# ════════════════════════════════════════════════════════════════

SP_ISSUE_PATTERNS = {
    "subjective": [
        re.compile(r"通俗、专业且流畅"),
        re.compile(r"用通俗.*语言"),
        re.compile(r"[用以].*专业.*语言"),
        re.compile(r"[用以].*流畅.*语言"),
        re.compile(r"(?:高质量|高水平|高水准).*回答"),
        re.compile(r"(?:优质|优秀|卓越).*解答"),
        re.compile(r"深入浅出"),
        re.compile(r"通俗易懂"),
        re.compile(r"专业且详细"),
        re.compile(r"详尽.*分析"),
        re.compile(r"精准.*解读"),
    ],
    "vague_description": [
        re.compile(r"针对.*提供.*专业.*(?:咨询|解答|回答|建议)"),
        re.compile(r"(?:提供|给予|给出).*专业.*(?:咨询|解答|回答|建议)"),
        re.compile(r"提供.*(?:医学|法律|技术|专业).*咨询"),
        re.compile(r"解答.*(?:问题|疑问|困惑)"),
        re.compile(r"为用户.*(?:服务|解答|咨询)"),
        re.compile(r"(?:帮助|协助).*用户.*(?:理解|解决|分析)"),
    ],
    "missing_subject": [
        re.compile(r"^[特别|很|非常|比较].*较真"),
        re.compile(r"^[特别|很|非常|比较].*爱纠正"),
        re.compile(r"^[习惯|善于|喜欢].*用.*方式"),
        re.compile(r"^不说废话"),
        re.compile(r"^直奔主题"),
        re.compile(r"^擅长.*[。，]$"),
        re.compile(r"^具备.*能力[。，]$"),
        re.compile(r"^注重.*细节[。，]$"),
        re.compile(r"[。；]\s*特别较真"),
        re.compile(r"[。；]\s*爱纠正"),
        re.compile(r"[。；]\s*习惯用"),
    ],
    "mechanical": [
        re.compile(r"任务指令[：:]"),
        re.compile(r"角色设定[：:]"),
        re.compile(r"输出要求[：:]"),
        re.compile(r"(?:输入|输出|任务).{0,5}要求[：:]"),
        re.compile(r"(?:解折|分析|处理).*文本"),
        re.compile(r"按.*维度提取"),
        re.compile(r"严格溯源"),
        re.compile(r"提取项需"),
        re.compile(r"遵循.*原则"),
        re.compile(r"(?:务必|必须|严格).*(?:按照|遵循|依据|基于)"),
        re.compile(r"(?:所有|全部|一切).*(?:需|必须|应当|应该)"),
    ],
    "refusal_phrase": [
        re.compile(r"(?:请|应当|应该|务必).*(?:直接告知|明确告知|直接说明|明确说明).*(?:无法回答|不能回答|无法提供|不能提供)"),
        re.compile(r"(?:无法回答|不能回答|无法提供|不能提供).*(?:不要|切勿|请勿).*(?:编造|推测|猜测|臆测|虚构)"),
        re.compile(r"(?:不要|切勿|请勿).*(?:编造|推测|猜测|臆测|虚构).*(?:相关内容|任何内容|任何信息)"),
        re.compile(r"(?:若|如果|如).*缺乏.*(?:足够|必要|充分).*(?:信息|资料|依据|上下文)"),
        re.compile(r"(?:请|应当|应该|务必).*承认.*(?:无法|不能).*回答"),
    ],
}

SP_QUALITY_RULES = {
    "min_length": 20,
    "max_subjective_words": 2,
}

# ════════════════════════════════════════════════════════════════
# API 调用
# ════════════════════════════════════════════════════════════════

def get_client() -> OpenAI:
    config.validate_openrouter()
    return OpenAI(
        api_key=config.OPENROUTER_API_KEY,
        base_url=config.OPENROUTER_BASE_URL,
    )


def call_llm(client: OpenAI, messages: list[dict], tag: str = "") -> str:
    global _active_calls
    for attempt in range(CONFIG["max_retries"]):
        with _active_calls_lock:
            _active_calls += 1
        try:
            resp = client.chat.completions.create(
                model=CONFIG["model"],
                messages=messages,
                temperature=CONFIG["temperature"],
                max_tokens=CONFIG["max_tokens"],
                timeout=CONFIG["api_timeout"],
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            wait = 2 ** attempt
            print(f"  [WARN] {tag} attempt {attempt+1} failed: {e}, retry in {wait}s")
            time.sleep(wait)
        finally:
            with _active_calls_lock:
                _active_calls -= 1
    print(f"  [ERROR] {tag} all retries exhausted")
    return ""


# ════════════════════════════════════════════════════════════════
# 核心润色函数：三轮改写去AI痕迹
# ════════════════════════════════════════════════════════════════

def llm_humanize_text(client: OpenAI, text: str, entry_id: str) -> str:
    """对一段文本进行去AI痕迹润色，采用三轮改写策略（合并为一次调用）。"""
    if not text.strip():
        return text

    prompt = f"""请对以下文本进行去AI痕迹润色，使其读起来更像人类自然写作。请依次完成三个阶段的改写，最终只输出改写后的文本，不要解释。

## 第一阶段：替换AI高频词汇
替换以下类型的词汇为更自然的表达：
- 英文AI高频词（如出现）：delve, tapestry, landscape, pivotal, underscore, testament, intricate, meticulous, nuanced, multifaceted, embark, leverage, navigate, resonate, illuminate, showcase, robust, holistic, comprehensive, innovative, dynamic, seamless, cutting-edge
- 中文AI高频词：深入探讨、至关重要、多维度、赋能、全方位、深度解析、一文读懂、底层逻辑、顶层设计、链路、抓手、颗粒度、对齐、拉通、沉淀、打法、心智、势能、长尾、闭环
- 过度使用的过渡词：此外、Furthermore、Moreover、Additionally、值得注意的是、综上所述、总而言之
- 主观堆砌词：深入浅出、通俗易懂、详尽、精准、全面、系统性

## 第二阶段：打破AI句式结构
- 平行否定句式（"不是X，而是Y"）→ 改为更自然的转折
- 三连排比（三个并列短语/句子）→ 拆分或减少为两个
- 过度使用破折号（——）→ 改用逗号、括号或分句
- 反问+自答套路 → 改为直接陈述
- 镜像对称结构 → 打破对称，增加变化
- 过于工整的总结段 → 留一些松散感，不要每段都有完美收尾
- "让我们来看看"、"接下来"、"首先...其次...最后" → 减少程式化过渡

## 第三阶段：增加人味
- 句子长短交错，不要每句都差不多长
- 偶尔用口语化表达（"说白了"、"其实"、"换句话说"）
- 可以有不完美的思路转折，不必每句都逻辑严密衔接
- 保留作者的主观立场和个人色彩，不要过度中立
- 具体的例子和细节优于抽象概括

## 硬性要求
- 严格保留原文的所有事实信息、数据、专有名词、表格结构，不得增加、删除或篡改任何实质内容
- 不要凭空编造原文没有的信息，不要把其他内容混入
- 原文有几个要点，输出就保留几个要点，不要合并或拆分
- 保持原文的语言（中文/英文），不要混杂
- 不要添加任何解释、标记或元信息
- 直接输出润色后的文本

原文：
{text}"""

    result = call_llm(client, [{"role": "user", "content": prompt}], tag=f"humanize_{entry_id}")
    return result if result else text


# ════════════════════════════════════════════════════════════════
# SP检测与重写函数
# ════════════════════════════════════════════════════════════════

def check_sp_issues(system_content: str) -> dict[str, list[str]]:
    """检查system prompt存在的专项问题。"""
    issues = []
    details = []

    subjective_matches = [p for p in SP_ISSUE_PATTERNS["subjective"] if p.search(system_content)]
    if subjective_matches:
        issues.append("subjective")
        details.append(f"表述主观: 包含主观评价词({len(subjective_matches)}处)")

    if len(system_content.strip()) < SP_QUALITY_RULES["min_length"]:
        issues.append("vague")
        details.append(f"描述过少: 仅{len(system_content.strip())}字，缺乏实质约束")
    else:
        vague_matches = [p for p in SP_ISSUE_PATTERNS["vague_description"] if p.search(system_content)]
        if vague_matches and len(system_content.strip()) < 50:
            issues.append("vague")
            details.append("描述笼统: 缺乏具体约束，意义不大")

    missing_subject_matches = [p for p in SP_ISSUE_PATTERNS["missing_subject"] if p.search(system_content)]
    if missing_subject_matches:
        issues.append("missing_subject")
        details.append(f"主语缺失: 存在不完整句式({len(missing_subject_matches)}处)")

    mechanical_matches = [p for p in SP_ISSUE_PATTERNS["mechanical"] if p.search(system_content)]
    if mechanical_matches:
        issues.append("mechanical")
        details.append(f"机械化表述: 存在AI模板痕迹({len(mechanical_matches)}处)")

    refusal_matches = [p for p in SP_ISSUE_PATTERNS["refusal_phrase"] if p.search(system_content)]
    if refusal_matches:
        issues.append("refusal_phrase")
        details.append(f"过度强调拒绝: 包含'无法回答/不要编造'类表述({len(refusal_matches)}处)")

    return {"issues": issues, "details": details}


def llm_rewrite_system_prompt(client: OpenAI, system_content: str, domain: str, issues: list[str], entry_id: str) -> str:
    """LLM重写有问题的system prompt。"""
    issues_text = "\n".join(f"- {i}" for i in issues)

    has_refusal_issue = any("无法回答/不要编造" in i for i in issues)
    refusal_guidance = """
- 对于"无法回答"类表述：改为鼓励诚实回答的正面表述，如"基于已有信息回答"、"不确定时说明局限性"，避免机械重复"不要编造""" if has_refusal_issue else ""

    prompt = f"""请重写以下system prompt，解决检测到的问题。

检测到的问题：
{issues_text}

重写要求：
1. 保留原有的核心角色设定和关键约束
2. 去除所有AI模板痕迹（"推理焦点"、"核心推理类型"、"策略要求"、"分析要求"等）
3. 去除四段式结构（任务场景—推理焦点—策略—要求），改为自然流畅的指令
4. 语言简洁直接，像产品经理写的系统指令，不像AI生成的spec文档
5. 控制在30-120字以内（原文如果有有价值的具体约束可以适当放宽）
6. 去除"严格遵循"、"务必"、"绝对禁止"等过于命令式的用语，改为自然表述
7. 避免"你是一位资深/专业XX专家"的套路开头，可以用更自然的方式设定角色
8. 如果原文有截断，补全使其完整
9. 直接输出重写后的system prompt，不要加任何解释或标记

额外要求：
- 避免"通俗、专业、流畅"等主观评价词，改为具体的行为描述
- 避免笼统描述（如"提供专业咨询"），改为具体做什么
- 确保句式完整，主语明确
- 避免"任务指令:"、"角色设定:"等机械标签{refusal_guidance}

数据域：{domain}

原始System prompt：
{system_content}"""

    result = call_llm(client, [{"role": "user", "content": prompt}], tag=f"sp_rewrite_{entry_id}")
    return result if result else system_content


# ════════════════════════════════════════════════════════════════
# 单条数据处理
# ════════════════════════════════════════════════════════════════

def process_entry(
    client: OpenAI,
    entry: dict[str, Any],
    target_field: str,
    enable_sp: bool,
    dry_run: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """处理单条数据，返回 (处理后的数据, 处理记录)。"""
    entry_id = str(entry.get("id", "unknown"))
    record = {"id": entry_id, "issues": [], "actions": []}
    cleaned = copy.deepcopy(entry)

    # ── 路径A：通用文本润色 ──
    original_text = cleaned.get(target_field, "")
    if original_text and original_text.strip():
        if dry_run:
            record["issues"].append({
                "type": "text_humanize_planned",
                "field": target_field,
                "snippet": original_text[:120],
            })
        else:
            rewritten = llm_humanize_text(client, original_text, entry_id)
            if CHECK_BEFORE_REWRITE:
                if rewritten != original_text:
                    cleaned[target_field] = rewritten
                    record["issues"].append({
                        "type": "text_humanized",
                        "field": target_field,
                        "snippet": original_text[:120],
                    })
                    record["actions"].append(f"HUMANIZED_{target_field}")
            else:
                cleaned[target_field] = rewritten
                if rewritten != original_text:
                    record["issues"].append({
                        "type": "text_humanized",
                        "field": target_field,
                        "snippet": original_text[:120],
                    })
                record["actions"].append(f"FORCED_HUMANIZE_{target_field}")

    # ── 路径B：SP处理（可选） ──
    if enable_sp:
        conversations = cleaned.get("conversations", [])
        domain = "generic"

        for i, msg in enumerate(conversations):
            if msg.get("role") != "system":
                continue
            sp_content = msg["content"]
            if not sp_content.strip():
                continue

            sp_check = check_sp_issues(sp_content)
            has_issues = bool(sp_check["issues"])

            if dry_run:
                record["issues"].append({
                    "type": f"sp_issues_{','.join(sp_check['issues'])}" if sp_check["issues"] else "sp_rewrite_planned",
                    "msg_index": i,
                    "snippet": sp_content[:120],
                })
                continue

            if CHECK_BEFORE_REWRITE and not has_issues:
                continue

            rewrite_issues = sp_check["details"] if has_issues else ["自然化润色：保持核心约束，去模板化表达"]
            rewritten = llm_rewrite_system_prompt(client, sp_content, domain, rewrite_issues, entry_id)
            conversations[i]["content"] = rewritten
            if rewritten != sp_content or sp_check["issues"]:
                record["issues"].append({
                    "type": f"sp_rewrite_{','.join(sp_check['issues']) if sp_check['issues'] else 'general'}",
                    "msg_index": i,
                    "snippet": sp_content[:120],
                })
                record["actions"].append(f"REWRITTEN_SP@msg{i}")

        cleaned["conversations"] = conversations

    return cleaned, record


# ════════════════════════════════════════════════════════════════
# 文件处理
# ════════════════════════════════════════════════════════════════

def process_file(
    client: OpenAI,
    input_path: Path,
    output_path: Path,
    target_field: str,
    enable_sp: bool,
    dry_run: bool,
) -> tuple[Counter, list[dict]]:
    """处理单个JSONL文件。"""
    stats: Counter = Counter()
    records: list[dict] = []
    results: list[dict] = []

    entries = []
    with input_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                stats["json_error"] += 1

    stats["total"] = len(entries)
    print(f"\n  处理 {input_path} ({len(entries)} 条)...")

    def _process_one(entry):
        return process_entry(client, entry, target_field, enable_sp, dry_run)

    with ThreadPoolExecutor(max_workers=CONFIG["max_workers"]) as executor:
        futures = [executor.submit(_process_one, e) for e in entries]
        for fut in futures:
            try:
                cleaned, record = fut.result()
                records.append(record)
                if record["actions"]:
                    stats["modified"] += 1
                else:
                    stats["unchanged"] += 1
                results.append(cleaned)

                for issue in record["issues"]:
                    stats[f"issue_{issue['type']}"] += 1

            except Exception as e:
                stats["process_error"] += 1
                print(f"  [ERROR] {e}")

    if not dry_run:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as out:
            for row in results:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")

    return stats, records


# ════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JSONL文本去AI痕迹润色")
    parser.add_argument("--input", "-i", default=INPUT_FILE, help=f"输入JSONL文件（默认: {INPUT_FILE}）")
    parser.add_argument("--output", "-o", default=OUTPUT_FILE, help=f"输出JSONL文件（默认: {OUTPUT_FILE}）")
    parser.add_argument("--field", "-f", default=TARGET_FIELD, help=f"要润色的字段名（默认: {TARGET_FIELD}）")
    parser.add_argument("--enable-sp", action="store_true", default=ENABLE_SP_PROCESSING, help="启用SP(System Prompt)处理")
    parser.add_argument("--dry-run", action="store_true", help="仅检测不修改")
    parser.add_argument("--force-rewrite", action="store_true", help="全量重写模式（覆盖CHECK_BEFORE_REWRITE）")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    input_file = Path(args.input)
    output_file = Path(args.output)
    report_file = output_file.parent / f"{output_file.stem}_report.json"

    global CHECK_BEFORE_REWRITE
    if args.force_rewrite:
        CHECK_BEFORE_REWRITE = False

    mode_str = "全量重写" if not CHECK_BEFORE_REWRITE else "先检测再重写"
    print(f"[配置] 模式: {mode_str} | 字段: {args.field} | SP处理: {'开' if args.enable_sp else '关'}")

    if not input_file.exists():
        print(f"[ERROR] 输入文件不存在: {input_file}")
        return

    client = get_client()

    file_stats, records = process_file(
        client, input_file, output_file,
        target_field=args.field,
        enable_sp=args.enable_sp,
        dry_run=args.dry_run,
    )

    mode = "DRY-RUN" if args.dry_run else f"WRITE→{output_file}"
    print(f"\n  [{mode}] total={file_stats['total']}, modified={file_stats['modified']}, unchanged={file_stats['unchanged']}")

    report = {
        "summary": {k: int(v) for k, v in file_stats.items()},
        "details": [r for r in records if r["issues"]],
    }

    if not args.dry_run:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  报告: {report_file}")

    print(f"\n{'='*60}")
    print(f"  总计: {file_stats['total']} 条")
    print(f"  修改: {file_stats['modified']} 条")
    print(f"  未变: {file_stats['unchanged']} 条")
    issue_keys = sorted(k for k in file_stats if k.startswith("issue_"))
    if issue_keys:
        print(f"  问题分布:")
        for key in issue_keys:
            print(f"    {key}: {file_stats[key]}")
    print(f"{'='*60}")

    if args.dry_run:
        print(f"\n  检测到的问题详情:")
        for r in records:
            if r["issues"]:
                print(f"\n  [{r['id'][:50]}]")
                for issue in r["issues"]:
                    print(f"    - {issue['type']}: ...{issue.get('snippet', '')[:80]}...")


if __name__ == "__main__":
    main()
