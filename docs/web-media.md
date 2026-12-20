# Play media from the Mac menu bar

## Upgrade an existing checkout

Quit **NeuroOS Menu Bar** from the waveform's right-click menu. Stop any separate NeuroOS server running in Terminal with Control-C. Keep Google Chrome installed. Run this in Terminal.

```bash
cd ~/NeuroOS &&
git switch neuroos-v1-1-desktop &&
git pull --ff-only origin neuroos-v1-1-desktop &&
./venv/bin/python -m pip install 'playwright>=1.48,<2' &&
./venv/bin/python -m neuroos menubar
```

The last command rebuilds and launches the menu bar app. If you have a different checkout or virtual environment, use those paths. See [menu bar setup](menu-bar.md) for permissions and troubleshooting.

## First playback

Click the waveform and say **Play Tere Te on YouTube**. Check the title in the separate Chrome window. For a more specific match try **Play Tere Te by AP Dhillon on YouTube**. NeuroOS searches for the title and artist and prefers official videos over covers and remixes. Ranking can still select the wrong upload. The player must be unmuted with nonzero volume and its playback time must advance before the panel reports playback. This check cannot tell whether your speakers are audible.

- Say **Pause YouTube** and **Resume YouTube** in separate commands. **Stop YouTube** pauses playback. The Stop button in the panel cancels a pending task.
- Try **Open Prime Video and play The Boys** or **Play Shogun on JioHotstar** with titles available in your account. Sign in and choose a profile in the separate window if needed, then repeat the command. Use a specific title. If there are multiple eligible Play buttons, choose the episode yourself.
- For separate actions try **Play Tere Te on YouTube then open Notes**. A later playback request replaces the previous title. Controls target the most recent verified player in the session.
- For a different public website use its domain, for example **Play Demo on example dot com** with a real site and title substituted. The generic path requires a standard same-origin GET search form, a matching media link and a visible HTML audio or video player. Other built-in routes include Netflix, Vimeo and Dailymotion. Support is experimental.

## Access and limits

The local runtime launches a dedicated visible Chrome profile in `memory/media-chrome`. Cookies and history may remain there between sessions. Keep this folder private. Never share it or include it in a support archive. Sign out in the media window to unlink a service. Quit the runtime before removing that profile if you want to erase its saved browser data. Your everyday Chrome profile remains separate. A command sends the search to the requested service. The static public demo has no access to this browser.

NeuroOS does not purchase, rent, subscribe, enter credentials, bypass access restrictions or solve verification prompts. Site layout changes, login gates, autoplay rules, ads, account entitlements, local availability, protected playback and embedded players can prevent verification. Check the open window when a task stops. A failed verification may leave a player open. Quitting the local runtime closes its media browser.

## Verification

Run `python -m unittest neuroos_tests.test_web_media -v` from the repository. The browser tests require Playwright and Chromium (`python -m playwright install chromium`). They intercept browser requests and use local pages with a generated WAV. They verify routing, player timing, pause and resume, and rejection cases. They do not exercise the live catalogs, accounts or protected streams.
