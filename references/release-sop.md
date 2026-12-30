# 发布与读回规程

下文以 `origin`、`main`、`github.com/OWNER/REPO`、`vX.Y.Z` 为例。将 `R` 换成完整 40 位发行提交号，查询占位符用实际返回的对象号替换。命令适用于 POSIX Shell 和 Windows PowerShell。按阶段逐条核对，禁止整段批量执行。失败即停，按④定性。禁止强推、删除或改写已发布标签。

## ③ 常规发版

仅在维护者明确要求发布，且目标默认分支的洁净工作树通过[入口严检与人工走读](../SKILL.md)后，才执行下列核对。可在任意工作树开发，严检前先将改动合入目标默认分支。

### 写前只读核对（两种 Shell 通用）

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

- 确认读写地址唯一且指向同一仓，展示时隐去凭证。本地 `git symbolic-ref HEAD` 须输出目标默认分支全称（如 `refs/heads/main`），状态为空，两个本地提交号均为严检锁定的 `R`。
- 核对远端 HEAD 指向默认分支。已有分支时用 `git merge-base --is-ancestor <远端分支提交> <R>` 确认可快进或已为 `R`。本地缺对象、同名标签已存在、远端信息不全或有意外变化均停步查明。
- 疑似空仓时，须确认 `git ls-remote origin` 成功且无引用，并向托管方核实预定默认分支。网络故障无输出不能当空仓。
- GitHub 用 `gh repo view github.com/OWNER/REPO --json url,nameWithOwner,description,repositoryTopics` 获取门面前值。核实主机、所有者与仓名均与 Git 读写远端及目标一致，无法确认即停。其他 GitHub 主机须统一替换所有 `gh` 命令中的主机，严检用 `--skip-github` 跳过固定指向 github.com 的探测。纯 Git 跳过门面和 Release。

### 发版确认单与发布审批绑定总则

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

不适用项注明原因。每行命令填实目标与参数，列出执行前提、成功读回条件和失败停点。

展示完整清单后停步等批。常规发版、空仓首推、两步降级、受控续推均须由维护者分别明确批准，不得沿用前次批准。审批主体不明或答复者不是维护者时，停止写入。

纯文本须写明当次版本号或唯一识别 `R` 的提交前缀，并指明具体动作。卡片须通过绑定当次清单与具体动作的显式选项提交，首推单列。

每次写前复核仓库、分支、本地与远端状态符合获批阶段，重跑严检并比对 `R` 和各包指纹。对象、命令或核验结果变化即停，重检并更新清单重新等批。

### 获批后的首推与门面更新

- 空仓首推单独获批后执行 `git push --no-follow-tags origin refs/heads/main:refs/heads/main`。重读远端 HEAD 和分支，确认默认分支为 `main` 且指向 `R` 后才继续。
- 仅获批时执行 `gh repo edit github.com/OWNER/REPO --description '获批简介' --add-topic approved-topic`，再用上述门面查询核实结果。

### 附注标签与原子推送（两种 Shell 通用）

建标后确认 `cat-file` 返回 `tag`，记录标签对象号 `O`。本地解引用结果须为 `R` 才能推送。

```sh
git tag -a vX.Y.Z R -m 'vX.Y.Z'
git cat-file -t refs/tags/vX.Y.Z
git rev-parse refs/tags/vX.Y.Z
git rev-parse 'refs/tags/vX.Y.Z^{commit}'
git push --atomic --no-follow-tags origin refs/heads/main:refs/heads/main refs/tags/vX.Y.Z:refs/tags/vX.Y.Z
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

### 三方读回与结案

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

## ④ 降级与半途恢复

新会话无需重跑发版前全流程。先只读核查远端 HEAD、分支、标签及适用的门面和 Release，对照原清单与本地对象定性。仅补已获批且确认缺失的动作，每次补写前仍须按③审批总则核实维护者授权并复检。补步完成后回③从头做三方读回与结案。

| 实际状态 | 下一步 |
| --- | --- |
| 本地已打标，远端未推 | 核实原 `O` 和 `R`，复用原标签执行获批推送，不支持原子推送时转下行 |
| 远端明确不支持原子推送 | 按下节裁决是否降级 |
| 分支已推，标签未推 | 确认分支为 `R`，获准单推后只推原附注标签 |
| 标签已推，Release 未建 | 重验两方与 `O`，确认缺失后仅补获批 Release |
| 漂移、冲突或状态未知 | 立即停写，记录已知对象和缺失证据，交维护者裁决 |

### 原子推送不受支持时的两步降级（两种 Shell 通用）

仅在远端明确不支持 `--atomic`、除复用原本地标签外写前核对与严检仍通过、分支可快进或已为 `R`、远端标签不存在、本地原标签仍为 `O -> R` 且无其他冲突时，才展示两步提案。权限、网络、分支保护等失败不能降级。

更新清单中的分支与标签实况，列出适用命令和中间读回点。说明分支可能先发布成功而标签推送失败。

- **A．中止**　保留原附注标签，记录远端状态，不再写入。
- **B．两步推送**　按③审批总则取得维护者对降级的单独批准后，先快进分支，再核实并推标签。分支已为 `R` 时明示跳过分支推送，仅申请单推原标签。

```sh
git push --no-follow-tags origin refs/heads/main:refs/heads/main
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

确认分支恰为 `R`、远端标签仍缺失，重核本地原附注标签仍为 `O` 且解引用为 `R`，再执行下一组。

```sh
git push --no-follow-tags origin refs/tags/vX.Y.Z:refs/tags/vX.Y.Z
git ls-remote origin refs/heads/main refs/tags/vX.Y.Z 'refs/tags/vX.Y.Z^{}'
```

### 漂移、冲突或状态未知时的止损与受控续推

立即停写。向维护者逐项展示以下证据。

- **预期**　获批仓库、默认分支、版本、`R`、已记录的 `O` 和原计划中断点。
- **实况**　本地提交与指纹、远端 HEAD、分支、标签对象及解引用结果、适用的门面与 Release 状态。
- **差异**　区分已完成、已证实缺失、冲突与未知。读取失败不能证明对象不存在。

**A．中止止损。** 保留现场并列出待核证据。冲突、漂移未解决或状态仍未知时只给此项，不自动重推、强推或覆盖标签。

**B．受控续推。** 仅在消除冲突、重新严检与走读通过、读回确认符合恢复表可补状态后提供。更新清单，只列确认缺失的命令，标明复用的对象与下一读回点。按③审批总则等维护者单独批准后才可续推。

涉及降级仍须满足降级条件并单独获批。
