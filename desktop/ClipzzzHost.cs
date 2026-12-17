using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Clipzzz")]
[assembly: AssemblyDescription("Clipzzz — Local AI Video Clipping Studio")]
[assembly: AssemblyProduct("Clipzzz")]
[assembly: AssemblyCompany("Clipzzz")]
[assembly: AssemblyCopyright("MIT License")]
[assembly: AssemblyVersion("2.0.16.0")]
[assembly: AssemblyFileVersion("2.0.16.0")]

internal static class ClipzzzHost
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string lpPathName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibrary(string lpFileName);

    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
    private static extern IntPtr GetProcAddress(IntPtr hModule, string procName);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int PyMainDelegate(int argc, IntPtr argv);

    private static string FindPythonDll(string baseDir)
    {
        if (string.IsNullOrEmpty(baseDir) || !Directory.Exists(baseDir)) return null;
        string[] candidates = Directory.GetFiles(baseDir, "python3*.dll");
        Array.Sort(candidates, StringComparer.OrdinalIgnoreCase);
        foreach (string candidate in candidates)
        {
            string name = Path.GetFileName(candidate);
            if (!name.Equals("python3.dll", StringComparison.OrdinalIgnoreCase))
            {
                return candidate;
            }
        }
        return null;
    }

    private static string ReadVenvHome(string venvRoot)
    {
        string cfgPath = Path.Combine(venvRoot, "pyvenv.cfg");
        if (!File.Exists(cfgPath)) return null;
        foreach (string raw in File.ReadAllLines(cfgPath))
        {
            string line = raw.Trim();
            int eq = line.IndexOf('=');
            if (eq <= 0) continue;
            string key = line.Substring(0, eq).Trim();
            if (key.Equals("home", StringComparison.OrdinalIgnoreCase))
            {
                return line.Substring(eq + 1).Trim();
            }
        }
        return null;
    }

    private static int LaunchViaPowerShell(string root)
    {
        string script = Path.Combine(root, "launch.ps1");
        if (!File.Exists(script)) return 1;
        var psi = new ProcessStartInfo
        {
            FileName = "powershell.exe",
            Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"" + script + "\"",
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        Process.Start(psi);
        return 0;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string exeDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? Environment.CurrentDirectory;

        bool isServer = false;
        bool hasUrl = false;
        var passthrough = new List<string>();
        foreach (string arg in args)
        {
            if (arg.Equals("--server", StringComparison.OrdinalIgnoreCase))
            {
                isServer = true;
                continue;
            }
            if (arg.Equals("--url", StringComparison.OrdinalIgnoreCase))
            {
                hasUrl = true;
            }
            passthrough.Add(arg);
        }

        // Double-clicking Clipzzz.exe directly starts the normal desktop launcher flow.
        if (!isServer && !hasUrl)
        {
            return LaunchViaPowerShell(exeDir);
        }

        string bundledExe = Path.Combine(exeDir, "runtime", "python", isServer ? "python.exe" : "pythonw.exe");
        string venvExe = Path.Combine(exeDir, ".venv", "Scripts", isServer ? "python.exe" : "pythonw.exe");
        string pythonExe;
        string pythonDllDir;
        bool isBundled = false;

        if (File.Exists(bundledExe))
        {
            isBundled = true;
            pythonExe = bundledExe;
            pythonDllDir = Path.GetDirectoryName(bundledExe);
        }
        else if (File.Exists(venvExe))
        {
            pythonExe = venvExe;
            pythonDllDir = ReadVenvHome(Path.Combine(exeDir, ".venv")) ?? Path.GetDirectoryName(venvExe);
        }
        else
        {
            return 2;
        }

        string dllPath = FindPythonDll(pythonDllDir);
        if (string.IsNullOrEmpty(dllPath))
        {
            return 3;
        }

        // Load CPython in-process so Windows Task Manager lists both the desktop window
        // and the local server under Clipzzz.exe with Clipzzz's own icon and name.
        SetDllDirectory(pythonDllDir);
        string currentPath = Environment.GetEnvironmentVariable("PATH") ?? "";
        string venvScripts = Path.GetDirectoryName(pythonExe) ?? "";
        Environment.SetEnvironmentVariable("PATH", venvScripts + ";" + pythonDllDir + ";" + currentPath);
        Environment.SetEnvironmentVariable("CLIPZZZ_NATIVE_HOST", Assembly.GetExecutingAssembly().Location);
        Environment.SetEnvironmentVariable("CLIPZZZ_PYTHON_EXE", pythonExe);

        string sitePackages = isBundled
            ? Path.Combine(exeDir, "runtime", "python", "Lib", "site-packages")
            : Path.Combine(exeDir, ".venv", "Lib", "site-packages");
        if (Directory.Exists(sitePackages))
        {
            string existingPyPath = Environment.GetEnvironmentVariable("PYTHONPATH") ?? "";
            Environment.SetEnvironmentVariable(
                "PYTHONPATH",
                string.IsNullOrEmpty(existingPyPath) ? sitePackages : (sitePackages + ";" + existingPyPath)
            );
            if (!isBundled)
            {
                Environment.SetEnvironmentVariable("VIRTUAL_ENV", Path.Combine(exeDir, ".venv"));
            }
        }

        IntPtr hPy = LoadLibrary(dllPath);
        if (hPy == IntPtr.Zero) return 4;

        IntPtr fnPtr = GetProcAddress(hPy, "Py_Main");
        if (fnPtr == IntPtr.Zero) return 5;

        var pyMain = (PyMainDelegate)Marshal.GetDelegateForFunctionPointer(fnPtr, typeof(PyMainDelegate));

        var pyArgs = new List<string> { pythonExe };
        if (isServer)
        {
            string escapedSite = sitePackages.Replace("\\", "\\\\").Replace("'", "\\'");
            string boot =
                "import site, sys, runpy; " +
                "site.addsitedir('" + escapedSite + "'); " +
                "sys.argv = ['uvicorn', 'backend.app.main:app'] + sys.argv[1:]; " +
                "runpy.run_module('uvicorn', run_name='__main__')";
            pyArgs.Add("-c");
            pyArgs.Add(boot);
            pyArgs.AddRange(passthrough);
        }
        else
        {
            string escapedSite = sitePackages.Replace("\\", "\\\\").Replace("'", "\\'");
            string escapedScript = Path.Combine(exeDir, "native_app.py").Replace("\\", "\\\\").Replace("'", "\\'");
            string boot =
                "import site, sys, runpy; " +
                "site.addsitedir('" + escapedSite + "'); " +
                "sys.argv = ['" + escapedScript + "'] + sys.argv[1:]; " +
                "runpy.run_path('" + escapedScript + "', run_name='__main__')";
            pyArgs.Add("-c");
            pyArgs.Add(boot);
            pyArgs.AddRange(passthrough);
        }

        IntPtr[] strPtrs = new IntPtr[pyArgs.Count];
        IntPtr argvPtr = IntPtr.Zero;
        try
        {
            for (int i = 0; i < pyArgs.Count; i++)
            {
                strPtrs[i] = Marshal.StringToHGlobalUni(pyArgs[i]);
            }
            argvPtr = Marshal.AllocHGlobal(IntPtr.Size * pyArgs.Count);
            Marshal.Copy(strPtrs, 0, argvPtr, pyArgs.Count);
            return pyMain(pyArgs.Count, argvPtr);
        }
        finally
        {
            if (argvPtr != IntPtr.Zero) Marshal.FreeHGlobal(argvPtr);
            foreach (IntPtr p in strPtrs)
            {
                if (p != IntPtr.Zero) Marshal.FreeHGlobal(p);
            }
        }
    }
}
