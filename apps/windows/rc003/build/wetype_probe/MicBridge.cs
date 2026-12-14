using System;
using System.Runtime.InteropServices;
using System.Threading;

namespace WeTypeVoiceHelper
{
    internal static class MicBridge
    {
        [StructLayout(LayoutKind.Sequential)]
        internal struct Gui
        {
            public int size, flags;
            public IntPtr active, focus, capture, menu, move, caret;
            public int x, y, right, bottom;

            internal bool HasEditingFocus(IntPtr expectedFocus)
            {
                const int GUI_CARETBLINKING = 0x01;
                return focus != IntPtr.Zero && focus == expectedFocus && (flags & ~GUI_CARETBLINKING) == 0;
            }
        }
        [DllImport("user32")] internal static extern IntPtr GetForegroundWindow();
        [DllImport("user32")] internal static extern uint GetWindowThreadProcessId(IntPtr window, IntPtr pid);
        [DllImport("user32")] internal static extern bool GetGUIThreadInfo(uint thread, ref Gui info);
        [DllImport("user32")] internal static extern short GetAsyncKeyState(int key);
        [DllImport("user32",EntryPoint="SystemParametersInfoW")] internal static extern bool SystemParametersInfo(uint action,uint arg,out int result,uint flags);
        [DllImport("imm32")] private static extern IntPtr ImmGetDefaultIMEWnd(IntPtr window);
        [DllImport("user32", EntryPoint="SendMessageTimeoutW")]
        private static extern IntPtr SendMessageTimeout(IntPtr window, uint message, UIntPtr command,
            IntPtr value, uint flags, uint milliseconds, out UIntPtr result);

        private static int ReadMode(IntPtr focus, uint command)
        {
            IntPtr ime = ImmGetDefaultIMEWnd(focus);
            UIntPtr result;
            if (ime == IntPtr.Zero || SendMessageTimeout(ime, 0x0283, new UIntPtr(command),
                    IntPtr.Zero, 2, 100, out result) == IntPtr.Zero) return -1;
            ulong number = result.ToUInt64();
            return number <= 65535 ? (int)number : -1;
        }

        private static bool SameTarget(IntPtr expected, IntPtr focus)
        {
            if (expected == IntPtr.Zero || focus == IntPtr.Zero || GetForegroundWindow() != expected) return false;
            var info = new Gui { size = Marshal.SizeOf(typeof(Gui)) };
            uint thread = GetWindowThreadProcessId(expected, IntPtr.Zero);
            if (thread == 0 || !GetGUIThreadInfo(thread, ref info) || !info.HasEditingFocus(focus)) return false;
            foreach (int key in new int[] { 16,17,18,91,92 })
                if ((GetAsyncKeyState(key) & 0x8000) != 0) return false;
            return true;
        }

        [STAThread]
        private static void Main(string[] args)
        {
            // The service keeps the helper warm through its private pipe.
            // Standalone invocations can still exit after an idle interval.
            bool keepIdle = Array.IndexOf(args, "--keep-idle") >= 0;
            var gate = new object();
            var timer = System.Diagnostics.Stopwatch.StartNew();
            bool busy = false, cycling = false;
            using (var idle = new Timer(delegate {
                lock (gate)
                    // A timed-out parent has closed its pipe and quarantined this
                    // child. Let the active switch reach its Restore() finally.
                    if (!cycling && (busy || !keepIdle) && timer.ElapsedMilliseconds >= (busy ? 12000 : 4000))
                        Environment.Exit(0);
            }, null, 1000, 1000))
            {
                string line;
                while ((line = Console.ReadLine()) != null)
                {
                    bool isCycle = line.StartsWith("cycle ", StringComparison.Ordinal);
                    lock (gate) { busy = true; cycling = isCycle; timer.Restart(); }
                    string reply = "unknown";
                    try
                    {
                        if (line == "ping") reply = "pong";
                        else if (line == "mic") reply = AudioProbe.Read().ToString().ToLowerInvariant();
                        else if (isCycle)
                        {
                            var parts = line.Split(' ');
                            long window, focus;
                            if (parts.Length == 3 && Int64.TryParse(parts[1],out window) && Int64.TryParse(parts[2],out focus))
                            {
                                string modes = "";
                                reply = Profiles.Cycle(delegate { return SameTarget(new IntPtr(window),new IntPtr(focus)); },
                                    delegate(uint command) { return ReadMode(new IntPtr(focus), command); },
                                    delegate(string stage, int open, int conversion) {
                                        modes += String.Format(" {0}_open={1} {0}_conversion={2}", stage, open, conversion);
                                    }) + modes;
                            }
                        }
                    }
                    catch (Exception) { reply = "unknown"; }
                    Console.WriteLine(reply); Console.Out.Flush();
                    lock (gate) { busy = false; cycling = false; timer.Restart(); }
                }
            }
        }
    }
}
