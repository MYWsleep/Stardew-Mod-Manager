"""版本信息、开发者、免责声明与内置使用说明。"""
from __future__ import annotations

APP_VERSION = "2.0.11"
# 免责声明内容版本：只在条款文字实质变更时才递增。
# 「我已知晓」按这个记，不跟 APP_VERSION 绑——否则每次升级都弹一遍。
DISCLAIMER_VERSION = "1"
BUILD_DATE = "2026-12-21"
DEVELOPER = "MYW"
APP_NAME_ZH = "星露谷物语 Mod 管理器"
HOMEPAGE = "https://stardew-mod-installer.surge.sh"

# 更新记录：[(版本, 日期, [条目...])] —— 前端「关于」页直接用
CHANGELOG = [
    ("2.0.11", "2026-12-21", [
        "修复：免责声明确认记录改为按条款版本（DISCLAIMER_VERSION）保存，不再跟应用版本号绑定；从 2.0.10 升级不再重复弹窗，条款实质更新时才会重新提示；设置里仍可随时查看免责声明，确认按钮居中",
        "改进：我的 Mod / 浏览页滚动、切页与弹窗动画优化（字体渲染、卡片延迟渲染、合成层与毛玻璃、减少动态效果适配），外观与 2.0.10 保持一致",
        "新增：小体积下载器（约 90 KB，.NET Framework WinForms）作为官网主下载按钮：拉取 version.json，多源 Range 测速选最快，8 连接分段并行下载，.part 断点续传，逐源 SHA-256 校验不通过自动换源，校验通过才启动正常安装界面",
        "修复：整合包完整包导入校验清单与包内 manifest 的 UniqueID 一致，不一致报错跳过；禁用条目下载安装仍落 Mods.disabled，启停状态跟随清单并提示；旧版本条目走更新或在结果中明确提示未更新",
        "修复：整合包导出提示无来源 ID 的 Mod 与损坏（broken）被跳过的清单，并按导入上限（文件数/总大小/单文件）预检；预览与导入结果展示缺前置依赖、重复条目已合并、清单错误与本地禁用状态",
        "修复：set_enabled 在兼容分支返回的 enabled 状态反转",
    ]),

    ("2.0.10", "2026-12-21", [
        "修复：我的 Mod 页加载或反复刷新时残留空白骨架卡片、真实卡片消失的问题（渲染前清理骨架，缓存卡片节点挂回网格）；刷新与 SMAPI 重新检测不再闪终端窗",
        "修复：manifest 解析按 SMAPI 规则不区分键名大小写，官方 Console Commands 的 UniqueId 字段不再被误判为缺 UniqueID；旧版扫描缓存自动失效重扫",
        "改进：缺 UniqueID 的告警标为「缺 UniqueID」，不再显示「ID 重复」",
        "新增：删除 Mod 确认对话框，明确区分「移除并备份」与「彻底删除」两种模式，支持 Esc 与点遮罩取消",
    ]),

    ("2.0.9", "2026-12-20", [
        "修复：整合包导入时 Nexus 待下载项没有下载地址（现在会走浏览器授权取回链接）；CurseForge 失败时回退 Nexus；按清单的启用状态装进 Mods 或禁用目录；按 UniqueID 原位替换旧版本；未在清单里声明的文件不再被装进游戏；清单校验更严格",
        "修复：删除实例任务时按任务自己的 Mods 目录清理（不再误删默认实例）；删除/切换/批量等写 Mods 的操作与安装共用同一把锁；任务运行中不能删除或切换它正在使用的实例；检查更新与更新 Mod 跟随当前实例",
        "修复：整合包「连文件一起打包」同名的启用/禁用模组互相覆盖、缺失文件仍报成功；导出不再允许写进源 Mods 目录",
        "修复：解压整合包/模型/安装 ZIP 增加总量、文件数、单文件大小与压缩比上限，防 zip 炸弹；zip 内成员逐条校验路径穿越、保留名与重名",
        "修复：断点续传绑定文件身份（URL 身份、ETag/Last-Modified、206/416 校验、总大小校验），服务器文件变了会自动丢弃旧片段重新下载；修复续传时元数据先后顺序、416 处理、gzip 偏移错位；取消响应更快",
        "修复：下载支持期望大小与 SHA-256 校验，自更新下载会校验安装包大小、SHA-256 与 MZ 头",
        "修复：config.json 损坏时先备份为 .broken 再回默认并提示（不再静默冲掉全部配置）；配置读改写全程加锁（update），保存设置时校验游戏目录；DPAPI 明文迁移失败会重试；解不开的密文不再被悄悄盖掉，可显式清除；密钥不再明文缓存",
        "修复：实例注册表加锁与规范化（重复 ID、非法条目、created 字段），创建失败完整回滚；克隆会复制禁用目录并拒绝不存在的克隆源；实例 id 与目录归属严格校验",
        "修复：体检按 UniqueID 不区分大小写匹配；无 UniqueID 与损坏 manifest 的 Mod 会被报告；文件清单缓存签名覆盖子目录变化；依赖环检测改为迭代避免递归溢出",
        "修复：翻译/更新/下载元数据等统一原子写入；清理缓存失败如实报错；任务 id 用 UUID 防撞车、同文件下载去重、取消/重试的状态守卫与锁内读写；NXM 队列读取改为 rename 后再读",
        "修复：离线模型下载走统一校验与原子换入，坏包不再反复续传卡死",
        "改进：User-Agent 版本号统一跟随 APP_VERSION；构建脚本与安装脚本去掉写死的绝对路径",
    ]),
    ("2.0.8", "2026-12-20", [
        "新增：下载断点续传 —— 断网或关掉软件后，重新下载同一文件会从断点接着下，服务器不支持续传时自动从头下载",
        "新增：新建实例可从现有实例复制，包括指向游戏目录 Mods 的默认实例",
        "新增：整合包支持 CurseForge 来源；API Key 改经 Windows DPAPI 加密保存，旧版明文首次启动自动迁移成密文",
        "改进：配置读取与体检结果加缓存；锁定 requirements.txt 依赖版本",
    ]),
    ("2.0.7", "2026-12-19", [
        "改进：构建时排除未使用的 Pillow 与 cryptography，安装包和安装后占用明显减小，功能不变",
    ]),
    ("2.0.6", "2026-12-19", [
        "修复：更新已安装的 Mod 时不再生成「名称 (2)」重复文件夹，改为按 manifest 的 UniqueID 在 Mods 与禁用目录中定位并原位替换，旧版带时间戳移入 Mods.backup",
        "修复：Mod 安装与更新全流程原子写入（含无 manifest 的压缩包），拷贝中途退出或断电不会留下半成品",
        "改进：历史上同一 UniqueID 的多份重复副本会在更新时合并为一份，其余移入备份",
    ]),
    ("2.0.5", "2026-12-19", [
        "修复：应用内自更新默认仓库写错，检查更新提示没有 Release 的问题",
        "新增：设置 → 关于 里可以检查更新、下载更新包，并重启完成安装",
        "改进：更新时先退出管理器再静默安装，安装完成后自动重新打开",
    ]),
    ("2.0.4", "2026-11-29", [
        "修复：Mod 卡片在部分机器上首屏不绘制（WebView2 合成层问题）",
        "修复：实例名相近时可能拿到同一个 ID，导致两套 Mods 共用一个目录",
        "改进：我的 Mod 与浏览页只翻译简介，Mod 名保持原文，便于搜索和对站",
        "改进：滚动条改为细窄低对比样式",
    ]),
    ("2.0.3", "2026-11-29", [
        "免责声明补上 CurseForge、API Key 存放方式、联网对象与自更新说明",
        "内置使用说明按 2.x 重写：浏览 Mod 双源、体检、多实例、整合包、下载队列",
    ]),

    ("2.0.2", "2026-11-29", [
        "设置页重排：分成游戏 / 账号凭据 / 组件 / 安装与删除 / 关于五组，组标题带金色标记",
        "卡片说明文字去掉金框底色，改成左侧一道细线，页面不再糊",
        "关于卡的三项信息改成横排，版本号贴在右上角",
    ]),

    ("2.0.1", "2026-11-29", [
        "「浏览 Nexus」改名为「浏览 Mod」，页内可一键切换 Nexus / CurseForge 两个搜索源",
        "CurseForge 的 API Key 统一挪到设置页，浏览页按分类筛选",
    ]),

    (
        "2.0.0",
        "2026-11-29",
        [
            "多实例：一个游戏目录下并存多套 Mods，随时切换，按实例启动游戏",
            "依赖解析与冲突检测：缺前置、版本过旧、循环依赖、同文件覆盖、重复 ID 一次列清",
            "整合包：导出一键打包（.smmpack），导入自动补齐缺失模组",
            "接入 CurseForge 作为第二个下载源",
            "下载队列并行化：最多 3 路同时下载，安装阶段仍串行",
            "全面原子写入：断电或崩溃不会留下半个 Mod",
            "自更新：检查 GitHub Release 并一键升级",
            "批量开关 / 批量删除",
        ],
    ),
    (
        "1.9.2",
        "2026-11-27",
        [
            "修复内置浏览器下载接口的兼容问题",
            "优化翻译缓存的命中率",
        ],
    ),
]

# 独立开发者声明（逐条短句，前端按段落渲染）
DISCLAIMER = [
    ("个人作品", "本软件由开发者 MYW 个人独立开发并免费提供，不是商业产品，不出售、不内购、不含任何形式的付费解锁。"),
    ("非官方", "本软件与 ConcernedApe、Stardew Valley 官方、Nexus Mods、CurseForge 均无隶属、代理、赞助或授权关系，也未获其认可或背书。"),
    ("素材版权", "「Stardew Valley」「星露谷物语」名称、游戏素材及相关商标版权归 ConcernedApe 所有；本软件仅在本地读取用户已合法拥有的游戏文件。"),
    ("Mod 版权", "通过本软件下载的模组版权归各自作者所有。请遵守每个模组的许可协议，不得将模组二次分发或用于商业用途；整合包里只打包清单时，模组本体仍从原站下载。"),
    ("本地运行", "本软件完全在本机运行。模组、实例、整合包、翻译模型、日志、配置都保存在本机磁盘，不上传、不收集、不统计任何用户数据，不含遥测与广告。"),
    ("账号安全", "Nexus Mods 的密码只在内置浏览器里直接提交给 nexusmods.com，本软件不读取、不保存、不传输你的密码。"),
    ("密钥存放", "你填在设置里的 Nexus / CurseForge API Key 在 Windows 上经 DPAPI 加密（绑定当前系统用户）后保存在本机 config.json 中，只用于调用官方接口。换电脑或换系统用户后旧 Key 解不开，需要重新填；这个文件仍不要发给别人。"),
    ("联网对象", "本软件只在你主动操作时联网：Nexus Mods（浏览与下载）、CurseForge（浏览与下载）、GitHub（下载 SMAPI 与检查更新）、在线翻译接口（未下载离线模型时）。没有后台心跳，不向开发者回传任何东西。"),
    ("自更新", "检查更新只读取 GitHub Release 的公开信息；升级时会下载安装包并静默运行，能否成功取决于你系统的权限与安全软件设置。"),
    ("风险自担", "模组安装、启停、删除、切换实例以及游戏存档都存在风险。请在操作前自行备份存档；因使用本软件导致的存档损坏、数据丢失、游戏异常等问题，由使用者自行承担。"),
    ("无担保", "本软件按「现状」提供，不附带任何明示或暗示的担保，包括但不限于适销性、特定用途适用性与无侵权担保。"),
    ("正版倡议", "请通过官方渠道购买正版游戏，并支持你喜欢的模组作者 —— 点赞、留言、Endorse 都是他们继续更新的动力。"),
]

DISCLAIMER_EN = [
    ("Personal work", "This app is developed independently by MYW and offered free of charge. It is not a commercial product: no sales, no in-app purchases, no paid unlocks of any kind."),
    ("Unofficial", "This app is not affiliated with, endorsed by, sponsored by or licensed by ConcernedApe, Stardew Valley, Nexus Mods or CurseForge."),
    ("Asset copyright", "Stardew Valley, its name, assets and related trademarks belong to ConcernedApe. This app only reads game files you already own, locally."),
    ("Mod copyright", "Mods downloaded through this app belong to their respective authors. Follow each mod license; do not redistribute mods or use them commercially. When a modpack ships a manifest only, the files themselves still come from the original sites."),
    ("Runs locally", "Everything runs on your machine. Mods, instances, modpacks, translation models, logs and settings stay on your disk. No user data is uploaded, collected or analysed; there is no telemetry and no advertising."),
    ("Account safety", "Your Nexus Mods password is submitted only by the built-in browser, directly to nexusmods.com. This app never reads, stores or transmits it."),
    ("Key storage", "The Nexus and CurseForge API keys you enter are encrypted with Windows DPAPI (bound to your system user) inside the local config.json, used only to call the official APIs. Keys cannot be decrypted on another machine or user account and must be re-entered there; still do not share that file."),
    ("Network access", "The app goes online only when you act: Nexus Mods and CurseForge for browsing and downloads, GitHub for SMAPI and update checks, an online translation service while the offline model is not installed. No background pings, nothing reported back to the developer."),
    ("Self-update", "Update checks read only public GitHub release metadata. Upgrading downloads the installer and runs it silently; whether that succeeds depends on your system permissions and security software."),
    ("Use at your own risk", "Installing, enabling, disabling or deleting mods, switching instances and playing on saves all carry risk. Back up your saves first. Save corruption, data loss or game issues caused by using this app are your own responsibility."),
    ("No warranty", "The app is provided as is, without any express or implied warranty, including merchantability, fitness for a particular purpose and non-infringement."),
    ("Buy the game", "Please buy Stardew Valley from official stores and support the mod authors you enjoy — endorsements and comments keep them going."),
]

# 内置使用说明：每节 = (标题, [段落……])
GUIDE_ZH = [
    ("这是什么", [
        "星露谷物语 Mod 管理器是一个本地运行的桌面工具：在 Nexus Mods 与 CurseForge 上找模组、在软件内下载、安装到游戏 Mods 目录，并管理已安装的模组。",
        "它不改动游戏本体文件，只读取游戏路径、写入 Mods 目录。所有数据留在本机，不上传任何信息。",
    ]),
    ("第一次使用", [
        "1. 打开「设置 → 游戏」，确认游戏目录已识别（没识别到就点「自动检测」或手动选择）。",
        "2. 安装 SMAPI：所有模组都要它。在「设置 → 组件 → SMAPI 状态」点下载并安装，会弹出安装向导。",
        "3. 要在线下载模组，在「设置 → 账号凭据」填入自己的免费 Key：Nexus API Key 与 CurseForge API Key 各填各的，互不通用。",
    ]),
    ("浏览 Mod", [
        "页面顶部有两个源开关：「Nexus」与「CurseForge」，点一下原地换库，搜索框提示、排序名、分类条、网格全跟着切。",
        "Nexus 用英文关键词最准，可配四种排序与 27 个中文分类；CurseForge 也支持搜索、排序与分类，同样建议英文关键词。",
        "切换源会清空搜索词并回到该源的默认列表 —— 两个站搜索语法不同，留着旧词只会搜不到东西。",
        "不会自动刷新：上次结果会留着，要看最新数据点右上角「刷新」。往下滚会自动加载下一页。",
    ]),
    ("安装模组的三种方式", [
        "① 在线安装：在「浏览 Mod」点开任意模组，右侧抽屉选一个文件点「下载并安装」；CurseForge 的卡片可以直接点「装最新」或「选版本」。",
        "② 本地安装：点上方「安装 ZIP」选择已下好的压缩包，或把 zip 直接拖进窗口。",
        "③ 下载页重装：「下载」页保留队列与历史，成功下载的 zip 可以在这里再装一次。",
    ]),
    ("我的 Mod", [
        "列出当前实例 Mods 目录下的所有模组：名称、版本、作者、依赖。右上角可在网格 / 列表两种视图间切换。",
        "点卡片打开详情抽屉（读取 manifest.json）；开关控制启停；删除默认先备份。多选后可批量启用、禁用或删除。",
        "既无 manifest 也无 dll 的目录会标为「异常」，通常是压缩包多套了一层目录。",
    ]),
    ("体检", [
        "「体检」页把 Mods 目录整个过一遍，一次性列出：缺前置、前置版本太旧、循环依赖、两个模组覆盖同一个文件、重复的 UniqueID、manifest 写坏。",
        "顶部是健康分与问题分级（错误 / 警告 / 提示）。每条问题都写清楚涉及哪几个模组、该做什么，右侧按钮可以直接跳过去处理。",
        "「深度扫描」会逐个读取模组内文件来查同文件冲突，慢一些但更准；平时用默认扫描即可。",
    ]),
    ("实例", [
        "一个游戏目录可以同时存好几套 Mods：原版存档用一套、和朋友联机用另一套，互不打扰。",
        "新建实例可以选「从现有实例复制」，也可以从空目录开始。切换实例后，「我的 Mod」「体检」「下载」看到的都是当前实例的内容。",
        "点「启动游戏」会通过 SMAPI 的 --mods-path 参数带上当前实例启动，不用来回改名。没装 SMAPI 时会提示先去装。",
        "删除实例默认移到回收目录，不会立刻销毁；确认不要了再彻底清除。",
    ]),
    ("整合包", [
        "「整合包」页可以把当前实例导出成一个 .smmpack 文件：包含每个模组的名称、版本、来源与 Nexus/CurseForge 编号。",
        "默认只导出清单，体积小、也不侵犯作者版权；导入时按清单逐个下载。勾选「连文件一起打包」则会把模组本体一起塞进去，适合分享给你信任的人。",
        "导入前会先比对：哪些已装、哪些版本旧了、哪些缺。可以只补缺的，避免覆盖你自己改过的版本。",
    ]),
    ("下载队列", [
        "「下载」页列出排队、进行中与已完成的下载。最多 3 个同时下载，安装阶段仍然一个一个来，避免两个模组同时往 Mods 里写。",
        "每张任务卡有四步进度：打开页面 → 获取授权 → 下载文件 → 安装到游戏。整合包导入时会额外显示「第 n/m 个」子进度。",
        "随时可以取消：排队中、下载中、等授权都能取消，取消会断开连接并删掉没下完的半截文件。",
    ]),
    ("SMAPI 与翻译", [
        "SMAPI 装在游戏根目录（StardewModdingAPI.exe），不在 Mods 里，所以不会出现在「我的 Mod」列表。要卸载去「设置 → 组件 → SMAPI 状态」。",
        "英文模组名与简介默认翻成中文。到「设置 → 组件 → 翻译引擎」下载一次离线模型（约 70 MB），之后永久离线、不限次数，断网也能翻。",
        "没下载模型时用在线翻译，每天有额度；额度用完会在右下角提示去下载离线模型。不想看译文就把界面切成 English。",
    ]),
    ("备份与删除", [
        "删除模组时默认先备份：原文件移到 %APPDATA%\\StardewModManager\\backup，可在设置页点「打开备份文件夹」找回。",
        "彻底删除无法恢复，请先确认。删除实例同理，先进回收目录再清除。",
    ]),
    ("设置页怎么排", [
        "设置页分五组：游戏（目录与语言）、账号凭据（两个站的 Key）、组件（SMAPI 与翻译引擎）、安装与删除（默认备份与二次确认）、关于（版本、免责声明与这份说明）。",
        "组名右边的小字写了这一组是干什么的，找东西先看组名。所有改动即时保存。",
    ]),
    ("常见问题", [
        "游戏启动后模组没生效：确认是通过 SMAPI 启动（软件里的「启动游戏」按钮会带上当前实例），而不是直接开游戏；再确认模组在 Mods 下的一层目录。",
        "提示缺前置 / 版本过旧：去「体检」页看具体是哪条，按提示装对应模组或升级。",
        "下载卡在「获取授权」：Nexus 免费账号的下载必须过网页授权，按提示在内置浏览器里登录一次即可，之后会自动沿用。",
        "遇到「验证你是人类」：在弹出的浏览器窗口里手动完成验证，程序会自动继续，不用关窗口。",
        "设置里的语言切换立即生效并保存，目前支持简体中文与英文。",
    ]),
]

GUIDE_EN = [
    ("What this is", [
        "A desktop tool that runs locally: find mods on Nexus Mods and CurseForge, download them inside the app, install into the game Mods folder, and manage what is installed.",
        "It never modifies the game itself; it only reads the game path and writes to the Mods folder. Everything stays on your machine.",
    ]),
    ("First run", [
        "1. Open Settings -> Game and make sure the game folder is detected (otherwise use Auto-detect or pick it manually).",
        "2. Install SMAPI: every mod needs it. Settings -> Components -> SMAPI status, download and install; the official wizard opens.",
        "3. To download mods online, paste your own free keys in Settings -> Account keys: the Nexus API key and the CurseForge API key are separate.",
    ]),
    ("Browse Mods", [
        "Two source tabs sit at the top: Nexus and CurseForge. Switching rewrites the search hint, sort names, category bar and grid in place.",
        "English keywords work best on both. Nexus adds four sort modes and 27 categories; CurseForge offers its own sorting and categories.",
        "Switching clears the query and returns to that source default list - the two sites do not share search syntax.",
        "Nothing refreshes on its own: the last result is kept, press Refresh for fresh data. Scrolling loads the next page.",
    ]),
    ("Three ways to install", [
        "1. Online: open any mod in Browse Mods and press Download and install in the right drawer; CurseForge cards offer Install latest or Pick a version.",
        "2. Locally: press Install ZIP in the top bar, or drag a zip onto the window.",
        "3. From Downloads: the queue and history stay there, and a finished zip can be installed again.",
    ]),
    ("My Mods", [
        "Lists everything in the current instance: name, version, author, dependencies. Grid and list views in the top-right corner.",
        "Click a card to open its drawer (read from manifest.json); the switch enables or disables it; delete backs up first. Select several to enable, disable or delete in bulk.",
        "A folder with neither manifest nor dll is flagged as broken - usually an extra nested folder inside the archive.",
    ]),
    ("Health check", [
        "The Health page walks the whole Mods folder and reports missing dependencies, outdated dependencies, circular dependencies, two mods shipping the same file, duplicate UniqueIDs and broken manifests.",
        "A health score sits on top with issues graded error, warning and note. Each row says which mods are involved and what to do, with a button to jump there.",
        "Deep scan reads every mod file to catch shared-file conflicts: slower but more accurate. The default scan is enough most of the time.",
    ]),
    ("Instances", [
        "One game folder can hold several mod sets at once: one for your vanilla-ish save, another for co-op, without touching each other.",
        "Create an instance empty or as a copy of an existing one. My Mods, Health and Downloads all follow the active instance.",
        "Launch Game starts SMAPI with --mods-path pointing at the active instance, so nothing has to be renamed. Without SMAPI it tells you to install it first.",
        "Deleting an instance moves it to a trash folder instead of destroying it; purge it only when you are sure.",
    ]),
    ("Modpacks", [
        "Export the active instance as a .smmpack file: name, version, source and store id for every mod.",
        "By default only the manifest is exported - small, and no copyright issue: importing downloads each mod from its store. Tick Include files to bundle the mods themselves for people you trust.",
        "Before importing, the app compares: installed, outdated, missing. You can fill in only what is missing so your own patches stay untouched.",
    ]),
    ("Download queue", [
        "Queued, running and finished downloads live on the Downloads page. Up to three download at once; installation stays one at a time so two mods never write into Mods together.",
        "Each card shows four steps: open page -> authorise -> download -> install. Modpack imports add an item n of m counter.",
        "Cancel any time, including while queued or waiting for authorisation: the connection drops and the partial file is removed.",
    ]),
    ("SMAPI and translation", [
        "SMAPI installs into the game root (StardewModdingAPI.exe), not into Mods, so it never appears in My Mods. Remove it in Settings -> Components -> SMAPI status.",
        "English mod names and summaries are translated into Chinese by default. Download the offline model once in Settings -> Components -> Translation engine (about 70 MB): unlimited and offline afterwards.",
        "Until then an online service is used with a daily quota; the app points you to the offline model when it runs out. Switch the interface to English to see original text only.",
    ]),
    ("Backups and deletion", [
        "Deleting a mod backs it up first: files move to %APPDATA%\\StardewModManager\\backup and can be recovered from Settings.",
        "Permanent deletion cannot be undone. Instances behave the same: trash first, purge later.",
    ]),
    ("How Settings is laid out", [
        "Settings is grouped into five sections: Game (folder and language), Account keys (one key per store), Components (SMAPI and the translation engine), Install and delete (backup and confirmation defaults), About (version, disclaimer and this guide).",
        "The small text beside each group name says what the group is for. Every change saves immediately.",
    ]),
    ("FAQ", [
        "Mods do nothing after launch: start the game through SMAPI (the Launch Game button passes the active instance), and check each mod sits one level below Mods.",
        "Missing dependency or outdated version: the Health page names the exact issue and what to install.",
        "A download stuck on authorise: free Nexus accounts must go through the web authorisation once; sign in inside the built-in browser and it is reused afterwards.",
        "A human-verification challenge appeared: finish it in the popup window, the app continues by itself - do not close it.",
        "The language switch applies and saves immediately; Simplified Chinese and English are supported.",
    ]),
]
