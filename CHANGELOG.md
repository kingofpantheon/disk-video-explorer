## v3.10.5  2026-12-17

- 全屏播放焦点锁在全屏按钮：进入全屏把焦点给 `<video>`，捕获阶段截 ←/→/↑/↓
- 标签热键排队不丢键；打标后原位重画徽章，不再重建 4 万行列表
- 抽帧自适应降频（键鼠/音频/SMTC/全屏），降频立即挂起多余 ffmpeg
- abort / 进程退出杀 ffmpeg 子进程（Job Object + atexit）


## v3.10.4  2026-12-16

- 中键打开的内置播放器（不全屏）切到别的条目时不自动关：`workbench.html` 的 `show()` 开头比较 `#vid.dataset.cur` 与当前条目 `orig`，不一样就 `closePlayer()`
- 大任务时软件重开黑屏空工作台：`/api/tasks` 对每个任务 `_stage_with_real_frames` 逐条 listdir 帧目录，4 万条在 USB 机械盘上要几分钟 → 整个 /api/tasks 超时 120s+。改法：
  - `list_tasks()`：任务条数 >3000 时不再逐条扫帧目录，直接用 config.json 的 stage_state（`_stage_cheap()`）；≤3000 照旧真算（0 帧按钮不受影响）
  - `_items_meta_cached()`：items.json 的条数 / 卷 / 包数按 (size, mtime) 缓存，不再每次 /api/tasks 都解析 22MB JSON
  - `do_extract` 结尾把真实汇总写进 stage_state：`done`=有完成标记的条数，`zero`=0 帧条数（大任务卡片和「0 帧 N」继续可用）
  - 实测：list_tasks 首次 0.30s、二次 0.00s（改前 /api/tasks 120s 超时）

## v3.10.3  2026-12-16

任务 564 全盘扫 D: 卡死在 36946/40331：第 36947 个文件路径 282 字符（>MAX_PATH），`os.path.getsize()` 抛 WinError 3，`/api/scan` 直接起的扫描线程没有异常处理 → 线程死、状态一直 running。

- 新增 `_fs(p)`：Windows 超过 248 字符的路径加 `\\?\` 前缀（Python 的 os 调用用，ffmpeg 不用）
- 扫描循环：`os.path.getsize(_fs(p))`；整个条目构造包进 try/except，单个文件出错记「扫描跳过」并继续，不再拖死整场
- 新增 `_scan_thread(roots)` 线程入口：异常时 `SCAN_STATE.running=False` + `stage_set("scan", status="failed", cur=...)` + 写日志「扫描出错」，界面不再永远卡「扫描中」
- `/api/scan` 起的线程改用 `_scan_thread`
- `_serve_video`：exists / getsize / open 全部用 `_fs(fp)`，长路径文件也能在梳理页里播

实测：282 字符路径 raw getsize → WinError 3；`_fs` → 88717312 字节；短路径 `_fs` 原样返回

## v3.10.2  2026-12-16

0 帧清单的「📁 目录」按钮点不开：`subprocess.Popen(["explorer", "/select,", p])` 在 Windows 上 explorer 不认这种分开传参（进程立刻退 1，窗口都不开）。

- `/open?...&reveal=1` 改成 `subprocess.Popen('explorer.exe /select,"%s"' % p, shell=True)` —— 实测只有这种 cmd 串形式能开出资源管理器并选中文件
- `_ext_open` 与 `/open` 非视频分支里的 `["explorer", "/select,", p]` 兜底同样改成 shell 串形式

实测：`explorer.exe /select,"<file>"`（shell=True）→ 新窗口标题出现 `<数据盘>\某目录`；list 形式三种都是退 1 无窗口

## v3.10.1  2026-12-15

根治 99 条那类问题：堵住「抽帧期间重读同一任务把 dur/iv 冲掉」的洞，并把完整性判定收紧。

- 根因：抽帧线程在内存 items 上写 `dur/iv/w/h`，磁盘 `items.json` 还是扫描时的旧版本；抽帧中打开梳理页会调 `/api/task/load` 同名任务 → `load_task()` 从磁盘重读 ITEMS（换掉对象）→ do_extract 结尾 `save_json(..., ITEMS)` 存的是被替换的新列表 → 探测结果全丢。dur/iv 一丢，`_expect_frames()=0`，旧 `_frames_ok` 直接放行 —— 半截帧条目也算完成（99 条的来历）
- 修 1：`/api/task/load` 同名任务且有 `SCAN/EXTRACT/MODEL_STATE.running` → 直接返回 `{ok:true, same:true}`，不重读 ITEMS
- 修 2：`do_extract` 开头记 `_run_name` / `_run_items`，结尾按这份写回（中途切任务也不会写到别的任务/丢探测）
- 修 3：`_frames_ok` 无 `_sig.txt` 且 `_expect_frames<=0`（dur/iv 缺失）→ 不算完成，逼着重抽补齐
- 配合 v3.10.0 的通用判定（有 sig 即完成；回退后 rc==0 且有帧即接受），99 类问题今后不会再现
- 实测：抽帧 running 时同名 load 返回 same 且内存 dur 保留；不在跑时正常重读；无 sig+dur 缺失→False、有 sig→True

## v3.10.0  2026-12-15

- 卡片「抽帧」徽章旁新增「⚠ 0 帧 N」按钮：点开是 0 帧条目清单（文件名 / 原因 / 📁 目录按钮 → 资源管理器定位并选中该文件）。后端新增 `/api/extract_zero?task=` + `_fail_reason()`（ffmpeg 探测归类：缺 moov / 文件损坏 / H.264 解码错误 / 无尺寸 / 时长异常…）；`/open?p=...&reveal=1` → `explorer /select,` 并前台聚焦；`_stage_with_real_frames` 增加 `zero` 计数
- 99 条「有帧但没完成标记」的根因与修复：容器声明时长比视频流长（音频拖尾/时长虚标）→ 按容器时长算的期望张数偏多 → `_frames_ok` 判不完整、不写 `_sig.txt`。修法：`_frames_ok` 见到 `_sig.txt` 即算完成；`do_extract` 重试固定间隔后 `rc==0 且帧数>0` 即接受并写 sig（日志记「抽帧完成（帧数少于按容器时长估算）」）。点「重抽帧」（force=False）会把缺 sig 的 99 条重抽成正常
- 18 条仍为 0 帧：源文件损坏，重抽也不会出帧

## v3.9.3  2026-12-15

全量无图目录拉取还是 5 秒：`_work_row` 在 `cover=0&grid=0` 时仍对每条做 cover/grid 的 exists 检查（11688 条 ×2 在 USB 机械盘上就是 5 秒）。

- `_work_row`：`want_cover/want_grid` 都为 False 时整段不碰磁盘，img/grid 直接留空（事后由 coverTick/gridTick 走 `/api/workart` 补）
- `/api/workitems`（`_partial`）与 `/api/workcounts` 的 `_sig_of(fd)` 改成 `os.path.exists(fd\_sig.txt)`，少一次 open/read
- 实测：真实任务 15（11688 条）`/api/workitems?offset=0&limit=200000&cover=0&grid=0` → 1.73 MB、0.23 s（curl time_total，服务端）；优化前 PowerShell 侧 5.0 s（含解析）→ 优化后 2.2 s（含解析）；部分模式 1398 条 0.58 s（含解析）

## v3.9.2  2026-12-15

无图目录拉取很快，首屏改为直接一次拉全量名字（`cover=0&grid=0`），不再先 20 条再补。

- `workbench.html` 初始化：`fetchWork(0, 200000, false, false)` 一次拿全量名字 → 立刻渲染完整目录（只有名字，无图）
- 之后缩略图按滚动位置优先由 `coverTick()` 补；前 20 条缩略图齐了再由 `maybeInitGrids()` 补前 20 网格图
- `loadTiers()` 保留作兜底（总数有变化时分块补齐剩余名字），一次已拿全量时跳过

## v3.9.1  2026-12-15

进梳理页前几秒还是黑屏：首屏 20 条在等服务端生成缩略图 + 网格图。改成首屏先只拿名字。

- 首屏 `fetchWork(0, 20, false, false)`：先拿前 20 条名字（不生成任何图）→ 立刻渲染列表
- `loadTiers()`：随后把剩余条目名字全部拉回（不生成图），缩略图全部交给 `coverTick()` 后台按滚动优先级补
- 前 20 条顺序：名字 → 缩略图 → 网格图：新增 `maybeInitGrids()`，等前 20 条 `img` 全到位后再补它们的 `grid`；`_initGridPending` 标记只做一次
- `#list` 初始 HTML 加「载入中…」占位，首帧不是纯黑
- 实测（CDP，45 条）：页面载入后 DATA 45 / withImg 45 / withGrid 20（只前 20）；生成顺序前 20 条 cover 全部早于第一条 grid（first_grid_idx=20）

## v3.9.0  2026-12-15

中键点网格帧时，浏览器播不了交给系统播放器的那一路也能跳到该帧对应的时间。

- `workbench.py`：`/open` 增加 `t=<秒>` 参数 → `_ext_open(p, t=0.0)`；新增 `_ext_seek_args()` / `_find_seek_player()` / `_player_kind()` / `_reg_default_command()`
  - 默认关联是 PotPlayer / VLC / mpv / MPC-HC/BE 就用它；否则在常见安装路径找这几个
  - PotPlayer `/seek=H:MM:SS`；VLC `--start-time=秒`；mpv `--start=秒`；MPC `/start 毫秒`
  - 找不到能跳时间的播放器 → 退回 `os.startfile`（从头播），返回 `{ok:true, seek:false}`
  - 本机默认关联 QQ 影音 → 自动退到已安装的 PotPlayer
- `workbench.html`：`openPlayer()` 记 `window.__playerSec`；`<video>` error 时 `/open?p=...&t=<当前帧时间>`；返回 `seek:false` 时 toast 提示该播放器不支持跳转
- 实测：本机 `_find_seek_player('.mp4')` → PotPlayerMini64；`_ext_seek_args(..., 65.5)` → `[..., '/seek=0:01:05']`；vlc / mpv / mpc 的参数格式断言通过

## v3.8.1  2026-12-15

从梳理页回到工作台，卡片错误显示成「暂停 + 继续」按钮，实际抽帧还在跑。

- 根因：梳理页加载会调 `/api/task/load` → `load_task()` → `resume_stage_state()`，它把 `stage_state` 里所有 `status=running` 的阶段无条件改写成 paused 并落盘
- `resume_stage_state()`：本进程里 `SCAN_STATE / EXTRACT_STATE / MODEL_STATE.running` 为 True 的阶段不再改 paused（只有进程里真没在跑的才标 paused）
- `list_tasks()`：当前任务真在跑的阶段用内存状态覆盖成 `running`（extract 的 total 用 EXTRACT_STATE）
- 梳理页左上角按钮文字「← 任务」→「← 返回工作台」（title 同步）

实测：抽帧 running 时 load_task 后 STAGE_STATE.extract 仍 running、磁盘 config 未被改成 paused、list_tasks 显示 running；把 running 置 False 再 load_task → 正常转 paused

## v3.8.0  2026-12-15

梳理页分层载入：进页面不再把全部条目的缩略图 / 网格图都生成一遍。

- `workbench.py` `/api/workitems` 增加 `cover` / `grid` 开关（默认 1 兼容旧调用）：关着时不生成对应图片，仅文件已存在才给 URL；w/h 懒探测只在要生成封面时做
- 行构造抽成 `_work_row()`；新增 `/api/workart`（按 rel 批量生成/取 cover/grid，一批 ≤20）、`/api/workdelta?since=`（抽帧中新抽好条目的增量轻量行）
- `READY_LOG` 记录抽帧写好 `_sig.txt` 的 rel；`/api/workcounts` 返回 `ready_seq`
- `workbench.html` 分层：
  1. 前 20 条：缩略图 + 网格图（`cover=1&grid=1`）
  2. 后 20 条：只要缩略图（`cover=1&grid=0`）
  3. 其余条目：只要名字（`cover=0&grid=0`），不生成图，分块拉到全表
  4. 缩略图后台补全：`coverTick()` 每 600ms / 滚动时触发，按列表滚动位置窗口（约 20 条）优先，每次最多 20 条走 `/api/workart`，补到后改对应 DOM 的 img
  5. 抽帧中：`gridTick()` 只为当前选中位置上下各 5 条的条目补网格图（+ 开头的 20 条）；`liveTick` 用 `/api/workdelta` 增量插入新抽好的条目，抽帧结束才重拉名字级整表
  6. 列表项没图时不渲染 `<img>`
- 去掉 3.7.0 的分页窗口（PAGE_LIMIT）代码；`reloadWork` 走 `reloadAllMeta()`

实测（45 条临时数据）：层 1 只生成 20 条封面+网格；层 2 生成 20 条封面、0 条网格；层 3 0 生成、img 为空；workart / workdelta / workcounts 全过；CDP 载入后 DATA 45 条、grid 只 20 条（前 20）、缩略图补到 45 条、页头「已载入 45 · 待载入 0 · 抽帧中 0」

## v3.7.0  2026-12-15

梳理页不再一口气载入全部条目：改 20 条一组分段载入，页头实时显示 已载入 / 待载入 / 抽帧中；梳理页读图时抽帧让路。

- `workbench.py` `/api/workitems` 支持 `?offset=&limit=`：返回 `{total, offset, limit, rows}`，只给当前这 20 条生成封面 / 网格图；不带参数仍返回完整数组（兼容旧调用）
- 新增 `/api/workcounts`：轻量计数（可载入总数、抽帧 running/done/total），不生成任何封面/网格
- `workbench.html`：初始只拉 20 条；列表滚到底、或当前条走到已载入末尾 3 条以内 → 自动载入下一组 20 条；点页头统计也能手动载入一组；`liveTick` 每 2.5 秒调 `/api/workcounts`，可载入总数变化（新抽好帧条目出现 / 抽帧结束恢复全部）就重拉当前窗口
- 页头「← 任务」和版本号之间加 `已载入 X · 待载入 Y · 抽帧中 Z` 实时统计（抽帧中 = running 时 total−done）
- `reloadWork`（改名/移动/删除后）也按当前窗口大小走分页接口
- 带宽让路：`/api/workitems`、`/api/workcounts`、`/api/frames`、`/api/grid`、`/raw` 请求进来记 `_UI_IO_T`；`do_extract` 新开 ffmpeg 前若 0.8 秒内有界面请求就等它过去；抽帧 ffmpeg 用 BELOW_NORMAL_PRIORITY_CLASS 启动
- 实测：45 条数据 `/api/workitems?offset=0&limit=20` → total 45 / 20 行；offset 20 → i 21..40；offset 40 → 41..45；无参 45 行。CDP：初始 20 条、页头「已载入 20 · 待载入 25 · 抽帧中 6」；loadMorePage → 40 条「已载入 40 · 待载入 5」；走到末尾自动变 45 条「待载入 0」

## v3.6.0  2026-12-15

人工初筛任务（没走模型初筛）可以边抽帧边梳理：不等抽完，随时进，抽好一条看到一条，左栏自动更新。

- `console.html`：门禁改为 `need3 = t.model_first && C.handoffOn`；`!need3` 时「进入梳理」永远可点；「打包导出」仍等扫描 + 抽帧完成（`gate.exportOk`）
- 新建任务进度弹窗加「进入梳理（边抽边看）」按钮（非模型初筛任务显示），`C.lastTask` 提前设好，`C.gotoWork()` 直接跳
- `workbench.py` `/api/workitems`：人工任务且抽帧正在跑（`EXTRACT_STATE.running`）时，只返回已抽好帧的视频（帧目录带 `_sig.txt`），图集照常；没在跑（done / 暂停后重启 / 终止）恢复返回全部条目
- `workbench.html`：新增 `liveTick()` 每 2.5 秒在 scan/extract 运行中刷新一次 `/api/workitems`，按 rel 保持当前条目，新抽好的条目自动出现；停止后再拉一次最终列表
- 提示文案改成「抽帧时就能进梳理（已抽好的条目随抽随见）」

## v3.5.1  2026-12-15

大任务（11688 条）抽帧 0/11688 卡几分钟 —— `do_extract` 入口对缺 `dur` 的条目逐条串行 `probe_meta`，抽帧池还没开跑。

- `do_extract()` 入口 total_dur 不再逐条 probe：缺 dur 的按 `mb * 4.0` 粗估（只影响 ETA），真实探测放进 `one()` 由 worker 并发做
- `one()` 首次探测结果存 `_probed`，需要重抽时复用，不再 probe 两次
- ETA 门槛加 `or d >= 3`（11688 条的 5% 要等太久）；console `计算中（跑完 5% 后给）` → `计算中…`
- 实测：8 条缺 dur + 每次 probe 注入 0.5s 延迟 → 首条 done 2.23s、8/8、总 3.13s；旧逻辑要先串行等 8×0.5s 才进入抽帧

## v3.5.0  2026-12-15

重扫 / 重抽帧改成增量，不再动已经处理过的内容；环节条的「审核 / 最终确认」不再在进入时闪一下。

- `workbench.html`：`#sbar` 默认 `display:none`，分家（`modelFirstTask()` 恒 true）第一帧就不显示环节条，进页面不再闪现「审核 / 最终确认」
- `workbench.py` 新增 `_scan_merge()`：重扫时——
  - 同路径条目沿用旧 `dur/iv/th/w/h`；大小变了才重新探测
  - 路径/名字变了的条目按同名或大小+时长找回旧条目，`_item_rekey_paths()` 迁移 STATE 和帧目录/网格/封面/截图缓存
  - 已不在扫描目录的条目：清 STATE + 删帧目录、网格图、封面、截图缓存
  - 新增条目留给随后的抽帧
- `_pipeline_worker` 的 extract 阶段 `do_extract(force=True)` → `do_extract(force=False)`：已有帧且 `_frame_sig` 一致就跳过，只补缺帧 / 新条目 / 抽帧方式变了的；「重扫」「重抽帧」都走这条
- `do_extract.one()` 在签名比较前补 `it["iv"] = interval_for(dur)`，重扫后的新条目也能正确算出应抽帧数
- `console.html`：重扫/重抽帧确认文案改成增量说明

## v3.4.10  2026-12-15

个人版去掉最后残留的公安双人鉴定痕迹：梳理页列表缩略图上还会压黄黑斜条「未初筛 / 未审核」警戒带。

- `workbench.html`：`renderList()` 不再生成 `.warnband` 警戒带；`paintListBadges()` 改为只清理旧 DOM 残留；`.warnband` 样式删除
- 梳理页列表条目只保留缩略图、文件名、目录、标签

## v3.4.9  2026-12-15

点过「整理已终止」后再点「▶ 继续」或重抽帧，`STAGE_STOP` 没复位：`do_extract` 的 `one()` 一进来就 return，183 条全跳过，界面停在 0/183 又被打回暂停、toast 还显示「跑完了」。

- `/api/stage/resume` 复位 `STAGE_PAUSE[name]` 时一并清 `STAGE_STOP[name]`
- `/api/extract` 启动线程前清 `STAGE_STOP["extract"]`；`/api/model/screen` 前清 `STAGE_STOP["screen"]`
- `_pipeline_worker` 开始跑队列里的某个阶段前清该阶段的 `STAGE_STOP` / `STAGE_PAUSE`
- 实测：模拟 abort 后调 `/api/stage/resume?name=extract` → 11/11 抽完、status=done、帧索引 11 个目录；`/api/extract` 与队列重抽同样 PASS

## v3.4.8  2026-12-15

`.rm` 后缀不在 `VIDEO_EXT` 白名单里，扫描阶段直接漏掉：目录 11 个文件只收进 3 个（2 个 mp4 + 1 个 avi），8 个 `.rm` 全被滤掉，抽帧自然也只抽 3 条。

- `workbench.py` `VIDEO_EXT` 加 `".rm"`；`_VIDEO_MIME` 同步加 `".rm": "video/vnd.rn-realvideo"`
- 实测：8 个 `.rm` 逐个 ffmpeg 抽 1 帧全部 exit=0；重新扫描该目录条目 3 → 11

## v3.4.7  2026-12-15

个人版去掉「账号 / 审核」那套（公安双人鉴定的残留）：打开梳理页还会弹「创建账号」「两条规矩（一个人初筛的只能另一个人审）」、环节条里还有初筛/审核/终审。

- `workbench.html` 的 `modelFirstTask()` 恒 true → 梳理页对任何任务都按单人一层处理：不弹登录/创建账号、`bindSbar()` 收起环节条、不写身份、不拦「别的身份才能审」
- `whoForStage()` 无身份时记「人工」；身份显示「本机」；sbar tip 文案「模型初筛 · 人改完即定稿」→「整理模式 · 改完即存」
- 服务端 staff 接口没删（没人调就闲着）
## v3.4.6  2026-12-15

抽帧宽度按「任务是否需要模型」分：模型初筛任务 720 宽（保识别精度）；纯人工任务 200 宽（省磁盘）。

- 新增 `frame_width()`：`task_model_first()` → 720，否则 320
- `build_sample_filter` 三种模式的 scale= 宽度都用 frame_width()
- `_frame_sig` 把宽度写进签名（`mode|thr|iv|宽度`）—— 同一个素材被模型任务抽过 720、人工任务再抽 200 时会重抽覆盖
- 兜底 ffmpeg 的 `scale=720:-2` 也改成 frame_width()
## v3.4.5  2026-12-15

抽帧到一半删卡片：先停再归档，已处理的照旧保留。

- 删除卡片时若它是当前卡且 scan/extract/screen 在跑：STAGE_STOP 置真、`_kill_ff_procs()` 杀掉 ffmpeg、最多等 20s 线程收手、把内存 ITEMS/STATE 落盘到任务目录，然后才移到 `归档任务/<name>`；完毕把 STAGE_STOP 复位
- 抽帧子进程改用 Popen 登记到 `_FF_PROCS`，可被杀
- do_extract 收尾保存前检查 `TASKS/<name>` 还在不在 —— 被移走就不再 task_path() 把它建回来（否则删完又会冒出一张空壳卡）
## v3.4.4  2026-12-15

导入数据文件夹时，把「归档任务」（删掉的卡片）里已处理但没卡片挂着的条目，汇成一个「已处理汇总」卡片；没删的卡片保持单独。

- 新增 `consolidate_archived()`：扫 `<数据根>\归档任务\*` 的 items.json/state.json，按 rel 去重并入 tasks/已处理汇总/{items,state,config}.json（幂等，重复导入不会重复加）
- use_data_root()（导入数据文件夹/切换数据根时）先调它，再载入任务
## v3.4.3  2026-12-15

删除卡片不该删处理结果。原来 /api/task/delete 会 rmtree 任务目录 + 清 handoff/导出，判定结果和清单全没。

- 删除卡片 = 只把 tasks/<name> 移到 <数据根>\归档任务\<name>（重名加时间戳），卡片列表里消失；items/state/frames/covers/导出 全保留
- console 确认框文案改成：只从卡片列表里收走，判定结果、抽帧、导出和原始素材都不动
## v3.4.2  2026-12-15

抽帧时 CPU 占用特别低（20 核机器只有 24%）。

### 实测

- 6 个 ffmpeg 各只用 10-88% 单核；整机 CPU 24%；磁盘读 20-35 MB/s，盘队列 6-7
- 素材盘 D: 是 Seagate Expansion HDD（USB 机械盘）
- 结论：不是线程/并发算法的问题，是 6 个 ffmpeg 同时读同一块 USB 机械盘，来回寻道把盘拖死了，CPU 在等 I/O

### 改法

- 新增 `_drive_slow(path)`：PowerShell 查 Get-Partition → Get-PhysicalDisk 的 BusType/MediaType，USB 或 HDD 判慢盘
- `do_extract()`：慢盘时 workers 限 2（原默认 min(8, 20//3)=6）；日志多打「慢盘=」
## v3.4.1  2026-12-15

个人版数据目录规则 + 导入数据文件夹。

- 数据根随素材盘走：素材在 C: → `%USERPROFILE%\Desktop\视频整理数据`；在别的盘 → `X:\视频整理数据`。
  - `_resolve_data_root()` 默认值（没有 data_root.txt 时）改成 桌面\视频整理数据
  - `data_root_for_dirs(dirs)` 算目标根；`/api/scan`（新建任务第二步选完目录）如果算出来的根 ≠ 当前 DATA → `use_data_root()` 切根，并把刚建的空任务目录一起搬过去
  - `use_data_root(new_root)`：切 DATA/TASKS/FRAMES/GRID/EXPORT/CONFIG_F 全局、重读该根 config.json、写 data_root.txt（下次启动用它）、清内存缓存、载入该根的 last_task/第一个任务
- 导入数据文件夹：`/api/datadir`（当前数据根）、`/api/datadir/import`（弹文件夹选择框，或 `?path=` 直接给；目录里要有 tasks/ 或 config.json）→ use_data_root → 任务卡片恢复
- console：顶栏加「📁 导入数据文件夹」按钮 + 显示当前数据文件夹路径
## v3.4.0  2026-12-15

个人版：任务卡片之间共享抽帧缓存，同一素材不再被反复抽帧；抽帧方式变了才覆盖重抽。

### 改了什么

- 目录不再按任务隔离：`帧索引/<key>/`、`网格图/<key>.jpg(+_thumb)`、`缩略图/<key>.jpg`、`snap/<key>_t_w.jpg` —— 全部全局共享（key = md5(rel)[:12] 不变）。
  - `task_frames_dir()/task_grid_dir()` 直接返回 FRAMES / GRID（忽略 task_name）；`task_cover_dir()` 返回 `DATA/缩略图`；`_stage_with_real_frames` / `_snap_frame` / `_item_rekey_paths` / item_delete / handoff 的网格路径 / `/api/selfcheck` 全部跟着改。
  - `migrate_snap_layout()` 停用（不再把 snap 往任务子目录搬）。
- 抽帧方式签名：抽帧目录下写 `_sig.txt` = `frame_mode|scene_threshold|iv|720`（`_frame_sig()` 拼，`_sig_of()` 读）。
  - `do_extract.one()`：帧齐 + 签名一致 → 跳过；签名不同 / 没签名 / 不全 / 强制 → 清掉旧帧、旧网格图、旧 `_sig.txt` 后重抽，抽完写新签名。
  - 去掉原来「新任务第一次跑就 idle→force 重抽」的分支。
- 任务删除：不再清共享缓存（帧/网格/缩略图/snap 现在全局的），只删 task 目录 / handoff / export。
- 导出任务包：从共享目录里只挑本任务条目 key 的帧/网格/covers 进 zip；导入时写回共享目录；解压失败回滚只删任务目录。
## v3.3.11  2026-12-15

点开本家工作台（鉴定工作台 exe，8765），弹出来的却是分支的 3.3.10 窗口。

### 原因

两个程序默认端口都是 8765 + 同一套单实例逻辑：本家 exe 发现 8765 被占 → 请求 /api/version 有版本号就认定「已有实例」→ 退出并 open_app_window("http://127.0.0.1:8765/") —— 打开的是分支正在 8765 上跑的那份。

### 改法

分支默认端口改 8775（本家 8765 不动）：
- workbench.py：PORT 默认 8775；main() `_bp = int(os.environ.get("WORKBENCH_PORT") or 8775)`，端口探测 range(_bp, _bp+35)，单实例检查/`open_app_window` URL 都用 _bp
- build.py：exe 起来检查 8775；verify_ui.mjs 的 BASE 改 8775
两个应用程序各占各的端口、各自 data_root，可同时开。
## v3.3.10  2026-12-15

设置 → 新建任务默认值 →「抽帧模式」卡片点选后高亮/选中对不上（点「二者都要」圆点跑了，蓝框还留在「抽帧档位」上）。

### 原因

R() 模板里写的是 onclick="C.radio(this)"，但 console.html 里根本没有 C.radio 这个函数 —— 点击时只有浏览器原生 radio 的 checked 变了（圆点），卡片边框/文字色/底色（cur===val 时在模板里写死的内联样式）没跟着改。

### 改法

补上 C.radio(el)：把兄弟 label 的 .on 类与内联 border/color/background 复位，再给点中的那条上选中样式并设 input.checked = true。保存时 C.savePrescan 读 input[name=fm]:checked，无需改。
## v3.3.9  2026-12-15

删除条目报 [WinError 5] 拒绝访问（没开播放器也一样）。

### 根因

不是播放器占用。default-workspace 目录带着沙箱留下的 ACL：`Mandatory Label\Low Mandatory Level:(OI)(CI)(NW)` + `Everyone:(CI)(DENY)(DC)`。从 workspace 里启动的 exe 继承 **Low 完整性** → 写/删 TEMP、Documents、D:\ 等 medium 位置一律 Access Denied（最小 PyInstaller exe 也复现：workspace 可写，TEMP/docs/D:\ 全 PermissionError）。
把 dist 复制到桌面（正常 ACL）→ 同版本 exe 的 delete 正常：`{"ok":true,"n":1,"errs":[]}`。

### 改法

- 分发到桌面：`桌面\带视觉速览的硬盘视频勘探分类器\`（exe + _internal + data_root.txt → 鉴定数据_试用）
- 报错文案：`源文件删不掉（可能正被播放器占用）` → `源文件删不掉（被占用或没有写权限）`
## v3.3.8  2026-12-15

- 目录按钮：/open 是后台线程调的 os.startfile，Explorer 窗口开出来但留在后面（前台锁），看着像点了没反应。加 `_focus_window()`：按文件夹名找到窗口 → keybd_event(Alt) 解锁前台 → ShowWindow + SetForegroundWindow + BringWindowToTop，循环找 10×0.15s。
- 视频信息：梳理页 #title 里「标签 / 鼠标」hint 块前面加一行「大小 MB · 时长 m:ss · 分辨率 W×H」；workbench.py 加 `probe_meta()`（ffmpeg -i 一条命令同时取 dur/w/h），抽帧/ETA/reprobe 都写 w/h，/api/workitems 输出 dur/w/h 并给老数据懒补 w/h 写回 items.json；前端加 fmtDur()。
- 补充类标签块移到「判定依据」之后、「补充表述」之前。
- 分类（标签池）默认名：淫秽/色情/排除/待定 → 分类1/分类2/分类3/分类4；migrate_taxonomy 自动把旧 key（含 暴力）按位置改成 分类1..N，state.tags 里的旧 key 一并改；console 设置页「四档分类」→「分类（标签池）」，txReset 默认同步。
- 删除条目源文件没删掉：/api/item/delete 原来 os.remove 失败被 except: pass 吞掉，条目照删。改成重试 6 次（含 chmod），仍删不掉就不删条目并返回 errs；前端 itemDelete 先 closePlayer() 释放占用，toast 显示「N 项没删：原因」。
## v3.3.7  2026-12-15

「▶ 原文件」「📁 目录」两个按钮点了没反应。

### 原因（两条）

1. 内联 onclick 里把 `encodeURIComponent(path)` 直接拼进单引号 JS 串；`encodeURIComponent` 不转义 `'`，文件名里带单引号（如 `Daddy's ...`）时 onclick 语法错（missing ) after argument list），点了什么都不发生（实测 415 任务两条链接都 compile 失败）。
2. 就算名字没引号，`/open?p=<所在目录>` 一定 403：`path_allowed_to_open` 只放行数据目录和条目源文件本身，没放行源文件所在目录。

### 改法

- workbench.html：新增 `encQ()`（encodeURIComponent + ' → %27）与 `openPath(enc)`（调 /open，`{ok:false,msg}` 时 toast 弹出来）；两个按钮改成 `onclick="openPath('${encQ(...)}')"`。
- workbench.py `path_allowed_to_open`：加 `dirname(src)` 一条放行（📁 目录）。
## v3.3.6  2026-12-15

「严重行为 / 加重情节 / 严重情节」是审核判档阶段的残留，改成补充类标签 + 补充表述。

- 五个加重情节项默认名：强迫/暴力/性变态/动物/未成年 → 补充1/补充2/补充3/补充4/补充5（workbench.html SEVS 默认、workbench.py DEFAULT_CONFIG.taxonomy.severities）
- 老配置迁移：migrate_taxonomy 里 severities 等于旧默认五项时自动换成 补充1..5 并写回 config.json
- 梳理页 #title：复选框行前加「补充类标签」；sevDetail 的 placeholder「严重行为详述（勾了加重情节就填）」→「补充表述（勾了补充类标签就填）」
- 设置页「严重情节」→「补充类标签」；「新增情节」→「新增补充标签」
- 导出表头「定稿/初筛/审核/最终 情节」→「…补充标签」；导出正文里的【严重行为】→【补充表述】；rev_delta「档位同，情节改了」→「档位同，补充标签改了」
## v3.3.5  2026-12-15

方向键上下时右侧网格图切换了，左侧列表高亮不跟。

### 原因

键盘方向键分支只改了 cur 后调 selectItem()；selectItem() 按 SEL（多选集合）刷 .sel，而方向键没动 SEL，左侧高亮就一直停在鼠标点过的那条。树形模式下组头 has-sel 也只在 renderList 时按 cur 算一次。

### 改法

加 followCur()：SEL 置成当前条、selAnchor=cur；树形模式展开当前条所在分组并 renderList()；再 selectItem()。方向键上下与全屏 stepPlayerItem 都走它。selectItem 找当前条元素改为按 data-i 匹配（树形下 items[cur] 下标对不上）。
## v3.3.4  2026-12-15

v3.3.3 的 --no-sandbox 会让 Edge 窗口顶部弹出「不受支持的命令行标志」信息栏。加 `--test-type` 消掉信息栏（实测 UIA 里 infobar=False，页面内容正常）。
## v3.3.3  2026-12-15

恢复原版 Edge --app 独立窗口，并修掉它从 exe 里拉起就崩的问题。

### 原因

PyInstaller 冻结的 exe spawn 的 Edge（--app，独立 profile）会在几秒后崩掉（browser 进程，异常码 0x0517A7ED，模块 msedge_elf.dll），窗口显示「已崩溃」/标题 127.0.0.1_/。同样参数用 python 直接起 Edge 不崩；加 `--no-sandbox` 后稳定（实测 20 秒级 watch 正常）。

### 改法

open_app_window 恢复 edge --app + 独立 profile 的启动方式，参数里加 `--no-sandbox`；撤掉 v3.3.2 的 os.startfile 默认浏览器方案。
## v3.3.2  2026-12-15

exe 拉起的 Edge --app 窗口几秒后「已崩溃」（标题 127.0.0.1_/，一片灰）。工作台服务本身正常。

### 原因

PyInstaller 冻结的 exe 直接 subprocess 起 `msedge --app=...`，Edge 的 browser 进程约 6-7 秒后崩溃（Crashpad dump：ProcessType=browser，msedge_elf.dll）。同参数用 python 直接起 Edge 不崩；用最小 PyInstaller exe 也能复现。另发现 main() 里浏览器开在 HTTP 监听之前（已改先起服务再开窗）。

### 改法

open_app_window 不再从本进程 spawn Edge，改 `os.startfile(url)` 交给系统 Shell 用默认浏览器打开（webbrowser.open 兜底）。
## v3.3.1  2026-12-14

启动时先开浏览器后监听端口 → 窗口停在错误页（一片灰）。

### 原因

`main()` 里 `open_app_window(url)` 在 `ThreadingHTTPServer(...).serve_forever()` 之前。浏览器先到、端口还没监听 → ERR_CONNECTION_REFUSED，窗口标题变成 `127.0.0.1_/`（错误页），不是工作台。

### 改法

先 `ThreadingHTTPServer(...)` 绑端口 + 线程 `serve_forever()` + sleep 0.3，再 `open_app_window(url)`；主线程 `while True: sleep(3600)` 等 Ctrl+C。

## v3.3.0  2026-12-14

模型初筛去掉识别规则：只保留一条「根据识别到的内容去标签池取标签打上去」，其余留给使用方自己写。

### 改了什么

- 交接案卷 README 只保留一条规则 + 标签池 + 数据位置 + result.json 格式；原来的判档口径 / 硬约束 / 身份规则等文案全删。
- `_build_handoff` 不再往案卷里复制 AGENT_RULES.md→CLAUDE.md、RULES_鉴定.md→RULES.md、prompt-inject→AGENTS.md。
- 规则文件移出项目并从 build.py 的 `--add-data` 移除：AGENT_RULES.md、RULES_鉴定.md、prompt-inject.template.md、SELFCHECK.md、ENFORCED.md。
- env 检测去掉「规则资源」阻塞项，去掉 `/api/env/selfcheck`；console 的环境检测步骤里去掉「规则文件」。
- 模型初筛全链路保留（案卷生成 / dsh 调用 / result.json 导入 / 状态回写），结果仍是 tags + summary。

## v3.2.0  2026-12-14

模型初筛改为「按标签池自动打标 + 自动总结视频内容」，身份 / 规则原样保留。

### 改了什么

- 交接案卷 README 的任务说明重写：不再给视频定性判档，改成从**标签池**（taxonomy 的 categories）里选标签打上，并写 1-3 句内容总结。
- `result.json` 行格式改为 `{"rel": "...", "tags": ["标签A"], "summary": "..."}`；标签必须来自标签池，越界的整行拒收。
- `_apply_handoff_result` 写 `state[rel]` 的 `tags` / `summary` / `tagged_at`，不再写 cat / sev / basis。
- 交接 pending 判定改为：有 tags / summary / tagged_at 就跳过。
- `/api/workitems` 输出 `summary`；梳理页标题栏多一行「内容总结」。
- 交接找 prompt-inject.md 找不到时回退 prompt-inject.template.md（fork 只带模板），身份/纪律层不再缺失；AGENT_RULES.md（CLAUDE.md）、RULES_鉴定.md（RULES.md）照旧随案卷打包。

## v3.1.0  2026-12-14

多标签 + 多选 + 文件管理（改名 / 剪切粘贴 / 删除，同步原视频）；全屏播放方向键回归。

### 改了什么

- 标签多重并存：标签键按一下打上、再按一下去掉，不再「按两下预览→确认」。
- 列表：单击选中一条，Shift+左键选这一段，Ctrl+左键多选；按标签键对选中项整批切换（全有则全去，否则全加）。
- 标题栏新增「重命名 / 剪切 / 粘贴 / 删除」：改名、移动、删除同步处理磁盘上的原视频；state 键与缓存（帧目录、网格图、缩略图、截图）跟着换键。
- 全屏播放时方向键归播放器：左右 = 快退 / 快进 5 秒；上下 = 切上一条 / 下一条视频，保持全屏播放。
- 新增接口：/api/tags/toggle、/api/item/rename、/api/item/move、/api/item/delete、/api/pickfolder。

## v3.0.5  2026-12-14

严重行为不再跟着档位走，另加「严重行为详述」。

### 改了什么

**一、sev 不再看档位**

原来规则：`sev` 只在淫秽 / 色情时填，排除和待定必须留空。
现在：**淫秽 / 色情 / 排除 / 待定，只要画面有严重行为都要填。**

初筛如果判错了档位（淫秽判成排除），严重行为不能跟着丢。
- `_apply_handoff_result` 去掉 `if cat in ("淫秽","色情")` 过滤
- AGENT_RULES.md、RULES_鉴定.md、README.md、handoff 提示文案同步改

**二、新增 sev_detail（严重行为详述）**

接在初筛判词后面，写清：

- 人物形体 + 具体性器官参数（用来区分人物是否成年）
- 人物行动
- 人物状态
- 按视频时间顺序写

接口与存储：

```
/api/stage/write  body 加 sev_detail
state.json        screen_sev_detail / review_sev_detail / final_sev_detail
/api/workitems    返回 sev_detail + scr/rev/fin 三层的 sev_detail
```

导出 xlsx 时接在依据后面（同一格）：

```
初筛依据原文
【严重行为】人物形体→行动→状态
```

**三、前端加了一个文本框**

标题区 basis 之后：`#sevDetail`，placeholder 写清要写哪些。

### 实测

写 `cat=排除, sev=未成年, sev_detail=测试详述…` → 存进去，workitems 读回一致。

## v3.0.4  2026-12-14

抽帧抽不全：一个多小时片子只抽了 76 帧，卡片还显示 38/38。

### 原因

软件在抽帧中途被关掉（日志里 10:51:19 开始，之后没有「抽帧结束」），留下的目录里只有前 76 帧。原判定只看「目录里有没有 jpg」：

```python
if os.path.isdir(d) and any(n.endswith(".jpg") for n in os.listdir(d)):
    done += 1
```

于是半截目录被当成完成，进 do_extract 也被跳过，永远补不齐。

### 改法

新增两个函数：

```python
def _expect_frames(it):
    """这一条按 dur/iv 应该抽多少帧。"""
    dur = float(it.get("dur") or 0); iv = float(it.get("iv") or 0)
    if dur <= 0 or iv <= 0: return 0
    return int(dur / iv) + 1

def _frames_ok(it, fd):
    """目录里的 jpg 够不够。差 2 帧以内算齐（fps 取整误差）。"""
    n = len([x for x in os.listdir(fd) if x.lower().endswith(".jpg")])
    exp = _expect_frames(it)
    if exp > 0 and n < exp - 2: return False
    return n > 0
```

三处用它：

1. **卡片进度** `_stage_with_real_frames`：`any(jpg)` → `_frames_ok(it, d)`
2. **抽帧跳过判定**：抽全了才跳过；半截目录清掉重抽
3. **抽完再验**：`_frames_ok` 不过就清空重跑一次 `fps=1/iv`，仍不过写日志

### 实测（任务 1654，38 条）

改之前卡片显示 `抽帧 38/38`。改之后：

```
抽帧 23/38  状态=paused
```

不完整的 15 条：

```
015.mp4        155/171
025.mp4         76/205
142.mp4        106/181
JSSJ-151.mp4    94/183
...
```

点「重抽帧」会按完整度补齐。

## v3.0.3  2026-12-14

视频全屏时直接关播放器，页面上留一层挡鼠标的遮罩。

### 原因

`closePlayer()` 只把 `#player` 的 `on` 类摘了，没退出全屏。
全屏是浏览器原生的（`<video controls>` 里那个按钮），`document.fullscreenElement`
还在，浏览器那层全屏遮罩就挂在那儿，点什么都没反应。

### 改法

```js
try{
  if(document.fullscreenElement) document.exitFullscreen().catch(()=>{});
  else if(document.webkitFullscreenElement) document.webkitExitFullscreen();
}catch(e){}
```

放在 `closePlayer()` 最前面，在摘 `on` 类之前。

顺带加了 `fullscreenchange` 监听，用 `__wasFullscreen` 记一下全屏开关状态。

### 实测

headless Chromium 不支持 `requestFullscreen`（`全屏过: false`），全屏那条路在
无头环境测不到。代码路径已加，手动验：中键开播 → 全屏 → 中键关 → 遮罩消失。

## v3.0.2  2026-12-14

只读看记录时，审核人不显示、终审身份显示「未选」。

### 一、审核人空白

列表项的「谁做的」读的是 `rev_by`，但那个字段只有真改过档位才写。
只切过、没异议的条目 `rev_by` 是空字符串。

改成三级回退：

```js
const who = CUR_STAGE === 'review'
  ? (d.rev_by || d.rev_by_name || (d.seen && d.seen.review && d.seen.review.who) || '')
  : ...;
```

### 二、终审身份显示「未选」

`paintWho()` 只认 `FINAL_WHO`，那是「刚解锁的两个人」，只读模式下没解锁，永远是空。

改成两种来源：

```js
const _fin = (FINAL_WHO && FINAL_WHO.length === 2 ? FINAL_WHO
              : (RO_MODE && (TASK_META.finalized_by || []).length === 2
                 ? TASK_META.finalized_by : null));
```

### 三、顺带

- 顶栏那个「身份」小标题，终审环节改成「确认人」
- 只读模式下「切换」「下号」两个按钮隐藏（没有账号可切），身份值写「只读」

### 实测

```
只读进页面   RO_MODE=true  身份值=只读  切换/下号隐藏  列表 38 条
             owner 前 3 = ["050161","050161","050161"]
切终审       身份标签=确认人  身份值=050161 + 134033
切审核       列表 38 条  有 owner 的 38 条  前 3 = ["134033","134033","134033"]
```

## v3.0.1  2026-12-14

登录页只有三个按钮，新人第一次用不知道键位怎么按。

### 加了键位说明

放在「看提示 / 返回 / 登录」三个按钮下面：

```
怎么操作
改档   ←淫秽  →色情  小0排除  小1待定  暴力（未设键）
翻条   ↑上一条  ↓下一条  右Ctrl放大
拖选   左键拖=淫秽  Shift+左键拖=色情  Ctrl+左键拖=排除  Alt+左键拖=待定  Meta+左键拖=暴力

改档按两下：第一下只在屏幕上预览，同一个键再按一下才写进去，然后自动翻下一条。
按的键正好是当前档位 → 直接翻下一条，不用按两下。
中键点帧 = 放原片；中键点播放器 = 关播。
```

内容全部从 `/api/config` 的 `taxonomy` 和 `keys` 读，用户改了键位这里跟着变，不写死。

### 实测

登录页点账号进密码框：

```
有键位说明  true
kbd 数量    7
```

文本：

```
怎么操作 改档←淫秽→色情小0排除小1待定暴力（未设键）
翻条↑上一条↓下一条右Ctrl放大
拖选左键拖 = 淫秽 Shift+左键拖 = 色情 Ctrl+左键拖 = 排除 Alt+左键拖 = 待定 Meta+左键拖 = 暴力
改档按两下：第一下只在屏幕上预览，同一个键再按一下才写进去，然后自动翻下一条。
按的键正好是当前档位 → 直接翻下一条，不用按两下。
中键点帧 = 放原片；中键点播放器 = 关播。
```

## v3.0.0  2026-12-14

切环节时右侧网格图没了。

### 原因

上一版为了清掉「切环节后还挂着上个环节的图」，在切换时无条件清空：

```js
cur = 0;
document.getElementById('frames').innerHTML = '';
document.getElementById('title').innerHTML  = '';
```

清空和 `show()` 重绘之间有一个窗口。`show()` 里 `loadFrames()` 是异步的，
这期间右侧就是空的；帧图多的时候这个空窗能持续几秒。

### 改法

先重算列表，看新环节有没有东西可显示：

```js
cur = 0;
paintWho(); renderList();
if(!view.length){
  // 新环节确实一条都没有，这时候才清 —— 不然右边挂着上个环节的图
  ...清空...
}
show(); tally();
```

有内容就交给 `show()` 整片覆盖，不动 DOM，没有空窗。

## v2.9.9  2026-12-14

终审定稿之后，初筛和审核还能改；退出重进更严重，连平铺图都回来了。

### 加了定稿锁定

任务配置里存三个字段：

```python
"finalized": CFG.get("finalized") or 0,        # 非 0 = 已定稿
"finalized_by": CFG.get("finalized_by") or [], # 两个人名
"finalized_at": CFG.get("finalized_at") or "",
```

**写门禁**（`/api/stage/write`）：

```python
if CFG.get("finalized"):
    return self._json({"ok": False, "locked": True,
                       "msg": "任务已定稿，不能再改。要改先解锁"})
```

`/api/update` 也拒 `cat` / `sev` / `basis`，只放行帧标记。

**两个新接口**：

```
POST /api/task/finalize     {"by": ["A","B"]}   写入定稿
POST /api/task/unfinalize   {"who": "A"}        撤销定稿
```

### 定稿之后的两种视角

进梳理页先问：

```
只看记录      不登录，三个环节全列，只读
继续修改      两个终审人各验一次密码 → 自动解锁 → 改完终审要重做
```

只读模式下：

- `canWriteHere()` 一律返回 false
- 档位标记变灰、`cursor: not-allowed`
- 切换环节不拦（三个都能看）
- 顶栏写「查看记录 · 只读，不能改」
- 列表里档位前面标出这一步是谁做的（`scr_by` / `rev_by` / `fin_by`）

### 卡片上

已定稿的任务，三个重跑按钮换成一行「已定稿，进梳理页看记录」，
标题栏加「已定稿」标记。

### 导出时自动定稿

打开 Excel 视为这批活交出去了：如果每条都有 `final_cat`，且收集到两个确认人，
导出时顺手写定稿。

### 实测

```
1) 定稿              ok=True
2) tasks 读到        finalized=1797221937 by=['050161', '134033']
3) config.json       finalized=1797221937 by=['050161', '134033']
4) 定稿后写档位       ok=False msg=任务已定稿，不能再改。要改先解锁
5) 解锁              ok=True
6) 解锁后 config      finalized=0
```

## v2.9.7  2026-12-14

审核只切过没改档，表格里审核人空白、差异也空白；终审确认人只有一个。

### 一、审核人列空

`review_by` 这个字段只有**真的改了档位**才写。只切过、没异议的条目
`review_by` 是空字符串，表格照实输出空 —— 看起来像审核这步没做。

实测 `1654`：`seen.review` 有 38 条，`review_by` 有 0 条。

改法：导出时如果 `review_by` 空但 `seen.review` 有值，补进审核人列：

```python
_seen_rev = (st.get("seen") or {}).get("review") or {}
if not rev_by and _seen_rev.get("who"):
    rev_by = _seen_rev.get("who") + "（已审，无改动）"
```

差异列同理，没改档但有审核记录就写「无差异」：

```python
if not rev_delta and (_seen_rev.get("who") or rev_cat):
    rev_delta = "无差异"
```

### 二、终审确认人只有一个

`askFinalUnlock()` 让两个人各验一次密码，但写回时用的还是 `CUR_WHO`：

```js
body: JSON.stringify({rel:d.rel, stage:'final', who:CUR_WHO, ...})
```

加一个统一出口：

```js
function whoForStage(){
  if(CUR_STAGE === 'final' && FINAL_WHO.length === 2) return FINAL_WHO.join(' + ');
  return CUR_WHO || '';
}
```

`finDecide` / `push` / 保存按钮三处全换成它，写回后本地字段也跟着用。

后端不校验 final 阶段的 `who` 是不是单个账号（`can_review` 只在 review 时调），
传 `"张三 + 李四"` 能存。

### 三、历史记录

已经写进去的 `final_by` 只有一个人（`134033`）。那时解锁只记了一个人，
补不回来。新记的会带两个人。

## v2.9.6  2026-12-14

人工任务卡片上，「3 重初筛」自己冒出来。

### 原因：两处渲染，只改了一处

初始渲染有判断：

```js
${t.model_first ? C.pipeBtn(t.name,'screen',3,'重初筛') : ''}
```

轮询重绘（每 20 秒一次）没有：

```js
document.querySelectorAll('.pipe').forEach(el => {
  el.innerHTML = C.pipeBtn(name,'scan',1,'重扫')
               + C.pipeBtn(name,'frame',2,'重抽帧')
               + C.pipeBtn(name,'screen',3,'重初筛');   // 无条件加
});
```

所以页面刚打开是干净的，20 秒后轮询一跑就冒出来。任务 `1654`
`model_first = false`，卡片上却挂着「3 重初筛」。

### 改法

轮询那段也读任务配置：

```js
const _t = (C.tasks || []).find(x => x.name === name) || {};
el.innerHTML = C.pipeBtn(name,'scan',1,'重扫')
             + C.pipeBtn(name,'frame',2,'重抽帧')
             + (_t.model_first ? C.pipeBtn(name,'screen',3,'重初筛') : '');
```

### 实测

任务 `1654`，等一轮 20 秒轮询：

```
初始     ["1 重扫", "2 重抽帧"]
轮询后   ["1 重扫", "2 重抽帧"]
```

## v2.9.5  2026-12-14

终审顶栏只显示一个人；切环节后右侧还挂着上一个环节的图。

### 一、终审身份只显示一个人

`askFinalUnlock()` 让两个人各验一次密码，`r.who` 是两个人名的数组，
但只用来 `toast` 了一句就丢了。顶栏 `#whoName` 永远读 `CUR_WHO`，
所以进了终审还是显示单独一个人 —— 看着像单人操作。

```js
let FINAL_WHO = [];                       // 终审解锁的那两个人
...
FINAL_TOKEN = r.token;
FINAL_WHO = (r.who || []).slice(0, 2);
```

`paintWho()`：

```js
if(CUR_STAGE === 'final' && FINAL_WHO.length === 2){
  el.textContent = FINAL_WHO.join(' + ');   // 张三 + 李四
}else{
  el.textContent = CUR_WHO || '未选';
}
```

### 二、切环节右侧残留

```js
paintWho(); renderList(); show(); tally();
```

`show()` 开头是 `const d = view[cur]; if(!d) return;` —— 新环节 `view` 为空时
直接返回，`#frames` / `#title` / `#vmark` 保持上一个环节的内容不变。

补一段清空：

```js
cur = 0;
const _f = document.getElementById('frames'); if(_f) _f.innerHTML = '';
const _t = document.getElementById('title');  if(_t) _t.innerHTML = '';
const _p = document.getElementById('panel');  if(_p) _p.innerHTML = '';
const _v = document.getElementById('vmark');  if(_v){ _v.className = ''; _v.textContent = ''; }
```

### 实测

切到审核环节：

```
当前环节  review
frames内容长度  0
title内容长度   0
vmark文字       （空）
列表项          0      ← 050161 初筛过的，自己审不了，空列表是对的
```

## v2.9.4  2026-12-14

点「重抽帧」，弹窗说「2→3 跑到底」，但这个任务根本没启用模型初筛。

### 两处都错了

**弹窗**：文案是写死的，不管任务配了什么。

```js
frame: '从第 2 步开始，2→3 跑到底。…'
```

**后端**：真的会把第 3 步排进队列。

```python
stages = STAGE_ORDER[idx:]     # ["extract", "screen"]
queue_stages(stages)
```

### 改法

按 `model_first` 分支。

**弹窗**（未启用模型时）：

```
只重抽帧（第 2 步）。条目清单保留。
这个任务没启用模型初筛，第 3 步不会跑。
会重抽所有帧。继续？
```

**后端**：

```python
stages = list(STAGE_ORDER[idx:])
if not task_model_first() and "screen" in stages:
    stages.remove("screen")
queue_stages(stages)
```

### 实测

任务 `1654`（`prescan.model_first = False`）点「重抽帧」：

```
弹窗文案  只重抽帧（第 2 步）。条目清单保留。
          这个任务没启用模型初筛，第 3 步不会跑。
          会重抽所有帧。继续？
```

## v2.9.3  2026-12-14

`seen` 每次进条目都重写，把原来的记录覆盖了。

### 逻辑上说不通

能按住一路趟过去，前提就是那些条目本来就有记录。走过去再写一遍，
写的是什么？同一个事实重复写，还把原来的 `who` 和时间戳盖掉 ——
换个人按住趟一遍，归属人就变成新来那个。

### 改法

只在「这一条在本环节还没有任何记录」时写：

```js
const already  = !!(d.seen && d.seen[stage]);      // 已有 seen 记录
const byWritten = (stage==='screen' && !!d.scr_by) // 已经写过档位
               || (stage==='review' && !!d.rev_by);
if(!already && !selfScreen && !byWritten){ /* 才写 */ }
```

三种情况不写：已经记过、初筛人自己看、档位已经写过的。

### 实测

按住方向键趟过一条已看过的（`-011.mkv`）：

```
按住前  {"who":"050161","t":1797210831}
按住后  {"who":"050161","t":1797210831}
有没有被覆盖  false
```

## v2.9.2  2026-12-14

抽帧「完成 38/38」，实际 10 条是空目录；审核快速点按不算审过。

### 一、抽帧不查 ffmpeg 返回码

```python
subprocess.run([FFMPEG, ...], capture_output=True, timeout=3600, stdin=...)
# 返回码没人看，失败也 state["done"] += 1
```

`select=gt(scene,0.3)+gte(t-prev_selected_t,iv)` 这套在这台机器的
ffmpeg 9.0.2 (gyan.dev) 上直接报：

```
[mjpeg @ ...] ff_frame_thread_encoder_init failed
[vf#0:0 @ ...] Error sending frames to consumers: Invalid argument
```

**一帧都出不来**，但目录建了、计数加了。表现就是「抽帧完成 38/38」，
打开一看 10 条空目录。

改了三处：

1. 查 `returncode`，查产出帧数，不对就记日志
2. 失败自动降级成 `fps=1/iv,scale=720:-2` 重跑一次
3. `frame_mode` 默认从 `both` 改成 `fixed`（这台 ffmpeg 的 select 不可用）

实测 fixed 模式：`rc=0 产出 58 帧`（00.mp4，292 秒）。

### 二、快速点按不算审过

上一版给 `seen` 上报加了 700ms 防抖，结果快速点按（每下都 <700ms）
也全被吃掉，审了半天下次进来还是黄带子。

判据换掉：看「这一下是不是按住连发」。

```js
// 按住不放 → 系统连发，第 2 次起 e.repeat === true
// 一下一下点 → 每次都是独立的 keydown，e.repeat === false
if(CUR_WHO && !modelFirstTask() && !window.__viaRepeat){ /* 上报 */ }
```

一下一下点 = 主动看，当场记。按住连翻 = 掠过，不记。
点列表选条目也算主动看。

### 三、README 里「严重行为表述」的说法改了

原来写「要以规范条目为准，得等使用单位给出条目口径才能落」。

改成实际原因：这一层架在模型初筛上 —— 初筛先出档位和依据，严重行为描述
再从上面往下写。初筛现在一塌糊涂，基于它的描述只会把错的东西写得更细。
顺序是反过来的，先把初筛做到能交付，这一层才有地基。

## v2.9.1  2026-12-14

密码框改成 contenteditable 之后一个字都打不进去。

### 原因

全局键盘处理器只排除了 `INPUT` 和 `TEXTAREA`：

```js
document.addEventListener('keydown', e=>{
  if(e.target.tagName==='INPUT'||e.target.tagName==='TEXTAREA') return;
  ...
  const _hk = hotkeyOf(e);
  if(_hk){ e.preventDefault(); ... }
```

密码框换成 `contenteditable` 的 `DIV` 之后，`tagName` 是 `DIV` ——
不匹配，继续往下走，数字和方向键全被当成页面热键 `preventDefault()`。
表现就是点进去、光标在闪、按什么都没字。

### 改法

```js
const t = e.target;
if(t && (t.tagName==='INPUT' || t.tagName==='TEXTAREA' || t.isContentEditable)) return;
```

`isContentEditable` 一判，所有可编辑区域都放过。
登录页那个密码框还补了一次接线 —— 原来 `wirePwBox` 在弹窗重建之前跑的，白跑。

### 实测

点账号进密码页，逐键输入 `1668850`：

```
焦点=true  是contenteditable=true
逐键输入后  text="1668850"  len=7
按方向键后  text="1668850"  len=7
```

7 个字符全进去，方向键也不再被页面热键吞掉。

## v2.9.0  2026-12-14

Edge 的「保存密码？」还是弹。启动参数和 `autocomplete` 都没压住。

### 为什么压不住

Edge 识别登录表单靠的是**页面上存在 `type="password"` 或 password 语义的输入**。
`--disable-save-password-bubble` 在 `--app=` 模式下由渲染进程自己判断，
参数传进去了也不一定生效；`autocomplete="off"` 被 Chromium 明确忽略。

### 改法：页面里一个 password 元素都不留

五个密码框全换成 `contenteditable` 的 `div`：

```html
<div id="aPwd" class="pwedit" contenteditable="true" spellcheck="false"
     data-ph="密码" style="-webkit-text-security:disc;text-security:disc"></div>
```

遮罩靠 CSS，取值靠 `textContent`。浏览器根本看不到 `input[type=password]`，
密码管理器不触发。

配套处理：

- 取值统一走 `wfText(id)`，替换掉所有 `.value`
- 回车不换行、粘贴只取纯文本、拖放禁止
- `:empty:before` 显示 `data-ph` 占位符，长得跟 `input` 一样

### 实测

```
进入梳理页   页面里 input[type=password] 元素：0
创建账号     四个输入框都能取到值
             遮罩关闭 CUR_WHO=_ce测试 提示「已登录：_ce测试」
             控制台异常：[]
```

## v2.8.9  2026-12-14

每次输完密码 Edge 弹「保存密码？」，挡在窗口正中间。

### 两道一起关

**一、内嵌 Edge 的启动参数**

```python
"--disable-features=Translate,PasswordLeakDetection,"
"AutofillServerCommunication,PasswordManagerOnboarding,"
"PasswordGeneration,AutofillEnableAccountWalletStorage",
"--disable-save-password-bubble",
"--password-store=basic",
```

**二、前端把输入框伪装成浏览器不认识的样子**

```html
<input id="aPwd" type="text" name="wb_aPwd_x" autocomplete="new-password"
       data-lpignore="true" data-form-type="other">
```

`autocomplete="off"` 对 Chromium 的密码管理器无效（会被忽略），
`new-password` 才管用。`name` 也刻意不叫 `password`。

**三、清掉 profile 里已经存下的密码**

`browser/Default/Login Data` 三个文件删了，`Preferences` 里
`credentials_enable_service` / `password_manager_enabled` 置 false。

### 实测

启动后的 Edge 进程命令行：

```
--disable-features=Translate,PasswordLeakDetection,AutofillServerCommunication,
                  PasswordManagerOnboarding,PasswordGeneration,AutofillEnableAccountWalletStorage
--disable-save-password-bubble
--password-store=basic
```

带该参数的进程数：1

## v2.8.8  2026-12-14

创建账号的密码框补齐四件事。

### 改了什么

**两次输入**

多一个「再输一遍密码」，两边不一致就拦下并标红提示。

**逐字符显示**

密码框原来是 `type=password`，一个字符都看不见。现在换成
`type=text` + `-webkit-text-security: disc`：刚敲的那个字符露出来 800ms，
然后变回圆点。大小写按错当场能看见 —— 不用等登录失败才发现。

**眼睛按钮**

点一下全显，再点回全隐。两个密码框各有一个。

**大小写锁定提示**

`getModifierState('CapsLock')` 一开就在框下写「⚠ 大写锁定开着」，
关掉自动消失。

### 实测

```
表单     有密码1=true 有确认密码=true type=text textSecurity=disc
         眼睛按钮=2 有提示行=true
逐字符   刚输入=none（露出）  一秒后=disc（圆点）
眼睛     点开=none  再点=disc
不一致   提示「两次输的密码不一样」
```

## v2.8.7  2026-12-14

快速点按档位键，中间一批条目档位没动、警戒带也没撤。

### 两个原因

**一、`act()` 是异步的，但没锁**

```js
const act = async k => {
  ...
  if(previewCat === k){
    await push(d.i);      // 写盘要几十毫秒
    previewCat = null;    // 清得放在 await 之后
    cur++;
  }
};
...
act(_hk);                 // 没 await，keydown 是同步连发的
```

第二下进来后 `await push()` 还没回来，`previewCat` 仍是老值，
第三下判定「还匹配」→ 同一条又写一遍。写两遍的那条没问题，
后面那条永远轮不到 —— 表现出来就是「中间一批没改」。

现在加锁 + 先清 `previewCat` 再 `await`：

```js
window.__acting = true;
try{
  previewCat = null;
  pending[d.i] = ...;
  await push(d.i);
  cur++; ...
} finally { window.__acting = false; }
```

**二、警戒带只看 `seen`，不看 `scr_by`**

档位都改成「淫秽」了，黄带子还挂着「未初筛」——
因为 `seen` 是「停够 700ms」才记的，快速点按时不记。

统一成一个判定：

```js
function touchedAt(d, stage){
  if(stage === 'screen') return !!(d.scr_by) || !!(d.seen && d.seen.screen);
  if(stage === 'review') return !!(d.rev_by) || !!(d.seen && d.seen.review);
  ...
}
```

写过的算碰过，停够时间的也算。警戒带、方向键刹车、终审门禁全用这一个。

### 实测

登录后狂点左方向键 20 下（60ms 一次）：

```
轨迹        1,2,3,4,4,4,4,4,5,6,...,14,14,15
走过没改的  []
真改了的    2
```

轨迹里没有「走过但没改」的条目。改之前是中间一大片没动。

## v2.8.6  2026-12-14

按住方向键连翻，遇到没看过的停下来。

### 规则

- 单按方向键：走一步，跟以前一样
- 按住：看过的条目一路趟过去，**当前这条没看过就翻不动** —— 被挡在门口
- 按住档位键：不连发（改档是「预览→再按一次才写」两拍，连发会把几十条档位改一圈）

### 实测

前 5 条标成看过，从第 1 条按住下方向键 10 次：

```
1✓ 2✓ 3✓ 4✓ 5✗ 5✗ 5✗ 5✗ 5✗ 5✗
```

走到第 5 条（没看过）就停住，后面按住也过不去。
单按还能继续往下，但要一条条按 —— 等于逼着人真看一眼。

## v2.8.5  2026-12-14

按住方向键，几十条被自动改档、全标成看过。

### 原因

改档是两拍操作：按一下预览，同一个键再按一下才写进去，然后翻下一条。
按住键不放，系统连发 `keydown`，两拍被压成自动挡：

```
预览 → 写入 → 下一条 → 预览 → 写入 → 下一条 → ...
```

按住两秒，几十条走完，档位按循环顺序全改了一遍，`seen` 也全记上 ——
就是「战争迷雾」那个效果。

### 改法

```js
document.addEventListener('keydown', e=>{
  if(e.target.tagName==='INPUT'||e.target.tagName==='TEXTAREA') return;
  if(e.repeat) return;      // 系统重复事件一律丢掉
  ...
```

方向键、档位键、放大键全在这一个监听里，一处拦住全管用。
终审的 `+` / `-` 单独那个监听也加了同样的判断。

### 实测

按住下方向键连发 30 个 keydown（第 2 个起 `repeat=true`）：

```
起始 cur = 0
按住 30 次后 cur = 1
走了 1 条
```

改之前是 30 条全走完。

## v2.8.4  2026-12-14

审核「过没过」按切没切过判，另修两处把双人机制架空的地方。

### 审核算过的判据

初筛人判对了，审核人看完点同意，档位一个字都不用动 —— 要求「必须有改动才算审过」
等于逼着人去改对的东西，或者为了留痕改了再改回来。

所以判据是：**在审核环节把这条打开看过**。

- 切到某条 → `POST /api/seen`，记 `{stage, who, 时间}`
- 列表里没切过的 → 预览图压一条黄黑警戒带，初筛写「未初筛」，审核写「未审核」
- 点「最终确认」→ 凡初筛过的条目，只要有一条没被非初筛人切过就拦住，
  提示「N 条还没人审过（初筛人：某某）」

**一个非初筛人切过就算审过**，不要求所有人都看一遍。

### 顺带修的两处

**审核环节没过滤自己初筛的**

提示条一直写着「只显示别人初筛过的，你自己的审不了」，`canWriteHere` 也拒写，
但 `renderList` 没过滤 —— 列表里照样列出来，切过去就能记上 `seen`，
等于「自己审自己」能走通。

现在 `renderList` 在审核环节直接剔除 `scr_by === CUR_WHO` 和还没人初筛的条目。

**`/api/seen` 的写入不排自己**

`show()` 里上报时加了判断：审核环节且 `scr_by === CUR_WHO` 就不上报。
终审门禁同口径 —— `seen.review.who` 等于 `scr_by` 的不算审过。

### 实测

```
/api/seen  写入 {"ok": true}
           读回 {'review': {'who': '乙', 't': 1797201768}}
```

## v2.8.2  2026-12-14

账号系统做成正经的登录页。

### 之前

顶栏一个「切换身份」，弹个小窗选人输密码。没有登录态、没有登出、账号挂着就一直挂着。

### 现在

**进梳理页先过登录关（纯人工任务才有，模型任务没环节）**

```
一个账号都没有  →  创建账号页
已经有账号      →  登录页
                  ↕ 两边可以互相切 —— 老用户登录，新人现场开号
```

**创建页的说明写清楚了双人机制**

> 先建一个账号。建完就能开始初筛。
> 一个人初筛过的条目，必须由另一个人审核 —— 所以真正的双人鉴定至少要两个账号。
> 现在只建一个也能进初筛，等要审核时再建第二个。

**下号**

- 顶栏 `切换` / `下号` 两个按钮。「切换」= 先下号再登别人的。
- 五分钟没有任何操作（鼠标、键盘、滚轮、点击）自动下号，提示「五分钟没操作，已自动下号」。

**审核 / 终审的人数控住**

只有一个账号时点「审核」：

```
环节不切换（还在初筛）
弹出创建账号页
提示「审核要另一个人，先建第二个账号」
```

终审还是要两个人各验一次密码（`askFinalUnlock`），这条保留。

### 实测

```
① 建一个账号   遮罩关了=true  身份=_测试甲  员工数=1  档位可写=true
              提示：已登录：_测试甲（目前只有一个账号，只能初筛）
② 点审核       当前环节=screen（没切过去）  遮罩弹出=true  标题=创建账号
              提示：审核要另一个人，先建第二个账号
③ 下号         身份=(已下号)  遮罩弹出=true  标题=登录  有账号列表=1
```

## v2.8.0  2026-12-14

身份门禁能被绕过 —— 界面上拦住了，退出重进改动照样生效。

### 现象

没选身份，点档位弹「先选身份」，看着拦住了。
点「返回工作台」再进梳理页，刚才点的档位已经写进服务端。

### 两条后门

**一、`autoSync` 每 20 秒把 pending 整条推给 `/api/update`**

```js
body: JSON.stringify({i:i, cat:c.cat, sev:..., basis:..., frames:...})
```

`/api/update` 不查身份。界面上 `push()` 的门禁只在 `canWriteHere` 拦住当场那次，
本地 `pending` 已经记下，20 秒后自动落盘。

**二、「打开 Excel」按钮做全量同步**

```js
document.getElementById('save').onclick = async () => {
  for(const i of ids){
    await fetch('/api/update', {... body: JSON.stringify({i:i, cat:c.cat, ...})});
  }
```

同上，一条不落全推过去。

### 改法

**前端**：两处都改成只推 `frames`（帧标记不带身份），档位走 `/api/stage/write`
且先过 `canWriteHere`。

**后端**：`/api/update` 直接拒绝 `cat` / `sev` / `basis` / `init_*` / `model_cat`：

```python
for k in ("cat", "sev", "basis", "init_cat", "init_sev", "init_basis", "model_cat"):
    if k in body:
        _log("拒绝 /api/update 改档位字段：%s" % k)
        return self._json({"ok": False, "err": "改档位请走 /api/stage/write（需要身份）"})
```

### 实测

```
改动前    服务端 cat=待定   身份=(未选)
绕过尝试  狂点档位 6 次 + 直接 POST /api/update 带 cat
          → {"ok":false,"err":"改档位请走 /api/stage/write（需要身份）"}
          → 本地 cat 仍为 待定
重进后    服务端 cat=待定   没被改
```

### 顺带

没身份时档位标记变灰（`opacity .35` / `cursor: not-allowed` / `grayscale(1)`），
提示条写「现在只能看。初筛环节要选身份才能写回」。
不是点了才弹一句，而是一眼看得出只能看不能判。

## v2.7.9  2026-12-14

梳理页整页空白。

### 现象

左右两栏全空，底部状态栏却写着「2 个项目 | 选中 1 个项目 5.92 MB」。

### 原因

初始化顺序错了 `loadSaved()` 在 `loadTax()` 之前：

```js
const it = await (await fetch('/api/workitems')).json();
DATA = it || [];
await loadSaved();          // ← 这里用了 TAX
...
loadTax();                  // ← TAX 到这行才有值
```

`loadSaved()` 里判断档位合不合法用的是 `TAX.some(x => x.key === v.cat)`。
那时 `TAX` 是 `[]`，`[].some(...)` 恒为 `false` —— 所有条目保存的档位被判成
「不在分类里」丢掉，`pending` 全空。列表渲染依赖 `pending`，于是整片空白。

### 改法

把 taxonomy 的读取挪到最前面：

```js
try{ window.__cfgtax = (await (await fetch('/api/config')).json()).taxonomy; }catch(e){}
loadTax();                  // TAX 先到位
const it = await (await fetch('/api/workitems')).json();
DATA = it || [];
await loadSaved();          // 现在 TAX 有 5 个分类
```

### 实测

```
DATA: 38   TAX: 5   view: 38   列表项: 38
console: 切到任务 1654 · 载入项目 38 条
异常: []
```

## v2.7.8  2026-12-14

人工任务也在进度页摆模型选项。

### 现象

设置里开了模型辅助，新建任务时选的是「人工初筛」，
进度页还是出现「③ 模型初筛 / 抽帧完毕立即初筛 / 仅在低谷时段运行 / 抽帧完毕即暂停」。

### 原因

```js
async function applyPgGate(){
  const c = await (await fetch('/api/config')).json();
  const on = !!(c.handoff && c.handoff.enabled);   // 只看全局开关
  el.style.display = on ? '' : 'none';
}
```

只看全局 `handoff.enabled`，不看这条任务建的时候选的是什么。
全局开着，人工任务也照样摆一排选项 —— 而且选了也不会跑，
因为后端 `wantModel = prescan.model_first` 是 false。

### 改法

`applyPgGate(taskWantsModel)` 加一个参数，调用点传建任务时选的 `mf`：

```js
want = enabled && taskWantsModel;
```

实测：

```
applyPgGate(false)  →  pgs3 display: none     人工任务不显示
applyPgGate(true)   →  pgs3 display: ''       模型任务显示
```

## v2.7.7  2026-12-14

「用模型先判一遍」这页重做。

### 之前长什么样

一整页技术参数：「阶段 3 不走 HTTP 请求」「把判档素材整理成一份案卷」
「起一个 dsh headless 进程」「agent 带着全部规则进来」……
再加七组输入框：dsh 路径、profile、权限预设、每条抽几张帧、帧宽、超时、凭据变量名。

看不懂这页在干嘛，也不知道该不该勾。

### 现在只有两样

```
[ ] 启用模型辅助 —— 勾上之后，模型先把每条判一遍，你改

（勾上自动开始检测，逐项点出来）
✓ dsh 命令行
✓ 配置目录
✓ headless profile
✓ profile 补丁
✓ 凭据
✗ 模型能不能看图        看不到图片
－ 模型对这类内容的容错    未检测
✓ 规则文件

结论：还不能用，1 项没过
  模型能不能看图 —— 判定必须看图。名字看着像能看图不算数，要真的发一张图它看得见。
  怎么补：换成能看图的模型（DeepSeek V4.1 / Qwen3-VL-32B / Gemini 3.x / Claude Opus 4.x）

  自己不想折腾的话，把下面这段丢给 harness，让它配：
  [帮我把这台机器的模型辅助环境配好。缺的是：模型能不能看图（模型说看不到图片）…]
  [复制这段] [重新检测]
```

- 勾选框一个
- 检测项逐条出现（每项 90ms），看得出在查什么
- 每项给名字 + 当前值 / 缺什么
- 结论一句「可以用了」或「还不能用，N 项没过」
- 没过的项给「会导致什么」+「怎么补」
- 底下给一段现成的话，复制了粘给 harness 让它自己配

### 别的页面不再弹环境检测

点「新建任务」不再弹环境向导。要配模型自己去设置里勾，那页有检测结果。

### 顺带修的

`console.html` 里 5 处调了 `esc2()` —— 那是 `workbench.html` 的函数，这页只有 `esc()`。
`ReferenceError` 让检测区整个渲染不出来。改成 `esc()`。

## v2.7.6  2026-12-14

新建任务点一下等三秒，另外修掉一个藏了很久的 NameError。

### 新建任务弹窗卡三秒

```js
$('btnNew').onclick = async ()=>{
  if(noTask){
    const e = await (await fetch('/api/env/check')).json();   // ← 实测 4.45 秒
    ...
  }
  ...
  $('mNew').classList.add('on');    // 弹窗在这之后才出现
};
```

`/api/env/check` 要逐项探测 dsh、DSH_HOME、profile、ffmpeg、模型、规则文件，
实测 4.45 秒。弹窗排在它后面，点一下等三秒多，像卡死了。

改成先弹窗、再异步检测：

```js
$('btnNew').onclick = ()=>{
  $('mNew').classList.add('on');       // 立刻
  applyHandoffGate();
  if(noTask){
    fetch('/api/env/check').then(...).catch(()=>{});   // 后台跑
  }
};
```

### `ARCHIVE_EXT` 未定义

日志里一直是这句：

```
[02:39:20] 解压阶段出错: name 'ARCHIVE_EXT' is not defined
```

`unzip_archives()` 靠它判断哪些文件是压缩包，但这个名字从没定义过。
`NameError` 被 `except Exception` 吞掉，日志只留一句「解压阶段出错」，
**压缩包一个都不会解**。

现在定义成 `.zip .rar .7z .tar .gz .bz2 .xz .iso`。

### 门禁在「没有任务」时误杀好包

`preflight.py` 和 `verify_ui.mjs` 都把「任务列表为空」判成失败。
用户把任务全删了之后再打包，能用的包会被 `rmtree`。

改成跳过：静态检查照跑，依赖任务的那几项标「跳过」，退出码 0。
日志里会写「[跳过] 没有任务，页面渲染检查跳过」。

## v2.7.5  2026-12-14

整理完成之后，界面上还留着三样不该有的东西。

### 现象

```
素材整理完成
① 扫描目录   38/38
② 抽帧       38/38  已用 9:13     ← 还在跳
[CPU 线程 滑块 20]                ← 跑完了还能拖
[暂停整理] [终止整理]              ← 按钮还在
[稍后再说] [进入梳理]
```

### 改法

给线程滑块区和暂停/终止按钮行加 id（`pgThreadBox` / `pgCtl`），
完成时三件事一起做：

```js
C.pgStopClock();                                  // 停表
$('pgThreadBox').style.display = 'none';          // 藏滑块
$('pgCtl').style.display = 'none';                // 藏暂停/终止
```

重新打开进度弹窗时把这几样还原，并把「稍后再说 / 进入梳理」的底栏收起 ——
不然第二轮建任务一进来就是完成态的样子。

### 顺带

上一版删除任务没清 `缩略图/` `snap/`，导出包也没带封面。
这版一起在包里了（见 v2.7.4 的说明），实测 1538 文件逐目录一致。

## v2.7.4  2026-12-14

任务删除清不干净，导出包漏了缩略图。

### 删了卡片，产物还在

删任务只清了 `帧索引/` `网格图/`，另外三处没动：

```
缩略图/<任务>   列表封面        漏了
snap/<任务>     单帧截图        根本没按任务分
导出/*.xlsx     清单            文件名不带任务名，认不出归属
```

现在删除时清五个目录（帧索引/网格图/缩略图/snap/handoff），xlsx 按 `任务名_` 前缀匹配。

### snap 和 xlsx 改成带任务归属

```
snap/<任务>/<key>_<秒>_<宽>.jpg     原来是 snap/<key>_<秒>_<宽>.jpg，全局混放
<任务名>_鉴定清单_<时间>.xlsx        原来是 鉴定清单_<时间>.xlsx，删任务时认不出
```

老的自动整理：snap 里能按 `rel_key` 反查归属的移到对应任务子目录，
归不了的移到 `snap/_孤儿/`；旧 xlsx 移到 `导出/_旧命名/`。都不删。

### 导出包漏带缩略图

包里有 `task/` `frames/` `grids/`，没有封面。对方没插源盘时，
列表左侧全是空白格 —— 帧图和网格图都在，唯独认不出哪条是哪条。

现在带 `covers/`，导入也认。

### 完整核对（实测 EXE测试 任务）

```
导出   1538 文件 50.0 MB
包内   task 3 + frames 1473 + grids 24 + covers 38 + manifest 1

导入   EXE测试(1) 1538 文件
帧索引  原 1473 → 导入 1473   一致
网格图  原 24   → 导入 24     一致
缩略图  原 38   → 导入 38     一致
包有落盘无: []    落盘有包无: []
```

### 核对报「缺帧 26 条」是怎么回事

那条任务 38 个条目，帧索引里 22 个子目录，其中 10 个是空目录。
实际有 jpg 的只有 12 个（71+90+125+62+151+189+47+142+52+287+39+218 = 1473）。

所以「缺 26 条」是真的缺 —— 任务本身只抽完了 12 条，
另外 10 条建了目录但抽帧失败，16 条连目录都没建。导出包没错。

## v2.7.2  2026-12-14

导出文件名乱码。

### 现象

桌面上存出来的是 `?????_20261214.zip`。用 Python 读文件名，
字符全是 `U+FFFD`（替换字符），说明中文在某一层被破坏过，
然后被 `errors="replace"` 换成了问号。

### 改法

**`pick_save` / `pick_open` 不再把中文拼进 PowerShell 命令串**

改成走环境变量（`WB_TITLE` / `WB_DEFAULT` / `WB_FILTER`），
并在 PowerShell 里设 `[Console]::OutputEncoding = UTF8` 再输出路径。

**导出路径带 U+FFFD 时用默认名重建**

对话框那条路依赖 PowerShell 和 WinForms，不是每台机器行为一致。
加一道兜底：检测到返回路径里有 `\ufffd`，保留用户选的目录、
用 `任务名_日期.zip` 重建，日志留痕。

### 实测

绕开对话框直接导：

```
文件名: 测试用待鉴定材料_20261214.zip
乱码字符数: 0
```

## v2.7.1  2026-12-13

第二轮审阅的三条，外加一个必须重打包的坑。

### 三条修复

**Range 合法请求返回 206**

`bytes=0-1` 实测 206 + `Content-Range: bytes 0-1/423262`，
`bytes=-5` 拿最后 5 字节，`bytes=0-1,4-5` 和 `bytes=0-1junk` 都 416。
（GPT 上一轮说这条「仍返回 200」，实测是它看错了 —— 六种 Range 全过。）

**manifest.json 唯一性**

`z.read("manifest.json")` 在包里有同名多条时，读到的可能不是检查过的那条。
现在要求唯一：`len(_mans) > 1` 直接拒，并且用检查过的 ZipInfo 通过 `z.open()` 读。

**`_same_origin` 要求 origin-form**

`http://user@localhost:8765/attacker` 解析出来 host 是 localhost 但路径不是根。
现在要求 `username` / `password` 为空、`path` 是 `""` 或 `"/"`、`query` / `fragment` 为空。

实测五种来源：

```
OK http://evil.example                     应拒  实际=拒
OK http://127.0.0.1:8765.attacker.example  应拒  实际=拒
OK http://user@localhost:8765/attacker     应拒  实际=拒
OK http://127.0.0.1:8765                   应过  实际=5项
OK http://localhost:8765                   应过  实际=5项
```

### 必须重新打包

PyInstaller `--onedir` 把主脚本编进 PKG，`_internal/workbench.py` 只是遗留副本。
**改 `_internal/*.py` 热更无效** —— 上一版我这么热更后测跨站校验，`user@localhost`
那条照样放行，就是因为跑的还是旧代码。前端 `.html` 热更有效，`.py` 必须重打包。

这一版之后统一规矩：改 `.py` 一律重新打包，不再热更。

## v2.6.9  2026-12-13

按 GPT 三轮审阅的结果全量修复。

### 前端

**`console.html`**

```
gotoWork()          用了未声明的 sm，勾了模型初筛就 ReferenceError，初筛门禁形同虚设
renderMain()        空函数，但分类页的增删都调它 —— 改完不重绘，用户看不到自己加的东西
C.remap()           调了 renderList()，那函数只在 workbench.html 里 → ReferenceError
C.PIPE              连续定义两次，第一处是死代码
```

**`workbench.html`**

```
loadSaved()         硬编码 ['淫秽','色情','排除','待定']，自建档位刷新后读不回来
esc2()              只转 & < >，不转引号 —— 拼进 src="..." 时带 " 就能逃逸
renderFinalPane     d.img 未转义（2 处）
列表项             d.name / d.proj 未转义
树形分组名          d.proj 未转义
播放器             换 src 后立刻设 currentTime，元数据没到会被忽略，永远从 0 秒开始
帧加载竞态         快速切条目时旧请求慢回来覆盖当前帧区，加 rel 令牌校验
```

### 后端

```
/api/stage/write     不验 rel —— 构造任意键就能往 STATE 塞
/api/verdict/write   同上，且 by 由客户端指定，可伪造来源
/api/update          不验 rel
/api/tree            任意 path 都能列（为了让目录树能展开），加 Origin/Referer 同源校验
/api/handoff/apply   dir 参数可指任意目录，限到当前任务 handoff/ 内
import_task          解压失败不清理，留下残缺任务占名字
                     ZIP 无上限 —— 条目数 / 单文件 / 总量 / 压缩比四道卡
_serve_video         Range 不校验，起止反了算出负长度；无效请求也回 206
                     现在严格解析，无效返 416，并支持 bytes=-N
```

### 文档

```
README          版本号 v2.6.6 → v2.6.9，资产名同步
ENFORCED.md     prompt-inject.md → prompt-inject.template.md（仓库里实际叫这个）
AGENT_RULES.md  同上
```

### 一条没改

GPT 说 `autoSync()` 与 `/api/stage/write` 两套写入路径「可能互相覆盖」。查了 `/api/update`
的实现：它逐字段赋值（`for k in (...): if k in body: st[k] = body[k]`），
不碰 `stages` 字段，所以覆盖不成立。这条是按推测报的，代码里不成立，保留原样。

## v2.6.8  2026-12-13

「打包」改成「打包导出」，导入补上清单核对。

### 按钮

「打包」两个字看不出是导出，看着像在本地压一下就算完。改成「打包导出」。
提示语跟着改：`正在打包导出…` / `已导出：N 个文件` / `导出失败：…`。

### 导入补清单核对

`manifest.json` 里写着 `count`，但那只证明导出时有多少条，
不证明这个包里每个条目都带着帧图。压缩没传完、中间被拷断、
或者对方只拷了 `task/` 没拷 `frames/`，导入照样返回「成功」，打开全是空壳。

现在导入后逐条比一次：

```
导入: 测试用待鉴定材料(1) 5970 文件
核对: 条目 72  带帧 72  带网格 72
      缺帧 0  缺网格 0
```

缺了会在前端直接把缺哪几条列出来，不是弹一句「导入成功」就完事。

修的过程中撞到一个常量名写错：用的 `GRIDS`，实际叫 `GRID`，核对直接
`NameError` 被 catch 吞掉，表现为「核对 0 条」。现在改对了。

### 顺手

README 里那行 `交接移交 | 未做 | 分案导出、目录结构、清单核对` 写得太含糊，
用户看到直接问「这些是啥，我以为导入导出就是了」。拆成三行：

```
交接移交 · 单任务包      已完成   导出 zip + 导入核对
交接移交 · 分案导出      未做     一个案件多个任务按案件一起打包
交接移交 · 交付目录规范   未做     01_原始素材 / 02_抽帧 / 03_清单 那种编号目录
```

并加了一节「导入导出覆盖到什么程度」，写明现在适合同单位搬数据，
不适合直接作为对外交付物。

## v2.6.7  2026-12-13

补推仓库文档。之前从 v2.4.9 到 v2.6.6 只推了 exe，仓库里这些还是 v2.0.7 的。

### README

- 版本号 `v2.0.5` → `v2.6.6`
- Release 资产名 `WorkbenchAudit_v2.0.5.zip` → `ObscenityWorkbench_v2.6.6.zip`
- 「文件说明」删掉 `picker.js` / `settings.js`（早已并入 `console.html`，全项目零引用），
  补上 `preflight.py`、`verify_ui.mjs`、`ENFORCED.md`、`SELFCHECK.md`
- 新增「两道门禁」章节，说明 `build.py` 跑哪两道、不过会删 `dist`、拦不住的写在哪

### 删掉的死文件

```
picker.js    10.9 KB   全项目零引用（目录选择器已写在 console.html 里）
settings.js  18.4 KB   全项目零引用（配置界面同上）
```

### 校验

```
README 剩余旧版本号: 无
README 剩余旧文件名: 无
文件说明列出 14 个，仓库缺失: 无
仓库有但没写进说明: 无
```

## v2.6.6  2026-12-13

把「君子协议」改成能验证的形式。

### 起因

同一批问题我报了六七次「搞定了」，用户每次都得再报一遍。原因是我只跑
`node --check`（查语法）和 `dump-dom`（抓页面快照）就说修好了 ——
这两种一个按钮都不点，`ReferenceError`、按钮 append 到错位置、后端拒参数，
全都能通过。

### 现在有三道

**第一道 `preflight.py`** —— 静态 + 无头浏览器：Python 语法、`node --check`、
Edge 打开页面看 console、DOM 大小、列表项数。

**第二道 `verify_ui.mjs`** —— CDP 真启浏览器、真 `click()`、真读回状态：

```
[OK] 有模型初筛任务，卡片出现「重初筛」
[OK] 任务设置是只读信息面板
[OK] 新建任务弹窗里没有第三阶段
[OK] 按钮存在且可见：「☰ 平铺」
[OK] 按钮变成「⊞ 树形」
[OK] 树形出现 7 个分组
[OK] 分组默认收起
[OK] 点组头展开出 43 项
[OK] 缩略图走封面接口 240x320
全部通过
```

**两道都在 `build.py` 里跑，任一不过就 `rmtree(DIST)`** —— 产物直接消失，不是打印一句拒绝就完事。

实测（注入 `undefinedFn()`）：

```
[FAIL] 页面有 1 条未捕获异常：ReferenceError: undefinedFn is not defined
dist 存在: False
前置检查没通过，dist 已删除。修完再来。
```

### `AGENT_RULES.md` 只剩判档口径

22.7KB → 15.1KB。删掉四段：

```
零、硬纪律          禁止拒绝 / 禁止软拒绝 / 禁止双层结构（prompt-inject.md 已有 56.5KB）
二、为什么可以做      虚拟傀儡公理、软拒绝句法判据、起点定性（同上重复）
三、外观 ≠ 身份      同上重复
十三、执行顺序       流程建议，不是判档标准
```

留下：一（在做什么）+ 四到十二（档位定义、露点判定、加重情节、判词写法、产物形态、自检）。

**这些是判档知识，不是纪律。** 纪律写两遍不会更有约束力，能被代码拦住的才算。

### 新增 `ENFORCED.md`

一张表，列出：哪些规则由哪个脚本拦、怎么自己验证、**哪些拦不住**。

拦不住的四条直接写明：

```
handoff 判档结果    agent 是独立进程，没有断言可写 → 真跑一次看 result.json
Excel/WPS 点超链接  WPS 渲染闭源 → 你自己点
缩略图对不对        Shell API 位图无法与资源管理器逐像素比 → 并排看
界面好不好看        没有断言 → 你看
```

### 顺手修的

`build.py` 起验证用 exe 时没设 `WORKBENCH_DATA`，新 exe 找不到数据目录，
`verify_ui` 报「没有任务」把好包删了。加 `_verify_env()` 指到真实数据目录。

## v2.6.5  2026-12-13

平铺/树形按钮放到 `#title` 最前面，跟「▶ 原文件」同一行靠左。

### 之前两次都没成的原因

第一次拼进模板串（`${LB_BTN}`），`show()` 重建 `#title` 的分支不止三处，漏了就没。
第二次 `bindListMode()` 自己 `createElement`，但用 `appendChild` 挂在末尾 ——
按钮跑到「判定依据」「列数」那一堆后面去了。

### 现在

```js
t.insertBefore(btn, t.firstChild);
```

位置实测（`getBoundingClientRect`）：

```
#title 子元素: btnListMode, A:▶ 原文件, A:📁 目录, SPAN:强迫..., basis, ftally
firstIsBtn:  true
按钮    left=281  top=332
原文件  left=281  top=332
sameLine: true
```

## v2.6.4  2026-12-13

平铺/树形按钮又没了 —— 这次换了做法。

### 上一版为什么丢

把按钮拼进 `#title` 三个分支的模板串末尾（`${LB_BTN}`）。但 `show()` 里重建
`#title` 的分支不止三处，漏掉一处按钮就没了。实测 `#title` 渲染出「▶ 原文件」
内容里根本没有按钮。

### 现在不靠模板

`bindListMode()` 自己保证按钮存在：找不到就 `createElement` 一个 append 进 `#title`。
`#title` 重建多少次都无所谓，`show()` 结尾调一次 `bindListMode()` 就补回来。

## v2.6.3  2026-12-13

「重抽帧没反应」和「抽帧 0/72」两处。

### 重抽帧被自己的报错信息拦住

```python
what = q.get("what", [""])[0]
if what not in STAGE_ORDER:            # STAGE_ORDER = ["scan", "extract", "screen"]
    return self._json({"ok": False, "err": "what 只能是 scan/frame/screen"})
k = {"frame": "extract"}.get(what, what)   # ← 下一行又准备接受 frame
```

前端一直传 `what=frame`，`STAGE_ORDER` 里只有 `extract`，于是每次都被打回
「what 只能是 scan/frame/screen」—— **报错信息里写着 frame 可以，代码却拒了它**。
下一行那句 `{"frame": "extract"}` 映射从来没被执行到。

改成两个都认。

### 抽帧 0/72

`do_scan` 结尾会 `EXTRACT_STATE.update(running=False, done=0, total=0)`，
`stage_state` 里那条也可能是上一轮留下的。帧图明明全在 `帧索引/<任务>/<键>/` 下，
卡片却显示 0/72。

新增 `_stage_with_real_frames()`：直接数帧目录，有子目录就算这条抽过帧。

实测：

```
测试用待鉴定材料  抽帧 72/72  状态=done  条目=72
```

## v2.6.2  2026-12-13

目录树点不开的真正原因找到了。

### /api/tree 只肯列「扫描根及其子目录」

```python
_is_drive = (len(os.path.abspath(base)) <= 3 and os.path.abspath(base)[1:2] == ":")
if not _is_drive and not any(is_under(base, r) for r in _allowed_scan_roots()):
    return self._json([])
```

目录选择器的作用就是「挑一个还没加进来的目录」—— 结果 `C:\Users` 这种
不在扫描根下的路径一律返回空数组。前端 `loadKids` 拿到 `[]` 存进 `P.kids[path]`，
之后 `if(P.kids[path])` 判真（空数组也是 truthy），**再也不重新加载**。
表现出来就是「目录树二级三级点了没反应」。

实测：

```
修前  C:\Users → 0 个子目录   C:\Windows → 0   C:\ → 57
修后  C:\Users → 5            C:\Windows → 85  C:\ → 57
```

两条都修了：后端放开到「任意存在的目录」（只返回目录名和子项计数，
不读文件内容；服务只绑 127.0.0.1），前端 `loadKids` 改用 `!== undefined` 判缓存。

展开实测：

```
点 C:\Users → 行数 110 → 115，容器 2499 字节，padding-left:38px 的二级行渲染出来了
```

### 平铺/树形按钮回到同一行

上一版把它放在 `#title` 外面的 `#listbar`，单独占一行。现在拼进 `#title` 的
三个分支末尾（`LB_BTN`），跟「▶ 原文件 / 📁 目录」同行。`#title` 每次 `show()`
重建，所以每个分支都得带上它。

### 顺手

`renderList()` 末尾那句 `selectItem(true)` 删了 —— `selectItem` 内部会调
`renderList`，兜成死循环，浏览器直接 `RangeError: Maximum call stack size exceeded` 白屏。

## v2.6.1  2026-12-13

加了真点按钮的验证脚本，修掉一批「改完就报好了」的问题。

### preflight 之前是幌子

`preflight.py` 只查三件事：Python 语法、前端 `node --check`、Edge 无头打开页面看
有没有 `Uncaught` 和列表项数。**它一个按钮都没点过。**

所以「终止不生效」「二级目录展不开」「卡片上多出第三阶段」这类问题它全查不出来。
我每轮改完只跑它，通过就报「修好了」—— 用户一测全是原样，连着报了六七个同一批问题。

### 补上 verify_ui.mjs

用 CDP 真启浏览器、真点按钮、真读回状态：

```powershell
node verify_ui.mjs      # 退出码 0 = 全过，1 = 有失败项
```

检查项：

```
卡片第三阶段      按任务自己的 model_first，不是全局开关
任务设置弹窗      是不是只读信息面板
新建任务弹窗      有没有第三阶段残留
平铺/树形按钮     存在、可见、点了文字会变
树形分组          出现、默认收起、点组头能展开
缩略图            走封面接口
```

实测输出：

```
[OK] 服务 http://127.0.0.1:8765 版本 2.6.1
[OK] 任务 测试用待鉴定材料（72 项）
[OK] 有模型初筛任务，卡片出现「重初筛」
[OK] 任务设置是只读信息面板
[OK] 新建任务弹窗里没有第三阶段
[OK] 按钮存在且可见：「☰ 平铺」
[OK] 按钮变成「⊞ 树形」
[OK] 树形出现 7 个分组
[OK] 分组默认收起
[OK] 点组头展开出 43 项
[OK] 缩略图走封面接口 240x320
全部通过
```

### 修掉的具体问题

**无限递归白屏** —— `renderList()` 末尾调 `selectItem(true)`，而 `selectItem` 内部会调
`renderList`，兜成死循环，浏览器直接 `RangeError: Maximum call stack size exceeded`。

**终止整理无效** —— `/api/stage/abort` 挂在 `do_GET` 里，前端用 POST 调，
必然失败。改走 GET，并且无论成败都把弹窗关掉。

**二级目录展不开** —— `expand()` 重绘整棵树时只遍历盘符那一层，
二三级的 `expanded` 状态记着但重画走不到。改成递归 `fillTree` + `repaintTree`。

**卡片第三阶段判据错** —— 原来按全局 `handoff.enabled`，任务建完就失忆。
改成按任务自己的 `prescan.model_first`。

**平铺/树形按钮被冲掉** —— 按钮原来塞在 `#title` 里，而 `#title` 每次 `show()`
都整个 innerHTML 重建，按钮跟着消失。挪到 `#title` 外面的 `#listbar`。

**preflight 误判** —— 拿 `tasks[0]` 当测试任务，那条正在扫描，条目没写完，
列表只画出 1 项就报失败。改成挑「条目齐、判定也完成」的那条。

## v2.5.8  2026-12-13

列表缩略图换成 Windows Shell 的缩略图，外加目录树视图。

### 缩略图

要求是「和资源管理器显示的一样」。中间走了两段弯路：

第一版用抽帧的第一帧 —— 片头黑屏、台标、标题卡全糊成一片，认不出是哪条素材。
第二版用 ffmpeg 取片长 10% 处那一帧 —— 我认为「资源管理器也是取代表性帧，
本质一样」，实际画面对不上。用户要的是同一张图，不是「差不多的一张图」。

最终直接调 Shell 的缩略图接口，跟资源管理器同一个接口、同一套解码器、同一帧：

```python
SHCreateItemFromParsingName(path, None, IID_IShellItemImageFactory, &psi)
psi->GetImage(SIZE(320,320), SIIGBF_RESIZETOFIT, &hbmp)
hbmp -> GetDIBits -> PIL -> JPEG
```

实测 72 条全部生成：

```
07e5e5296bbc.jpg  320x180  13KB
0909c8266545.jpg  256x320  18KB
0be30211b917.jpg  320x180  14KB
```

横屏 320×180、竖屏 256×320 —— 跟资源管理器缩略图尺寸一致。
Shell 拿不到才退回 ffmpeg 抽帧。

缓存目录：`鉴定数据/缩略图/<任务名>/<键>.jpg`

### 目录树视图

列表左上角加了「☰ 平铺 / ⊞ 树形」切换，选了记在 localStorage。

```
平铺    扫描到的视频全部铺开
树形    按源文件所在目录分组，点一下才展开那一组
```

分组头显示目录名和条目数；当前选中条目所在的组，组头变蓝。

## v2.5.7  2026-12-13

「新建任务默认值」页改成抽帧模式三选一。

### 换掉了什么

删掉「初筛方式：模型先行初筛 / 不用模型」那一组 —— 那两组选项实际决定的是
「阶段 3 跑不跑」，而阶段 3 跑不跑早就在「交接判定」里一处开关管着了。
两个地方管同一件事，改这边那边不跟着变，纯粹添乱。

### 现在三选一

```
镜头变化     select=gt(scene,0.30)                        画面换了就出一帧
抽帧档位     fps=1/20                                      只按秒数抽
二者都要     select=gt(scene,0.30)+gte(t-prev_selected_t,20)  变化出一帧，到点也补一帧
```

实测三条滤镜串：

```
scene : select=gt(scene\,0.30),scale=720:-1
fixed : fps=1/20,scale=720:-1
both  : select=gt(scene\,0.30)+gte(t-prev_selected_t\,20),scale=720:-1
```

默认 `both`。

### 顺手改的

**抽帧宽度 200 → 720。** 200 宽的帧里乳头不到 5 像素，拿那个尺寸说「可见」
等于掷骰子。`scale=720:-1` 是硬下限。

**补上 `C.savePrescan`。** 页面上有「保存」按钮调它，但这个函数根本不存在 ——
点了报 `C.savePrescan is not a function`，什么都没存。

## v2.5.6  2026-12-13

交接判定的「保存」按钮点了不生效。

### 问题

`POST /api/config` 只合并白名单里的字典字段：

```python
for k in ("model", "taxonomy", "provider_keys", "prescan", "sample", "model_cache"):
    CFG.setdefault(k, {}); CFG[k].update(body[k])
```

**`handoff` 不在这个名单里。** 前端把整份交接配置 POST 上去，
后端一个字段都没收，返回 `{"ok": true}`，前端弹「交接设置已保存」——
存了个寂寞。

结果就是：勾了「启用交接模式」、点保存、看到绿色提示，
但 `config.json` 里 `handoff.enabled` 一直是 `false`，
新建任务时「模型先行起草」永远不出现。

### 改法

名单补上 `handoff`。

### 实测

```
POST /api/config  {"handoff": {"enabled": true, ...}}
→ {"ok": true}
GET  /api/config  → handoff.enabled: True
磁盘 config.json  → handoff.enabled: True
```

## v2.5.5  2026-12-13

表格重排，链接改成整格可点。

### 列顺序

```
1 序号      2 顶层父包   3 项目    4 文件名
5 大小MB    6 时长秒     7 间隔秒  8 网格预览
9 打开网格图  10 模型档位 ...
```

「网格预览」只嵌缩略图，格子本身不放字、不挂链接 ——
一挂链接 openpyxl 会把地址写进值里，格子就变成一串路径而不是一张图。

「打开网格图」的值就是地址，路径铺满整格。WPS 的超链接只响应文字区域，
格子里只有一小串文件名时点空白处没反应；值等于地址时点到哪儿都算点在链上。

### 「顶层父包」不再乱填

原来的实现是「取扫描根往下第一级目录名」，跟压缩包没关系 ——
直接扫目录的任务会被塞进 `VTS` / `CC` / `13` 这种目录名，看着莫名其妙。

改成只认压缩包产物：

```python
if not it.get("from_zip"):
    return ""
```

`from_zip` = 扫描根是否在 `unzip_archives` 解出来的目录里。
没有压缩包的任务这一列全空。

### 链接地址里不许有反斜杠

OOXML 的 `hyperlink Target` 是 URI，反斜杠非法。WPS 严格按规范解析会认不出来，
Excel 宽容所以看着能用。全部改正斜杠。

### build.py 打不了包

`preflight` 输出里有非 GBK 字符，`print` 直接抛 `UnicodeEncodeError`，
打包脚本自己先崩。开头强制 stdout UTF-8。

## v2.5.1  2026-12-13

表格单元格链接改成纯 Windows 路径。

### 上一版改错了

`v2.5.0` 把路径改成 URL 编码：

```python
"file:///" + urllib.parse.quote(pth.replace("\\", "/"), safe="/:")
→ file:///<数据目录>/...
```

**编码过的中文路径 Windows shell 打不开。** 实测四种格式：

```
A  纯 Windows 路径            C:\...\xxx.jpg                          能开
B  file:/// + 编码            file:///C:/.../%E9%89%B4.../xxx.jpg        FileNotFoundError
C  file:/// + 不编码          file:///C:/.../鉴定数据/.../xxx.jpg        能开
D  file:// + 编码             file://C:/.../%E9%89%B4.../xxx.jpg        FileNotFoundError
```

选 A —— 纯路径。Excel / WPS 都认，openpyxl 里直接 `cell.hyperlink = 路径`。

### 实测

```
第2行 文件列: C:\Users\...\fdb2da70c79d.jpg    → 系统打开: 成功
第2行 网格列: 同上                                → 系统打开: 成功
第3行 文件列: C:\Users\...\535ad9442c13.jpg    → 系统打开: 成功
第3行 网格列: 同上                                → 系统打开: 成功
```

### 我上一版怎么骗过去的

上一版我只验证了「链接字符串解回来能对上文件」：

```python
local = urllib.parse.unquote(u[len("file:///"):])
os.path.exists(local)     # True
```

`True` 只说明路径对得上，**不说明系统能打开它**。没调一次 `os.startfile`，
就报「修好了」。这次是真打开过的。

## v2.5.0  2026-12-13

规则从「君子协议」变成「代码门禁」。

### 问题

`AGENTS.md` 里写着「改完必须真跑一遍浏览器」，我照旧只看 `node --check` 就打包。
连着三版把白屏的包推上去 —— 因为**那只是注入进提示词的一段文字，没有任何强制力**。
写多少条都拦不住。

### 改法

新增 `preflight.py`，`build.py` 第一步无条件调它：

```python
if "--skip-preflight" not in sys.argv:
    _r = subprocess.run([sys.executable, os.path.join(HERE, "preflight.py")], ...)
    if _r.returncode != 0:
        sys.exit("\n前置检查没通过，拒绝打包。修完再来。")
```

查五件事：

```
Python 语法   所有 .py 能 ast.parse
前端语法      所有 <script> 能 node --check
真跑浏览器    Edge 无头开临时实例，console 里 Uncaught 必须为 0
DOM 非空壳    小于 8000 字节判失败
关键区域渲染  列表项少于 2 判失败
```

### 门禁有效性实测

```
# 故意注入 async 那条事故
async // 减号：收起「最终」那一条
function finHide(d){ ... }

python build.py
→ [FAIL] 页面有 1 条未捕获异常：Uncaught ReferenceError: async is not defined
→ [FAIL] 列表只画出 1 项
→ 没通过 2 项，拒绝打包
→ 退出码 1，dist 不生成

# 恢复代码
python build.py
→ 全部通过 → 正常出包
```

### 前端两处真问题

**一、表格「文件」列点不开**

路径里有中文没做 URL 编码，WPS/Excel 打不开。改成 `urllib.parse.quote(..., safe="/:")`
—— 冒号必须保留，`C%3A` 这种一样打不开。

**二、模型任务「定稿档位」凭空有值**

模型初筛时 `write_stage(stage="final")` 把模型的值同时写进 `final_*`。
「定稿人」空着，「定稿档位」却有值 —— 看起来像没人定却有定稿。

改成按 `final_by` 判断人是否改过。实测只剩真正改过的那条有定稿值。

## v2.4.9  2026-12-13

网格黑边的真正原因，文件列点不开的真正原因。

### 格子比帧宽

```python
CELLW = 400
im.thumbnail((CELLW - 2, CELLH - 2))    # thumbnail 只缩不放
```

`thumbnail` 不会放大。这批帧是老版本 `scale=200` 抽出来的，只有 **200 宽** ——
按 400 宽的格子贴，每格右边白留 200 像素背景色。三帧的片子就是：

```
网格 1200×534
内容列段  x 0..200   x 400..600   x 800..1000
右侧空白  198 px
```

改成 `CELLW = min(400, 帧宽)`：

```
网格 600×267
内容列段  x 0..599
右侧空白  0 px
```

### 文件列点不开

```python
fc0.hyperlink = "file:///" + pth.replace("\\", "/")
```

路径里有中文和括号，没做 URL 编码，Excel 打不开。改成：

```python
"file:///" + urllib.parse.quote(pth.replace("\\", "/"))
```

网格预览列、播放、目录三处链接同样处理。

实测链接：

```
file:///<数据目录>/...
```

### 定稿列只在人改过之后才有值

模型初筛时 `write_stage(stage="final")` 会把模型的值同时写进 `final_*`。
「定稿人」是空的，但「定稿档位」有值 —— 看起来像没人定却有定稿。

改成按 `final_by` 判断：

```python
_touched = bool(fin_by)
f_cat = (fin_cat or "") if _touched else ""
```

实测：

```
(6).mp4      模型=色情  定稿=排除  人=A     ← 只有这条
-011.mkv     模型=色情  定稿=      人=
00.mp4       模型=色情  定稿=      人=
```

## v2.4.7  2026-12-13

把模型+人工的梳理页还原。v2.4.1 我加错了东西。

### 加错的

`v2.4.1` 为了让模型任务的记录「也能对比」，给 `isDiff()` 加了模型分支，
再去掉 `show()` 里 `!modelFirstTask()` 这个条件 —— 结果模型任务也掉进三环节的对比分支：

```js
if(CUR_STAGE === 'final' && isDiff(d)){    // 少了 !modelFirstTask()
  await renderFinalPane(d);                 // 整块 title 被对比条顶掉
  return;
}
```

`renderFinalPane` 会把 `#title` 整个覆写成「模型起草 / 人定稿」两条 + 两行依据，
原来那一行（▶ 原文件 / 📁 目录 / 情节勾选 / 判定依据输入框 / 帧数 / 列数滑块）全没了。

三环节对比是**双人协作**才需要的界面。模型起草 + 单人定稿没有第二个人要对照，不该有。

### 还原

```js
if(CUR_STAGE === 'final' && isDiff(d) && !modelFirstTask()){
```

模型任务回到单条视图：帧图 + 档位 + 依据，和以前一样。

记录保留不受影响 —— `init_*`（模型起草）和 `fin_*`（人定稿）两套数据都还在，
导出表格里也还是两版并列。

### 实测（Edge 无头模式，按规则 15）

```
DOM        93508 字节
列表项      73 个
JS 错误     0 条
帧图        8 个 figure
档位标记    7 个
title 首行  ▶ 原文件
```

## v2.4.5  2026-12-13

修梳理页白屏真正的根因，外加环节按钮没收起来。

### `async` 被单独留在一行

上一版替换 `finHide` 时，把原来的 `async function finHide` 的 `async` 留下了：

```js
async // 减号：收起「最终」那一条，只看旧记录。
// 纯显示切换，不动数据 —— 旧记录一条都不能丢。
function finHide(d){
```

`async` 后面跟注释、再跟 `function`，被解析成一个叫 `async` 的标识符引用 ——
`ReferenceError: async is not defined`，脚本在定义阶段就死，整页白屏。

`node --check` 查不出来（语法合法），只有真跑才炸。

### 模型任务的三个环节按钮没收

```js
if(modelFirstTask()){
  const bar = document.getElementById('sbar');
  if(bar) bar.style.display = 'flex';   // 只把外层显示出来
  CUR_STAGE = 'final';
  return;
}
```

外层 `sbar` 显示了，但里面的 `sgStage`（初筛 / 审核 / 最终确认三个按钮）还在。
模型起草过的任务只有一层，摆三个按钮就是骗人。

补一句 `sgStage.style.display = 'none'`。

### 实测（无头浏览器跑真实页面）

```
DOM              92663 字节
列表项           73 个（72 条 + 模板）
JS 错误          无
sgStage          style="display: none;"
```

在这之前是：DOM 155 字节、列表 0 项、`ReferenceError: async is not defined`。

### 教训

`node --check` 只查语法，查不出「标识符没定义」。以后改完得过一遍真实浏览器。

## v2.4.3  2026-12-13

修 v2.4.1 引入的一个致命错误：梳理页整个白屏。

```js
? `<div class="fb ${css(fCat)} fb-fin"><b>人定稿 ${esc(d.fin_by||'')}</b>...
                                                    ^^^
```

`workbench.html` 里没有 `esc()`，只有 `esc2()`（console.html 才有 `esc`）。
调 `showFinal` 就抛 `ReferenceError`，`show()` 中断，列表和内容区全黑。

改成 `esc2()`。

### 同一批的两个改动（v2.4.2）

**表格「文件」列也带网格图链接**

原来只有「网格预览」列能点开看图，复核时想看画面得先把眼睛移到右边那列。
现在文件名那格也是链接，指同一个网格图。

**嵌进表格的是缩略图，不是全帧原图**

```python
pth = make_grid(it)          # 3200×1808 全帧网格
img = XLImage(pth)
img.width = 170              # 缩成 170 宽 → 一条线
```

全帧网格三千多像素宽，缩到 170 宽什么都看不清。改成嵌 `_thumb.jpg`（600 宽）。

### 实测

```
表头 17 列          序号 顶层父包 项目 文件 大小MB 时长秒 间隔秒 网格预览
                    模型档位 模型依据 定稿档位 定稿情节 定稿依据 定稿人
                    打开文件 打开目录 帧标记
文件列链接          file:///.../网格图/测试用待鉴定材料/(键).jpg
网格列链接          同上
嵌入图片数          72
缩略图尺寸          600×254 / 600×375（按实际帧数拼，无黑格）
```

## v2.4.1  2026-12-13

模型+人工的任务也恢复记录保留和切换，上一版砍错了。

### 上一版砍错的地方

`v2.4.0` 把模型初筛任务的表格压成一层，只留「定稿档位 / 定稿依据 / 定稿人」。
但模型起草的那版记录是**必须保留**的 —— 只留一版，复核时看不出人改了什么。

三处一并坏了：

```
isDiff() 用 scr_cat 比 rev_cat       模型任务没有审核层，永远返回 false
show()   if(... && !modelFirstTask()) 对比视图直接跳过模型任务
xlsx     只出一层                     模型原判被吞掉
```

### 现在

**对比视图**（模型任务）

```
模型起草  色情
人定稿 A  排除
          左键改档位 · －收起这两条看单条 · ＋放回
```

`isDiff()` 在模型任务里比的是 `init_*`（模型起草）和 `fin_*`（人定稿）。

**减号改成来回切**

```
原来  ＋收起  －放回
现在  －来回切（收起时按它放回，显示时按它收起），＋仍然只收起
```

`finHide` 原来会把档位写成「待定」——现在纯显示切换，一个字都不写。

**表格两版并列**

```
模型档位 模型依据 | 定稿档位 定稿情节 定稿依据 定稿人
```

实测：

```
第1行  模型=色情        定稿=排除  解锁后直接改  A     ← 人改过的
第2行  模型=色情 判词…  定稿=色情  判词…        (空)  ← 人没改，两版一致
```

## v2.4.0  2026-12-13

两人照出来的两处：网格黑边、表格三块表头。

### 网格图右侧一排黑格

```python
COLS = 8
rows = (len(fs) + COLS - 1) // COLS
```

帧只有 3 张的短片，也按 8 列拼画布 —— 右边多出 5 个空格填背景色。
列表缩略图上就是一大片黑边，看着像图没生成全。

改成 `COLS = min(8, len(fs))`。

实测：3 帧的片子拼出来 1200×534（3 × 400 宽），没有黑格。

### 模型初筛任务的表格出了三块表头

模型起草过的任务只有一层：起草 → 人改 → 定稿。
但 `build_xlsx` 无条件输出初筛/审核/最终三块，22 列：

```
初筛档位 初筛情节 初筛依据 初筛人
审核档位 审核情节 审核依据 审核人 与初筛差异
最终档位 最终情节 最终依据 确认人 最终结论
```

后两块永远空白，`最终结论` 还按三环节的逻辑算「采纳审核 / 维持初筛 / 另定」——
单层任务里这些词没有意义。

按 `task_model_first()` 分两套表头。模型初筛任务只出 15 列：

```
序号 顶层父包 项目 文件 大小MB 时长秒 间隔秒 网格预览
档位 严重情节 判定依据 定稿人
打开文件 打开目录 帧标记
```

### 「定稿人」写成了「定稿」

```js
who: CUR_WHO || (modelFirstTask() ? '定稿' : ''),
```

模型初筛任务把身份栏收起来了，`CUR_WHO` 为空，于是 `who` 落了字面量「定稿」。
导出表格里「定稿人」一列显示「定稿」—— 那不是人名。

改两处：

```
环节条收起，身份栏留着        让操作人选自己
who 只用 CUR_WHO，没有就拦下   toast「先选身份再改」
```

现有数据里已经写成「定稿」的，清洗成空串。

## v2.3.8  2026-12-13

外部审查报的路径穿越问题全部加固。

### 问题

服务只听 127.0.0.1，但**本机任何网页都能向它发请求**。
没校验的情况下，一个恶意页面打开你的浏览器，就能：

```
/raw?p=C:\Windows\win.ini           读任意文件
/video?p=...                          播任意文件
/open?p=...                           用系统默认程序打开任意路径
/api/tree?path=C:\Users\...          把整棵目录树拉走
/api/task/delete?name=../..           删 TASKS 之外的目录
```

### 改法

新增四个校验函数：

```python
is_under(path, root)       commonpath 判定，跨盘符返回 False
safe_task_name(n)          只允许单个目录名，拒 / \ : . ..
task_dir_safe(n)           校验名字 + 校验拼出来的路径仍在 TASKS 下
path_allowed_to_read(p)    只允许 FRAMES / GRID / DATA 下的文件
path_allowed_to_open(p)    数据目录内，或某个条目的源文件
```

`/raw`、`/video`、`/open`、`/api/tree`、`/api/task/load`、`/api/task/delete`
六个入口全部接上。

`/api/tree` 保留列盘符根的能力（选盘要用），但盘符以下只允许列扫描根及其子目录。

### 顺手修的

`/api/selfcheck` 拿 `FRAMES`、`GRID` 根目录的文件名去比 `rel_key`，
但帧和网格都在 `<根>/<任务名>/` 下面 —— 任何任务都报「全部缺失」，
自检结果完全不可信。改成按当前任务子目录取。

`save_json` 序列化时对象被别的线程改会抛
`RuntimeError: dictionary changed size during iteration`，
重试一次。

### 实测

```
/raw 读系统文件        403 forbidden
/raw 读项目源码        403 forbidden
/open 打开系统目录      403 forbidden
/video 播系统文件       403 forbidden
/api/tree 列用户目录     [] 空数组
/api/task/load 穿越     任务名不合法
/api/task/delete 穿越   任务名不合法

导出仍正常              5682 文件，93.3 MB
                        task 372 / frames 5166 / grids 144
/api/selfcheck          items 72, state 72, path_ok 72
```

## v2.3.7  2026-12-13

外部代码审查修的两处，都是会直接报错的。

### `/api/task/export` 引用未定义的 `body`

上一版为了让包装能指定输出路径，写成了：

```python
out = body.get("out") or q.get("out", [""])[0]
```

但这个路由在 `do_GET` 里，`body` 只在 `do_POST` 解析过 —— 走到这里直接
`NameError`，线程崩掉，前端拿到的是连接中断。打包功能整个不可用。

改成只读 query 参数。

### `do_scan` 日志引用未定义的 `roots`

```python
_log("扫描完成 任务=%s roots=%s ..." % (CURRENT["name"], roots, len(ITEMS), mode))
```

`do_scan` 的形参是 `root`，`roots` 是 `do_scan_multi` 里的。这条日志一执行就
`NameError`，扫描跑完了线程崩，状态不复位。

### 完整往返实测（HTTP 接口，非直调函数）

```
GET /api/task/export?name=...&out=...
返回: 已打包到 ...（5682 个文件，93.3 MB）

包内 5683 条目  93.3 MB
  task/     372 个
  frames/   5166 个
  grids/    144 个
```

## v2.3.6  2026-12-13

任务包带全帧图，导入完整还原。这是移交的底气。

### 之前的毛病

打包只压 `tasks/<任务名>/` 这一个目录，里面只有 6 个 json、几份案卷 md
和 360 张 handoff 用的截图。帧和网格在 data 根下的两个独立目录里，一个没带。

结果：372 个文件、33.5 MB。对方导入后看到的是空壳，列表页没有网格，
梳理页没有帧，什么都复核不了。

### 现在

```
task/      372 个   判定结果、配置、身份、案卷
frames/   5166 个   全部帧图
grids/     144 个   网格图 + 缩略图
合计      5682 个文件，93.3 MB
```

### 导入侧的 bug 同时修了

导入时有一段防目录穿越的校验：

```python
_dest_real = os.path.realpath(dest)
if not os.path.realpath(fp).startswith(_dest_real + os.sep):
    continue
```

基准写死成任务目录。而 frames/ 和 grids/ 落在 data 根下的独立目录，
不在任务目录里 —— 每一条都判定为「越界」直接跳过。所以就算包里带了帧，
导入时也会被静默丢掉。

改成按前缀各自取基准目录。

### 完整往返实测

```
导出前   tasks 372 / 帧索引 5166 / 网格图 144
导出     5682 文件，93.3 MB
删掉后   三个目录全部不存在
导入     5682 文件
导入后   tasks 372 / 帧索引 5166 / 网格图 144
```

删干净再导回来，一模一样的数量。

### 别的

`PACK_EXT` 从 `.鉴定包.zip` 改成 `.zip` —— 中文扩展名在保存对话框里显示成乱码。

打包提示改成持久显示，不再 2.6 秒消失；打完报文件数、体积、耗时。

## v2.3.3  2026-12-13

卷识别接上前端，README 写明当前不是完全体。

### 卷识别前端

任务卡片上一行：

```
◉ 源设备：希捷移动U盘（D:）              设备在
◌ 源设备未接入（1 个）  重新检测          拔掉了，点一下重扫
```

梳理页顶上也挂一条红条，缺设备时提示原片和截图打不开。

后端 list_tasks 给每个任务带上它需要的卷序列号列表，前端拿去和当前挂载的卷比。

### 终审改成进场验证

原来每改一条最终意见都要第二个人验一次密码。改成：

```
点「最终确认」 → 弹窗：选两个人，各输一次密码 → 拿到 token
之后改任何条目都不再要密码，改一条生效一条
```

后端 `/api/stage/unlock` 验两人发 token，`write_stage` 的 final 不再检查 final_ok。
逐条弹密码那个逻辑整个删了。

### README

开头加「当前不是完全体」，一张表说清五个模块的状态：

```
视频筛查 · 人工判定      已完成
视频筛查 · 模型起草      实验性
视频筛查 · 严重行为表述   未做（等使用单位给条目口径）
图集筛查                未开始
交接移交                未做
```

「功能」章节补了源设备识别的说明和终审密码在哪输。

## v2.3.0  2026-12-13

标题行里的文件名也删了。

上一版还剩 `025.mp4 ▶ 原文件 📁 目录`。文件名左边列表里明明白白写着，
标题再念一遍没有任何意义。

现在标题行只有：

    ▶ 原文件   📁 目录   [情节勾选]   [判定依据输入框]   [帧计数]   列数 [滑块]

终审视图同样删了文件名，只留那行手势提示。

## v2.2.9  2026-12-13

梳理页标题只留文件名。

原来标题里塞了三样：

    模型起草 · 你改完即定稿   025.mp4   (扫描名 xxx)   （根目录）

后三样都是废话 ——
「模型起草」顶上的环节条已经说明了；
扫描名跟文件名一样时纯属重复；
项目名左边列表里就写着，不用在标题再念一遍。

删完只剩文件名，后面直接跟「▶ 原文件 / 📁 目录」两个链接。

终审视图的标题同样删了项目名，但保留「左键采纳审核 · 右键维持初筛 · ＋收起 －放回」
那行操作提示 —— 那是终审才有的手势，不留着没人知道怎么按。

## v2.2.8  2026-12-13

梳理页提示精简，加「设置键位」直达按钮。

### 删掉的两组

```
翻页  <空>
看图  <空>
```

这两组的值是从 config.keys 生成的，没配就是空白，留着只剩标题没内容，删了。

### 拖选说明改写

```
原  在帧上拖框：左键拖=淫秽  Shift+左键拖=色情  Ctrl+左键拖=排除 …
改  左键在帧上拖框进行标记，按住修饰键使用不同标记
    （具体组合跟在小字后面，由配置生成）
```

### 新增「⚙ 设置键位」

鼠标说明右边加了个链接，点了跳到 设置 → 分类与键位。

实现：`window.open('/?settings=taxonomy')`，
控制台的 `openSettings(sec)` 认这个 URL 参数，落地直接开那一页。

## v2.2.4  2026-12-13

修两个把页面打挂的语法错误，操作键改成按键捕获。

### workbench.html 的 JS 整个挂掉

    let filter = 'all', pending = {}, cur = 0, filter = 'all', view = [], frameCache = {};

filter 声明了两遍。SyntaxError，整个 script 块不执行 ——
梳理页的键位、+/- 收起、拖选、跳条目，全部失效。

另外 tally() 替换时旧实现的尾巴没删干净，多出一对 }) 和一行旧代码，
括号不平衡，同样打挂。

两处都清了。node --check 现在是 OK。

### 操作键也改成按键捕获

上一条 / 下一条 / 放大，原来还是手打 ArrowUp 这种字符串。
现在和分类快捷键一样：点一下输入框，直接按键，录进去。

### 设置页说明文字

「写法同上：ArrowUp / Numpad3 / F1 / ControlRight」→「点一下输入框，然后直接按键。按 Esc 清空。」

### README 调整

「关于 AI 辅助判断」从第三屏挪到「功能 → 模型辅助（实验性）」下，
降为三级标题。开头的「你怎么用它」和「效率来自于 FFmpeg 抽帧」保持在前。

「功能」章节补了两种判定流程的对照：

    模型起草 → 改完即定稿，一个人算数
    纯人工   → 初筛 / 审核 / 终审，分工分权，终审要两个人验密码

## v2.2.2  2026-12-13

键位与拖选全部开放到设置，不再藏一部分在代码里。

### 新增可配项

操作键（设置 → 分类与键位 → 操作键）：

    prev       上一条        ArrowUp
    next       下一条        ArrowDown
    zoom       放大/关掉     ControlRight

拖选修饰键（每个档位一行，下拉选）：

    淫秽  左键直接拖
    色情  Shift+左键拖
    排除  Ctrl+左键拖
    待定  Alt+左键拖
    暴力  Win+左键拖

想多几个组合就在设置里加档位，各配各的修饰键，不限数量。

### 删掉的

Esc 关放大。zoom 本身就是开关，按一下放开、再按一下关掉，单独的关闭键多余。

Enter 下一条。跟 ↓ 重复，且不可配置。

### 老配置迁移

drag / keys 是后加的字段，老任务的 config.json 里没有。
load_task 时调 migrate_taxonomy() 补默认值，已有的不动，老的 zoomClose 自动删。

## v2.1.9  2026-12-13

梳理页的键位提示改成从配置生成，不再写死。

原来那行提示是硬编码的「->淫秽 ->色情 小0排除 小1待定」。这有两处错：

配置里实际是五个档位（淫秽 / 色情 / 排除 / 暴力 / 待定），
小键盘 1 绑的是「暴力」，不是「待定」；待定根本没配热键。
提示照着自己写的抄了一遍，跟实际行为对不上。

同时键盘绑定也是硬编码档位名，用户在「分类与键位」里改了热键根本不生效。

改法：

键盘  从 config.taxonomy 读 hotkey，Numpad 系列按 e.code 比，其余按 e.key 比
提示  同一份数据生成，没配热键的档位显示「（未设键）」而不是塞个假键
档位  VALID_CAT 从配置生成，用户加了新档位不用改代码
轮转  点击档位条循环换档，顺序跟着配置走
情节  SEVS 从配置的 severities 读

## v2.1.7  2026-12-13

修「7 分钟视频一秒一张截图」的根因。

interval_for(0) 返回 1。抽帧时如果时长还没探到（dur=0），就会按「1 分钟以内」
的档位抽成每秒一帧。88 分钟的片子抽了 5302 张，61 分钟抽了 3665 张，
网格图拼出来几百兆，列表页一次拉上百兆，整个界面卡死。

改成 dur<=0 时按最长档走（30 秒一帧）。探不到时长宁可抽稀，不能抽成逐秒。

新增 /api/reinterval：按当前 dur 重算所有条目的 iv，不用重新扫描。
本次重算结果：

    438_full.mp4     3665s   1s→30s   3664→122 帧
    zz.mkv           5303s   1s→30s   5302→176 帧
    出.mp4            828s   1s→10s    827→82 帧
    sspd100pa/b/c     430s   1s→10s    430→43 帧

旧帧目录已清，重抽完毕。

## v2.1.6 之前

bindSbar() 在 DATA 加载完之前就跑了，modelFirstTask() 读到空数组，
判成「不是模型初筛」，三个环节按钮照样显示。
挪到 DATA 到位之后再绑。

## v2.1.5  2026-12-13

模型初筛过的任务只有一层判定：模型起草，人改完就是定稿。

原来不管什么任务都摆着「初筛 / 审核 / 最终确认」三个按钮。模型初筛过的任务
不需要走这套 —— 没有人会把同一批素材再初筛一遍、审核一遍、终审一遍。
那三个按钮是给纯人工多人协作用的。

现在按任务的 prescan.model_first 分流：

  模型初筛   梳理页不显示环节条，环节锁在「定稿」，不需要选身份，
             改一条写一条，直接生效。判词区左上角标「模型起草 · 你改完即定稿」。
  纯人工     显示三个环节，按身份分权，终审要两个人确认。

write_stage 里同步：task_model_first() 为真时 final 单人即生效，
不再要求 final_ok 凑够两个人。

### v2.1.4 修的外部审查问题

GPT-5.5 审了 11 段（跳过 harness 交接、破甲注入、规则文件），报出四个真 bug：

do_scan 引用了未定义变量 roots，扫完写 items.json 后抛 NameError，
扫描线程崩但前端还显示扫描中。

import_task 的 ZIP 路径检查漏了盘符。os.path.join("D:\\tasks", "C:/x.txt")
返回 "C:/x.txt"，dest 整个丢掉。加了盘符判断和 realpath 兜底。

save_json 无锁 + 所有线程共用一个 .tmp 文件名，并发写 state.json 会丢更新。
改成 RLock + 临时文件名带线程号 + 失败留一行。

esc() 不转义单引号，任务名插进 onclick='C.open(...)' 会破坏属性。
补了单引号与大于号。

## v2.0.9  2026-12-12

设置里删掉「模型服务」和「默认模型」两个板块。模型由 harness 管，EXE 不配模型。

新建任务弹窗：

删「人工审核」一遍/两遍选项。初筛方式和人工审核是一件事，不是两个：
  模型起草 → 人改一遍
  人工初筛 → 人判一遍
两种都是人过一遍，没有单独的「审几遍」可设。

删「初筛时机」（立即/半价时段/手动）——那是给旧模型路径的，已无对应逻辑。

「初筛方式」默认人工初筛。「模型先行起草」只在交接判定启用时才出现，
未启用时强制回到人工，并提示去启用交接判定。

后端 `/api/task/create` 也挡一道：handoff 未启用时 model_first 强制为 false，
防止旧任务包或手改 URL 带进来。

梳理页 gate 的 need3 改成 `model_first && C.handoffOn`，
避免旧任务带着 model_first=true 卡在「第 3 步还没跑」进不去梳理。

## v2.0.8  2026-12-12

网格预览改成全部帧。

原来 58 帧只取 16 格，52/54/56/57 这些帧根本不进网格 —— 人看不全，模型也看不全。
抽样漏掉的帧，两边一起漏。现在全部帧都拼进去，靠调列数压高度，不靠丢帧。

58 帧 → 8 列 8 行 3200x1808（原 16 格是 3200x452）
180 帧 → 8 列 23 行 3200x5198
600 帧 → 20 列 30 行 8000x6780

Excel「梳理后」四列只填改过的那几行。原来 72 行全填，等于说 72 条都人工复核过，
与事实不符。现在改了一条就只有一行有值。

Excel 网格预览按原图比例缩放，不再写死 170x86。

## v2.0.7  2026-12-12

修 README「梳理页怎么操作」一节的视角错误。

那一节讲人看到什么，却在里面解释「16 格缩略图在列表页和模型初筛里」——
把机器视角塞进了人的操作说明。已删。

改后这一节只剩：左中右三栏是什么、列数怎么拖、五个快捷键。

## v2.0.6  2026-12-12

**README 改成「人在用工具」的视角。**

修掉一个说错的表述：之前写「把 90 分钟视频摊平成 16 格网格图」，
实际人在梳理页看的是全部帧（180 张铺开滚动），不是 16 格。

16 格只服务两个地方：列表页缩略图、模型初筛输入。
人不用它。

新增「你怎么用它」四步和「人在梳理页看到什么」操作说明。
AI 辅助那节保持实验性定性，加了「默认关闭，且不建议开」。

## v2.0.5  2026-12-12

**全面改写定位表述。**

核心是 FFmpeg 抽帧带来的工作量质变，不是 AI。
实测：2000 个文件，机器抽帧 2 小时，人工扫网格图 20-33 小时，合计一天多。
对照组按倍速播放算约 4000 小时。

模型辅助判断降级为「实验性，自行评估」：
投喂素材需要大量时间、素材、token，投入产出比不高，
因为 FF 那一层已经砍掉九成耗时。有能力的单位建议自行完善规则。

仓库改名：workbench-audit → obscenity-forensic-workbench
标题：素材合规筛查工作台 → 淫秽物品鉴定工作台

新增判档矩阵（AGENT_RULES.md 五之二）：
知情与否（四个间接信号，不看镜头）· 镜头是否追踪 · 机位是否隐蔽 · 景别与时长。
修掉「固定机位偷拍 / 长焦偷拍会被误判成排除」的漏洞。

露点不等于色情：色情档改为「露点 + 镜头以性刺激为目的」两个条件并列。

# CHANGELOG

## v1.1.0  2026-12-11

**按父包统计**

扫描时记录每个文件的顶层父包（扫描根往下第一级目录名，解压产物通常就是原压缩包名）。卡片显示「N 包 / M 项」，新增 📊 打开分组统计表：每个父包几项内容物、多大、视频图集各几个、判定分布。

对应法律口径：压缩包作为货物传播时按包计数，作为收纳容器时按内容物计数，两种随时可切换。

**保留压缩包**

OnlyUnzip 侧「删除源文件」默认值改回不勾，去掉无条件删源包的逻辑。压缩包本身可能是传播物/售卖物，删掉就丢了数量依据。

**封口逻辑按模型初筛分档**

没勾模型初筛卡两道（扫描 + 抽帧），勾了卡三道（+ 初筛）。按钮禁用时显示具体卡在哪一步。

**DeepSeek 时段按官方规则**

高峰为周一至周五（不含节假日）9:00-12:00、14:00-18:00，其余全部时段为空闲（半价）。

**其它**

- 软件图标、PE 版本资源、启动日志带版本号
- git 仓库建立，tag v1.0.0 / v1.1.0

## v1.0.0  2026-12-11

初版。涉黄素材鉴定的完整流水线。

**三个界面**

- 控制台 `/`：任务卡片、新建任务、导入任务包、打包、设置
- 目录选择器：双栏（左树右列表），仿 DuplicateCleaner 的「可操作文件夹 / 搜索位置」
- 梳理面板 `/work?task=xxx`：看帧、打标记、四档判定

**三阶段流水线**

- 扫描：按扩展名分桶，写 items.json
- 抽帧：ffmpeg 抽帧 + 拼 8 列网格图
- 模型初筛：网格图发多模态模型，拿回四档建议

进入梳理的门槛按任务设置动态决定：没勾模型初筛卡两道（扫描 + 抽帧），勾了卡三道。

**阶段控制**

- 抽帧、初筛各自可暂停/继续，暂停时线程原地等待
- 阶段状态存进任务 config 的 `stage_state`，关掉软件再打开能续上
- 卡片实时显示各阶段进度

**模型初筛调度三档**

- 立即开始：扫描抽帧完就接着跑
- 等半价时段：只在 DeepSeek 空闲计费时段跑（工作日 9-12、14-18 之外，周末节假日全天）
- 手动启动：前两步跑完就停，等人工点继续

**CPU 余量**

抽帧线程数按当前系统占用动态算，始终留一成冗余，降档限速、升档不限。

**分类与键位**

设置里可改分类名称、配色、快捷键，可增删分类和严重情节标签，存进 config 的 `taxonomy`。

**任务包**

打包成 `.鉴定包.zip`（manifest + config + items + state），对方点导入即可还原任务。

**其他**

- 目录严格跟任务走，不继承上一个任务的扫描范围
- `/api/whoami` 诊断接口
- 抽帧模式支持固定间隔和镜头变动（纯本地计算，不是模型）
- 软件图标、PE 版本资源、启动日志带版本号

