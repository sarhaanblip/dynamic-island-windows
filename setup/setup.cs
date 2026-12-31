// The installer window. build.py packs it with the app and its own Python into one exe. /S installs without a window.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Management;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Dynamic Island for Windows Setup")]
[assembly: AssemblyProduct("Dynamic Island for Windows")]
[assembly: AssemblyCopyright("MIT License")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Setup
{
    const string Version = "1.0.0";
    // the same folder as install.ps1, so either one updates the other. Not AppData: some AI apps get a private copy of that
    static readonly string Dir = Path.Combine(Environment.GetEnvironmentVariable("USERPROFILE"), "DynamicIsland");
    static readonly string Pythonw = Path.Combine(Dir, @".venv\Scripts\pythonw.exe");

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length > 0 && args[0].ToUpperInvariant() == "/S")
        {
            try { Install(p => { }); return 0; }
            catch (Exception e) { Console.Error.WriteLine(e.Message); return 1; }
        }
        Application.EnableVisualStyles();
        Application.Run(new Window());
        return 0;
    }

    public static void Install(Action<double> progress)
    {
        if (!Environment.Is64BitOperatingSystem || Environment.OSVersion.Version.Build < 17763)
            throw new Exception("The island needs 64-bit Windows 11, or Windows 10 version 1809 or newer.");
        Stop();
        string venv = Path.Combine(Dir, ".venv");
        for (int i = 0; Directory.Exists(venv); i++)  // Windows lets go of a stopped program's files a moment later
            try { Directory.Delete(venv, true); }
            catch (Exception) { if (i == 20) throw; Thread.Sleep(250); }

        Directory.CreateDirectory(Dir);
        string cab = Path.Combine(Dir, "setup.cab"), whole = Path.Combine(Dir, "setup.zip");
        using (var from = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.cab"))
        using (var file = File.Create(cab)) from.CopyTo(file);
        progress(.1);
        Run(Path.Combine(Environment.SystemDirectory, "expand.exe"), "\"" + cab + "\" \"" + whole + "\"");
        progress(.4);
        using (var zip = ZipFile.OpenRead(whole))
        {
            int n = 0;
            foreach (var entry in zip.Entries)
            {
                string to = Path.Combine(Dir, entry.FullName.Replace('/', '\\'));
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                entry.ExtractToFile(to, true);
                progress(.4 + .4 * ++n / zip.Entries.Count);
            }
        }
        File.Delete(cab); File.Delete(whole);
        Run(Pythonw, "\"" + Path.Combine(Dir, "island.py") + "\" --autostart");
        Run("powershell.exe", Script("shortcut.ps1"));
        using (var key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\DynamicIsland"))
        {
            key.SetValue("DisplayName", "Dynamic Island for Windows");
            key.SetValue("DisplayVersion", Version);
            key.SetValue("DisplayIcon", Path.Combine(Dir, "island.ico"));
            key.SetValue("InstallLocation", Dir);
            key.SetValue("UninstallString", "powershell.exe -WindowStyle Hidden " + Script("uninstall.ps1"));
            key.SetValue("QuietUninstallString", "powershell.exe -WindowStyle Hidden " + Script("uninstall.ps1") + " -Quiet");
            key.SetValue("NoModify", 1); key.SetValue("NoRepair", 1);
        }
        Process.Start(new ProcessStartInfo(Pythonw, "\"" + Path.Combine(Dir, "island.py") + "\"") { WorkingDirectory = Dir, UseShellExecute = false });
        progress(1);
    }

    static string Script(string name)
    {
        return "-NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(Dir, name) + "\"";
    }

    static void Run(string exe, string args)
    {
        using (var p = Process.Start(new ProcessStartInfo(exe, args) { CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Dir }))
        {
            p.WaitForExit();
            if (p.ExitCode != 0) throw new Exception(Path.GetFileName(exe) + " stopped with code " + p.ExitCode + ".");
        }
    }

    /// <summary>A running copy from this folder keeps its files locked, so an update has to close it.</summary>
    static void Stop()
    {
        using (var found = new ManagementObjectSearcher("select ProcessId, CommandLine from Win32_Process where Name like 'python%'").Get())
            foreach (ManagementObject p in found)
                if (((string)p["CommandLine"] ?? "").IndexOf(Dir + "\\", StringComparison.OrdinalIgnoreCase) >= 0)
                    try { Process.GetProcessById((int)(uint)p["ProcessId"]).Kill(); }
                    catch (Exception) { }  // it closed by itself
    }
}

class Window : Form
{
    readonly Button go = new Button();
    readonly Label text = new Label();
    double done;
    bool busy, finished;

    public Window()
    {
        AutoScaleMode = AutoScaleMode.Dpi; AutoScaleDimensions = new SizeF(96, 96);
        Text = "Dynamic Island for Windows"; ClientSize = new Size(520, 400);
        FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false; StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(243, 245, 247); ForeColor = Color.FromArgb(6, 9, 13); DoubleBuffered = true;
        Font = new Font("Segoe UI", 10.5f);
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);

        var title = new Label { Text = "Put it on your screen.", Font = new Font("Segoe UI Semibold", 22f), Bounds = new Rectangle(36, 126, 450, 48) };
        text.Text = "It gets a folder of its own, starts with Windows and puts an icon on your desktop.\n\n"
            + "It also connects to the AI agents on this PC: it adds its hooks to their settings and keeps a backup of each file. "
            + "You can switch that off with a right-click on its icon near the clock.";
        text.Bounds = new Rectangle(38, 180, 446, 134);
        go.Text = "Install"; go.Bounds = new Rectangle(38, 328, 150, 44);
        go.FlatStyle = FlatStyle.Flat; go.FlatAppearance.BorderSize = 0;
        go.BackColor = Color.FromArgb(6, 9, 13); go.ForeColor = Color.White; go.Font = new Font("Segoe UI Semibold", 11f);
        go.Click += delegate { if (finished) Close(); else if (!busy) Start(); };
        Controls.AddRange(new Control[] { title, text, go });
        AcceptButton = go;
        FormClosing += (s, e) => e.Cancel = busy;  // half an install is no use to anyone
    }

    void Start()
    {
        busy = true; go.Text = "Installing";
        new Thread(() =>
        {
            string error = null;
            try { Setup.Install(p => BeginInvoke((Action)(() => { done = p; Invalidate(); }))); }
            catch (Exception e) { error = e.Message; }
            BeginInvoke((Action)(() =>
            {
                busy = false; finished = error == null;
                go.Text = finished ? "Done" : "Try again";
                text.Text = finished ? "The island is at the top of your screen now.\n\nTo change or close it, right-click its icon near the clock. To remove it, open Settings, Apps."
                                     : "It could not be installed.\n\n" + error;
                if (!finished) { done = 0; Invalidate(); }
            }));
        }) { IsBackground = true }.Start();
    }

    /// <summary>The island itself: its three lights come on one by one as the install goes on.</summary>
    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        float k = ClientSize.Width / 520f;
        var g = e.Graphics; g.SmoothingMode = SmoothingMode.AntiAlias; g.ScaleTransform(k, k);
        using (var pill = new GraphicsPath())
        {
            pill.AddArc(38, 44, 56, 56, 90, 180); pill.AddArc(158, 44, 56, 56, 270, 180); pill.CloseFigure();
            g.FillPath(Brushes.Black, pill);
        }
        var lights = new[] { Color.FromArgb(255, 95, 87), Color.FromArgb(254, 188, 46), Color.FromArgb(40, 200, 64) };
        for (int i = 0; i < 3; i++)
        {
            double on = busy ? Math.Max(.25, Math.Min(1, done * 3 - i)) : 1;
            using (var b = new SolidBrush(Color.FromArgb((int)(255 * on), lights[i]))) g.FillEllipse(b, 100 + i * 20, 65.5f, 13, 13);
        }
    }
}
