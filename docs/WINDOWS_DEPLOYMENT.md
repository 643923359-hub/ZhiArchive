# Windows 部署与恢复

适用基线为 643923359-hub/ZhiArchive 的 fix/windows-deployment（8e57f11）。原机已验证 Windows、WSL 2、Docker Desktop、容器、Web、SQLite 和扫码登录。以下命令用于复现，云端只核查文件，未重装 Windows。MSI、具体代理参数、新机恢复和调整内存仍需在目标机验证。

## 准备 Linux 容器

1. 开启硬件虚拟化。管理员 PowerShell 执行 `wsl --install`，按提示重启并完成发行版初始化。执行 `wsl --update`、`wsl --set-default-version 2` 和 `wsl -l -v`。已有发行版如需转换，先备份，再运行 `wsl --set-version <发行版名> 2`。
2. 若商店安装失败，从 [Microsoft WSL Releases](https://github.com/microsoft/WSL/releases) 选择匹配 x64 或 ARM64 的签名 MSI。通过“启用或关闭 Windows 功能”启用虚拟机平台和适用于 Linux 的 Windows 子系统，重启，安装 MSI，用 `wsl --version` 核查。MSI 不含发行版，按需另装。不要把旧内核更新包当作完整安装程序。
3. 安装 Git for Windows 和 Docker Desktop，启用 WSL 2 引擎、Linux containers。若从发行版执行 Docker，启用对应 WSL Integration。检查 `docker version` 同时返回 Client 和 Server，运行 `docker compose version`。
4. 原机 Docker Hub 连通问题已解决。新机若浏览器可用但拉取超时，在 Docker Desktop Settings → Resources → Proxies（位置随版本变化）单独选择系统代理或填写获准的 HTTP/HTTPS 代理，应用并重启。终端代理不保证 Desktop 引擎生效。用 `docker pull hello-world` 验证拉取，再检查构建时的基础镜像和 apt 阶段。遇到证书错误检查受信 CA，勿关闭 TLS 校验或将代理口令写入仓库。

## 固定版本并启动

在 PowerShell 新目录执行，已有检出先核对工作区，不覆盖本地改动。

```powershell
git clone --branch fix/windows-deployment https://github.com/643923359-hub/ZhiArchive.git
cd ZhiArchive
git merge-base --is-ancestor 8e57f11 HEAD
if ($LASTEXITCODE -ne 0) { throw "基线不符" }
git ls-files --eol run_api.sh
docker compose config --quiet
docker build -t zhi-archive:latest -f CN.Dockerfile .
docker compose up -d
docker compose ps
docker compose logs --tail 80 api
```

检查 http://127.0.0.1:9090/ ，确认控制台和数据库可用，再在本机配置登录。日志仅本地查看。也可审阅本分支脚本后在仓库根执行 `.\install.ps1 -ChinaMirror` 替代手动构建启动。避免直接运行指向其他分支的远程安装脚本。

## 按故障定位

- Windows PowerShell 5.1 可能按系统代码页解释无 BOM 的 UTF-8，导致中文或脚本解析异常。install.ps1 已核实前三字节为 EF BB BF。保存为 UTF-8 with BOM，按 .gitattributes 使用 CRLF。换行规则不会自动补 BOM。
- CN.Dockerfile 在写入清华 Bookworm 源前删除镜像内的 /etc/apt/sources.list.d/debian.sources。apt 会同时读取该文件和 sources.list，仅覆盖后者仍可能访问默认源。检查构建输出中的源域名，修改后重建镜像。
- 容器启动即退出或报 $'\\r' 时检查 run_api.sh 的工作区标记 w/lf。用编辑器仅将该文件转为 LF，重启 api。原机已验证 LF 必需。*.sh、*Dockerfile 和 YAML 均指定 LF。Compose 将宿主项目覆盖挂载到 /opt/zhi_archive，镜像内脚本正确也无法修复宿主 CRLF。
- 容器内监听 0.0.0.0:9090，宿主仅映射 127.0.0.1:9090。端口冲突先查 `Get-NetTCPConnection -LocalPort 9090`，不要扩大绑定。默认 mem_limit 为 4g。异常退出用 `docker stats --no-stream` 和 `docker inspect --format '{{.State.OOMKilled}} {{.HostConfig.Memory}}' (docker compose ps -aq api)` 核查。若确需调整，确认 WSL 可用内存后设置本机会话 `$env:APP_MEM_LIMIT='6g'` 再执行 `docker compose up -d`，检查新限制。

## 数据边界与迁移演练（待验）

以下为建议流程，尚未执行跨机恢复。SQLite 完整性检查只核验数据库结构，文件校验和只核验副本与备份是否一致。两者均无法证明原始归档齐全。

.gitignore 和 .dockerignore 覆盖 .env、.apienv、var/、states/*、logs/*、results/*、*.db 和 *.sqlite3 等，部分目录保留 .gitkeep。另查 result/、自定义导出、备份和 SQLite 边车文件，放到仓库外。用 `git check-ignore -v var/zhi_archive.sqlite3 states/zhihu.state.json .env` 和 `git status --short` 核查。Git 忽略不保护已跟踪文件，Docker 忽略仅限制构建上下文，也不限制运行时挂载。

1. 暂停 Monitor 和 Archiver，确认无运行任务，记录待处理数量与版本，执行 `docker compose stop`。加密备份完整 var/（默认 var/zhi_archive.sqlite3 及边车）和 results/，保留相对路径并离线核对文件数和校验和。数据库也可能包含敏感配置。
2. 新机先检出对应版本并构建，首次启动前恢复到空目录，检查写权限。单独重建私密配置，优先重新扫码，不迁移日志、不上传 states/。原机保持停止，避免双跑。
3. 停服时用 SQLite 工具对副本执行 `PRAGMA integrity_check;`，预期 ok。确认暂停配置后启动，核对队列、检查点、历史目录及抽样文件能否打开。异常则停新机，保留原备份回退。部署可用和归档完整性分别验收。

## P2.1 本机 Pin 诊断

先确认检出已审查的 P2.1 代码（仅 ed7e396 不含工具）。在项目根目录用 PowerShell 操作。Compose 的 api 将当前目录挂到 /opt/zhi_archive，镜像提供系统 Python。已运行的 api 可先离线自检，无需启用诊断、登录或安装开发依赖。

```powershell
docker compose exec -T api python -m tools.diagnose_pin --self-test
```

无参数也是自检。预期 synthetic_ok，合成正文 801、摘要 800、local_clip 为 true。工具不启动 Monitor、浏览器或列表访问。

**以下仅供日后获准的本机验证。** 预先在控制台核实全局目标确为本人或已授权对象、托管登录有效、MCP 已启用。暂停 Monitor、Archiver，确认无运行任务，关闭调试和跟踪。不要在限流、冷却或缓存等待期间重建服务。仅在计划部署该版本时启用一次性本地入口，默认值为 0。配置变化可能重建 api，进程内缓存和冷却不能跨重启保留。不得通过重启刷新缓存或重复取样。

```powershell
$env:ZHI_PIN_DIAGNOSTIC='1'; docker compose up -d api
```

待控制台正常后，明确执行一次真实诊断。启动开关本身不会发起诊断。未启用入口时命令会停止。

```powershell
docker compose exec -T api python -m tools.diagnose_pin --live
```

仅 Linux 容器内同用户私有目录下的 Unix 套接字接收一次固定指令，容器管理权限须可信。无新网络端口。复用当前 api 的 Reader、授权状态、队列、超时、请求间隔和缓存。固定 pin 首屏 offset 0、limit 3，不跟随重定向、不翻页、不重试、不取媒体。入口在接收一次指令后即失效，包括缓存命中和失败。下次正常部署前在同一 PowerShell 执行 `Remove-Item Env:ZHI_PIN_DIAGNOSTIC -ErrorAction SilentlyContinue`，确认 .env 未启用该变量；下次正常 `docker compose up -d api` 恢复默认。清除宿主变量不会改变已运行容器。

仅可复制诊断 JSON。cache_unknown 表示命中摘要缓存，unknown 表示无可用样本，stopped_unknown 包括入口不可用、目标未配置、登录失效、验证码、权限拒绝、401/403/429、冷却、超时及异常响应。遇到上述状态或界面访问限制立即停止，勿重试、换身份、上传错误详情或日志。程序只能识别已知限制信号。

|字段|含义|
|---|---|
|sample|本次临时序号|
|content_present、content_type、content_size|字段存在性、JSON 类型、字符串字符数或数组块数|
|html_present、html_size|content_html 存在性和字符串长度|
|content_visible、html_visible|按原列表清洗规则估算的字符数，不模拟浏览器渲染。数组仅识别 text 块的字符串 content，块间加空格，跳过 image，其他结构未知|
|selected、clean_length、excerpt_length、local_clip|实际可用来源、清洗后裁剪前长度、真实摘要长度、是否超过 800。空字符串优先，原生省略号不作为裁剪证据|
|platform_truncated|仅采信顶层布尔 is_truncated 或 truncated，缺失、冲突或无有效布尔值为 unknown，字段语义待实机核对|
|html_images、block_images、unknown_media|先取 content_html 字符串，缺失或类型异常才看 content 字符串，按 img 出现次数计重复图。另计 type=image 块，绝不相加。未知块或其他媒体信号标 true，false 仅指已检查的块数组未发现其他媒体|
|text_review、media_review|均为 pending。未知值用 unknown。须在本机同条展开核对文字、顺序和图片，长度或图数相等不能证明完整，也未验证原图可用性|

P2.1 只交付工具。短文、长文、多图各自的真实验收属于 P2.3，未覆盖者保持未知。
