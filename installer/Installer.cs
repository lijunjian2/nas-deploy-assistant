using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace NASSetup
{
    internal delegate void ProgressHandler(int pct, string text);

    internal static class Config
    {
        public const string AppName = "NAS部署助手";
        public const string AppExe = "NAS部署助手.exe";
        public const string PayloadRes = "NASDeployPayload";
        public const string IconRes = "NASIcon";
        public const string IconFile = "NAS部署助手.ico";
        public const string UninstExe = "uninstall.exe";
        public const string UninstKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\NAS部署助手";
        public const string AppVersion = "1.0.0";
        public const string Publisher = "NAS部署助手";
    }

    internal static class Paths
    {
        public static string DefaultDir
        {
            get
            {
                string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
                if (string.IsNullOrEmpty(pf)) pf = @"C:\Program Files";
                return Path.Combine(pf, Config.AppName);
            }
        }

        public static string CommonDesktopLink
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory), Config.AppName + ".lnk"); }
        }

        public static string UserDesktopLink
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Config.AppName + ".lnk"); }
        }

        public static string StartMenuFolder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), Config.AppName); }
        }

        public static string StartMenuLink
        {
            get { return Path.Combine(StartMenuFolder, Config.AppName + ".lnk"); }
        }

        public static string UserStartMenuFolder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Config.AppName); }
        }

        public static string UserStartMenuLink
        {
            get { return Path.Combine(UserStartMenuFolder, Config.AppName + ".lnk"); }
        }

        public static string AppExeIn(string dir) { return Path.Combine(dir, Config.AppExe); }
        public static string UninstExeIn(string dir) { return Path.Combine(dir, Config.UninstExe); }
    }

    internal static class Permissions
    {
        public static bool IsElevated()
        {
            try
            {
                using (WindowsIdentity id = WindowsIdentity.GetCurrent())
                {
                    WindowsPrincipal p = new WindowsPrincipal(id);
                    return p.IsInRole(WindowsBuiltInRole.Administrator);
                }
            }
            catch { return false; }
        }

        public static bool CanWrite(string dir)
        {
            try
            {
                if (!Directory.Exists(dir)) Directory.CreateDirectory(dir);
                string probe = Path.Combine(dir, ".wtest_" + Guid.NewGuid().ToString("N").Substring(0, 8) + ".tmp");
                using (FileStream fs = new FileStream(probe, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    fs.WriteByte(0);
                }
                File.Delete(probe);
                return true;
            }
            catch { return false; }
        }
    }

    internal static class ShellRefresh
    {
        private const int SHCNE_ASSOCCHANGED = 0x08000000;
        private const uint SHCNF_IDLIST = 0x0000;
        private const uint SHCNF_FLUSHNOWAIT = 0x2000;

        [DllImport("shell32.dll", CharSet = CharSet.Auto)]
        private static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);

        /// 通知资源管理器刷新桌面 / 开始菜单，否则新建的 .lnk 要等系统自己刷新才会出现。
        public static void Apply()
        {
            try
            {
                SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSHNOWAIT, IntPtr.Zero, IntPtr.Zero);
            }
            catch { }
        }
    }

    internal static class ShortcutUtil
    {
        [DllImport("ole32.dll")]
        private static extern int CoInitializeEx(IntPtr pvReserved, uint dwCoInit);

        [DllImport("ole32.dll")]
        private static extern void CoUninitialize();

        public static bool Create(string linkPath, string targetPath, string workingDir, string iconPath, string description)
        {
            object shell = null;
            object lnk = null;
            bool coReady = false;
            try
            {
                int hr = CoInitializeEx(IntPtr.Zero, 2);
                coReady = hr >= 0;

                Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                if (shellType == null) return false;
                shell = Activator.CreateInstance(shellType);
                lnk = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { linkPath });
                Type t = lnk.GetType();
                t.InvokeMember("TargetPath", BindingFlags.SetProperty, null, lnk, new object[] { targetPath });
                t.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, lnk, new object[] { workingDir });
                t.InvokeMember("Description", BindingFlags.SetProperty, null, lnk, new object[] { description });
                if (!string.IsNullOrEmpty(iconPath)) t.InvokeMember("IconLocation", BindingFlags.SetProperty, null, lnk, new object[] { iconPath });
                t.InvokeMember("Save", BindingFlags.InvokeMethod, null, lnk, null);
                return File.Exists(linkPath);
            }
            catch { return false; }
            finally
            {
                if (lnk != null) { try { Marshal.ReleaseComObject(lnk); } catch { } }
                if (shell != null) { try { Marshal.ReleaseComObject(shell); } catch { } }
                if (coReady) { try { CoUninitialize(); } catch { } }
            }
        }

        public static void Delete(string linkPath)
        {
            try
            {
                if (File.Exists(linkPath))
                {
                    File.SetAttributes(linkPath, FileAttributes.Normal);
                    File.Delete(linkPath);
                }
            }
            catch { }
        }
    }

    internal static class Installer
    {
        public static long PayloadLength()
        {
            try
            {
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(Config.PayloadRes))
                {
                    if (s != null) return s.Length;
                }
            }
            catch { }
            return 0;
        }

        public static string NormalizeDir(string dir)
        {
            if (dir == null) dir = "";
            dir = dir.Trim();
            while (dir.Length > 3 && (dir.EndsWith("\\") || dir.EndsWith("/"))) dir = dir.Substring(0, dir.Length - 1);
            return dir;
        }

        public static string ReadInstalledDir()
        {
            try
            {
                using (RegistryKey b = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey k = b.OpenSubKey(Config.UninstKey))
                {
                    if (k != null)
                    {
                        string v = k.GetValue("InstallLocation") as string;
                        if (!string.IsNullOrEmpty(v)) return v;
                    }
                }
            }
            catch { }
            try
            {
                using (RegistryKey b = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, RegistryView.Default))
                using (RegistryKey k = b.OpenSubKey(Config.UninstKey))
                {
                    if (k != null)
                    {
                        string v = k.GetValue("InstallLocation") as string;
                        if (!string.IsNullOrEmpty(v)) return v;
                    }
                }
            }
            catch { }
            return null;
        }

        public static string SuggestDir()
        {
            string d = ReadInstalledDir();
            if (!string.IsNullOrEmpty(d) && Directory.Exists(d)) return d;
            return Paths.DefaultDir;
        }

        public static void KillApp()
        {
            try
            {
                string name = Path.GetFileNameWithoutExtension(Config.AppExe);
                foreach (Process p in Process.GetProcessesByName(name))
                {
                    try { p.Kill(); p.WaitForExit(3000); } catch { }
                }
            }
            catch { }
        }

        public static void Install(string dir, bool desktopShortcut, bool startMenuShortcut, ProgressHandler cb)
        {
            dir = NormalizeDir(dir);
            if (dir.Length == 0) throw new Exception("安装路径不能为空。");
            if (dir.Length <= 3) throw new Exception("不能直接安装到磁盘根目录，请选择一个文件夹，例如 D:\\NAS部署助手。");
            if (dir.IndexOfAny(Path.GetInvalidPathChars()) >= 0) throw new Exception("安装路径包含非法字符。");

            cb(1, "正在准备安装...");
            KillApp();
            Directory.CreateDirectory(dir);

            cb(3, "正在释放主程序文件...");
            string target = Paths.AppExeIn(dir);
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream src = asm.GetManifestResourceStream(Config.PayloadRes))
            {
                if (src == null) throw new Exception("安装包内部数据缺失（未找到内置程序文件），请重新获取安装包。");
                long total = src.Length;
                long done = 0;
                int lastPct = -1;
                byte[] buf = new byte[262144];
                using (FileStream fs = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    int n;
                    while ((n = src.Read(buf, 0, buf.Length)) > 0)
                    {
                        fs.Write(buf, 0, n);
                        done += n;
                        long safeTotal = total < 1 ? 1 : total;
                        int pct = 5 + (int)(done * 70L / safeTotal);
                        if (pct != lastPct)
                        {
                            lastPct = pct;
                            cb(pct, "正在释放主程序文件... " + (int)(done * 100L / safeTotal) + "%");
                        }
                    }
                }
            }

            cb(78, "正在创建卸载程序...");
            string self = Application.ExecutablePath;
            string uninst = Paths.UninstExeIn(dir);
            if (!string.Equals(self, uninst, StringComparison.OrdinalIgnoreCase))
            {
                try { File.Copy(self, uninst, true); } catch { }
            }

            cb(86, "正在创建快捷方式...");
            string icon = ReleaseIcon(dir) + ",0";
            if (desktopShortcut)
            {
                if (!TryCreateAt(Paths.CommonDesktopLink, target, dir, icon))
                    TryCreateAt(Paths.UserDesktopLink, target, dir, icon);
            }
            else
            {
                ShortcutUtil.Delete(Paths.CommonDesktopLink);
                ShortcutUtil.Delete(Paths.UserDesktopLink);
            }

            if (startMenuShortcut)
            {
                if (!TryCreateAt(Paths.StartMenuLink, target, dir, icon))
                    TryCreateAt(Paths.UserStartMenuLink, target, dir, icon);
            }
            else
            {
                ShortcutUtil.Delete(Paths.StartMenuLink);
                ShortcutUtil.Delete(Paths.UserStartMenuLink);
                TryRemoveEmptyFolder(Paths.StartMenuFolder);
                TryRemoveEmptyFolder(Paths.UserStartMenuFolder);
            }

            ShellRefresh.Apply();

            cb(94, "正在写入卸载信息...");
            WriteUninstallRegistry(dir);
            cb(100, "安装完成。");
        }

        /// 把内置的 NAS 图标释放到安装目录，桌面 / 开始菜单快捷方式统一用它。
        private static string ReleaseIcon(string dir)
        {
            try
            {
                string path = Path.Combine(dir, Config.IconFile);
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(Config.IconRes))
                {
                    if (s != null)
                    {
                        using (FileStream fs = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            s.CopyTo(fs);
                        }
                        if (File.Exists(path)) return path;
                    }
                }
            }
            catch { }
            return Paths.AppExeIn(dir);
        }

        private static bool TryCreateAt(string linkPath, string target, string dir, string icon)
        {
            try
            {
                string folder = Path.GetDirectoryName(linkPath);
                if (!string.IsNullOrEmpty(folder)) Directory.CreateDirectory(folder);
            }
            catch { }
            return ShortcutUtil.Create(linkPath, target, dir, icon, Config.AppName);
        }

        private static void TryRemoveEmptyFolder(string folder)
        {
            try
            {
                if (Directory.Exists(folder) && Directory.GetFileSystemEntries(folder).Length == 0)
                    Directory.Delete(folder);
            }
            catch { }
        }

        private static void FillUninstallValues(RegistryKey k, string dir, string exe, string un, long size)        {
            k.SetValue("DisplayName", Config.AppName, RegistryValueKind.String);
            k.SetValue("DisplayVersion", Config.AppVersion, RegistryValueKind.String);
            k.SetValue("Publisher", Config.Publisher, RegistryValueKind.String);
            k.SetValue("InstallLocation", dir, RegistryValueKind.String);
            k.SetValue("DisplayIcon", exe + ",0", RegistryValueKind.String);
            k.SetValue("UninstallString", "\"" + un + "\" /uninstall", RegistryValueKind.String);
            k.SetValue("QuietUninstallString", "\"" + un + "\" /uninstall /S", RegistryValueKind.String);
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            k.SetValue("EstimatedSize", (int)(size / 1024L), RegistryValueKind.DWord);
        }

        public static void WriteUninstallRegistry(string dir)
        {
            string exe = Paths.AppExeIn(dir);
            string un = Paths.UninstExeIn(dir);
            long size = PayloadLength();
            bool machineOk = false;
            try
            {
                using (RegistryKey baseKey = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (RegistryKey k = baseKey.CreateSubKey(Config.UninstKey))
                {
                    FillUninstallValues(k, dir, exe, un, size);
                }
                machineOk = true;
            }
            catch { machineOk = false; }

            if (!machineOk)
            {
                using (RegistryKey baseKey = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, RegistryView.Default))
                using (RegistryKey k = baseKey.CreateSubKey(Config.UninstKey))
                {
                    FillUninstallValues(k, dir, exe, un, size);
                }
            }
        }

        public static void Uninstall(string dir, ProgressHandler cb)
        {
            dir = NormalizeDir(dir);
            cb(5, "正在关闭正在运行的程序...");
            KillApp();

            cb(20, "正在删除快捷方式...");
            ShortcutUtil.Delete(Paths.CommonDesktopLink);
            ShortcutUtil.Delete(Paths.UserDesktopLink);
            ShortcutUtil.Delete(Paths.StartMenuLink);
            ShortcutUtil.Delete(Paths.UserStartMenuLink);
            TryRemoveEmptyFolder(Paths.StartMenuFolder);
            TryRemoveEmptyFolder(Paths.UserStartMenuFolder);
            ShellRefresh.Apply();

            cb(40, "正在清理卸载信息...");
            try
            {
                using (RegistryKey b = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                {
                    if (b.OpenSubKey(Config.UninstKey) != null) b.DeleteSubKeyTree(Config.UninstKey, false);
                }
            }
            catch { }
            try
            {
                using (RegistryKey b = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, RegistryView.Default))
                {
                    if (b.OpenSubKey(Config.UninstKey) != null) b.DeleteSubKeyTree(Config.UninstKey, false);
                }
            }
            catch { }

            cb(60, "正在删除安装文件...");
            string self = Application.ExecutablePath;
            try
            {
                if (Directory.Exists(dir))
                {
                    foreach (string f in Directory.GetFiles(dir))
                    {
                        if (string.Equals(f, self, StringComparison.OrdinalIgnoreCase)) continue;
                        try
                        {
                            File.SetAttributes(f, FileAttributes.Normal);
                            File.Delete(f);
                        }
                        catch { }
                    }
                    foreach (string sub in Directory.GetDirectories(dir))
                    {
                        try { Directory.Delete(sub, true); } catch { }
                    }
                }
            }
            catch { }

            cb(90, "正在完成卸载...");
            try
            {
                string clean = dir.TrimEnd('\\');
                ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", "/c timeout /t 2 /nobreak >nul & rd /s /q \"" + clean + "\"");
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                psi.UseShellExecute = false;
                Process.Start(psi);
            }
            catch { }
            cb(100, "卸载完成。");
        }

        public static void LaunchApp(string dir)
        {
            try
            {
                string exe = Paths.AppExeIn(dir);
                ProcessStartInfo psi = new ProcessStartInfo("explorer.exe", "\"" + exe + "\"");
                psi.UseShellExecute = false;
                Process.Start(psi);
            }
            catch
            {
                try
                {
                    string exe = Paths.AppExeIn(dir);
                    ProcessStartInfo psi = new ProcessStartInfo(exe);
                    psi.WorkingDirectory = dir;
                    psi.UseShellExecute = true;
                    Process.Start(psi);
                }
                catch { }
            }
        }
    }

    internal sealed class InstallForm : Form
    {
        private readonly string _initDir;
        private readonly bool _initDesk;
        private readonly bool _initStart;
        private readonly bool _initRun;
        private readonly bool _autoStart;

        private TextBox _path;
        private Button _browse, _install, _cancel;
        private CheckBox _desk, _start, _run;
        private ProgressBar _bar;
        private Label _status;
        private bool _busy, _done;
        private string _installedDir;

        public InstallForm(string initDir, bool desk, bool start, bool run, bool autoStart)
        {
            _initDir = initDir;
            _initDesk = desk;
            _initStart = start;
            _initRun = run;
            _autoStart = autoStart;

            AutoScaleMode = AutoScaleMode.None;
            Text = Config.AppName + " 安装程序";
            ClientSize = new Size(640, 432);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;
            Font = new Font("Microsoft YaHei UI", 9F);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            BuildUi();
        }

        private static string SizeText()
        {
            long len = Installer.PayloadLength();
            if (len <= 0) return "约 19 MB";
            double mb = len / 1024.0 / 1024.0;
            return mb.ToString("0.0") + " MB";
        }

        private void HeaderPaint(object sender, PaintEventArgs e)
        {
            Panel p = (Panel)sender;
            using (LinearGradientBrush b = new LinearGradientBrush(new Rectangle(0, 0, p.Width + 1, p.Height + 1),
                Color.FromArgb(22, 78, 190), Color.FromArgb(46, 132, 245), LinearGradientMode.Horizontal))
            {
                e.Graphics.FillRectangle(b, p.ClientRectangle);
            }
        }

        private void BuildUi()
        {
            Color brand = Color.FromArgb(26, 92, 216);

            Panel header = new Panel();
            header.SetBounds(0, 0, ClientSize.Width, 94);
            header.BackColor = brand;
            header.Paint += new PaintEventHandler(HeaderPaint);
            Controls.Add(header);

            Label title = new Label();
            title.Text = Config.AppName;
            title.ForeColor = Color.White;
            title.Font = new Font("Microsoft YaHei UI", 19F, FontStyle.Bold);
            title.AutoSize = true;
            title.BackColor = Color.Transparent;
            title.Location = new Point(26, 16);
            header.Controls.Add(title);

            Label sub = new Label();
            sub.Text = "一键安装 · 支持自定义安装位置";
            sub.ForeColor = Color.FromArgb(216, 230, 255);
            sub.Font = new Font("Microsoft YaHei UI", 9.5F);
            sub.AutoSize = true;
            sub.BackColor = Color.Transparent;
            sub.Location = new Point(28, 58);
            header.Controls.Add(sub);

            Label lblPath = new Label();
            lblPath.Text = "安装位置：";
            lblPath.SetBounds(26, 112, 120, 20);
            Controls.Add(lblPath);

            _path = new TextBox();
            _path.SetBounds(26, 134, 452, 25);
            _path.Text = string.IsNullOrEmpty(_initDir) ? Installer.SuggestDir() : _initDir;
            Controls.Add(_path);

            _browse = new Button();
            _browse.Text = "浏览...";
            _browse.SetBounds(486, 133, 106, 27);
            _browse.Click += new EventHandler(BrowseClick);
            Controls.Add(_browse);

            Label hint = new Label();
            hint.Text = "安装占用约 " + SizeText() + "，可安装到任意文件夹（例如 D:\\NAS部署助手），安装过程不需要联网。";
            hint.ForeColor = Color.Gray;
            hint.SetBounds(26, 168, 588, 20);
            Controls.Add(hint);

            Label line = new Label();
            line.BorderStyle = BorderStyle.Fixed3D;
            line.SetBounds(26, 196, 566, 2);
            Controls.Add(line);

            _desk = new CheckBox();
            _desk.Text = "创建桌面快捷方式";
            _desk.Checked = _initDesk;
            _desk.SetBounds(26, 210, 300, 22);
            Controls.Add(_desk);

            _start = new CheckBox();
            _start.Text = "创建开始菜单快捷方式，并写入“应用和功能”卸载列表";
            _start.Checked = _initStart;
            _start.SetBounds(26, 238, 500, 22);
            Controls.Add(_start);

            _run = new CheckBox();
            _run.Text = "安装完成后立即运行 " + Config.AppName;
            _run.Checked = _initRun;
            _run.SetBounds(26, 266, 400, 22);
            Controls.Add(_run);

            _status = new Label();
            _status.Text = "准备就绪，点击“安装”开始。";
            _status.ForeColor = Color.DimGray;
            _status.SetBounds(26, 304, 566, 20);
            Controls.Add(_status);

            _bar = new ProgressBar();
            _bar.SetBounds(26, 328, 566, 16);
            _bar.Maximum = 100;
            _bar.Value = 0;
            Controls.Add(_bar);

            _install = new Button();
            _install.Text = "安装";
            _install.SetBounds(410, 366, 90, 34);
            _install.FlatStyle = FlatStyle.Flat;
            _install.FlatAppearance.BorderSize = 0;
            _install.BackColor = brand;
            _install.ForeColor = Color.White;
            _install.Click += new EventHandler(InstallClick);
            Controls.Add(_install);

            _cancel = new Button();
            _cancel.Text = "取消";
            _cancel.SetBounds(506, 366, 86, 34);
            _cancel.Click += new EventHandler(delegate(object s, EventArgs e) { Close(); });
            Controls.Add(_cancel);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            if (_autoStart) BeginInvoke(new MethodInvoker(delegate { InstallClick(null, EventArgs.Empty); }));
        }

        private void BrowseClick(object sender, EventArgs e)
        {
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "选择 " + Config.AppName + " 的安装位置";
                dlg.ShowNewFolderButton = true;
                string cur = _path.Text.Trim();
                try
                {
                    if (Directory.Exists(cur)) dlg.SelectedPath = cur;
                    else
                    {
                        string parent = Path.GetDirectoryName(cur);
                        if (!string.IsNullOrEmpty(parent) && Directory.Exists(parent)) dlg.SelectedPath = parent;
                    }
                }
                catch { }

                if (dlg.ShowDialog(this) == DialogResult.OK)
                {
                    string sel = dlg.SelectedPath;
                    string leaf = "";
                    try { leaf = Path.GetFileName(sel.TrimEnd('\\')); } catch { }
                    if (string.Equals(leaf, Config.AppName, StringComparison.OrdinalIgnoreCase)) _path.Text = sel;
                    else _path.Text = Path.Combine(sel, Config.AppName);
                }
            }
        }

        private void InstallClick(object sender, EventArgs e)
        {
            if (_done)
            {
                if (_run.Checked && !string.IsNullOrEmpty(_installedDir)) Installer.LaunchApp(_installedDir);
                Close();
                return;
            }
            if (_busy) return;

            string dir = Installer.NormalizeDir(_path.Text);
            if (dir.Length == 0)
            {
                MessageBox.Show(this, "请先填写安装位置。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            try { dir = Path.GetFullPath(dir); }
            catch
            {
                MessageBox.Show(this, "安装路径无效，请重新选择。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            if (dir.Length <= 3)
            {
                MessageBox.Show(this, "请不要直接安装到磁盘根目录，请选择一个文件夹，例如 D:\\NAS部署助手。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            bool desk = _desk.Checked;
            bool start = _start.Checked;
            bool runAfter = _run.Checked;

            bool writable = Permissions.CanWrite(dir);
            if (!writable)
            {
                if (!Permissions.IsElevated())
                {
                    RelaunchElevated(dir, desk, start, runAfter);
                    return;
                }
                MessageBox.Show(this, "目标位置没有写入权限，请改选一个可写入的文件夹（例如 D:\\NAS部署助手）。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            if (Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length > 0)
            {
                if (MessageBox.Show(this, "该文件夹已存在且不为空：\r\n" + dir + "\r\n\r\n继续安装会覆盖同名文件，是否继续？", "确认",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
            }

            _busy = true;
            _installedDir = dir;
            _path.Text = dir;
            _path.Enabled = false;
            _browse.Enabled = false;
            _desk.Enabled = false;
            _start.Enabled = false;
            _run.Enabled = false;
            _cancel.Enabled = false;
            _install.Enabled = false;
            _install.Text = "安装中...";
            _bar.Value = 0;
            _status.Text = "正在安装...";

            Thread t = new Thread(new ThreadStart(delegate
            {
                try
                {
                    Installer.Install(dir, desk, start, new ProgressHandler(Report));
                    BeginInvoke(new MethodInvoker(Finish));
                }
                catch (Exception ex)
                {
                    BeginInvoke(new MethodInvoker(delegate { Fail(ex.Message); }));
                }
            }));
            t.IsBackground = true;
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
        }

        private void RelaunchElevated(string dir, bool desk, bool start, bool run)
        {
            try
            {
                _status.Text = "该位置需要管理员权限，正在以管理员身份重新启动安装程序...";
                Application.DoEvents();
                string args = "/DIR=\"" + dir + "\" /DESKTOP=" + (desk ? "1" : "0") + " /STARTMENU=" + (start ? "1" : "0")
                    + " /RUN=" + (run ? "1" : "0") + " /AUTOINSTALL /ELEVATED";
                ProcessStartInfo psi = new ProcessStartInfo(Application.ExecutablePath, args);
                psi.Verb = "runas";
                psi.UseShellExecute = true;
                psi.WorkingDirectory = Path.GetDirectoryName(Application.ExecutablePath);
                Process.Start(psi);
                Close();
            }
            catch
            {
                _status.Text = "未获得管理员权限，安装未开始。";
                MessageBox.Show(this, "已取消管理员授权，无法安装到该位置。\r\n请改选一个可写入的文件夹（例如 D:\\NAS部署助手），或右键安装包选择“以管理员身份运行”。",
                    "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void Report(int pct, string text)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new ProgressHandler(Report), new object[] { pct, text });
                return;
            }
            if (pct < 0) pct = 0;
            if (pct > 100) pct = 100;
            if (_bar.Value != pct) _bar.Value = pct;
            if (!string.IsNullOrEmpty(text)) _status.Text = text;
        }

        private void Finish()
        {
            _busy = false;
            _done = true;
            _bar.Value = 100;
            _status.Text = "安装完成，已安装到：" + _installedDir;
            _install.Text = "完成";
            _install.Enabled = true;
            _run.Enabled = true;
            if (_run.Checked)
            {
                Installer.LaunchApp(_installedDir);
                Close();
            }
        }

        private void Fail(string msg)
        {
            _busy = false;
            _path.Enabled = true;
            _browse.Enabled = true;
            _desk.Enabled = true;
            _start.Enabled = true;
            _run.Enabled = true;
            _cancel.Enabled = true;
            _install.Enabled = true;
            _install.Text = "安装";
            _bar.Value = 0;
            _status.Text = "安装未完成，请查看提示后重试。";
            MessageBox.Show(this, "安装失败：\r\n" + msg, "错误", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_busy) { e.Cancel = true; return; }
            base.OnFormClosing(e);
        }
    }

    internal sealed class UninstallForm : Form
    {
        private readonly string _dir;
        private readonly bool _autoStart;
        private ProgressBar _bar;
        private Label _status;
        private Button _ok, _cancel;
        private bool _busy, _done;

        public UninstallForm(string dir, bool autoStart)
        {
            _dir = dir;
            _autoStart = autoStart;

            AutoScaleMode = AutoScaleMode.None;
            Text = "卸载 " + Config.AppName;
            ClientSize = new Size(480, 232);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;
            Font = new Font("Microsoft YaHei UI", 9F);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            Label title = new Label();
            title.Text = "卸载 " + Config.AppName;
            title.Font = new Font("Microsoft YaHei UI", 14F, FontStyle.Bold);
            title.SetBounds(24, 20, 420, 30);
            Controls.Add(title);

            Label info = new Label();
            info.Text = "将删除以下位置的程序文件、快捷方式和卸载信息：\r\n" + dir;
            info.SetBounds(24, 60, 430, 44);
            info.ForeColor = Color.DimGray;
            Controls.Add(info);

            _status = new Label();
            _status.Text = "点击“卸载”开始。";
            _status.SetBounds(24, 118, 430, 20);
            Controls.Add(_status);

            _bar = new ProgressBar();
            _bar.SetBounds(24, 142, 432, 16);
            _bar.Maximum = 100;
            Controls.Add(_bar);

            _ok = new Button();
            _ok.Text = "卸载";
            _ok.SetBounds(278, 176, 88, 32);
            _ok.FlatStyle = FlatStyle.Flat;
            _ok.FlatAppearance.BorderSize = 0;
            _ok.BackColor = Color.FromArgb(192, 57, 43);
            _ok.ForeColor = Color.White;
            _ok.Click += new EventHandler(OkClick);
            Controls.Add(_ok);

            _cancel = new Button();
            _cancel.Text = "取消";
            _cancel.SetBounds(374, 176, 82, 32);
            _cancel.Click += new EventHandler(delegate(object s, EventArgs e) { Close(); });
            Controls.Add(_cancel);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            if (_autoStart) BeginInvoke(new MethodInvoker(delegate { StartUninstall(true); }));
        }

        private void OkClick(object sender, EventArgs e)
        {
            if (_done) { Close(); return; }
            if (_busy) return;
            StartUninstall(false);
        }

        private void StartUninstall(bool skipConfirm)
        {
            if (_busy) return;
            if (!skipConfirm)
            {
                if (MessageBox.Show(this, "确定要卸载 " + Config.AppName + " 吗？", "确认卸载",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            }

            if (!Permissions.CanWrite(_dir) && !Permissions.IsElevated())
            {
                RelaunchElevated();
                return;
            }

            _busy = true;
            _ok.Enabled = false;
            _cancel.Enabled = false;
            _ok.Text = "卸载中...";
            _bar.Value = 0;

            Thread t = new Thread(new ThreadStart(delegate
            {
                try
                {
                    Installer.Uninstall(_dir, new ProgressHandler(Report));
                    BeginInvoke(new MethodInvoker(Finish));
                }
                catch (Exception ex)
                {
                    BeginInvoke(new MethodInvoker(delegate
                    {
                        _busy = false;
                        _ok.Enabled = true;
                        _cancel.Enabled = true;
                        _ok.Text = "卸载";
                        MessageBox.Show(this, "卸载过程中出现问题：" + ex.Message, "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    }));
                }
            }));
            t.IsBackground = true;
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
        }

        private void RelaunchElevated()
        {
            try
            {
                _status.Text = "需要管理员权限，正在以管理员身份重新启动卸载程序...";
                Application.DoEvents();
                ProcessStartInfo psi = new ProcessStartInfo(Application.ExecutablePath, "/uninstall /AUTORUN");
                psi.Verb = "runas";
                psi.UseShellExecute = true;
                psi.WorkingDirectory = Path.GetDirectoryName(Application.ExecutablePath);
                Process.Start(psi);
                Close();
            }
            catch
            {
                _status.Text = "未获得管理员权限，未卸载。";
                MessageBox.Show(this, "已取消管理员授权，程序未卸载。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void Report(int pct, string text)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new ProgressHandler(Report), new object[] { pct, text });
                return;
            }
            if (pct < 0) pct = 0;
            if (pct > 100) pct = 100;
            if (_bar.Value != pct) _bar.Value = pct;
            if (!string.IsNullOrEmpty(text)) _status.Text = text;
        }

        private void Finish()
        {
            _busy = false;
            _done = true;
            _bar.Value = 100;
            _status.Text = "卸载完成，窗口将在 3 秒后自动关闭。";
            _ok.Text = "完成";
            _ok.Enabled = true;
            _cancel.Enabled = false;
            System.Windows.Forms.Timer tm = new System.Windows.Forms.Timer();
            tm.Interval = 3000;
            tm.Tick += new EventHandler(delegate(object s, EventArgs e) { tm.Stop(); Close(); });
            tm.Start();
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_busy) { e.Cancel = true; return; }
            base.OnFormClosing(e);
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool uninstall = false;
            bool silent = false;
            bool autoInstall = false;
            bool autoRun = false;
            bool desk = true;
            bool start = true;
            bool runAfter = true;
            string dirArg = null;

            for (int i = 0; i < args.Length; i++)
            {
                string t = args[i] == null ? "" : args[i].Trim();
                if (t.Length == 0) continue;
                if (string.Equals(t, "/uninstall", StringComparison.OrdinalIgnoreCase) || string.Equals(t, "-uninstall", StringComparison.OrdinalIgnoreCase)) uninstall = true;
                else if (string.Equals(t, "/S", StringComparison.OrdinalIgnoreCase) || string.Equals(t, "/silent", StringComparison.OrdinalIgnoreCase) || string.Equals(t, "/quiet", StringComparison.OrdinalIgnoreCase)) silent = true;
                else if (string.Equals(t, "/ELEVATED", StringComparison.OrdinalIgnoreCase)) { }
                else if (string.Equals(t, "/AUTOINSTALL", StringComparison.OrdinalIgnoreCase)) autoInstall = true;
                else if (string.Equals(t, "/AUTORUN", StringComparison.OrdinalIgnoreCase)) autoRun = true;
                else if (t.StartsWith("/DIR=", StringComparison.OrdinalIgnoreCase) || t.StartsWith("/D=", StringComparison.OrdinalIgnoreCase))
                    dirArg = t.Substring(t.IndexOf('=') + 1).Trim().Trim('"');
                else if (t.StartsWith("/DESKTOP=", StringComparison.OrdinalIgnoreCase))
                    desk = !t.EndsWith("=0", StringComparison.OrdinalIgnoreCase);
                else if (t.StartsWith("/STARTMENU=", StringComparison.OrdinalIgnoreCase))
                    start = !t.EndsWith("=0", StringComparison.OrdinalIgnoreCase);
                else if (t.StartsWith("/RUN=", StringComparison.OrdinalIgnoreCase))
                    runAfter = !t.EndsWith("=0", StringComparison.OrdinalIgnoreCase);
            }

            string exeName = Path.GetFileNameWithoutExtension(Application.ExecutablePath);
            if (exeName.StartsWith("uninstall", StringComparison.OrdinalIgnoreCase)) uninstall = true;

            if (uninstall)
            {
                string dir = Installer.NormalizeDir(Path.GetDirectoryName(Application.ExecutablePath));
                if (silent)
                {
                    try { Installer.Uninstall(dir, new ProgressHandler(delegate(int p, string s) { })); } catch { }
                    return 0;
                }
                Application.Run(new UninstallForm(dir, autoRun));
                return 0;
            }

            if (silent)
            {
                string dir = string.IsNullOrEmpty(dirArg) ? Installer.SuggestDir() : Installer.NormalizeDir(dirArg);
                try
                {
                    Installer.Install(dir, desk, start, new ProgressHandler(delegate(int p, string s) { }));
                    if (runAfter) Installer.LaunchApp(dir);
                    return 0;
                }
                catch { return 1; }
            }

            Application.Run(new InstallForm(dirArg, desk, start, runAfter, autoInstall));
            return 0;
        }
    }
}
