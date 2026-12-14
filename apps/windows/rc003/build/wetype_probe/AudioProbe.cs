using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

namespace WeTypeVoiceHelper
{
    internal enum MicState { Idle, Cable, Other, Unknown }

    internal static class AudioProbe
    {
        private const int OnCable = 1, OnOther = 2;
        private static readonly Guid ManagerId = typeof(ISessionManager).GUID;
        private static readonly PropertyKey DeviceDescription = new PropertyKey("A45C254E-DF1C-4EFD-8020-67D146A850E0", 2);
        private static readonly PropertyKey AdapterName = new PropertyKey("026E516E-B814-414B-83CD-856D6FEF4822", 2);
        private static readonly HashSet<string> ImageNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
            "wetype_update.exe", "wetype_server.exe", "wetype_renderer.exe", "wetype_service.exe"
        };
        private static readonly uint ProcessEntrySize = (uint)Marshal.SizeOf(typeof(ProcessEntry));
        private static readonly object TrustLock = new object();
        private static readonly Dictionary<string, FileIdentity> TrustedImages =
            new Dictionary<string, FileIdentity>(StringComparer.OrdinalIgnoreCase);

        // Enumerate afresh on every request. No render/capture client or notification thread is created.
        public static MicState Read()
        {
            int init = CoInitializeEx(IntPtr.Zero, 0);
            bool uninitialize = init == 0 || init == 1;
            if (!uninitialize && init != unchecked((int)0x80010106)) // Caller already has a different apartment.
                return MicState.Unknown;
            IDeviceEnumerator enumerator = null;
            IDeviceCollection endpoints = null;
            try
            {
                enumerator = (IDeviceEnumerator)new DeviceEnumerator();
                enumerator.EnumAudioEndpoints(1, 1, out endpoints); // eCapture, DEVICE_STATE_ACTIVE
                uint count;
                endpoints.GetCount(out count);
                if (count == 0 || count > 256) return MicState.Unknown;
                int cableCount = 0;
                var activeOwners = new Dictionary<uint, int>();
                for (uint index = 0; index < count; index++)
                {
                    IDevice device = null;
                    try
                    {
                        endpoints.Item(index, out device);
                        bool cable = IsClassicCable(device);
                        if (cable && ++cableCount > 1) return MicState.Unknown;
                        if (!ReadSessions(device, cable ? OnCable : OnOther, activeOwners))
                            return MicState.Unknown;
                    }
                    finally { Release(device); }
                }
                return cableCount == 1 ? Attribute(activeOwners) : MicState.Unknown;
            }
            catch (Exception) { return MicState.Unknown; }
            finally
            {
                Release(endpoints);
                Release(enumerator);
                if (uninitialize) CoUninitialize();
            }
        }

        private static bool IsClassicCable(IDevice device)
        {
            IPropertyStore store = null;
            try
            {
                device.OpenPropertyStore(0, out store); // STGM_READ
                // Use driver-supplied endpoint description and adapter, not the user's editable friendly name.
                return MatchesCable(ReadString(store, DeviceDescription), ReadString(store, AdapterName));
            }
            finally { Release(store); }
        }

        private static bool MatchesCable(string description, string adapter)
        {
            return String.Equals(description, "CABLE Output", StringComparison.OrdinalIgnoreCase) &&
                   String.Equals(adapter, "VB-Audio Virtual Cable", StringComparison.OrdinalIgnoreCase);
        }

        private static string ReadString(IPropertyStore store, PropertyKey key)
        {
            var value = new PropVariant();
            try
            {
                store.GetValue(ref key, out value);
                string text = value.Type == 31 ? Marshal.PtrToStringUni(value.Data) : null;
                if (String.IsNullOrEmpty(text)) throw new InvalidDataException("Unidentified capture endpoint");
                return text;
            }
            finally { PropVariantClear(ref value); }
        }

        private static bool ReadSessions(IDevice device, int location, Dictionary<uint, int> activeOwners)
        {
            object managerObject = null;
            ISessions sessions = null;
            try
            {
                Guid iid = ManagerId;
                device.Activate(ref iid, 23, IntPtr.Zero, out managerObject);
                ((ISessionManager)managerObject).GetSessionEnumerator(out sessions);
                int count;
                sessions.GetCount(out count);
                if (count < 0 || count > 1024) return false;
                for (int index = 0; index < count; index++)
                {
                    ISessionControl control = null;
                    try
                    {
                        sessions.GetSession(index, out control);
                        int state;
                        control.GetState(out state);
                        if (state == 0 || state == 2) continue; // Inactive/Expired, regardless of owner.
                        if (state != 1) return false;
                        var extended = (ISessionControl2)control;
                        uint pid;
                        // A positive multi-process HRESULT identifies only the creator, not the recorder.
                        if (extended.GetProcessId(out pid) != 0 || pid == 0) return false;
                        int previous;
                        activeOwners.TryGetValue(pid, out previous);
                        activeOwners[pid] = previous | location;
                    }
                    finally { Release(control); } // The extended interface shares this RCW.
                }
                return true;
            }
            finally { Release(sessions); Release(managerObject); }
        }

        private static MicState Attribute(Dictionary<uint, int> activeOwners)
        {
            uint sessionId;
            if (!ProcessIdToSessionId(GetCurrentProcessId(), out sessionId)) return MicState.Unknown;
            int verified = 0, matchedLocations = 0, verifiedCableOwners = 0;
            var unmatched = new HashSet<uint>(activeOwners.Keys);
            using (WindowsIdentity current = WindowsIdentity.GetCurrent())
            using (KernelHandle snapshot = CreateToolhelp32Snapshot(2, 0)) // TH32CS_SNAPPROCESS
            {
                if (current.User == null || snapshot.IsInvalid) return MicState.Unknown;
                var entry = new ProcessEntry();
                entry.Size = ProcessEntrySize;
                if (!Process32First(snapshot, ref entry)) return MicState.Unknown;
                do
                {
                    uint pid = entry.Pid;
                    unmatched.Remove(pid);
                    bool knownImage = ImageNames.Contains(entry.Image);
                    if (!knownImage)
                    {
                        if (!activeOwners.ContainsKey(pid)) continue;
                        if (String.IsNullOrEmpty(entry.Image)) return MicState.Unknown;
                        if (!entry.Image.StartsWith("wetype", StringComparison.OrdinalIgnoreCase)) continue;
                    }
                    uint ownerSession;
                    if (!ProcessIdToSessionId(pid, out ownerSession)) return MicState.Unknown;
                    if (ownerSession != sessionId) continue;
                    using (KernelHandle handle = OpenProcess(0x1000, false, pid))
                    {
                        if (handle.IsInvalid) return MicState.Unknown;
                        KernelHandle token;
                        if (!OpenProcessToken(handle, 8, out token)) return MicState.Unknown;
                        using (token)
                        using (var identity = new WindowsIdentity(token.DangerousGetHandle()))
                        {
                            if (identity.User == null) return MicState.Unknown;
                            if (!current.User.Equals(identity.User)) continue;
                        }
                        // A new WeType component may own capture after an upgrade. Fail closed until recognized.
                        if (!knownImage) return MicState.Unknown;
                        string path = GetImagePath(handle);
                        if (path == null || !IsTrustedImage(path, entry.Image)) return MicState.Unknown;
                        uint exit;
                        if (!GetExitCodeProcess(handle, out exit) || exit != 259) return MicState.Unknown;
                        verified++;
                        int location;
                        if (activeOwners.TryGetValue(pid, out location))
                        {
                            matchedLocations |= location;
                            if ((location & OnCable) != 0) verifiedCableOwners++;
                        }
                    }
                }
                while (Process32Next(snapshot, ref entry));
                if (Marshal.GetLastWin32Error() != 18) return MicState.Unknown; // ERROR_NO_MORE_FILES
            }
            if (verified == 0 || unmatched.Count != 0 || matchedLocations == (OnCable | OnOther)) return MicState.Unknown;
            int cableOwners = 0;
            foreach (int location in activeOwners.Values)
                if ((location & OnCable) != 0) cableOwners++;
            if (cableOwners != verifiedCableOwners || cableOwners > 1) return MicState.Unknown;
            if (matchedLocations == OnCable) return MicState.Cable;
            return matchedLocations == OnOther ? MicState.Other : MicState.Idle;
        }

        private static string GetImagePath(KernelHandle process)
        {
            var path = new System.Text.StringBuilder(512);
            int length = path.Capacity;
            if (QueryFullProcessImageName(process, 0, path, ref length)) return path.ToString();
            if (Marshal.GetLastWin32Error() != 122) return null; // ERROR_INSUFFICIENT_BUFFER
            path = new System.Text.StringBuilder(32768);
            length = path.Capacity;
            return QueryFullProcessImageName(process, 0, path, ref length) ? path.ToString() : null;
        }

        private static bool IsTrustedImage(string path, string expectedName)
        {
            if (!String.Equals(Path.GetFileName(path), expectedName, StringComparison.OrdinalIgnoreCase)) return false;
            // Keep the signed file stable until both the trust and publisher checks have finished.
            using (var image = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                FileIdentity info;
                if (!GetFileInformationByHandle(image.SafeFileHandle, out info)) return false;
                lock (TrustLock)
                {
                    FileIdentity cached;
                    if (TrustedImages.TryGetValue(path, out cached) && cached.SameFile(info)) return true;
                    if (!VerifyTrust(path, image.SafeFileHandle)) return false;
                    using (var certificate = X509Certificate.CreateFromSignedFile(path))
                    using (var signer = new X509Certificate2(certificate))
                    {
                        if (!String.Equals(signer.GetNameInfo(X509NameType.SimpleName, false),
                                "Tencent Technology (Shenzhen) Company Limited", StringComparison.OrdinalIgnoreCase))
                            return false;
                    }
                    if (!String.Equals(FileVersionInfo.GetVersionInfo(path).OriginalFilename, expectedName,
                                       StringComparison.OrdinalIgnoreCase)) return false;
                    if (TrustedImages.Count >= 16) TrustedImages.Clear();
                    TrustedImages[path] = info;
                    return true;
                }
            }
        }

        private static bool VerifyTrust(string path, SafeFileHandle fileHandle)
        {
            var file = new TrustFile();
            file.Size = (uint)Marshal.SizeOf(typeof(TrustFile));
            file.FileName = Marshal.StringToCoTaskMemUni(path);
            file.FileHandle = fileHandle.DangerousGetHandle();
            IntPtr memory = IntPtr.Zero;
            try
            {
                memory = Marshal.AllocHGlobal((int)file.Size);
                Marshal.StructureToPtr(file, memory, false);
                var data = new TrustData();
                data.Size = (uint)Marshal.SizeOf(typeof(TrustData));
                data.UiChoice = 2; // WTD_UI_NONE
                data.UnionChoice = 1; // WTD_CHOICE_FILE
                data.File = memory;
                data.Flags = 0x1010; // Cache-only URL retrieval, no online revocation request.
                Guid action = new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");
                return WinVerifyTrust(new IntPtr(-1), ref action, ref data) == 0;
            }
            finally
            {
                if (memory != IntPtr.Zero) Marshal.FreeHGlobal(memory);
                Marshal.FreeCoTaskMem(file.FileName);
            }
        }

        private static void Release(object obj) { if (obj != null) Marshal.ReleaseComObject(obj); }

        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
        private struct ProcessEntry
        {
            public uint Size, Usage, Pid;
            public UIntPtr DefaultHeap;
            public uint Module, Threads, Parent;
            public int Priority;
            public uint Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst=260)] public string Image;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct FileIdentity
        {
            public uint Attributes, CreatedLow, CreatedHigh, AccessLow, AccessHigh, WriteLow, WriteHigh;
            public uint Volume, SizeHigh, SizeLow, LinkCount, IndexHigh, IndexLow;
            public bool SameFile(FileIdentity other)
            {
                return Volume == other.Volume && IndexHigh == other.IndexHigh && IndexLow == other.IndexLow &&
                       WriteHigh == other.WriteHigh && WriteLow == other.WriteLow && SizeHigh == other.SizeHigh &&
                       SizeLow == other.SizeLow && CreatedHigh == other.CreatedHigh && CreatedLow == other.CreatedLow;
            }
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct TrustFile { public uint Size; public IntPtr FileName, FileHandle, KnownSubject; }
        [StructLayout(LayoutKind.Sequential)]
        private struct TrustData
        {
            public uint Size;
            public IntPtr PolicyData, SipData;
            public uint UiChoice, Revocation, UnionChoice;
            public IntPtr File;
            public uint StateAction;
            public IntPtr StateData, Url;
            public uint Flags, UiContext;
            public IntPtr SignatureSettings;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct PropertyKey
        {
            public Guid Kind; public uint Id;
            public PropertyKey(string kind, uint id) { Kind = new Guid(kind); Id = id; }
        }
        [StructLayout(LayoutKind.Explicit, Size=24)]
        private struct PropVariant
        {
            [FieldOffset(0)] public ushort Type;
            [FieldOffset(8)] public IntPtr Data;
        }
        private sealed class KernelHandle : SafeHandleZeroOrMinusOneIsInvalid
        {
            private KernelHandle() : base(true) {}
            protected override bool ReleaseHandle() { return CloseHandle(handle); }
        }

        [DllImport("ole32.dll")] private static extern int CoInitializeEx(IntPtr reserved, uint apartment);
        [DllImport("ole32.dll")] private static extern void CoUninitialize();
        [DllImport("ole32.dll")] private static extern int PropVariantClear(ref PropVariant value);
        [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();
        [DllImport("kernel32.dll")] private static extern bool ProcessIdToSessionId(uint pid, out uint session);
        [DllImport("kernel32.dll")] private static extern KernelHandle CreateToolhelp32Snapshot(uint flags, uint pid);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        private static extern bool Process32First(KernelHandle snapshot, ref ProcessEntry entry);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        private static extern bool Process32Next(KernelHandle snapshot, ref ProcessEntry entry);
        [DllImport("kernel32.dll")] private static extern KernelHandle OpenProcess(uint access, bool inherit, uint pid);
        [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll")] private static extern bool GetExitCodeProcess(KernelHandle handle, out uint status);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        private static extern bool QueryFullProcessImageName(KernelHandle handle, uint flags, System.Text.StringBuilder path, ref int length);
        [DllImport("kernel32.dll")] private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileIdentity identity);
        [DllImport("advapi32.dll")] private static extern bool OpenProcessToken(KernelHandle handle, uint access, out KernelHandle token);
        [DllImport("wintrust.dll", ExactSpelling=true)] private static extern int WinVerifyTrust(IntPtr hwnd, ref Guid action, ref TrustData data);

        // The unused entries preserve the Windows SDK vtable order; all queried interfaces have one owned RCW.
        [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] private class DeviceEnumerator {}
        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IDeviceEnumerator { void EnumAudioEndpoints(int flow, uint state, out IDeviceCollection result); }
        [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IDeviceCollection { void GetCount(out uint count); void Item(uint index, out IDevice device); }
        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IDevice
        {
            void Activate(ref Guid iid, uint context, IntPtr parameters, [MarshalAs(UnmanagedType.IUnknown)] out object instance);
            void OpenPropertyStore(uint access, out IPropertyStore store);
        }
        [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IPropertyStore
        {
            void GetCount(out uint count); void GetAt(uint index, out PropertyKey key);
            void GetValue(ref PropertyKey key, out PropVariant value);
        }
        [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface ISessionManager
        {
            void GetAudioSessionControl(ref Guid id, uint flags, out IntPtr control);
            void GetSimpleAudioVolume(ref Guid id, uint flags, out IntPtr volume);
            void GetSessionEnumerator(out ISessions sessions);
        }
        [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface ISessions { void GetCount(out int count); void GetSession(int index, out ISessionControl control); }
        [ComImport, Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface ISessionControl { void GetState(out int state); }
        [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface ISessionControl2
        {
            void GetState(out int state); void GetDisplayName(out IntPtr name); void SetDisplayName(IntPtr name, IntPtr context);
            void GetIconPath(out IntPtr path); void SetIconPath(IntPtr path, IntPtr context);
            void GetGroupingParam(out Guid group); void SetGroupingParam(ref Guid group, IntPtr context);
            void RegisterAudioSessionNotification(IntPtr notification); void UnregisterAudioSessionNotification(IntPtr notification);
            void GetSessionIdentifier(out IntPtr id); void GetSessionInstanceIdentifier(out IntPtr id);
            [PreserveSig] int GetProcessId(out uint pid);
        }
    }
}
