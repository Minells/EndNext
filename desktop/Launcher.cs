using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        string option = "";
        bool quit = args.Length == 1 && args[0] == "--quit";
        if (quit)
            option = "--quit";
        else if (args.Length == 2 && args[0] == "--open-result" &&
                 Regex.IsMatch(args[1], @"\Aendnext://result/[0-9a-f]{32}/[0-9a-f]{32}\z"))
            option = "--open-result " + args[1];
        else if (args.Length != 0)
            return 2;

        try
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            using (Process service = Process.Start(new ProcessStartInfo {
                FileName = Path.Combine(directory, "EndNextService.exe"),
                Arguments = option,
                WorkingDirectory = directory,
                UseShellExecute = false,
                CreateNoWindow = true
            }))
            {
                if (!quit)
                    return 0;
                return service.WaitForExit(5000) ? service.ExitCode : 1;
            }
        }
        catch (System.ComponentModel.Win32Exception)
        {
            MessageBox.Show("Open the complete installed EndNext folder and try again.", "EndNext could not open");
            return 1;
        }
    }
}
