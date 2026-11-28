# 使用说明

> 星露谷物语 Mod 管理器 v2.0.3 · 构建 2026-11-29

## 这是什么

星露谷物语 Mod 管理器是一个本地运行的桌面工具：在 Nexus Mods 与 CurseForge 上找模组、在软件内下载、安装到游戏 Mods 目录，并管理已安装的模组。

它不改动游戏本体文件，只读取游戏路径、写入 Mods 目录。所有数据留在本机，不上传任何信息。

## 第一次使用

1. 打开「设置 → 游戏」，确认游戏目录已识别（没识别到就点「自动检测」或手动选择）。

2. 安装 SMAPI：所有模组都要它。在「设置 → 组件 → SMAPI 状态」点下载并安装，会弹出安装向导。

3. 要在线下载模组，在「设置 → 账号凭据」填入自己的免费 Key：Nexus API Key 与 CurseForge API Key 各填各的，互不通用。

## 浏览 Mod

页面顶部有两个源开关：「Nexus」与「CurseForge」，点一下原地换库，搜索框提示、排序名、分类条、网格全跟着切。

Nexus 用英文关键词最准，可配四种排序与 27 个中文分类；CurseForge 也支持搜索、排序与分类，同样建议英文关键词。

切换源会清空搜索词并回到该源的默认列表 —— 两个站搜索语法不同，留着旧词只会搜不到东西。

不会自动刷新：上次结果会留着，要看最新数据点右上角「刷新」。往下滚会自动加载下一页。

## 安装模组的三种方式

① 在线安装：在「浏览 Mod」点开任意模组，右侧抽屉选一个文件点「下载并安装」；CurseForge 的卡片可以直接点「装最新」或「选版本」。

② 本地安装：点上方「安装 ZIP」选择已下好的压缩包，或把 zip 直接拖进窗口。

③ 下载页重装：「下载」页保留队列与历史，成功下载的 zip 可以在这里再装一次。

## 我的 Mod

列出当前实例 Mods 目录下的所有模组：名称、版本、作者、依赖。右上角可在网格 / 列表两种视图间切换。

点卡片打开详情抽屉（读取 manifest.json）；开关控制启停；删除默认先备份。多选后可批量启用、禁用或删除。

既无 manifest 也无 dll 的目录会标为「异常」，通常是压缩包多套了一层目录。

## 体检

「体检」页把 Mods 目录整个过一遍，一次性列出：缺前置、前置版本太旧、循环依赖、两个模组覆盖同一个文件、重复的 UniqueID、manifest 写坏。

顶部是健康分与问题分级（错误 / 警告 / 提示）。每条问题都写清楚涉及哪几个模组、该做什么，右侧按钮可以直接跳过去处理。

「深度扫描」会逐个读取模组内文件来查同文件冲突，慢一些但更准；平时用默认扫描即可。

## 实例

一个游戏目录可以同时存好几套 Mods：原版存档用一套、和朋友联机用另一套，互不打扰。

新建实例可以选「从现有实例复制」，也可以从空目录开始。切换实例后，「我的 Mod」「体检」「下载」看到的都是当前实例的内容。

点「启动游戏」会通过 SMAPI 的 --mods-path 参数带上当前实例启动，不用来回改名。没装 SMAPI 时会提示先去装。

删除实例默认移到回收目录，不会立刻销毁；确认不要了再彻底清除。

## 整合包

「整合包」页可以把当前实例导出成一个 .smmpack 文件：包含每个模组的名称、版本、来源与 Nexus/CurseForge 编号。

默认只导出清单，体积小、也不侵犯作者版权；导入时按清单逐个下载。勾选「连文件一起打包」则会把模组本体一起塞进去，适合分享给你信任的人。

导入前会先比对：哪些已装、哪些版本旧了、哪些缺。可以只补缺的，避免覆盖你自己改过的版本。

## 下载队列

「下载」页列出排队、进行中与已完成的下载。最多 3 个同时下载，安装阶段仍然一个一个来，避免两个模组同时往 Mods 里写。

每张任务卡有四步进度：打开页面 → 获取授权 → 下载文件 → 安装到游戏。整合包导入时会额外显示「第 n/m 个」子进度。

随时可以取消：排队中、下载中、等授权都能取消，取消会断开连接并删掉没下完的半截文件。

## SMAPI 与翻译

SMAPI 装在游戏根目录（StardewModdingAPI.exe），不在 Mods 里，所以不会出现在「我的 Mod」列表。要卸载去「设置 → 组件 → SMAPI 状态」。

英文模组名与简介默认翻成中文。到「设置 → 组件 → 翻译引擎」下载一次离线模型（约 70 MB），之后永久离线、不限次数，断网也能翻。

没下载模型时用在线翻译，每天有额度；额度用完会在右下角提示去下载离线模型。不想看译文就把界面切成 English。

## 备份与删除

删除模组时默认先备份：原文件移到 %APPDATA%\StardewModManager\backup，可在设置页点「打开备份文件夹」找回。

彻底删除无法恢复，请先确认。删除实例同理，先进回收目录再清除。

## 设置页怎么排

设置页分五组：游戏（目录与语言）、账号凭据（两个站的 Key）、组件（SMAPI 与翻译引擎）、安装与删除（默认备份与二次确认）、关于（版本、免责声明与这份说明）。

组名右边的小字写了这一组是干什么的，找东西先看组名。所有改动即时保存。

## 常见问题

游戏启动后模组没生效：确认是通过 SMAPI 启动（软件里的「启动游戏」按钮会带上当前实例），而不是直接开游戏；再确认模组在 Mods 下的一层目录。

提示缺前置 / 版本过旧：去「体检」页看具体是哪条，按提示装对应模组或升级。

下载卡在「获取授权」：Nexus 免费账号的下载必须过网页授权，按提示在内置浏览器里登录一次即可，之后会自动沿用。

遇到「验证你是人类」：在弹出的浏览器窗口里手动完成验证，程序会自动继续，不用关窗口。

设置里的语言切换立即生效并保存，目前支持简体中文与英文。

---

# User Guide

> Stardew Valley Mod Manager v2.0.3

## What this is

A desktop tool that runs locally: find mods on Nexus Mods and CurseForge, download them inside the app, install into the game Mods folder, and manage what is installed.

It never modifies the game itself; it only reads the game path and writes to the Mods folder. Everything stays on your machine.

## First run

1. Open Settings -> Game and make sure the game folder is detected (otherwise use Auto-detect or pick it manually).

2. Install SMAPI: every mod needs it. Settings -> Components -> SMAPI status, download and install; the official wizard opens.

3. To download mods online, paste your own free keys in Settings -> Account keys: the Nexus API key and the CurseForge API key are separate.

## Browse Mods

Two source tabs sit at the top: Nexus and CurseForge. Switching rewrites the search hint, sort names, category bar and grid in place.

English keywords work best on both. Nexus adds four sort modes and 27 categories; CurseForge offers its own sorting and categories.

Switching clears the query and returns to that source default list - the two sites do not share search syntax.

Nothing refreshes on its own: the last result is kept, press Refresh for fresh data. Scrolling loads the next page.

## Three ways to install

1. Online: open any mod in Browse Mods and press Download and install in the right drawer; CurseForge cards offer Install latest or Pick a version.

2. Locally: press Install ZIP in the top bar, or drag a zip onto the window.

3. From Downloads: the queue and history stay there, and a finished zip can be installed again.

## My Mods

Lists everything in the current instance: name, version, author, dependencies. Grid and list views in the top-right corner.

Click a card to open its drawer (read from manifest.json); the switch enables or disables it; delete backs up first. Select several to enable, disable or delete in bulk.

A folder with neither manifest nor dll is flagged as broken - usually an extra nested folder inside the archive.

## Health check

The Health page walks the whole Mods folder and reports missing dependencies, outdated dependencies, circular dependencies, two mods shipping the same file, duplicate UniqueIDs and broken manifests.

A health score sits on top with issues graded error, warning and note. Each row says which mods are involved and what to do, with a button to jump there.

Deep scan reads every mod file to catch shared-file conflicts: slower but more accurate. The default scan is enough most of the time.

## Instances

One game folder can hold several mod sets at once: one for your vanilla-ish save, another for co-op, without touching each other.

Create an instance empty or as a copy of an existing one. My Mods, Health and Downloads all follow the active instance.

Launch Game starts SMAPI with --mods-path pointing at the active instance, so nothing has to be renamed. Without SMAPI it tells you to install it first.

Deleting an instance moves it to a trash folder instead of destroying it; purge it only when you are sure.

## Modpacks

Export the active instance as a .smmpack file: name, version, source and store id for every mod.

By default only the manifest is exported - small, and no copyright issue: importing downloads each mod from its store. Tick Include files to bundle the mods themselves for people you trust.

Before importing, the app compares: installed, outdated, missing. You can fill in only what is missing so your own patches stay untouched.

## Download queue

Queued, running and finished downloads live on the Downloads page. Up to three download at once; installation stays one at a time so two mods never write into Mods together.

Each card shows four steps: open page -> authorise -> download -> install. Modpack imports add an item n of m counter.

Cancel any time, including while queued or waiting for authorisation: the connection drops and the partial file is removed.

## SMAPI and translation

SMAPI installs into the game root (StardewModdingAPI.exe), not into Mods, so it never appears in My Mods. Remove it in Settings -> Components -> SMAPI status.

English mod names and summaries are translated into Chinese by default. Download the offline model once in Settings -> Components -> Translation engine (about 70 MB): unlimited and offline afterwards.

Until then an online service is used with a daily quota; the app points you to the offline model when it runs out. Switch the interface to English to see original text only.

## Backups and deletion

Deleting a mod backs it up first: files move to %APPDATA%\StardewModManager\backup and can be recovered from Settings.

Permanent deletion cannot be undone. Instances behave the same: trash first, purge later.

## How Settings is laid out

Settings is grouped into five sections: Game (folder and language), Account keys (one key per store), Components (SMAPI and the translation engine), Install and delete (backup and confirmation defaults), About (version, disclaimer and this guide).

The small text beside each group name says what the group is for. Every change saves immediately.

## FAQ

Mods do nothing after launch: start the game through SMAPI (the Launch Game button passes the active instance), and check each mod sits one level below Mods.

Missing dependency or outdated version: the Health page names the exact issue and what to install.

A download stuck on authorise: free Nexus accounts must go through the web authorisation once; sign in inside the built-in browser and it is reused afterwards.

A human-verification challenge appeared: finish it in the popup window, the app continues by itself - do not close it.

The language switch applies and saves immediately; Simplified Chinese and English are supported.
