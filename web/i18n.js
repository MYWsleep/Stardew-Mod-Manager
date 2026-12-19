/* ================= 星露谷 Mod 管理器 · 界面语言层 =================
   中文原文 → 英文 字典 + DOM 文本替换。界面文案以中文为源，
   切到 English 时离线逐句替换，不联网、不依赖任何翻译接口。
   新增中文文案时，把它和对应英文加进 DICT 即可。
*/
"use strict";
(function () {
  const DICT = {
    /* ---- 导航 / 顶栏 ---- */
    "在 Nexus 打开": "Open on Nexus",
    "API Key 生成页：": "Generate your API Key at: ",
    "（页面底部）": " (bottom of that page)",
    "下载并安装": "Download & install",
    "没有可下载文件": "No downloadable files",
    "内容还没准备好，请稍后再试": "Content is not ready yet, please try again later",
    "在 Nexus 网页打开": "Open on the Nexus website",
    "已显示 ": "Showing ",
    "剩余 ": "Left ",
    "检测中…": "Checking…",
    "共 ": "Total: ",
    " 个前置": " dependencies",
    " 个": "",
    "已清除 ": "Cleared ",
    " 条": "",
    "已安装，但有新版本 ": "Installed — a newer version ",
    " 可选更新": " is available",
    "（人机验证等了 ": "(human check waited ",
    "已安装模组": "Installed mod",
    "文件夹": "Folder",
    "作者": "Author",
    "大小": "Size",
    "状态": "Status",
    "描述": "Description",
    "前置依赖": "Dependencies",
    "没有声明前置": "No declared dependencies",
    "路径": "Path",
    "必需": "Required",
    "可选": "Optional",
    "未知作者": "Unknown author",
    "上次结果": "Last result",
    "处理中…": "Working…",
    "安装完成": "Installed",
    "安装失败": "Install failed",
    "打开失败": "Failed to open",
    "已取消注册": "Unregistered",
    "未注册": "Not registered",
    "已注册": "Registered",
    "注册失败": "Registration failed",
    "（免费账号）": "(free account)",
    "取授权中…": "Getting authorization…",
    "已取到授权链接，开始下载": "Authorization link acquired, starting download",
    "已抓到链接，开始下载": "Link acquired, starting download",
    "没抓到，稍后再点「重新抓取」": "Nothing captured — try \"Grab again\" later",
    "收到 nxm 链接，正在处理…": "nxm link received, processing…",
    "处理失败": "Processing failed",
    "已注册 nxm:// 协议": "nxm:// protocol registered",
    "Nexus 人机验证没通过，窗口已弹出，请在窗口里点一下验证框再点「重新抓取」": "Nexus human check failed. A window is open — solve the challenge there, then click \"Grab again\".",
    "没能抓到下载授权，点「重新抓取」再试一次": "Could not capture the download authorization. Click \"Grab again\" to retry.",
    "界面语言已切换为简体中文": "Interface language switched to Simplified Chinese",
    "本软件为个人独立开发作品，与 ConcernedApe、Stardew Valley 官方及 Nexus Mods 无隶属、代理或授权关系。模组版权归各作者所有。": "This is an independently developed hobby project. It is not affiliated with, endorsed by or licensed by ConcernedApe, Stardew Valley or Nexus Mods. All mod rights belong to their respective authors.",
    "仅本机 · 无遥测": "Local only · no telemetry",
    "切换后整个界面立即跟着变，选择会被记住": "The whole interface changes instantly, and your choice is remembered",
    "简体中文": "Simplified Chinese",
    "我的 Mod": "My Mods",
    "管理已安装的模组": "Manage installed mods",
    "浏览 Mod": "Browse Mods",
    "从 Nexus 与 CurseForge 找模组、装模组": "Find and install mods from Nexus and CurseForge",
    "下载": "Downloads",
    "下载队列、进度与安装结果": "Queue, progress and results",
    "设置": "Settings",
    "游戏路径、账号凭据与组件": "Game path, credentials and components",
    "游戏路径、API Key 与集成": "Game path, API key and integrations",
    "刷新": "Refresh",
    "已刷新": "Refreshed",
    "安装 ZIP": "Install ZIP",
    "搜索已安装的 Mod…": "Search installed mods…",
    "网格视图": "Grid view",
    "列表视图": "List view",
    "切换视图": "Switch view",
    "星露谷物语 Mod 管理器": "Stardew Valley Mod Manager",
    "星露谷物语 Mod 管理器 · 开发者 MYW": "Stardew Valley Mod Manager · by MYW",
    "正在唤醒 Mod 管理器…": "Waking up the Mod Manager…",
    "启动失败：": "Start failed: ",
    "Mod 管理器": "Mod Manager",
    "个人独立开发 · 完全免费": "Individually developed · completely free",

    /* ---- 我的 Mod ---- */
    "已启用": "Enabled",
    "已禁用": "Disabled",
    "总数": "Total",
    "需处理": "Needs attention",
    "全部": "All",
    "缺少运行前提 SMAPI": "SMAPI runtime missing",
    "已就位": "Ready",
    "前提必安": "Required",
    "所有模组的运行前提，已装入游戏根目录": "Required by every mod; already installed in the game root",
    "没有 SMAPI，Mods 里的模组都不会生效。先装好它再装模组。": "Without SMAPI no mod in Mods will load. Install it first.",
    "已安装，但有新版本 ": "Installed, newer version available: ",
    " 可选更新": " (optional update)",
    "重新检测": "Detect again",
    "已重新检测": "Re-detected",
    "SMAPI 官网": "SMAPI website",
    "获取 SMAPI": "Get SMAPI",
    "我已装好": "I installed it",
    "缺前置": "Missing dependency",
    "ID 重复": "Duplicate ID",
    "结构异常": "Broken structure",
    "解析失败": "Parse error",
    "还没有安装任何 Mod": "No mods installed yet",
    "去「浏览 Mod」找点好玩的，或者直接拖入 zip 文件": "Find something fun in Browse Mods, or drop a zip file here",
    "去「浏览 Mod」挑个模组点「安装」，剩下交给程序": "Pick a mod in Browse Mods, press Install, and let the app do the rest",
    "扫描失败": "Scan failed",
    "（没有描述）": "(no description)",
    "个前置": " dependencies",
    "启用中": "Enabled",
    "在 Nexus 打开": "Open on Nexus",
    "打开文件夹": "Open folder",
    "移除": "Remove",
    "异常": "Broken",
    "manifest.json 不是合法 JSON（SMAPI 会跳过它）": "manifest.json is not valid JSON (SMAPI will skip it)",
    "没有 manifest.json，SMAPI 不会加载它": "No manifest.json — SMAPI will not load it",
    "已启用 ": "Enabled ",
    "已禁用 ": "Disabled ",
    "操作失败": "Action failed",
    "确定要": "Are you sure you want to ",
    "移除并备份": "remove and back up",
    "彻底删除": "delete permanently",
    "」吗？": "?",
    "已移入备份": "Moved to backup",
    "已删除": "Deleted",
    "删除失败": "Delete failed",
    "正在读取已安装的模组…": "Reading installed mods…",

    "正在从 CurseForge 读取…": "Reading from CurseForge…",
    "搜索 CurseForge（英文关键词更准）": "Search CurseForge (English keywords work best)",
    "还没填 CurseForge API Key": "No CurseForge API Key yet",
    "去「设置 → CurseForge API Key」填一个，免费的": "Add one under Settings → CurseForge API Key (it is free)",
    "选版本": "Versions",
    "装最新": "Install latest",
    "收起": "Hide",
    "分类加载中…": "Loading categories…",
    "下载最多": "Most downloaded",
    "CurseForge API Key": "CurseForge API Key",
    "免费申请：": "Get one free at: ",
    "粘贴 CurseForge API Key…": "Paste your CurseForge API Key…",
    "已验证，Key 已保存": "Verified, key saved",
    "请输入新的 CurseForge API Key": "Enter a new CurseForge API Key",
    /* ---- 浏览 ---- */
    "最热门": "Most popular",
    "最多推荐": "Most endorsed",
    "最近更新": "Recently updated",
    "最新发布": "Newest",
    "搜索模组（用英文关键词，如 fishing）": "Search mods (English keywords, e.g. fishing)",
    "全部模组": "All mods",
    "搜索「": "Search ",
    "分类「": "Category ",
    "共 ": "",
    " 个": " mods",
    "已显示 ": "shown ",
    "没有搜到结果": "No results",
    "没有数据": "No data",
    "换个英文关键词试试，比如 fishing、tractor、automate": "Try another English keyword, e.g. fishing, tractor, automate",
    "稍后再试": "Try again later",
    "加载更多": "Load more",
    "加载中…": "Loading…",
    "加载失败：": "Load failed: ",
    "加载失败": "Load failed",
    "未知错误": "Unknown error",
    "正在从 Nexus 读取…": "Reading from Nexus…",
    "共 0 个": "0 mods",
    "文件 (": "Files (",
    "在 Nexus 打开": "Open on Nexus",
    "打开网页": "Open page",
    "主文件": "primary file",

    /* ---- 下载 ---- */
    "排队中": "Queued",
    "排队": "Queued",
    "下载中": "Downloading",
    "下载中…": "Downloading…",
    "等待授权": "Waiting for authorization",
    "已完成": "Done",
    "已取消": "Cancelled",
    "失败": "Failed",
    "失败：": "Failed: ",
    "Premium 直下": "Premium direct",
    "浏览器授权": "Browser authorization",
    "待授权": "Pending authorization",
    "本地": "Local",
    "剩余 ": "Left ",
    "秒": "s",
    "分 ": "m ",
    "小时": "h",
    "（没下完的文件已删掉）": " (unfinished file deleted)",
    "取消中…": "Cancelling…",
    "取消": "Cancel",
    "取消失败": "Cancel failed",
    "已取消，未下载完的文件已删除": "Cancelled, unfinished file deleted",
    "正在取消，未下载完的文件会被删掉": "Cancelling — the unfinished file will be deleted",
    "重试": "Retry",
    "重试失败": "Retry failed",
    "打开下载页": "Open download page",
    "删除记录": "Delete record",
    "下载全部在后台完成": "Downloads finish in the background",
    "还没有下载任务": "No downloads yet",
    "读取队列失败": "Failed to read the queue",
    "清除已完成": "Clear finished",
    "登录 Nexus": "Sign in to Nexus",
    "重新抓取": "Recapture",
    "抓取中…": "Capturing…",
    "已重新排队": "Re-queued",
    "已清除": "Cleared",
    "正在后台打开 Nexus 页面，第一次需要过人机验证，可能要 40-60 秒": "Opening the Nexus page in the background; the first time needs a human check and can take 40–60 s",
    "已打开 Nexus 窗口，登录后回到这里点「从浏览器抓取下载」": "Nexus window opened — sign in, then come back and press Capture download from browser",
    "删除这条记录？": "Delete this record?",
    "这个模组已装进 Mods：": "This mod is already installed in Mods: ",
    "它没有装进 Mods 的文件": "It has no files installed in Mods",
    "只删记录": "Delete record only",
    "删记录": "Delete record",
    "删记录 + 删文件": "Delete record + files",
    "删文件": "Delete files",
    "读取失败": "Failed to read",

    /* ---- 设置 ---- */
    "游戏目录": "Game folder",
    "缺少 Stardew Valley.exe 的目录不会被接受": "A folder without Stardew Valley.exe is not accepted",
    "未设置": "Not set",
    "选择…": "Choose…",
    "自动检测": "Auto-detect",
    "打开 Mods 文件夹": "Open Mods folder",
    "地址已复制": "Path copied",
    "已设置游戏路径": "Game path set",
    "已自动检测：": "Auto-detected: ",
    "没有找到星露谷安装目录": "Stardew Valley folder not found",
    "路径待确认": "Path needs confirmation",
    "未找到游戏": "Game not found",
    "已就绪": "Ready",
    "页面底部生成": "generated at the bottom of the page",
    "粘贴 API Key…": "Paste API key…",
    "保存并验证": "Save and verify",
    "验证中…": "Verifying…",
    "已验证：": "Verified: ",
    "验证失败": "Verification failed",
    "API Key 已保存": "API key saved",
    "请输入新的 API Key": "Enter a new API key",
    "设置失败": "Save failed",
    "SMAPI 状态": "SMAPI status",
    "安装状态": "Status",
    "当前版本": "Current version",
    "最新版本": "Latest version",
    "安装位置": "Location",
    "已安装": "Installed",
    "未安装": "Not installed",
    "未知": "Unknown",
    "检查更新": "Check for updates",
    "检查失败": "Check failed",
    /* ---- 应用自更新（设置 → 关于） ---- */
    "检查更新失败": "Update check failed",
    "已是最新版本": "You're up to date",
    "最新 Release：": "Latest release: ",
    "发现新版本 ": "New version available: ",
    "，但发布页没有可下载的安装包": ", but the release has no downloadable installer",
    " · 安装包 ": " · installer ",
    " · 发布 ": " · published ",
    "正在下载更新 ": "Downloading update ",
    "下载更新": "Download update",
    "重启并更新": "Restart & update",
    "查看发布页": "View release page",
    "下载完成，可以重启并更新": "Download complete — ready to restart and update",
    "更新包下载完成": "Update package downloaded",
    "已取消下载": "Download cancelled",
    "正在启动安装程序，管理器即将关闭…": "Starting the installer — the manager will close…",
    "更新程序已启动，安装完成后会自动重新打开管理器": "Installer started — the manager will reopen after installation",
    "更新包地址无效，请重新检查更新": "Invalid update URL — please check for updates again",
    "更新包路径无效，请重新下载": "Invalid update path — please download again",
    "更新包不存在，可能没下载完": "Update package is missing — the download may be incomplete",
    "下载失败：没有拿到安装包路径": "Download failed: no installer path was returned",
    "无法启动安装程序": "Could not start the installer",
    /* ---- 更新提醒 / 中文翻译 ---- */
    "可更新的模组 (": "Updatable mods (",
    "下载会走内置浏览器取授权": "Downloads use the built-in browser for authorization",
    " 个可更新模组": " updatable mods",
    " 个模组有新版本": " mods have updates",
    "Nexus 最新版本 ": "Nexus latest ",
    "已开始更新到 v": "Update started for v",
    "已经是最新版本": "Already the latest version",
    "已开始更新": "Update started",
    "，去「下载」看进度": ", check Downloads for progress",
    "全部都是最新版本": "Everything is up to date",
    "更新失败": "Update failed",
    "可更新 ": "Update to ",
    "检查中…": "Checking…",
    "准备中…": "Preparing…",
    "翻译中…": "Translating…",
    "模组简介": "About this mod",
    "在线翻译额度用完了 —— 到「设置 → 翻译引擎」下载离线模型，之后就能一直翻": "The online translation quota is used up. Download the offline model in Settings → Translation engine to keep translating.",
  "翻译引擎": "Translation engine",
  "离线模型在本机运行，不联网、没有每日额度，下载一次永久可用": "The offline model runs on this PC: no network, no daily quota, install once and keep it.",
  "当前引擎": "Current engine",
  "离线模型": "Offline model",
  "下载离线模型": "Download offline model",
  "清空翻译缓存": "Clear translation cache",
  "离线模型 · 不限次数": "Offline model · unlimited",
  "在线翻译 · 有每日额度": "Online · daily quota",
  "在线额度已用完": "Online quota used up",
  "未下载": "Not installed",
  "下载中": "Downloading",
  "已安装": "Installed",
  "下载失败：": "Download failed: ",
  "，点按钮重试": ", click the button to retry",
  "未知错误": "unknown error",
  "英文内容直接在本机翻成中文，断网也能用": "English text is translated on this machine; works offline too.",
  "正在下载（约 70 MB），可以离开这个页面等着": "Downloading (about 70 MB). You can leave this page while it runs.",
  "下载约 70 MB；下完之前先用在线翻译（有每日额度）": "About 70 MB; until it finishes, online translation is used (daily quota).",
  "下载中…": "Downloading…",
  "启动下载失败": "Could not start the download",
  "翻译缓存已清空": "Translation cache cleared",
  "清空失败": "Clear failed",
  "离线翻译模型已就绪，现在可以无限翻译了": "Offline translation is ready — unlimited from now on.",
    "个模组有新版本": " mods have updates",
    " → 最新 ": " → latest ",
    "发现问题": "Issues found",
    "更新": "Update",
    "查看": "View",
    "发现 ": "Found ",

    "SMAPI 检查完成": "SMAPI check finished",
    "SMAPI 可更新：": "SMAPI update available: ",
    "卸载 SMAPI": "Uninstall SMAPI",
    "卸载 SMAPI？": "Uninstall SMAPI?",
    "确认卸载": "Confirm uninstall",
    "卸载失败": "Uninstall failed",
    "已卸载": "Uninstalled",
    "会删除游戏根目录下的 SMAPI 程序和 smapi-internal 文件夹。": "This removes StardewModdingAPI.exe and the smapi-internal folder from the game root.",
    "Mods 里的模组不受影响，但删掉 SMAPI 后游戏就不再加载任何 mod。": "Mods stay untouched, but without SMAPI the game loads no mods.",
    "SMAPI 装在游戏根目录，不在 Mods 列表里 —— 所以「我的 Mod」里看不到它，删也删不掉。要卸掉用下面的按钮。": "SMAPI lives in the game root, not in Mods, so it never appears in My Mods. Use the button below to remove it.",
    "其他": "Other",
    "安装前自动备份同名 Mod": "Back up a same-name mod before installing",
    "删除时移入备份而不是彻底删除": "Move to backup instead of deleting permanently",
    "打开备份文件夹": "Open backup folder",
    "语言 / Language": "Language",
    "切换后整个界面立即跟着变，选择会被记住": "The whole interface changes instantly, and your choice is remembered",
    "简体中文": "Simplified Chinese",
    "English": "English",
    "关于": "About",
    "开发者": "Developer",
    "版本": "Version",
    "构建日期": "Build date",
    "数据去向": "Data",
    "仅本机 · 无遥测": "Local only · no telemetry",
    "查看免责声明": "View disclaimer",
    "使用说明": "User guide",

    /* ---- 设置页分组 ---- */
    "游戏": "Game",
    "没设对路径，别的都白搭": "Nothing works without a valid path",
    "判定条件": "Requirement",
    "目录里有 Stardew Valley.exe": "Folder contains Stardew Valley.exe",
    "生效范围": "Applies to",
    "界面文案、按钮、提示": "UI text, buttons, hints",
    "账号凭据": "Credentials",
    "两个站各填各的，不通用": "One per site — not interchangeable",
    "生成页：": "Generate one at: ",
    "（页面最下面）": " (bottom of the page)",
    "→ API Keys → 新建（填 Key 后浏览页才出结果）": " → API Keys → create one (needed for browse results)",
    "组件": "Components",
    "SMAPI 与离线翻译": "SMAPI and offline translation",
    "SMAPI 装在游戏根目录，不在 Mods 列表里 —— 「我的 Mod」看不到它，也删不掉。要卸掉用下面的按钮。": "SMAPI lives in the game root, not in the Mods list — it never shows up under My Mods and cannot be deleted there. Use the buttons below to remove it.",
    "离线模型在本机运行，不联网、没有每日额度，下载一次永久可用。": "The offline model runs locally: no network, no daily quota, one download and it works forever.",
    "安装与删除": "Install & delete",
    "默认值一般不用改": "Defaults are usually fine",
    "同名的旧版本会挪进 Mods.backup，随时能翻回来": "An existing same-name version is moved into Mods.backup and can be restored anytime",
    "关掉之后删除不可撤销": "Once off, deletion cannot be undone",
    /* ---- 关于 / 免责声明 / 使用说明 ---- */
    "免责声明": "Disclaimer",
    "独立开发者声明": "Independent developer statement",
    "免责声明 · 首次启动须阅读": "Disclaimer · please read on first run",
    "独立开发者声明 · 开发者 ": "Independent developer statement · by ",
    "我已知晓": "I understand",
    "我已知晓（": "I understand (",
    "秒）": "s)",
    "请阅读以下条款，5 秒后可确认": "Please read the terms; confirmation unlocks in 5 seconds",
    "点击下方按钮表示你已阅读并同意上述条款": "Pressing the button below means you have read and accept the terms above",
    "正在准备条款…": "Preparing terms…",
    "内置使用说明": "Built-in user guide",
    "不会离开程序，也不依赖任何外部文件": "Stays inside the app, with no external files",
    "点击空白处或按 Esc 关闭": "Click the blank area or press Esc to close",
    "找不到使用说明": "User guide not found",
    "中文就绪": "Ready",

    /* ---- 其它 ---- */
    "移除并备份": "Remove and back up",
    "未知接口:": "Unknown method: ",
    "桥接未就绪": "Bridge not ready",
    "请检查网络": "Check your network",
    "请拖入 zip 文件": "Drop a zip file",
    "无法读取拖入文件路径，请用「安装 ZIP」按钮": "Cannot read the dropped file path; use the Install ZIP button",
    "正在处理…": "Working…",

    /* ---- 分类（英文原名） ---- */
    "玩法机制": "Gameplay Mechanics",
    "界面美化": "User Interface",
    "扩展内容": "Expansions",
    "角色": "Characters",
    "新增角色": "New Characters",
    "人物立绘": "Portraits",
    "视觉画面": "Visuals and Graphics",
    "物品道具": "Items",
    "作物": "Crops",
    "钓鱼": "Fishing",
    "制作合成": "Crafting",
    "地图场景": "Maps",
    "建筑": "Buildings",
    "家具": "Furniture",
    "服饰": "Clothing",
    "畜牧动物": "Livestock and Animals",
    "宠物马匹": "Pets / Horses",
    "对话文本": "Dialogue",
    "事件": "Events",
    "地点": "Locations",
    "室内装修": "Interiors",
    "玩家": "Player",
    "音频": "Audio",
    "作弊": "Cheats",
    "模组工具": "Modding Tools",
    "其他杂项": "Miscellaneous",
  };

  const KEYS = Object.keys(DICT).sort((a, b) => b.length - a.length);
  const CJK = /[\u4e00-\u9fff]/;
  const ORIG = new WeakMap();   // textNode -> 中文原文
  const LAST = new WeakMap();   // textNode -> 上次写入的值
  const EORIG = new WeakMap();  // element -> {placeholder, title}
  let LANG = "zh-CN";
  let applying = false;

  function tr(s) {
    if (!s || LANG === "zh-CN" || !CJK.test(s)) return s;
    let out = String(s);
    for (let i = 0; i < KEYS.length; i++) {
      const k = KEYS[i];
      if (out.indexOf(k) !== -1) out = out.split(k).join(DICT[k]);
    }
    return out;
  }

  function applyText(node) {
    const src = node.nodeValue;
    if (src == null) return;
    let base = ORIG.get(node);
    const last = LAST.get(node);
    if (base === undefined || (src !== base && src !== last)) { base = src; ORIG.set(node, base); }
    const out = LANG === "zh-CN" ? base : tr(base);
    if (src !== out) { node.nodeValue = out; LAST.set(node, out); }
  }

  function apply(root) {
    if (applying) return;
    const base = root || document.body;
    if (!base) return;
    applying = true;
    try {
      if (LANG !== "zh-CN") {
        const walker = document.createTreeWalker(base, NodeFilter.SHOW_TEXT, null);
        const nodes = [];
        while (walker.nextNode()) nodes.push(walker.currentNode);
        for (const n of nodes) {
          const p = n.parentNode;
          if (!p) continue;
          const tag = p.nodeName;
          if (tag === "SCRIPT" || tag === "STYLE" || tag === "TEXTAREA") continue;
          applyText(n);
        }
      } else {
        const walker = document.createTreeWalker(base, NodeFilter.SHOW_TEXT, null);
        const nodes = [];
        while (walker.nextNode()) nodes.push(walker.currentNode);
        for (const n of nodes) {
          const b = ORIG.get(n);
          if (b !== undefined && n.nodeValue !== b) { n.nodeValue = b; LAST.set(n, b); }
          else if (b === undefined) ORIG.set(n, n.nodeValue);
        }
      }
      const els = base.querySelectorAll ? base.querySelectorAll("[placeholder],[title]") : [];
      for (const el of els) {
        let rec = EORIG.get(el);
        if (!rec) { rec = {}; EORIG.set(el, rec); }
        for (const attr of ["placeholder", "title"]) {
          const cur = el.getAttribute(attr);
          if (cur == null) continue;
          if (rec[attr] === undefined) rec[attr] = cur;
          else if (cur !== rec[attr] && cur !== tr(rec[attr])) rec[attr] = cur;
          const want = LANG === "zh-CN" ? rec[attr] : tr(rec[attr]);
          if (cur !== want) el.setAttribute(attr, want);
        }
      }
    } finally {
      applying = false;
    }
  }

  let timer = null;
  function schedule() {
    if (timer) return;
    timer = setTimeout(() => { timer = null; apply(document.body); }, 30);
  }

  function setLang(lang) {
    LANG = lang === "en" ? "en" : "zh-CN";
    document.documentElement.lang = LANG;
    apply(document.body);
    if (typeof window.onLangApplied === "function") {
      try { window.onLangApplied(LANG); } catch (e) { console.error(e); }
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    apply(document.body);
    const obs = new MutationObserver(() => { if (LANG !== "zh-CN") schedule(); });
    obs.observe(document.body, { childList: true, subtree: true, characterData: true });
  });

  window.SMM_I18N = {
    get lang() { return LANG; },
    setLang,
    tr,
    apply,
    dict: DICT,
  };
})();
