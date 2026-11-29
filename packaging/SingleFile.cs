using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("荒野Plus 单文件启动器")]
[assembly: AssemblyDescription("内置运行环境、服务端和本地补丁的免费非官方启动器")]
[assembly: AssemblyVersion("1.1.0.0")]

internal static class SingleFile
{
    private static string Hash(Stream stream)
    {
        using (SHA256 sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    private static string Quote(string value)
    {
        return "\"" + value.Replace("\"", "\\\"") + "\"";
    }

    private static bool Valid(string root, string hash)
    {
        string marker = Path.Combine(root, ".complete");
        if (!File.Exists(marker) || File.ReadAllText(marker).Trim() != hash) return false;
        // The trusted file list is embedded in the executable, not loaded from the cache.
        using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("HypPlus.FileList"))
        using (StreamReader reader = new StreamReader(resource, Encoding.UTF8))
        {
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                string[] fields = line.Split('\t');
                string file = Path.Combine(root, fields[0].Replace('/', Path.DirectorySeparatorChar));
                if (!File.Exists(file) || new FileInfo(file).Length != Int64.Parse(fields[1])) return false;
                using (FileStream stream = File.OpenRead(file))
                    if (Hash(stream) != fields[2]) return false;
            }
        }
        return true;
    }

    private static string Prepare()
    {
        string hash;
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("HypPlus.Payload"))
            hash = Hash(stream);
        string cache = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "HypPlus", "runtime");
        Directory.CreateDirectory(cache);
        string version = Path.Combine(cache, hash.Substring(0, 20));
        string active = Path.Combine(cache, hash.Substring(0, 20) + ".active");
        using (Mutex mutex = new Mutex(false, "Local\\HypPlusExtract_" + hash.Substring(0, 20)))
        {
            bool acquired;
            try { acquired = mutex.WaitOne(60000); } catch (AbandonedMutexException) { acquired = true; }
            if (!acquired) throw new IOException("另一个启动器正在准备文件，请稍后重试。");
            try
            {
                if (File.Exists(active))
                {
                    string candidate = Path.GetFullPath(Path.Combine(cache, File.ReadAllText(active).Trim()));
                    if (candidate.StartsWith(Path.GetFullPath(cache) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
                        && Valid(candidate, hash)) return candidate;
                }
                if (Valid(version, hash)) return version;
                // A damaged cache is retained for diagnostics; no existing directory is overwritten.
                if (Directory.Exists(version)) version += "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
                string staging = Path.Combine(cache, "prepare-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(staging);
                try
                {
                    using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("HypPlus.Payload"))
                    using (ZipArchive zip = new ZipArchive(resource, ZipArchiveMode.Read))
                    {
                        string prefix = Path.GetFullPath(staging) + Path.DirectorySeparatorChar;
                        foreach (ZipArchiveEntry entry in zip.Entries)
                        {
                            if (!entry.FullName.StartsWith("runtime/", StringComparison.Ordinal))
                                throw new InvalidDataException("内置文件目录不正确。");
                            string relative = entry.FullName.Substring("runtime/".Length);
                            if (relative.Length == 0) continue;
                            string path = Path.GetFullPath(Path.Combine(staging, relative.Replace('/', Path.DirectorySeparatorChar)));
                            if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                                throw new InvalidDataException("内置文件路径无效。");
                            if (entry.FullName.EndsWith("/")) { Directory.CreateDirectory(path); continue; }
                            Directory.CreateDirectory(Path.GetDirectoryName(path));
                            using (Stream source = entry.Open())
                            using (FileStream destination = new FileStream(path, FileMode.CreateNew)) source.CopyTo(destination);
                        }
                    }
                    File.WriteAllText(Path.Combine(staging, ".complete"), hash, Encoding.UTF8);
                    if (!Valid(staging, hash)) throw new InvalidDataException("内置文件校验失败，请重新获取启动器。");
                    Directory.Move(staging, version);
                    File.WriteAllText(active, Path.GetFileName(version), Encoding.UTF8);
                    return version;
                }
                finally
                {
                    string absolute = Path.GetFullPath(staging);
                    string allowed = Path.GetFullPath(cache) + Path.DirectorySeparatorChar;
                    if (absolute.StartsWith(allowed, StringComparison.OrdinalIgnoreCase) && Directory.Exists(absolute))
                        Directory.Delete(absolute, true);
                }
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool prepareOnly = args.Length == 2 && args[0] == "--prepare-only";
        Form splash = null;
        try
        {
            if (!prepareOnly)
            {
                splash = new Form { Text = "荒野Plus", ClientSize = new Size(430, 112),
                    StartPosition = FormStartPosition.CenterScreen, FormBorderStyle = FormBorderStyle.FixedDialog,
                    MaximizeBox = false, MinimizeBox = false, ControlBox = false };
                splash.Controls.Add(new Label { Text = "正在准备运行环境，请稍候……\n首次运行需要几秒钟，无需手动解压。",
                    Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
                    Font = new Font("Microsoft YaHei UI", 10) });
                splash.Show(); Application.DoEvents();
            }
            string runtime = Prepare();
            if (prepareOnly)
            {
                File.WriteAllText(args[1], runtime, Encoding.UTF8);
                return 0;
            }
            ProcessStartInfo info = new ProcessStartInfo(Path.Combine(runtime, "启动器.exe"));
            info.WorkingDirectory = runtime;
            info.UseShellExecute = false;
            info.EnvironmentVariables["HYP_GAME_SEARCH_ROOT"] = AppDomain.CurrentDomain.BaseDirectory;
            Process.Start(info);
            return 0;
        }
        catch (Exception error)
        {
            if (prepareOnly) File.WriteAllText(args[1], "ERROR: " + error, Encoding.UTF8);
            else MessageBox.Show("启动器准备失败：\n" + error.Message, "荒野Plus", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally { if (splash != null) splash.Dispose(); }
    }
}
