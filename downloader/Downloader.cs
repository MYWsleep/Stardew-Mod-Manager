using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Net.Cache;
using System.Net.Security;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace StardewModDownloader
{
    internal sealed class VersionInfo
    {
        public string Version;
        public long Size;
        public string Sha256;
        public string[] Urls;
    }

    internal sealed class SourceProbe
    {
        public string Url;
        public string DisplayName;
        public double Speed;
        public bool SupportsRange;
        public long Total;
        public string Error;
    }

    internal sealed class SegmentState
    {
        public long Start;
        public long End;
        public long Done;
        public long Length { get { return End - Start + 1; } }
    }

    internal sealed class DownloadState
    {
        public string Version;
        public string Sha256;
        public long Total;
        public string Mode;
        public List<SegmentState> Segments = new List<SegmentState>();
    }

    internal sealed class ChecksumException : Exception
    {
        public ChecksumException(string message) : base(message) { }
    }

    internal sealed class AttemptContext
    {
        public volatile bool Failed;
        public volatile bool Cancelled;
        public string Failure;
        private readonly object failLock = new object();
        private readonly object reqLock = new object();
        private readonly List<HttpWebRequest> active = new List<HttpWebRequest>();

        public void Fail(Exception ex)
        {
            lock (failLock)
            {
                if (Failure == null) Failure = ex.Message;
                Failed = true;
            }
            AbortAll();
        }

        public void Register(HttpWebRequest req)
        {
            lock (reqLock) active.Add(req);
        }

        public void Unregister(HttpWebRequest req)
        {
            lock (reqLock) active.Remove(req);
        }

        public void AbortAll()
        {
            HttpWebRequest[] copy;
            lock (reqLock) copy = active.ToArray();
            foreach (HttpWebRequest r in copy)
            {
                try { r.Abort(); } catch { }
            }
        }
    }

    internal sealed class GoldProgressBar : Control
    {
        private int val;
        public int Value
        {
            get { return val; }
            set
            {
                int v = Math.Max(0, Math.Min(1000, value));
                if (v != val) { val = v; Invalidate(); }
            }
        }

        public GoldProgressBar()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
            BackColor = Color.FromArgb(24, 20, 16);
            TabStop = false;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            RectangleF back = new RectangleF(0, 0, Width - 1, Height - 1);
            using (GraphicsPath path = RoundRect(back, Height / 2f))
            using (SolidBrush b = new SolidBrush(Color.FromArgb(52, 42, 32)))
                g.FillPath(b, path);
            if (val > 0)
            {
                float w = Math.Max(Height, (Width - 1) * (val / 1000f));
                if (w > Width - 1) w = Width - 1;
                RectangleF fill = new RectangleF(0, 0, w, Height - 1);
                using (GraphicsPath fp = RoundRect(fill, Height / 2f))
                using (LinearGradientBrush lb = new LinearGradientBrush(new RectangleF(0, 0, Math.Max(2, w), Height), Color.FromArgb(240, 204, 132), Color.FromArgb(196, 146, 76), LinearGradientMode.Horizontal))
                    g.FillPath(lb, fp);
            }
        }

        private static GraphicsPath RoundRect(RectangleF r, float radius)
        {
            float d = radius * 2f;
            if (d > r.Width) d = r.Width;
            if (d > r.Height) d = r.Height;
            GraphicsPath p = new GraphicsPath();
            if (d <= 0) { p.AddRectangle(r); return p; }
            p.AddArc(r.X, r.Y, d, d, 180, 90);
            p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }
    }

    internal sealed class MainForm : Form
    {
        private const string UserAgent = "StardewModManager-Downloader/" + BuildInfo.Version;
        private const int SegmentsWanted = 8;
        private const long SegmentThreshold = 1048576;
        private const int ProbeBytes = 131072;
        private const int ProbeTimeoutMs = 10000;
        private const int DownloadTimeoutMs = 30000;

        private readonly string versionUrl;
        private readonly string downloadDir;
        private readonly string logPath;
        private readonly object logLock = new object();

        private string exePath;
        private string partPath;
        private string statePath;

        private Label versionLabel;
        private Label statusLabel;
        private GoldProgressBar bar;
        private Label percentLabel;
        private Label infoLabel;
        private Label speedLabel;
        private Label sourceLabel;
        private Label detailLabel;
        private Button retryButton;
        private Button exitButton;

        private volatile bool cancelRequested;
        private volatile bool busy;
        private volatile AttemptContext currentCtx;
        private bool closingPending;

        static MainForm()
        {
            try
            {
                ServicePointManager.DefaultConnectionLimit = 64;
                ServicePointManager.Expect100Continue = false;
                // TLS 1.2 without depending on newer compile-time enum members.
                ServicePointManager.SecurityProtocol = (SecurityProtocolType)(3072 | 768);
            }
            catch { }
        }

        public MainForm(string versionUrlOverride, string downloadDirOverride)
        {
            versionUrl = string.IsNullOrEmpty(versionUrlOverride) ? BuildInfo.VersionUrl : versionUrlOverride;
            downloadDir = string.IsNullOrEmpty(downloadDirOverride)
                ? Path.Combine(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "StardewModManager"), "Downloader")
                : downloadDirOverride;
            logPath = Path.Combine(downloadDir, "downloader.log");

            Text = "星露谷 Mod 管理器 · 下载器 v" + BuildInfo.Version;
            ClientSize = new Size(620, 372);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(24, 20, 16);
            ForeColor = Color.FromArgb(240, 230, 216);
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            try { EnableDarkTitleBar(); } catch { }

            Label title = new Label();
            title.Text = "星露谷 Mod 管理器";
            title.Font = new Font("Microsoft YaHei UI", 20f, FontStyle.Bold, GraphicsUnit.Point);
            title.ForeColor = Color.FromArgb(232, 195, 122);
            title.BackColor = Color.Transparent;
            title.AutoSize = true;
            title.Location = new Point(30, 18);
            Controls.Add(title);

            Label sub = new Label();
            sub.Text = "完整安装包下载器";
            sub.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Regular, GraphicsUnit.Point);
            sub.ForeColor = Color.FromArgb(168, 152, 128);
            sub.BackColor = Color.Transparent;
            sub.AutoSize = true;
            sub.Location = new Point(34, 62);
            Controls.Add(sub);

            versionLabel = new Label();
            versionLabel.Text = "正在获取版本信息…";
            versionLabel.ForeColor = Color.FromArgb(214, 196, 166);
            versionLabel.BackColor = Color.Transparent;
            versionLabel.AutoSize = false;
            versionLabel.TextAlign = ContentAlignment.MiddleRight;
            versionLabel.Location = new Point(300, 36);
            versionLabel.Size = new Size(286, 24);
            Controls.Add(versionLabel);

            Panel line = new Panel();
            line.BackColor = Color.FromArgb(78, 62, 44);
            line.Location = new Point(34, 96);
            line.Size = new Size(552, 1);
            Controls.Add(line);

            statusLabel = new Label();
            statusLabel.Text = "正在启动…";
            statusLabel.Font = new Font("Microsoft YaHei UI", 11f, FontStyle.Bold, GraphicsUnit.Point);
            statusLabel.ForeColor = Color.FromArgb(244, 234, 218);
            statusLabel.BackColor = Color.Transparent;
            statusLabel.AutoSize = false;
            statusLabel.AutoEllipsis = true;
            statusLabel.Location = new Point(34, 112);
            statusLabel.Size = new Size(552, 28);
            Controls.Add(statusLabel);

            bar = new GoldProgressBar();
            bar.Location = new Point(34, 150);
            bar.Size = new Size(500, 22);
            Controls.Add(bar);

            percentLabel = new Label();
            percentLabel.Text = "0.0%";
            percentLabel.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold, GraphicsUnit.Point);
            percentLabel.ForeColor = Color.FromArgb(232, 195, 122);
            percentLabel.BackColor = Color.Transparent;
            percentLabel.AutoSize = false;
            percentLabel.TextAlign = ContentAlignment.MiddleRight;
            percentLabel.Location = new Point(538, 149);
            percentLabel.Size = new Size(48, 24);
            Controls.Add(percentLabel);

            infoLabel = new Label();
            infoLabel.Text = "已下载 0.0 MB / 0.0 MB";
            infoLabel.ForeColor = Color.FromArgb(214, 196, 166);
            infoLabel.BackColor = Color.Transparent;
            infoLabel.AutoSize = false;
            infoLabel.Location = new Point(34, 182);
            infoLabel.Size = new Size(300, 22);
            Controls.Add(infoLabel);

            speedLabel = new Label();
            speedLabel.Text = "速度 --  ·  剩余 --";
            speedLabel.ForeColor = Color.FromArgb(214, 196, 166);
            speedLabel.BackColor = Color.Transparent;
            speedLabel.AutoSize = false;
            speedLabel.TextAlign = ContentAlignment.MiddleRight;
            speedLabel.Location = new Point(316, 182);
            speedLabel.Size = new Size(270, 22);
            Controls.Add(speedLabel);

            sourceLabel = new Label();
            sourceLabel.Text = "当前源：正在选择…";
            sourceLabel.ForeColor = Color.FromArgb(214, 196, 166);
            sourceLabel.BackColor = Color.Transparent;
            sourceLabel.AutoSize = false;
            sourceLabel.AutoEllipsis = true;
            sourceLabel.Location = new Point(34, 208);
            sourceLabel.Size = new Size(552, 22);
            Controls.Add(sourceLabel);

            detailLabel = new Label();
            detailLabel.Text = "所有来源下载完成后都会校验 SHA-256；未通过校验的安装包绝不会被启动。";
            detailLabel.ForeColor = Color.FromArgb(150, 136, 116);
            detailLabel.BackColor = Color.Transparent;
            detailLabel.AutoSize = false;
            detailLabel.Location = new Point(34, 240);
            detailLabel.Size = new Size(552, 52);
            Controls.Add(detailLabel);

            retryButton = new Button();
            retryButton.Text = "重试";
            retryButton.FlatStyle = FlatStyle.Flat;
            retryButton.FlatAppearance.BorderSize = 0;
            retryButton.BackColor = Color.FromArgb(232, 195, 122);
            retryButton.ForeColor = Color.FromArgb(34, 26, 16);
            retryButton.Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Bold, GraphicsUnit.Point);
            retryButton.Location = new Point(386, 312);
            retryButton.Size = new Size(104, 36);
            retryButton.Cursor = Cursors.Hand;
            retryButton.Visible = false;
            retryButton.Click += delegate { StartDownload(); };
            Controls.Add(retryButton);

            exitButton = new Button();
            exitButton.Text = "关闭";
            exitButton.FlatStyle = FlatStyle.Flat;
            exitButton.FlatAppearance.BorderColor = Color.FromArgb(94, 76, 54);
            exitButton.FlatAppearance.BorderSize = 1;
            exitButton.BackColor = Color.FromArgb(36, 30, 24);
            exitButton.ForeColor = Color.FromArgb(214, 196, 166);
            exitButton.Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Regular, GraphicsUnit.Point);
            exitButton.Location = new Point(498, 312);
            exitButton.Size = new Size(88, 36);
            exitButton.Cursor = Cursors.Hand;
            exitButton.Click += delegate { Close(); };
            Controls.Add(exitButton);

            Shown += delegate { StartDownload(); };
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

        private void EnableDarkTitleBar()
        {
            int on = 1;
            try { DwmSetWindowAttribute(Handle, 20, ref on, 4); } catch { }
            try { DwmSetWindowAttribute(Handle, 19, ref on, 4); } catch { }
        }

        private void Log(string msg)
        {
            try
            {
                lock (logLock)
                {
                    Directory.CreateDirectory(downloadDir);
                    File.AppendAllText(logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "  " + msg + Environment.NewLine, new UTF8Encoding(false));
                }
            }
            catch { }
        }

        private void Post(Action a)
        {
            if (IsDisposed || Disposing) return;
            try
            {
                if (IsHandleCreated) BeginInvoke(a);
            }
            catch (ObjectDisposedException) { }
            catch (InvalidOperationException) { }
        }

        private void ShowPhase(string status, string source)
        {
            Post(delegate
            {
                statusLabel.ForeColor = Color.FromArgb(244, 234, 218);
                statusLabel.Text = status;
                if (source != null) sourceLabel.Text = "当前源：" + source;
                detailLabel.ForeColor = Color.FromArgb(150, 136, 116);
                detailLabel.Text = "所有来源下载完成后都会校验 SHA-256；未通过校验的安装包绝不会被启动。";
                retryButton.Visible = false;
            });
        }

        private void ShowError(string message)
        {
            Post(delegate
            {
                statusLabel.ForeColor = Color.FromArgb(255, 150, 128);
                statusLabel.Text = "下载失败";
                sourceLabel.Text = "当前源：无可用来源";
                speedLabel.Text = "速度 --  ·  剩余 --";
                detailLabel.ForeColor = Color.FromArgb(255, 176, 156);
                detailLabel.Text = "错误：" + message + " 请检查网络后点『重试』；已下载的分段会保留续传。";
                retryButton.Visible = true;
            });
        }

        private void UpdateUi(long done, long total, double speed, string sourceName, string status)
        {
            if (done < 0) done = 0;
            if (total > 0 && done > total) done = total;
            double pct = total > 0 ? done * 100.0 / total : 0;
            int value = (int)Math.Round(pct * 10);
            Post(delegate
            {
                bar.Value = value;
                percentLabel.Text = pct.ToString("0.0") + "%";
                infoLabel.Text = "已下载 " + FormatMb(done) + " / " + FormatMb(total);
                string speedText = speed > 0 ? FormatSpeed(speed) : "--";
                string etaText = "--";
                if (speed > 1000 && total > done)
                {
                    double eta = (total - done) / speed;
                    etaText = FormatEta(eta);
                }
                else if (total > 0 && done >= total) etaText = "00:00";
                speedLabel.Text = "速度 " + speedText + "  ·  剩余 " + etaText;
                if (sourceName != null) sourceLabel.Text = "当前源：" + sourceName;
                if (status != null) statusLabel.Text = status;
            });
        }

        private static string FormatMb(long bytes)
        {
            return (bytes / 1048576.0).ToString("0.0") + " MB";
        }

        private static string FormatSpeed(double bps)
        {
            if (bps >= 1048576) return (bps / 1048576.0).ToString("0.00") + " MB/s";
            return (bps / 1024.0).ToString("0") + " KB/s";
        }

        private static string FormatEta(double sec)
        {
            if (sec < 0 || double.IsNaN(sec) || double.IsInfinity(sec)) return "--";
            int s = (int)Math.Ceiling(sec);
            if (s >= 3600) return (s / 3600) + ":" + ((s % 3600) / 60).ToString("00") + ":" + (s % 60).ToString("00");
            return (s / 60).ToString("00") + ":" + (s % 60).ToString("00");
        }

        private void StartDownload()
        {
            if (busy) return;
            busy = true;
            cancelRequested = false;
            closingPending = false;
            retryButton.Visible = false;
            bar.Value = 0;
            percentLabel.Text = "0.0%";
            infoLabel.Text = "已下载 0.0 MB / " + FormatMb(BuildInfo.Size);
            speedLabel.Text = "速度 --  ·  剩余 --";
            sourceLabel.Text = "当前源：正在选择…";
            detailLabel.ForeColor = Color.FromArgb(150, 136, 116);
            detailLabel.Text = "所有来源下载完成后都会校验 SHA-256；未通过校验的安装包绝不会被启动。";
            statusLabel.ForeColor = Color.FromArgb(244, 234, 218);
            statusLabel.Text = "正在获取版本信息…";
            Thread t = new Thread(RunDownload);
            t.IsBackground = true;
            t.Name = "smm-download";
            t.Start();
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (busy && currentCtx != null && !closingPending)
            {
                e.Cancel = true;
                closingPending = true;
                cancelRequested = true;
                statusLabel.Text = "正在保存断点…";
                Log("窗口关闭：取消下载并保存断点");
                AttemptContext c = currentCtx;
                if (c != null) c.AbortAll();
                return;
            }
            base.OnFormClosing(e);
        }

        private void RunDownload()
        {
            DownloadState state = null;
            try
            {
                Directory.CreateDirectory(downloadDir);
                Log("=== 下载器启动 v" + BuildInfo.Version + "；version.json=" + versionUrl + "；downloadDir=" + downloadDir);
                ShowPhase("正在获取版本信息…", "正在读取 version.json…");
                VersionInfo info = FetchVersionInfo();
                if (cancelRequested) return;
                string suffix = info.Version + "-setup.exe";
                exePath = Path.Combine(downloadDir, "StardewModManager-" + suffix);
                partPath = exePath + ".part";
                statePath = partPath + ".json";
                string sizeMb = FormatMb(info.Size);
                Post(delegate
                {
                    versionLabel.Text = "安装包 v" + info.Version + " · " + sizeMb;
                    infoLabel.Text = "已下载 0.0 MB / " + sizeMb;
                });
                Log("目标版本=" + info.Version + " size=" + info.Size + " sha256=" + info.Sha256);
                Log("来源列表：" + string.Join(" | ", info.Urls));

                // 已有校验通过的最终安装包：直接启动，避免重复下载。
                if (File.Exists(exePath))
                {
                    ShowPhase("发现已下载的安装包，正在校验 SHA-256…", info.Version);
                    string existingHash = HashFile(exePath);
                    if (string.Equals(existingHash, info.Sha256, StringComparison.OrdinalIgnoreCase))
                    {
                        Log("已有安装包校验通过，跳过下载：" + exePath);
                        UpdateUi(info.Size, info.Size, 0, info.Version + "（本地缓存）", "SHA-256 校验通过，正在启动安装程序…");
                        LaunchInstaller(exePath);
                        return;
                    }
                    Log("已有安装包 SHA-256 不匹配，删除后重新下载；实际=" + existingHash);
                    try { File.Delete(exePath); } catch { }
                }

                state = LoadState(info);
                if (state != null)
                {
                    long resumed = SumDone(state);
                    Log("读取断点：mode=" + state.Mode + " done=" + resumed + "/" + state.Total + " segments=" + DescribeSegments(state));
                    UpdateUi(resumed, info.Size, 0, null, "发现未完成的下载，继续续传…");
                }

                ShowPhase("正在对 " + info.Urls.Length + " 个来源测速…", "正在比较各来源速度…");
                SourceProbe[] all = ProbeAll(info.Urls);
                List<SourceProbe> ordered = new List<SourceProbe>();
                foreach (SourceProbe pr in all)
                {
                    if (pr != null && pr.Error == null) ordered.Add(pr);
                }
                ordered.Sort(delegate(SourceProbe a, SourceProbe b) { return b.Speed.CompareTo(a.Speed); });
                StringBuilder errs = new StringBuilder();
                foreach (SourceProbe pr in all)
                {
                    if (pr == null) continue;
                    if (pr.Error != null)
                    {
                        Log("测速失败 " + pr.Url + " : " + pr.Error);
                        if (errs.Length > 0) errs.Append("；");
                        errs.Append(pr.DisplayName + ": " + pr.Error);
                    }
                }
                if (ordered.Count == 0) throw new Exception("所有下载源都连接失败（" + errs + "）");
                Log("测速排序：" + DescribeProbes(ordered));

                string lastError = "";
                foreach (SourceProbe p in ordered)
                {
                    if (cancelRequested) return;
                    try
                    {
                        EnsureStateForSource(info, p, ref state);
                        long startDone = SumDone(state);
                        string modeText = state.Mode == "seg" ? (SegmentsWanted + " 连接分段") : (p.SupportsRange ? "单连接续传" : "单连接（服务器不支持 Range）");
                        Log("开始下载：来源=" + p.DisplayName + " url=" + p.Url + " 模式=" + modeText + " 起始已完成=" + startDone + " 测速=" + FormatSpeed(p.Speed));
                        ShowPhase("正在从 " + p.DisplayName + " 下载…" + (startDone > 0 ? "（从断点续传）" : ""), p.DisplayName);
                        AttemptFromSource(info, p, ref state);
                        if (cancelRequested) return;
                        long doneNow = state != null ? SumDone(state) : 0;
                        if (doneNow != info.Size)
                            throw new Exception("下载大小不符：已得 " + doneNow + " 字节，期望 " + info.Size + " 字节");
                        ShowPhase("下载完成，正在校验 SHA-256…", p.DisplayName + " · 校验通过前不会启动安装程序");
                        Log("阶段下载完成，开始 SHA-256 校验：来源=" + p.DisplayName + " 文件=" + partPath);
                        string actual = HashFile(partPath);
                        if (!string.Equals(actual, info.Sha256, StringComparison.OrdinalIgnoreCase))
                        {
                            string badPath = partPath + ".bad";
                            try { if (File.Exists(badPath)) File.Delete(badPath); File.Move(partPath, badPath); } catch { }
                            try { if (File.Exists(statePath)) File.Delete(statePath); } catch { }
                            state = null;
                            Log("SHA-256 校验失败：来源=" + p.DisplayName + " 期望=" + info.Sha256 + " 实际=" + actual + "；已拦截并隔离为 " + badPath + "，绝不启动未校验的包");
                            throw new ChecksumException("SHA-256 校验失败（" + p.DisplayName + "）：期望 " + info.Sha256 + "，实际 " + actual);
                        }
                        Log("SHA-256 校验通过：来源=" + p.DisplayName + " sha256=" + actual);
                        if (File.Exists(exePath)) File.Delete(exePath);
                        File.Move(partPath, exePath);
                        try { if (File.Exists(statePath)) File.Delete(statePath); } catch { }
                        try { if (File.Exists(partPath + ".bad")) File.Delete(partPath + ".bad"); } catch { }
                        Log("已重命名为安装包：" + exePath + " size=" + new FileInfo(exePath).Length);
                        UpdateUi(info.Size, info.Size, 0, p.DisplayName, "SHA-256 校验通过，正在启动安装程序…");
                        LaunchInstaller(exePath);
                        return;
                    }
                    catch (OperationCanceledException)
                    {
                        Log("下载已取消，断点保留：" + (state != null ? SumDone(state).ToString() : "无"));
                        return;
                    }
                    catch (Exception ex)
                    {
                        lastError = ex.Message;
                        Log("来源失败：" + p.DisplayName + " : " + ex.Message);
                        if (cancelRequested) return;
                        if (state != null) SaveState(state);
                        ShowPhase("来源 " + p.DisplayName + " 失败，正在换下一个来源…", p.DisplayName + " · " + ex.Message);
                    }
                    finally
                    {
                        currentCtx = null;
                    }
                }
                throw new Exception("所有下载源均失败。最后一个错误：" + lastError);
            }
            catch (Exception ex)
            {
                if (!cancelRequested)
                {
                    Log("下载失败：" + ex.Message);
                    ShowError(ex.Message);
                }
            }
            finally
            {
                busy = false;
                if (closingPending)
                {
                    Post(delegate { if (!IsDisposed) Close(); });
                }
            }
        }

        private void LaunchInstaller(string path)
        {
            // 启动前再校验一次，任何未通过 SHA-256 的文件都不会走到这里。
            string again = HashFile(path);
            Log("启动前复核 SHA-256：" + again);
            if (!string.Equals(again, currentExpectedSha, StringComparison.OrdinalIgnoreCase))
            {
                Log("启动前复核失败，拒绝启动：" + path);
                throw new ChecksumException("启动前复核 SHA-256 失败，已拒绝启动未校验的安装包。");
            }
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = path;
            psi.WorkingDirectory = Path.GetDirectoryName(path);
            psi.UseShellExecute = true;
            Process proc = Process.Start(psi);
            Log("已启动安装程序（正常界面，未静默）：path=" + path + " pid=" + (proc != null ? proc.Id.ToString() : "?"));
            ShowPhase("SHA-256 校验通过，已启动安装程序。", "安装包已通过校验：" + Path.GetFileName(path));
            Post(delegate
            {
                detailLabel.ForeColor = Color.FromArgb(150, 136, 116);
                detailLabel.Text = "安装程序已启动（正常安装界面）。按向导完成安装后关闭本窗口即可。";
                retryButton.Visible = false;
            });
        }

        private string currentExpectedSha;

        private VersionInfo FetchVersionInfo()
        {
            VersionInfo fallback = BuiltinInfo();
            try
            {
                string url = versionUrl;
                url += (url.IndexOf('?') >= 0 ? "&" : "?") + "_=" + DateTime.UtcNow.Ticks;
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "GET";
                req.Timeout = 8000;
                req.ReadWriteTimeout = 8000;
                req.UserAgent = UserAgent;
                req.AllowAutoRedirect = true;
                req.CachePolicy = new HttpRequestCachePolicy(HttpRequestCacheLevel.NoCacheNoStore);
                string json;
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    json = sr.ReadToEnd();
                }
                VersionInfo remote = ParseVersionJson(json);
                if (remote == null) throw new Exception("version.json 字段不完整或格式不正确");
                Log("version.json 获取成功：version=" + remote.Version + " size=" + remote.Size + " urls=" + remote.Urls.Length);
                currentExpectedSha = remote.Sha256;
                return remote;
            }
            catch (Exception ex)
            {
                Log("version.json 获取失败，使用内置版本信息兜底：" + ex.Message);
                currentExpectedSha = fallback.Sha256;
                Post(delegate { versionLabel.Text = "离线兜底 v" + fallback.Version + " · " + FormatMb(fallback.Size); });
                return fallback;
            }
        }

        private static VersionInfo BuiltinInfo()
        {
            VersionInfo v = new VersionInfo();
            v.Version = BuildInfo.Version;
            v.Size = BuildInfo.Size;
            v.Sha256 = BuildInfo.Sha256;
            v.Urls = (string[])BuildInfo.Urls.Clone();
            return v;
        }

        private static VersionInfo ParseVersionJson(string json)
        {
            string version = JsonString(json, "version");
            if (version == null || !Regex.IsMatch(version, "^[0-9A-Za-z._-]{1,32}$")) return null;
            Match sm = Regex.Match(json, "\"size\"\\s*:\\s*([0-9]+)");
            if (!sm.Success) return null;
            long size;
            if (!long.TryParse(sm.Groups[1].Value, out size) || size <= 0) return null;
            string sha = JsonString(json, "sha256");
            if (sha == null || !Regex.IsMatch(sha, "^[0-9a-fA-F]{64}$")) return null;
            Match um = Regex.Match(json, "\"urls\"\\s*:\\s*\\[(.*?)\\]", RegexOptions.Singleline);
            if (!um.Success) return null;
            List<string> urls = new List<string>();
            foreach (Match m in Regex.Matches(um.Groups[1].Value, "\"([^\"]+)\""))
            {
                Uri u;
                if (Uri.TryCreate(m.Groups[1].Value, UriKind.Absolute, out u) && (u.Scheme == "https" || u.Scheme == "http"))
                {
                    if (!urls.Contains(m.Groups[1].Value)) urls.Add(m.Groups[1].Value);
                }
            }
            if (urls.Count == 0) return null;
            VersionInfo v = new VersionInfo();
            v.Version = version;
            v.Size = size;
            v.Sha256 = sha.ToLowerInvariant();
            v.Urls = urls.ToArray();
            return v;
        }

        private static string JsonString(string json, string key)
        {
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*\"([^\"]*)\"");
            return m.Success ? m.Groups[1].Value : null;
        }

        private static string FriendlyName(string url)
        {
            try
            {
                Uri u = new Uri(url);
                string host = u.Host.ToLowerInvariant();
                if (host.IndexOf("github") >= 0 || host.IndexOf("githubusercontent") >= 0) return "GitHub Release";
                if (host.IndexOf("surge.sh") >= 0) return "官网 Surge";
                return u.Host;
            }
            catch { return "来源"; }
        }

        private SourceProbe[] ProbeAll(string[] urls)
        {
            SourceProbe[] results = new SourceProbe[urls.Length];
            Thread[] threads = new Thread[urls.Length];
            for (int i = 0; i < urls.Length; i++)
            {
                int idx = i;
                threads[i] = new Thread(delegate()
                {
                    results[idx] = ProbeOne(urls[idx]);
                    if (!cancelRequested) Log("测速 " + results[idx].DisplayName + "：" + (results[idx].Error != null ? "失败 " + results[idx].Error : FormatSpeed(results[idx].Speed) + "，Range=" + results[idx].SupportsRange + "，total=" + results[idx].Total));
                });
                threads[i].IsBackground = true;
                threads[i].Start();
            }
            foreach (Thread t in threads) t.Join();
            return results;
        }

        private static HttpWebRequest CreateRequest(string url, string range, int timeoutMs)
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "GET";
            req.UserAgent = UserAgent;
            req.AllowAutoRedirect = true;
            req.Timeout = timeoutMs;
            req.ReadWriteTimeout = timeoutMs;
            req.KeepAlive = true;
            req.AutomaticDecompression = DecompressionMethods.None;
            req.CachePolicy = new HttpRequestCachePolicy(HttpRequestCacheLevel.NoCacheNoStore);
            try { req.ServicePoint.Expect100Continue = false; } catch { }
            if (range != null)
            {
                // HttpWebRequest 禁止直接写 Range 标头，必须走 AddRange；否则测速阶段就会抛异常。
                Match rm = Regex.Match(range, @"^bytes=(\d+)-(\d+)$");
                if (!rm.Success) throw new ArgumentException("不支持的 Range 格式：" + range);
                req.AddRange(long.Parse(rm.Groups[1].Value), long.Parse(rm.Groups[2].Value));
            }
            return req;
        }

        private static long ParseTotalFromContentRange(string cr)
        {
            if (cr == null) return 0;
            Match m = Regex.Match(cr, "^\\s*bytes\\s+\\d+-\\d+/(\\d+)");
            if (!m.Success) return 0;
            long total;
            return long.TryParse(m.Groups[1].Value, out total) ? total : 0;
        }

        private SourceProbe ProbeOne(string url)
        {
            SourceProbe p = new SourceProbe();
            p.Url = url;
            p.DisplayName = FriendlyName(url);
            Stopwatch sw = Stopwatch.StartNew();
            try
            {
                HttpWebRequest req = CreateRequest(url, "bytes=0-" + (ProbeBytes - 1), ProbeTimeoutMs);
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    int code = (int)resp.StatusCode;
                    string cr = resp.Headers["Content-Range"];
                    if (code == 206) { p.Total = ParseTotalFromContentRange(cr); p.SupportsRange = true; }
                    else if (code == 200) { p.Total = resp.ContentLength; p.SupportsRange = false; }
                    else throw new Exception("HTTP " + code);
                    byte[] buf = new byte[16384];
                    long got = 0;
                    using (Stream s = resp.GetResponseStream())
                    {
                        while (got < ProbeBytes)
                        {
                            int n = s.Read(buf, 0, (int)Math.Min(buf.Length, ProbeBytes - got));
                            if (n <= 0) break;
                            got += n;
                        }
                    }
                    sw.Stop();
                    if (got <= 0) throw new Exception("没有收到测速数据");
                    p.Speed = got / Math.Max(0.001, sw.Elapsed.TotalSeconds);
                    p.Error = null;
                }
            }
            catch (Exception ex)
            {
                sw.Stop();
                p.Error = ex.Message;
                p.Speed = 0;
            }
            return p;
        }

        private static string DescribeProbes(List<SourceProbe> list)
        {
            StringBuilder sb = new StringBuilder();
            foreach (SourceProbe p in list)
            {
                if (sb.Length > 0) sb.Append("；");
                sb.Append(p.DisplayName + "=" + FormatSpeed(p.Speed) + (p.SupportsRange ? " [Range]" : " [单连接]"));
            }
            return sb.ToString();
        }

        private static string DescribeSegments(DownloadState st)
        {
            StringBuilder sb = new StringBuilder();
            foreach (SegmentState s in st.Segments) sb.Append(s.Done + "/" + s.Length + " ");
            return sb.ToString().Trim();
        }

        private DownloadState LoadState(VersionInfo info)
        {
            try
            {
                if (!File.Exists(partPath) || !File.Exists(statePath)) return null;
                string txt = File.ReadAllText(statePath, Encoding.UTF8);
                if (JsonString(txt, "version") != info.Version) return null;
                string sha = JsonString(txt, "sha256");
                if (sha == null || !string.Equals(sha, info.Sha256, StringComparison.OrdinalIgnoreCase)) return null;
                Match tm = Regex.Match(txt, "\"total\"\\s*:\\s*([0-9]+)");
                string mode = JsonString(txt, "mode");
                if (!tm.Success || (mode != "seg" && mode != "single")) return null;
                long total;
                if (!long.TryParse(tm.Groups[1].Value, out total) || total != info.Size) return null;
                DownloadState st = new DownloadState();
                st.Version = info.Version;
                st.Sha256 = info.Sha256;
                st.Total = total;
                st.Mode = mode;
                foreach (Match m in Regex.Matches(txt, "\\{[^{}]*\"start\"\\s*:\\s*([0-9]+)\\s*,\\s*\"end\"\\s*:\\s*([0-9]+)\\s*,\\s*\"done\"\\s*:\\s*([0-9]+)[^{}]*\\}"))
                {
                    SegmentState s = new SegmentState();
                    s.Start = long.Parse(m.Groups[1].Value);
                    s.End = long.Parse(m.Groups[2].Value);
                    s.Done = long.Parse(m.Groups[3].Value);
                    st.Segments.Add(s);
                }
                if (st.Segments.Count == 0) return null;
                if (mode == "single" && st.Segments.Count != 1) return null;
                if (mode == "seg" && (st.Segments.Count < 2 || st.Segments.Count > 8)) return null;
                long expectStart = 0;
                foreach (SegmentState s in st.Segments)
                {
                    if (s.Start != expectStart || s.End < s.Start || s.End >= total) return null;
                    if (s.Done < 0 || s.Done > s.Length) return null;
                    expectStart = s.End + 1;
                }
                if (expectStart != total) return null;
                return st;
            }
            catch (Exception ex)
            {
                Log("断点记录读取失败，将从头下载：" + ex.Message);
                return null;
            }
        }

        private void EnsureStateForSource(VersionInfo info, SourceProbe p, ref DownloadState st)
        {
            if (st != null)
            {
                if (!p.SupportsRange && SumDone(st) > 0)
                {
                    Log("来源 " + p.DisplayName + " 不支持 Range，无法续传，重置从头下载");
                    st = null;
                }
                else if (st.Mode == "single" && !p.SupportsRange && SumDone(st) == 0)
                {
                    // already zero, usable
                }
            }
            if (st == null)
            {
                try { if (File.Exists(statePath)) File.Delete(statePath); } catch { }
                try { if (File.Exists(partPath)) File.Delete(partPath); } catch { }
                st = new DownloadState();
                st.Version = info.Version;
                st.Sha256 = info.Sha256;
                st.Total = info.Size;
                if (p.SupportsRange && info.Size >= SegmentThreshold)
                {
                    st.Mode = "seg";
                    long chunk = info.Size / SegmentsWanted;
                    for (int i = 0; i < SegmentsWanted; i++)
                    {
                        SegmentState s = new SegmentState();
                        s.Start = chunk * i;
                        s.End = (i == SegmentsWanted - 1) ? info.Size - 1 : chunk * (i + 1) - 1;
                        s.Done = 0;
                        st.Segments.Add(s);
                    }
                }
                else
                {
                    st.Mode = "single";
                    SegmentState s = new SegmentState();
                    s.Start = 0;
                    s.End = info.Size - 1;
                    s.Done = 0;
                    st.Segments.Add(s);
                }
                SaveState(st);
                Log("新建下载状态：mode=" + st.Mode + " total=" + st.Total + " segments=" + st.Segments.Count);
            }
        }

        private long SumDone(DownloadState st)
        {
            long sum = 0;
            lock (st)
            {
                foreach (SegmentState s in st.Segments) sum += s.Done;
            }
            return sum;
        }

        private void SaveState(DownloadState st)
        {
            if (st == null) return;
            try
            {
                StringBuilder sb = new StringBuilder();
                lock (st)
                {
                    sb.Append("{\n  \"version\": \"").Append(st.Version).Append("\",\n");
                    sb.Append("  \"sha256\": \"").Append(st.Sha256).Append("\",\n");
                    sb.Append("  \"total\": ").Append(st.Total).Append(",\n");
                    sb.Append("  \"mode\": \"").Append(st.Mode).Append("\",\n");
                    sb.Append("  \"segments\": [\n");
                    for (int i = 0; i < st.Segments.Count; i++)
                    {
                        SegmentState s = st.Segments[i];
                        sb.Append("    {\"start\": ").Append(s.Start).Append(", \"end\": ").Append(s.End).Append(", \"done\": ").Append(s.Done).Append("}");
                        if (i < st.Segments.Count - 1) sb.Append(",");
                        sb.Append("\n");
                    }
                    sb.Append("  ]\n}\n");
                }
                string tmp = statePath + ".tmp";
                File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
                File.Copy(tmp, statePath, true);
                try { File.Delete(tmp); } catch { }
            }
            catch (Exception ex)
            {
                Log("保存断点记录失败：" + ex.Message);
            }
        }

        private void AttemptFromSource(VersionInfo info, SourceProbe p, ref DownloadState st)
        {
            DownloadState state = st;
            if (state.Mode == "seg")
            {
                using (FileStream prep = new FileStream(partPath, FileMode.OpenOrCreate, FileAccess.Write, FileShare.ReadWrite))
                {
                    if (prep.Length != state.Total) prep.SetLength(state.Total);
                }
            }
            else
            {
                using (FileStream prep = new FileStream(partPath, FileMode.OpenOrCreate, FileAccess.Write, FileShare.ReadWrite))
                {
                    if (prep.Length > state.Total) prep.SetLength(state.Total);
                }
            }
            AttemptContext ctx = new AttemptContext();
            currentCtx = ctx;
            List<Thread> threads = new List<Thread>();
            if (state.Mode == "seg")
            {
                for (int i = 0; i < state.Segments.Count; i++)
                {
                    SegmentState seg = state.Segments[i];
                    if (seg.Done >= seg.Length) continue;
                    Thread t = new Thread(delegate() { SegmentWorker(p, state, seg, ctx); });
                    t.IsBackground = true;
                    t.Name = "seg-" + i;
                    threads.Add(t);
                }
            }
            else
            {
                SegmentState seg = state.Segments[0];
                Thread t = new Thread(delegate() { SingleWorker(p, state, seg, ctx); });
                t.IsBackground = true;
                t.Name = "single";
                threads.Add(t);
            }
            foreach (Thread t in threads) t.Start();

            long prev = SumDone(state);
            DateTime prevT = DateTime.UtcNow;
            double speed = 0;
            long lastSave = 0;
            UpdateUi(prev, state.Total, 0, p.DisplayName, "正在从 " + p.DisplayName + " 下载…");
            while (true)
            {
                bool alive = false;
                foreach (Thread t in threads) { if (t.IsAlive) { alive = true; break; } }
                if (!alive) break;
                if (cancelRequested) { ctx.Cancelled = true; ctx.AbortAll(); }
                Thread.Sleep(180);
                long cur = SumDone(state);
                DateTime now = DateTime.UtcNow;
                double dt = (now - prevT).TotalSeconds;
                if (dt > 0)
                {
                    double inst = (cur - prev) / dt;
                    if (inst < 0) inst = 0;
                    speed = speed <= 0 ? inst : speed * 0.55 + inst * 0.45;
                    prev = cur;
                    prevT = now;
                }
                UpdateUi(cur, state.Total, speed, p.DisplayName, "正在从 " + p.DisplayName + " 下载…");
                long nowTicks = Environment.TickCount;
                if ((nowTicks - lastSave) >= 250 || nowTicks < lastSave)
                {
                    SaveState(state);
                    lastSave = nowTicks;
                }
                if (ctx.Failed) break;
            }
            if (cancelRequested) ctx.Cancelled = true;
            if (ctx.Failed || ctx.Cancelled) ctx.AbortAll();
            foreach (Thread t in threads) t.Join(5000);
            SaveState(state);
            if (cancelRequested || ctx.Cancelled) throw new OperationCanceledException();
            if (ctx.Failed) throw new Exception(ctx.Failure ?? "下载连接中断");
            long finalDone = SumDone(state);
            if (finalDone != state.Total) throw new Exception("连接中断：已下载 " + finalDone + "/" + state.Total + " 字节");
        }

        private void RegisterAndWait(AttemptContext ctx, HttpWebRequest req)
        {
            ctx.Register(req);
        }

        private void SegmentWorker(SourceProbe p, DownloadState st, SegmentState seg, AttemptContext ctx)
        {
            byte[] buffer = new byte[65536];
            HttpWebRequest req = null;
            try
            {
                using (FileStream fs = new FileStream(partPath, FileMode.Open, FileAccess.Write, FileShare.ReadWrite))
                {
                    while (!ctx.Failed && !ctx.Cancelled && !cancelRequested)
                    {
                        long done;
                        lock (st) done = seg.Done;
                        if (done >= seg.Length) return;
                        long pos = seg.Start + done;
                        long before = pos;
                        req = CreateRequest(p.Url, "bytes=" + pos + "-" + seg.End, DownloadTimeoutMs);
                        RegisterAndWait(ctx, req);
                        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                        {
                            int code = (int)resp.StatusCode;
                            if (code != 206) throw new Exception("服务器未返回分段内容（HTTP " + code + "）");
                            string cr = resp.Headers["Content-Range"];
                            if (cr == null || !cr.StartsWith("bytes " + pos + "-")) throw new Exception("分段响应区间不匹配：" + cr);
                            using (Stream s = resp.GetResponseStream())
                            {
                                fs.Seek(pos, SeekOrigin.Begin);
                                while (pos <= seg.End && !ctx.Failed && !ctx.Cancelled && !cancelRequested)
                                {
                                    int want = (int)Math.Min(buffer.Length, seg.End - pos + 1);
                                    int n = s.Read(buffer, 0, want);
                                    if (n <= 0) break;
                                    fs.Write(buffer, 0, n);
                                    fs.Flush(false);
                                    pos += n;
                                    lock (st) seg.Done += n;
                                }
                            }
                        }
                        ctx.Unregister(req);
                        req = null;
                        if (pos <= seg.End && pos == before) throw new Exception("连接提前结束且没有收到数据");
                    }
                }
            }
            catch (Exception ex)
            {
                if (req != null) ctx.Unregister(req);
                if (!cancelRequested && !ctx.Cancelled) ctx.Fail(ex);
            }
        }

        private void SingleWorker(SourceProbe p, DownloadState st, SegmentState seg, AttemptContext ctx)
        {
            byte[] buffer = new byte[65536];
            HttpWebRequest req = null;
            try
            {
                using (FileStream fs = new FileStream(partPath, FileMode.OpenOrCreate, FileAccess.Write, FileShare.ReadWrite))
                {
                    if (!p.SupportsRange)
                    {
                        lock (st)
                        {
                            if (seg.Done > 0) { Log("服务器不支持 Range，单连接从头下载"); seg.Done = 0; }
                        }
                        fs.SetLength(0);
                    }
                    while (!ctx.Failed && !ctx.Cancelled && !cancelRequested)
                    {
                        long done;
                        lock (st) done = seg.Done;
                        long pos = seg.Start + done;
                        if (pos >= st.Total) return;
                        long before = pos;
                        string range = pos > 0 ? "bytes=" + pos + "-" + seg.End : null;
                        req = CreateRequest(p.Url, range, DownloadTimeoutMs);
                        RegisterAndWait(ctx, req);
                        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                        {
                            int code = (int)resp.StatusCode;
                            if (pos > 0 && code == 200)
                            {
                                Log("服务器忽略 Range（HTTP 200），单连接从头下载");
                                lock (st) seg.Done = 0;
                                fs.SetLength(0);
                                fs.Seek(0, SeekOrigin.Begin);
                                pos = 0;
                            }
                            else if (pos > 0)
                            {
                                if (code != 206) throw new Exception("续传请求未返回 206（HTTP " + code + "）");
                                string cr = resp.Headers["Content-Range"];
                                if (cr == null || !cr.StartsWith("bytes " + pos + "-")) throw new Exception("续传响应区间不匹配：" + cr);
                            }
                            using (Stream s = resp.GetResponseStream())
                            {
                                fs.Seek(pos, SeekOrigin.Begin);
                                while (pos < st.Total && !ctx.Failed && !ctx.Cancelled && !cancelRequested)
                                {
                                    int want = (int)Math.Min(buffer.Length, st.Total - pos);
                                    int n = s.Read(buffer, 0, want);
                                    if (n <= 0) break;
                                    fs.Write(buffer, 0, n);
                                    fs.Flush(false);
                                    pos += n;
                                    lock (st) seg.Done += n;
                                }
                            }
                        }
                        ctx.Unregister(req);
                        req = null;
                        if (pos < st.Total && pos == before) throw new Exception("连接提前结束且没有收到数据");
                    }
                }
            }
            catch (Exception ex)
            {
                if (req != null) ctx.Unregister(req);
                if (!cancelRequested && !ctx.Cancelled) ctx.Fail(ex);
            }
        }

        private static string HashFile(string path)
        {
            using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (SHA256 sha = SHA256.Create())
            {
                byte[] h = sha.ComputeHash(fs);
                StringBuilder sb = new StringBuilder(h.Length * 2);
                foreach (byte b in h) sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }
    }

    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string versionUrl = null;
            string downloadDir = null;
            foreach (string a in args)
            {
                if (a.StartsWith("--version-url=", StringComparison.OrdinalIgnoreCase)) versionUrl = a.Substring("--version-url=".Length);
                else if (a.StartsWith("--download-dir=", StringComparison.OrdinalIgnoreCase)) downloadDir = a.Substring("--download-dir=".Length);
            }
            Application.Run(new MainForm(versionUrl, downloadDir));
        }
    }
}
