using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Reflection;

[assembly: AssemblyTitle("荒野Plus 本地启动器")]
[assembly: AssemblyDescription("非官方、免费学习研究工具")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (Launcher form = new Launcher())
        {
            // Render the real WinForms layout without launching the game.
            if (args.Length == 2 && args[0] == "--ui-check")
            {
                form.Show();
                Application.DoEvents();
                using (Bitmap bitmap = new Bitmap(form.Width, form.Height))
                {
                    form.DrawToBitmap(bitmap, new Rectangle(Point.Empty, form.Size));
                    bitmap.Save(args[1], System.Drawing.Imaging.ImageFormat.Png);
                }
                form.Close();
                return 0;
            }
            Application.Run(form);
        }
        return 0;
    }
}

internal sealed class Launcher : Form
{
    private readonly string home = AppDomain.CurrentDomain.BaseDirectory;
    private readonly TextBox gamePath = new TextBox();
    private readonly TextBox output = new TextBox();
    private readonly Label status = new Label();
    private readonly Button launch = new Button();
    private readonly Button check = new Button();
    private readonly Button browse = new Button();
    private readonly Timer timer = new Timer();
    private Process running;
    private string currentLog;
    private bool checking;

    private const string Statement =
        "本程序为非官方学习研究工具，与游戏原厂商及其关联公司无关。游戏名称、商标、素材等相关权利归原权利人所有。\r\n\r\n" +
        "仅供个人学习、研究与交流使用，禁止用于商业用途、售卖、转售或付费传播。如有侵权，收到权利人有效通知后将及时核实并删除相关内容。\r\n\r\n" +
        "本程序完全免费。如您通过付费渠道获取，请立即申请退款，并对收费行为作出真实评价、给予差评。\r\n\r\n" +
        "请于下载后 24 小时内删除相关文件。上述声明不代表获得游戏或素材的使用、复制、传播授权，也不替代适用法律和权利人的许可。";

    public Launcher()
    {
        Text = "荒野Plus · 本地启动器";
        Font = new Font("Microsoft YaHei UI", 9F);
        BackColor = Color.FromArgb(242, 245, 250);
        ForeColor = Color.FromArgb(30, 41, 59);
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(860, 690);
        MinimumSize = new Size(820, 690);
        AutoScaleMode = AutoScaleMode.Dpi;

        TableLayoutPanel layout = new TableLayoutPanel();
        layout.Dock = DockStyle.Fill;
        layout.Padding = new Padding(24, 16, 24, 16);
        layout.ColumnCount = 1;
        layout.RowCount = 9;
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 66));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 218));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 30));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 26));
        Controls.Add(layout);

        Panel header = new Panel { Dock = DockStyle.Fill };
        Label title = new Label { Text = "荒野Plus  本地启动器", AutoSize = true,
            Font = new Font("Microsoft YaHei UI", 23F, FontStyle.Bold), Location = new Point(0, 0) };
        Label subtitle = new Label { Text = "免费学习研究工具  /  非官方版本  /  服务与游戏一键启动",
            AutoSize = true, ForeColor = Color.FromArgb(100, 116, 139), Location = new Point(3, 44) };
        header.Controls.Add(title); header.Controls.Add(subtitle);
        layout.Controls.Add(header, 0, 0);
        layout.Controls.Add(new Label { Text = "使用声明 · 请在启动前阅读", AutoSize = true,
            Font = new Font(Font, FontStyle.Bold), Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft }, 0, 1);
        TextBox statement = new TextBox { Multiline = true, ReadOnly = true, Text = Statement,
            Dock = DockStyle.Fill, BorderStyle = BorderStyle.FixedSingle, BackColor = Color.White,
            ForeColor = Color.FromArgb(51, 65, 85), ScrollBars = ScrollBars.Vertical, TabStop = true };
        layout.Controls.Add(statement, 0, 2);
        layout.Controls.Add(new Label { Text = "游戏目录（可留空：自动查找同目录下的游戏文件夹）", AutoSize = true,
            Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft }, 0, 3);
        TableLayoutPanel pathRow = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2 };
        pathRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        pathRow.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 110));
        gamePath.Dock = DockStyle.Fill; gamePath.Margin = new Padding(0, 5, 10, 0);
        browse.Text = "选择文件夹"; browse.Dock = DockStyle.Fill; browse.Margin = new Padding(0, 0, 0, 4);
        browse.Click += delegate {
            using (FolderBrowserDialog dialog = new FolderBrowserDialog())
            {
                dialog.Description = "选择同时包含 game、res 文件夹和 hyp_start.exe 的游戏根目录";
                dialog.ShowNewFolderButton = false;
                if (dialog.ShowDialog(this) == DialogResult.OK) gamePath.Text = dialog.SelectedPath;
            }
        };
        pathRow.Controls.Add(gamePath, 0, 0); pathRow.Controls.Add(browse, 1, 0);
        layout.Controls.Add(pathRow, 0, 4);

        FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(0, 5, 0, 0) };
        launch.Text = "阅读声明并启动游戏"; launch.Width = 224; launch.Height = 36;
        launch.BackColor = Color.FromArgb(37, 99, 235); launch.ForeColor = Color.White;
        launch.FlatStyle = FlatStyle.Flat; launch.FlatAppearance.BorderSize = 0;
        launch.Margin = new Padding(0, 0, 12, 0);
        launch.Click += delegate { Begin(false); };
        check.Text = "检查文件"; check.Width = 116; check.Height = 36;
        check.Margin = new Padding(0, 0, 12, 0); check.Click += delegate { Begin(true); };
        Button logs = new Button { Text = "打开日志文件夹", Width = 148, Height = 36 };
        logs.Click += delegate {
            try { string path = Path.Combine(home, "logs"); Directory.CreateDirectory(path);
                Process.Start(new ProcessStartInfo("explorer.exe", Quote(path)) { UseShellExecute = true }); }
            catch (Exception error) { ShowError(error.Message); }
        };
        buttons.Controls.Add(launch); buttons.Controls.Add(check); buttons.Controls.Add(logs);
        layout.Controls.Add(buttons, 0, 5);
        status.Text = "就绪 · 游戏与本启动器文件夹应并排放在同一目录下";
        status.Dock = DockStyle.Fill; status.TextAlign = ContentAlignment.MiddleLeft;
        layout.Controls.Add(status, 0, 6);
        output.Multiline = true; output.ReadOnly = true; output.Dock = DockStyle.Fill;
        output.ScrollBars = ScrollBars.Vertical; output.BackColor = Color.White;
        output.Text = "点击“检查文件”可检查目录，不启动游戏。\r\n启动失败时，具体错误会显示在这里并保存为日志。";
        layout.Controls.Add(output, 0, 7);
        layout.Controls.Add(new Label { Text = "关闭本窗口不会关闭已启动的游戏和后台服务。当前为同机单人离线版本。",
            Dock = DockStyle.Fill, ForeColor = Color.FromArgb(100, 116, 139), TextAlign = ContentAlignment.MiddleLeft }, 0, 8);
        timer.Interval = 400; timer.Tick += delegate { Poll(); };
        Shown += delegate { ActiveControl = launch; statement.Select(0, 0); };
        if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("HYP_GAME_SEARCH_ROOT")))
            status.Text = "就绪 · 将单文件 EXE 与游戏文件夹并排放在同一目录，然后点击启动";
    }

    private void ShowError(string message)
    {
        status.Text = "操作失败 · 请查看下方错误或日志";
        output.Text = message;
    }

    private void Begin(bool checkOnly)
    {
        if (running != null) return;
        string script = Path.Combine(home, "start_all.ps1");
        if (!File.Exists(script) || !File.Exists(Path.Combine(home, "python\\python.exe")))
        {
            ShowError("启动器文件不完整。请完整解压服务端包，不要只复制这个 EXE。\r\n缺少 start_all.ps1 或 python\\python.exe。");
            return;
        }
        string selected = gamePath.Text.Trim();
        if (selected.Length > 0 && (!File.Exists(Path.Combine(selected, "hyp_start.exe")) ||
                                    !File.Exists(Path.Combine(selected, "game\\hyp_beta.exe"))))
        {
            ShowError("请选择游戏根目录：该目录应包含 hyp_start.exe、game 和 res。不要选择 game 文件夹内部。");
            return;
        }
        string tag = Guid.NewGuid().ToString("N");
        currentLog = Path.Combine(home, "logs\\launch-" + tag + ".log");
        string arguments = "-NoProfile -ExecutionPolicy Bypass -File " + Quote(script) + " -RunTag " + tag;
        if (checkOnly) arguments += " -CheckOnly";
        if (selected.Length > 0) arguments += " -GameRoot " + Quote(selected);
        // The standalone EXE sets this to its own folder; elevation must re-apply it from arguments.
        string searchRoot = Environment.GetEnvironmentVariable("HYP_GAME_SEARCH_ROOT");
        if (!String.IsNullOrEmpty(searchRoot)) arguments += " -SearchRoot " + Quote(searchRoot);
        try
        {
            Directory.CreateDirectory(Path.Combine(home, "logs"));
            ProcessStartInfo info = new ProcessStartInfo("powershell.exe", arguments);
            info.WorkingDirectory = home; info.UseShellExecute = false; info.CreateNoWindow = true;
            running = Process.Start(info);
            checking = checkOnly;
            launch.Enabled = check.Enabled = browse.Enabled = gamePath.Enabled = false;
            status.Text = checkOnly ? "正在检查文件……" : "正在启动 · 如有 Windows 权限提示，请确认后等待";
            output.Text = "正在准备，请勿重复点击。\r\n日志：" + currentLog;
            timer.Start();
        }
        catch (Exception error) { running = null; ShowError(error.Message); }
    }

    private void Poll()
    {
        if (running == null) return;
        bool ended = running.HasExited;
        try
        {
            if (File.Exists(currentLog))
            {
                using (FileStream stream = new FileStream(currentLog, FileMode.Open, FileAccess.Read,
                                                          FileShare.ReadWrite | FileShare.Delete))
                using (StreamReader reader = new StreamReader(stream, Encoding.UTF8, true))
                {
                    string text = reader.ReadToEnd();
                    if (text.Length > 64000) text = text.Substring(text.Length - 64000);
                    if (text.Length > 0 && text != output.Text)
                    {
                        output.Text = text; output.SelectionStart = output.TextLength; output.ScrollToCaret();
                    }
                }
            }
        }
        catch (IOException) { /* A log encoding conversion may replace the file briefly. */ }
        if (!ended) return;
        int code = running.ExitCode;
        running.Dispose(); running = null; timer.Stop();
        launch.Enabled = check.Enabled = browse.Enabled = gamePath.Enabled = true;
        status.Text = code == 0 ? (checking ? "检查完成 · 请查看结果" : "启动流程完成 · 请查看游戏窗口与下方结果")
                               : "启动失败 · 错误已保留，可打开日志文件夹查看";
        if (!File.Exists(currentLog)) output.AppendText("\r\n启动未完成，退出代码：" + code + "。如曾出现 Windows 权限提示，请确认是否已允许。");
    }

    private static string Quote(string value)
    {
        StringBuilder text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { text.Append('\\', slashes * 2 + 1); text.Append(c); }
            else { text.Append('\\', slashes); text.Append(c); }
            slashes = 0;
        }
        text.Append('\\', slashes * 2); text.Append('"');
        return text.ToString();
    }
}
