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
