# 发布与读回规程

从主干、功能分支或任意工作树开发均可。先将改动合入目标默认分支，再从该分支的洁净工作树执行[入口严检、走读与审批](../SKILL.md)。下文以 `origin`、`main`、`github.com/OWNER/REPO`、`vX.Y.Z` 为例。审批前填入发行提交 `R`、文案、主题及发布说明。读回时用实际返回的对象号替换查询占位符。按阶段逐条核对，禁止整段批量执行。

## 写前只读核对（两种 Shell 通用）

```sh
git remote get-url --all origin
git remote get-url --push --all origin
git ls-remote --symref origin HEAD
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
git status --short
git symbolic-ref HEAD
git rev-parse HEAD refs/heads/main
git tag --list vX.Y.Z
```

- 确认读写地址唯一且指向同一仓，展示时隐去凭证。核对远端 HEAD 指向默认分支、本地 `git symbolic-ref HEAD` 输出该分支全称（如 `refs/heads/main`）、状态为空、两个本地提交号均为获批的完整 `R`。比较严检报告与审批指纹。
- 已有远端分支时，用 `git merge-base --is-ancestor <远端分支提交> <R>` 确认可快进或已等于 `R`。本地缺对象、同名标签已存在、远端信息不全或任何意外变化均停步查明。续发见恢复表。
- GitHub 写前用 `gh repo view github.com/OWNER/REPO --json url,nameWithOwner,description,repositoryTopics` 获取门面前值。逐项核实返回的主机、所有者与仓名均与 Git 读写远端及获批目标一致，无法确认即停写。若获批的是其他 GitHub 主机，所有 `gh` 命令统一替换为该主机，严检用 `--skip-github` 跳过固定指向 github.com 的探测。
- **空远端首次建主干单独获批**。用 `git ls-remote origin` 确认成功且无引用，核实托管方预定默认分支。获批后执行 `git push --no-follow-tags origin refs/heads/main:refs/heads/main`，重读 HEAD 和分支，确认默认分支为 `main` 且指向 `R` 后才继续。无输出的网络故障不能当空仓。
- 仅获批时执行 `gh repo edit github.com/OWNER/REPO --description '获批简介' --add-topic approved-topic`，再用上述门面查询核实结果。纯 Git 跳过门面和 Release。

## 附注标签与原子推送

每次写前复核本地及远端仍符合批准的阶段状态。重跑严检，比对提交与各包指纹，发现漂移即停。以下任选一组，将 `R` 替换为完整 40 位提交号。先确认 `cat-file` 返回 `tag`，记录标签对象号 `O`，再确认最后一个本地解析结果是 `R`，方可运行推送行。

### POSIX（bash / zsh）

```sh
git tag -a vX.Y.Z R -m 'vX.Y.Z'
git cat-file -t refs/tags/vX.Y.Z
git rev-parse refs/tags/vX.Y.Z
git rev-parse 'refs/tags/vX.Y.Z^{commit}'
git push --atomic --no-follow-tags origin refs/heads/main:refs/heads/main refs/tags/vX.Y.Z:refs/tags/vX.Y.Z
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

### Windows PowerShell

```powershell
git tag -a vX.Y.Z R -m 'vX.Y.Z'
git cat-file -t refs/tags/vX.Y.Z
git rev-parse refs/tags/vX.Y.Z
git rev-parse 'refs/tags/vX.Y.Z^{commit}'
git push --atomic --no-follow-tags origin refs/heads/main:refs/heads/main refs/tags/vX.Y.Z:refs/tags/vX.Y.Z
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

### 两步备选（两种 Shell 通用）

仅在远端明确不支持原子推送、重读确认无冲突且维护者明确批准降级时使用。权限、网络、分支保护等失败不能降级。先快进默认分支，已等于 `R` 则跳过推分支。

```sh
git push --no-follow-tags origin refs/heads/main:refs/heads/main
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

确认分支恰为 `R`、远端标签仍缺失，重核本地原附注标签仍为 `O` 且解引用为 `R`，再执行下一组。

```sh
git push --no-follow-tags origin refs/tags/vX.Y.Z:refs/tags/vX.Y.Z
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

## 读回与结案

**所有托管先验两方。** 重查远端 HEAD 所指分支。按完整引用名逐行比对 `ls-remote` 输出，每行须唯一，退出 0 仍可能缺行。

| 远端引用 | 期望对象 |
| --- | --- |
| `refs/heads/main` | `R` |
| `refs/tags/vX.Y.Z` | 本地附注标签对象 `O` |
| `refs/tags/vX.Y.Z^{}` | `R`，对应本地 `'refs/tags/vX.Y.Z^{commit}'` |

缺少解引用行时拒绝验收，轻标签即使直接指向 `R` 也不合格。纯 Git 托管至此记录两方证据，GitHub Release 记为不适用。

**GitHub 再验第三方。** 两方通过且确认 Release 尚不存在，才可按批准范围执行创建行。已有 Release 直接核验。下列命令适用于两种 Shell。

```sh
gh release create vX.Y.Z --repo github.com/OWNER/REPO --verify-tag --title 'vX.Y.Z' --notes '获批发布说明'
gh release view vX.Y.Z --repo github.com/OWNER/REPO --json tagName,isDraft,url
gh api --hostname github.com repos/OWNER/REPO/git/ref/tags/vX.Y.Z
gh api --hostname github.com 'repos/OWNER/REPO/git/tags/<tag_obj_sha>'
```

核对 `tagName` 与目标标签完全一致、`isDraft` 为 `false`、URL 属于目标仓并记录。用返回的标签名查询 ref，必须为 `object.type=tag` 且 `object.sha=O`。将该 SHA 代入最后一行，若仍指向 `tag`，沿新的 `object.sha` 继续查询。只接受最终 `object.type=commit` 且 `object.sha=R`。**严禁采信 `target_commitish`。**

再次读回 Git 两方，记录默认分支、解引用标签、Release 关联提交三者的完整 SHA，均为 `R` 才结案。离线、未登录或 `--skip-github` 均不能代替读回证据。

## 半途失败与恢复

先重查远端引用及适用的门面、Release，再决定补步。仅补已获批且确认缺失的动作，完成后从头读回。禁止强推、删除或改写已发布标签。

| 实际状态 | 下一步 |
| --- | --- |
| 本地已打标，远端未推 | 核实原 `O` 和 `R`，复用原标签执行获批推送 |
| 远端明确不支持原子推送 | 满足降级全部条件后走两步备选 |
| 分支已推，标签未推 | 确认分支为 `R`，获准单推后只推原附注标签 |
| 标签已推，Release 未建 | 重验两方与 `O`，确认缺失后仅补获批 Release |
| 漂移、冲突或状态未知 | 立即停写，记录已知对象和缺失证据，交维护者裁决 |
