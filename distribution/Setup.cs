// Windows per-user installer. Build with .NET Framework csc, x64, UTF-8,
// System.IO.Compression.dll, System.Windows.Forms.dll, System.Drawing.dll
// and one managed resource named payload.zip.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;

[assembly: AssemblyTitle("ResearchPilot 安装程序")]
[assembly: AssemblyProduct("ResearchPilot")]
[assembly: AssemblyVersion("0.5.0.0")]
[assembly: AssemblyFileVersion("0.5.0.0")]

// IShellLinkW preserves non-ASCII profile names even on Windows installations
// whose legacy ANSI code page cannot represent those names.
[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
internal class ShellLink { }

[ComImport, Guid("000214F9-0000-0000-C000-000000000046")]
[InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IShellLinkW
{
    void GetPath(IntPtr buffer, int length, IntPtr info, uint flags);
    void GetIDList(out IntPtr pidl);
    void SetIDList(IntPtr pidl);
    void GetDescription(IntPtr buffer, int length);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string value);
    void GetWorkingDirectory(IntPtr buffer, int length);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string value);
    void GetArguments(IntPtr buffer, int length);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string value);
    void GetHotkey(out short key);
    void SetHotkey(short key);
    void GetShowCmd(out int cmd);
    void SetShowCmd(int cmd);
    void GetIconLocation(IntPtr buffer, int length, out int index);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string file, int index);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string value, uint reserved);
    void Resolve(IntPtr window, uint flags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
}

internal static class Install
{
    internal const string App = "ResearchPilot";

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateDirectoryW(string path, IntPtr securityAttributes);

    // Every archive entry is a regular file or directory. Never restore links,
    // ACLs or attributes, and reject ambiguous Win32 path aliases.
    private static string SafeName(string root, string name)
    {
        if (name.EndsWith("/")) name = name.Substring(0, name.Length - 1);
        foreach (string part in name.Split('/'))
        {
            if (part.Length == 0 || part.EndsWith(".") || part.EndsWith(" ") ||
                part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
                Regex.IsMatch(part, @"^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)",
                              RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
                throw new InvalidDataException("安装包内存在无效的文件名。");
        }
        string path = Path.GetFullPath(Path.Combine(root, name));
        if (!path.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("安装包中的路径超出安装目录。");
        return path;
    }

    internal static void Extract(string root, Action<int> progress)
    {
        string[] required = { "runtime/pythonw.exe", "start.py", "icon.ico" };
        using (Stream input = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using (ZipArchive zip = new ZipArchive(input, ZipArchiveMode.Read))
        {
            if (zip.Entries.Count > 60000) throw new InvalidDataException("安装包文件数量异常。");
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            long total = 0;
            foreach (ZipArchiveEntry item in zip.Entries)
            {
                string path = SafeName(root, item.FullName);
                if (!names.Add(path) || path.Equals(Path.Combine(root, App + ".lnk"), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("安装包中存在重复或保留的文件名。");
                total = checked(total + item.Length);
                if (total > 3000000000L) throw new InvalidDataException("安装包大小异常。");
            }
            foreach (string name in required)
            {
                var entry = zip.GetEntry(name);
                if (entry == null || entry.Length == 0) throw new InvalidDataException("安装包缺少 " + name);
            }
            // Reserve a new root atomically, including for the headless test.
            Directory.CreateDirectory(Path.GetDirectoryName(root));
            if (!CreateDirectoryW(root, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error());

            byte[] buffer = new byte[131072];
            long written = 0;
            int last = -1;
            foreach (ZipArchiveEntry item in zip.Entries)
            {
                string path = SafeName(root, item.FullName);
                if (item.FullName.EndsWith("/"))
                {
                    Directory.CreateDirectory(path);
                    continue;
                }
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (Stream source = item.Open())
                using (FileStream dest = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    int n;
                    while ((n = source.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        if (dest.Position + n > item.Length) throw new InvalidDataException("文件大小异常。");
                        dest.Write(buffer, 0, n);
                        written += n;
                        int percent = (int)(written * 99 / total);
                        if (percent != last) progress(last = percent);
                    }
                    if (dest.Position != item.Length) throw new InvalidDataException("文件未完整解压。");
                }
            }
        }
    }

    internal static string Shortcut(string root, bool desktop)
    {
        string link = Path.Combine(root, App + ".lnk");
        IShellLinkW shortcut = (IShellLinkW)new ShellLink();
        try
        {
            shortcut.SetPath(Path.Combine(root, @"runtime\pythonw.exe"));
            shortcut.SetWorkingDirectory(root);
            shortcut.SetArguments("-I -B \"" + Path.Combine(root, "start.py") + "\"");
            shortcut.SetIconLocation(Path.Combine(root, "icon.ico"), 0);
            shortcut.SetDescription("ResearchPilot · 文献综述");
            ((System.Runtime.InteropServices.ComTypes.IPersistFile)shortcut).Save(link, true);
        }
        finally { Marshal.FinalReleaseComObject(shortcut); }
        if (!File.Exists(link)) throw new IOException("未能创建启动快捷方式。");
        if (!desktop) return link;
        string dir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (Directory.Exists(dir))
        {
            string destination = Path.Combine(dir, App + ".lnk");
            if (File.Exists(destination) || Directory.Exists(destination))
                destination = Path.Combine(dir, App + " " + Path.GetFileName(root) + ".lnk");
            try
            {
                File.Copy(link, destination, false);
                return destination;
            }
            catch (UnauthorizedAccessException) { }
            catch (IOException) { }
        }
        return link;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 0)
        {
            if (args.Length != 2 || args[0] != "--test-install" || !Regex.IsMatch(args[1], @"^[A-Za-z]:[\\/]"))
                return 2;
            try
            {
                string root = Path.GetFullPath(args[1]).TrimEnd('\\');
                if (root.Length < 4 || File.Exists(root) || Directory.Exists(root)) return 3;
                Extract(root, delegate { });
                Shortcut(root, false);
                return 0;
            }
            catch (Exception e)
            {
                Console.Error.WriteLine(e.Message);
                return 1;
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new SetupForm());
        return 0;
    }
}

internal sealed class SetupForm : Form
{
    readonly string root;
    readonly Label headline, hint, status;
    readonly Button primary, close;
    readonly ProgressBar bar;
    readonly BackgroundWorker worker = new BackgroundWorker { WorkerReportsProgress = true };
    bool ready;

    Label Line(string text, int y, int height, float size, bool bold)
    {
        Label label = new Label {
            Text = text, UseMnemonic = false, AutoEllipsis = true, Bounds = new Rectangle(32, y, 512, height),
            ForeColor = Color.FromArgb(32, 52, 79),
            Font = new Font("Microsoft YaHei UI", size, bold ? FontStyle.Bold : FontStyle.Regular)
        };
        Controls.Add(label);
        return label;
    }

    internal SetupForm()
    {
        SuspendLayout();
        root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                            "Programs", Install.App, "app-" + DateTime.Now.ToString("yyyyMMdd-HHmmss")
                            + "-" + Guid.NewGuid().ToString("N").Substring(0, 6));
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        Text = "ResearchPilot · Windows 安装";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor = Color.White;
        ClientSize = new Size(576, 389);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        Font = new Font("Microsoft YaHei UI", 10);
        Color blue = Color.FromArgb(41, 83, 185);
        Line("ResearchPilot  0.5    /    全文深度综述", 24, 28, 11, true).ForeColor = blue;
        headline = Line("在这台电脑上安装 ResearchPilot", 58, 44, 17, true);
        hint = Line("仅为当前 Windows 用户安装，并创建桌面快捷方式。启动后会在默认浏览器中打开工作台。请用本人的 ChatGPT 账号登录，研究会使用该账号的 Codex 额度。", 112, 80, 10, false);
        TextBox folder = new TextBox { Text = root, ReadOnly = true, BackColor = Color.WhiteSmoke,
            BorderStyle = BorderStyle.FixedSingle, Bounds = new Rectangle(34, 199, 506, 30) };
        Controls.Add(folder);
        status = Line("卸载时先退出程序，再手动移除上方目录和对应的快捷方式。", 238, 47, 9, false);
        bar = new ProgressBar { Bounds = new Rectangle(34, 288, 506, 7), Visible = false };
        close = new Button { Text = "取消", Bounds = new Rectangle(292, 320, 106, 41) };
        primary = new Button { Text = "安装", BackColor = blue, ForeColor = Color.White,
            FlatStyle = FlatStyle.Flat, Bounds = new Rectangle(410, 320, 130, 41) };
        Controls.AddRange(new Control[] { bar, close, primary });
        AcceptButton = primary;
        CancelButton = close;
        close.Click += delegate { Close(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { e.Cancel = worker.IsBusy; };
        worker.DoWork += delegate(object sender, DoWorkEventArgs e) {
            Install.Extract(root, worker.ReportProgress);
            e.Result = Install.Shortcut(root, true);
        };
        worker.ProgressChanged += delegate(object sender, ProgressChangedEventArgs e) {
            bar.Value = e.ProgressPercentage;
            status.Text = "正在展开应用文件   " + bar.Value + "%";
        };
        worker.RunWorkerCompleted += Finished;
        primary.Click += delegate {
            if (ready)
            {
                try
                {
                    Process.Start(new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"),
                                  "-I -B \"" + Path.Combine(root, "start.py") + "\"")
                                  { WorkingDirectory = root, UseShellExecute = false });
                    Close();
                }
                catch (Exception e) { MessageBox.Show(e.Message, "未能启动 ResearchPilot"); }
                return;
            }
            close.Enabled = primary.Enabled = false;
            bar.Visible = true;
            headline.Text = "正在安装 ResearchPilot";
            worker.RunWorkerAsync();
        };
        ResumeLayout();
    }

    void Finished(object sender, RunWorkerCompletedEventArgs e)
    {
        close.Enabled = true;
        close.Text = "关闭";
        if (e.Error != null)
        {
            headline.Text = "安装未完成";
            hint.Text = e.Error.Message;
            status.Text = "请检查磁盘空间和写入权限。若本次创建了目录，可从上方复制路径检查。";
            primary.Visible = bar.Visible = false;
            AcceptButton = close;
            return;
        }
        ready = true;
        bar.Value = 100;
        headline.Text = "ResearchPilot 已安装";
        string shortcut = (string)e.Result;
        hint.Text = Path.GetDirectoryName(shortcut) == root
            ? "桌面不可写。可在下方安装目录中双击 ResearchPilot 快捷方式。"
            : "桌面已创建快捷方式 “" + Path.GetFileNameWithoutExtension(shortcut) + "”。\r\n打开后请使用自己的 ChatGPT 账号。";
        status.Text = "卸载时先退出程序，再手动移除上方目录和对应的快捷方式。";
        primary.Text = "打开工作台";
        primary.Enabled = true;
    }
}
