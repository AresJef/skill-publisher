---
name: skill-publisher
description: "用于公开 Skill Git 仓发布前确定性校验、打包指纹、脱敏检查、透明发版与三方读回。只读随时可跑，发版仅限人工点名，对外写入须先获明确人工批准。不用于 AI 指令文风或精简度审计、私有分发或业务代码发版。Check public Skill repos, hash packages, scan for leaks, release transparently and verify three ways. Not for prose audits, private rollout or app releases. Writes require human approval."
metadata:
  version: "1.0.0"
---

# 公开 Skill 仓发布

## 只读校验

首次直接预检，不启动配置向导。仅在需要屏蔽私词时引导创建仓外 `private-terms.json`（`kind` 为 `"skill-publisher-private-v1"`，严禁入仓）。仅需调整包名、路径或公开示例放行时，按[配置指南](README.md)使用仓根 `.skill-publisher.json`，只接受 `schemaVersion`、`packages`、`ignorePaths`、`allowedMatches`。

从安装目录定位[校验脚本](scripts/validate_skill_repo.py)，将 `<repo>` 换成待检仓根。下列两组分别用于 macOS / Linux 和 Windows PowerShell，每组首行为预检，次行为严检。

```sh
python3 -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
python3 -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
```

```powershell
py -3 -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>"
py -3 -I -B "<skill-dir>/scripts/validate_skill_repo.py" "<repo>" --release --json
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

仅在明确要求发布时读取[发布与读回规程](references/release-sop.md)。严检退出 0 且走读通过后，**列出计划并停步**。说明托管类型、Git 读写远端与 GitHub 仓名是否一致、目标分支、完整 40 位 `R`、版本、改动包及各自 64 位 SHA-256 提交指纹、Description 和 Topics 前后值、逐条展开的命令。不适用项标明原因。

调用本 Skill 不授予写权限。修改门面、空远端首次建主干、打附注标签、推送、创建 GitHub Release 均须维护者明确批准当次目标与动作后才能逐条执行。

## 易错点

- 脚本物理零写，严检不会修复或发布。写前重核洁净状态、提交、指纹和远端，漂移即停，重检并重新确认。
- GitHub Release 的 `target_commitish` 不能证明发布提交。以默认分支、解引用标签、Release 关联标签的最终提交三者均等于 `R` 为准。
- 中途失败先查远端，只补已批准且确认缺失的步骤，再完整读回。禁止强推或改动已发布标签。
