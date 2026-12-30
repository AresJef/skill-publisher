---
name: skill-publisher
description: "用于公开 Skill Git 仓只读确定性校验、打包指纹、脱敏检查、透明发版与三方读回。发版仅限维护者人工点名，写操作须明确人工批准。不用于 AI 指令起草、重构或质量审计、私有分发或业务代码发版。Check public Skill repos, hash packages and scan for leaks. Release transparently with three-way verification only at a human maintainer’s explicit request. Writes require explicit human approval. Not for AI instruction drafting, refactoring, or quality audits, private distribution or app releases."
metadata:
  version: "1.1.2"
---

# 公开 Skill 仓发布

## 只读校验

默认首次直接只读预检，不弹配置向导。若直接配置私词或半途恢复，先按条件路由读对应参考。

调用本 Skill 不授予写权限。安装、改配置及发布等写操作须先获当次目标、范围与动作的明确人工批准，拒收“默认吧 / 随便 / 行 / 好”等模糊答复。

**第 0 步**　先过滤假桩，仅对已辨明为独立运行时的绝对路径用 `-I -B -S -c 'import sys; print(sys.executable); print(sys.version_info[:2]); sys.exit(int(sys.version_info < (3, 9)))'` 验活 Python 3.9+。若返回路径变化，对新路径重新过滤并验活。仅在路径稳定、退出 0 且版本达标时，绑定最终绝对路径为 `<python-exe>`。
- **macOS**：先查 `xcode-select -p`，无 CLT 跳过 `/usr/bin/python3` 及同一文件的别名。
- **Windows**：排除 `*\WindowsApps\*`、`*\PyManager\*` 及同目录含 `pymanager.exe` 的解释器代理；可信 `py.exe` 只用 `-0p` 查已装路径，禁盲跑 `py -3`。
- **Linux**：核实实际解释器版本（含 `python3.X`）。
- 缺失、假桩或无法确认时转①，来源不明的转发器或管理器入口不试跑。

从本 Skill 安装目录 `<skill-dir>` 定位[校验脚本](scripts/validate_skill_repo.py)，将 `<repo>` 换成待检仓根。下列两组分别用于 macOS / Linux 和 Windows PowerShell，每组首行为预检，次行为严检。

```sh
"<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
"<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
```

```powershell
& "<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
& "<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
```

- `repo_dir` 默认当前目录。预检列出脏文件后继续检查。`--release` 锁定洁净 `HEAD` 为发行提交 `R`，阻断脏树和提交树偏差。
- `--json` 输出结构化报告。`--skip-github` 跳过门面探测，`--github-repo OWNER/REPO` 指定探测目标。
- `--private-terms PATH` 指定仓外词表，与关闭加载的 `--no-private-terms` 互斥。
- 退出 0 表示必查项通过，列明告警。退出 1 表示调用、环境或仓外配置导致核验未完成，2 表示仓库缺陷。非零时停止发布，修复后重检。

## 人工入口走读

判断用户能否选对 Skill 并独立运行。按风险安排详略，与脚本结果分开，逐项给出判断与具体依据。任一项未通过或发现其他发布阻断风险，都停步上报。

1. 入口能否看出何时触发、何时禁用？
2. 独立安装后，文档链接与代码块中的脚本路径是否仍在包内可达？多包仓须脱离仓根逐包核对。
3. 每个包能否单用，有无未声明的宿主前提？

## 条件路由

仅在命中对应阶段或问题时按需读取，可随阶段切换。所需参考缺失、不可读、指令互斥或状态不明时，立即停步报告缺口，禁止凭记忆执行安装、配置或发版写操作。

| 触发条件 | 参考章节 |
| --- | --- |
| 缺 Python 3.9+、假桩、验活待核或 `GIT_UNAVAILABLE` | [① 环境验活](references/env-and-config.md) |
| 屏蔽私词、`PRIVATE_TERMS_IN_REPO`、`PRIVATE_FILE`、`SENSITIVE_MATCH`、`NAME_MISMATCH`、`COMMIT_TREE_MISMATCH` 的 `extra` 或配置错 | [② 配置与排错](references/env-and-config.md) |
| 维护者明确要求发布且 `--release` 退出 0、走读通过、无未决阻断 | [③ 常规发版](references/release-sop.md) |
| 原子推送不受支持、半途恢复、漂移、冲突或状态未知 | [④ 降级与半途恢复](references/release-sop.md) |

## 易错点

- 校验脚本只读，预检退出 0 不代表可发布。禁止跳过脚本用肉眼代检。
- 仓内 `.skill-publisher.json` 无法豁免凭证与私词。
