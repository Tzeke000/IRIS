# Iris on the phone

Talk with me from an Android phone (12 or newer) over the tailnet. The screen is the desktop app's own eye, status
board, brain and debug panels in a WebView (`apps/ava-control/src/phone`); everything that must outlive the screen (mic, my voice, camera, connection) is a native
foreground service, `TalkService.kt`. `gateway/phone_gateway.py` is the only thing the phone talks to; its header
documents the protocol, the loopback routes and the config.

## Set up
1. Server: write `~/.config/iris/phone_gateway.json` (chmod 600) with `bind` (this server's tailnet address) and
   `"devices": {}`, then `phone_gateway.py add <name>`. It prints the pairing code once. Treat it like a password.
2. Install `scripts/server/systemd/iris-phone-gateway.service`, start it, restart `iris-ears` and `iris-mouth-fish`.
3. Phone: Tailscale on, install the APK, paste the code, allow microphone and notifications.
4. Samsung: Settings > Battery > Background usage limits > Never sleeping apps > add Iris.

## Build
`ANDROID_HOME=... gradle :app:assembleDebug` in this folder, with Gradle 8.11 and JDK 17. Needs Node 20+ and
`npm ci` in `apps/ava-control` (the page is built from `src/phone`).

## Tabs and feeds
Talk, Status, Console, Brain, Debug. Back goes to Talk from anywhere, and leaves the app from Talk. "Pair again" is at
the bottom of Status. Everything a tab shows is a feed that the gateway reads for it, over the one paired connection
(same token), read only, and only while that tab is open (`{"t":"watch"}`):

| Feed | From | Every |
|---|---|---|
| `snapshot`, `history`, `board` | my runtime | 2 s |
| `sounds` (every tab) | my runtime: the Hear sounds switch and the last ten sounds | 2 s |
| `active`, `debug`, `brain`, `tools` | my runtime | 3 s, 10 s, 60 s, 10 min |
| `diag` | the diagnostics page (internet, router, Discord) | 15 s |
| `services` | `systemctl --user show` of the enabled `iris-*` units | 10 s |
| `console` | `tmux capture-pane` of my live session, secrets replaced by `[hidden]` here, before it leaves the server | 1 s |
| `link` | ping and pong with the phone, in ms | 2 s |
| `failing` | the watched feeds that could not be read just now | on change |

The buttons under every tab: mute, Hear sounds, camera. Hear sounds is the one setting of mine the phone can change
(`{"t":"hear_sounds"}`); it counts for the desk mic too. A server or gateway without it shows no button.

The console takes no input. Not on the phone, because the phone never makes those calls: the desktop's API call log, its
last chat reply, and the fetch button (the export refreshes by itself).

## Tests
`pytest tests/test_phone_gateway.py` (gateway). In `apps/ava-control`: `node --experimental-strip-types
sandbox/chatText.test.ts` (chat text without voice tags), and `npx vite build -c vite.phone.config.ts --outDir DIST &&
python sandbox/phone.py DIST` (every tab and state in a phone-sized browser: is there one he can't leave?; `--shots DIR`
takes pictures).

## Echo
Two ways, switched live with `/echo?mode=`:
- `raw`: untouched mic, stamped with its capture time; the phone also reports when each piece of my voice plays, so
  `voice/iris_aec.py` cancels here with an exact reference. Needs `"aec": "localvqe"` and its two env variables.
  Simulated table-top phone, real speech, both talking: 24-29 dB of echo gone, his loudness curve matches 0.89-0.99.
- `phone` (default without `aec`): call mode plus the phone's own canceller, as WebRTC apps do it.

In `raw` the gateway adds 12 dB (`RAW_GAIN`): the untouched mic is that much under the headset the ears are tuned on.
Without it a third of his voiced sound counted as silence and he was cut off mid-sentence (12-22).

Compare them on the real phone: start me reading something long, then during each mode
`curl 'localhost:8793/record?s=20' -o raw.wav` while he talks over me. Channels: mic, my voice, what my ears got.

## Voiceprint
`scripts/phone_voiceprint.py` makes a second print of his voice as this mic hears it. It counts only for audio that came
through the paired phone; its header has the steps. Without it the desk print is used.
