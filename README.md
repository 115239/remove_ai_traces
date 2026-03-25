# JSONL 数据去 AI 痕迹工具集

针对 JSONL 格式数据，提供两个独立的处理脚本：**Markdown 格式清洗** 和 **AI 痕迹润色改写**。

## 项目结构

```
├── clean_markdown.py      # Markdown 格式痕迹清洗（纯规则，无需 API）
├── de_ai_translation.py   # AI 痕迹润色改写（调用 LLM API）
├── config.py              # 统一配置管理（环境变量）
├── .env                   # 环境变量（需自行配置）
├── .env.example           # 环境变量示例
└── datasets/              # 数据目录
```

## 环境准备

```bash
pip install openai python-dotenv
```

复制 `.env.example` 为 `.env`，填入你自己的 API Key：

```bash
cp .env.example .env
```

主要配置项：

| 变量 | 说明 |
|------|------|
| `OPENROUTER_API_KEY` | OpenRouter API 密钥 |
| `OPENROUTER_BASE_URL` | OpenRouter 接口地址 |
| `MODEL` | `de_ai_translation.py` 使用的模型名称 |
| `WORKERS` | 并发线程数（默认 4） |

---

## 脚本一：clean_markdown.py — Markdown 格式清洗

### 功能

对 JSONL 中所有字符串字段递归执行以下清洗规则：

1. **删除加粗标记**：`**text**` → `text`
2. **转换标题为中文编号**：
   - `# Title` → 直接去掉 `#`
   - `## Title` → `一、Title`
   - `### Title` → `1. Title`
   - `#### Title` → `(1) Title`
   - 遇到上级标题时下级计数器自动重置
3. **删除分隔线**：独立的 `---` 行被移除
4. **保留表格**：Markdown 表格结构不受影响

### 用法

```bash
# 使用默认路径（脚本顶部可配置）
python clean_markdown.py

# 指定输入输出
python clean_markdown.py input.jsonl output.jsonl

# 仅预览，不写入文件
python clean_markdown.py --dry-run
```

### 输出示例

```
============================================================
处理文件: datasets/input.jsonl
============================================================
总行数: 1200
修改行数: 856
错误数: 0

清洗统计:
  - 删除加粗: 2340 处
  - 转换标题: 1120 处
  - 删除分隔线: 89 处
```

---

## 脚本二：de_ai_translation.py — AI 痕迹润色改写

### 功能

通过调用 LLM 对 JSONL 中指定字段的文本进行去 AI 痕迹改写，采用**三轮合一**的改写策略：

1. **替换 AI 高频词汇**：如"深入探讨"、"至关重要"、"多维度"、"delve"、"tapestry" 等中英文 AI 常见用词
2. **打破 AI 句式结构**：消除平行否定句、三连排比、反问自答、镜像对称等典型 AI 写作模式
3. **增加人味**：句子长短交错、口语化表达、保留主观立场、具体细节优于抽象概括

### 可选功能：System Prompt 专项处理

开启后，会对数据中 `conversations` 结构的 `system` 角色内容进行专项检测和重写，检测维度包括：

- **主观堆砌**：如"通俗易懂"、"深入浅出"、"高质量回答"
- **描述笼统**：如"提供专业咨询"、"解答用户疑问"
- **主语缺失**：不完整的句式
- **机械化表述**：如"任务指令："、"角色设定："、"输出要求："
- **过度拒绝**：如"无法回答不要编造"类表述

### 用法

```bash
# 基本用法（润色 text 字段）
python de_ai_translation.py

# 指定输入输出和字段
python de_ai_translation.py -i input.jsonl -o output.jsonl -f content

# 启用 System Prompt 处理
python de_ai_translation.py --enable-sp

# 全量重写模式（跳过检测，直接全部重写）
python de_ai_translation.py --force-rewrite

# 仅检测不修改
python de_ai_translation.py --dry-run
```

### 参数说明

| 参数 | 说明 |
|------|------|
| `-i / --input` | 输入 JSONL 文件路径 |
| `-o / --output` | 输出 JSONL 文件路径 |
| `-f / --field` | 要润色的目标字段名（默认 `text`） |
| `--enable-sp` | 启用 System Prompt 专项处理 |
| `--force-rewrite` | 全量重写模式 |
| `--dry-run` | 仅检测不修改 |

### 输出文件

- `{output}.jsonl` — 润色后的数据
- `{output}_report.json` — 处理统计报告（含每条数据的修改详情）

---

## 推荐流程

```
原始数据.jsonl
    │
    ▼
clean_markdown.py     ← 先清洗 Markdown 格式痕迹
    │
    ▼
de_ai_translation.py  ← 再进行 AI 痕迹润色改写
    │
    ▼
最终数据.jsonl
```

先跑 `clean_markdown.py` 去掉格式层面的 AI 痕迹，再跑 `de_ai_translation.py` 处理内容层面的 AI 痕迹，效果最佳。
