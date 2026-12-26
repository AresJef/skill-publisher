# skill-publisher

在公开 Skill Git 仓发版前，检查哪些文件会随包发布、是否泄露本机信息，以及磁盘内容能否与发行提交逐项对上。校验脚本只读，输出逐文件和逐包 SHA-256。需要发布时，助手先展示命令，等维护者明确批准后才执行，并读回远端结果。

## 快速上手

macOS、Linux、Windows 需要 Python 3.9+ 和 Git 2.18+。脚本只用 Python 标准库，无需安装第三方包或 Ruby。把完整目录以 `skill-publisher` 放到宿主的 Skill 目录即可使用 [Skill 入口](SKILL.md)，也可以直接运行[脚本](scripts/validate_skill_repo.py)。

先核实已安装的 Python 3.9+ 绝对路径，避免误用系统假桩（完整验活与排错规则见[环境验活与按需配置](references/env-and-config.md)及文末排错速查）：

- **macOS**：未装命令行工具（CLT）时跳过 `/usr/bin/python3`。
- **Windows**：跳过 `WindowsApps` 与 `PyManager` 代理，用可信 `py.exe -0p` 查已装路径，勿盲跑 `py -3`。
- **Linux**：默认 `python3` 低于 3.9 时，继续检查 `python3.12` 等版本化命令。

把下方 `<python-exe>` 换成已核实的绝对路径，在本工具根目录检查相邻仓库 `demo-skill`。第一行随时可预检，第二行在合入目标分支并提交后运行。无需初始化配置。

**macOS / Linux**

```sh
"<python-exe>" -I -B scripts/validate_skill_repo.py ../demo-skill
"<python-exe>" -I -B scripts/validate_skill_repo.py ../demo-skill --release --json
```

**Windows PowerShell**

```powershell
& "<python-exe>" -I -B scripts/validate_skill_repo.py ../demo-skill
& "<python-exe>" -I -B scripts/validate_skill_repo.py ../demo-skill --release --json
```

通过时的默认摘要输出示例（依次为模式与结果、提交号；次行为包名、版本、64 位 SHA-256 指纹与提交树对账状态）：

```text
release PASS a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2
demo-skill 1.0.0 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 match
```

存在缺陷时会逐行列出位置、规则与原因，例如：

```text
ERROR SENSITIVE_MATCH README.md 12 MACOS_HOME Sensitive material detected.
```

日常预检列出未提交文件并继续检查，按需运行 `git diff --check` 及其暂存区版本。正式严检固定洁净 `HEAD` 为发行提交 `R`，逐项核对磁盘、索引和提交树，从 `R` 读取仓内配置、检查发布文本和链接。脚本不写仓、不打标、不推送。Git 子进程数量为 `O(1)`，文件增多时仍批量读取 Git 对象。

## 检查范围

- 自动发现根级 `SKILL.md` 单包或 `skills/<pkg>/SKILL.md` 多包，不能混用。`name` 应与主工作树目录名或多包子目录名一致，使用不超过 64 字符的小写 kebab-case。`description` 非空，多个包须声明相同版本，优先读取 `metadata.version`。
- 校验 YAML 顶层及一层嵌套映射。存在 `agents/openai.yaml` 时检查 `interface` 下的 `display_name`、`short_description` 和 `default_prompt`。检查包内 Markdown 和仓根 README、CHANGELOG 的相对链接及大小写，拦截软链接、目录联接、子模块和不可移植路径。
- 扫描拟公开文件的路径和文本，包括代码示例。默认拦截三平台用户目录、私钥头和高特征凭证（如 `ghp_`、`github_pat_`、`sk-`、`AKIA` 前缀的完整密钥）。普通邮箱默认放行。示例路径用 `/Users/<user>/docs`、`/home/<user>/docs` 或 `C:\Users\<user>\docs`。检查范围不含历史提交。

## 命令与报告

| 参数 | 用法 |
| --- | --- |
| `repo_dir` | 可选位置参数，默认 `.`，传待检仓根 |
| `--release` | 严检当前提交，阻断脏树、无提交和提交树偏差 |
| `--json` | 向标准输出写单个 UTF-8 JSON 对象，默认输出人读摘要 |
| `--skip-github` | 仅跳过外部 `gh` 门面探测和 `github` 报告字段推导，离线匹配仓外白名单 `allowedMatches.repo` 时仍会只读查询本地 `origin`，不发起网络请求 |
| `--github-repo OWNER/REPO` | 显式指定 GitHub 仓名，默认从唯一可识别的 `origin` 推导 |
| `--private-terms PATH` | 显式加载仓外私词表 |
| `--no-private-terms` | 关闭仓外加载，与上一项互斥，保留仓内防倒灌检查 |

退出码按 `1 > 2 > 0` 优先处理。

| 退出码 | 含义与处理 |
| --- | --- |
| `0` | 必查项通过，仍须查看告警。预检通过不授予发版许可 |
| `1` | 参数、本机环境、仓外配置或读取故障，无法完成验证，修复后重跑 |
| `2` | 仓库有确定性缺陷，修正后重新校验 |

JSON 的 `schema_version` 为 `1`。先看 `mode`（`precheck` 或 `release`）、`ok`、`exit_code`、`layout`，再按下表定位。

| 字段 | 内容 |
| --- | --- |
| `config` | `repo_config_loaded`、`private_terms_source`、`private_terms_loaded`、`private_pattern_count` |
| `git` | `is_git_repo`、`branch`、`head_sha`、`dirty`、`dirty_files`、`diff_check`、`cached_check` |
| `github` | `status`（`checked`、`skipped` 或 `unavailable`）、`repo`、`description`、`topics` |
| `packages[包名]` | `subpath`、`version`、`file_hashes`、磁盘 `package_sha`、提交 `commit_tree_package_sha` 和 `commit_tree` 的 `status`、`counts` 及非空差异清单 |
| `packages[包名].commit_tree.status` | `not_run` 预检未要求对账，`match` 一致，`mismatch` 有差异，`unknown` 严检无法确定结果 |
| `errors`、`warnings` | 每项含 `code`、`scope`、`file`、`line`、`rule`、`message`，敏感内容会被遮蔽 |

发版以 `commit_tree_package_sha` 的 64 位十六进制值为基准，预检或提交中缺包时该值为 `null`。经核实的 LF 到 CRLF 转换可能让两个指纹不同而 `commit_tree.status` 仍为 `match`。即使指纹相同也要检查执行位差异 `mode_changed`。

## 按需配置

两份配置都用 UTF-8 JSON，拒绝重复键和未知键，`schemaVersion` 必须为整数 `1`。仓内配置或待合并原字段命中敏感规则或私词时，先暂停预览，由用户在本地脱敏并重检确认命中消除后再合并。助手代写 `private-terms.json` 或 `.skill-publisher.json` 前，须展示绝对路径和合并原字段后的完整 JSON，获明确批准后才写。仓内配置须在 `--release` 前提交。

### 仓内只放公开设置

仅当克隆目录改名、需要忽略本地杂项或放行公开示例时，在仓根放普通文件 `.skill-publisher.json`。以下是改名克隆的单包示例。

```json
{
  "schemaVersion": 1,
  "packages": [{"name": "demo-skill", "path": "."}],
  "ignorePaths": ["build/cache"],
  "allowedMatches": []
}
```

除 `schemaVersion` 外仅接受以下三个可选键。

- `packages` 须完整列出发现的包。单包路径为 `.`，多包路径为 `skills/<name>`，目录名与 `name` 一致。
- `ignorePaths` 使用仓内 POSIX 相对路径，仅跳过未跟踪且已被 `.gitignore` 忽略的本地杂项。不能隐藏已跟踪文件、入口、仓根文档、配置或脏文件，也不能绕过私词表检查。
- `allowedMatches` 每项需要精确相对路径 `file`、非空字面量 `match` 和非空理由 `reason`。仅用于公开的非凭证用户目录路径示例，禁用通配符和正则，不得指向配置自身。

### 私词表只放仓外

要屏蔽个人邮箱或特定词时，助手默认提供仓外路径和脱敏模板，供你在本机自填 `private-terms.json`。只有你主动提供私词并明确要求助手代写，助手才会预览拟写内容。已有未公开词表请在本地自行合并。

依次查找 `--private-terms PATH`、环境变量 `SKILL_PUBLISHER_PRIVATE_TERMS`、平台默认文件。

- macOS / Linux 使用 `$XDG_CONFIG_HOME/skill-publisher/private-terms.json`，未设置时用 `~/.config/skill-publisher/private-terms.json`。
- Windows 使用 `%APPDATA%\skill-publisher\private-terms.json`，未设置或文件不存在时回退到 `%USERPROFILE%\.config\skill-publisher\private-terms.json`。

默认文件不存在时直接运行。显式路径缺失、配置损坏、缺少必填 `kind` 或正则无效均退出 1。以下只展示虚构数据。

```json
{
  "schemaVersion": 1,
  "kind": "skill-publisher-private-v1",
  "literals": ["demo@example.invalid"],
  "patterns": ["case-[0-9][0-9]"],
  "allowedMatches": [
    {"repo": "demo-skill", "file": "README.md", "match": "case-00", "reason": "公开示例编号"}
  ]
}
```

`literals` 按 Unicode casefold 匹配，`patterns` 使用 Python 正则。仓外例外需精确指定 `repo`（GitHub 仓名或主工作树目录名）、`file`、`match`，理由可选。仅放行已核实的公开样例。

**四道防倒灌检查**

1. 仓内配置只收上述四键，禁止私词字段。
2. 私词表路径及其链接不得落入目标仓、关联工作树或公共 Git 目录，硬链接也按文件身份核对。
3. 仓内禁止残留 `private-terms.json`、`.skill-publisher-private.json` 或顶层带上述私有 `kind` 的 JSON，忽略路径也会检查。
4. 仓内放行项无法豁免凭证或私词。只有目标文件实际命中的例外才可在配置自身放行，过期项会告警。

## 发布与跨平台设置

明确要求发版后，先通过严检和三项人工走读，再核对目标与逐条命令。发版须明确批准。若需降级为两步推送，还须单独批准。纯文本批准须写明当次版本号或唯一提交号前缀及具体动作，卡片须选择当前清单对应的动作。“行”“默认吧”等模糊答复无效。

按[发布与读回规程](references/release-sop.md)核对默认分支与附注标签的最终提交。GitHub 还要经 API 解引用 Release 关联标签，三方均须等于 `R`。可选的 `gh` 门面探测失败不阻断本地校验。

[OpenAI 界面配置](agents/openai.yaml)关闭隐式调用。使用 Claude Code 时，可在个人安装副本的 `SKILL.md` frontmatter 加入 `disable-model-invocation: true`，仅手动触发。任何宿主都须在写前取得人工批准。

为统一各平台检出的换行，可在目标仓的 `.gitattributes` 中加入两行。

```gitattributes
* text=auto eol=lf
*.png binary
```

## 排错速查

| 现象或诊断码 | 处理 |
| --- | --- |
| Python 3.9+ 缺失 / 三平台系统假桩 | macOS 无 CLT 时跳过 `/usr/bin/python3`。Windows 首次与装后均从所有候选解释器路径中排除 `*\WindowsApps\*`、`*\PyManager\*` 及同目录有 `pymanager.exe` 的 `python.exe` / `python3.exe`。可信 `py.exe` 只用 `-0p` 查已装路径。禁止盲跑 `py -3` 或直接执行 PyManager 同名代理，以免在未安装 Python 时触发未经批准的自动安装。来源不明的转发器或管理器入口不试跑。Linux 检查各个 `python3.X`。见[环境验活与按需配置](references/env-and-config.md)或[官网手动安装](https://www.python.org/downloads/)。助手不得未经批准安装，也不得跳过脚本用肉眼代检 |
| `NOT_REPO_ROOT` | 传入仓根 |
| `GIT_UNAVAILABLE` | 确认仓外 PATH 可找到 Git 2.18+（`Requires Git 2.18+.`）。可从 [Git 官网](https://git-scm.com/downloads) 或用 Homebrew、winget、apt、dnf 手动安装。助手仅报错、给出指引后暂停，不提供一键补装 |
| `EXTERNAL_DRIVER` | 检查 Git 属性引用的外部驱动，改用能隔离验证的环境 |
| `INVALID_PRIVATE_TERMS` / `INVALID_REPO_CONFIG` | 分别检查仓外词表和仓内配置的键、类型与格式 |
| `PRIVATE_TERMS_IN_REPO` / `PRIVATE_FILE` | 将私词表及其链接移出仓库和关联工作树 |
| `SENSITIVE_MATCH` | 只报脱敏位置、行号和规则，不复述原文。优先移除泄露内容或改用安全占位符，文件名命中则改名。仓内 `.skill-publisher.json` 无法豁免凭证和私词。仅公开的非凭证用户目录路径示例可考虑仓内 `allowedMatches`。公开示例误撞私词见上文仓外例外说明 |
| `STALE_ALLOWED_MATCH` | 删除不再命中的仓内例外 |
| `NAME_MISMATCH` / `VERSION_MISMATCH` | 核对安装名和多包版本 |
| `BROKEN_LINK` | 核对路径大小写，严检时确认目标已提交 |
| `DIRTY_WORKING_TREE` / `COMMIT_TREE_MISMATCH` | 检查未提交文件、额外产物、内容和执行位差异 |
| `CHECKOUT_EOL_NORMALIZED` | 已核实换行转换，用提交指纹比对 |
| `INCOMPLETE_SCAN` | 大文本扫描无法确认覆盖，检查过长私词或复杂正则，修正后重跑 |

[MIT 许可](LICENSE)
