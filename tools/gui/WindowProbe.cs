// Build locally with the installed .NET Framework C# compiler. No external inputs.
using System;
using System.Drawing;
using System.IO;
using System.Text;
using System.Windows.Forms;

sealed class WindowProbe : Form
{
    private readonly Timer timer = new Timer { Interval = 900 };
    private readonly string token;
    private readonly StreamWriter output = new StreamWriter(
        Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
    private bool shown;
    private bool elapsed;
    private bool closed;

    private WindowProbe(string nonce)
    {
        token = nonce;
        StartPosition = FormStartPosition.CenterScreen;
        Text = "Rocket / Windows";
        ClientSize = new Size(410, 140);
        Controls.Add(new Label {
            Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
            Text = "Rocket opened a Windows desktop app.\nThis window closes automatically."
        });
        timer.Tick += delegate {
            timer.Stop();
            elapsed = Visible && IsHandleCreated && WindowState != FormWindowState.Minimized;
            Close();
        };
    }

    protected override void OnShown(EventArgs e)
    {
        base.OnShown(e);
        if (!Visible || !IsHandleCreated || !Screen.FromControl(this).Bounds.IntersectsWith(Bounds))
        {
            Close();
            return;
        }
        Refresh();
        shown = true;
        output.WriteLine("winforms.shown:" + token);
        timer.Start();
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        timer.Stop();
        if (shown && elapsed)
        {
            output.WriteLine("winforms.closed:" + token);
            closed = true;
        }
        base.OnFormClosed(e);
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 1 || !Environment.UserInteractive ||
            System.Diagnostics.Process.GetCurrentProcess().SessionId == 0) return 3;
        Application.EnableVisualStyles();
        using (var probe = new WindowProbe(args[0]))
        {
            Application.Run(probe);
            return probe.closed ? 0 : 4;
        }
    }
}
