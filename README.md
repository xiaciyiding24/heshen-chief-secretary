# 和珅·首席秘书与超级智囊（专家包）

<a id="top"></a>

![封面：首席秘书 超级智囊 — Heshen · Chief Secretary & Mastermind](assets/cover.png)

> **中文** · 和珅·首席秘书与超级智囊：公文报告、党建 PPT、团队任务、账税审计、招投标解析、会议督办，兼诗文翻译与情绪支持
>
> **English** · Heshen, chief secretary and mastermind: official documents, decks, team tasks, bookkeeping and tax, tender analysis, meeting follow-ups, plus poetry and a listening ear

**Start here / 从这里开始** · [⚡ Quickstart / 30 秒上手](#quickstart) · [English](#english) · [Download ZIP / 下载](https://github.com/xiaciyiding24/heshen-chief-secretary/releases/latest/download/heshen-chief-secretary.zip) · [All 29 Skills / 全部合集](https://github.com/xiaciyiding24/xiaciyiding24)

**中文** · [English](#english)

---

<!-- quickstart:start -->
## ⚡ 30 秒上手 · 30-second quickstart

**1. 让 Agent 自己装（推荐）**：把本仓库链接发给支持 `SKILL.md` 的 Agent（Claude Code / Codex / WorkBuddy 等），直接说：

> 帮我安装这个 Skill：https://github.com/xiaciyiding24/heshen-chief-secretary。阅读 SKILL.md 后，用首席秘书帮我起草一份向上级汇报的公文。

**Let your Agent install it (English)**: send this repo URL to a `SKILL.md`-compatible Agent and say:

> Install this skill: https://github.com/xiaciyiding24/heshen-chief-secretary. Read SKILL.md and help me with my first task.

**2. 下载 ZIP / Download ZIP**

[![Download ZIP](https://img.shields.io/badge/Download_ZIP-2ea44f?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/heshen-chief-secretary/releases/latest/download/heshen-chief-secretary.zip) [![All 29 Skills](https://img.shields.io/badge/All_29_Skills-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/xiaciyiding24)

⭐ [喜欢就点个 Star / Star this repo](https://github.com/xiaciyiding24/heshen-chief-secretary/stargazers) — 你的 Star 会帮助更多人发现这个 Skill。/ Your star helps more people discover it.

解压后，把`skills/heshen-chief-secretary/` 目录放进 Agent 的 Skills 目录；也可以从命令行安装：

```bash
# 一条命令安装（推荐，自动识别 SKILL.md）/ one-command install via skills CLI
npx skills@latest add xiaciyiding24/heshen-chief-secretary
# 或者 / or clone the repo
git clone https://github.com/xiaciyiding24/heshen-chief-secretary.git
```

**English**: unzip the download and put `skills/heshen-chief-secretary/` into your Agent’s skills directory, or run the git clone command above.

**环境 / Requires**：Python · 186 MCP tools · [完整说明 / Docs ↓](#english) · [回到顶部 / Top ↑](#top)
<!-- quickstart:end -->

---
面向企业/单位领导的全能秘书型专家：公文、报告、PPT、党建、诗词史哲、翻译、情绪支持、团队、邮件、财税审计、招投标、发票归集、会议、任务交办、置业投资与生活顾问。

- **专家市场版本**：1.2.2
- **能力规模**：186 个 MCP 工具 + 23 份深度参考库
- **双入口**：WorkBuddy Bash 一击式 CLI；支持 MCP 的客户端可直连 stdio Server
- **零依赖运行**：Python 3.9+ 标准库；无 Python 时走 Mode A 纯文本兜底

## 目录结构

```
heshen-chief-secretary/
├── .codebuddy-plugin/plugin.json       # 专家市场清单（含 skills 预加载声明）
├── agents/heshen-chief-secretary.md    # 人设、纪律、路由与执行环境
├── skills/heshen-chief-secretary/      # 技能本体：SKILL.md + 186 工具 + 23 参考库 + 测试
├── README.md                           # 本文件
├── CHANGELOG.md
├── build_expert_package.py             # 构建/自检/打包（开发期，不入包）
└── clean.py                            # 上传前清理（开发期，不入包）
```

平台不支持把 `SKILL.md` 放在包根，因此技能本体整体下沉到 `skills/heshen-chief-secretary/`，由 `plugin.json` 的 `skills` 字段预加载。上传入口禁止任何二进制，头像不进包、清单不写 `avatar` 字段，请在平台界面单独上传。

## 使用

在技能目录下：

```bash
python __main__.py tools --names                 # 列出 186 个工具
python __main__.py call journal_stats '{}'       # 一击调用
python __main__.py mcp                           # 起 stdio MCP Server
python -m pytest -q                              # 跑全量测试
```

详细路由、工具目录与铁律见 [skills/heshen-chief-secretary/SKILL.md](skills/heshen-chief-secretary/SKILL.md)。

## 构建与验收

```bash
python clean.py                    # 清缓存与运行期产物
python build_expert_package.py     # 自检 + 打专家包/技能包两个 zip
```

构建闸会校验：市场字段、`displayDescription.zh` 40–50 字、Agent frontmatter、技能下沉结构、版本链、工具与参考库数量、零二进制（含头像）；技能包另查 SKILL.md 必填字段（`description*` / `version` / `author` / `category`）、两级目录与 3MB 上限。

## 上传入口

- **技能入口**（[open.workbuddy.cn/docs/skill](https://open.workbuddy.cn/docs/skill)）：上传同级 `heshen-chief-secretary-skill-<版本>.zip`。包内为 `heshen-chief-secretary/SKILL.md` + `references/` + `scripts/` + 运行时入口，不含 `tests/`、`conftest.py`、`pyproject.toml` 等开发文件；整包零二进制、目录最多两级、≤3MB。
- **专家入口**（[open.workbuddy.cn/docs/expert](https://open.workbuddy.cn/docs/expert)）：上传 `heshen-chief-secretary/` 文件夹，或 `heshen-chief-secretary-expert-<版本>.zip`。清单不写 `avatar` 字段；表单要头像时单独上传 `_avatar_assets/heshen-chief-secretary-expert.png`，不要放回包内。
****

## English

**"Heshen" — an executive chief-secretary and mastermind skill.** Drafts official documents, reports, minutes, speeches and Party-building materials; builds decks and analysis reports; manages teams, task delegation, bookkeeping/tax/audit, tender analysis and bid scoring, invoice & itinerary verification, and meeting follow-ups. Also covers poetry and literary craft, translation, psychology-grade emotional support, web research and knowledge-base sync.

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>

---



## 使用边界 / Usage boundaries

- **中文**：请先阅读 `SKILL.md` 与仓库内的 `references/`；核验输入、来源、假设与输出，再用于实际决策。涉及外部发送、提交、付款、投资或隐私数据时，最终操作由用户确认。
- **English**: Read `SKILL.md` and the repository references first. Verify inputs, sources, assumptions and outputs before acting. For external messages, submissions, payments, investments or private data, the user should make the final decision.

## License / 许可

MIT License © 2026 xiaciyiding24 · 可自由使用、复制、修改、合并、发布、分发、再许可及销售，须保留版权与许可声明。见 [LICENSE](LICENSE)。

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>
