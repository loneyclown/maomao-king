<!-- CODEGRAPH_START -->
## CodeGraph

In repositories indexed by CodeGraph (a `.codegraph/` directory exists at the repo root), reach for it BEFORE grep/find or reading files when you need to understand or locate code:

- **MCP tools** (when available): `codegraph_explore` answers most code questions in one call — the relevant symbols' verbatim source plus the call paths between them. `codegraph_node` returns one symbol's source + callers, or reads a whole file with line numbers. If the tools are listed but deferred, load them by name via tool search.
- **Shell** (always works): `codegraph explore "<symbol names or question>"` and `codegraph node <symbol-or-file>` print the same output.

If there is no `.codegraph/` directory, skip CodeGraph entirely — indexing is the user's decision.
<!-- CODEGRAPH_END -->

## 重点：飞行背包 BUFF 监测（后续脚本共用）

- 涉及飞行的脚本先阅读 `README.md` 的「重要：飞行背包 BUFF 监测」；统一调用 `maomao.guard.native.LocationReader.flight_state()`，不要各自复制偏移或解码逻辑。
- 只有 `NewFlying == 1` 且来源编号为 `30021237` 才表示此飞行背包生效。普通 `Flying`、`NaviFlying` 不代表这个 BUFF。
- F4 是触发键；聊天「自由飛行已開啟，持續 20 秒！」及右上角 BUFF 是核验线索。不能仅凭按下 F4、历史聊天或固定等待 20 秒判断当前状态；飞行过程中持续读取。
- 地图1／3共用 `EscapeMap1.enable_flight()`：换图后先读状态等待1秒，确认关闭才触发F4，每次最多等3秒确认，仍关闭才重试，最多4次；重试前再读至少0.2秒，已开启立即停止重试。不能恢复为“只按一次，未确认就直接退出”，也不能在未知状态下盲目重按。
- 版本、进程、指针或校验失败表示「未知」，绝不能当成已关闭后盲目再次按 F4；暂停移动并重新确认。
- 只读访问，不注入、不调用游戏函数、不写内存。客户端更新须重新校准；当前只验证过同一客户端、同一地图的一次开启及约 20 秒后自动结束，未验证重启、换图。
- 已验证原始样本保存在 `tests/fixtures/free-flight-memory.json`，回归测试为 `tests/test_flight_memory.py`；详细现场证据位于 `cache/flight-state-20261113/verified-free-flight.json`。

## 逃脱地图2：实时清怪与钩锁

- 地图2流程在 `maomao/party/escape_map2.py`；修改前阅读 `maomao/party/README.md`。先方向＋空格瞬移接近，沿途F1保持方向按下；到附近继续清怪，清空后微调X±25，再按B上平台；过门使用公共微调＋持续点上方法，不等待严格对齐后才首次按上。
- 实时怪物数量统一调用 `LocationReader.mob_count()`；`life` 的12个出生点不是实时数量，读取／校验失败也不是0。现场已采地图2清怪后的0及地图4有怪时的8，但未采同场击杀的连续变化；不要把模拟测试描述为已实机验证。
- 门坐标 `(1360,-257)`，角色平台高度约 `-255`；下方还有 `Y=45` 的平台，必须同时判断高度。单图选项过门即停止；完整循环的交接见下文。

## 逃脱地图3：复用地图1飞行流程

- 地图3阶段实际包含 `921160300／400／500` 连续飞行图，不能再把单次采到的500固定成地图2的唯一目的地。2026-11-13实跑地图2后到300，用户确认中间有几次跳跃，必须读到实际600后才执行空中监狱。
- 入口 `(55,165)`，门 `next00=(213,-1570)`，平台 `X=39～333,Y=-1568`；另一个 `goal00` 不是目标门。
- `maomao/party/escape_map3.py` 复用 `EscapeMap1` 并动态绑定当前飞行图身份；完整循环逐次确认300／400／500，重复飞行直到600，同一张图本轮不重复执行。共享代码在 `escape.py`，不要复制飞行和取消重试逻辑。测试在 `tests/test_escape_map3.py`；资源样本 `tests/fixtures/escape-map3-resources.json` 仅验证过500，300／400暂无独立资源样本。

## 逃脱地图4：方向＋空格瞬移

- 用户流程的地图4是 `921160600`「空中监狱」，光门 `(3194,-140)`，站立平台高度 `-139`；不要猜为 `921160400`。
- `escape_map4.py` 复用地图2的输入／采样方法：`hold('right')` 后 `press('space')` 保持方向按下，按实际位移接近光门后切换方向键微调。
- 顺序为瞬移接近→X附近±25→站定F1清怪→怪物连续3次为0→边微调边点上。每次检查坐标和实时怪物，X±35内即可尝试按上；怪物重现先清理，不能因X未精确到±5一直校准而不尝试过门。地图2／4共用 `EscapeMap2.approach()`，移动交接清怪时保留F1间隔。
- 已采地图4实时怪物计数8，非零与零的真实样本在 `tests/fixtures/mob-count-memory.json`。移动／技能效果仅做离线模拟，未由助手实机跑完整路线。

## 逃脱地图5：清怪后等待1秒并按F

- 地图5为 `921160700`「教官的房间」，流程在 `escape_map5.py`；按用户最终规则，不使用OCR、经验提示或普通聊天判断完成。
- 间歇F1，实时怪物数量连续3次为0后再等待1秒，期间持续采样；非零则重新清怪和计时。之后间歇按F直到新地图连续两次确认，清怪和过图均有时限。读取失败不能当成0。
- 同一场景手动F1前后已采到1→0，真实解码样本在 `tests/fixtures/mob-count-memory.json` 的 `map5_transition`。完整路线和F目的地尚未实机验证；不要把模拟测试目的地当成实测结果。地图1～5单图选项仍过图停止。

## 组队完整循环：大厅进入、五关交接和次数

- 真正的组队大厅已实采为 `100030301`，不同于逃脱内部返回图 `921160000`。完整入口为 `party/escape/circuit`，协调逻辑在 `escape_circuit.py`；复用原五关，不复制飞行和清怪实现。
- 大厅唯一匹配拉克里斯名牌后点击身体，确认对话后按两次回车。图像资源在 `maomao/party/assets`，打包必须包含；不使用OCR。已核对点击及第一次回车，完整自动进入和往返尚未实机跑完。
- 只有按1～5顺序完成并返回 `100030301`、连续两次确认后才计1次。失败、错误地图、非逃脱轮换日不计数、不继续套用路线；单图入口和完整循环分开。执行次数由串行队列固定，取消和旧代回调不能增加计数，不自动重登续跑。

## 姆嗚横飞：右键持续保持与BUFF续开

- 2026-11-15实跑显示首次飞行20秒到期时尚在X≈5526，距出口861，旧逻辑因此停止；不能靠模拟高速飞行就认定一轮BUFF足够。
- 姆嗚横飞持续保持右键直到X≥6377附近；只在确认BUFF关闭（value=0/source=0）后调用共享 `enable_flight(keep_direction=True)`，该模式使用保留方向的F4点按，不调用会松方向的tap。最多续开2轮、每轮4次、横飞40秒。已开启不重按；未知状态仍先松键确认，不保持不可信状态盲飞。上升阶段到期仍停，逃脱默认开启行为不变。

## 公共过门、独立组队页面与日志

- 姆嗚地图2第一段为 `party/moo/map2`、地图867156000。`moo_map2.py` 从地面Y72右走到X≈509，不停步右＋C起跳，立即按上后约80毫秒松C和右、仅保留上，靠右跳接近绳索X603；失败回地面后回509重试，最多3次，绳段Y=-143～-3，上方平台X556～1309、Y=-145。到平台站稳后才向X680移动；点击用户指定世界点(680,-263)，上移118像素，共10次后停止。尚未读出上绳状态标志，只用持续上升及最终平台稳定作为推进门槛。
- 点击的镜头转换使用 `moo2-platform-anchor.png` 与已知世界锚点(556,-145)图像校准，不是镜头内存接口，不得宣称全内存定位。当前1:1渲染；UI或贴图缩放改变须重采，未匹配到唯一锚点就停止。样本 `moo-map2-resources.json`、回归测试 `tests.test_moo_map2`；未实机验证机关接收10次点击。

- 「姆嗚 · 地图1」为 `party/moo/map1`、地图 `867155900`，代码 `moo_map1.py`，复用 `EscapeMap1` 的BUFF／F4逻辑。先升到Y≤-1000再向右飞，X≥6377时松右并取消飞行；真实门目标为 `(6387,65)`，不是最初参考 `(6383,72)`。角色站立平台为X=6305～6689、Y=72，确认落地后按公共过门逻辑微调X并点上。入口867155800不是成功目的地。测试 `tests.test_moo_map1`，真实资源固定在 `tests/fixtures/moo-map1-resources.json`；已实跑确认单次20秒不足以到出口，横飞续开规则见上；续开及实际过门尚未实机验证，不加入逃脱循环。

- NPC 菜单读取统一使用 `maomao.menu_pointer.MenuReader.read_options()`（全部选项）、`read_selection()`（回车会进入的当前项）及 `read_text()`（普通正文，复用强混解码），选项接口返回 `index/id/label`、正文接口返回字符串；已确认的无选项普通对话可返回空选项和 `index=None`，与读取失败不同。需要同一次采样的正文、列表及指针时使用 `read_menu()`。下标和游戏编号不可混用，读取失败不是空列表或第一项，后续模块不要复制偏移／解码。实例按串行任务持有并在结束时 `close()`，进程重启后重新创建；详细契约见根 README「公共菜单读取接口」。

- 地图1／2／3／4统一使用 `maomao/party/movement.py` 的 `enter_portal()`：平台Y±8、BUFF关闭／怪物清空时，边微调X边在门X±35内点上80毫秒，松开后至少间隔0.35秒，最多30秒。新地图两次一致立即完成并松键，未知状态仍暂停确认；不要恢复“一次按上失败即停”或“精确稳定X后才第一次尝试”。
- 顶部「组队脚本」和小组件「打开组队页面」均打开 `ui/party.html`，共用原队列、次数、进度和停止，不启动第二套执行器；关闭页面不停止任务。页面记住所选路线和次数。
- 所有事件时间通过 `event_log.py` 在产生时格式化为 `[yyyy-MM-dd HH:mm:ss]`，禁止在每次UI轮询时重新给旧事件计时。自动化界面保留500条，持久日志 `%LOCALAPPDATA%/冒冒大王/logs/app.log` 使用5MiB、3备份轮转；历史聊天时间为采集时间。测试包括 `test_party_movement`、`test_party_page`、`test_event_log`，以及 `check_dashboard.py 960 --party`／`620 --party`。

- 姆嗚地图2雕像站位已放宽：X=680±35内停止靠近，点击前后允许±60，仍必须站在Y=-145平台。用户实跑停在(710,-145)，旧±8检查造成未发送任何点击，不是图像锚点匹配失败。不要恢复精确X校准或小于实际惯性漂移的点击站位检查；点击点仍是有效区域内(680,-263)。
