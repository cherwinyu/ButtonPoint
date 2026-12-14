using System;
using System.Runtime.InteropServices;
using System.Threading;
namespace WeTypeVoiceHelper
{
    internal static class Profiles
    {
        private static Guid keyboard = new Guid("34745C63-B2F0-4784-8B67-5E12C8701A31");
        private static Guid weClass = new Guid("86598FB9-66A2-463E-B9C2-AEB906D477AD");
        private static Guid weProfile = new Guid("607FDF85-FCC8-4DBD-A365-41296F980C9C");
        private static Guid msClass = new Guid("81D4E9C9-1D3B-41BC-9E6C-4B40BF79E35E");
        private static Guid msProfile = new Guid("FA550B04-5AD7-411F-A5AC-CA038EC515D7");

        [StructLayout(LayoutKind.Sequential)]
        private struct Profile
        {
            internal uint type;
            internal ushort language;
            internal Guid clsid, id, category;
            internal IntPtr substitute;
            internal uint caps;
            internal IntPtr layout;
            internal uint flags;
        }
        [ComImport, Guid("71C6E74C-0F28-11D8-A82A-00065B84435C"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface Manager
        {
            [PreserveSig] int ActivateProfile(uint kind, ushort lang, ref Guid clsid, ref Guid profile, IntPtr hkl, uint flags);
            void DeactivateProfile(); void GetProfile(); void EnumProfiles(); void ReleaseInputProcessor();
            void RegisterProfile(); void UnregisterProfile();
            [PreserveSig] int GetActiveProfile(ref Guid category, out Profile profile);
        }
        private enum Selected { Unknown, WeType, Pinyin, Other }
        private static Manager Open()
        {
            return (Manager)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("33C53A50-F456-4884-B049-85FD643ECFED")));
        }
        private static Selected Read(Manager manager)
        {
            try
            {
                Profile p;
                if (manager.GetActiveProfile(ref keyboard, out p) != 0) return Selected.Unknown;
                if (p.type == 1 && p.language == 0x0804)
                {
                    if (p.clsid == weClass && p.id == weProfile) return Selected.WeType;
                    if (p.clsid == msClass && p.id == msProfile) return Selected.Pinyin;
                }
                return Selected.Other;
            }
            catch (COMException) { return Selected.Unknown; }
        }
        private static bool Activate(Manager manager, Selected choice)
        {
            Guid clsid = choice == Selected.WeType ? weClass : msClass;
            Guid id = choice == Selected.WeType ? weProfile : msProfile;
            // Both configured profiles already use 0x0804. Do not register a
            // deferred activation if the player changes language mid-switch.
            const uint ForSession = 0x20000000;
            try { if (manager.ActivateProfile(1, 0x0804, ref clsid, ref id, IntPtr.Zero, ForSession) != 0) return false; }
            catch (COMException) { return false; }
            for (int i = 0; i < 15; i++)
            {
                if (Read(manager) == choice) return true;
                Thread.Sleep(12);
            }
            return false;
        }
        private static bool Restore()
        {
            for (int attempt = 0; attempt < 2; attempt++)
            {
                Manager manager = null;
                try
                {
                    manager = Open();
                    var current = Read(manager);
                    if (current == Selected.WeType) return true;
                    if (current == Selected.Other) return false;
                    if (current == Selected.Pinyin && Activate(manager, Selected.WeType)) return true;
                }
                catch (COMException) { }
                finally { if (manager != null) Marshal.ReleaseComObject(manager); }
                Thread.Sleep(20);
            }
            return false;
        }

        internal static string Cycle(Func<bool> sameTarget, Func<uint,int> readMode, Action<string,int,int> traceMode)
        {
            const uint GetOpen = 5, GetConversion = 1;
            int perThread;
            if (!MicBridge.SystemParametersInfo(0x104e, 0, out perThread, 0) || perThread != 0) return "per_app";
            var manager = Open();
            try
            {
                if (Read(manager) != Selected.WeType || !sameTarget() || AudioProbe.Read() != MicState.Idle || !sameTarget()) return "blocked";
                if (AudioProbe.Read() != MicState.Idle) return "capture_before_changed";
                if (!sameTarget()) return "target_before_changed";
                int open = readMode(GetOpen), conversion = readMode(GetConversion);
                if (!sameTarget()) return "target_before_changed";
                traceMode("before", open, conversion);
                if ((open != 0 && open != 1) || conversion < 0) return "language_before_unconfirmed";
                if (Read(manager) != Selected.WeType) return "profile_before_changed";
                if (!sameTarget()) return "target_before_changed";
                bool visited = false, restored = false;
                try
                {
                    visited = Activate(manager, Selected.Pinyin);
                    if (visited) Thread.Sleep(100);
                }
                finally { restored = Restore(); }
                if (!restored) return "restore_unconfirmed";
                if (!visited) return "pinyin_unavailable";
                if (!sameTarget()) return "target_changed";
                int afterOpen = readMode(GetOpen), after = readMode(GetConversion);
                if (!sameTarget() || Read(manager) != Selected.WeType) return "target_changed";
                traceMode("after", afterOpen, after);
                // The voice request authorizes reopening Chinese input. On NB4
                // reactivating WeType does this when it started in English mode.
                if (open == 0)
                    return afterOpen == 1 && after >= 0 ? "ready_english_reopened" : "english_reopen_unconfirmed";
                if (afterOpen != open) return "language_unconfirmed";
                if (after == conversion) return "ready";
                // On NB4 a verified round trip can toggle only the SYMBOL bit.
                // Reject any change in native language, width or other conversion modes.
                return after >= 0 && (after ^ conversion) == 0x0400 ? "ready_conversion_changed" : "language_unconfirmed";
            }
            finally { Marshal.ReleaseComObject(manager); }
        }
    }
}
