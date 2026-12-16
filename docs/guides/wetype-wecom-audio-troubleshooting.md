# Crackling during WeType voice input in a WeCom meeting

## When to prompt for a retest

Before using a Bluetooth headset together with ButtonPoint's WeType voice input in a WeCom meeting, or after reports of fluctuating, intermittent, or crackling meeting audio with that combination, remind the user to run the checks below in a convenient meeting.

> Next time you use a Bluetooth headset for a WeCom meeting, if convenient, hold ButtonPoint's voice button once and then release it. If the meeting audio fluctuates or crackles, note the time and whether it happens on press, while held, or on release. First we will check whether WeType was actually recording from the virtual audio device or the headset microphone, then decide whether to compare a different meeting speaker.

Classic Bluetooth can enter HFP call mode when a headset microphone is used, affecting playback on the same headset. WeCom was already using the headset microphone when sampled. Endpoint names or this snapshot alone cannot establish whether an A2DP/HFP transition occurred on the button press. See [Microsoft Learn on classic Bluetooth audio](https://learn.microsoft.com/en-us/windows-hardware/drivers/bluetooth/bluetooth-classic-audio).

## Verification procedure

1. **Keep the original meeting routing first.** Record ButtonPoint, Windows, WeCom, and WeType versions, the Bluetooth adapter, meeting speaker and microphone, voice-input profile, and Restore playback during voice input setting. While meeting audio is playing normally, hold the actual microphone button, speak a short test phrase, then release it. Report the time of fluctuations or crackling; record a normal trial too.
2. **Align read-only sampling with the user's reported times.** Use one timeline covering before press, the held interval, and after release. Record button down, actual capture start, release, capture stop, and audible anomalies. Focus on headset input and output, `CABLE In 16ch`, `CABLE Output`, and onboard Realtek speakers, observing `wwmapp.exe`, `wetype_*.exe`, `Weixin.exe`, and ButtonPoint's background process. Record WASAPI session time, process name and PID, endpoint ID, capture/playback direction, activity state, and readable volume/mute state. Align any endpoint notifications, session recreation, or Bluetooth system events as well. Retain session/device metadata only; exclude meeting recordings, content, and transcripts.
3. **Check the actual capture endpoint.** Compare ButtonPoint route-setting, retry, and restoration logs, per-PID and per-audio-role results, and active capture sessions from the same time. If diagnostic tracing is enabled, inspect `voice_ime_capture_route` events. A successful route-setting call or an inactive session still requires confirmation against an active session to establish the actual capture endpoint. Mark it unknown when sampling is unavailable. See [ButtonPoint capture-routing source](../../apps/windows/rc003/src/motedeck/app_voice_config.py).
4. **Compare speakers after reproduction.** Preserve evidence from the original route. When convenient and with the user's consent, change only the WeCom meeting speaker to the onboard Realtek speakers, retain the meeting microphone and voice-input settings, repeat the same hold/release operation, then restore the original meeting speaker.

## Responding to results

- **The actual capture process opens the headset microphone, or the input-method capture endpoint reopens during the anomaly.** Prioritize application-level capture routing for the actual capture PID. Check setting, retry, and post-release restoration, and determine which audio roles are affected.
- **Symptoms disappear on onboard speakers.** Prioritize the headset Bluetooth call/playback chain. If contemporaneous evidence confirms WeType stayed on the virtual audio device, investigate headset endpoint notifications, session recreation, and Bluetooth events to locate the trigger.
- **Both the headset and onboard speakers reproduce the issue, with stable capture routing.** Inspect the shared WeCom meeting session and audio processing on both outputs; align capture start/stop, session state, volume, and mute changes.
- **No reproduction in that trial, or critical sampling is missing.** Record the interval, attempt count, and missing evidence. Label it “not reproduced in this trial” or “reproduced; evidence incomplete.” Decide the modification scope only after obtaining reproduction evidence.

For each round, return the environment, date and time zone, reproduction count and total attempts for each output, anomaly times, concurrent endpoint/session changes, recovery result, and log locations. Share only a redacted summary.
