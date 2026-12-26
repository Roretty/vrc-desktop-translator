using System.Diagnostics;
using NAudio.Wave;
using NAudio.CoreAudioApi;

// stdout is raw 16 kHz mono float32; stderr contains status only.
if (args.Length != 1 || !uint.TryParse(args[0], out uint pid)) return 2;
try
{
    using var target = Process.GetProcessById((int)pid);
    await using var recorder = await new WasapiRecorderBuilder()
        .WithProcessLoopback(pid, ProcessLoopbackMode.IncludeTargetProcessTree)
        .WithFormat(WaveFormat.CreateIeeeFloatWaveFormat(16000, 1))
        .BuildAsync();
    using var output = Console.OpenStandardOutput();
    using var cancellation = new CancellationTokenSource();
    Exception? captureError = null;
    recorder.DataAvailable += (buffer, flags, _, _) =>
    {
        try { output.Write(buffer); output.Flush(); }
        catch (Exception error) { captureError = error; cancellation.Cancel(); }
    };
    recorder.RecordingStopped += (_, e) => { captureError = e.Exception; cancellation.Cancel(); };
    recorder.StartRecording();
    Console.Error.WriteLine("READY");
    _ = Task.Run(async () => { await Console.In.ReadLineAsync(); cancellation.Cancel(); });
    while (!cancellation.IsCancellationRequested && !target.HasExited)
        await Task.Delay(100);
    recorder.StopRecording();
    if (captureError is not null) throw captureError;
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine(error.ToString());
    return 1;
}
