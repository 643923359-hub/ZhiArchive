# ZhiArchive 工程交接 · P2.2-C

目标是在 Windows 本机对获准访问的历史作品建立可核验、可恢复的归档，最终形成可检索知识库。当前已验证部署和部分读取能力，尚未验收实际文件完整性。P1 文档与调查已通过 PR #1 合并。P2.1 已发布独立审核分支，P2.2-C 已在本地加固，等待人工复审与发布授权，未进行 P2.3 真实验收或 P3。

## 恢复顺序

1. 读本页和根目录 AGENTS.md，执行下述 Git 核查。再读 README.md 的输出结构、MCP、文本归档和安全章节。
2. 部署或换机先读 [Windows 部署](WINDOWS_DEPLOYMENT.md)，了解持久化目录后再操作。服务架构见 [单进程与 SQLite](single-process-sqlite-architecture.md)。
3. 读 [Pin 调查](PIN_TECHNICAL_INVESTIGATION.md)，重点核对字段表、诊断边界和测试矩阵。
4. 按 [路线与验收](DEVELOPMENT_ROADMAP.md) 确认授权阶段。本机验证须另获授权。

## 版本与工作区

统一开发基准为 fix/windows-deployment 的 ed7e39612edca7327b2739be8995648ae8583d3b，包含 876289f 和 8e57f11。P2.1 已核验祖先关系并从干净的旧 work 快进到该基准。

历史记录：GitHub 工作仓库为 643923359-hub/ZhiArchive，上游为 amchii/ZhiArchive。P1 开始时仅配置 origin，云端 work 与 origin/main 均为 0db740b，工作区干净。远程 fix/windows-deployment 为 8e57f116f0940e7db8fce3410dd6bc1809ad1c4b。显式 fetch 后将本地 work 快进到该提交，未创建 worktree 或合并提交。该提交是部署基线，四份 P1 文档为后续变更。未推送 main。

```sh
git status --short --branch
git branch -avv
git rev-parse HEAD
git ls-remote --heads origin refs/heads/fix/windows-deployment refs/heads/main
git merge-base --is-ancestor ed7e396 HEAD
```

最后一条退出码须为 0。若当前仍是旧 main 或 work，先保护本地改动，显式获取 `git fetch origin fix/windows-deployment`，核实 FETCH_HEAD 及祖先关系。使用现有修复分支或在干净云端 work 上确认可快进后执行 `git merge --ff-only FETCH_HEAD`。分支不可得、历史分叉或基线不符时停止核查，不在 main 上开发。恢复时也要确认四份文档随交接补丁或后续提交一起取得。

## 证据分层

**原机实测（用户提供）**　Windows、WSL 2、Docker Desktop、Docker Hub、容器、Web 和 SQLite 正常。已解决 PowerShell BOM、Debian 源冲突和 Shell LF 问题，已配置本机端口和 4g 默认上限。扫码登录及有效性验证通过。MCP 识别 15 个工具，Answer、Article、Pin 列表可读，Answer 历史分页和 Markdown 已验证。Pin 正文被原生 Reader 拒绝。未据此认定 Article 正文、Pin 历史分页或任何类型的磁盘产物完整。

**云端 P1 复测**　Python 3.12.14。核实 install.ps1 BOM、run_api.sh 的索引和工作区 LF、.gitattributes、CN.Dockerfile 和 Compose。archive.api.app 与 archive.mcp_server 导入通过。默认运行 pytest 得 130 通过、1 失败、2 条汇总警告，失败项为 test_extract_text_archive_allows_missing_figcaption，缺少 Playwright 指定的 headless shell。使用系统 Chromium 临时映射后 131 通过、3 条警告，涉及 AnyIO 的 pytest 弃用提示和 asyncio 子进程清理时事件循环已关闭。Ruff 仍有 39 项，未修复。测试覆盖应用和临时数据库路径，未执行真实登录、网络采集或长期服务部署。

**跨环境复现待核验**　尚未确认云端安装脚本在新实例中能否自动恢复依赖、环境变量及浏览器路径。复查时核对脚本版本、虚拟环境、PLAYWRIGHT_BROWSERS_PATH 的作用范围、系统 Chromium 可执行路径与 Playwright 要求的修订号。不要导出完整环境变量。临时映射成功只说明该次测试通过，不能保证重建或重启后默认测试可用。

以下为 P1 在 Linux 仓库根目录使用的复测方法（1228 为当前 Playwright 版本要求的修订号，升级后需按实际报错核对）。映射仅在子 shell 生效，临时目录位于仓库外。

```sh
. .venv/bin/activate
python -m pytest -q
(
  export PLAYWRIGHT_BROWSERS_PATH="$(mktemp -d)"
  d="$PLAYWRIGHT_BROWSERS_PATH/chromium_headless_shell-1228/chrome-headless-shell-linux64"
  mkdir -p "$d"
  ln -s /usr/bin/chromium "$d/chrome-headless-shell"
  python -m pytest -q
)
ruff check archive --statistics
```

**历史初始化记录**　此前报告安装 55 个依赖、官方下载 Chromium 遇到 403、使用系统浏览器、FastAPI 启动和 SQLite 健康检查成功，安装脚本及启动技能已审阅发布。本轮未重新安装、核对发布状态或复验原机运行环境。

## P2.2-C 本地修复

远程 feature/p2-pin-diagnostics 的 P2.1 原始提交为 4c34a46，直接父提交 ed7e396。修复提交直接继承 4c34a46，未经授权不推送、不部署。复查时用 git rev-parse HEAD HEAD^ 与 git ls-remote 核实本地和远程版本。真实诊断仍须另行授权。

[时限与退出](WINDOWS_DEPLOYMENT.md#p22-c-时限与退出)。客户端与服务端分别限制总等待和各执行阶段，单次监听关闭后不再接收。断连、服务关闭与超时通过现有 Reader 取消路径回收。tools/pin_protocol.py 独立限定可输出字段和数值。保留可信同 UID 边界，路径冲突不自动清除。未知结构与不完整媒体只能提供统计，仍待人工核实。

云端合成诊断测试 60 项通过。默认全套 190 通过、1 失败、0 跳过、3 警告，仍缺 Playwright v1228 headless shell。按上文子 shell 临时映射 /usr/bin/chromium 后 191 通过、0 失败、0 跳过、3 警告，未永久更改环境。Ruff 检查 archive 为 39 项，全仓库 41 项，均与 P2.1 相同。未执行真实知乎或 Windows Docker 验收。

## P2.1 交付

[Windows 命令和统计解释](WINDOWS_DEPLOYMENT.md#p21-本机-pin-诊断)。用 tools.diagnose_pin 取代 P1 调试器建议。仅显式启用的一次性容器内入口可对当前 Reader 提交一项首屏任务。回调只在校验后、转换前同步统计，摘要长度来自返回模型。命中缓存或遇到限制立即结束。未改 MCP 工具、模型、数据库、归档规则或 URL 校验。

云端 Python 3.12.14，默认 PLAYWRIGHT_BROWSERS_PATH 未设置，缺少 v1228 headless shell，默认 147 通过、1 失败、3 警告。按上方子 shell 方案临时映射 /usr/bin/chromium 156.0.8078.79（Playwright 期望 149.0.7827.55），原测试 131 通过，全套 148 通过，均 3 警告。Ruff 原有 39 项。仅核查 Compose 配置并执行离线测试，未运行 Windows、Docker 或访问真实知乎。

## 原生边界及下一步

列表经 Reader 返回结构化摘要，Pin 最多 800 字符。Monitor 可展开动态、截卡片并保存元信息，但 Pin 链接为空且被过滤。正文和手动队列共用回答与专栏 URL 校验。不能把列表、动态截图或任务完成状态当作全文和媒体验收证据。

P2 获准后只在本机按调查文档对比清洗前后的长度、截断和媒体数量，记录短文、长文、多图各自是否可判定。未覆盖或不能比对的类型标未知。若原始列表缺内容，保留索引能力，暂停相应正文扩展。遇验证码、权限拒绝和限流立即停止。P3 需单独评审许可、格式及 Answer/Article 回归结果。

## 协作与交接

- ChatGPT 整理目标、阶段决策和验收结论，只接收脱敏统计。Codex 在指定基线上复核源码、设计合成测试并记录变更。
- GitHub 保存经审查的代码与文档。交接时记录分支、提交、未提交文件和复测命令。未经授权不推送或合并。新会话不能假设云端未提交文件已经同步。
- 本机负责凭据、合法访问、实测、备份及文件验收。不要向聊天或 GitHub 传输私人研究对象、原始响应、登录状态、数据库、截图或日志。
