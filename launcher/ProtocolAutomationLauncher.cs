using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Windows.Forms;

internal static class ProtocolAutomationLauncher
{
    private const int Port = 8765;
    private const string Address = "http://127.0.0.1:8765";

    [STAThread]
    private static void Main(string[] args)
    {
        bool openBrowser = args.Length == 0 || args[0] != "--no-browser";
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string runner = Path.Combine(root, "mqtt_visual_runner.py");

        if (!File.Exists(runner))
        {
            ShowError("未找到 mqtt_visual_runner.py，请把启动程序放在项目根目录。");
            return;
        }

        if (!IsServiceReady())
        {
            if (IsPortListening())
            {
                ShowError("8765 端口上运行的是旧版测试面板或其他程序。\n请关闭原测试面板窗口后重新启动，避免新版页面连接旧版服务。");
                return;
            }

            Process process;
            try
            {
                process = StartService(root, runner);
            }
            catch (Exception error)
            {
                ShowError("无法启动 Python 服务：" + error.Message);
                return;
            }

            for (int attempt = 0; attempt < 40 && !IsServiceReady(); attempt++)
            {
                if (process.HasExited)
                {
                    ShowError("服务启动失败，请查看打开的命令窗口中的错误信息。");
                    return;
                }
                Thread.Sleep(250);
            }

            if (!IsServiceReady())
            {
                ShowError("服务启动超时，请检查 8765 端口是否被占用。");
                return;
            }
        }

        if (openBrowser)
        {
            try
            {
                Process.Start(new ProcessStartInfo(Address) { UseShellExecute = true });
            }
            catch (Exception error)
            {
                ShowError("服务已启动，但无法打开浏览器：" + error.Message + "\n请手动访问 " + Address);
            }
        }
    }

    private static Process StartService(string root, string runner)
    {
        string installedPython = @"C:\Python314\python.exe";
        string python = File.Exists(installedPython) ? installedPython : "python.exe";
        ProcessStartInfo info = new ProcessStartInfo();
        info.FileName = python;
        info.Arguments = "\"" + runner + "\" --host 127.0.0.1 --port " + Port;
        info.WorkingDirectory = root;
        info.UseShellExecute = false;
        info.CreateNoWindow = false;
        return Process.Start(info);
    }

    private static bool IsServiceReady()
    {
        try
        {
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(Address + "/api/device-profiles");
            request.Method = "GET";
            request.Timeout = 500;
            request.ReadWriteTimeout = 500;
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
            using (StreamReader reader = new StreamReader(response.GetResponseStream()))
            {
                string body = reader.ReadToEnd();
                return response.StatusCode == HttpStatusCode.OK
                    && body.Contains("\"profiles\"")
                    && body.Contains("\"templates\"");
            }
        }
        catch
        {
            return false;
        }
    }

    private static bool IsPortListening()
    {
        try
        {
            using (TcpClient client = new TcpClient())
            {
                IAsyncResult result = client.BeginConnect("127.0.0.1", Port, null, null);
                bool connected = result.AsyncWaitHandle.WaitOne(200);
                if (!connected) return false;
                client.EndConnect(result);
                return true;
            }
        }
        catch
        {
            return false;
        }
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, "协议自动化测试面板", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
