using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;

class Launcher {
    [STAThread]
    static void Main() {
        try {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string python = Path.Combine(root, @"runtime\pythonw.exe");
            if (!File.Exists(python)) python = Path.Combine(root, @".venv\Scripts\pythonw.exe");
            string entry = Path.Combine(root, @"app\desktop.pyw");
            var start = new ProcessStartInfo(python, "\"" + entry + "\"");
            start.UseShellExecute = false;
            start.WorkingDirectory = root;
            start.CreateNoWindow = true;
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            Process.Start(start);
        } catch(Exception ex) {
            MessageBox.Show(ex.Message, "Pole Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
