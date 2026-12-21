<div align="center">

<img src="docs/screenshots/icon.png" width="96" alt="Stardew Valley Mod Manager">

# 星露谷物语 Mod 管理器

**在 Nexus Mods 和 CurseForge 两个站找模组，选中就装进游戏目录。**

 版本 2.0.11 · Windows 10/11 x64 · 130 MB · 纯本地运行 · 零遥测

[![最新版本](https://img.shields.io/badge/版本-2.0.11-e8b45c)](../../releases/latest)
[![平台](https://img.shields.io/badge/平台-Windows%20x64-4a90d9)](../../releases/latest)
[![许可证](https://img.shields.io/badge/许可证-MIT-3da639)](LICENSE)

[下载](../../releases/latest) · [官网](https://stardew-mod-installer.surge.sh) · [使用说明](docs/GUIDE.md) · [问题反馈](../../issues)

</div>

---

## 截图

| 我的 Mod | 浏览 Mod（双源） |
|:---:|:---:|
| ![我的 Mod](docs/screenshots/02-mods.png) | ![浏览 Mod](docs/screenshots/03-browse.png) |

| 设置 | 免责声明 |
|:---:|:---:|
| ![设置](docs/screenshots/04-settings.png) | ![免责声明](docs/screenshots/01-disclaimer.png) |

---

## 它解决什么问题

装星露谷 Mod 的老流程是：打开浏览器 → 翻 Nexus → 下压缩包 → 解压 → 手动丢进 `Mods` → 发现前置没装 → 回去找前置 → 版本对不上 → 冲突了 → 一个个关掉试。

这个工具把这条链路压成一个界面：搜索、看详情、点安装，剩下的（解压、识别 mod 根目录、前置检查、冲突扫描、启停、备份）它自己做。

---

## 功能

### 双源浏览

Nexus Mods 和 CurseForge 在同一个浏览页里切换，搜索框、排序、分类条跟着换。

- Nexus 走官方 API，按下载量 / 点赞 / 更新时间 / 最新排序，带分类筛选和无限滚动
- CurseForge 同样支持四档排序 + 分类（要自己填一个免费 API Key，两分钟申请）
- 两个站的搜索语法不同，所以切源时会清空关键词，避免拿一套语法去搜另一个库

### 安装

- 从浏览页直接装（选最新版或挑历史版本）
- 从本地压缩包装（拖进去或选文件）
- 自动识别压缩包里的真实 mod 根目录，跳过 `__MACOSX`、`_CommonRedist` 这类垃圾层
- 目标目录已被占用时先备份再覆盖，不静默丢文件
- 检测到安装器（`.exe` / `.bat`）会拒绝，避免把安装程序当 mod 解压

### 体检

装完点一下，出健康度分数 + 问题清单：

| 检查 | 说明 |
|---|---|
| 重复 ID | 两个 mod 声明了同一个 `UniqueID` |
| 前置缺失 | 依赖的 mod 没装 |
| 前置过旧 | 装了，但低于 `MinimumVersion` |
| 循环依赖 | A 依赖 B、B 依赖 A |
| 文件冲突 | 两个 mod 往同一路径写文件 |
| manifest 损坏 | JSON 解析不了 |

深度扫描会真的去比对文件清单（每个 mod 最多 6000 个文件），慢一点但能抓到「两个纹理包覆盖同一个 PNG」这种隐性冲突。

### 多实例

一个游戏目录挂好几套 Mods，随时切换。

实现上用的是 SMAPI 原生的 `--mods-path` 参数，不动游戏目录、不复制文件，切实例只是换启动参数。从软件里点启动，带的就是选中那一套。

### 整合包

把自己调好的一套导出成 `.zip` 发给别人，对方导入就能还原。

- 默认只打**清单**（几十 KB），mod 本体仍从原站下载 —— 尊重作者
- 也可以勾选「连文件一起打包」，适合发私人小圈子
- 导入时逐项比对：已装、版本旧了、完全缺失，分三类列出来

### 下载队列

3 路并行下载，安装串行。

串行是刻意的 —— 同时往同一个目录写文件会打架。界面上能看到「第 2/5 个：Stardew Valley Expanded」这种子进度。

### 其它

- **离线翻译**：ctranslate2 + 本地模型，模组描述直接翻中文，不联网、不调用别人的 API
- **登录态复用**：从本机浏览器抓 Nexus 登录 Cookie，绕开官方 API 的下载限制
- **SMAPI 管理**：检测版本、一键更新
- **备份**：删除 mod 前自动备份，备份目录可一键打开
- **自更新**：检查 GitHub Release，有新版本提示

### 明确不做

- 不收集任何数据，没有遥测、没有统计、没有崩溃上报
- 不修改游戏文件本体，只动 `Mods` 目录
- 不内置盗版资源，所有 mod 都从原站下载

---

## 安装

1. 从 [Releases](../../releases/latest) 下载 `StardewModManager-2.0.11-setup.exe`
2. 双击安装（装完约 130 MB，装到 `D:\Programs\StardewModManager` 或你选的位置）
3. 首次启动会让你读一遍免责声明，读完勾选继续
4. 设置页填游戏目录（一般能自动检测到 Steam 库）

不需要预装 Python，不需要单独的运行环境，装完就能用。

---

## 从源码运行

```powershell
# 需要 Python 3.12+
pip install pywebview requests ctranslate2 sentencepiece
python app.py
```

首次运行会在 `%APPDATA%\StardewModManager\` 建配置目录。

### 命令行参数

| 参数 | 用途 |
|---|---|
| `--selftest` | 起窗口 → 跑一遍 DOM / 桥接 / 渲染探针 → 写日志 → 退出。CI 和打包验证用 |
| （无参数） | 正常启动 |

`--selftest` 会往 `%APPDATA%\StardewModManager\selftest.log` 写结果，五个区块：`probe`（DOM 与 API 就位）、`switch`（视图切换）、`bridge`（异步调用往返）、`render`（各页渲染字节数）、`version`。

---

## 构建

```powershell
# 需要先放开脚本执行策略
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force

.\build.ps1          # PyInstaller onedir 打包
.\build.ps1 -Nsis    # 顺带出 NSIS 安装包（需要装 makensis）
```

构建脚本里的路径都可以用环境变量覆盖：

| 变量 | 默认 |
|---|---|
| `SMM_PYTHON` | 当前 `python` |
| `SMM_OUT` | `dist\StardewModManager` |
| `SMM_WORK` | `build` |

> 打包时会踩一个坑：PyInstaller 会把 `msvcp140.dll` 去重进 `numpy.libs`，导致 `sentencepiece` 的 `_sentencepiece.pyd` 加载失败。`build.ps1` 里已经把 DLL 拷回去了，别删那段。

### 测试

```powershell
python _test_smoke.py    # 33 项：扫描 / 解析 / 体检 / 整合包 / 实例 / 原子写
python _test_api.py      # 27 项：接口存在性与参数校验
python _test_mod_update.py  # 30 项：按 UniqueID 原位更新、旧版备份、原子替换与中途强杀
python _test_optimize.py      # 46 项：下载续传/416/配置与体检缓存等边界
python _test_regressions.py   # 212 项：2.0.9 / 2.0.10 / 2.0.11 的回归测试（含 DPAPI 真机、免责声明条款版本、整合包审计 11 条；检测到 Node 时自动跑 UI 骨架/标签 DOM 回归）
```

五个脚本共 348 项检查（另有 Node UI DOM 回归 9 项），都会把 `APPDATA` 指向临时目录，不碰真实配置。_test_regressions.py 里有一条 DPAPI 真机用例，只在 Windows 上生效。

---

## 目录结构

```
app.py                 主程序：窗口、pywebview 桥、任务队列、全部 API
backend/
  about.py             版本号、更新日志、免责声明、内置说明
  analysis.py          依赖解析、循环检测、文件冲突、拓扑排序
  atomic.py            原子写 / 原子目录替换
  config.py            配置读写
  curseforge.py        CurseForge API 封装
  gamepath.py          游戏目录探测
  instances.py         多实例管理
  modpack.py           整合包导入导出
  mods.py              模组扫描、安装、启停、删除
  nexus.py             Nexus API 封装
  selfupdate.py        GitHub Release 自更新
  smapi.py             SMAPI 版本检测
  translate.py         离线翻译
web/
  index.html           单页结构
  app.js               主逻辑
  v2.js                实例 / 整合包 / 体检 / 双源 扩展
  i18n.js              中英文对照表
  style.css, v2.css    样式
installer/
  installer.nsi        NSIS 安装脚本
  gen_assets.py        安装器位图生成
docs/                  截图、说明、部署备忘
```

---

## 技术栈

**后端** Python 3.12 · pywebview（Edge WebView2）· requests · ctranslate2
**前端** 原生 JS，无框架、无构建步骤，一个 `index.html` 加几个脚本直接跑
**打包** PyInstaller（onedir）· NSIS

没选 Electron 是因为体积差一个数量级：这个方案装完约 130 MB，Electron 起步 200 MB+，还要额外塞一个 Chromium。WebView2 是 Windows 自带的。

---

## 常见问题

**装完启动没反应？**
先确认杀软没拦。程序是未签名 exe，Windows SmartScreen 会提示，点「更多信息 → 仍要运行」。

**界面空白 / 白屏？**
需要 Edge WebView2 运行时。Win11 自带，Win10 如果精简过可能要装一次（微软官网免费）。

**Nexus 下载失败？**
官方 API 对免费用户限制下载，工具里做了浏览器 Cookie 复用来绕过这个限制。如果还是不行，去设置页确认一下 Nexus API Key 填了没有。

**切了实例，进游戏还是旧的一套？**
实例生效需要从软件里点「启动」—— 它会把 `--mods-path` 传给 SMAPI。直接双击游戏图标走的是默认目录。

**翻译模型下不动？**
模型约 100 MB，走的是直链。网络不稳就多试几次，或者暂时关掉翻译。

---

## 相关项目

- [SVL-StardewValleyLauncher](https://github.com/panda-lsy/SVL-StardewValleyLauncher) —— 跨平台的星露谷启动器（.NET + Avalonia），多实例和整合包这两块的交互参考过它
- [SMAPI](https://github.com/Pathoschild/SMAPI) —— 没它这一切都不成立
- [Nexus Mods](https://www.nexusmods.com/stardewvalley) / [CurseForge](https://www.curseforge.com/stardewvalley) —— 模组来源

---

## 许可

[MIT](LICENSE)

本工具是非官方作品，与 ConcernedApe、Nexus Mods、CurseForge 都没有隶属关系。游戏素材与各 mod 的版权归各自作者所有。
