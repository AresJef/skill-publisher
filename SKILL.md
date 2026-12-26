---
name: skill-publisher
description: "用于公开 Skill Git 仓发布前确定性校验、打包指纹、脱敏检查、透明发版与三方读回。只读随时可跑，发版仅限人工点名，安装、改配置及发布等写操作须先获明确人工批准。不用于 AI 指令文风或精简度审计、私有分发或业务代码发版。Check public Skill repos, hash packages, scan for leaks, release transparently and verify three ways. Not for prose audits, private rollout or app releases. Publishing and other writes require explicit human approval."
metadata:
  version: "1.1.1"
---

# 公开 Skill 仓发布

## 只读校验

首次直接只读预检，不弹配置向导。调用本 Skill 不授予写权限。安装、改配置及发布等写操作须先获当次目标与动作的明确人工批准，拒收“默认吧 / 随便 / 行 / 好”等模糊答复。

**第 0 步**　先过滤假桩，仅对已辨明为独立运行时的绝对路径用 `-I -B -S -c 'import sys; print(sys.executable); print(sys.version_info[:2]); sys.exit(int(sys.version_info < (3, 9)))'` 验活 Python 3.9+。仅当退出 0 且版本达标，返回路径若变化则同样过滤并重验至稳定后，绑定该绝对路径为 `<python-exe>`。
- **macOS**：先查 `xcode-select -p`，无 CLT 跳过 `/usr/bin/python3` 及同一文件的别名。
- **Windows**：排除 `*\WindowsApps\*` 与 PyManager 同名代理；可信 `py.exe` 只用 `-0p` 查已装路径，禁盲跑 `py -3`。
- **Linux**：核实实际解释器版本（含 `python3.X`）。
- 缺失、假桩或无法确认时转①，来源不明的转发器或管理器入口不试跑。严禁未批安装或跳过 `validate_skill_repo.py` 由模型肉眼代检。

从安装目录定位[校验脚本](scripts/validate_skill_repo.py)，将 `<repo>` 换成待检仓根。下列两组分别用于 macOS / Linux 和 Windows PowerShell，每组首行为预检，次行为严检。

```sh
"<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
"<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
```

```powershell
& "<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
& "<python-exe>" -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
```

- `repo_dir` 默认当前目录。预检列出脏文件后继续检查，退出 0 也不授权发布。`--release` 锁定洁净 `HEAD` 为发行提交 `R`，阻断脏树和提交树偏差。
- `--json` 输出结构化报告。`--skip-github` 跳过门面探测，`--github-repo OWNER/REPO` 指定探测目标。
- `--private-terms PATH` 指定仓外词表，与关闭加载的 `--no-private-terms` 互斥。
- 退出 0 表示必查项通过，列明告警。退出 1 表示调用、环境或仓外配置导致核验未完成，2 表示仓库缺陷。非零时停止发布，修复后重检。

## 人工走读与写前停步

与脚本结果分开逐项报告，任一未通过就停下。

1. 入口能否直接看出何时触发、何时禁用？
2. 文档与脚本的相对路径能否从安装包实际到达？
3. 独立安装后能否单用，有无未声明的宿主前提？

## 条件路由

仅命中时读取对应一份参考。发版前展示完整清单并停步等批。

| 触发条件 | 仅读 |
| --- | --- |
| ① 缺 Python 3.9+、假桩、验活待核或 `GIT_UNAVAILABLE` | [环境](references/env-and-config.md) |
| ② 屏蔽私词、`SENSITIVE_MATCH`、`NAME_MISMATCH`、`COMMIT_TREE_MISMATCH` 的 `extra` 或配置错 | [配置](references/env-and-config.md) |
| ③ 明确要求发布且 `--release` 退出 0、三项走读全通过 | [发版确认](references/release-sop.md) |
| ④ 远端不支持原子推送需转两步，或半途失败、漂移、冲突、状态未知 | [降级与恢复](references/release-sop.md) |

## 易错点

- 脚本物理零写，仓内 `.skill-publisher.json` 无法豁免凭证与私词。发版写前重核洁净状态、提交、指纹和远端，漂移即停，重检并重新确认。
- GitHub Release 的 `target_commitish` 不能证明发布提交。以默认分支、解引用标签、Release 关联标签的最终提交三者均等于 `R` 为准。
- 中途失败先查远端，只补已批准且确认缺失的步骤，再完整读回。禁止强推或改动已发布标签。
