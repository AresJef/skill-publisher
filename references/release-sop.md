# 发布与读回规程

从主干、功能分支或任意工作树开发均可。先将改动合入目标默认分支，再从该分支的洁净工作树执行[入口严检、走读与审批](../SKILL.md)。下文以 `origin`、`main`、`github.com/OWNER/REPO`、`vX.Y.Z` 为例。审批前填入发行提交 `R`、文案、主题及发布说明。读回时用实际返回的对象号替换查询占位符。按阶段逐条核对，禁止整段批量执行。

## ③ 发版确认单

仅在维护者明确要求发布、`--release` 退出 0 且三项人工入口走读全部通过后，按下节做只读核对。先收集证据，再展示以下清单并停步。任何写命令都等批准后才执行。

| 本次目标 | 填写实际值 |
| --- | --- |
| 仓库 | 托管类型、脱敏后的 Git 读写地址、GitHub 主机与仓名、一致性结论 |
| 默认分支 | 本地分支、远端 HEAD、当前远端分支提交、是否可快进 |
| 发行提交 | 完整 40 位 `R`、严检结果与三项走读结论 |
| 版本与标签 | 版本号、目标附注标签、当前本地及远端同名标签状态 |
| 发行内容 | 改动包清单、各包 64 位 SHA-256 提交指纹、发布说明 |
| 门面 | Description 和 Topics 各自的前值与拟写值 |
| 空远端首推 | 是或否。若是，列空仓证据、预定默认分支和单独待批的首推命令 |
| 逐条写命令 | 按顺序逐行展开门面修改、建标签、推送及创建 Release 等实际命令 |

不适用项注明原因。每行命令填实目标与参数，列出执行前提、成功读回条件和失败停点。将空远端首推从常规发布批准范围中分开，单独确认。

- **批准清单**　纯文本须明确绑定本次版本号或可唯一识别 `R` 的提交号前缀和具体动作，例如“批准按上方清单发布 `v1.1.0`”。首推另答“批准为 `v1.1.0` 首推上方空仓主干”。
- **暂停或修订**　未批准则不写。对象、命令或核验结果变化均须重检并重新展示清单等批。

卡片宿主须通过绑定当前清单和具体动作的显式选项提交，首推单列。所有阶段拒收“默认吧 / 随便 / 行 / 好”等模糊答复。常规发布批准不含两步降级。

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

### ④ 原子推送不受支持时的裁决

先读回远端。仅在明确不支持 `--atomic`、写前核对与严检仍通过、分支可快进或已为 `R`、远端标签不存在、本地原标签仍为 `O -> R` 且无其他冲突时，才展示两步提案。其他失败进入半途恢复。

在原清单上更新分支与标签实况，逐条列出下节适用的命令和中间读回点。说明分支可能先发布成功而标签推送失败。

- **A．中止**　保留原附注标签，记录当前远端状态，不再写入。
- **B．批准两步推送**　按清单先推分支、核实后推标签。分支已为 `R` 时明示跳过，申请仅推原标签。

停步等维护者明确绑定本次版本或提交前缀与降级动作，例如“批准按上方清单为 `v1.1.0` 降级两步推送”。仅推标签时明确批准单推该版本原标签。卡片绑定本次降级清单与对应动作，禁止沿用原子推送批准。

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

### ④ 漂移、冲突或状态未知时的裁决

立即停写，先按上表及读回规程定性。向维护者逐项展示以下证据。

- **预期**　获批仓库、默认分支、版本、`R`、已记录的 `O` 和原计划中断点。
- **实况**　本地提交与指纹、远端 HEAD、分支、标签对象及解引用结果、适用的门面与 Release 状态。
- **差异**　区分已完成、已证实缺失、冲突与未知。读取失败不能证明对象不存在。

**A．中止止损。** 保留现场并列出待核证据。冲突、漂移未解决或状态仍未知时只给此项，不自动重推、强推或覆盖标签。

**B．受控续推。** 仅在消除冲突、重新严检与走读通过、读回确认符合恢复表可补状态后提供。按③更新清单，只列确认缺失的命令，标明复用的对象与下一读回点。

纯文本须指定当次版本或提交前缀和补步动作，例如“批准为 `v1.1.0` 仅补建上方 Release”。卡片绑定本次补步清单显式提交。涉及降级仍须先满足降级条件并单独获批。完成后从头读回。
