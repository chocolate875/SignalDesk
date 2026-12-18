# SignalDesk 协作指南

有仓库写权限的开发者在本地完成和验证任务，将改动合入 `develop` 后直接推送。外部贡献者从 fork 向 `develop` 提交 Pull Request（PR）。日常交付到 `develop` 即结束，正式发布时才向受保护的 `main` 发起 PR。

## 分支与合并方向

| 分支 | 从哪里创建 | 合并目标 | 用途 |
| --- | --- | --- | --- |
| `main` | 首次发布基线 | — | 正式版本与 `vX.Y.Z` 发布标签 |
| `develop` | `main` | 发布时通过 PR 合入 `main` | 开发集成分支，允许直接推送，每次推送运行 CI |
| `feat/<主题>`、`fix/<主题>` | `develop` | `develop` | 单项功能、常规缺陷修复 |
| `docs/<主题>`、`chore/<主题>` | `develop` | `develop` | 文档与工程维护 |
| `codex/<主题>`、`agent/<主题>` | 通常为 `develop` | 本地 `develop` | Agent 临时工作区，交付后删除本地分支 |
| `release/<版本>` | `develop` | `main` | 发布稳定期间需要并行开发时创建，集中处理验收修正 |
| `hotfix/<主题>` | `main` | `main` | 已发布版本的紧急修复 |

主题用小写英文单词和连字符，例如 `fix/chart-zoom`。同一需求的接口、界面与测试一起交付。

### 选择 rebase 或 merge

- **个人独立开发**：尚未推送、未被其他人使用的个人或 Agent 临时分支，可以用 `rebase` 整理并对齐最新基线，让提交历史保持清晰。
- **多人协作**：涉及他人共同开发或已经共享的分支，优先用 `merge` 整合变更，保留共同历史，避免改写他人依赖的提交。不要擅自对已共享分支执行 rebase 后强推；如有特殊需要，先与相关协作者约定。
- `merge` 同样可能产生代码冲突，不能保证减少冲突数量；遇到冲突时仍需沟通、解决并重新验证。同步 `main` 和 `develop` 时保留双方历史，不重写已共享的长期分支。

### 本地 Agent 开发与交付

以 `codex/chart-zoom` 为例，先更新本地 `develop`，再创建不跟踪远程的工作分支。

```powershell
git switch develop
git pull --ff-only origin develop
git switch --no-track -c codex/chart-zoom
```

完成任务、审阅并提交改动后，先更新本地 `develop`。个人独立开发且临时分支未共享时，可把临时分支的提交重放到最新 `develop` 上。

```powershell
git fetch origin
git switch develop
git merge --ff-only origin/develop
git switch codex/chart-zoom
git rebase develop
```

涉及协作时，在上述 `git switch codex/chart-zoom` 后改用 `git merge -m "chore(git): 合并最新开发分支" develop`，保留已有提交历史。无论选择哪种方式，出现冲突都须解决并重新验证。

在整合后的版本上验证通过，再快进合并并推送集成分支。

```powershell
git switch develop
git merge --ff-only codex/chart-zoom
git push origin develop
```

推送成功后运行 `git branch -d codex/chart-zoom` 删除本地临时分支。若推送期间远端已有新提交，先同步并整合尚未发布的改动，再正常推送。已经 squash 或 cherry-pick 的历史任务，先核对补丁是否完整进入远端，再清理。仍有独有改动的分支留待继续开发。

`codex`、`agent` 及其子分支仅限本地，启用的 pre-push 钩子会阻止推送，CI 也会拒绝它们直接发起 PR。外部贡献或需要独立评审时，可将已审阅的改动放到正式任务分支发 PR。

### 多 Agent / 多会话并行协作

多个 Agent 或多个本地会话同时推进不同子任务时，优先采用 **`git worktree` + 独立本地临时分支** 实现目录、暂存区与构建产物的物理隔离，避免共用同一工作区互相覆盖或把半成品混入提交。

1. **一会话一 worktree、一临时分支**：可从最新 `develop` 创建，也可从当前正在推进的本地集成临时分支（例如 `agent/bt-v2`）再切出子任务分支（仍遵守 `agent/<主题>` / `codex/<主题>` 仅限本地、不跟踪远程的规则）。

```powershell
# 示例：基于 develop（或当前集成临时分支）并行开出两个独立工作目录
git worktree add --no-track -b agent/macro-ui ..\SignalDesk-macro develop
git worktree add --no-track -b agent/async-dock ..\SignalDesk-async develop
```

2. **依赖与端口隔离**：新建 worktree 不包含被忽略的 `.venv` 与 `frontend/node_modules`。
   - Python 环境在新目录执行 `uv sync --frozen`（复用本机缓存，快速同步）；
   - 前端依赖执行 `npm ci`（若不改 `package.json`，也可用 `New-Item -ItemType Junction` 复用主目录 `frontend/node_modules`）；
   - 同时启动多个本地服务预览时，分别指定不同 `--port`（如 `8765`、`8766`），且只读隔离运行。
3. **合入与清理**：每个并行会话在各自 worktree 内完成验证并提交后，回到主工作目录按顺序合入目标集成分支（遇到公共文件冲突时统一解决并重新运行完整验证），合入确认后再清理目录与分支：

```powershell
# 在主工作目录合入并清理
git merge --no-ff -m "chore(git): 合并宏观面板并行改动" agent/macro-ui
git merge --no-ff -m "chore(git): 合并异步任务浮层并行改动" agent/async-dock
git worktree remove ..\SignalDesk-macro
git worktree remove ..\SignalDesk-async
git branch -d agent/macro-ui agent/async-dock
```

4. **同目录并发红线**：若临时在同一目录内启动了多个会话，严禁执行 `git switch` / `git reset` / `git stash` / `git add -A`，避免两边同时编辑 `signaldesk/service.py`、`signaldesk/app.py`、`signaldesk/models.py`、`frontend/src/style.css` 等公共热点文件；应先各自完成修改、暂停各自提交，最后统一检查 `git diff` 并按主题拆分提交。使用平台原生多智能体协作（如 `/teamwork`）时，同样须保持工作副本隔离、不推送临时分支，并在整合后统一验证。

### 贡献与发布

- **贡献 PR** 向 `develop` 提交时优先采用 Create a merge commit，保留协作历史。合并提交标题应符合下方中文标题要求；若 GitHub 默认标题不符合，请在合并时修改。
- **发布 PR** 从 `develop`（或 `release/<版本>`）合入 `main`，采用 Create a merge commit，保留共同祖先。在验收通过的 `main` 提交上打版本标签。
- **回同步** 发布或热修复后，将 `main` 的发布历史同步回本地 `develop` 并正常推送。两条分支已经分叉时，保留双方提交并解决冲突。

## 第一次参与开发

外部贡献者先在 GitHub 上 fork 仓库，把自己的 fork 克隆到本机。在克隆后的仓库根目录执行以下命令。`origin` 指向你的 fork，`upstream` 指向项目仓库。

```powershell
uv sync --frozen
git config --local core.hooksPath .githooks
git remote add upstream https://github.com/chocolate875/SignalDesk.git
git fetch upstream
git switch --no-track -c feat/chart-range upstream/develop
```

将 `feat/chart-range` 换成本次任务的分支名。提交前用 `git diff --staged` 核对内容。执行 `git push -u origin feat/chart-range` 后，向 `chocolate875/SignalDesk:develop` 创建 PR。已有仓库写权限且直接克隆上游的成员，可从 `origin/develop` 建立任务分支。

用 Agent 开发时，先让它读取 [AGENTS.md](AGENTS.md)。提交者负责审阅最终差异，在 PR 里列出实际运行的验证，以及需要维护者重点检查的地方。测试行情、通知与 Agent 出站内容时使用合成数据。首次从 fork 提交的工作流可能需要维护者批准运行。

## 提交标题要求

提交和 PR 标题使用 `类型（可选范围）：中文摘要`。类型可用中文或英文，中英文冒号均可，冒号后的空格可省略，范围可省略；摘要须包含汉字并清楚说明改动。正文按需说明原因、影响和验证结果。工单引用可另起一行，如 `Refs: #123`。

| 类型 | 使用场景 |
| --- | --- |
| `feat` / `fix` | 新增功能 / 修复缺陷 |
| `refactor` / `perf` / `style` | 重构 / 性能改进 / 格式调整 |
| `docs` / `test` | 文档 / 测试 |
| `build` / `ci` / `chore` | 构建和依赖 / 自动检查 / 仓库维护 |
| `revert` | 撤销改动，在正文引用被撤销的提交 |

范围可使用模块名，如 `chart`、`forecast`、`agent`，也可使用中文。不兼容改动可在冒号前加 `!`，并在正文说明迁移方式。一条提交对应一个可以单独解释和撤销的改动。

```text
fix(chart): 修复切换标的后缩放范围丢失的问题

切换标的时按日期恢复已选区间。已验证两个交易历史长度不同的标的。
```

```text
docs: 补充首次启动说明
chore(release): 发布 0.2.0 版本
修复（图表）：解决缩放丢失
```

启用本地钩子后，提交标题会在本机检查；GitHub CI 也会检查 PR 标题和新增提交标题。

## 审查与合并条件

- `develop` 已启用规则集禁止删除分支与强推（不要求 PR 与必过检查），有写权限的成员仍可直接推送，CI 在推送后验证提交。外部贡献者按 PR 流程由维护者审查。因此即使仓库开启「合并后自动删除源分支」，发布 PR 的源分支 `develop` 也不会被自动删除。
- `main` 通过 PR 更新，禁止强推和删除。合并前须与目标分支保持最新、解决所有审查讨论，并通过 GitHub Actions 的 **提交规范** 和 **工程验证**。
- CI 在推送到 `develop` 时运行，也会在面向 `develop` 或 `main` 的 PR 上运行；`main` 的 PR 合并后不再因推送重复执行。PR 检查覆盖合并前的候选结果，实际合并提交或绕过 PR 的 `main` 推送不会再单独触发此工作流。
- [CODEOWNERS](.github/CODEOWNERS) 指定 `@chocolate875` 审查全仓库，包括 CI 和规则文件。向 `main` 提交的 PR 启用维护者审批，新改动影响已有审查时须重新审批。维护者可以通过 PR 自合，但同样需要通过两项 CI。
- **提交规范** 检查中文提交及 PR 标题、误跟踪的忽略文件和本机技能目录历史，并限制 Agent 临时分支直接发起 PR。`main` 的 PR 须来自本仓库的 `develop`、`release/*` 或 `hotfix/*`；外部贡献先向 `develop` 提交。**工程验证** 在 Windows 上按下表选择一次验证。GitHub 上独立配置的保护规则仍可能适用。
- CI 在 `pull_request` 事件下用只读令牌验证外部代码。同一开发 PR 或 develop 分支的旧运行会取消，发布检查保留。规则可在仓库的 [Rulesets](https://github.com/chocolate875/SignalDesk/settings/rules) 中查看。

### 本地与 CI 验证范围

提交前查看 `git status --short`，运行受影响用例和 `uv run --frozen pytest tests/test_integrations.py -k test_no_private_runtime_files_tracked -q`。CI 始终检查提交规范与私密文件，按整次推送或 PR 相对共同祖先的差异选取范围，重命名同时看新旧路径。

| 场景 | 工程验证 |
|---|---|
| 发布到 main、手动触发、CI、锁文件、依赖、公共夹具、撮合、因果、沙箱、鉴权、存储或调度变更，差异不明 | 构建检查并执行 `uv run --frozen pytest -q` |
| 仅改根目录或 docs 下的 Markdown | 说明文档记录跳过原因。策略指南和 Agent 接口文档分别运行对应的 `test_docs_` 示例，示例与代码混改执行全量 |
| 其他日常改动 | 构建检查并执行 `uv run --frozen pytest -q -m "not slow"` |

构建检查包括冻结依赖、Ruff、字号审计和前端生产构建。`slow` 用于长历史、多窗口、真实子进程和完整流程等耗时场景。全量已包含快速集。仅修改 PR 标题或正文时仍校验标题，仅在能确认同一 PR、基线与提交最近一次验证成功时复用结果。
