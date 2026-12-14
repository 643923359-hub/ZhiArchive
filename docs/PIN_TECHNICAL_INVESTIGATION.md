# Pin 归档调查 · 8e57f11

**结论**　现有列表能提供索引线索。经过 ProfileItem 的数据已经无法还原原始富文本。原始列表响应的正文及媒体完整性均未验证。须在解析前按样本核对。以下代码位置相对于仓库根目录，P1 未访问真实账号。

## 一、已证实的列表链路

1. archive/mcp_server.py 的 list_zhihu_profile_items 解析 people（可用当前配置）、cursor 和内容枚举，校验 limit 为 1–20，启动 Reader 并调用 submit_profile。cursor 表示条目偏移。
2. archive/core/reader.py 的 ReaderWorker 复用队列，检查登录状态。缓存键含类型、用户、offset、limit、收藏夹及登录状态更新时间。命中直接返回 ProfilePage。未命中才等待请求时隙，在独立 BrowserContext 内调用 read_profile_page(context.request, ...)，最终关闭上下文。缓存只含解析结果。
3. archive/core/profile.py 的 Pin 路径为 /api/v4/v2/pins/{token}/moments，参数 offset、limit，带个人页 Referer。Answer/Article 的 include 和 sort_by 未在此分支使用。401 映射权限错误，403/429 映射限流类错误并触发 Reader 熔断。无效 JSON 或结构报错。
4. read_profile_page 要求字典含 data 数组和 paging 字典，跳过非字典条目，经 parse_profile_item → parse_pin_item → ProfileItem。收藏夹内层类型为 Pin 时也复用解析器。非空结果且 paging.is_end 不为真时 next_cursor 为字符串形式的 offset + limit，total 来自 paging.totals。空页停止，缺失 is_end、短页和动态插入可能影响覆盖率。
5. MCP 返回 ProfilePage。该链路没有把原始 JSON、正文或图片写入归档任务。缓存命中也无法再观察原始字段。

### 字段去向（profile.py 的 parse_pin_item 和 clean_profile_text）

|输入|输出及损失|
|---|---|
|id|转字符串，生成标准 /pin/{id} 链接。缺失或假值产生空 ID 和空链接|
|content、content_html|仅当 content **不是字符串**时才选 content_html。空字符串也不会回退，即使 content_html 有正文，摘要仍为空。纯空白或较短的字符串也优先。数组不会逐块解析，回退值也非字符串时摘要为空|
|选中的字符串|HTML 实体解码后用正则将标签替为空格，零宽空格转空格，压缩空白并去首尾。清洗后超过 800 字符取前 799、去尾空白并加 …。仅写 excerpt，未输出原字段、原长或截断标志|
|excerpt_title|同样清洗，上限 200。为空则再次清洗 excerpt 作为 title。不能据标题长度判断正文长度|
|author、时间|提取 author 和 author_url。created 或 created_time、updated 或 updated_time 转时间，另接收收藏时间 collected_at|
|互动统计|like_count 优先，再尝试 reaction.statistics 的 up_vote_count、like_count，映射到 voteup_count。comment_count 可回退到嵌套统计|
|媒体及其他字段|未映射字段不进入模型。标签内图片地址、链接目标、段落结构丢失，可能留下可见文字。无 Pin 图集、视频文件、转发层级或附件清单|

tests/test_profile.py 用合成块数组与 HTML 并存的样例验证了 HTML 回退。它不能证明线上字段类型或完整性。末尾省略号可能来自原文，清洗也会改变字数。

## 二、已证实的动态、正文与任务边界

- archive/core/base.py 的 TargetType.PIN 和 get_correct_target_type 支持识别想法，包括发布和赞同场景。archive/core/monitor.py 先 prepare_item_for_screenshot，再 extract_one，最后截动态卡片。expand_pin_content 寻找按钮、链接或 span 的“阅读全文”，点击第一个可见且成功的控件后等待 0.3 秒。没有控件也返回成功，失败会告警并继续。无法据返回值确认加载完整。
- extract_pin_title 先读 span.RichText.ztext 的 inner_text，去零宽空格并修剪。失败或无值时克隆 DOM，移除元信息、作者、操作、时间、按钮和 SVG，再清理提示与空白。extract_pin 把文本放入 title（空时用类型名），提取作者路径末段和 fetched_at，link 留空。ActivityItem 的随机 ID 不是作品 ID。标题可能进入日志、文件名和动态 JSON，禁止拿这些当匿名诊断。
- 动态快照可含可见图片像素，未逐张校验或保存媒体原件。save_activity_items 之后，filter_archivable_items 仅保留 Answer 和 Article。archive/storage.py 中 enqueue_monitor_items_and_checkpoint 同事务入队和更新检查点，无可归档项也可推进。archive_tasks 以 JSON 文本存 payload，另存状态、重试和 result。Monitor 去重键含 people、动作时间、动作、类型和规范链接。空链接有碰撞风险，动态检查点不能证明历史作品已归档。
- read_zhihu_content → reader.submit → parse_archive_url → 共享 ZhihuContentWorker.extract_text_archive。MCP 按 offset 和 max_content_chars 切分正文，用 next_offset 续读。这个字符偏移不能续读列表摘要。Reader 使用独立上下文，不执行文件归档。
- enqueue_zhihu_archive → archive_queue.enqueue_url → ArchiveQueueService 校验 URL 后才可入 SQLite。Archiver 消费时再次解析 target.link。archive/core/archiver.py 的 parse_archive_url 只接受指定知乎域名和回答或专栏路径，拒绝自定义端口等异常输入，Pin 在页面提取前即失败。
- 共享提取器分别找 AnswerItem 和 Post-Main，再取 RichText。作者与截图前滚动加载图片也按 AnswerCard 或文章容器分支。HTML 转换优先 data-original 再 src 并规范化地址。引用可用性与媒体本地持久化须分别验收。

**技术判断**　这些限制与两套 DOM 和 URL 契约一致。只放宽 URL 会使 Pin 进入文章分支，单改 Monitor 白名单还会传入空链接。可复用动态识别、展开和文本回退作为人工核对参考，不能用它们保证稳定 ID、完整正文或媒体。源码无法说明平台是否另有完整内容，也无法据此确定设计者动机。

## 三、P2 本机最小诊断（待授权，尚未执行）

1. 选自己或有许可的少量样本，优先同一页内的短文、已知超过 800 字的长文、带多图的想法。用本机正常界面展开核对，缺哪类就标未知，不追页补齐。暂停无关后台任务，不启动 Monitor 做诊断。
2. 在本地调试器对 read_profile_page 的 raw_items 校验后、parse_profile_item 前设置断点。关闭自动变量展开、跟踪和响应记录。仅用返回计数或布尔值的表达式观察，禁止打印对象。沿用原 Reader 正常调用一次 list_zhihu_profile_items，类型 pin，首屏 limit 取覆盖样本所需的最小值（建议 1–3）。缓存命中则记录未观察到原始响应并结束，不清缓存强刷。
3. 每个样本用临时序号。只记已知字段是否存在、类型、字符串长度、数组块数量、两字段分别转可见文本后的长度、解析后摘要长度。按 clean_profile_text 相同规则但不裁剪计算所选文本长度，**大于 800** 才算本地摘要截断。单列服务端明确截断标志（若有），无证据填未知。不要把 HTML 源码长度与可见字数直接比较。
4. 分列 HTML 正文 img 数、结构化图片块数、界面正文图片数，排除头像和图标。两种表示可能重叠，不直接相加。无法识别填未知，视频等只记类型是否存在，不请求媒体。对正常展开的同一条内容在本机按相同空白规则比较全文及顺序，仅记录一致、不同或无法比较。图数相等也不能证明原图可离线使用。
5. 仅在本机记录下表。禁止输出正文、标题、原始字段值、用户或作品 ID、URL、请求头、Cookie、Token、密钥、截图、HAR、数据库或日志。字段名只取预定义结构键。若出现验证码、登录失效、401/403/429、限流或权限提示，立即结束，不重试、不换身份、不另找接口。

|序号|content 类型/长度|content_html 类型/长度|清洗长度/摘要长度|本地截断/平台截断|HTML 图/块图/界面图|全文一致性|
|---|---|---|---|---|---|---|
|待测|未知|未知|未知|未知/未知|未知/未知/未知|未知|

若解析前全文一致而摘要变短，可定位到本地损失。若只有另一字段一致，应按样本类型评审取值规则。若两者都短、块语义不明或界面无法完整展开，保持索引级状态，不能将差异直接归因于平台。不同样本分别判定，不能外推全站。

## 四、最小扩展与合成测试建议

P2 可只用断点和合成测试。P3 须另获许可。若原始数据足够，先在 archive/core/profile.py 解析前为显式选择的 Pin 提供独立纯函数和独立结果模型，保留来源、完整性状态、顺序和媒体引用。默认 ProfileItem、列表缓存和 MCP 输出保持原样。按需在 archive/core/reader.py 复用现有上下文、限速和错误处理传递结果，区分缓存用途。只有要求 MCP 暴露时才改 archive/mcp_server.py。保存可在 archive/core/archiver.py 增加独立写入路径，复用安全文件名和目录约束，拒绝不安全链接，不直接渲染不可信 HTML。未确认媒体许可前仅标记引用。先不改 base.py、Monitor、通用 URL 解析、SQLite schema 或旧任务格式。若必须入队，再评审稳定 ID、独立任务分派、存储兼容及结果浏览器。

|测试位置|离线输入及应断言的结果|
|---|---|
|tests/test_profile.py|纯字符串、空串加 HTML、块数组有无 HTML、两字段冲突、实体与零宽字符。固定原优先级，断言 799/800/801、标题 200/201 边界和原生省略号。合成纯图、多图重复、未知块，未解析不得报完整|
|tests/test_reader.py、tests/test_mcp_server.py|模拟 request 和缓存，401/403/429 后无追加请求，取消关闭上下文。旧列表无原始字段，Answer/Article 正文分段可拼回，Pin URL 仍拒绝且不入队|
|tests/test_monitor.py、tests/test_archiver.py|模拟无按钮、隐藏、超时和回退 DOM，保留 Pin 过滤。用本地 HTML 固定回答和文章的标题、正文、图片引用和无 figcaption 情况，非法域名继续拒绝|
|tests/test_storage.py|临时 SQLite 验证重复动态、空过滤、检查点、重启恢复和旧 result 读取。未来独立保存另测重复 ID、写入中断和路径越界|

以上为建议补充的断言，部分已有覆盖。P1 未新增测试代码。
