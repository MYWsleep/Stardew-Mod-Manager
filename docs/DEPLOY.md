# 部署备忘

宣传页托管在 surge.sh 免费套餐，永久有效，自动 HTTPS。

- 线上地址：<https://stardew-mod-installer.surge.sh>
- 本地目录：`site/`（`index.html` + `assets/` + `download/`）
- 发布脚本：`deploy-site.ps1`

## 凭据

**不要写进仓库。** 邮箱 / 口令 / Token 一律走环境变量：

```powershell
$env:SURGE_TOKEN = "<token>"
```

Token 获取方式：`surge login` 登录一次后跑 `surge token`，或者从 `%USERPROFILE%\.netrc` 里取 `machine surge.surge.sh` 那一节的 password 字段。

## 发布

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
$env:SURGE_TOKEN = "<token>"
.\deploy-site.ps1
```

改完 `site/` 里的文件直接重跑即可，surge 会做增量上传（只传变了的文件）。

## 发布前检查

1. **`site/` 目录里的所有文件都会被公开**。别把说明文档、私密配置、未发布的素材放进去。
2. 安装包放在 `site/download/`，文件名带版本号，旧的可以删（页面只引用最新那个）。
3. 改完版本号要同步：`backend/about.py`（`APP_VERSION` 与 `CHANGELOG`）、`web/v2.js` 里的 `__SMM_V2__`、`web/index.html` 的资源查询串 `?v=...`（新版本号去掉点，如 2.0.9 → 209、2.0.10 → 2010）、`installer/installer.nsi`（`APP_VER` 与 `APP_VER4`）、`README.md`、`docs/GUIDE.md`、`site/index.html`（标题 / 下载按钮 / 更新日志 / 文件名 / 页脚）以及 `.github/ISSUE_TEMPLATE/` 里的版本示例。
   发版前用 `grep -rnE "2\.0\.[0-9]" backend web site installer README.md docs .github | grep -v CHANGELOG` 扫一遍：旧版本号只应出现在更新日志（`about.py` 的 `CHANGELOG`、`site/index.html` 的「版本变更」）里。
4. `installer.nsi` **必须保留 UTF-8 BOM**，否则 `makensis` 报 `Bad text encoding`。

## 镜像分片（可选）

早期为了绕过单域名带宽限制，做过把安装包切成 11 份、分别挂到 `smm-p1..p11.surge.sh` 的方案。相关脚本 `deploy-mirrors.ps1` 依赖本地 `_p1.._p11` 目录，没有进仓库。现在直链够用，这套方案已停用。
