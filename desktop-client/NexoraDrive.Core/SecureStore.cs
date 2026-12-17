// Secure token & settings storage using Windows Credential Manager + DPAPI.
// Never writes access/refresh tokens to plain-text files.

using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace NexoraDrive.Core;

public static class SecureStore
{
    private const string TargetPrefix = "NexoraDrive/";

    // ---------- Windows Credential Manager (preferred for tokens) ----------
    public static void SaveCredential(string key, string secret)
    {
        var target = TargetPrefix + key;
        var byteArray = Encoding.UTF8.GetBytes(secret);

        var cred = new CREDENTIAL
        {
            Type = CRED_TYPE.GENERIC,
            TargetName = target,
            CredentialBlobSize = (uint)byteArray.Length,
            CredentialBlob = Marshal.AllocHGlobal(byteArray.Length),
            Persist = CRED_PERSIST.LOCAL_MACHINE,
            UserName = Environment.UserName,
            AttributeCount = 0,
            Attributes = IntPtr.Zero,
            Comment = "NEXORA Drive secure token"
        };
        Marshal.Copy(byteArray, 0, cred.CredentialBlob, byteArray.Length);

        try
        {
            if (!CredWrite(ref cred, 0))
                throw new InvalidOperationException("CredWrite failed: " + Marshal.GetLastWin32Error());
        }
        finally
        {
            Marshal.FreeHGlobal(cred.CredentialBlob);
        }
    }

    public static string? LoadCredential(string key)
    {
        var target = TargetPrefix + key;
        if (!CredRead(target, CRED_TYPE.GENERIC, 0, out IntPtr pCred))
            return null;

        try
        {
            var cred = Marshal.PtrToStructure<CREDENTIAL>(pCred);
            if (cred.CredentialBlob == IntPtr.Zero || cred.CredentialBlobSize == 0)
                return null;
            var bytes = new byte[cred.CredentialBlobSize];
            Marshal.Copy(cred.CredentialBlob, bytes, 0, (int)cred.CredentialBlobSize);
            return Encoding.UTF8.GetString(bytes);
        }
        finally
        {
            CredFree(pCred);
        }
    }

    public static void DeleteCredential(string key)
    {
        var target = TargetPrefix + key;
        CredDelete(target, CRED_TYPE.GENERIC, 0);
    }

    // ---------- DPAPI for non-secret settings ----------
    public static void SaveProtected(string filePath, byte[] data)
    {
        var protectedBytes = ProtectedData.Protect(data, optionalEntropy: null, scope: DataProtectionScope.CurrentUser);
        var dir = Path.GetDirectoryName(filePath);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        File.WriteAllBytes(filePath, protectedBytes);
    }

    public static byte[]? LoadProtected(string filePath)
    {
        if (!File.Exists(filePath)) return null;
        var protectedBytes = File.ReadAllBytes(filePath);
        return ProtectedData.Unprotect(protectedBytes, optionalEntropy: null, scope: DataProtectionScope.CurrentUser);
    }

    public static void SaveJsonProtected<T>(string filePath, T obj)
    {
        var json = JsonSerializer.SerializeToUtf8Bytes(obj);
        SaveProtected(filePath, json);
    }

    public static T? LoadJsonProtected<T>(string filePath)
    {
        var bytes = LoadProtected(filePath);
        if (bytes == null) return default;
        return JsonSerializer.Deserialize<T>(bytes);
    }

    // ---------- High-level token helpers ----------
    public static void SaveTokens(string deviceId, string access, string refresh)
    {
        SaveCredential("access:" + deviceId, access);
        SaveCredential("refresh:" + deviceId, refresh);
    }

    public static (string? access, string? refresh) LoadTokens(string deviceId)
    {
        return (LoadCredential("access:" + deviceId), LoadCredential("refresh:" + deviceId));
    }

    public static void ClearTokens(string deviceId)
    {
        DeleteCredential("access:" + deviceId);
        DeleteCredential("refresh:" + deviceId);
    }

    // ---------- P/Invoke ----------
    private enum CRED_TYPE : uint { GENERIC = 1 }
    private enum CRED_PERSIST : uint { SESSION = 1, LOCAL_MACHINE = 2, ENTERPRISE = 3 }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct CREDENTIAL
    {
        public uint Flags;
        public CRED_TYPE Type;
        public string TargetName;
        public string Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public uint CredentialBlobSize;
        public IntPtr CredentialBlob;
        public CRED_PERSIST Persist;
        public uint AttributeCount;
        public IntPtr Attributes;
        public string TargetAlias;
        public string UserName;
    }

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CredWrite([In] ref CREDENTIAL userCredential, [In] uint flags);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CredRead(string target, CRED_TYPE type, int reservedFlag, out IntPtr credentialPtr);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CredDelete(string target, CRED_TYPE type, int flags);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern void CredFree([In] IntPtr buffer);
}
