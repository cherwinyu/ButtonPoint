"""Windows executable names for playback restoration."""

from __future__ import annotations


# Exact basenames from Windows package metadata and vendor documentation.
# See docs/guides/playback-unmute-on-voice.md for provenance and verification status.
BUILT_IN_PLAYBACK_APPS = (
    ("QQ 音乐", ("qqmusic.exe",)),
    ("Chrome", ("chrome.exe",)),
    ("Edge", ("msedge.exe",)),
    ("企业微信", ("wwmapp.exe", "wxwork.exe", "wecom.exe")),
    ("Firefox", ("firefox.exe",)),
    ("Opera / Opera GX", ("opera.exe",)),
    ("Brave", ("brave.exe",)),
    ("Vivaldi", ("vivaldi.exe",)),
    ("360 安全浏览器", ("360se.exe",)),
    ("360 极速浏览器", ("360chrome.exe",)),
    ("QQ 浏览器", ("qqbrowser.exe",)),
    ("搜狗浏览器", ("sogouexplorer.exe",)),
    ("夸克", ("quark.exe",)),
    ("腾讯会议", ("wemeetapp.exe",)),
    ("飞书", ("feishu.exe",)),
    ("钉钉", ("dingtalk.exe",)),
    ("Microsoft Teams", ("ms-teams.exe",)),
    ("Zoom", ("zoom.exe",)),
    ("Cisco Webex", ("ciscocollabhost.exe", "webexhost.exe")),
    ("微信", ("weixin.exe", "wechat.exe")),
    ("QQ", ("qq.exe",)),
    ("KOOK", ("kook.exe",)),
    ("Discord", ("discord.exe",)),
    ("Telegram", ("telegram.exe",)),
    ("Slack", ("slack.exe",)),
    ("网易云音乐", ("cloudmusic.exe",)),
    ("酷狗音乐", ("kugou.exe",)),
    ("Spotify", ("spotify.exe",)),
    ("Apple Music", ("applemusic.exe",)),
    ("哔哩哔哩", ("哔哩哔哩.exe",)),
    ("PotPlayer", (
        "potplayer.exe", "potplayer64.exe", "potplayermini.exe", "potplayermini64.exe",
    )),
    ("VLC", ("vlc.exe",)),
    ("Windows 媒体播放器", ("microsoft.media.player.exe", "wmplayer.exe")),
    ("mpv", ("mpv.exe",)),
    ("MPC-HC", ("mpc-hc.exe", "mpc-hc64.exe")),
    ("MPC-BE", ("mpc-be.exe", "mpc-be64.exe")),
    ("foobar2000", ("foobar2000.exe",)),
    ("AIMP", ("aimp.exe",)),
    ("MusicBee", ("musicbee.exe",)),
)

PLAYBACK_UNMUTE_ALLOWLIST = frozenset(
    name for _, images in BUILT_IN_PLAYBACK_APPS for name in images
)

# An executable basename alone cannot identify the owning app for these hosts.
SHARED_PLAYBACK_HOSTS = frozenset({
    "applicationframehost.exe",
    "audiodg.exe",
    "dllhost.exe",
    "msedgewebview2.exe",
    "rundll32.exe",
    "runtimebroker.exe",
    "svchost.exe",
})
_INVALID_FILENAME_CHARS = frozenset('<>:"/\\|?*')


def normalize_playback_process(value: object) -> str:
    """Return a case-insensitive .exe basename, or empty for invalid input."""

    if not isinstance(value, str):
        return ""
    name = value.strip().casefold()
    if len(name) <= 4 or len(name) > 255 or not name.endswith(".exe"):
        return ""
    if any(char in _INVALID_FILENAME_CHARS or ord(char) < 32 for char in name):
        return ""
    return name


def normalize_custom_playback_processes(value: object) -> list[str]:
    """Keep distinct user entries in their saved order."""

    if not isinstance(value, list):
        return []
    reserved = PLAYBACK_UNMUTE_ALLOWLIST | SHARED_PLAYBACK_HOSTS
    return list(dict.fromkeys(
        name for raw in value
        if (name := normalize_playback_process(raw)) and name not in reserved
    ))
