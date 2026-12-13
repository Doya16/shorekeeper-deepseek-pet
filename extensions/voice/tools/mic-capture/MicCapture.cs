// Minimal WASAPI loopback/capture helper for the Shorekeeper pet.
// C# 5 compatible: compiled with csc.exe from .NET Framework 4.x.
// Usage:
//   mic-capture.exe --list
//   mic-capture.exe --out <file.wav> --seconds <n>
//   mic-capture.exe --stream            (raw PCM s16le mono 16 kHz on stdout, stats on stderr)
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

[assembly: ComVisible(false)]

internal static class MicCapture
{
    private const int CLSCTX_ALL = 23;
    private const int eCapture = 1;
    private const int eConsole = 0;
    private const int AUDCLNT_SHAREMODE_SHARED = 0;
    private const int STREAMFLAGS_AUTOCONVERTPCM = unchecked((int)0x80000000);
    private const int STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000;
    private const int AUDCLNT_BUFFERFLAGS_SILENT = 0x2;
    private const short WAVE_FORMAT_PCM = 1;
    private const int SampleRate = 16000;
    private const short Channels = 1;
    private const short BitsPerSample = 16;

    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    private class MMDeviceEnumeratorComObject
    {
    }

    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
        int GetDevice(string id, out IMMDevice device);
        int RegisterEndpointNotificationCallback(IntPtr client);
        int UnregisterEndpointNotificationCallback(IntPtr client);
    }

    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice
    {
        int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, out IntPtr iface);
        int OpenPropertyStore(int access, out IntPtr properties);
        int GetId(out IntPtr id);
        int GetState(out int state);
    }

    [Guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioClient
    {
        int Initialize(int shareMode, int streamFlags, long bufferDuration, long periodicity, IntPtr format, IntPtr sessionGuid);
        int GetBufferSize(out uint frames);
        int GetStreamLatency(out long latency);
        int GetCurrentPadding(out uint padding);
        int IsFormatSupported(int shareMode, IntPtr format, out IntPtr closest);
        int GetMixFormat(out IntPtr format);
        int GetDevicePeriod(out long defaultPeriod, out long minimumPeriod);
        int Start();
        int Stop();
        int Reset();
        int SetEventHandle(IntPtr handle);
        int GetService(ref Guid iid, out IntPtr service);
    }

    [Guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioCaptureClient
    {
        int GetBuffer(out IntPtr data, out uint frames, out int flags, out long devicePosition, out long qpcPosition);
        int ReleaseBuffer(uint frames);
        int GetNextPacketSize(out uint frames);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct WAVEFORMATEX
    {
        public short FormatTag;
        public short Channels;
        public int SamplesPerSec;
        public int AvgBytesPerSec;
        public short BlockAlign;
        public short BitsPerSample;
        public short Size;
    }

    private static void Fail(string message)
    {
        Console.Error.WriteLine("mic-capture: " + message);
        Environment.Exit(2);
    }

    private static IMMDeviceEnumerator Enumerator()
    {
        return (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
    }

    private static IAudioClient OpenClient(out IMMDevice device)
    {
        IMMDeviceEnumerator enumerator = Enumerator();
        int hr = enumerator.GetDefaultAudioEndpoint(eCapture, eConsole, out device);
        if (hr != 0) Fail("no default capture endpoint (hr=0x" + hr.ToString("X8") + ")");
        Guid iid = typeof(IAudioClient).GUID;
        IntPtr ptr;
        hr = device.Activate(ref iid, CLSCTX_ALL, IntPtr.Zero, out ptr);
        if (hr != 0) Fail("Activate failed (hr=0x" + hr.ToString("X8") + ")");
        return (IAudioClient)Marshal.GetObjectForIUnknown(ptr);
    }

    private static string DeviceId(IMMDevice device)
    {
        IntPtr ptr;
        if (device.GetId(out ptr) != 0 || ptr == IntPtr.Zero) return "";
        try { return Marshal.PtrToStringUni(ptr); } finally { Marshal.FreeCoTaskMem(ptr); }
    }

    private static int Run(string[] args)
    {
        string outPath = null;
        double seconds = 0;
        bool stream = false;
        bool list = false;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--out" && i + 1 < args.Length) outPath = args[++i];
            else if (args[i] == "--seconds" && i + 1 < args.Length) double.TryParse(args[++i], out seconds);
            else if (args[i] == "--stream") stream = true;
            else if (args[i] == "--list") list = true;
        }
        if (list)
        {
            IMMDevice device;
            IAudioClient unused = OpenClient(out device);
            Console.Out.WriteLine(DeviceId(device));
            return 0;
        }
        if (outPath == null && !stream) Fail("use --out <file.wav> --seconds <n> or --stream");

        IMMDevice dev;
        IAudioClient client = OpenClient(out dev);
        WAVEFORMATEX format = new WAVEFORMATEX();
        format.FormatTag = WAVE_FORMAT_PCM;
        format.Channels = Channels;
        format.SamplesPerSec = SampleRate;
        format.AvgBytesPerSec = SampleRate * Channels * (BitsPerSample / 8);
        format.BlockAlign = (short)(Channels * (BitsPerSample / 8));
        format.BitsPerSample = BitsPerSample;
        IntPtr fmt = Marshal.AllocCoTaskMem(Marshal.SizeOf(typeof(WAVEFORMATEX)));
        Marshal.StructureToPtr(format, fmt, false);
        int hr = client.Initialize(AUDCLNT_SHAREMODE_SHARED,
            STREAMFLAGS_AUTOCONVERTPCM | STREAMFLAGS_SRC_DEFAULT_QUALITY,
            10000000, 0, fmt, IntPtr.Zero);
        Marshal.FreeCoTaskMem(fmt);
        if (hr != 0) Fail("Initialize failed (hr=0x" + hr.ToString("X8") + ")");

        Guid captureIid = typeof(IAudioCaptureClient).GUID;
        IntPtr capturePtr;
        hr = client.GetService(ref captureIid, out capturePtr);
        if (hr != 0) Fail("GetService failed (hr=0x" + hr.ToString("X8") + ")");
        IAudioCaptureClient capture = (IAudioCaptureClient)Marshal.GetObjectForIUnknown(capturePtr);
        Marshal.Release(capturePtr);

        hr = client.Start();
        if (hr != 0) Fail("Start failed (hr=0x" + hr.ToString("X8") + ")");

        Stream sink;
        BinaryWriter writer = null;
        long written = 0;
        long total = 0;
        MemoryStream memory = null;
        if (outPath != null)
        {
            memory = new MemoryStream();
            sink = memory;
        }
        else
        {
            sink = Console.OpenStandardOutput();
            writer = new BinaryWriter(sink);
        }
        DateTime started = DateTime.UtcNow;
        try
        {
            while (true)
            {
                if (seconds > 0 && (DateTime.UtcNow - started).TotalSeconds >= seconds) break;
                uint pending;
                if (capture.GetNextPacketSize(out pending) != 0) break;
                if (pending == 0)
                {
                    Thread.Sleep(10);
                    continue;
                }
                IntPtr data;
                uint frames;
                int flags;
                long devicePosition, qpc;
                if (capture.GetBuffer(out data, out frames, out flags, out devicePosition, out qpc) != 0) break;
                int bytes = (int)frames * Channels * 2;
                byte[] buffer = new byte[bytes];
                if ((flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0) Array.Clear(buffer, 0, bytes);
                else Marshal.Copy(data, buffer, 0, bytes);
                capture.ReleaseBuffer(frames);
                if (bytes > 0)
                {
                    sink.Write(buffer, 0, bytes);
                    written += bytes;
                    total += bytes;
                    // Peak check so a mute or missing device is visible to callers.
                    for (int i = 0; i + 1 < bytes; i += 2)
                    {
                        short sample = (short)(buffer[i] | (buffer[i + 1] << 8));
                        if (sample < 0) sample = (short)-sample;
                        if (sample > peak) peak = sample;
                    }
                }
            }
        }
        finally
        {
            client.Stop();
        }
        Console.Error.WriteLine("mic-capture: device=" + DeviceId(dev));
        Console.Error.WriteLine("mic-capture: bytes=" + total + " peak=" + peak + " seconds=" + (total / 2.0 / SampleRate).ToString("0.00"));
        if (memory != null)
        {
            FileStream file = File.Create(outPath);
            BinaryWriter wav = new BinaryWriter(file);
            wav.Write(new byte[] { 0x52, 0x49, 0x46, 0x46 });
            wav.Write((int)(36 + total));
            wav.Write(new byte[] { 0x57, 0x41, 0x56, 0x45 });
            wav.Write(new byte[] { 0x66, 0x6D, 0x74, 0x20 });
            wav.Write(16);
            wav.Write((short)WAVE_FORMAT_PCM);
            wav.Write(Channels);
            wav.Write(SampleRate);
            wav.Write(SampleRate * Channels * 2);
            wav.Write((short)(Channels * 2));
            wav.Write((short)16);
            wav.Write(new byte[] { 0x64, 0x61, 0x74, 0x61 });
            wav.Write((int)total);
            byte[] payload = memory.ToArray();
            wav.Write(payload);
            wav.Flush();
            file.Close();
        }
        if (writer != null) writer.Flush();
        return 0;
    }

    private static int peak;

    public static int Main(string[] args)
    {
        try
        {
            return Run(args);
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("mic-capture: " + error);
            return 3;
        }
    }
}
