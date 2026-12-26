# 环境验活与按需配置

## ① Python 3.9+ 无法验活或 Git 不可用

只走本机平台分支。先筛候选并运行通用探针，确证缺失才查安装渠道。安装与配置共用文末的本机写前确认门。

### 通用隔离探针

仅执行来自可信位置、已通过本平台过滤的解释器。POSIX 将 `<cand>` 换成候选绝对路径，立即核对退出码。

```sh
"<cand>" -I -B -S -c 'import sys; print(sys.executable); print(sys.version_info[:2]); sys.exit(int(sys.version_info < (3, 9)))'
```

PowerShell 先将候选绝对路径赋给 `$cand`，确认进程成功启动并立即核 `$LASTEXITCODE`。

```powershell
& $cand -I -B -S -c 'import sys; print(sys.executable); print(sys.version_info[:2]); sys.exit(int(sys.version_info < (3, 9)))'
$LASTEXITCODE
```

对输出的 `sys.executable` 再做同平台过滤。符号链接、包装器或启动器返回不同绝对路径时，改用返回路径重跑，直至稳定。遇到假桩则跳过，绝不执行它。

- **可用**　路径稳定、主次版本整数对 ≥ `(3, 9)` 且退出 0。绑定最终绝对路径为 `<python-exe>`，回到入口执行原检查。
- **确证缺失**　遍历候选后仅有已排除的假桩、明确低版本或没有解释器，才可查渠道。
- **待核**　无可用解释器且有超时、权限拒绝、路径循环、非绝对路径、输出与退出码矛盾或包装器行为不明。停步请用户指定真实 Python 3.9+ 绝对路径，不提案安装。

### macOS

先运行 `xcode-select -p >/dev/null 2>&1`。无 CLT 时跳过 `/usr/bin/python3` 和满足 `[ "$cand" -ef /usr/bin/python3 ]` 的候选，避免触发系统安装框。
从 PATH 枚举 `python3`、版本化的 Python 3 和 `python`，逐个过滤并验活，也检查用户指定路径。

确证缺失且 Homebrew 可用时，将 `brew` 的绝对路径赋给 `$brew`。A 仅展示展开路径后的 `HOMEBREW_NO_AUTO_UPDATE=1 "<brew>" install python`，避免版本化公式未链接。

获批安装成功后仅刷新当前进程，直接对下列 `$cand` 过滤并重跑探针。

```sh
export PATH="$("$brew" --prefix)/bin:$PATH"
cand="$("$brew" --prefix)/bin/python3"
```

### Windows PowerShell

```powershell
Get-Command py.exe,python3.exe,python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
  Where-Object {
    $_.Path -notlike '*\WindowsApps\*' -and
    ($_.Name -ieq 'py.exe' -or (
      $_.Path -notlike '*\PyManager\*' -and
      -not (Test-Path -LiteralPath (Join-Path (Split-Path -LiteralPath $_.Path) 'pymanager.exe') -PathType Leaf -ErrorAction Stop)
    ))
  }
```

仅将可信的 `py.exe` 绝对路径赋给 `$launcher`，只用 `& $launcher -0p` 列出已装解释器，禁止盲跑 `py -3`。PyManager 的 `python.exe` / `python3.exe` 代理即使只跑探针也可能自动安装运行时。

直接枚举、`-0p` 返回、用户指定、本地目录兜底及 `sys.executable` 返回的解释器绝对路径均先排除 `*\WindowsApps\*`、`*\PyManager\*` 和同目录有 `pymanager.exe` 的入口。仅对已辨明的独立运行时执行探针。过滤出错或转发器、管理器入口来源不明时，执行前即列为待核，不靠环境变量禁用自动安装后试跑。无命中时也检查下述本地安装目录。

确证缺失后用 `winget show -e --id Python.Python.3.12 --source winget --disable-interactivity` 只读核实渠道，须成功找到目标包才提供 A。

A 仅提案 `winget install -e --id Python.Python.3.12 --source winget --scope user`。

获批安装成功后从注册表重拼当前进程路径。

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
```

重跑上述枚举、过滤和验活。首次或装后仍未命中时，用 `Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe" -File -ErrorAction SilentlyContinue` 查找，对每个 `FullName` 按上述同一规则过滤后再验活。

### Linux

依次枚举 `python3`、`python3.13`、`python3.12`、`python3.11`、`python3.10`、`python3.9`、`python` 的可执行绝对路径，逐一验活。不要因默认版本过低就判缺失。

确证缺失后仅查本机离线缓存，按发行版选一行。

```sh
LC_ALL=C apt-cache policy python3 python3.13 python3.12 python3.11 python3.10 python3.9
LC_ALL=C dnf --cacheonly list --available python3 python3.13 python3.12 python3.11 python3.10 python3.9
```

取 apt 的 `Candidate` 或 dnf 适配本机架构的可用版本。比较时去掉数字 epoch 和冒号，提取开头主次版本按整数对比较，须 ≥ `(3, 9)`。无法确认、缓存为空或无合格候选就只给 B。

A 只展示一条已填实的锁版本命令，保留原始 epoch、发行修订号及适用的架构。按实际权限明确列出所需提权前缀，不加 `-y`，不串联 `apt-get update`。

- apt 用 `apt-get install '<包名>=<完整版本>'`。
- dnf 用 `dnf install '<包名>-<完整版本含发行号>.<架构>'`。

获批安装成功后执行 `hash -r`，重新定位已装解释器，按绝对路径重跑探针。

### 缺 Python 时的选择

- **A．仅批准这一条安装命令**　仅在渠道已核实时展示本机精确命令，过写前确认门再执行。安装器退出 0 不能代替装后验活。
- **B．不自动安装**　请用户前往 https://www.python.org/downloads/ 自行安装，装好再从第 0 步继续。

没有可用渠道、用户拒绝、安装失败或装后复验失败，均给出 B 的官网并暂停。不得自行换渠道、重试安装或跳过脚本。

### Git 不可用

退出 1 且报 `GIT_UNAVAILABLE` 时，说明缺少 Git 2.18+ 或仓外 PATH 找不到它。给出 https://git-scm.com/downloads 和手工参考（Homebrew、winget、apt 或 dnf 中的 Git）后暂停。不提供一键补装，不刷新 PATH 或自动复验。

## ② 用户要求屏蔽私词或校验报错

只处理命中的信号。推荐项不代表授权。修改源文、改名、删除、暂存和提交等动作须分别明确范围并获批，配置写入按文末确认门执行。

**敏感命中优先。** 仓内 `.skill-publisher.json` 自身或待合并原字段命中敏感或私词规则时，即使同时报 `NAME_MISMATCH`、`COMMIT_TREE_MISMATCH` 等，也暂停生成完整合并预览。禁止在聊天中回显原词或用局部脱敏稿代替最终写入预览。请用户先在本地移除或替换敏感内容，重检确认命中消除后，再为其他配置变更生成完整合并 JSON 并按文末确认门申请批准。

### 屏蔽私词

**A．推荐本地自填。** 不索取私词。按 `--private-terms PATH`、`SKILL_PUBLISHER_PRIVATE_TERMS`、平台默认文件的优先级，展开并展示精确本机绝对路径和脱敏模板。

- macOS / Linux 用 `$XDG_CONFIG_HOME/skill-publisher/private-terms.json`，未设置时用 `~/.config/skill-publisher/private-terms.json`。
- Windows 优先已有的 `%APPDATA%\skill-publisher\private-terms.json`，否则用 `%USERPROFILE%\.config\skill-publisher\private-terms.json`。

```json
{
  "schemaVersion": 1,
  "kind": "skill-publisher-private-v1",
  "literals": ["demo@example.invalid"]
}
```

词表及其链接不得进入任何 Git 仓、关联工作树或公共 Git 目录。遇到 `PRIVATE_TERMS_IN_REPO` 先停步提示移出。已有未公开词表只让用户本地合并，禁止读出、回显或盲覆。

**B．条件代写。** 仅用户已主动在对话中给出私词并明确要求代写，且无未公开原内容时，才展示完整仓外路径及合并后完整 JSON，获批再写。两种方式保存后均重跑 `--json` 预检，确认 `config.private_terms_loaded` 为真。

### `SENSITIVE_MATCH`

只报告脱敏位置、行号和规则，不复述敏感原文。**A．默认移除泄露内容或改成安全占位符**，文件名命中则改名。按以下顺序限制 B。

- 凭证规则或 `line=null` 的文件名命中只给 A，禁止提供 B。
- 仓内 `.skill-publisher.json` 无法豁免凭证和私词。`PRIVATE_*` 只推荐改源文，不主动给绕过选项。仅用户主动指出是公开示例误撞私词时，才指向 [README 的仓外例外说明](../README.md)。
- **B．仅用户目录路径类的必要公开非凭证示例**，确认可公开才可预览仓根 `.skill-publisher.json` 的 `allowedMatches`。逐项给精确相对路径 `file`、非空字面量 `match` 和理由 `reason`，不得指向配置自身。

### `NAME_MISMATCH`

**A．推荐核改名称。** 核对 `SKILL.md` 的 `name` 与主工作树目录名或包目录名，确认哪一方有误后再改。
**B．保留改名克隆。** 在仓根配置写全 `packages`，例如 `[{"name":"demo-skill","path":"."}]`。不得漏包，多包路径须为 `skills/<name>`，不能借此放宽子目录名约束。

### `COMMIT_TREE_MISMATCH` 的 `extra`

先比对 `git status --short --untracked-files=all` 和 `git check-ignore -v -- "<路径>"`，无法定性先停步。

- 未跟踪且未忽略（`??`）时 `ignorePaths` 无效。按用途提交、删除或加入 `.gitignore`，忽略后仍残留则继续下一项。
- 已被 `.gitignore` 忽略的本地产物，**A．推荐清理**。确需保留才选 **B．配置 `ignorePaths`**，只列仓内 POSIX 相对路径，不能隐藏已跟踪文件、入口、仓根文档或配置。提交配置后重跑 `--release`。

### JSON 或 Schema 错误

`INVALID_REPO_CONFIG` 或 `INVALID_PRIVATE_TERMS` 时定位语法错误或具体字段，检查重复键、未知键、整数 `schemaVersion` 为 1 及字段类型。仓内另仅接受 `packages`、`ignorePaths`、`allowedMatches`。未公开词表由用户本地排查。可安全合并时预览修正后的完整 JSON，无法还原则暂停，禁止重置覆盖。

### 本机写前确认门与复检

1. 安装前展示唯一精确命令。写仓外 `private-terms.json` 或仓根 `.skill-publisher.json` 前展示精确绝对路径和保留原字段、合并变更后的完整 UTF-8 JSON。仓内配置须明示在 `--release` 前纳入提交。
2. 停步等批，拒收“默认吧 / 随便 / 行 / 好”等模糊答复。纯文本紧邻唯一预览时可接受“批准执行上方安装命令”或“批准写入该配置文件”。卡片须通过绑定当前预览的显式选项提交。
3. 只执行获批动作。路径、原内容或命令变化即停，更新预览重新确认。安装按平台复验，配置或源文修正后重跑预检，待仓内改动提交且工作树洁净再重跑原严检。
